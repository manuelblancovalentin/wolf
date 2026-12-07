"""Shared terminal presentation for the installed WOLF CLI."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, Optional

from rich.console import Console
from rich.table import Table
from rich.text import Text


WOLF_PURPLE = "#ad4ce5"

WOLF_HEADER = """\
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░██╗░░░░░░░██╗░█████╗░██╗░░░░░███████╗░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░██║░░██╗░░██║██╔══██╗██║░░░░░██╔════╝░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░╚██╗████╗██╔╝██║░░██║██║░░░░░█████╗░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░████╔═████║░██║░░██║██║░░░░░██╔══╝░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░╚██╔╝░╚██╔╝░╚█████╔╝███████╗██║░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░░╚═╝░░░╚═╝░░░╚════╝░╚══════╝╚═╝░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"""

ENV_HEADER = """\
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░░░░░░░░░░░██╗░░░░░░░██╗░█████╗░██╗░░░░░███████╗░░░███████╗███╗░░██╗██╗░░░██╗░░░░░░░░░░
░░░░░░░░░░░░░██║░░██╗░░██║██╔══██╗██║░░░░░██╔════╝░░░██╔════╝████╗░██║██║░░░██║░░░░░░░░░░
░░░░░░░░░░░░░╚██╗████╗██╔╝██║░░██║██║░░░░░█████╗░░░░░█████╗░░██╔██╗██║╚██╗░██╔╝░░░░░░░░░░
░░░░░░░░░░░░░░████╔═████║░██║░░██║██║░░░░░██╔══╝░░░░░██╔══╝░░██║╚████║░╚████╔╝░░░░░░░░░░░
░░░░░░░░░░░░░░╚██╔╝░╚██╔╝░╚█████╔╝███████╗██║░░░░░██╗███████╗██║░╚███║░░╚██╔╝░░░░░░░░░░░░
░░░░░░░░░░░░░░░╚═╝░░░╚═╝░░░╚════╝░╚══════╝╚═╝░░░░░╚═╝╚══════╝╚═╝░░╚══╝░░░╚═╝░░░░░░░░░░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"""

PROCESS_HEADER = """\
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
░░░██╗░░░░░░░██╗░█████╗░██╗░░░░░███████╗░░░██████╗░██████╗░░█████╗░░█████╗░███████╗░██████╗░██████╗░░░
░░░██║░░██╗░░██║██╔══██╗██║░░░░░██╔════╝░░░██╔══██╗██╔══██╗██╔══██╗██╔══██╗██╔════╝██╔════╝██╔════╝░░░
░░░╚██╗████╗██╔╝██║░░██║██║░░░░░█████╗░░░░░██████╔╝██████╔╝██║░░██║██║░░╚═╝█████╗░░╚█████╗░╚█████╗░░░░
░░░░████╔═████║░██║░░██║██║░░░░░██╔══╝░░░░░██╔═══╝░██╔══██╗██║░░██║██║░░██╗██╔══╝░░░╚═══██╗░╚═══██╗░░░
░░░░╚██╔╝░╚██╔╝░╚█████╔╝███████╗██║░░░░░██╗██║░░░░░██║░░██║╚█████╔╝╚█████╔╝███████╗██████╔╝██████╔╝░░░
░░░░░╚═╝░░░╚═╝░░░╚════╝░╚══════╝╚═╝░░░░░╚═╝╚═╝░░░░░╚═╝░░╚═╝░╚════╝░░╚════╝░╚══════╝╚═════╝░╚═════╝░░░░
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"""

_HEADERS = {
    "wolf": WOLF_HEADER,
    "env": ENV_HEADER,
    "process": PROCESS_HEADER,
}

console = Console()
error_console = Console(stderr=True)


def _banner_text(value: str) -> Text:
    rendered = Text(value)
    rendered.highlight_regex("░+", style=WOLF_PURPLE)
    return rendered


def fitted_banner(value: str, width: int) -> Text:
    """`value` cut to `width` columns by trimming its fill equally on
    both sides, so the letters stay whole and centred; a one-line title
    when the letters themselves do not fit. A banner that already fits
    is returned as it is."""
    lines = value.split("\n")
    if width >= max(len(line) for line in lines):
        return _banner_text(value)
    letters = [
        (len(line) - len(line.lstrip("░")), len(line.rstrip("░")))
        for line in lines if line.strip("░")
    ]
    left = min((first for first, _ in letters), default=0)
    right = max((end for _, end in letters), default=0)
    if width < right - left or not letters:
        return Text("WOLF", style=f"bold {WOLF_PURPLE}", justify="center")
    start = max(left - (width - (right - left)) // 2, 0)
    return _banner_text("\n".join(line[start:start + width].ljust(width, "░") for line in lines))


def header(kind: str = "wolf", section_title: Optional[str] = None) -> None:
    """Print a command-appropriate WOLF banner and optional section band."""
    console.print(_banner_text(_HEADERS.get(kind, WOLF_HEADER)), soft_wrap=True)
    if section_title:
        console.print(Text(f" {section_title} ", style="bold white on blue"))


def success(message: object) -> None:
    console.print(
        Text(" ➤ [OK]", style="bold green"),
        "-",
        Text(str(message)),
        soft_wrap=True,
    )


def info(message: object) -> None:
    console.print(
        Text(" ➤ [INFO]", style="bold yellow"),
        "-",
        Text(str(message)),
        soft_wrap=True,
    )


def error(message: object) -> None:
    error_console.print(
        Text(" [ERROR]", style="bold red"),
        "-",
        Text(str(message)),
        soft_wrap=True,
    )


def entry(value: object) -> None:
    console.print(
        Text(" ➤", style="bold"),
        Text(str(value), style="yellow"),
        soft_wrap=True,
    )


def key_value(key: object, value: object) -> None:
    line = Text("  ")
    line.append(str(key), style="bold blue")
    line.append(": ")
    line.append(str(value))
    console.print(line, soft_wrap=True)


def table(title: str, columns: list, rows: list) -> None:
    """Print a compact bordered table -- the concise alternative to a long
    run of key_value lines for data that's naturally rows/columns (e.g. one
    row per metal stack / track-vth combo), instead of repeating the same
    key prefix once per line."""
    rendered = Table(title=title, title_style="bold blue", header_style="bold blue", border_style=WOLF_PURPLE)
    for column in columns:
        rendered.add_column(str(column))
    for row in rows:
        rendered.add_row(*(str(value) for value in row))
    console.print(rendered)


def section(title: str) -> None:
    """Print a bold banded section title, e.g. within a pre-run summary."""
    console.print(Text(f" {title} ", style="bold white on blue"), soft_wrap=True)


@contextmanager
def status(message: str) -> Iterator[None]:
    """A spinner for a slow, blocking step with nothing to print yet --
    resolving an environment, say, which checksums every input file's
    real content and can take a real, visible moment on a library-heavy
    PDK. Without this the terminal just sits silent after the banner,
    indistinguishable from having hung. Degrades to no visible animation
    (not an error) on a non-interactive terminal, the same as Rich's own
    Console.status already does."""
    with console.status(Text(f" {message}", style="bold yellow"), spinner="dots"):
        yield


def confirm(prompt: str, *, assume_yes: bool = False) -> bool:
    """Ask the user to proceed, honoring an already-affirmed -y/--yes flag."""
    if assume_yes:
        return True
    line = Text()
    line.append(" ", style="bold red")
    line.append(prompt, style="bold red")
    line.append(" ")
    line.append("[y/N]: ", style="bold yellow")
    console.print(line, end="", soft_wrap=True)
    try:
        reply = input()
    except EOFError:
        reply = ""
    return reply.strip().lower() in ("y", "yes")
