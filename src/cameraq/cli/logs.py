from __future__ import annotations

import argparse

from cameraq.cli.common import run_passthrough
from cameraq.cli.metadata import CommandSpec, ReferenceLine


def _positive_line_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("line count must be an integer") from exc
    if count < 1:
        raise argparse.ArgumentTypeError("line count must be at least 1")
    return count


def configure_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-n",
        "--lines",
        type=_positive_line_count,
        default=50,
        help="number of recent lines to show (default: 50)",
    )
    parser.add_argument(
        "-f",
        "--follow",
        action="store_true",
        help="follow new log entries",
    )


def show_logs(arguments: argparse.Namespace) -> int:
    command = [
        "journalctl",
        "-u",
        "cameraq.service",
        "-n",
        str(arguments.lines),
        "--no-pager",
    ]
    if arguments.follow:
        command.append("-f")
    return run_passthrough(command)


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("logs",),
            description="Show recent cameraQ logs.",
            handler=show_logs,
            help_text="Read cameraq.service entries from the system journal.",
            privilege="none",
            category="service",
            configure_arguments=configure_arguments,
            reference_lines=(
                ReferenceLine("cameraq logs", "Show the last 50 log lines."),
                ReferenceLine("cameraq logs -n N", "Show the last N log lines."),
                ReferenceLine("cameraq logs -f", "Follow live logs."),
            ),
        ),
    )

