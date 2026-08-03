from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


APPLICATION_BASE_URL = "http://127.0.0.1:8080"


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


def run_capture(
    arguments: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout: float | None = 10,
) -> CommandResult:
    try:
        result = subprocess.run(
            list(arguments),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(127, stderr=f"Command not found: {arguments[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, stderr=f"Command timed out: {arguments[0]}")
    except OSError as exc:
        return CommandResult(1, stderr=str(exc))
    return CommandResult(result.returncode, result.stdout, result.stderr)


def run_passthrough(
    arguments: Sequence[str],
    *,
    cwd: Path | None = None,
) -> int:
    try:
        return subprocess.run(list(arguments), cwd=cwd, check=False).returncode
    except FileNotFoundError:
        print(f"Command not found: {arguments[0]}")
        return 127
    except OSError as exc:
        print(f"Unable to run {arguments[0]}: {exc}")
        return 1


def privileged(arguments: Sequence[str]) -> list[str] | None:
    command = list(arguments)
    if os.geteuid() == 0:
        return command
    sudo = shutil.which("sudo")
    if sudo is None:
        return None
    return [sudo, *command]


def api_get(path: str, *, timeout: float = 2) -> Any | None:
    request = urllib.request.Request(
        f"{APPLICATION_BASE_URL}{path}",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (
        OSError,
        ValueError,
        urllib.error.HTTPError,
        urllib.error.URLError,
    ):
        return None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    return payload.get("data")


def repository_location() -> Path | None:
    candidates: list[Path] = []
    configured = os.environ.get("CAMERAQ_REPOSITORY")
    if configured:
        candidates.append(Path(configured))

    service = run_capture(
        ["systemctl", "show", "cameraq.service", "--property=WorkingDirectory", "--value"],
        timeout=2,
    )
    if service.returncode == 0 and service.stdout.strip():
        candidates.append(Path(service.stdout.strip()))

    candidates.extend((Path(__file__).resolve().parents[3], Path.cwd()))

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        result = run_capture(
            ["git", "-C", str(resolved), "rev-parse", "--show-toplevel"],
            timeout=3,
        )
        if result.returncode != 0:
            continue
        try:
            root = Path(result.stdout.strip()).resolve()
        except OSError:
            continue
        if root == resolved or resolved.is_relative_to(root):
            return root
    return None


def git_commit(repository: Path | None = None) -> str | None:
    root = repository or repository_location()
    if root is None:
        return None
    result = run_capture(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=root,
        timeout=3,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def format_bytes(value: int | float | None) -> str:
    if value is None:
        return "unavailable"
    amount = float(value)
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if abs(amount) < 1000 or unit == units[-1]:
            precision = 0 if unit in {"B", "KB", "MB", "GB"} else 1
            return f"{amount:.{precision}f} {unit}"
        amount /= 1000
    return f"{amount:.1f} TB"


def format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return "unavailable"
    remaining = max(0, int(seconds))
    days, remaining = divmod(remaining, 86400)
    hours, remaining = divmod(remaining, 3600)
    minutes, _seconds = divmod(remaining, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)

