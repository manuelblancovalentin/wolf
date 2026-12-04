"""The QoR companion -- a separate, read-only, on-demand document
listing every real, safe QoR metric a run's own Cadence Flowtool
`flow.metrics` carries (see `wolf.backend.cadence_metrics`). Schema
``wolf.qor/v1``. Kept separate from ``wolf.snapshot/v1`` itself (which
only ever carries a small headline subset per stage) because the full
catalog can run into the thousands of records on a real implementation
run -- too much to fold into a document meant to stay small and
on-demand-cheap to read.

Like `wolf.snapshot`, this module never writes anything; `wolf
snapshot --qor` only ever prints it to stdout.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from wolf import __version__
from wolf.backend.cadence_metadata import stage_details
from wolf.backend.cadence_metrics import extract_block_areas, extract_qor_metrics, load_flow_metrics
from wolf.digest import now_iso

QOR_SCHEMA = "wolf.qor/v1"

# A stage's own real tool/kind mix is a real, if approximate, signal
# for its role -- the heuristic the user explicitly accepted as "fine
# for now" (role declarations in a project's own flow package are the
# intended longer-term source). Checked in order; the first kind
# present among a stage's own records wins.
_ROLE_BY_KIND_PRIORITY = (
    ("place_check", "signoff"), ("drc", "routing"), ("route", "routing"),
    ("hold", "clock_tree"), ("congestion", "clock_tree"),
    ("setup", "placement"), ("area", "placement"), ("density", "placement"),
    ("power", "placement"), ("electrical", "placement"),
)

# {headline metric name: True} -- the fixed, small per-stage subset
# wolf.snapshot's own stages[].metrics carries (setup/hold WNS-TNS-FEP,
# density, cell area, total power, route DRC count); the full catalog
# lives only in the qor.json companion.
_HEADLINE_METRICS = frozenset({
    "timing.setup.wns", "timing.setup.tns", "timing.setup.feps",
    "timing.hold.wns", "timing.hold.tns", "timing.hold.feps",
    "design.density", "design.area", "power.internal", "power.leakage",
    "power.switching", "route.drc", "check.drc",
})


def _stage_role(records: list[dict[str, Any]]) -> Optional[str]:
    kinds = {record["kind"] for record in records}
    for kind, role in _ROLE_BY_KIND_PRIORITY:
        if kind in kinds:
            return role
    return None


def _group_by_stage(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(record["stage"], []).append(record)
    return grouped


def headline_metrics_by_stage(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The small, fixed per-stage subset `wolf.snapshot`'s own
    `stages[].metrics` carries -- the single untagged (no
    `analysis_view`/`path_group`/`layer`/...) record for each name in
    `_HEADLINE_METRICS`, per stage; when more than one untagged record
    exists for the same name in the same stage (several steps along
    the way all report it), the last one encountered wins, reflecting
    that stage's own final, not an intermediate, value."""
    headline: dict[str, dict[str, dict[str, Any]]] = {}
    tag_keys = ("path_group", "analysis_view", "layer", "type", "skew_group", "delay_corner", "hinst")
    for record in records:
        if record["name"] not in _HEADLINE_METRICS:
            continue
        if any(key in record for key in tag_keys):
            continue
        headline.setdefault(record["stage"], {})[record["name"]] = record
    return {stage: list(by_name.values()) for stage, by_name in headline.items()}


def build_qor_companion(
    run_directory: Path, *, environment_name: Optional[str] = None,
    with_design_names: bool = False,
) -> Optional[dict[str, Any]]:
    """The full `wolf.qor/v1` document for this run, or `None` when it
    has no `flow.metrics` at all yet (never an exception; the caller
    decides what "no companion yet" means -- e.g. `null` in
    `wolf.snapshot/v1`'s own `qor` key).

    `with_design_names` (off by default) adds real design hierarchy
    names: `blocks_area` per stage, timing path start/end points, and
    the `hinst` tag on metrics. Meant only for a document kept inside
    the project's own group."""
    run_directory = Path(run_directory).expanduser().resolve()
    raw = load_flow_metrics(run_directory)
    if raw is None:
        return None
    records = extract_qor_metrics(run_directory, with_design_names=with_design_names)
    grouped = _group_by_stage(records)
    details = stage_details(raw, with_design_names=with_design_names)
    blocks = extract_block_areas(run_directory) if with_design_names else {}
    from wolf.layout_summary import read_layout_summaries
    layouts = read_layout_summaries(run_directory, with_design_names=with_design_names)
    names = list(grouped)
    names.extend(name for name in (*details, *layouts) if name not in names)
    stages = []
    for stage in names:
        stage_records = grouped.get(stage, [])
        detail = details.get(stage, {})
        entry: dict[str, Any] = {
            "name": stage, "role": _stage_role(stage_records), "metrics": stage_records,
            "histograms": detail.get("histograms", []),
            "geometry": detail.get("geometry"),
            "paths": detail.get("paths", []),
            "layout": layouts.get(stage),
            "unparsed": detail.get("unparsed", []),
        }
        if with_design_names:
            entry["blocks_area"] = blocks.get(stage)
        stages.append(entry)
    return {
        "schema": QOR_SCHEMA,
        "wolf_version": __version__,
        "run_id": run_directory.name,
        "environment": environment_name,
        "generated_at": now_iso(),
        "design_names": with_design_names,
        "source": {"tool": "cadence-flowtool", "file": "flow.metrics"},
        "stages": stages,
    }
