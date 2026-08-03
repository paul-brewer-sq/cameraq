from __future__ import annotations

import argparse

from cameraq.cli.metadata import CommandSpec


def show_reference(_arguments: argparse.Namespace) -> int:
    from cameraq.cli.registry import COMMANDS

    print("cameraQ CLI\n")
    for command in COMMANDS:
        for reference in command.references():
            print(reference.invocation)
            print(f"    {reference.description}\n")
    return 0


def commands() -> tuple[CommandSpec, ...]:
    return (
        CommandSpec(
            path=("cli",),
            description="Show the cameraQ command reference.",
            handler=show_reference,
            help_text="Print the concise appliance command cheat sheet.",
            privilege="none",
            category="help",
        ),
    )

