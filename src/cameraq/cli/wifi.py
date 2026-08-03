from __future__ import annotations

import argparse
import re
import shutil
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

from cameraq.cli.common import CommandResult, privileged, run_capture, run_passthrough
from cameraq.cli.metadata import CommandSpec


DESIRED_MODE_FILE = Path("/var/lib/cameraq-network-mode/desired-mode")
TRANSITION_STATE_FILE = Path("/run/cameraq-network-mode/transition.state")
ROLLBACK_STATE_FILE = Path("/run/cameraq-network-mode/rollback.state")
FIELD_URL = "http://10.42.0.1"
DEVELOPMENT_URL = "http://cameraq.local"


@dataclass(frozen=True)
class WifiSnapshot:
    mode: str
    persisted_mode: str
    ssid: str
    ap_status: str
    connected_clients: str
    ip_addresses: str
    default_route: str
    internet_available: bool | None
    internet_detail: str
    hostname: str
    url: str
    transition: str | None = None
    rollback: str | None = None
    error: str | None = None

    @property
    def field_mode(self) -> bool:
        return self.mode == "Field"

    @property
    def development_mode(self) -> bool:
        return self.mode == "Development"

    @property
    def transitioning(self) -> bool:
        return self.mode == "Transitioning" or self.transition is not None

    @property
    def unhealthy(self) -> bool:
        if self.error or self.mode == "Unknown / Misconfigured":
            return True
        return self.development_mode and self.internet_available is not True


def _mode_command() -> str | None:
    return shutil.which("cameraq-mode") or (
        "/usr/local/sbin/cameraq-mode"
        if Path("/usr/local/sbin/cameraq-mode").is_file()
        else None
    )


def _parse_status(output: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in output.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            values[key.strip()] = value.strip()
    return values


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _read_state(path: Path) -> dict[str, str]:
    content = _read_text(path)
    if content is None:
        return {}
    values: dict[str, str] = {}
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key] = value
    return values


def _runtime_ap_status(mode: str) -> str:
    iw = run_capture(["iw", "dev", "wlan0", "info"], timeout=3)
    dhcp = run_capture(["systemctl", "is-active", "cameraq-dhcp.service"], timeout=3)
    reports_ap = iw.returncode == 0 and re.search(r"^\s*type\s+AP\s*$", iw.stdout, re.MULTILINE)
    dhcp_active = dhcp.stdout.strip() == "active"
    if reports_ap and dhcp_active:
        return "Active"
    if mode == "Development" and not reports_ap and not dhcp_active:
        return "Inactive (expected in SpatialQ mode)"
    if mode == "Transitioning":
        return "Transitioning"
    if reports_ap or dhcp_active or mode == "Field":
        return "Degraded"
    return "Unavailable"


def _connected_clients(mode: str) -> str:
    stations = run_capture(["iw", "dev", "wlan0", "station", "dump"], timeout=3)
    if stations.returncode == 0:
        return str(
            sum(
                1
                for line in stations.stdout.splitlines()
                if line.lstrip().startswith("Station ")
            )
        )
    if mode == "Development":
        return "Not applicable"
    return "Unavailable"


def _ip_addresses(fallback: str) -> str:
    addresses = run_capture(
        ["ip", "-4", "-o", "address", "show", "dev", "wlan0"],
        timeout=3,
    )
    if addresses.returncode == 0:
        values = []
        for line in addresses.stdout.splitlines():
            match = re.search(r"\binet\s+(\S+)", line)
            if match:
                values.append(match.group(1))
        if values:
            return ", ".join(values)
    return fallback or "--"


def collect_wifi_status() -> WifiSnapshot:
    command = _mode_command()
    if command is None:
        return WifiSnapshot(
            mode="Unavailable",
            persisted_mode="Unknown",
            ssid="--",
            ap_status="Unavailable",
            connected_clients="Unavailable",
            ip_addresses="--",
            default_route="--",
            internet_available=None,
            internet_detail="Unable to locate cameraq-mode",
            hostname=socket.gethostname(),
            url="Unavailable",
            error="cameraq-mode is not installed",
        )

    result = run_capture([command, "status"], timeout=30)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "status command failed"
        return WifiSnapshot(
            mode="Unavailable",
            persisted_mode="Unknown",
            ssid="--",
            ap_status="Unavailable",
            connected_clients="Unavailable",
            ip_addresses="--",
            default_route="--",
            internet_available=None,
            internet_detail=detail,
            hostname=socket.gethostname(),
            url="Unavailable",
            error=detail,
        )

    status = _parse_status(result.stdout)
    mode = status.get("Detected mode", "Unknown / Misconfigured")
    persisted = _read_text(DESIRED_MODE_FILE)
    persisted_label = {
        "dev": "SpatialQ (development)",
        "field": "cameraQ (field)",
    }.get(persisted or "", persisted or "Unknown")
    internet_detail = status.get("Internet connectivity", "Unknown")
    if internet_detail == "Yes":
        internet: bool | None = True
    elif internet_detail.startswith("No"):
        internet = False
    else:
        internet = None

    transition_state = _read_state(TRANSITION_STATE_FILE)
    rollback_state = _read_state(ROLLBACK_STATE_FILE)
    transition = None
    if transition_state:
        requested = transition_state.get("REQUESTED_MODE", "unknown")
        transition = f"Switching to {requested}"
    rollback = None
    if rollback_state.get("ARMED") == "yes":
        target = rollback_state.get("TARGET_MODE", "unknown")
        rollback = f"Armed; target is {target}"

    if mode == "Field":
        url = FIELD_URL
    elif mode == "Development":
        url = DEVELOPMENT_URL
    elif mode == "Transitioning":
        url = "Temporarily unavailable while switching"
    else:
        url = "Unavailable until Wi-Fi mode is consistent"

    return WifiSnapshot(
        mode=mode,
        persisted_mode=persisted_label,
        ssid=status.get("SSID", "--"),
        ap_status=_runtime_ap_status(mode),
        connected_clients=_connected_clients(mode),
        ip_addresses=_ip_addresses(status.get("IPv4 address", "--")),
        default_route=status.get("Default route", "--"),
        internet_available=internet,
        internet_detail=internet_detail,
        hostname=socket.gethostname(),
        url=url,
        transition=transition,
        rollback=rollback,
    )


