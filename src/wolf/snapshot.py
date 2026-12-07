"""A read-only, on-demand bundle for one WOLF run: identity, resolved
configuration, real inputs (with checksums), real outputs/reports
(attributed to the stage that produced them, by filename convention),
and per-stage status/metrics/checks. Schema ``wolf.snapshot/v1``. See
docs/SNAPSHOT.md.

This module never writes anything -- `wolf snapshot` only ever prints
to stdout (see `wolf.commands.snapshot`); where that output goes from
there (a terminal, `> file.json`, a pipe) is the caller's own shell,
never wolf's choice. Contrast `wolf.digest`, which *is* written
automatically by wolf during a run -- this module deliberately has no
analogous write path at all.

Not a dependency graph: stage order here is a linear sequence (this
run's own real stage order, see `Backend.stages`), each annotated with
whichever output/report files its own name matches by convention.
Nothing in WOLF records which specific output file fed which specific
later stage as an input -- Flowtool's own checkpointing handles that
invisibly to WOLF -- so this never claims a true DAG. See the
`limitations` key in the assembled document.
"""

from __future__ import annotations

import time
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, Optional

from wolf import __version__
from wolf.run_setup import setup_file
from wolf.status import load_resolved_manifest, load_status

SNAPSHOT_SCHEMA = "wolf.snapshot/v1"

_LIMITATIONS = {
    "dependency_graph": (
        "stage order is a linear sequence (this run's own real flow "
        "order); no file-level edge recording which specific output "
        "fed which later stage as an input exists anywhere wolf can "
        "read, so this is not a true dependency graph."
    ),
    "config": (
        "the config section is the environment's current declared "
        "configuration, re-read at snapshot time -- wolf does not "
        "persist a point-in-time copy of resolved environment "
        "variables at run start, so this may have drifted from "
        "whatever was actually in effect when the run itself started."
    ),
    "inferred": (
        "stages[].inferred is true when that stage's status came from "
        "the tolerant, older-flow-revision fallback (matching the "
        "stage name as a component of a flow.status step path, rather "
        "than an exact match against this run's own frozen flow "
        "snapshot) -- a run predating today's Python backend typically "
        "shows this. false for an exact match."
    ),
    "totals_as_of": (
        "run.totals_as_of is this snapshot's own generation time, not "
        "a timestamp frozen by the run itself -- total_real_seconds/"
        "total_cpu_seconds (when present) are a live read of a still-"
        "running run's own current totals, so two snapshots of the "
        "same in-progress run will differ."
    ),
    "qor": (
        "run.qor is a suggested companion file name (wolf.qor/v1, see "
        "`wolf snapshot --qor`), not a path wolf itself wrote anywhere "
        "-- like this document, the companion only ever prints to "
        "stdout; null means this run has no flow.metrics yet, not that "
        "the companion failed."
    ),
    "setup": (
        "run.setup is a suggested companion file name (wolf.setup/v1, see "
        "`wolf snapshot --setup`), not a path wolf itself wrote anywhere; "
        "null means this run has no frozen setup YAML."
    ),
    "step_log_and_invocation": (
        "stages[].steps[].invocation is stage-level, not step-level -- "
        "Flowtool retries a whole stage at a time, so every step in a "
        "stage shares that stage's attempt count (from flow.status.d/). "
        "stages[].steps[].log is the tool log of the stage's latest "
        "attempt (logs/<stage>.log, then logs/<stage>.log1, .log2, ... "
        "for each retry), or a step's own sub-flow log when Flowtool "
        "wrote one (logs/<stage>.<step>.*.log); earlier attempts' logs "
        "stay on disk but are not listed."
    ),
}


def _identity_from_path(run_directory: Path) -> tuple[Optional[str], Optional[str]]:
    """`<workspace>/<design>/<design>.<process>/<design>.<N>` -- the
    one real on-disk convention `resolve_context` itself builds.
    Parsed from directory names only, nothing opened."""
    process_directory = run_directory.parent
    design_directory = process_directory.parent
    design = design_directory.name or None
    process_dir_name = process_directory.name
    prefix = f"{design}." if design else ""
    process = (
        process_dir_name[len(prefix):] if design and process_dir_name.startswith(prefix) else None
    )
    return design, process


