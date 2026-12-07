"""Shared human/JSON representation of a WOLF run's execution state."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
from typing import Any, Sequence

import yaml

from wolf.backend import get_backend
from wolf.commands.env import _environment_path


STATUS_SCHEMA = "wolf.status/v1"


@dataclass(frozen=True)
class StageResult:
    name: str
    status: str
    elapsed_seconds: float | None = None
    exit_code: int | None = None
    # Which run of the stage in this run directory this is, when the
    # backend reran it (2 for the first rerun); None for a first run.
    attempt: int | None = None
    # For a "killed" stage: what is known about how its process ended
    # (see `_termination`).
    termination: dict[str, Any] | None = None
    # The stage's final area (um²), setup/hold WNS and TNS (ps) and
    # failing endpoints, power (mW) and DRC violations, where reported.
    qor: dict[str, float] | None = None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"name": self.name, "status": self.status}
        if self.elapsed_seconds is not None:
            result["elapsed_seconds"] = self.elapsed_seconds
        if self.exit_code is not None:
            result["exit_code"] = self.exit_code
        if self.attempt is not None:
            result["attempt"] = self.attempt
        if self.termination is not None:
            result["termination"] = {
                key: value for key, value in self.termination.items() if key != "ended_unix"
            }
        if self.qor:
            result["qor"] = {
                name: int(value) if name.endswith(("_endpoints", "_violations")) else value
                for name, value in self.qor.items()
            }
        return result


@dataclass(frozen=True)
class RunStatus:
    run_directory: Path
    environment: str | None
    run_name: str
    backend: str
    state: str
    stages: tuple[StageResult, ...]
    metrics: dict[str, Any]
    failed_stage: str | None = None
    exit_code: int | None = None
    stalled_stage: str | None = None
    # Wall-clock time from the first stage's start to the last recorded
    # end (or to now while a stage runs), when the backend records
    # stage start/end times; None otherwise.
    wall_elapsed_seconds: float | None = None
    killed_stage: str | None = None
    # The run's processes (see wolf.process_watch): recorded ones with
    # how they ended, plus any live one working in the run directory.
    processes: tuple[dict[str, Any], ...] = ()

    @property
    def stage_seconds(self) -> float:
        """The sum of every stage's own elapsed time, the running stage
        included. Not the run's wall-clock time: gaps between stages
        are not counted."""
        return sum(stage.elapsed_seconds or 0 for stage in self.stages)

    def as_dict(self) -> dict[str, Any]:
        run = {
            "directory": str(self.run_directory), "name": self.run_name,
            "environment": self.environment, "backend": self.backend,
            "status": self.state,
        }
        if self.wall_elapsed_seconds is not None:
            run["elapsed_seconds"] = self.wall_elapsed_seconds
            run["elapsed_basis"] = "wall-clock"
        elif self.stage_seconds:
            run["elapsed_seconds"] = self.stage_seconds
            run["elapsed_basis"] = "sum-of-stages"
        if self.stage_seconds:
            run["stage_seconds"] = self.stage_seconds
        if self.failed_stage:
            run["failed_stage"] = self.failed_stage
        if self.exit_code is not None:
            run["exit_code"] = self.exit_code
        if self.stalled_stage:
            run["stalled_stage"] = self.stalled_stage
        if self.killed_stage:
            run["killed_stage"] = self.killed_stage
        if self.processes:
            run["processes"] = list(self.processes)
        return {"schema": STATUS_SCHEMA, "run": run,
                "stages": [stage.as_dict() for stage in self.stages],
                "metrics": self.metrics}


def load_resolved_manifest(run: Path) -> dict[str, Any]:
    """This run's own frozen `wolf.resolved.yaml`, or {} if it has none
    yet (e.g. only `wolf run --plan` has happened so far). Public so
    other readers of an existing run (see `wolf.snapshot`) share this
    one parse instead of re-implementing it."""
    path = run / "wolf.resolved.yaml"
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _latest_for_environment(name: str) -> Path | None:
    link = _environment_path(name) / "run.latest.d"
    if link.is_symlink() or link.is_dir():
        target = link.resolve()
        return target if target.is_dir() else None
    return None


def select_run(environment: str | None = None, selector: str | None = None) -> Path | None:
    if selector:
        candidate = Path(selector).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        candidate = candidate.resolve()
        if candidate.is_dir():
            return candidate
        if environment:
            link = _environment_path(environment) / "runs" / f"{selector}.d"
            if link.exists():
                return link.resolve()
        return None
    if not environment:
        return None
    return _latest_for_environment(environment)


def load_status(run_directory: Path, *, backend_hint: str | None = None) -> RunStatus:
    """`backend_hint` is for a caller that already knows the backend by
    other means -- a run too old to have its own `wolf.resolved.yaml`
    manifest (see `wolf.digest`'s backfill tool) -- and is used only
    when the manifest itself has no usable backend name; a run with its
    own real manifest is unaffected."""
    run = run_directory.expanduser().resolve()
    manifest = load_resolved_manifest(run)
    environment = manifest.get("environment")
    backend_data = manifest.get("backend", {})
    backend = backend_data.get("name") if isinstance(backend_data, dict) else None
    backend = backend or backend_hint or "unknown"
    expected = []
    try:
        expected = list(get_backend(backend).stages(run))
    except (ValueError, AttributeError, TypeError):
        pass
    recorded: dict[str, StageResult] = {}
    timing = run / "wolf.stage-results"
    if timing.is_file():
        for line in timing.read_text(encoding="utf-8").splitlines():
            parts = line.split("|")
            if len(parts) < 3:
                continue
            name, state, elapsed = parts[:3]
            try:
                elapsed_value = float(elapsed)
            except ValueError:
                elapsed_value = None
            exit_code = None
            if len(parts) > 3:
                try:
                    exit_code = int(parts[3])
                except ValueError:
                    pass
            recorded[name] = StageResult(name, state, elapsed_value, exit_code)
    inferred = {}
    try:
        inferred = dict(get_backend(backend).infer_stage_results(run))
    except (ValueError, AttributeError, OSError):
        pass
    metrics: dict[str, Any] = {}
    try:
        metrics = dict(get_backend(backend).extract_metrics(run))
    except (ValueError, OSError):
        pass
    # "stage_elapsed_seconds" is an internal convention, not a displayed
    # metric -- a backend (so far only Cadence/Flowtool, from its own
    # flow.metrics) that has no other source of real per-stage timing
    # (unlike a generically-tracked wolf.stage-results run) uses it to
    # still populate StageResult.elapsed_seconds for a stage this run
    # has actually completed.
    stage_elapsed = metrics.pop("stage_elapsed_seconds", {})
    if not isinstance(stage_elapsed, dict):
        stage_elapsed = {}
    # "stage_timestamps" is the same kind of internal convention: real
    # {stage: (started, ended)} unix times, used for a running stage's
    # own elapsed time and the run's wall-clock elapsed time.
    stage_times = metrics.pop("stage_timestamps", {})
    if not isinstance(stage_times, dict):
        stage_times = {}

    def _stage_result(name: str) -> StageResult:
        if name in recorded:
            return recorded[name]
        # A backend's own `inferred` mapping only ever carries an entry
        # for a stage it has real evidence about; one simply absent
        # from it (whether `inferred` itself is empty or has entries
        # for other stages) has no evidence yet, full stop -- "pending",
        # never "unknown" (confirmed real: a project flow with several
        # extra stages past the one currently running had every one of
        # them read as "unknown" just because an earlier stage happened
        # to be resolved).
        return StageResult(name, inferred.get(name, "pending"), stage_elapsed.get(name))

    stages = tuple(_stage_result(name) for name in expected)
    if not expected:
        stages = tuple(recorded.values())

    import time

    now = time.time()
    # A running stage's elapsed time runs from its own start (its latest
    # attempt's, for a rerun stage), never the run's -- and never a
    # metric the tool wrote for an earlier attempt.
    stages = tuple(
        StageResult(stage.name, stage.status, now - stage_times[stage.name][0], stage.exit_code)
        if stage.status == "running" and stage.name not in recorded
        and stage_times.get(stage.name) and stage_times[stage.name][0] is not None
        else stage
        for stage in stages
    )

    # Same internal conventions: {stage: [(tool, run-relative log, last
    # write)]} for each unfinished stage, and {stage: attempt number}
    # for a stage the backend reran in this run directory.
    stage_logs = metrics.pop("stage_logs", {})
    if not isinstance(stage_logs, dict):
        stage_logs = {}
    attempts = metrics.pop("stage_attempts", {})
    if isinstance(attempts, dict) and attempts:
        stages = tuple(
            replace(stage, attempt=attempts[stage.name]) if stage.name in attempts else stage
            for stage in stages
        )

    from wolf import process_watch

    try:
        recorded_processes = process_watch.recorded_processes(run)
    except OSError:
        recorded_processes = []
    live_processes: tuple[process_watch.RunProcess, ...] = ()
    extra_marks: list[float] = []
    # A stage recorded as "running" whose own tool process is no longer
    # working in this run directory is not running: nothing will ever
    # move it forward again on its own. It is "killed" when there is
    # evidence of how its process ended (a recorded signal or OOM kill,
    # a signal its log reports, a recorded tool session gone without a
    # normal finish), "stalled" otherwise. Its elapsed time stops at its
    # last activity. See wolf.process_watch -- no tool name is assumed,
    # so this is the same check for every backend.
    if any(stage.status == "running" for stage in stages):
        try:
            live_processes = process_watch.run_processes(run)
            alive = bool(live_processes)
        except OSError:
            alive = True  # Unable to tell: never claim "stalled" on a guess.
        if not alive:
            metrics.pop("cadence.current_activity", None)
            settled = []
            for stage in stages:
                if stage.status != "running":
                    settled.append(stage)
                    continue
                termination = _termination(run, stage.name, recorded_processes, stage_logs.get(stage.name, ()))
                last = _last_activity(stage_logs.get(stage.name, ()), termination)
                start = (stage_times.get(stage.name) or (None, None))[0]
                elapsed = stage.elapsed_seconds
                if last is not None and start is not None and stage.name not in recorded:
                    elapsed = max(last - start, 0.0)
                    extra_marks.append(last)
                settled.append(replace(
                    stage, status="killed" if termination else "stalled",
                    elapsed_seconds=elapsed, termination=termination,
                ))
            stages = tuple(settled)

    stage_figures = metrics.pop("stage_qor", {})
    if isinstance(stage_figures, dict) and stage_figures:
        stages = tuple(
            replace(stage, qor=stage_figures[stage.name]) if stage.name in stage_figures else stage
            for stage in stages
        )

    if not stages:
        state = "not started"
    elif any(stage.status == "failed" for stage in stages):
        state = "failed"
    elif any(stage.status == "killed" for stage in stages):
        state = "killed"
    elif any(stage.status == "stalled" for stage in stages):
        state = "stalled"
    elif all(stage.status in ("complete", "skipped") for stage in stages):
        state = "completed"
    elif any(stage.status == "running" for stage in stages):
        state = "running"
    elif any(stage.status == "complete" for stage in stages):
        state = "partial/incomplete"
    else:
        state = "not started"
    failed = next((stage.name for stage in stages if stage.status == "failed"), None)
    stalled = next((stage.name for stage in stages if stage.status == "stalled"), None)
    killed = next((stage.name for stage in stages if stage.status == "killed"), None)
    return RunStatus(
        run, environment, run.name, backend, state, stages, metrics, failed, stalled_stage=stalled,
        wall_elapsed_seconds=_wall_elapsed(stage_times, stages, now, extra_marks),
        killed_stage=killed,
        processes=_process_entries(recorded_processes, live_processes, now),
    )


def _termination(
    run: Path, stage: str, processes: Sequence[Any], logs: Sequence[Any],
) -> dict[str, Any] | None:
    """What is known about how `stage`'s process ended, or None when
    nothing says it was killed. Prefers a recorded tool session over the
    invocation that ran it, then falls back on the stage's logs (a run
    started before WOLF recorded processes)."""
    from wolf import process_watch

    killed = [
        process for process in processes
        if process.state == "killed" and process.stage and stage in process.stage.split(".")
    ]
    # The latest attempt's tool session first, then the invocation.
    killed.sort(key=lambda process: (process.role in ("wolf", "flowtool"), -process.started))
    signal = next((process.signal for process in killed if process.signal), None)
    cause = next((process.cause for process in killed if process.cause), None)
    if killed:
        chosen = killed[0]
        result: dict[str, Any] = {"tool": chosen.role, "pid": chosen.pid}
        ended = chosen.ended
    else:
        result = {}
        ended = None
        for entry in logs:
            try:
                tool, relative, _modified = entry
            except (TypeError, ValueError):
                continue
            ending = process_watch.log_ending(run / relative)
            if ending is None or ending.normal or not ending.signal:
                continue
            signal = signal or ending.signal
            result.setdefault("tool", tool)
            ended = max(ended or 0.0, ending.modified or 0.0) or None
        if not signal:
            return None
    if signal:
        result["signal"] = signal
    if cause:
        result["cause"] = cause
    if ended:
        result["ended"] = process_watch.iso_time(ended)
        result["ended_unix"] = ended
    return result


def _last_activity(logs: Sequence[Any], termination: dict[str, Any] | None) -> float | None:
    """When a stage whose process is gone last showed activity: its
    logs' last write, or when its killed process was found to end."""
    marks = []
    for entry in logs:
        try:
            marks.append(float(entry[2]))
        except (TypeError, ValueError, IndexError):
            continue
    if termination and termination.get("ended_unix"):
        marks.append(float(termination["ended_unix"]))
    return max(marks) if marks else None


