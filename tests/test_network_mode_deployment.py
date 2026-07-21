from __future__ import annotations

import re
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODE_SCRIPT = PROJECT_ROOT / "deploy" / "cameraq-mode"
INSTALLER = PROJECT_ROOT / "deploy" / "install-network-mode.sh"
VERIFIER = PROJECT_ROOT / "deploy" / "verify-network-mode.sh"
DEFAULT_CONFIG = PROJECT_ROOT / "deploy" / "network-mode.conf"
SYSTEMD_DIR = PROJECT_ROOT / "systemd"


def run_bash(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", *arguments],
        check=check,
        capture_output=True,
        text=True,
    )


def test_network_mode_shell_scripts_are_valid_and_document_commands() -> None:
    for script in (MODE_SCRIPT, INSTALLER, VERIFIER):
        run_bash("-n", str(script))

    help_result = run_bash(str(MODE_SCRIPT), "--help")
    assert "cameraq-mode verify" in help_result.stdout
    assert "cameraq-mode dev --dry-run" in help_result.stdout
    assert "cameraq-mode field --dry-run" in help_result.stdout


def test_default_network_mode_configuration_is_valid() -> None:
    result = run_bash(
        str(MODE_SCRIPT),
        "__validate-config",
        str(DEFAULT_CONFIG),
    )
    assert "Configuration is valid" in result.stdout


def test_network_mode_configuration_rejects_bad_timeout(tmp_path: Path) -> None:
    invalid_config = tmp_path / "network-mode.conf"
    invalid_config.write_text(
        DEFAULT_CONFIG.read_text(encoding="utf-8").replace(
            "DEV_TIMEOUT_SECONDS=60", "DEV_TIMEOUT_SECONDS=2"
        ),
        encoding="utf-8",
    )

    result = run_bash(
        str(MODE_SCRIPT),
        "__validate-config",
        str(invalid_config),
        check=False,
    )

    assert result.returncode == 3
    assert "between 10 and 600 seconds" in result.stderr


def test_dry_run_dispatches_only_to_read_only_verification() -> None:
    script = MODE_SCRIPT.read_text(encoding="utf-8")
    main_section = script[script.index("main() {") :]
    verify_section = script[
        script.index("verify_installation() {") : script.index("validate_dev_once() {")
    ]

    assert 'if [[ "$option" == --dry-run ]]' in main_section
    assert 'verify_installation "$command_name"' in main_section
    for forbidden in (
        "nmcli connection up",
        "nmcli connection down",
        "nmcli connection modify",
        "systemctl start",
        "systemctl restart",
        "systemd-run",
        "write_runtime_file",
        "mkdir -p",
        "rm -f",
    ):
        assert forbidden not in verify_section


def test_every_preflight_checks_both_transition_profiles() -> None:
    script = MODE_SCRIPT.read_text(encoding="utf-8")
    verify_section = script[
        script.index("verify_installation() {") : script.index("validate_dev_once() {")
    ]

    assert 'verify_profile "$DEV_CONNECTION" "Development"' in verify_section
    assert 'verify_profile "$FIELD_CONNECTION" "Field"' in verify_section
    assert 'verify_profile_details' in verify_section
    assert 'if [[ "$target" == all || "$target" == dev ]]' not in verify_section
    assert 'if [[ "$target" == all || "$target" == field ]]' not in verify_section


def test_preflight_probes_template_through_an_inactive_instance() -> None:
    script = MODE_SCRIPT.read_text(encoding="utf-8")

    assert 'verify_unit_loaded "${TRANSITION_UNIT_PREFIX}dev.service"' in script
    assert '"cameraq-network-transition@.service"' in script


def test_transition_uses_systemd_and_independent_rollback_timer() -> None:
    script = MODE_SCRIPT.read_text(encoding="utf-8")
    transition_unit = (
        SYSTEMD_DIR / "cameraq-network-transition@.service"
    ).read_text(encoding="utf-8")
    rollback_unit = (
        SYSTEMD_DIR / "cameraq-network-rollback.service"
    ).read_text(encoding="utf-8")

    assert "systemctl start \"$unit\"" in script
    assert "systemd-run --quiet --collect" in script
    assert '--on-active="${timeout_seconds}s"' in script
    assert "ConditionPathExists=/run/cameraq-network-mode/rollback.state" in rollback_unit
    assert "ExecStart=/usr/local/sbin/cameraq-mode __transition %i" in transition_unit
    assert "TimeoutStartSec=infinity" in transition_unit


def test_password_is_not_duplicated_in_runtime_assets() -> None:
    runtime_paths = [
        MODE_SCRIPT,
        DEFAULT_CONFIG,
        *SYSTEMD_DIR.glob("cameraq-network-*.service"),
    ]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in runtime_paths)

    assert "cameraQ123" not in combined
    assert not re.search(r"802-11-wireless-security\.psk\s*=", combined)
    assert "--show-secrets" in MODE_SCRIPT.read_text(encoding="utf-8")


def test_installer_preserves_profiles_configuration_and_active_network() -> None:
    installer = INSTALLER.read_text(encoding="utf-8")

    assert 'if [[ ! -e "$CONFIG_DESTINATION" ]]' in installer
    assert "No network mode was changed" in installer
    assert "nmcli connection up" not in installer
    assert "nmcli connection down" not in installer
    assert "nmcli connection modify" not in installer
    assert "systemctl enable cameraq-network-boot.service" in installer
    assert "systemctl enable --now" not in installer


def test_source_deployment_verifier_passes() -> None:
    result = run_bash(str(VERIFIER), "--source-only")
    assert result.returncode == 0
    assert "0 FAIL" in result.stdout
    assert "secret handling" in result.stdout
