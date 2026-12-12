"""Print WOLF's shell integration so a startup file can evaluate it."""

from __future__ import annotations

import argparse
import sys

from wolf.shell import detect_shell, integration_text


def command_shell_init(args: argparse.Namespace) -> int:
    shell = args.shell or detect_shell()
    if shell is None:
        raise ValueError("cannot tell which shell this is; run: wolf shell-init bash  (or zsh)")
    sys.stdout.write(integration_text(shell))
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "shell-init", help="print the shell integration for a startup file to evaluate",
    )
    parser.add_argument("shell", nargs="?", choices=("bash", "zsh"), help="default: the current shell")
    # Output is shell code, so no banner: `eval "$(wolf shell-init bash)"`.
    parser.set_defaults(handler=command_shell_init, suppress_ui=True)
