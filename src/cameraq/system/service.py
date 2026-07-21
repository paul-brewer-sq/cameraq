from __future__ import annotations

import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from cameraq import __version__
from cameraq.storage import StorageService


THROTTLE_FLAGS = {
    0: "undervoltage_now",
    1: "frequency_capped_now",
    2: "throttled_now",
    3: "soft_temperature_limit_now",
    16: "undervoltage_occurred",
    17: "frequency_capped_occurred",
    18: "throttled_occurred",
    19: "soft_temperature_limit_occurred",
}


class SystemService:
    def __init__(
        self,
        storage: StorageService,
        camera_state: Callable[[], str],
        logger: Any | None = None,
    ) -> None:
        self._storage = storage
        self._camera_state = camera_state
        self._logger = logger
        self._power_lock = threading.Lock()
        self._last_power_condition: str | None = None
        psutil.cpu_percent(interval=None)

    @staticmethod
    def _cpu_temperature() -> dict[str, Any]:
        thermal_root = Path("/sys/class/thermal")
        try:
            zones = list(thermal_root.glob("thermal_zone*"))
            preferred = next(
                (zone for zone in zones if (zone / "type").read_text().strip() in ("cpu-thermal", "cpu_thermal")),
                zones[0] if zones else None,
            )
            if preferred is None:
                return {"supported": False, "value_c": None}
            value = float((preferred / "temp").read_text().strip()) / 1000.0
            return {"supported": True, "value_c": round(value, 1)}
        except (OSError, ValueError):
            return {"supported": False, "value_c": None}

    @staticmethod
    def _power_status() -> dict[str, Any]:
        result: dict[str, Any] = {"supported": False, "raw": None}
        result.update({name: False for name in THROTTLE_FLAGS.values()})
        try:
            command = subprocess.run(
                ["vcgencmd", "get_throttled"],
                capture_output=True,
                text=True,
                timeout=2,
                check=True,
            )
            raw = command.stdout.strip().split("=", 1)[1]
            value = int(raw, 16)
        except (FileNotFoundError, subprocess.SubprocessError, ValueError, IndexError):
            return result
        result.update({"supported": True, "raw": raw})
        result.update({name: bool(value & (1 << bit)) for bit, name in THROTTLE_FLAGS.items()})
        result["clean"] = value == 0
        return result

    def status(self) -> dict[str, Any]:
        memory = psutil.virtual_memory()
        storage = self._storage.status()
        power = self._power_status()
        self._log_power_transition(power)
        return {
            "hostname": socket.gethostname(),
            "uptime_seconds": max(0, int(time.time() - psutil.boot_time())),
            "cpu_temperature": self._cpu_temperature(),
            "cpu_percent": round(psutil.cpu_percent(interval=None), 1),
            "memory_percent": round(memory.percent, 1),
            "disk_percent": storage["percent_used"],
            "application_version": __version__,
            "camera_service_state": self._camera_state(),
            "power_status": power,
        }

    def _log_power_transition(self, power: dict[str, Any]) -> None:
        if self._logger is None or not power["supported"]:
            return
        current = any(
            power[name]
            for name in (
                "undervoltage_now",
                "frequency_capped_now",
                "throttled_now",
                "soft_temperature_limit_now",
            )
        )
        historical = any(
            power[name]
            for name in (
                "undervoltage_occurred",
                "frequency_capped_occurred",
                "throttled_occurred",
                "soft_temperature_limit_occurred",
            )
        )
        condition = "current" if current else "historical" if historical else "clean"
        with self._power_lock:
            if condition == self._last_power_condition:
                return
            self._last_power_condition = condition
        if condition == "current":
            self._logger.warning("Raspberry Pi power or throttling condition is active: %s.", power["raw"])
        elif condition == "historical":
            self._logger.info("Raspberry Pi power or throttling history is present: %s.", power["raw"])
        else:
            self._logger.info("Raspberry Pi power and throttling status is clean.")