def resolve_run_identity(run_directory: Path, manifest: dict[str, Any]) -> SimpleNamespace:
    """A minimal, duck-typed stand-in for `ResolvedContext`, enough for
    `wolf.digest.build_digest` -- `wolf.resolved.yaml` has no top-level
    `process` key at all (only `design.name`/`design.top`,
    `technology.*`, `packages`, `flow`, `backend.name`), so `process`
    always comes from the run directory's own path shape, never the
    manifest."""
    design = manifest.get("design")
    design_name = design.get("name") if isinstance(design, dict) else None
    path_design, path_process = _identity_from_path(run_directory)
    design_name = design_name or path_design
    backend_data = manifest.get("backend")
    backend = backend_data.get("name") if isinstance(backend_data, dict) else None
    return SimpleNamespace(
        design_name=design_name or "unknown", process=path_process or "unknown",
        backend=backend or "cadence-flowtool", technology=None,
    )


def _relative_posix(path: Path, run_directory: Path) -> str:
    return PurePosixPath(path.relative_to(run_directory)).as_posix()


def _iso(unix_time: Optional[float]) -> Optional[str]:
    """Same ISO-8601 UTC shape as `wolf.digest.now_iso`, for a real
    unix timestamp instead of "now". `None` in, `None` out."""
    if unix_time is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(unix_time))


def _stage_steps(
    run_directory: Path, backend: str, stage: str,
) -> list[dict[str, Any]]:
    """`stages[].steps[]` -- this stage's own direct members (one level
    of real detail, the same `stage_step_detail` gives `wolf status
    --watch`'s expanded view), each with its real started/ended
    timestamps from `stage_step_timestamps`. Cadence-flowtool only
    today (no other backend has an equivalent step-detail hook yet);
    [] for any other backend or an unrecognized stage name."""
    if backend != "cadence-flowtool":
        return []
    from wolf.backend.cadence_genus import (
        stage_attempt_counts, stage_path_prefix, stage_step_detail, stage_step_timestamps,
    )
    from wolf.digest import digest_stage_status

    detail = stage_step_detail(run_directory, stage)
    timestamps = stage_step_timestamps(run_directory, stage)
    prefix = stage_path_prefix(run_directory, stage)
    # `invocation` is the stage's own attempt count (flow.status.d/),
    # shared by every step in it -- Flowtool retries whole stages.
    invocation = stage_attempt_counts(run_directory).get(stage)
    stage_log = _stage_log(run_directory, stage, invocation)
    steps = []
    for name, status, _elapsed in detail:
        started, ended = timestamps.get(name, (None, None))
        steps.append({
            # Same succeeded/running/pending/failed/stalled/skipped
            # vocabulary as stages[].status, not stage_step_detail's
            # own internal complete/running/pending/failed words.
            "name": name, "path": f"{prefix}.{name}" if prefix else None,
            # "unknown": a step left without an end record in a stage
            # that has ended (see cadence_genus._settle_step_state).
            "status": "unknown" if status == "unknown" else digest_stage_status(status),
            "started": _iso(started), "ended": _iso(ended),
            "log": _subflow_log(run_directory, stage, name) or stage_log,
            "invocation": invocation,
        })
    return steps


_SCHEDULED_STATE = {"queued": "pending", "running": "running", "complete": "succeeded", "failed": "failed"}


def _scheduled_flows(run_directory: Path, backend: str, stage: str) -> list[dict[str, Any]]:
    """`stages[].scheduled_flows[]`: flows the stage started with
    Flowtool's `schedule_flow` (report flows, typically), each with its
    own time span, so the time a stage spends on them is visible apart
    from the stage's own `elapsed_seconds`."""
    if backend != "cadence-flowtool":
        return []
    from wolf.backend.cadence_genus import stage_scheduled_flows

    flows = []
    for entry in stage_scheduled_flows(run_directory, stage):
        started, ended = entry["started"], entry["ended"]
        flows.append({
            "flow": entry["flow"], "path": entry["path"],
            "status": _SCHEDULED_STATE.get(entry["state"], "pending"),
            "started": _iso(started), "ended": _iso(ended),
            "elapsed_seconds": (ended - started) if started is not None and ended is not None else None,
        })
    return flows


