from __future__ import annotations

from cameraq.cli import exposure, git, logs, reference, service, status, wifi
from cameraq.cli.metadata import CommandSpec, GroupSpec


GROUPS = (
    GroupSpec(("wifi",), "Manage cameraQ Wi-Fi modes."),
    GroupSpec(("git",), "Developer repository commands."),
)

COMMANDS: tuple[CommandSpec, ...] = (
    *status.commands(),
    *exposure.commands(),
    *wifi.commands(),
    *service.commands(),
    *logs.commands(),
    *git.commands(),
    *reference.commands(),
)
