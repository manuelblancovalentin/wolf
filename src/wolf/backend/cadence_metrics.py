"""The real per-step QoR tree inside Cadence Flowtool's own
`flow.metrics` -- confirmed real against an actual run (efpga_fabric.9):
a top-level `snapshots` list holds one entry per completed stage, each
with its own nested `snapshots` (its real steps) and `metrics` (that
step's own real name/value pairs), plus a top-level `metric_cfgs` list
-- Cadence's own ~800-entry built-in catalog of every metric name it
knows how to produce, each with a real `units`/`description`/`cmp`
(comparison direction), embedded as metadata in every run regardless
of which of those names this particular run's tools actually
populated.

Earlier in this project it looked like `flow.metrics` carried only
run-cost bookkeeping (see `genus_run_metrics`) and that real QoR lived
only in text reports -- that was wrong; it was missed by looking only
at the top-level `metrics` list and the `metric_cfgs` catalog's own
(always-present, never-populated-by-itself) metadata, not the nested
`snapshots` tree underneath. This module is the corrected read.

A metric's own dotted name encodes its dimensions directly, e.g.
`timing.setup.wns.path_group:default.analysis_view:av_normal_...` or
`design.area.hinst:cby_5__23_` -- the second form is real and
confirmed: a metric *name* can itself carry a real design hierarchy
instance name. `extract_qor_metrics` only ever emits a metric whose
*base* name (after stripping every `tag:value` segment) is in
`_ALLOWED_METRICS`/`_ALLOWED_PREFIXES` -- a closed, curated allowlist
mirroring `wolf.digest`'s own "a metric this module doesn't recognize
by name is simply left out, not passed through" rule -- and never one
tagged with an instance-identifying key (`hinst`, `inst`, `cell`,
`net`, `pin`). `design.area.hinst:*`/`design.instances.hinst:*` (both
real, both per-block-instance) are excluded on exactly this rule, not
by name.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator, Optional

# {base metric name: kind} -- a metric not listed here (by exact name
# or, for the two prefix entries below, by its own leading dotted
# segments) is simply never extracted. Keep this in sync with real,
# confirmed-safe families only; see the module docstring for why this
# is an allowlist, not a blocklist.
_ALLOWED_METRICS: dict[str, str] = {
    "timing.setup.wns": "setup", "timing.setup.tns": "setup", "timing.setup.feps": "setup",
    "timing.hold.wns": "hold", "timing.hold.tns": "hold", "timing.hold.feps": "hold",
    "timing.drv.max_cap.pins": "electrical", "timing.drv.max_cap.nets": "electrical",
    "timing.drv.max_tran.pins": "electrical", "timing.drv.max_tran.nets": "electrical",
    "timing.drv.max_fanout.pins": "electrical", "timing.drv.max_fanout.nets": "electrical",
    "timing.drv.max_length.pins": "electrical", "timing.drv.max_length.nets": "electrical",
    "design.area": "area", "design.density": "density", "design.instances": "design",
    "design.congestion.hotspot.max": "congestion", "design.congestion.hotspot.total": "congestion",
    "design.multibit.avg_width": "design", "design.multibit.count": "design",
    "design.multibit.coverage": "design",
    "design.nets.avg_pin": "design", "design.nets.global": "design", "design.nets.signal": "design",
    "design.power_domains": "design",
    "design.blockages.place.area": "area", "design.blockages.route.area": "area",
    "power.internal": "power", "power.switching": "power", "power.leakage": "power",
    "power.dynamic": "power",
    "route.wirelength": "route", "route.drc": "drc", "route.drc.antenna": "drc",
    "route.overflow": "route", "route.overflow.horizontal": "route",
    "route.overflow.vertical": "route", "route.via": "route", "route.via.multicut": "route",
    "route.via.singlecut": "route", "route.via.multicut.percentage": "route",
    "route.via.singlecut.percentage": "route", "route.overcon": "route",
    "route.overcon.ratio": "route", "route.layers": "route",
    "check.drc": "drc",
}
# design.area.<category>/design.instances.<category> -- confirmed real,
# fixed set of safe aggregate categories (never a block/cell instance
# name); route.pitch.<layer>/route.width.<layer> -- process layer names,
# not design-specific; check.place.<kind> -- confirmed real, ~100 named
# in-tool placement DRC-class checks, each a pure count.
_ALLOWED_PREFIXES: tuple[tuple[str, str], ...] = (
    ("design.area.", "area"), ("design.instances.", "design"),
    ("route.pitch.", "route"), ("route.width.", "route"),
    ("check.place.", "place_check"),
)
# A metric *name* can itself carry a real design hierarchy instance as
# one of its own dotted tag segments (design.area.hinst:<block> is the
# confirmed real example) -- never emitted regardless of its base name.
_UNSAFE_TAG_KEYS = frozenset({"hinst", "inst", "cell", "net", "pin"})
# What `with_design_names=True` lets through: hierarchy instance (block)
# names only. Leaf instance, cell, net, and pin names stay out regardless.
_DESIGN_NAME_TAG_KEYS = frozenset({"hinst"})
# Per-block area/instance count, reported per hinst -- with design names
# on, these become `blocks_area` rows instead of thousands of records.
_BLOCK_AREA_METRICS = frozenset({"design.area", "design.instances"})
MAX_BLOCK_ROWS = 300
MAX_BLOCK_DEPTH = 3

_CMP_TO_BETTER = {
    "lessBetter": "less", "moreBetter": "more", "moreBetterBelowTarget": "more",
}

_TAG_SEGMENT_RE = re.compile(r"^([^:]+):(.*)$")


def metric_kind(base_name: str) -> Optional[str]:
    """`None` when `base_name` isn't on the allowlist at all -- the
    caller's own signal to skip this metric entirely."""
    kind = _ALLOWED_METRICS.get(base_name)
    if kind is not None:
        return kind
    for prefix, prefix_kind in _ALLOWED_PREFIXES:
        if base_name.startswith(prefix):
            return prefix_kind
    return None


