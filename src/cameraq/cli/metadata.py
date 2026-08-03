from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Callable


Handler = Callable[[argparse.Namespace], int]
ArgumentConfigurer = Callable[[argparse.ArgumentParser], None]


@dataclass(frozen=True)
class ReferenceLine:
    invocation: str
    description: str


@dataclass(frozen=True)
class CommandSpec:
    path: tuple[str, ...]
    description: str
    handler: Handler
    help_text: str
    privilege: str
    category: str
    configure_arguments: ArgumentConfigurer | None = None
    reference_lines: tuple[ReferenceLine, ...] = ()

    @property
    def invocation(self) -> str:
        return "cameraq " + " ".join(self.path)

    def references(self) -> tuple[ReferenceLine, ...]:
        if self.reference_lines:
            return self.reference_lines
        return (ReferenceLine(self.invocation, self.description),)


@dataclass(frozen=True)
class GroupSpec:
    path: tuple[str, ...]
    description: str