def _stage_log(run_directory: Path, stage: str, invocation: Optional[int]) -> Optional[str]:
    """The latest attempt's log, relative to the run. Confirmed real
    Flowtool naming: the first attempt writes `logs/<stage>.log`, the
    Nth retry `logs/<stage>.log<N>` (and the wrapper log
    `flowtool.<stage>.log<N>` likewise) -- the highest suffix is the
    latest. Falls back to the wrapper log when the tool log is absent."""
    suffix = str(invocation - 1) if invocation and invocation > 1 else ""
    for candidate in (f"logs/{stage}.log{suffix}", f"flowtool.{stage}.log{suffix}"):
        if (run_directory / candidate).is_file():
            return candidate
    return None


def _subflow_log(run_directory: Path, stage: str, step: str) -> Optional[str]:
    """A step that is itself a scheduled sub-flow gets its own log from
    Flowtool (`logs/<stage>.<step>.<...>.log`)."""
    logs = run_directory / "logs"
    if not logs.is_dir():
        return None
    matches = sorted(logs.glob(f"{stage}.{step}.*.log"))
    return f"logs/{matches[-1].name}" if matches else None


def attribute_outputs_and_reports(
    run_directory: Path, design_name: str, stage_names: list[str],
) -> dict[str, dict[str, list[str]]]:
    """{stage: {"outputs": [relpaths], "reports": [relpaths]}} for
    every name in `stage_names` -- `outputs/<design>.<stage>.<ext>`
    (the real Flowtool export/floorplan naming convention) and
    `reports/<stage>/*` (already one subdirectory per stage). A file
    matching neither pattern, or naming a stage not in `stage_names`,
    is attributed nowhere -- never guessed. Every path returned is
    relative-POSIX to `run_directory`, never absolute. `outputs/`/
    `reports/` not existing at all (a run with no frozen manifest, or
    `wolf run --plan` only) degrades to every stage reporting empty
    lists, not an error."""
    result: dict[str, dict[str, list[str]]] = {
        stage: {"outputs": [], "reports": []} for stage in stage_names
    }
    stage_set = set(stage_names)

    outputs_directory = run_directory / "outputs"
    if outputs_directory.is_dir():
        prefix = f"{design_name}."
        for path in sorted(outputs_directory.iterdir()):
            if not path.is_file() or not path.name.startswith(prefix):
                continue
            # "<design>.<stage>.<ext>" -- stage is everything between
            # the design prefix and the final extension.
            remainder = path.name[len(prefix):]
            stage = remainder.rsplit(".", 1)[0] if "." in remainder else remainder
            if stage in stage_set:
                result[stage]["outputs"].append(_relative_posix(path, run_directory))

    reports_directory = run_directory / "reports"
    if reports_directory.is_dir():
        for stage_dir in sorted(reports_directory.iterdir()):
            if not stage_dir.is_dir() or stage_dir.name not in stage_set:
                continue
            for path in sorted(stage_dir.iterdir()):
                if path.is_file():
                    result[stage_dir.name]["reports"].append(_relative_posix(path, run_directory))

    return result


def _inputs_section(manifest: dict[str, Any]) -> dict[str, Any]:
    """A reshape, not a re-derivation -- `wolf.resolved.yaml` already
    carries sources (with sha256), constraints, technology (with its
    own checksums), and package revisions; nothing here computes a new
    checksum or opens a source file."""
    return {
        "sources": manifest.get("sources") or [],
        "constraints": manifest.get("constraints") or {},
        "technology": manifest.get("technology") or {},
        "packages": manifest.get("packages") or [],
    }