def wifi_status(_arguments: argparse.Namespace) -> int:
    snapshot = collect_wifi_status()
    print("cameraQ Wi-Fi\n")
    print(f"Current mode: {snapshot.mode}")
    print(f"Persisted mode: {snapshot.persisted_mode}")
    print(f"SSID: {snapshot.ssid}")
    print(f"Access point: {snapshot.ap_status}")
    print(f"Connected clients: {snapshot.connected_clients}")
    print(f"IP addresses: {snapshot.ip_addresses}")
    print(f"Default route: {snapshot.default_route}")
    if snapshot.field_mode and snapshot.internet_available is not True:
        print("Internet: Offline (expected in cameraQ field mode)")
    elif snapshot.development_mode and snapshot.internet_available is not True:
        print(f"Internet: Unavailable (unexpected in SpatialQ mode; {snapshot.internet_detail})")
    elif snapshot.internet_available is True:
        print("Internet: Available")
    else:
        print(f"Internet: {snapshot.internet_detail}")
    print(f"Hostname: {snapshot.hostname}")
    print(f"cameraQ URL: {snapshot.url}")
    if snapshot.transition:
        print(f"Transition: {snapshot.transition}")
    if snapshot.rollback:
        print(f"Rollback: {snapshot.rollback}")
    if snapshot.error:
        print(f"\nError: {snapshot.error}")
    return 1 if snapshot.unhealthy else 0


def _switch(target: str) -> int:
    command = _mode_command()
    if command is None:
        print("cameraq-mode is not installed; Wi-Fi was not changed.")
        return 1

    if target == "field":
        print("Switching to cameraQ field mode...\n")
        print("Your SSH session will disconnect.\n")
        print("Reconnect:\n")
        print("SSID: cameraQ")
        print("Password: cameraQ123\n")
        print("Open:\n")
        print(f"{FIELD_URL}\n")
    else:
        print("Switching to SpatialQ...\n")
        print("Your SSH session will disconnect.\n")
        print("Reconnect:\n")
        print("ssh pbrewer@cameraq.local\n")
        print("Open:\n")
        print(f"{DEVELOPMENT_URL}\n")
        print(
            "If validation fails, the cameraQ hotspot will automatically return "
            "after approximately 60 seconds.\n"
        )

    print("Proposed changes:\n")
    sys.stdout.flush()
    validation_status = run_passthrough([command, target, "--dry-run"])
    if validation_status != 0:
        print("\nValidation failed. Wi-Fi was not changed.")
        return validation_status

    print("\n✓ Validation passed.\n")
    print("Switching...\n")
    sys.stdout.flush()
    transition = privileged([command, target])
    if transition is None:
        print("sudo is required for the Wi-Fi transition, but it is not installed.")
        return 1
    return run_passthrough(transition)


def wifi_cameraq(_arguments: argparse.Namespace) -> int:
    return _switch("field")


def wifi_spatialq(_arguments: argparse.Namespace) -> int:
    return _switch("dev")


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("wifi", "cameraq"),
            description="Switch to standalone cameraQ field mode.",
            handler=wifi_cameraq,
            help_text="Validate, then delegate the field transition to cameraq-mode.",
            privilege="transition only",
            category="network",
        ),
        CommandSpec(
            path=("wifi", "spatialq"),
            description="Switch to the SpatialQ development network.",
            handler=wifi_spatialq,
            help_text="Validate, then delegate the development transition to cameraq-mode.",
            privilege="transition only",
            category="network",
        ),
        CommandSpec(
            path=("wifi", "status"),
            description="Show current network status.",
            handler=wifi_status,
            help_text="Enhance the read-only cameraq-mode status report.",
            privilege="none",
            category="network",
        ),
    )
