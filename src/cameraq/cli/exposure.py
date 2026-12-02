from __future__ import annotations

import argparse
import json
import math
import urllib.error
import urllib.request
from typing import Any

from cameraq.cli.common import APPLICATION_BASE_URL
from cameraq.cli.metadata import CommandSpec, ReferenceLine


def configure_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "exposure",
        nargs="?",
        metavar="EXPOSURE",
        help='exposure in positive seconds, or "auto"',
    )


def _request(
    method: str,
    payload: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{APPLICATION_BASE_URL}/api/timelapse/exposure",
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            envelope = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            envelope = json.load(exc)
        except (OSError, ValueError):
            envelope = None
        if isinstance(envelope, dict) and isinstance(envelope.get("error"), dict):
            error = envelope["error"]
            return None, {
                "code": str(error.get("code") or "request_failed"),
                "message": str(error.get("message") or "Request failed."),
            }
        return None, {
            "code": "request_failed",
            "message": f"cameraQ returned HTTP {exc.code}.",
        }
    except (OSError, ValueError, urllib.error.URLError):
        return None, {
            "code": "application_unavailable",
            "message": "cameraQ application is unavailable.",
        }
    if not isinstance(envelope, dict) or envelope.get("ok") is not True:
        return None, {
            "code": "invalid_response",
            "message": "cameraQ returned an invalid response.",
        }
    data = envelope.get("data")
    if not isinstance(data, dict):
        return None, {
            "code": "invalid_response",
            "message": "cameraQ returned an invalid exposure response.",
        }
    return data, None


def _invalid_exposure() -> int:
    print("Invalid exposure.\n")
    print("Exposure must be:")
    print("  auto")
    print("  or")
    print("  positive seconds")
    return 2


def _parse_exposure(value: str) -> float | None:
    if value.strip().lower() == "auto":
        return 0.0
    try:
        selected = float(value)
    except ValueError:
        return None
    if not math.isfinite(selected) or selected <= 0:
        return None
    return selected


def _display_exposure(value: Any) -> str:
    try:
        selected = float(value)
    except (TypeError, ValueError):
        return "Unknown"
    if selected == 0:
        return "Auto"
    if selected < 0.1:
        return f"{selected:.4g} s"
    return f"{selected:.1f} s"


def _mission_label(data: dict[str, Any]) -> str:
    return str(data.get("mission_name") or data.get("mission_id") or "Unknown")


def _report_error(error: dict[str, str] | None) -> int:
    if error and error.get("code") == "no_active_mission":
        print("No active mission.\n")
        print("Exposure unchanged.")
        return 1
    if error and error.get("code") == "invalid_exposure":
        return _invalid_exposure()
    print((error or {}).get("message") or "Exposure request failed.")
    print("\nExposure unchanged.")
    return 1


def exposure(arguments: argparse.Namespace) -> int:
    requested = arguments.exposure
    if requested is None:
        data, error = _request("GET")
        if data is None:
            return _report_error(error)
        print("Current exposure:\n")
        mode = "Auto" if data.get("mode") == "auto" else "Manual"
        if data.get("adaptive_exposure"):
            mode = "Adaptive"
        print(f"Mode: {mode}")
        if mode == "Adaptive":
            actual = data.get("actual_exposure_seconds")
            print(f"Exposure: {actual:.4g} s" if actual else "Exposure: Unavailable")
        elif mode == "Manual":
            print(f"Exposure: {_display_exposure(data.get('exposure_time_seconds'))}")
        print(f"Mission: {_mission_label(data)}")
        return 0

    selected = _parse_exposure(requested)
    if selected is None:
        return _invalid_exposure()
    data, error = _request(
        "PUT",
        {"exposure_time_seconds": selected},
    )
    if data is None:
        return _report_error(error)

    if data.get("changed") is False:
        print("Exposure unchanged:\n")
        print(_display_exposure(data.get("exposure_time_seconds")))
    else:
        print("Exposure changed:\n")
        before = (
            "Adaptive" if data.get("overrode_adaptive")
            else _display_exposure(data.get("old_exposure_time_seconds"))
        )
        print(f"{before} -> {_display_exposure(data.get('exposure_time_seconds'))}")
    print(f"\nMission: {_mission_label(data)}")
    return 0


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("exposure",),
            description="Show or change the active mission exposure.",
            handler=exposure,
            help_text=(
                "Report the active mission exposure or set it to auto/positive seconds."
            ),
            privilege="none",
            category="mission",
            configure_arguments=configure_arguments,
            reference_lines=(
                ReferenceLine(
                    "cameraq exposure",
                    "Show the active mission exposure.",
                ),
                ReferenceLine(
                    "cameraq exposure auto",
                    "Use automatic exposure beginning with the next frame.",
                ),
                ReferenceLine(
                    "cameraq exposure SECONDS",
                    "Use a positive manual exposure beginning with the next frame.",
                ),
            ),
        ),
    )
