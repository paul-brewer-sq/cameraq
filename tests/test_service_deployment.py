from __future__ import annotations

import re
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SERVICE_TEMPLATE = PROJECT_ROOT / "deploy" / "cameraq.service"
INSTALLER = PROJECT_ROOT / "scripts" / "install-service.sh"


def test_systemd_unit_has_appliance_lifecycle_and_logging_settings() -> None:
    unit = SERVICE_TEMPLATE.read_text(encoding="utf-8")

    assert "WantedBy=multi-user.target" in unit
    assert "Restart=always" in unit
    assert "RestartSec=5s" in unit
    assert "KillSignal=SIGTERM" in unit
    assert "TimeoutStopSec=30s" in unit
    assert "StandardOutput=journal" in unit
    assert "StandardError=journal" in unit
    assert "Environment=CAMERAQ_CONSOLE_LOG_LEVEL=INFO" in unit
    assert "ExecStart=@CAMERAQ_ROOT@/run-cameraq.sh" in unit


def test_systemd_template_tokens_are_all_owned_by_the_installer() -> None:
    unit_tokens = set(re.findall(r"@[A-Z_]+@", SERVICE_TEMPLATE.read_text(encoding="utf-8")))
    installer = INSTALLER.read_text(encoding="utf-8")

    assert unit_tokens == {
        "@CAMERAQ_GROUP@",
        "@CAMERAQ_ROOT@",
        "@CAMERAQ_USER@",
    }
    assert all(token in installer for token in unit_tokens)


def test_service_installer_is_valid_posix_shell_and_has_help() -> None:
    subprocess.run(["sh", "-n", str(INSTALLER)], check=True)
    result = subprocess.run(
        ["sh", str(INSTALLER), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )

    assert "--user USER" in result.stdout
    assert "--no-start" in result.stdout
