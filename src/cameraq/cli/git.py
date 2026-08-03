from __future__ import annotations

import argparse
from pathlib import Path

from cameraq.cli.common import CommandResult, repository_location, run_capture
from cameraq.cli.metadata import CommandSpec


def _git(repository: Path, *arguments: str, timeout: float | None = 30) -> CommandResult:
    return run_capture(["git", *arguments], cwd=repository, timeout=timeout)


def _report_failure(action: str, result: CommandResult) -> int:
    detail = result.stderr.strip() or result.stdout.strip() or "unknown Git error"
    print(f"✗ {action} failed:\n{detail}")
    return result.returncode or 1


def git_update(_arguments: argparse.Namespace) -> int:
    repository = repository_location()
    if repository is None:
        print("Unable to locate the cameraQ repository.")
        return 1

    branch_result = _git(repository, "branch", "--show-current")
    current_result = _git(repository, "rev-parse", "--short", "HEAD")
    if branch_result.returncode != 0:
        return _report_failure("Reading branch", branch_result)
    if current_result.returncode != 0:
        return _report_failure("Reading current commit", current_result)
    branch = branch_result.stdout.strip() or "(detached HEAD)"
    previous = current_result.stdout.strip()

    print(f"Repository:\n{repository}\n")
    print(f"Branch:\n{branch}\n")
    print(f"Current:\n{previous}\n")

    modifications = _git(
        repository,
        "status",
        "--porcelain",
        "--untracked-files=no",
    )
    if modifications.returncode != 0:
        return _report_failure("Checking local modifications", modifications)
    if modifications.stdout.strip():
        print("✗ Refusing update because tracked local modifications are present.")
        print("\nCommit or stash them, then run cameraq git update again.")
        return 1
    if branch == "(detached HEAD)":
        print("✗ Refusing update while the repository is in detached HEAD state.")
        return 1

    print("Fetching...\n")
    fetched = _git(repository, "fetch", timeout=120)
    if fetched.returncode != 0:
        return _report_failure("Fetch", fetched)

    print("Updating...\n")
    pulled = _git(repository, "pull", "--ff-only", timeout=120)
    if pulled.returncode != 0:
        return _report_failure("Fast-forward update", pulled)

    new_result = _git(repository, "rev-parse", "--short", "HEAD")
    if new_result.returncode != 0:
        return _report_failure("Reading updated commit", new_result)
    current = new_result.stdout.strip()
    print(f"Previous commit: {previous}")
    print(f"New commit: {current}\n")
    if current == previous:
        print("✓ Repository already current")
    else:
        print("✓ Repository updated")
    print("\nRestart not performed.\n")
    print("Run:\n")
    print("cameraq restart")
    return 0


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("git", "update"),
            description="Update the local repository with a fast-forward pull.",
            handler=git_update,
            help_text="Fetch and fast-forward the cameraQ checkout without restarting.",
            privilege="none",
            category="developer",
        ),
    )