def _config_section(manifest: dict[str, Any], environment_name: Optional[str]) -> Optional[dict[str, Any]]:
    """The named environment's *current* declared configuration,
    sanitized the same way `wolf env describe` already sanitizes it --
    see `_LIMITATIONS["config"]` for why this is not a point-in-time
    value frozen at run start. `None` (not an exception) when no
    environment name is resolvable, or it no longer exists."""
    name = environment_name or manifest.get("environment")
    if not name:
        return None
    try:
        from wolf.commands.env import _environment_path
        from wolf.env_describe import build_description
        from wolf.environment import (
            ENVIRONMENT_FILENAME, load_environment, profile_semantics, resolve_stored_path,
        )

        path = _environment_path(name)
        if not path.is_dir():
            return None
        manifest_path = path / ENVIRONMENT_FILENAME
        if manifest_path.is_file():
            profile = load_environment(manifest_path, expected_name=name)
            semantics = profile_semantics(profile)
            variables = dict(profile.env_vars or {})
            project_root = (
                resolve_stored_path(profile.project_root, profile.path.parent)
                if profile.project_root else None
            )
            design_name = semantics.get("design")
            process = semantics.get("technology")
            metal_stack = profile.technology.metal_stack if profile.technology else None
        else:
            from wolf.commands.env import _read_variables

            values = dict(_read_variables(path))
            variables = {
                key: value for key, value in values.items()
                if key not in {"DESIGN_NAME", "PROCESS", "METAL_STACK", "PROJ_DIR"}
            }
            project_root = Path(values["PROJ_DIR"]).expanduser() if values.get("PROJ_DIR") else None
            design_name = values.get("DESIGN_NAME")
            process = values.get("PROCESS")
            metal_stack = values.get("METAL_STACK")
        return build_description(
            name, variables, design_name=design_name, process=process,
            metal_stack=metal_stack, project_root=project_root,
        )
    except Exception:
        return None


def build_snapshot(
    run_directory: Path, *, environment_name: Optional[str] = None, skip_pending: bool = False,
) -> dict[str, Any]:
    """Assemble the full `wolf.snapshot/v1` document for an existing
    run -- read-only throughout, safe to call on a run that's still in
    progress or one that never got past `wolf run --plan`.

    Every planned stage/step is included by default, pending and
    skipped ones too (the status layer already walks the full declared
    stage list) -- pass `skip_pending=True` to trim both down to only
    the stages/steps with real evidence."""
    from wolf.backend import get_backend
    from wolf.digest import build_digest, now_iso

    run_directory = run_directory.expanduser().resolve()
    manifest = load_resolved_manifest(run_directory)
    identity = resolve_run_identity(run_directory, manifest)

    digest = build_digest(identity, run_directory, run_number=run_directory.name)
    run_status = load_status(run_directory, backend_hint=identity.backend)

    try:
        stage_names = list(get_backend(identity.backend).stages(run_directory))
    except (ValueError, AttributeError, TypeError):
        stage_names = [stage["name"] for stage in digest["stages"]]

    attribution = attribute_outputs_and_reports(run_directory, identity.design_name, stage_names)
    stage_times: dict[str, tuple[Optional[float], Optional[float]]] = {}
    headline_metrics: dict[str, list[dict[str, Any]]] = {}
    qor_available = False
    if identity.backend == "cadence-flowtool":
        from wolf.backend.cadence_genus import genus_run_stage_timestamps
        from wolf.backend.cadence_metrics import extract_qor_metrics, load_flow_metrics
        from wolf.qor import headline_metrics_by_stage

        try:
            stage_times = genus_run_stage_timestamps(run_directory)
        except OSError:
            stage_times = {}
        qor_available = load_flow_metrics(run_directory) is not None
        if qor_available:
            headline_metrics = headline_metrics_by_stage(extract_qor_metrics(run_directory))

    status_stages = {stage.name: stage for stage in run_status.stages}
    stages = []
    for stage in digest["stages"]:
        name = stage["name"]
        if skip_pending and stage["status"] in ("pending", "skipped"):
            continue
        started, ended = stage_times.get(name, (None, None))
        status_stage = status_stages.get(name)
        termination = status_stage.termination if status_stage is not None else None
        if ended is None and termination and termination.get("ended_unix"):
            # A killed stage ended when its process did.
            ended = float(termination["ended_unix"])
        steps = _stage_steps(run_directory, identity.backend, name)
        if skip_pending:
            steps = [step for step in steps if step["status"] not in ("pending", "skipped")]
        stages.append({
            **stage,
            **attribution.get(name, {"outputs": [], "reports": []}),
            "started": _iso(started), "ended": _iso(ended),
            "steps": steps,
            "scheduled_flows": _scheduled_flows(run_directory, identity.backend, name),
            "metrics": headline_metrics.get(name, []),
            **({"qor": status_stage.as_dict()["qor"]} if status_stage is not None and status_stage.qor else {}),
            **({"termination": {
                key: value for key, value in termination.items() if key != "ended_unix"
            }} if termination else {}),
        })

    has_run_level_totals = any(
        metric.get("stage") is None for metric in digest.get("metrics", [])
    )
    totals_as_of = now_iso() if has_run_level_totals else None

    return {
        "schema": SNAPSHOT_SCHEMA,
        "wolf_version": __version__,
        "generated_at": now_iso(),
        "run": {
            "directory": str(run_directory),
            "environment": environment_name or manifest.get("environment"),
            "design": identity.design_name,
            "process": identity.process,
            "backend": identity.backend,
            "flow_sha": digest.get("flow_sha"),
            "status": run_status.state,
            "failed_stage": run_status.failed_stage,
            "stalled_stage": run_status.stalled_stage,
            "killed_stage": run_status.killed_stage,
            "processes": list(run_status.processes),
            "totals_as_of": totals_as_of,
            "qor": f"{run_directory.name}.qor.json" if qor_available else None,
            "setup": (
                f"{run_directory.name}.setup.json"
                if identity.backend == "cadence-flowtool" and setup_file(run_directory, manifest)
                else None
            ),
        },
        "config": _config_section(manifest, environment_name),
        "inputs": _inputs_section(manifest),
        "stages": stages,
        "metrics": digest.get("metrics", []),
        "checks": digest.get("checks", {}),
        "limitations": _LIMITATIONS,
    }