def _process_entries(recorded: Sequence[Any], live: Sequence[Any], now: float) -> tuple[dict[str, Any], ...]:
    """JSON-ready entries for the run's processes: every recorded one,
    then any live process in the run directory the run did not record
    (a run started before WOLF recorded processes)."""
    from wolf import process_watch

    entries = [process.as_dict() for process in recorded]
    known = {process.pid for process in recorded if process.state == "running"}
    for process in live:
        if process.pid in known:
            continue
        entry: dict[str, Any] = {
            "pid": process.pid, "tool": process_watch.tool_name(process.command), "state": "running",
            "started": process_watch.iso_time(process.start), "rss_gib": round(process.rss_gib, 2),
        }
        if process.orphaned:
            entry["orphaned"] = True
        entries.append(entry)
    return tuple(entries)


def _wall_elapsed(
    stage_times: dict[str, Any], stages: Sequence[StageResult], now: float,
    extra_marks: Sequence[float] = (),
) -> float | None:
    """First stage start to the last recorded end, or to now while a
    stage is running. None when no stage has a recorded start."""
    starts: list[float] = []
    marks: list[float] = []
    for pair in stage_times.values():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        start, end = pair
        if isinstance(start, (int, float)):
            starts.append(float(start))
            marks.append(float(start))
        if isinstance(end, (int, float)):
            marks.append(float(end))
    if not starts:
        return None
    marks.extend(extra_marks)
    end = now if any(stage.status == "running" for stage in stages) else max(marks)
    return max(end - min(starts), 0.0)


