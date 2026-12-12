"""Locate and explicitly install WOLF's small shell integration."""

from __future__ import annotations

from pathlib import Path
import os
import shlex
import subprocess
import sys
import sysconfig

from wolf.resources import data_path


BEGIN = "# >>> WOLF shell integration >>>"
END = "# <<< WOLF shell integration <<<"


def integration_path(shell: str = "bash") -> Path:
    found = data_path(f"shell/wolf.{shell}")
    if found is not None:
        return found
    return Path(sysconfig.get_path("data")) / "share" / "wolf" / "shell" / f"wolf.{shell}"


def detect_shell() -> str | None:
    """Best-effort detection of the interactive parent shell."""
    candidates = []
    for variable in ("WOLF_SHELL", "ZSH_VERSION", "BASH_VERSION"):
        value = os.environ.get(variable)
        if value:
            candidates.append("zsh" if variable == "ZSH_VERSION" else
                              "bash" if variable == "BASH_VERSION" else Path(value).name)
    parent = os.getppid()
    try:
        process = subprocess.run(["ps", "-p", str(parent), "-o", "comm="],
                                 text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, check=False)
        if process.returncode == 0:
            candidates.insert(0, Path(process.stdout.strip()).name)
    except OSError:
        pass
    shell = os.environ.get("SHELL", "")
    candidates.append(Path(shell).name if shell else "")
    for candidate in candidates:
        if candidate in {"bash", "zsh"}:
            return candidate
    return None


def invoked_command() -> str | None:
    """The absolute path this `wolf` was started by, when it was started by
    a command named wolf (`wolf`, or a versioned `wolf-0.2.0`); None when
    run any other way, for example `python -m wolf.cli`."""
    name = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""
    if not (name == "wolf" or name.startswith("wolf-")):
        return None
    path = Path(os.path.abspath(sys.argv[0]))
    return str(path) if path.is_file() else None


def integration_text(shell: str, command: str | None = None) -> str:
    """The shell code that `wolf shell-init <shell>` prints. It calls the
    command that printed it by its full path, so a shell follows the version
    that was asked (a versioned install, an administrator's link) and not
    whichever `wolf` PATH lists first at that moment."""
    if shell not in {"bash", "zsh"}:
        raise ValueError("WOLF shell integration currently supports Bash and zsh")
    script = integration_path(shell)
    if not script.is_file():
        raise ValueError(f"WOLF {shell} integration is unavailable: {script}")
    text = script.read_text(encoding="utf-8")
    command = command or invoked_command()
    if command:
        text = text.replace('    command wolf "$@"', f'    {shlex.quote(command)} "$@"', 1)
    return text


def rc_block(shell: str) -> str:
    """What `wolf init` adds to a startup file: one line that asks the
    installed wolf for its integration, so it follows upgrades and never
    holds a path inside a Python environment."""
    return f'{BEGIN}\neval "$(command wolf shell-init {shell})"\n{END}\n'


def has_shell_integration(shell: str, rc_path: Path | None = None) -> bool:
    rc_path = (rc_path or Path.home() / (".bashrc" if shell == "bash" else ".zshrc")).expanduser()
    try:
        return BEGIN in rc_path.read_text(encoding="utf-8")
    except OSError:
        return False


def install_shell_integration(shell: str, rc_path: Path | None = None) -> bool:
    """Add the integration block to a startup file, or bring an older block
    (one that sourced a file by path) up to date. False when nothing changed."""
    if shell not in {"bash", "zsh"}:
        raise ValueError("WOLF shell integration currently supports Bash and zsh")
    rc_path = (rc_path or Path.home() / (".bashrc" if shell == "bash" else ".zshrc")).expanduser().resolve()
    block = rc_block(shell)
    existing = rc_path.read_text(encoding="utf-8") if rc_path.exists() else ""
    if BEGIN in existing:
        start = existing.index(BEGIN)
        end = existing.find(END, start)
        if end == -1:
            return False
        end += len(END) + (1 if existing[end + len(END):end + len(END) + 1] == "\n" else 0)
        if existing[start:end] == block:
            return False
        rc_path.write_text(existing[:start] + block + existing[end:], encoding="utf-8")
        return True
    rc_path.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not existing or existing.endswith("\n") else "\n"
    with rc_path.open("a", encoding="utf-8") as stream:
        stream.write(separator + block)
    return True


def install_bash_integration(rc_path: Path | None = None) -> bool:
    return install_shell_integration("bash", rc_path)
