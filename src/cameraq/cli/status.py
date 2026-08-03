from __future__ import annotations

import argparse
import json
import shutil
import socket
import time
from pathlib import Path
from typing import Any

import psutil

from cameraq import __version__
from cameraq.cli.common import (
    api_get,
    format_bytes,
    format_duration,
    git_commit,
    repository_location,
    run_capture,
)
from cameraq.cli.metadata import CommandSpec
from cameraq.cli.wifi import WifiSnapshot, collect_wifi_status


CURRENT_POWER_FLAGS = (
    "undervoltage_now",
    "frequency_capped_now",
    "throttled_now",
    "soft_temperature_limit_now",
)
HISTORICAL_POWER_FLAGS = (
    "undervoltage_occurred",
    "frequency_capped_occurred",
    "throttled_occurred",
    "soft_temperature_limit_occurred",
)


def _service_state() -> str:
    result = run_capture(["systemctl", "is-active", "cameraq.service"], timeout=3)
    state = result.stdout.strip()
    return state or "unavailable"


def _config_backend(repository: Path | None) -> str:
    if repository is None:
        return "unknown"
    try:
        payload = json.loads(
            (repository / "config" / "cameraq.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return "unknown"
    backend = payload.get("backend") if isinstance(payload, dict) else None
    return backend if isinstance(backend, str) else "unknown"


def _local_temperature() -> dict[str, Any]:
    thermal_root = Path("/sys/class/thermal")
    try:
        zones = list(thermal_root.glob("thermal_zone*"))
        preferred = next(
            (
                zone
                for zone in zones
                if (zone / "type").read_text(encoding="utf-8").strip()
                in ("cpu-thermal", "cpu_thermal")
            ),
            zones[0] if zones else None,
        )
        if preferred is None:
            return {"supported": False, "value_c": None}
        value = float((preferred / "temp").read_text(encoding="utf-8").strip()) / 1000
        return {"supported": True, "value_c": round(value, 1)}
    except (OSError, ValueError):
        return {"supported": False, "value_c": None}


def _local_power() -> dict[str, Any]:
    result: dict[str, Any] = {"supported": False, "clean": None}
    result.update({name: False for name in (*CURRENT_POWER_FLAGS, *HISTORICAL_POWER_FLAGS)})
    command = run_capture(["vcgencmd", "get_throttled"], timeout=2)
    if command.returncode != 0:
        return result
    try:
        raw = command.stdout.strip().split("=", 1)[1]
        value = int(raw, 16)
    except (IndexError, ValueError):
        return result
    bits = {
        "undervoltage_now": 0,
        "frequency_capped_now": 1,
        "throttled_now": 2,
        "soft_temperature_limit_now": 3,
        "undervoltage_occurred": 16,
        "frequency_capped_occurred": 17,
        "throttled_occurred": 18,
        "soft_temperature_limit_occurred": 19,
    }
    result.update({"supported": True, "clean": value == 0, "raw": raw})
    result.update({name: bool(value & (1 << bit)) for name, bit in bits.items()})
    return result


def _local_storage(repository: Path | None) -> dict[str, Any]:
    selected = repository or Path("/")
    try:
        usage = shutil.disk_usage(selected)
    except OSError as exc:
        return {
            "supported": False,
            "free_bytes": None,
            "warning": True,
            "error": str(exc),
        }
    return {
        "supported": True,
        "free_bytes": usage.free,
        "warning": False,
        "error": None,
    }


def _mission_label(application: dict[str, Any] | None) -> str:
    if not application:
        return "Unknown"
    timelapse = application.get("timelapse")
    state = timelapse.get("state") if isinstance(timelapse, dict) else None
    if state in (None, "not_started"):
        return "Idle"
    labels = {
        "scheduled": "Scheduled",
        "running": "Running",
        "recovering_camera": "Recovering camera",
        "stopping": "Stopping",
        "generating_preview": "Generating preview",
        "completed": "Completed",
        "cancelled": "Cancelled",
        "failed": "Failed",
    }
    return labels.get(str(state), str(state).replace("_", " ").title())


def _print_wifi(snapshot: WifiSnapshot) -> int:
    failures = 0
    if snapshot.mode == "Unknown / Misconfigured" or snapshot.error:
        print(f"✗ Wi-Fi mode {snapshot.mode}")
        failures += 1
    elif snapshot.transitioning:
        print("• Wi-Fi transition in progress")
    elif snapshot.field_mode:
        print("✓ Wi-Fi mode cameraQ field")
    elif snapshot.development_mode:
        print("✓ Wi-Fi mode SpatialQ")
    else:
        print(f"? Wi-Fi mode {snapshot.mode}")

    if snapshot.field_mode and snapshot.internet_available is not True:
        print("✓ Internet offline (expected in field mode)")
    elif snapshot.development_mode and snapshot.internet_available is True:
        print("✓ Internet available")
    elif snapshot.development_mode:
        print("✗ Internet unavailable in SpatialQ mode")
        failures += 1
    elif snapshot.internet_available is True:
        print("✓ Internet available")
    else:
        print("? Internet connectivity unavailable")
    print(f"  cameraQ URL {snapshot.url}")
    return failures


def appliance_status(_arguments: argparse.Namespace) -> int:
    repository = repository_location()
    application = api_get("/api/status")
    camera = api_get("/api/camera/status") if application is not None else None
    storage = api_get("/api/storage/status") if application is not None else None
    system = api_get("/api/system/status") if application is not None else None
    storage = storage if isinstance(storage, dict) else _local_storage(repository)
    system = system if isinstance(system, dict) else {}
    wifi = collect_wifi_status()
    service_state = _service_state()

    commit = git_commit(repository)
    version = (
        application.get("version", __version__)
        if isinstance(application, dict)
        else __version__
    )
    hostname = system.get("hostname") or socket.gethostname()
    uptime = system.get("uptime_seconds")
    if not isinstance(uptime, (int, float)):
        try:
            uptime = max(0, int(time.time() - psutil.boot_time()))
        except (OSError, ValueError):
            uptime = None

    print("cameraQ Status\n")
    version_detail = f"{version} ({commit})" if commit else str(version)
    print(f"  Version {version_detail}")
    print(f"  Hostname {hostname}")
    print(f"  Uptime {format_duration(uptime)}")

    failures = 0
    if service_state == "active":
        print("✓ cameraQ service running")
    else:
        print(f"✗ cameraQ service {service_state}")
        failures += 1
    if service_state == "active" and application is None:
        print("✗ cameraQ application is not ready")
        failures += 1

    backend = (
        camera.get("backend")
        if isinstance(camera, dict)
        else _config_backend(repository)
    )
    if isinstance(camera, dict) and camera.get("available") is True:
        model = camera.get("model") or "unknown model"
        print(f"✓ Camera detected ({model})")
    elif isinstance(camera, dict) and camera.get("available") is False:
        print("✗ Camera not detected")
        failures += 1
    else:
        print("? Camera status unavailable")
    print(f"  Backend {backend or 'unknown'}")

    free_bytes = storage.get("free_bytes")
    if storage.get("supported") is False:
        print("✗ Storage unavailable")
        failures += 1
    elif storage.get("warning"):
        print(f"✗ Storage low ({format_bytes(free_bytes)} free)")
        failures += 1
    else:
        print(f"✓ Storage {format_bytes(free_bytes)} free")

    memory_percent = system.get("memory_percent")
    if not isinstance(memory_percent, (int, float)):
        try:
            memory_percent = round(psutil.virtual_memory().percent, 1)
        except (OSError, ValueError):
            memory_percent = None
    if memory_percent is None:
        print("? Memory usage unavailable")
    elif memory_percent >= 95:
        print(f"✗ Memory usage {memory_percent:g}%")
        failures += 1
    else:
        print(f"✓ Memory usage {memory_percent:g}%")

    temperature = system.get("cpu_temperature")
    if not isinstance(temperature, dict):
        temperature = _local_temperature()
    temperature_value = temperature.get("value_c")
    if temperature.get("supported") and isinstance(temperature_value, (int, float)):
        if temperature_value >= 85:
            print(f"✗ Temperature {temperature_value:g}°C")
            failures += 1
        else:
            print(f"✓ Temperature {temperature_value:g}°C")
    else:
        print("? Temperature unavailable")

    power = system.get("power_status")
    if not isinstance(power, dict):
        power = _local_power()
    if not power.get("supported"):
        print("? Power/throttling status unavailable")
    elif any(power.get(flag) for flag in CURRENT_POWER_FLAGS):
        print("✗ Power or throttling condition active")
        failures += 1
    elif any(power.get(flag) for flag in HISTORICAL_POWER_FLAGS):
        print("• Power healthy now; prior throttling recorded")
    else:
        print("✓ Power healthy")

    failures += _print_wifi(wifi)
    print(f"\nMission: {_mission_label(application if isinstance(application, dict) else None)}")
    return 1 if failures else 0


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("status",),
            description="Show appliance health.",
            handler=appliance_status,
            help_text="Summarize cameraQ, camera, system, mission, and network health.",
            privilege="none",
            category="health",
        ),
    )