def parse_metric_name(name: str) -> tuple[str, dict[str, str]]:
    """Split a real Cadence metric name into its base name and dotted
    tag dimensions -- `"timing.setup.wns.path_group:default.analysis_"
    "view:av_normal"` -> `("timing.setup.wns", {"path_group": "default",
    "analysis_view": "av_normal"})`. A tag value's own literal colon is
    escaped as `\\:` (confirmed real, e.g. a delay corner named
    `dc_tt_25c_rctyp\\:both`) and unescaped here; a plain dotted segment
    with no unescaped colon stays part of the base name, in its
    original order (so `clock.skew.skew_group:x.late.skew_band.min`
    yields base `"clock.skew.late.skew_band.min"`, not just the leading
    two segments)."""
    base_parts: list[str] = []
    tags: dict[str, str] = {}
    for part in name.split("."):
        match = _TAG_SEGMENT_RE.match(part)
        if match is None:
            base_parts.append(part)
            continue
        key, value = match.group(1), match.group(2)
        if "\\:" in part and value.count(":") == 0:
            # The escaped colon landed in `value` only when the regex's
            # own first `:` was the escaped one -- re-split on the
            # *real* unescaped colon instead (rare; only matters for a
            # tag value that itself contains one escaped colon).
            real_split = re.search(r"(?<!\\):", part)
            if real_split is not None:
                key, value = part[:real_split.start()], part[real_split.end():]
        tags[key] = value.replace("\\:", ":")
    return ".".join(base_parts), tags


