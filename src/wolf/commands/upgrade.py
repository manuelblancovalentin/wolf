"""Report whether a newer `wolf-eda` release exists; never install it."""

from __future__ import annotations

import argparse

from wolf import ui
from wolf.upgrade import UpgradeError, check_latest, install_commands


def command_upgrade(_args: argparse.Namespace) -> int:
    try:
        report = check_latest()
    except UpgradeError as error:
        ui.error(str(error))
        return 1
    if not report.is_newer:
        ui.success(f"wolf {report.installed} is already the latest release ({report.latest}).")
        return 0
    ui.info(f"A newer release is available: {report.installed} -> {report.latest}.")
    pipx, pip = install_commands(report.latest)
    ui.info("WOLF does not install itself. To install that version exactly, run one of:")
    ui.entry(f"{pipx}    (a personal pipx install)")
    ui.entry(f"{pip}    (a Python environment)")
    ui.info("A shared installation is upgraded by its administrator, one version at a time.")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "upgrade", help="report whether a newer wolf release exists on PyPI (never installs)",
    )
    # Accepted so scripts written for the older command keep working; the
    # command only reports now.
    parser.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)
    parser.set_defaults(handler=command_upgrade, ui_kind="wolf", ui_section="Upgrade")
