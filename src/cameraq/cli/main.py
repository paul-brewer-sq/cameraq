from __future__ import annotations

import argparse
from collections.abc import Sequence

from cameraq.cli.metadata import CommandSpec, GroupSpec
from cameraq.cli.registry import COMMANDS, GROUPS


def build_parser(
    commands: Sequence[CommandSpec] = COMMANDS,
    groups: Sequence[GroupSpec] = GROUPS,
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cameraq",
        description="Operate the cameraQ imaging appliance.",
    )
    group_metadata = {group.path: group for group in groups}
    parsers: dict[tuple[str, ...], argparse.ArgumentParser] = {(): parser}
    subparsers: dict[tuple[str, ...], argparse._SubParsersAction] = {
        (): parser.add_subparsers(dest="_command_0", metavar="COMMAND")
    }

    for command in commands:
        for depth, name in enumerate(command.path, start=1):
            path = command.path[:depth]
            if path in parsers:
                continue
            parent_path = path[:-1]
            is_leaf = depth == len(command.path)
            metadata = command if is_leaf else group_metadata[path]
            command_parser = subparsers[parent_path].add_parser(
                name,
                help=metadata.description,
                description=command.help_text if is_leaf else metadata.description,
            )
            parsers[path] = command_parser
            if is_leaf:
                if command.configure_arguments is not None:
                    command.configure_arguments(command_parser)
                command_parser.set_defaults(_handler=command.handler)
            else:
                subparsers[path] = command_parser.add_subparsers(
                    dest=f"_command_{depth}",
                    metavar="COMMAND",
                )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    handler = getattr(arguments, "_handler", None)
    if handler is None:
        parser.print_help()
        return 0
    return int(handler(arguments) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
