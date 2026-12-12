"""Print where the files bundled with this installation are."""

from __future__ import annotations

import argparse
from pathlib import Path
import sysconfig
from typing import Optional

from wolf.paths import builtin_flow_root
from wolf.resources import data_path
from wolf.shell import integration_path

_SOURCE_TREE = Path(__file__).resolve().parents[3]


def _shared(relative: str, source_relative: str) -> Optional[Path]:
    """A file installed under the Python data directory, or, from a source
    checkout, where it lives in the tree."""
    installed = Path(sysconfig.get_path("data")) / relative
    if installed.exists():
        return installed
    in_tree = _SOURCE_TREE / source_relative
    return in_tree if in_tree.exists() else None


def bundled_locations() -> list[tuple[str, Optional[Path]]]:
    try:
        flow: Optional[Path] = builtin_flow_root("cadence-genus")
    except FileNotFoundError:
        flow = None
    return [
        ("runtime", data_path("bin")),
        ("flow:cadence-genus", flow),
        ("registry", data_path("registry")),
        ("shell:bash", integration_path("bash")),
        ("shell:zsh", integration_path("zsh")),
        ("man", _shared("share/man/man1/wolf.1", "docs/man/wolf.1")),
        ("tldr", _shared("share/wolf/tldr/wolf.md", "docs/tldr/wolf.md")),
        ("skills", _shared("share/wolf/skills", "skills")),
    ]


def command_paths(_args: argparse.Namespace) -> int:
    for name, location in bundled_locations():
        print(f"{name}\t{location if location is not None and Path(location).exists() else '(not found)'}")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "paths", help="print where the files bundled with this installation are (tab-separated)",
    )
    parser.set_defaults(handler=command_paths, suppress_ui=True)