def render_human(snapshot: dict[str, Any]) -> None:
    """A readable terminal summary -- a key-value header, a stage
    table (status/attempts/elapsed/outputs/reports counts), a checks
    block, and a pointer at the `limitations` key so a human reader
    sees the same boundary a machine reader gets from the JSON form."""
    from rich.table import Table

    from wolf import ui

    run = snapshot["run"]
    ui.key_value("Design", run["design"])
    ui.key_value("Process", run["process"])
    ui.key_value("Backend", run["backend"])
    if run.get("environment"):
        ui.key_value("Environment", run["environment"])
    ui.key_value("Run directory", run["directory"])
    ui.key_value("Status", run.get("status", "unknown"))
    if run.get("failed_stage"):
        ui.key_value("Failed stage", run["failed_stage"])
    if run.get("stalled_stage"):
        ui.key_value("Stalled stage", run["stalled_stage"])
    if run.get("killed_stage"):
        ui.key_value("Killed stage", run["killed_stage"])
    if run.get("flow_sha"):
        ui.key_value("Flow sha", run["flow_sha"])
    if snapshot.get("config") is None:
        ui.key_value("Config", "not resolvable (environment not found)")

    table = Table(show_header=True, header_style="bold cyan", box=None, pad_edge=False)
    table.add_column("Stage")
    table.add_column("Status")
    table.add_column("Attempts", justify="right")
    table.add_column("Steps", justify="right")
    table.add_column("Outputs", justify="right")
    table.add_column("Reports", justify="right")
    for stage in snapshot["stages"]:
        table.add_row(
            stage["name"], stage["status"], str(stage["attempts"]),
            str(len(stage.get("steps", ()))),
            str(len(stage.get("outputs", ()))), str(len(stage.get("reports", ()))),
        )
    ui.console.print(table)

    checks = snapshot.get("checks") or {}
    if checks:
        ui.section("Checks")
        for kind, result in sorted(checks.items()):
            ui.key_value(kind.upper(), f"{result.get('status')} ({result.get('violations')} violations)")

    ui.console.print(
        "\n[dim]No dependency graph: stages above are a linear sequence, not a "
        "file-level DAG -- see the JSON form's own \"limitations\" key.[/dim]"
    )
