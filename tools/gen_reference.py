#!/usr/bin/env python3
"""Generate docs/reference/cli.md from the real argument parser.

    python tools/gen_reference.py           # write the file
    python tools/gen_reference.py --check   # exit 1 if the file is out of date

The reference is the parser's own help for every command and subcommand, so it
cannot drift from the code. Output does not depend on the terminal width.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

os.environ["COLUMNS"] = "100"
os.environ["NO_COLOR"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wolf import __version__  # noqa: E402
from wolf.cli import build_parser  # noqa: E402

OUTPUT = ROOT / "docs" / "reference" / "cli.md"


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return {name: sub for name, sub in action.choices.items() if not name.startswith("_")}
    return {}


def _walk(parser: argparse.ArgumentParser, path: list[str], out: list[str]) -> None:
    for name, sub in sorted(_subparsers(parser).items()):
        words = path + [name]
        depth = min(len(words) + 1, 4)
        out.append(f"{'#' * depth} `{' '.join(words)}`\n")
        out.append("```text\n" + sub.format_help().rstrip() + "\n```\n")
        _walk(sub, words, out)


def render() -> str:
    parser = build_parser()
    parser.prog = "wolf"
    out = [
        "# Command-line reference\n",
        f"Generated from WOLF {__version__} by `tools/gen_reference.py`; do not edit by hand. "
        "For prose, see the [man page](../man/wolf.1) and [CLI](../CLI.md).\n",
        "## `wolf`\n",
        "```text\n" + parser.format_help().rstrip() + "\n```\n",
    ]
    _walk(parser, ["wolf"], out)
    return "\n".join(out).replace("usage: wolf ", "usage: wolf ").rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--check", action="store_true", help="fail if the generated file is out of date")
    options = arguments.parse_args(argv)
    text = render()
    if options.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != text:
            print(f"{OUTPUT.relative_to(ROOT)} is out of date; run: python tools/gen_reference.py", file=sys.stderr)
            return 1
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