def elapsed_fields(status: RunStatus) -> list[tuple[str, str]]:
    """The run's elapsed-time header lines, labelled with what they
    measure, for every human view (status, --watch, monitor)."""
    fields: list[tuple[str, str]] = []
    if status.wall_elapsed_seconds is not None:
        fields.append(("Elapsed (wall clock)", _format_elapsed(status.wall_elapsed_seconds)))
        if status.stage_seconds:
            fields.append(("Stage time (sum)", _format_elapsed(status.stage_seconds)))
    elif status.stage_seconds:
        fields.append(("Elapsed (sum of stages)", _format_elapsed(status.stage_seconds)))
    return fields


def _format_elapsed(value: float | None) -> str:
    """Human-readable elapsed time -- HH:MM:SS, with a leading "<N>d "
    only when at least one full day has actually elapsed (a long Genus/
    Innovus run is routinely many hours, but still almost never a full
    day, so days stay out of the way until they're real)."""
    if value is None:
        return "-"
    seconds = int(round(value))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    prefix = f"{days}d " if days else ""
    return f"{prefix}{hours:02d}:{minutes:02d}:{seconds:02d}"


_STATE_STYLES = {
    "complete": "green", "running": "yellow", "failed": "red", "stalled": "yellow",
    "killed": "bold red", "skipped": "dim",
}
_STATE_MARKERS = {
    "complete": "●", "running": "●", "failed": "●", "stalled": "⚠", "killed": "✖", "skipped": "⊘",
}


