from __future__ import annotations

import argparse
import time

from cameraq.cli.common import api_get, privileged, run_capture, run_passthrough
from cameraq.cli.metadata import CommandSpec


READINESS_TIMEOUT_SECONDS = 30
READINESS_POLL_SECONDS = 0.5


def _service_active() -> bool:
    result = run_capture(
        ["systemctl", "is-active", "--quiet", "cameraq.service"],
        timeout=3,
    )
    return result.returncode == 0


def _application_ready() -> bool:
    return api_get("/api/status", timeout=2) is not None


def wait_for_readiness(
    timeout: float = READINESS_TIMEOUT_SECONDS,
    poll_interval: float = READINESS_POLL_SECONDS,
) -> tuple[bool, bool]:
    deadline = time.monotonic() + timeout
    service_active = False
    application_ready = False
    while time.monotonic() < deadline:
        service_active = _service_active()
        if service_active:
            application_ready = _application_ready()
            if application_ready:
                break
        time.sleep(poll_interval)
    return service_active, application_ready


def restart(_arguments: argparse.Namespace) -> int:
    print("Restarting cameraQ...\n")
    command = privileged(["systemctl", "restart", "cameraq.service"])
    if command is None:
        print("✗ sudo is required to restart cameraQ, but it is not installed.")
        return 1
    status = run_passthrough(command)
    if status != 0:
        print("✗ Service restart failed.")
        return status

    service_active, application_ready = wait_for_readiness()
    if service_active:
        print("✓ Service active\n")
    else:
        print("✗ Service did not become active.\n")
    if application_ready:
        print("✓ Application ready")
    else:
        print("✗ Application did not become ready.")
    return 0 if service_active and application_ready else 1


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("restart",),
            description="Restart cameraQ and verify readiness.",
            handler=restart,
            help_text="Restart cameraq.service, wait for systemd, then probe the application.",
            privilege="service restart only",
            category="service",
        ),
    )

