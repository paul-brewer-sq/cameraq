from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cameraq.cli import exposure, git as git_command
from cameraq.cli import logs, service, status, wifi
from cameraq.cli.common import CommandResult, repository_location
from cameraq.cli.main import build_parser, main
from cameraq.cli.wifi import WifiSnapshot


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def healthy_application() -> dict:
    return {
        "version": "0.1.0",
        "timelapse": {"state": "not_started"},
        "active_mission": None,
    }


def healthy_wifi(*, field: bool = False, internet: bool = True) -> WifiSnapshot:
    return WifiSnapshot(
        mode="Field" if field else "Development",
        persisted_mode="cameraQ (field)" if field else "SpatialQ (development)",
        ssid="cameraQ" if field else "SpatialQ",
        ap_status="Active" if field else "Inactive (expected in SpatialQ mode)",
        connected_clients="0" if field else "Not applicable",
        ip_addresses="10.42.0.1/24" if field else "192.168.1.20/24",
        default_route="--" if field else "default via 192.168.1.1 dev wlan0",
        internet_available=internet,
        internet_detail="Yes" if internet else "No (no default route on wlan0)",
        hostname="cameraq",
        url="http://10.42.0.1" if field else "http://cameraq.local",
    )


def install_healthy_status_mocks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    wifi_snapshot: WifiSnapshot | None = None,
    camera_available: bool = True,
) -> None:
    responses = {
        "/api/status": healthy_application(),
        "/api/camera/status": {
            "available": camera_available,
            "backend": "picamera2",
            "model": "IMX477",
        },
        "/api/storage/status": {
            "supported": True,
            "free_bytes": 191_000_000_000,
            "warning": False,
        },
        "/api/system/status": {
            "hostname": "cameraq",
            "uptime_seconds": 90061,
            "memory_percent": 41.2,
            "cpu_temperature": {"supported": True, "value_c": 57},
            "power_status": {"supported": True, "clean": True},
        },
    }
    monkeypatch.setattr(status, "api_get", lambda path: responses[path])
    monkeypatch.setattr(status, "repository_location", lambda: PROJECT_ROOT)
    monkeypatch.setattr(status, "git_commit", lambda _repository: "abc1234")
    monkeypatch.setattr(status, "_service_state", lambda: "active")
    monkeypatch.setattr(
        status,
        "collect_wifi_status",
        lambda: wifi_snapshot or healthy_wifi(),
    )


def test_parser_and_reference_are_generated_from_registry(capsys) -> None:
    parser = build_parser()
    arguments = parser.parse_args(["wifi", "spatialq"])
    assert arguments._handler is wifi.wifi_spatialq

    assert main(["cli"]) == 0
    output = capsys.readouterr().out
    for invocation in (
        "cameraq status",
        "cameraq exposure",
        "cameraq exposure auto",
        "cameraq exposure SECONDS",
        "cameraq wifi cameraq",
        "cameraq wifi spatialq",
        "cameraq wifi status",
        "cameraq restart",
        "cameraq logs",
        "cameraq logs -n N",
        "cameraq logs -f",
        "cameraq git update",
        "cameraq cli",
    ):
        assert invocation in output