def _status_cell(value: str, *, spin: bool = False):
    """A styled status cell -- plain `Text` normally, or a live
    `Spinner` in place of the usual marker when `spin` is set (the
    --watch panel's own animated "this is active right now" cue; a
    plain human/JSON render never passes it)."""
    from rich.spinner import Spinner
    from rich.text import Text

    style = _STATE_STYLES.get(value, "dim")
    if spin and value == "running":
        return Spinner("dots", text=Text(f" {value}", style=style), style=style)
    marker = _STATE_MARKERS.get(value, "○")
    return Text(f"{marker} {value}", style=style)


def _process_state_text(entry: dict[str, Any]) -> str:
    """"running", "exited", "failed (exit 2)", "killed (SIGTERM, OOM
    kill)" -- one process's state with what is known about its end."""
    state = str(entry.get("state", "unknown"))
    details = []
    if state == "failed" and entry.get("exit_code") is not None:
        details.append(f"exit {entry['exit_code']}")
    if entry.get("signal"):
        details.append(str(entry["signal"]))
    if entry.get("cause") == "oom-kill":
        details.append("OOM kill")
    return f"{state} ({', '.join(details)})" if details else state


def _iso_seconds(value: Any) -> float | None:
    from datetime import datetime, timezone
    try:
        parsed = datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc).timestamp()