def parse_metric_value(raw: Any) -> Optional[tuple[float, Optional[str]]]:
    """`"34.913 ns"` -> `(34.913, "ns")`; `"0.717257"` -> `(0.717257,
    None)`; a already-numeric JSON value -> `(value, None)`. `None` for
    anything that isn't a real number (a string value like a view name,
    a UUID metadata pointer) -- never guessed."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw), None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    match = re.match(r"^(-?\d+(?:\.\d+)?)\s*([A-Za-z%^0-9/]*)$", text)
    if match is None:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    unit = match.group(2) or None
    return value, unit


def load_flow_metrics(run_directory: Path) -> Optional[dict[str, Any]]:
    """The raw parsed `flow.metrics` document, or `None` for a missing
    or malformed file -- never raises."""
    path = run_directory / "flow.metrics"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _tool_identity(metrics: list[dict[str, Any]]) -> tuple[Optional[str], Optional[str]]:
    by_name = {entry.get("name"): entry.get("value") for entry in metrics}
    tool = by_name.get("flow.tool.name.short")
    version = by_name.get("flow.tool.version")
    return (tool if isinstance(tool, str) else None, version if isinstance(version, str) else None)


def _walk_snapshots(
    node: dict[str, Any], step_path: tuple[str, ...],
    inherited_tool: tuple[Optional[str], Optional[str]] = (None, None),
) -> Iterator[tuple[tuple[str, ...], list[dict[str, Any]], tuple[Optional[str], Optional[str]]]]:
    """Depth-first, yielding one `(step_path, metrics, tool_identity)`
    triple per real node in the tree (the stage itself at `()`, then
    every nested step) -- kept node-at-a-time, not flattened to
    individual entries, so a caller can also read that same node's own
    `flow.tool.name.short`/`flow.tool.version` sibling entries
    (confirmed real and present at most, not quite every, node) instead
    of losing that context per metric. A node with no tool identity of
    its own inherits its nearest ancestor's."""
    metrics = [entry for entry in node.get("metrics", []) or [] if isinstance(entry, dict)]
    tool = _tool_identity(metrics)
    if tool == (None, None):
        tool = inherited_tool
    yield step_path, metrics, tool
    for child in node.get("snapshots", []) or []:
        if isinstance(child, dict) and isinstance(child.get("name"), str):
            yield from _walk_snapshots(child, step_path + (child["name"],), tool)


def extract_qor_metrics(
    run_directory: Path, *, with_design_names: bool = False,
) -> list[dict[str, Any]]:
    """Every real, safe QoR metric this run's own `flow.metrics`
    carries -- `{name, kind, value, unit, better, description, stage,
    step, tool, tool_version, source_file}` plus whichever of
    `analysis_view`/`corner`/`path_group`/`layer`/`type`/`skew_group`
    this particular metric's own name happened to tag (only the
    dimensions actually present, never a padded fixed set). `stage` is
    this run's own top-level snapshot name (`floorplan`, `prects`, ...,
    Cadence's own stage-level name, matching `derive_stage_order`'s own
    names for an unmodified flow); `step` is the dotted path of nested
    snapshot names underneath it, or `None` at the stage level itself.
    `[]` when this run has no `flow.metrics` at all yet.

    `with_design_names=True` also lets through a metric tagged with a
    hierarchy instance (`hinst`, kept as its own key) -- except the
    per-block `design.area`/`design.instances` pair, which
    `extract_block_areas` reports as a capped table instead."""
    data = load_flow_metrics(run_directory)
    if data is None:
        return []
    allowed_tags = _DESIGN_NAME_TAG_KEYS if with_design_names else frozenset()
    metric_cfgs = {
        entry.get("metric"): entry
        for entry in data.get("metric_cfgs", []) or []
        if isinstance(entry, dict) and isinstance(entry.get("metric"), str)
    }
    results: list[dict[str, Any]] = []
    for stage_node in data.get("snapshots", []) or []:
        if not isinstance(stage_node, dict) or not isinstance(stage_node.get("name"), str):
            continue
        stage = stage_node["name"]
        for step_path, metrics, (tool, tool_version) in _walk_snapshots(stage_node, ()):
            for entry in metrics:
                name = entry.get("name")
                if not isinstance(name, str):
                    continue
                base, tags = parse_metric_name(name)
                if (_UNSAFE_TAG_KEYS - allowed_tags) & tags.keys():
                    continue
                if "hinst" in tags and base in _BLOCK_AREA_METRICS:
                    continue
                kind = metric_kind(base)
                if kind is None:
                    continue
                parsed = parse_metric_value(entry.get("value"))
                if parsed is None:
                    continue
                value, inline_unit = parsed
                cfg = metric_cfgs.get(base, {})
                unit = cfg.get("units") or inline_unit
                better = _CMP_TO_BETTER.get(cfg.get("cmp"))
                record: dict[str, Any] = {
                    "name": base, "kind": kind, "value": value, "unit": unit,
                    "better": better, "description": cfg.get("description"),
                    "stage": stage, "step": ".".join(step_path) or None,
                    "tool": tool, "tool_version": tool_version,
                    "source_file": "flow.metrics",
                }
                for key in (
                    "path_group", "analysis_view", "layer", "type", "skew_group", "delay_corner", "hinst",
                ):
                    if key in tags:
                        record[key] = tags[key]
                results.append(record)
    return results