def test_argparse_help_still_works(capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    output = capsys.readouterr().out
    assert "Operate the cameraQ imaging appliance." in output
    assert "wifi" in output
    assert "git" in output


@pytest.mark.parametrize(
    ("data", "expected"),
    (
        (
            {
                "mode": "auto",
                "exposure_time_seconds": 0.0,
                "mission_name": "Sunset_2026-07-26",
            },
            ("Mode: Auto", "Mission: Sunset_2026-07-26"),
        ),
        (
            {
                "mode": "manual",
                "exposure_time_seconds": 10.0,
                "mission_name": "Sunset_2026-07-26",
            },
            (
                "Mode: Manual",
                "Exposure: 10.0 s",
                "Mission: Sunset_2026-07-26",
            ),
        ),
    ),
)
def test_exposure_reports_current_state(
    monkeypatch,
    capsys,
    data,
    expected,
) -> None:
    calls = []

    def request(method, payload=None):
        calls.append((method, payload))
        return data, None

    monkeypatch.setattr(exposure, "_request", request)

    assert main(["exposure"]) == 0
    assert calls == [("GET", None)]
    output = capsys.readouterr().out
    assert "Current exposure:" in output
    for text in expected:
        assert text in output


@pytest.mark.parametrize(
    ("argument", "selected", "old", "transition"),
    (
        ("auto", 0.0, 5.0, "5.0 s -> Auto"),
        ("5", 5.0, 0.0, "Auto -> 5.0 s"),
        ("10", 10.0, 0.0, "Auto -> 10.0 s"),
    ),
)
def test_exposure_updates_active_mission(
    monkeypatch,
    capsys,
    argument,
    selected,
    old,
    transition,
) -> None:
    calls = []

    def request(method, payload=None):
        calls.append((method, payload))
        return {
            "changed": True,
            "old_exposure_time_seconds": old,
            "exposure_time_seconds": selected,
            "mission_name": "Sunset_2026-07-26",
        }, None

    monkeypatch.setattr(exposure, "_request", request)

    assert main(["exposure", argument]) == 0
    assert calls == [
        ("PUT", {"exposure_time_seconds": selected}),
    ]
    output = capsys.readouterr().out
    assert "Exposure changed:" in output
    assert transition in output
    assert "Mission: Sunset_2026-07-26" in output


@pytest.mark.parametrize("value", ("0", "-1", "nope", "nan", "inf"))
def test_exposure_rejects_invalid_values_without_api_call(
    monkeypatch,
    capsys,
    value,
) -> None:
    monkeypatch.setattr(
        exposure,
        "_request",
        lambda *_args, **_kwargs: pytest.fail("API should not be called"),
    )

    assert main(["exposure", value]) == 2
    output = capsys.readouterr().out
    assert "Invalid exposure." in output
    assert "positive seconds" in output


def test_exposure_reports_no_active_mission(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        exposure,
        "_request",
        lambda *_args, **_kwargs: (
            None,
            {"code": "no_active_mission", "message": "No active mission."},
        ),
    )

    assert main(["exposure", "5"]) == 1
    output = capsys.readouterr().out
    assert "No active mission." in output
    assert "Exposure unchanged." in output


def test_status_reports_healthy_appliance(monkeypatch, capsys) -> None:
    install_healthy_status_mocks(monkeypatch)

    assert status.appliance_status(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "Version 0.1.0 (abc1234)" in output
    assert "✓ cameraQ service running" in output
    assert "✓ Camera detected (IMX477)" in output
    assert "Backend picamera2" in output
    assert "✓ Storage 191 GB free" in output
    assert "✓ Temperature 57°C" in output
    assert "✓ Power healthy" in output
    assert "✓ Wi-Fi mode SpatialQ" in output
    assert "✓ Internet available" in output
    assert "Mission: Idle" in output


def test_status_treats_field_mode_without_internet_as_healthy(
    monkeypatch, capsys
) -> None:
    install_healthy_status_mocks(
        monkeypatch,
        wifi_snapshot=healthy_wifi(field=True, internet=False),
    )

    assert status.appliance_status(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "✓ Wi-Fi mode cameraQ field" in output
    assert "✓ Internet offline (expected in field mode)" in output
    assert "cameraQ URL http://10.42.0.1" in output


def test_status_returns_failure_for_true_failures(monkeypatch, capsys) -> None:
    install_healthy_status_mocks(
        monkeypatch,
        wifi_snapshot=healthy_wifi(field=False, internet=False),
        camera_available=False,
    )

    assert status.appliance_status(argparse.Namespace()) == 1
    output = capsys.readouterr().out
    assert "✗ Camera not detected" in output
    assert "✗ Internet unavailable in SpatialQ mode" in output


def test_wifi_cameraq_validates_then_delegates_to_cameraq_mode(
    monkeypatch, capsys
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(wifi, "_mode_command", lambda: "/usr/local/sbin/cameraq-mode")
    monkeypatch.setattr(
        wifi,
        "run_passthrough",
        lambda command: calls.append(list(command)) or 0,
    )
    monkeypatch.setattr(wifi, "privileged", lambda command: ["sudo", *command])

    assert wifi.wifi_cameraq(argparse.Namespace()) == 0
    assert calls == [
        ["/usr/local/sbin/cameraq-mode", "field", "--dry-run"],
        ["sudo", "/usr/local/sbin/cameraq-mode", "field"],
    ]
    output = capsys.readouterr().out
    assert output.index("SSID: cameraQ") < output.index("Switching...")
    assert output.index("Password: cameraQ123") < output.index("Switching...")
    assert output.index("http://10.42.0.1") < output.index("Switching...")
    assert "✓ Validation passed." in output


def test_wifi_spatialq_preserves_delegate_exit_and_explains_rollback(
    monkeypatch, capsys
) -> None:
    calls: list[list[str]] = []
    statuses = iter((0, 5))
    monkeypatch.setattr(wifi, "_mode_command", lambda: "cameraq-mode")
    monkeypatch.setattr(
        wifi,
        "run_passthrough",
        lambda command: calls.append(list(command)) or next(statuses),
    )
    monkeypatch.setattr(wifi, "privileged", lambda command: ["sudo", *command])

    assert wifi.wifi_spatialq(argparse.Namespace()) == 5
    assert calls[0] == ["cameraq-mode", "dev", "--dry-run"]
    assert calls[1] == ["sudo", "cameraq-mode", "dev"]
    output = capsys.readouterr().out
    assert "ssh pbrewer@cameraq.local" in output
    assert "automatically return after approximately 60 seconds" in output
    assert output.index("ssh pbrewer@cameraq.local") < output.index("Switching...")


def test_wifi_does_not_transition_after_failed_dry_run(monkeypatch, capsys) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(wifi, "_mode_command", lambda: "cameraq-mode")
    monkeypatch.setattr(
        wifi,
        "run_passthrough",
        lambda command: calls.append(list(command)) or 3,
    )

    assert wifi.wifi_cameraq(argparse.Namespace()) == 3
    assert calls == [["cameraq-mode", "field", "--dry-run"]]
    assert "Wi-Fi was not changed" in capsys.readouterr().out


def test_wifi_status_enhances_authoritative_output(
    monkeypatch, tmp_path, capsys
) -> None:
    desired = tmp_path / "desired-mode"
    transition = tmp_path / "transition.state"
    rollback = tmp_path / "rollback.state"
    desired.write_text("field\n", encoding="utf-8")
    rollback.write_text("ARMED=yes\nTARGET_MODE=dev\n", encoding="utf-8")
    monkeypatch.setattr(wifi, "DESIRED_MODE_FILE", desired)
    monkeypatch.setattr(wifi, "TRANSITION_STATE_FILE", transition)
    monkeypatch.setattr(wifi, "ROLLBACK_STATE_FILE", rollback)
    monkeypatch.setattr(wifi, "_mode_command", lambda: "cameraq-mode")

    def fake_capture(command, **_kwargs):
        if command == ["cameraq-mode", "status"]:
            return CommandResult(
                0,
                "\n".join(
                    (
                        "Detected mode: Field",
                        "SSID: cameraQ",
                        "IPv4 address: 10.42.0.1/24",
                        "Default route: --",
                        "Internet connectivity: No (no default route on wlan0)",
                    )
                ),
            )
        if command[:3] == ["iw", "dev", "wlan0"] and command[-1] == "info":
            return CommandResult(0, "Interface wlan0\n\ttype AP\n")
        if command[:2] == ["systemctl", "is-active"]:
            return CommandResult(0, "active\n")
        if command[-2:] == ["station", "dump"]:
            return CommandResult(0, "Station aa:bb\nStation cc:dd\n")
        if command[:2] == ["ip", "-4"]:
            return CommandResult(0, "2: wlan0 inet 10.42.0.1/24 scope global wlan0\n")
        raise AssertionError(command)

    monkeypatch.setattr(wifi, "run_capture", fake_capture)

    snapshot = wifi.collect_wifi_status()
    assert snapshot.mode == "Field"
    assert snapshot.persisted_mode == "cameraQ (field)"
    assert snapshot.ap_status == "Active"
    assert snapshot.connected_clients == "2"
    assert snapshot.ip_addresses == "10.42.0.1/24"
    assert snapshot.rollback == "Armed; target is dev"
    assert snapshot.unhealthy is False

    monkeypatch.setattr(wifi, "collect_wifi_status", lambda: snapshot)
    assert wifi.wifi_status(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "Offline (expected in cameraQ field mode)" in output
    assert "cameraQ URL: http://10.42.0.1" in output
    assert "Rollback: Armed; target is dev" in output


def test_restart_waits_for_service_and_application(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        service,
        "privileged",
        lambda command: ["sudo", *command],
    )
    commands: list[list[str]] = []
    monkeypatch.setattr(
        service,
        "run_passthrough",
        lambda command: commands.append(list(command)) or 0,
    )
    monkeypatch.setattr(service, "wait_for_readiness", lambda: (True, True))

    assert service.restart(argparse.Namespace()) == 0
    assert commands == [["sudo", "systemctl", "restart", "cameraq.service"]]
    output = capsys.readouterr().out
    assert "✓ Service active" in output
    assert "✓ Application ready" in output


def test_readiness_wait_requires_http_application_probe(monkeypatch) -> None:
    active = iter((False, True, True))
    ready = iter((False, True))
    ticks = iter((0.0, 0.1, 0.2, 0.3, 0.4))
    monkeypatch.setattr(service, "_service_active", lambda: next(active))
    monkeypatch.setattr(service, "_application_ready", lambda: next(ready))
    monkeypatch.setattr(service.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(service.time, "sleep", lambda _seconds: None)

    assert service.wait_for_readiness(timeout=1, poll_interval=0) == (True, True)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    (
        (
            argparse.Namespace(lines=50, follow=False),
            ["journalctl", "-u", "cameraq.service", "-n", "50", "--no-pager"],
        ),
        (
            argparse.Namespace(lines=100, follow=True),
            ["journalctl", "-u", "cameraq.service", "-n", "100", "--no-pager", "-f"],
        ),
    ),
)
def test_logs_use_journalctl(monkeypatch, arguments, expected) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        logs,
        "run_passthrough",
        lambda command: calls.append(list(command)) or 0,
    )
    assert logs.show_logs(arguments) == 0
    assert calls == [expected]


def run_git(*arguments: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_update_operates_outside_repository(
    monkeypatch, tmp_path, capsys
) -> None:
    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    checkout = tmp_path / "cameraq"
    outside = tmp_path / "outside"
    outside.mkdir()
    run_git("init", "--bare", str(remote), cwd=tmp_path)
    run_git("init", "-b", "main", str(seed), cwd=tmp_path)
    run_git("config", "user.name", "cameraQ Tests", cwd=seed)
    run_git("config", "user.email", "cameraq@example.invalid", cwd=seed)
    (seed / "README").write_text("one\n", encoding="utf-8")
    run_git("add", "README", cwd=seed)
    run_git("commit", "-m", "initial", cwd=seed)
    run_git("remote", "add", "origin", str(remote), cwd=seed)
    run_git("push", "-u", "origin", "main", cwd=seed)
    run_git("symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)
    run_git("clone", str(remote), str(checkout), cwd=tmp_path)

    (seed / "README").write_text("two\n", encoding="utf-8")
    run_git("add", "README", cwd=seed)
    run_git("commit", "-m", "update", cwd=seed)
    run_git("push", cwd=seed)

    monkeypatch.chdir(outside)
    monkeypatch.setenv("CAMERAQ_REPOSITORY", str(checkout))
    assert repository_location() == checkout.resolve()
    assert git_command.git_update(argparse.Namespace()) == 0
    assert (checkout / "README").read_text(encoding="utf-8") == "two\n"
    output = capsys.readouterr().out
    assert f"Repository:\n{checkout.resolve()}" in output
    assert "✓ Repository updated" in output
    assert "Restart not performed." in output
    assert "cameraq restart" in output


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_update_refuses_tracked_modifications(
    monkeypatch, tmp_path, capsys
) -> None:
    repository = tmp_path / "cameraq"
    run_git("init", "-b", "main", str(repository), cwd=tmp_path)
    run_git("config", "user.name", "cameraQ Tests", cwd=repository)
    run_git("config", "user.email", "cameraq@example.invalid", cwd=repository)
    tracked = repository / "tracked"
    tracked.write_text("clean\n", encoding="utf-8")
    run_git("add", "tracked", cwd=repository)
    run_git("commit", "-m", "initial", cwd=repository)
    tracked.write_text("modified\n", encoding="utf-8")
    monkeypatch.setattr(git_command, "repository_location", lambda: repository)

    assert git_command.git_update(argparse.Namespace()) == 1
    assert "Refusing update" in capsys.readouterr().out


def test_python_module_startup_contract_still_has_server_options() -> None:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    result = subprocess.run(
        [sys.executable, "-m", "cameraq", "--help"],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "Run the cameraQ imaging appliance." in result.stdout
    assert "--mock" in result.stdout
    assert "--host" in result.stdout


def rendered_cli_launcher(tmp_path: Path) -> Path:
    template = (PROJECT_ROOT / "deploy" / "cameraq").read_text(encoding="utf-8")
    launcher = tmp_path / "cameraq-launcher"
    launcher.write_text(
        template.replace("@CAMERAQ_ROOT@", str(PROJECT_ROOT)),
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return launcher


@pytest.mark.parametrize("shadow_kind", ("module", "package"))
def test_cli_launcher_ignores_shadowing_from_caller_directory(
    tmp_path: Path,
    shadow_kind: str,
) -> None:
    launcher = rendered_cli_launcher(tmp_path)
    hostile_directory = tmp_path / "hostile"
    hostile_directory.mkdir()
    imported_marker = hostile_directory / "shadow-imported"
    hostile_source = (
        "from pathlib import Path\n"
        f"Path({str(imported_marker)!r}).write_text('imported', encoding='utf-8')\n"
        "raise RuntimeError('hostile cameraq shadow was imported')\n"
    )
    if shadow_kind == "module":
        (hostile_directory / "cameraq.py").write_text(
            hostile_source,
            encoding="utf-8",
        )
    else:
        hostile_package = hostile_directory / "cameraq"
        hostile_package.mkdir()
        (hostile_package / "__init__.py").write_text(
            hostile_source,
            encoding="utf-8",
        )

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(hostile_directory)
    result = subprocess.run(
        [str(launcher), "cli"],
        cwd=hostile_directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "cameraQ CLI" in result.stdout
    assert "cameraq status" in result.stdout
    assert not imported_marker.exists()
    assert "hostile cameraq shadow" not in result.stderr


def test_cli_launcher_works_from_home_tmp_and_outside_repository(
    tmp_path: Path,
) -> None:
    launcher = rendered_cli_launcher(tmp_path)
    outside_repository = tmp_path / "outside"
    outside_repository.mkdir()

    for working_directory in (
        PROJECT_ROOT.parent,
        Path("/tmp"),
        outside_repository,
    ):
        result = subprocess.run(
            [str(launcher), "--help"],
            cwd=working_directory,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{working_directory}: {result.stderr}"
        assert "Operate the cameraQ imaging appliance." in result.stdout


def test_cli_import_does_not_load_camera_or_web_runtime() -> None:
    audit = "\n".join(
        (
            "import sys",
            "sys.path.insert(0, sys.argv[1])",
            "import cameraq.cli.main",
            "forbidden = [",
            "    name for name in sys.modules",
            "    if name == 'picamera2'",
            "    or name.startswith('picamera2.')",
            "    or name == 'cameraq.runtime'",
            "    or name.startswith('cameraq.camera')",
            "]",
            "raise SystemExit(",
            "    'unexpected imports: ' + repr(forbidden) if forbidden else 0",
            ")",
        )
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", audit, str(PROJECT_ROOT / "src")],
        cwd=PROJECT_ROOT.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_cli_launcher_and_entry_point_preserve_module_startup() -> None:
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    launcher = (PROJECT_ROOT / "deploy" / "cameraq").read_text(encoding="utf-8")
    service_runner = (PROJECT_ROOT / "run-cameraq.sh").read_text(encoding="utf-8")

    assert 'cameraq = "cameraq.cli.main:main"' in pyproject
    assert "python3 -I -c" in launcher
    assert "sys.path.insert(0, sys.argv[1])" in launcher
    assert "main(sys.argv[2:])" in launcher
    assert "export PYTHONPATH=" not in launcher
    assert "python3 -m cameraq " in service_runner