def process_rows(status: RunStatus, *, now: float | None = None) -> list[tuple[str, str, str, str, str, str]]:
    """(PID, tool, stage, elapsed, RSS, state) for each of the run's
    processes -- see `RunStatus.processes`. Elapsed runs to now for a
    live process and to its end for one that has ended."""
    import time

    now = time.time() if now is None else now
    rows = []
    for entry in status.processes:
        started = _iso_seconds(entry.get("started"))
        ended = _iso_seconds(entry.get("ended")) if entry.get("ended") else None
        elapsed = "-" if started is None else _format_elapsed((ended if ended is not None else now) - started)
        rss = f"{entry['rss_gib']:.1f} GiB" if isinstance(entry.get("rss_gib"), (int, float)) else "-"
        rows.append((
            str(entry.get("pid", "-")), str(entry.get("tool", "-")), str(entry.get("stage") or "-"),
            elapsed, rss, _process_state_text(entry) + ("  ORPHAN: run directory deleted" if entry.get("orphaned") else ""),
        ))
    return rows


_PROCESS_STATE_STYLES = {"running": "yellow", "exited": "green", "failed": "red", "killed": "bold red"}


def _process_table(status: RunStatus):
    """The run's processes as a table (PID, tool, stage, elapsed, RSS,
    state), or None when there are none to show. A finished run lists
    only processes that did not exit normally; a running, stalled or
    killed one lists them all."""
    from rich.table import Table
    from rich.text import Text

    rows = process_rows(status)
    if status.state not in ("running", "partial/incomplete", "stalled", "killed"):
        rows = [row for row in rows if not row[5].startswith("exited")]
    if not rows:
        return None
    table = Table(show_header=True, header_style="bold cyan", box=None, pad_edge=False)
    for name, justify in (("PID", "right"), ("Tool", "left"), ("Stage", "left"),
                          ("Elapsed", "right"), ("RSS", "right"), ("State", "left")):
        table.add_column(name, justify=justify)  # type: ignore[arg-type]
    for row in rows:
        state_style = _PROCESS_STATE_STYLES.get(row[5].split(" ", 1)[0], "")
        table.add_row(*row[:5], Text(row[5], style=state_style))
    return table


def _process_lines(status: RunStatus):
    """The Processes section's renderables: the process table, or a
    one-line note for a stalled or killed run with nothing left
    working in the run directory."""
    from rich.text import Text

    table = _process_table(status)
    if table is not None:
        return [table]
    if status.state in ("stalled", "killed"):
        line = Text("  ")
        line.append("No process", style="bold blue")
        line.append(": nothing of yours is working in the run directory anymore.")
        return [line]
    return []