def extract_block_areas(run_directory: Path) -> dict[str, dict[str, Any]]:
    """{stage: {"rows": [{name, area, instances}], "truncated": n}} --
    per-block area and instance count from the `hinst`-tagged
    `design.area`/`design.instances` metrics, as reported by the last
    step in each stage that reports them. Only blocks at most
    MAX_BLOCK_DEPTH hierarchy levels deep, largest MAX_BLOCK_ROWS by
    area; `truncated` counts the blocks left out. Contains real design
    hierarchy names -- for `with_design_names` output only."""
    data = load_flow_metrics(run_directory)
    if data is None:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for stage_node in data.get("snapshots", []) or []:
        if not isinstance(stage_node, dict) or not isinstance(stage_node.get("name"), str):
            continue
        latest: dict[str, dict[str, float]] = {}
        for _step_path, metrics, _tool in _walk_snapshots(stage_node, ()):
            blocks: dict[str, dict[str, float]] = {}
            for entry in metrics:
                name = entry.get("name")
                if not isinstance(name, str) or "hinst:" not in name:
                    continue
                base, tags = parse_metric_name(name)
                block = tags.get("hinst")
                if base not in _BLOCK_AREA_METRICS or not block or set(tags) != {"hinst"}:
                    continue
                parsed = parse_metric_value(entry.get("value"))
                if parsed is None:
                    continue
                field = "area" if base == "design.area" else "instances"
                blocks.setdefault(block, {})[field] = parsed[0]
            if blocks:
                latest = blocks
        if not latest:
            continue
        rows = [
            {
                "name": block, "area": values.get("area"),
                "instances": int(values["instances"]) if "instances" in values else None,
            }
            for block, values in latest.items()
            if block.count("/") < MAX_BLOCK_DEPTH
        ]
        rows.sort(key=lambda row: (-(row["area"] or 0.0), row["name"]))
        kept = rows[:MAX_BLOCK_ROWS]
        result[stage_node["name"]] = {"rows": kept, "truncated": len(latest) - len(kept)}
    return result


# The final per-stage QoR headline `wolf status`, `wolf snapshot` and
# `wolf monitor` show for each stage: {Cadence metric name: (field,
# quantity)}. Only the untagged (design-wide) value of each is read.
_STAGE_QOR_FIELDS: dict[str, tuple[str, str]] = {
    "design.area": ("area_um2", "area"),
    "timing.setup.wns": ("setup_wns_ps", "time"),
    "timing.setup.tns": ("setup_tns_ps", "time"),
    "timing.setup.feps": ("setup_failing_endpoints", "count"),
    "timing.hold.wns": ("hold_wns_ps", "time"),
    "timing.hold.tns": ("hold_tns_ps", "time"),
    "timing.hold.feps": ("hold_failing_endpoints", "count"),
    "power": ("power_mw", "power"),
    "check.drc": ("drc_violations", "count"),
    "route.drc": ("drc_violations", "count"),
}
# {quantity: {unit: factor to the field's own unit}}; a value in a unit
# not listed here is left out rather than guessed.
_UNIT_FACTORS: dict[str, dict[Optional[str], float]] = {
    "time": {"ns": 1000.0, "ps": 1.0, "us": 1e6, "s": 1e12},
    "area": {"um^2": 1.0, "um2": 1.0, "mm^2": 1e6, "mm2": 1e6},
    "power": {"mW": 1.0, "W": 1000.0, "uW": 1e-3, "nW": 1e-6},
    "count": {None: 1.0},
}
# The unit Cadence reports each quantity in when neither the value nor
# the file's metric catalog names one.
_DEFAULT_UNITS: dict[str, Optional[str]] = {"time": "ns", "area": "um^2", "power": "mW", "count": None}

