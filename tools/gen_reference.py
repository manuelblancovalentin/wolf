#!/usr/bin/env python3
"""Generate docs/reference/cli.md from the real argument parser.

    python tools/gen_reference.py           # write the file
    python tools/gen_reference.py --check   # exit 1 if the file is out of date

The reference lists every command and subcommand with its arguments, read from the parser, so it
cannot drift from the code. It does not use argparse's help formatter, whose layout differs between
Python versions, so the same text is produced on every supported Python.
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


def _text(value: str) -> str:
    return " ".join(str(value).split())


def _subparser_action(parser: argparse.ArgumentParser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    action = _subparser_action(parser)
    if action is None:
        return {}
    return {name: sub for name, sub in action.choices.items() if not name.startswith("_")}


def _help(parser: argparse.ArgumentParser, action: argparse.Action) -> str:
    text = action.help or ""
    if text == argparse.SUPPRESS:
        return ""
    try:
        text = text % dict(vars(action), prog=parser.prog)
    except (KeyError, TypeError, ValueError):
        pass
    return _text(text)


def _describe(parser: argparse.ArgumentParser) -> list[str]:
    """The parser's arguments as a Markdown list, independent of argparse's own help formatter,
    which changed its layout between Python versions."""
    lines = []
    if parser.description:
        lines += [_text(parser.description), ""]
    sub = _subparser_action(parser)
    positionals, options = [], []
    for action in parser._actions:
        if action is sub or action.help == argparse.SUPPRESS:
            continue
        if action.option_strings:
            names = ", ".join(f"`{o}`" for o in action.option_strings)
            if action.nargs != 0:
                names += f" `{action.metavar or action.dest.upper()}`"
            options.append((names, _help(parser, action), action))
        else:
            positionals.append((f"`{action.metavar or action.dest}`", _help(parser, action), action))
    for title, items in (("Arguments", positionals), ("Options", options)):
        if items:
            lines.append(f"**{title}**\n")
            for name, text, action in items:
                extra = f" (choices: {', '.join(map(str, action.choices))})" if action.choices else ""
                lines.append(f"- {name}: {text}{extra}".rstrip(": "))
            lines.append("")
    if sub is not None:
        helps = {choice.dest: _text(choice.help or "") for choice in sub._choices_actions}
        lines.append("**Commands**\n")
        for name in _subparsers(parser):
            lines.append(f"- `{name}`: {helps.get(name, '')}".rstrip(": "))
        lines.append("")
    return lines


def _walk(parser: argparse.ArgumentParser, path: list[str], out: list[str]) -> None:
    for name, sub in sorted(_subparsers(parser).items()):
        words = path + [name]
        out.append(f"{'#' * min(len(words) + 1, 4)} `{' '.join(words)}`\n")
        out += _describe(sub)
        _walk(sub, words, out)


def render() -> str:
    parser = build_parser()
    parser.prog = "wolf"
    out = [
        "# Command-line reference\n",
        f"Generated from WOLF {__version__} by `tools/gen_reference.py`; do not edit by hand. "
        "For prose, see the [man page](../man/wolf.1) and [CLI](../CLI.md).\n",
        "## `wolf`\n",
        *_describe(parser),
    ]
    _walk(parser, ["wolf"], out)
    return "\n".join(out).rstrip() + "\n"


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