def termination_text(status: RunStatus) -> str | None:
    """"cts: innovus pid 1234 killed (SIGTERM, OOM kill) at 2026-12-04
    23:03:12" for a killed run, else None."""
    stage = next((stage for stage in status.stages if stage.status == "killed"), None)
    if stage is None or not stage.termination:
        return None
    termination = stage.termination
    what = str(termination.get("tool", "process"))
    if termination.get("pid"):
        what += f" pid {termination['pid']}"
    details = []
    if termination.get("signal"):
        details.append(str(termination["signal"]))
    if termination.get("cause") == "oom-kill":
        details.append("OOM kill")
    text = f"{stage.name}: {what} killed"
    if details:
        text += f" ({', '.join(details)})"
    if termination.get("ended_unix"):
        import time
        text += " at " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(termination["ended_unix"])))
    return text


QOR_HEADERS = (
    "Area (mm²)", "WNS (ps)", "TNS (ps)", "Hold WNS", "Hold TNS", "Viol", "DRC", "Power (mW)",
)


def qor_cells(qor: dict[str, float] | None) -> tuple[str, ...]:
    """One cell per `QOR_HEADERS` column, "-" for what the stage did not
    report. WNS and TNS are setup; "Viol" is the failing timing
    endpoints, setup and hold together."""
    qor = qor or {}

    def shown(name: str, template: str = "{:.10g}", scale: float = 1.0) -> str:
        return template.format(qor[name] * scale) if name in qor else "-"

    endpoints = [qor[name] for name in ("setup_failing_endpoints", "hold_failing_endpoints") if name in qor]
    return (
        shown("area_um2", "{:.2f}", 1e-6),
        shown("setup_wns_ps"), shown("setup_tns_ps"), shown("hold_wns_ps"), shown("hold_tns_ps"),
        str(int(sum(endpoints))) if endpoints else "-",
        shown("drc_violations", "{:.0f}"),
        shown("power_mw", "{:.1f}"),
    )


class _StagesTable:
    """The stage table with its QoR columns beside Status and Elapsed,
    or below them as a table of their own where the terminal is too
    narrow for both side by side."""

    def __init__(self, status: RunStatus, *, spin: bool, active_stage_elapsed: float | None):
        self.status = status
        self.spin = spin
        self.active_stage_elapsed = active_stage_elapsed

    def _table(self, stages, *, progress: bool, qor: Sequence[int]):
        from rich.table import Table

        table = Table(show_header=True, header_style="bold cyan", box=None, pad_edge=False)
        table.add_column("Stage", no_wrap=True)
        if progress:
            table.add_column("Status", no_wrap=True)
            table.add_column("Elapsed", justify="right", no_wrap=True)
        for column in qor:
            table.add_column(QOR_HEADERS[column], justify="right")
        for stage in stages:
            row = [stage.name]
            if progress:
                if self.spin and stage.status == "running" and self.active_stage_elapsed is not None:
                    elapsed_cell = _live_elapsed_text(self.active_stage_elapsed)
                else:
                    elapsed_cell = _format_elapsed(stage.elapsed_seconds)
                row.extend([_status_cell(stage.status, spin=self.spin), elapsed_cell])
            cells = qor_cells(stage.qor)
            row.extend(cells[column] for column in qor)
            table.add_row(*row)
        return table

    def __rich_console__(self, console, options):
        from rich.measure import Measurement
        from rich.text import Text

        with_figures = [stage for stage in self.status.stages if stage.qor]
        # Only the columns some stage has a value for.
        reported = [qor_cells(stage.qor) for stage in with_figures]
        columns = [
            number for number in range(len(QOR_HEADERS))
            if any(cells[number] != "-" for cells in reported)
        ]
        combined = self._table(self.status.stages, progress=True, qor=columns)
        needed = Measurement.get(console, options.update(max_width=10000), combined).maximum
        if not columns or needed <= options.max_width:
            yield combined
            return
        yield self._table(self.status.stages, progress=True, qor=())
        yield Text("")
        yield self._table(with_figures, progress=False, qor=columns)