# {file: (signature, {(stage, field): (end time, value)})} -- each
# flow.metrics file is several megabytes and only changes when a stage
# or step ends, so it is read again only when it changed.
_STAGE_QOR_CACHE: dict[Path, tuple[tuple[float, int], dict[tuple[str, str], tuple[float, float]]]] = {}


def _stage_qor_entries(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    try:
        stat = path.stat()
    except OSError:
        return {}
    signature = (stat.st_mtime, stat.st_size)
    cached = _STAGE_QOR_CACHE.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return {}
    entries: dict[tuple[str, str], tuple[float, float]] = {}
    if isinstance(data, dict):
        units = {
            entry.get("metric"): entry.get("units")
            for entry in data.get("metric_cfgs", []) or []
            if isinstance(entry, dict) and isinstance(entry.get("metric"), str)
        }
        stack = [node for node in data.get("snapshots", []) or [] if isinstance(node, dict)]
        while stack:
            node = stack.pop()
            stack.extend(child for child in node.get("snapshots", []) or [] if isinstance(child, dict))
            node_path = node.get("path")
            if not isinstance(node_path, str) or not node_path:
                continue
            stage = node_path.split("/", 1)[0]
            ended = node.get("real_end", node.get("real_start"))
            if not isinstance(ended, (int, float)) or isinstance(ended, bool):
                continue
            for entry in node.get("metrics", []) or []:
                if not isinstance(entry, dict) or entry.get("inherited"):
                    continue
                mapped = _STAGE_QOR_FIELDS.get(entry.get("name"))
                if mapped is None:
                    continue
                field, quantity = mapped
                parsed = parse_metric_value(entry.get("value"))
                if parsed is None:
                    continue
                value, unit = parsed
                if quantity != "count":
                    unit = unit or units.get(entry.get("name")) or _DEFAULT_UNITS[quantity]
                else:
                    unit = None
                factor = _UNIT_FACTORS[quantity].get(unit)
                if factor is None:
                    continue
                key = (stage, field)
                if key not in entries or float(ended) >= entries[key][0]:
                    entries[key] = (float(ended), round(value * factor, 6) + 0.0)
    _STAGE_QOR_CACHE[path] = (signature, entries)
    return entries


def stage_qor(
    run_directory: Path, attempt_starts: Optional[dict[str, Optional[float]]] = None,
) -> dict[str, dict[str, float]]:
    """{stage: {field: value}} -- each stage's final area (um²), setup
    and hold WNS/TNS (ps) and failing endpoints, power (mW) and DRC
    violation count, from the run's `flow.metrics` and the per-stage
    copies Flowtool keeps in `flow.metrics.d/` (each a whole tree as of
    the end of one stage or scheduled flow; the newest has stages the
    main file does not yet).

    A stage's value is the one its latest step reported: the stage's
    report flow when it ran one, otherwise its last summary. Values a
    step only carries over from an earlier one (`inherited`) are
    skipped. `attempt_starts` ({stage: unix time}) leaves out values an
    earlier attempt of a rerun stage reported."""
    files = [run_directory / "flow.metrics"]
    directory = run_directory / "flow.metrics.d"
    try:
        files.extend(sorted(entry for entry in directory.iterdir() if entry.is_file()))
    except OSError:
        pass
    latest: dict[tuple[str, str], tuple[float, float]] = {}
    for path in files:
        for key, (ended, value) in _stage_qor_entries(path).items():
            if key not in latest or ended >= latest[key][0]:
                latest[key] = (ended, value)
    result: dict[str, dict[str, float]] = {}
    for (stage, field), (ended, value) in latest.items():
        start = (attempt_starts or {}).get(stage)
        if start is not None and ended < start:
            continue
        result.setdefault(stage, {})[field] = value
    return {stage: dict(sorted(fields.items())) for stage, fields in result.items()}
