"""Whether a run's own backend process is still alive, read from `/proc`
only -- no tool name is hardcoded anywhere here, so this is the same check
for a Cadence run or an ORFS one: a process counts as this run's own worker
when its own working directory (its `/proc/<pid>/cwd` symlink) resolves at
or under the run directory. This is how `wolf status`/`wolf monitor` tell a
stage that is genuinely still running from one whose flow.status record
says "running" because the tool that was updating it died without ever
writing a clean "failed" (a kill -9, an OOM kill, a crashed license
daemon) -- the latter is reported as "stalled", not "running".
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from typing import Iterator, NamedTuple, Optional

_DELETED_SUFFIX = " (deleted)"


class RunProcess(NamedTuple):
    pid: int
    start: float
    rss_gib: float
    command: str
    cwd: str
    orphaned: bool


def _boot_time() -> float:
    try:
        with open("/proc/stat", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("btime"):
                    return float(line.split()[1])
    except OSError:
        pass
    return 0.0


def _under(cwd: str, run_directory: Path) -> bool:
    try:
        resolved = Path(cwd).resolve()
    except OSError:
        return False
    return resolved == run_directory or resolved.is_relative_to(run_directory)


def run_processes(run_directory: Path) -> tuple[RunProcess, ...]:
    """Every process of the current user whose own working directory is at
    or under `run_directory`, read straight from `/proc`. A process whose
    `cwd` symlink carries the kernel's own " (deleted)" suffix -- the run
    directory was removed while it kept working there -- is still
    returned, flagged `orphaned=True`, rather than silently dropped."""
    run_directory = run_directory.resolve()
    boot = _boot_time()
    try:
        tick = os.sysconf("SC_CLK_TCK")
        page = os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        return ()
    me = os.getuid()
    found: list[RunProcess] = []
    try:
        pids = [name for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return ()
    for pid in pids:
        try:
            if os.stat(f"/proc/{pid}").st_uid != me:
                continue
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        orphaned = cwd.endswith(_DELETED_SUFFIX)
        cwd_path = cwd[: -len(_DELETED_SUFFIX)] if orphaned else cwd
        if not _under(cwd_path, run_directory):
            continue
        try:
            with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
                stat_line = handle.read()
            fields = stat_line[stat_line.rindex(")") + 2:].split()
            start = boot + int(fields[19]) / tick
            rss_gib = int(fields[21]) * page / (1024 ** 3)
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                command = handle.read().replace(b"\0", b" ").decode(errors="replace").strip()
        except (OSError, ValueError, IndexError):
            continue
        found.append(RunProcess(
            pid=int(pid), start=start, rss_gib=rss_gib,
            command=command or f"pid {pid}", cwd=cwd_path, orphaned=orphaned,
        ))
    return tuple(found)


def run_is_alive(run_directory: Path) -> bool:
    """True when at least one of the current user's own processes is
    still working in `run_directory` -- see `run_processes`."""
    return bool(run_processes(run_directory))


# ---------------------------------------------------------------------
# wolf.processes: the run's own record of the processes it started.
#
# One line per event, appended as it happens:
#
#     <event>|<unix time>|<pid>|<role>|<stage>|<key=value;key=value>
#
# `event` is "start" or "exit". `wolf run` writes one for itself and one
# pair per backend invocation (flowtool, say); the bundled Cadence flow
# writes a "start" line for each Innovus/Genus session from inside the
# tool. An exit line carries `code=<N>` or `signal=<NAME>`. Start lines
# may carry `log=<run-relative log path>`, and `cgroup`/`oom_kill` (the
# caller's cgroup and its OOM-kill count at that moment), which is how a
# later reader tells an OOM kill from any other.
# ---------------------------------------------------------------------

PROCESS_RECORD = "wolf.processes"

_SIGNAL_LINE = re.compile(rb"Exiting on (SIG[A-Z0-9]+)")
# A tool's own last words on a normal exit (Innovus, Genus).
_NORMAL_END = re.compile(rb'^--- Ending "[^"]+"|^Normal exit\.', re.MULTILINE)
_TAIL_BYTES = 16384


def _clean_field(value: object) -> str:
    return re.sub(r"[|;\n\r]", " ", str(value))


def record_process(
    run_directory: Path, event: str, pid: int, role: str, stage: str = "",
    **detail: object,
) -> None:
    """Append one event to the run's process record. Bookkeeping only:
    a write failure is ignored, never raised into a real run."""
    fields = ";".join(f"{key}={_clean_field(value)}" for key, value in detail.items() if value is not None)
    line = f"{_clean_field(event)}|{time.time():.3f}|{int(pid)}|{_clean_field(role)}|{_clean_field(stage)}|{fields}\n"
    try:
        with open(run_directory / PROCESS_RECORD, "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


def cgroup_oom_kills(pid: Optional[int] = None) -> tuple[Optional[str], Optional[int]]:
    """(cgroup v2 path, its OOM-kill count) for `pid` (default: this
    process), or (None, None) where that cannot be read. The count is
    the kernel's own `oom_kill` in the cgroup's `memory.events`."""
    try:
        with open(f"/proc/{pid or 'self'}/cgroup", encoding="ascii", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None, None
    path = next((line[3:] for line in lines if line.startswith("0::")), None)
    if path is None:
        return None, None
    return path, _oom_kill_count(path)


def _oom_kill_count(cgroup: str) -> Optional[int]:
    try:
        with open(f"/sys/fs/cgroup/{cgroup.lstrip('/')}/memory.events", encoding="ascii") as handle:
            for line in handle:
                name, _, value = line.partition(" ")
                if name == "oom_kill":
                    return int(value)
    except (OSError, ValueError):
        pass
    return None


def signal_name(returncode: int) -> Optional[str]:
    """"SIGKILL" for -9 (subprocess's convention), else None."""
    if returncode >= 0:
        return None
    try:
        return signal.Signals(-returncode).name
    except ValueError:
        return f"SIG{-returncode}"


class LogEnding(NamedTuple):
    """What the end of a log says about how its process ended."""
    normal: bool
    signal: Optional[str]
    modified: Optional[float]


def log_ending(path: Path) -> Optional[LogEnding]:
    """Read the tail of a tool or Flowtool log: a normal end marker, an
    `Exiting on SIG...` line, and when the log was last written. None
    when the log cannot be read."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(size - _TAIL_BYTES, 0))
            tail = handle.read()
        modified = os.stat(path).st_mtime
    except OSError:
        return None
    match = _SIGNAL_LINE.search(tail)
    return LogEnding(
        normal=bool(_NORMAL_END.search(tail)) or b"Flow ran to completion" in tail,
        signal=match.group(1).decode() if match else None,
        modified=modified,
    )


class ProcessInfo(NamedTuple):
    """One process of a run and how it ended.

    `state`: "running", "exited" (normal finish), "failed" (non-zero
    exit), or "killed" (gone without a normal finish). `signal` and
    `cause` ("oom-kill") are set when they can be known; `ended` is the
    exit time, or for a killed process its log's last write."""
    pid: int
    role: str
    stage: Optional[str]
    started: float
    ended: Optional[float]
    state: str
    exit_code: Optional[int] = None
    signal: Optional[str] = None
    cause: Optional[str] = None
    rss_gib: Optional[float] = None
    log: Optional[str] = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {"pid": self.pid, "tool": self.role, "state": self.state}
        if self.stage:
            result["stage"] = self.stage
        result["started"] = iso_time(self.started)
        if self.ended is not None:
            result["ended"] = iso_time(self.ended)
        for key in ("exit_code", "signal", "cause"):
            value = getattr(self, key)
            if value is not None:
                result[key] = value
        if self.rss_gib is not None:
            result["rss_gib"] = round(self.rss_gib, 2)
        return result


def iso_time(value: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_detail(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in text.split(";"):
        key, separator, value = item.partition("=")
        if separator and key:
            result[key.strip()] = value.strip()
    return result


def _live(pid: int, recorded: float) -> Optional[RunProcess]:
    """The live process `pid` when it is this user's and was already
    running when it was recorded (not a later process reusing the PID)."""
    boot = _boot_time()
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return None
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
            stat_line = handle.read()
        fields = stat_line[stat_line.rindex(")") + 2:].split()
        if fields[0] == "Z":
            return None
        start = boot + int(fields[19]) / os.sysconf("SC_CLK_TCK")
        rss_gib = int(fields[21]) * os.sysconf("SC_PAGE_SIZE") / (1024 ** 3)
    except (OSError, ValueError, IndexError):
        return None
    if start > recorded + 5:
        return None
    return RunProcess(pid=pid, start=start, rss_gib=rss_gib, command="", cwd="", orphaned=False)


def recorded_processes(run_directory: Path) -> list[ProcessInfo]:
    """Every process the run recorded in `wolf.processes`, oldest first,
    each with how it ended (see `ProcessInfo`). [] when the run has no
    record (it was started by an older WOLF)."""
    try:
        text = (run_directory / PROCESS_RECORD).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    entries: list[dict[str, object]] = []
    open_by_pid: dict[int, dict[str, object]] = {}
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) < 4:
            continue
        event = parts[0]
        try:
            when = float(parts[1])
            pid = int(parts[2])
        except ValueError:
            continue
        role = parts[3] or "process"
        stage = parts[4] if len(parts) > 4 and parts[4] else None
        detail = _parse_detail(parts[5]) if len(parts) > 5 else {}
        if event == "start":
            entry: dict[str, object] = {"pid": pid, "role": role, "stage": stage, "started": when, "detail": detail}
            entries.append(entry)
            open_by_pid[pid] = entry
        elif event == "exit" and pid in open_by_pid:
            entry = open_by_pid.pop(pid)
            entry["ended"] = when
            entry["exit"] = detail
    return [_classify(entry, entries, run_directory) for entry in entries]


def _classify(
    entry: dict[str, object], entries: list[dict[str, object]], run_directory: Path,
) -> ProcessInfo:
    pid = int(entry["pid"])
    role = str(entry["role"])
    started = float(entry["started"])
    detail: dict[str, str] = entry["detail"]  # type: ignore[assignment]
    log = _resolve_log(run_directory, detail.get("log") or None, started)
    parent = _enclosing(entry, entries)
    # A tool session records the flow it runs; the invocation it ran
    # under (one per stage) names the stage.
    stage = (parent.get("stage") if parent is not None else None) or entry.get("stage")
    base = dict(pid=pid, role=role, stage=stage, started=started, log=log)
    ending = log_ending(run_directory / log) if log else None
    if "exit" in entry:
        exit_detail: dict[str, str] = entry["exit"]  # type: ignore[assignment]
        ended = float(entry["ended"])
        cause = "oom-kill" if _oom_grew(detail, exit_detail.get("oom_kill")) else None
        if exit_detail.get("signal"):
            return ProcessInfo(**base, ended=ended, state="killed", signal=exit_detail["signal"], cause=cause)
        try:
            code = int(exit_detail.get("code", ""))
        except ValueError:
            code = None
        if code == 0:
            return ProcessInfo(**base, ended=ended, state="exited", exit_code=0)
        if ending is not None and ending.signal:
            return ProcessInfo(**base, ended=ended, state="killed", exit_code=code, signal=ending.signal, cause=cause)
        if cause:
            return ProcessInfo(**base, ended=ended, state="killed", exit_code=code, cause=cause)
        return ProcessInfo(**base, ended=ended, state="failed", exit_code=code)
    live = _live(pid, started)
    if live is not None:
        return ProcessInfo(**base, ended=None, state="running", rss_gib=live.rss_gib)
    # Gone with no exit record: its log, the invocation it ran under,
    # and the cgroup's OOM-kill count say how.
    if ending is not None and ending.normal:
        return ProcessInfo(**base, ended=ending.modified, state="exited")
    if parent is not None and "exit" in parent and parent["exit"].get("code") == "0":  # type: ignore[union-attr]
        return ProcessInfo(**base, ended=ending.modified if ending else float(parent["ended"]), state="exited")
    signal_seen = ending.signal if ending is not None else None
    if signal_seen is None and parent is not None:
        parent_log = parent["detail"].get("log")  # type: ignore[union-attr]
        parent_ending = log_ending(run_directory / parent_log) if parent_log else None
        if parent_ending is not None:
            signal_seen = parent_ending.signal
    oom = _oom_grew(detail, None) or any(
        _oom_grew(other["detail"], None) for other in entries if other is not entry  # type: ignore[arg-type]
    )
    return ProcessInfo(
        **base, ended=ending.modified if ending else None, state="killed",
        signal=signal_seen, cause="oom-kill" if oom else None,
    )


def _resolve_log(run_directory: Path, log: Optional[str], started: float) -> Optional[str]:
    """The log file a process really wrote. Cadence tools never
    overwrite a log: a second session asked for `x.log` writes `x.log1`,
    then `x.log2`, ... so the newest of those written since the process
    started is its own: the lowest-numbered one written since the
    process started."""
    if not log:
        return None
    path = run_directory / log
    candidates = [(0, path)]
    try:
        candidates += [
            (int(sibling.name[len(path.name):]), sibling) for sibling in path.parent.iterdir()
            if sibling.name.startswith(path.name) and sibling.name[len(path.name):].isdigit()
        ]
    except OSError:
        return log
    written = []
    for number, candidate in candidates:
        try:
            modified = candidate.stat().st_mtime
        except OSError:
            continue
        if modified >= started - 5:
            written.append((number, candidate))
    if not written:
        return log
    own = min(written)[1]
    try:
        return own.relative_to(run_directory).as_posix()
    except ValueError:
        return log


def _enclosing(entry: dict[str, object], entries: list[dict[str, object]]) -> Optional[dict[str, object]]:
    """The backend invocation (a recorded process with an exit record
    or still open) that was running when `entry` started."""
    if entry["detail"].get("kind") == "invocation" or entry["role"] == "wolf":  # type: ignore[union-attr]
        return None
    started = float(entry["started"])  # type: ignore[arg-type]
    best = None
    for other in entries:
        if other["detail"].get("kind") != "invocation":  # type: ignore[union-attr]
            continue
        if float(other["started"]) <= started and float(other.get("ended", float("inf"))) >= started:  # type: ignore[arg-type]
            best = other
    return best


def _oom_grew(start_detail: dict[str, str], later: Optional[str]) -> bool:
    """True when the cgroup recorded at start has more OOM kills now
    (or in `later`, a count recorded at exit) than it had then."""
    try:
        before = int(start_detail.get("oom_kill", ""))
    except ValueError:
        return False
    if later is not None:
        try:
            return int(later) > before
        except ValueError:
            return False
    cgroup = start_detail.get("cgroup")
    if not cgroup:
        return False
    now = _oom_kill_count(cgroup)
    return now is not None and now > before


def run_recorded_process(
    run_directory: Path, command: list[str], *, role: str, stage: str = "",
    cwd: Optional[Path] = None, log: Optional[str] = None,
) -> int:
    """Run `command` to completion like `subprocess.run`, recording its
    PID when it starts and its exit code or signal when it ends."""
    process = subprocess.Popen(command, cwd=cwd)
    cgroup, oom = cgroup_oom_kills()
    record_process(
        run_directory, "start", process.pid, role, stage,
        kind="invocation", log=log, cgroup=cgroup, oom_kill=oom,
    )
    try:
        process.wait()
    except BaseException:
        # Same as subprocess.run: never leave the child behind.
        process.kill()
        process.wait()
        record_process(
            run_directory, "exit", process.pid, role, stage,
            signal=signal_name(process.returncode) if isinstance(process.returncode, int) else None,
            code=process.returncode if isinstance(process.returncode, int) and process.returncode >= 0 else None,
        )
        raise
    returncode = process.returncode
    _, oom_after = cgroup_oom_kills()
    if isinstance(returncode, int) and returncode < 0:
        record_process(run_directory, "exit", process.pid, role, stage, signal=signal_name(returncode), oom_kill=oom_after)
    else:
        record_process(run_directory, "exit", process.pid, role, stage, code=returncode, oom_kill=oom_after)
    return returncode


@contextlib.contextmanager
def record_wolf_process(run_directory: Path, stage: str = "") -> Iterator[None]:
    """Record this `wolf run` process for the length of the block. A
    SIGTERM or SIGHUP (a closed terminal, a whole session being killed)
    is recorded before WOLF exits the way it would have without this."""
    pid = os.getpid()
    cgroup, oom = cgroup_oom_kills()
    record_process(run_directory, "start", pid, "wolf", stage, cgroup=cgroup, oom_kill=oom)
    previous: dict[int, object] = {}

    def on_signal(number: int, _frame: object) -> None:
        record_process(run_directory, "exit", pid, "wolf", stage, signal=signal.Signals(number).name)
        signal.signal(number, previous.get(number, signal.SIG_DFL))  # type: ignore[arg-type]
        os.kill(pid, number)

    for number in (signal.SIGTERM, signal.SIGHUP):
        try:
            previous[number] = signal.signal(number, on_signal)
        except (ValueError, OSError):
            pass  # Not the main thread: nothing to install.
    code: Optional[int] = 0
    try:
        yield
    except KeyboardInterrupt:
        record_process(run_directory, "exit", pid, "wolf", stage, signal="SIGINT")
        code = None
        raise
    except BaseException:
        record_process(run_directory, "exit", pid, "wolf", stage, code=1)
        code = None
        raise
    finally:
        for number, handler in previous.items():
            try:
                signal.signal(number, handler)  # type: ignore[arg-type]
            except (ValueError, OSError, TypeError):
                pass
        if code is not None:
            record_process(run_directory, "exit", pid, "wolf", stage, code=0)


def tool_name(command: str) -> str:
    """A short, path-free name for a live process from its command line:
    the executable's base name, or "wolf" for the WOLF CLI itself."""
    words = command.split()
    if not words:
        return "process"
    name = os.path.basename(words[0])
    if name.startswith("python") and len(words) > 1 and os.path.basename(words[1]) == "wolf":
        return "wolf"
    return name or "process"