def _stages_table(
    status: RunStatus, *, spin: bool = False, active_stage_elapsed: float | None = None,
):
    """One row per stage -- Status/Elapsed, plus the QoR columns (see
    `qor_cells`) once any stage has figures; a stage without a figure
    shows "-", as Elapsed does.

    Shared by `render_human` (spin=False, a static snapshot) and
    `render_live` (spin=True, with a live spinner and a blinking
    elapsed time on the actively running stage)."""
    return _StagesTable(status, spin=spin, active_stage_elapsed=active_stage_elapsed)


def _build_renderable(status: RunStatus):
    """The full human-readable panel (header fields, Stages table,
    Metrics table) as one Rich renderable, not yet printed -- shared by
    the plain one-shot `render_human` and the auto-refreshing
    `--watch` panel (`wolf.commands.status`), which feeds a fresh one
    of these into a `rich.live.Live` on every tick instead of piping
    plain output through an external `watch`, which strips Rich's own
    color/formatting."""
    from rich.console import Group
    from rich.table import Table
    from rich.text import Text

    lines: list[Text] = []

    def kv(key: object, value: object) -> None:
        line = Text("  ")
        line.append(str(key), style="bold blue")
        line.append(": ")
        line.append(str(value))
        lines.append(line)

    kv("Environment", status.environment or "unknown")
    kv("Run", status.run_name)
    kv("Backend", status.backend)
    kv("Status", status.state)
    for label, value in elapsed_fields(status):
        kv(label, value)
    if status.failed_stage:
        kv("Failed stage", status.failed_stage)
        failed_result = next((stage for stage in status.stages if stage.name == status.failed_stage), None)
        if failed_result and failed_result.exit_code is not None:
            kv("Exit code", failed_result.exit_code)
    if status.stalled_stage:
        kv("Stalled stage", f"{status.stalled_stage} (no process is working in the run directory anymore)")
    if status.killed_stage:
        kv("Killed", termination_text(status) or status.killed_stage)
    kv("Run directory", status.run_directory)
    current_activity = status.metrics.get("cadence.current_activity")
    if current_activity:
        kv("Activity", current_activity)
    renderables: list[Any] = list(lines)

    if status.stages:
        renderables.append(Text("\nStages"))
        renderables.append(_stages_table(status))

    process_lines = _process_lines(status)
    if process_lines:
        renderables.append(Text("\nProcesses"))
        renderables.extend(process_lines)

    # label, formatter -- a formatter takes the raw metric value and
    # returns display text; plain str() is the default when a key has
    # no formatter of its own.
    metric_labels: dict[str, tuple[str, Any]] = {
        "timing.worst_slack_ps": ("Worst slack", lambda value: f"{value:g} ps"),
        "timing.setup_violations": ("Setup violations", str),
        "timing.hold_violations": ("Hold violations", str),
        "physical.drc_violations": ("Route DRC", str),
        "electrical.max_slew_violations": ("Max slew violations", str),
        "electrical.max_cap_violations": ("Max cap violations", str),
        "electrical.max_fanout_violations": ("Max fanout violations", str),
        "cadence.total_real_seconds": ("Flow elapsed", _format_elapsed),
        "cadence.total_cpu_seconds": ("Flow CPU time", _format_elapsed),
        "cadence.memory_resident_mb": ("Memory", lambda value: f"{value:g} MB"),
        "cadence.memory_resident_peak_mb": ("Memory (peak)", lambda value: f"{value:g} MB"),
    }
    available = [
        (label, formatter(status.metrics[key])) for key, (label, formatter) in metric_labels.items()
        if key in status.metrics
    ]
    if available:
        renderables.append(Text("\nMetrics"))
        table = Table(show_header=True, header_style="bold cyan", box=None, pad_edge=False)
        table.add_column("Metric")
        table.add_column("Value", justify="right")
        for label, rendered in available:
            table.add_row(label, rendered)
        renderables.append(table)

    return Group(*renderables)


def render_human(status: RunStatus) -> None:
    from wolf import ui
    ui.console.print(_build_renderable(status))


def _live_elapsed_text(value: float) -> Any:
    """A blinking elapsed-time cell -- the one visual cue that a number
    is actively ticking up in place, not a stale snapshot (the blink
    attribute isn't honored by every terminal, but degrades harmlessly
    to a plain, still-correct elapsed reading where it isn't)."""
    from rich.text import Text
    return Text(_format_elapsed(value), style="yellow blink")


def render_live(
    status: RunStatus, step_detail: Sequence[tuple[str, str, float | None]] = (),
    active_stage_elapsed: float | None = None,
):
    """The --watch panel's own renderable: the same fields/tables
    `render_human` prints, with every "running" stage shown as a live
    spinner instead of a static marker, plus (when the caller supplies
    it -- `wolf.commands.status` queries the active backend's own
    `stage_step_detail` for whichever stage is currently running) an
    expanded one-level tree of that stage's own real steps, each with
    its own spinner/marker.

    `active_stage_elapsed` (from the backend's own `extract_metrics`,
    key "cadence.active_stage_elapsed_seconds" -- see
    genus_run_active_elapsed) and a "running" step_detail entry's own
    elapsed both render as a blinking HH:MM:SS, the one visual cue that
    distinguishes "this is ticking up live" from the rest of the
    panel's otherwise-static numbers."""
    from rich.console import Group
    from rich.text import Text
    from rich.tree import Tree

    renderables: list[Any] = []
    kv_lines: list[Text] = []

    def kv(key: object, value: object) -> None:
        line = Text("  ")
        line.append(str(key), style="bold blue")
        line.append(": ")
        line.append(str(value))
        kv_lines.append(line)

    kv("Environment", status.environment or "unknown")
    kv("Run", status.run_name)
    kv("Backend", status.backend)
    kv("Status", status.state)
    for label, value in elapsed_fields(status):
        kv(label, value)
    if status.failed_stage:
        kv("Failed stage", status.failed_stage)
    if status.stalled_stage:
        kv("Stalled stage", f"{status.stalled_stage} (no process is working in the run directory anymore)")
    if status.killed_stage:
        kv("Killed", termination_text(status) or status.killed_stage)
    current_activity = status.metrics.get("cadence.current_activity")
    if current_activity:
        kv("Activity", current_activity)
    renderables.extend(kv_lines)

    if status.stages:
        renderables.append(Text("\nStages"))
        renderables.append(_stages_table(status, spin=True, active_stage_elapsed=active_stage_elapsed))

    process_lines = _process_lines(status)
    if process_lines:
        renderables.append(Text("\nProcesses"))
        renderables.extend(process_lines)

    if step_detail:
        running_stage = next((stage.name for stage in status.stages if stage.status == "running"), "running")
        tree = Tree(Text(running_stage, style="bold yellow"))
        for label, state, elapsed in step_detail:
            tree.add(_step_label(label, state, elapsed))
        renderables.append(Text(""))
        renderables.append(tree)

    return Group(*renderables)


def _step_label(label: str, state: str, elapsed: float | None = None):
    """One tree row for `render_live`'s expanded stage view -- a live
    spinner for the one step actively running (plus its own blinking
    elapsed time, when the backend has a live timestamp for it -- see
    stage_step_detail), a plain marker plus its own real duration (not
    blinking -- a finished step's own duration is a static historical
    figure, not something ticking up live) for anything already
    complete/failed, and no elapsed shown at all for a stage flow.status
    alone reports "running" with no live timestamp backing it.
    Spinner's own `text` parameter accepts any renderable and draws it
    right after the spinner glyph on the same line, so the label and
    elapsed span are built as one combined Text rather than two
    separate renderables (Rich has no "lay these out on one line"
    composition for a tree.add() child, which must be a single
    renderable)."""
    from rich.spinner import Spinner
    from rich.text import Text

    if state == "running":
        line = Text(f" {label}", style="yellow")
        if elapsed is not None:
            line.append(" — ", style="dim")
            line.append(_format_elapsed(elapsed), style="yellow blink")
        return Spinner("dots", text=line, style="yellow")
    marker = _STATE_MARKERS.get(state, "○")
    style = _STATE_STYLES.get(state, "dim")
    line = Text(f"{marker} {label}", style=style)
    if elapsed is not None:
        line.append(" — ", style="dim")
        line.append(_format_elapsed(elapsed), style=style)
    return line
