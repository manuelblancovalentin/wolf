"""The structured QoR detail inside Cadence Flowtool's `flow.metrics`:
histograms, layout geometry, and timing paths.

These do not live in the named metric values themselves -- a metric such
as `timing.hold.histogram` or `design.floorplan.image` carries no value
of its own, only a reference `{"metadata": {"id": "<uuid>"}, "name":
...}` into the document's top-level `metadata` object, keyed by type
(`histogram`, `imageplot`, `timing_data`) and then by uuid. Confirmed
against a real run (efpga_fabric.9: 20 histogram, 9 imageplot, 7
timing_data entries, every one referenced from a named metric).

Entry formats, as found in that run:

* `histogram` -- Tcl dict text: `labels {...}` (one per bin),
  `series {<name> {values {...} ...}}`, plus axis captions.
* `imageplot` -- Tcl dict text, one key per layer (`bounding_box`,
  `boundary`, `ports`, `drcs {<category> {data ...}}`,
  `hotspots {<rank>(<score>) {data ...}}`); each `data` is a compact
  shape string: a letter, then comma-separated numbers, where a number
  written `v*n` stands for `v` repeated `n` times. `B` and `P` are read
  as x1,y1,x2,y2 groups, `G` as a polygon's x,y pairs, `C` as x,y,radius
  triples. These meanings are inferred from the real data (every `B`/
  `P` list has a multiple of four numbers, every `C` list a multiple of
  three, the `G` boundary closes on the bounding box); an entry that
  does not fit them is reported as unparsed, never guessed at.
* `timing_data` -- JSON text: a list of path records.

Design names: a timing path's begin/end points name real pins, and its
`pins` list names pins and library cells. The pins list is never
emitted; begin/end points only with `with_design_names=True`.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from wolf.backend.cadence_metrics import _walk_snapshots, parse_metric_name, parse_metric_value
from wolf.tcl_list import TclParseError, split_dict, split_list, to_number

MAX_GEOMETRY_ITEMS = 20_000
MAX_PATHS_PER_CHECK = 20

_CLOCK_TRANSITION_RE = re.compile(
    r"^(?P<base>clock(?:\.[A-Za-z]+)?\.transition\.primary_half_corner\.[A-Za-z]+)"
    r"\.(?P<target>(?:\\\.|[^.])+)\.histogram$"
)
_AXIS_UNIT_RE = re.compile(r"\(([A-Za-z]+)\)")
_HOTSPOT_KEY_RE = re.compile(r"^(?P<rank>\d+)\((?P<score>-?[\d.]+)\)$")


class _ShapeError(ValueError):
    pass


def references_by_stage(data: dict[str, Any]) -> dict[str, dict[str, tuple[str, str, Optional[str]]]]:
    """{stage: {metric name: (uuid, step, type)}} -- the last reference
    to each metric name within each stage, in the order Flowtool
    recorded the steps, so a stage reports its own final value, not an
    intermediate one. `type` is `None` when the uuid is missing from the
    top-level `metadata` object."""
    index = _metadata_index(data)
    result: dict[str, dict[str, tuple[str, str, Optional[str]]]] = {}
    for stage_node in data.get("snapshots", []) or []:
        if not isinstance(stage_node, dict) or not isinstance(stage_node.get("name"), str):
            continue
        stage = stage_node["name"]
        for step_path, metrics, _tool in _walk_snapshots(stage_node, ()):
            for entry in metrics:
                reference = entry.get("metadata")
                name = entry.get("name")
                if not isinstance(reference, dict) or not isinstance(name, str):
                    continue
                uuid = reference.get("id")
                if not isinstance(uuid, str):
                    continue
                kind = index[uuid][0] if uuid in index else None
                result.setdefault(stage, {})[name] = (uuid, ".".join(step_path) or None, kind)
    return result


def _metadata_index(data: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """{uuid: (type, value text)}."""
    index: dict[str, tuple[str, str]] = {}
    metadata = data.get("metadata")
    if not isinstance(metadata, dict):
        return index
    for kind, entries in metadata.items():
        if not isinstance(entries, dict):
            continue
        for uuid, entry in entries.items():
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                index[uuid] = (entry.get("type") or kind, entry["value"])
    return index


def _unescape(text: str) -> str:
    return text.replace("\\.", ".")


def _histogram_identity(name: str) -> dict[str, Any]:
    match = _CLOCK_TRANSITION_RE.match(name)
    if match:
        identity: dict[str, Any] = {"name": f"{match.group('base')}.histogram"}
        parsed = parse_metric_value(_unescape(match.group("target")))
        if parsed is not None:
            identity["target"], identity["unit"] = parsed
        return identity
    plain = _unescape(name)
    views = plain.endswith(".views")
    base, tags = parse_metric_name(plain[: -len(".views")] if views else plain)
    identity = {"name": base, "_series_are_views": views}
    for key in ("path_group", "analysis_view"):
        if key in tags:
            identity[key] = tags[key]
    return identity


def parse_histogram(name: str, text: str) -> list[dict[str, Any]]:
    """One record per series: `{name, series, view|clock, unit, target?,
    bins: [{label, count}]}`. Raises `TclParseError`/`ValueError` on a
    shape this does not recognize."""
    document = split_dict(text)
    if "labels" not in document or "series" not in document:
        raise ValueError("histogram without labels/series")
    labels = [to_number(label) for label in split_list(document["labels"])]
    identity = _histogram_identity(name)
    series_are_views = identity.pop("_series_are_views", False)
    unit = identity.pop("unit", None)
    if unit is None:
        axis = document.get("axis_x") or ""
        axis_match = _AXIS_UNIT_RE.search(axis)
        if axis_match:
            unit = axis_match.group(1)
    records = []
    for series_name, body in split_dict(document["series"]).items():
        values = split_list(split_dict(body).get("values", ""))
        if len(values) != len(labels):
            raise ValueError(f"series {series_name!r} has {len(values)} values for {len(labels)} labels")
        record: dict[str, Any] = {**identity, "series": series_name, "unit": unit}
        if series_are_views:
            record["view"] = series_name
        elif record["name"].startswith("timing."):
            record["clock"] = series_name
        record["bins"] = [
            {"label": label, "count": to_number(value)} for label, value in zip(labels, values)
        ]
        records.append(record)
    return records


def _numbers(data: str) -> tuple[str, list[float]]:
    if not data:
        return "", []
    letter, body = data[0], data[1:]
    if not letter.isalpha():
        raise _ShapeError("shape string without a leading type letter")
    numbers: list[float] = []
    for token in body.split(","):
        if not token:
            continue
        value, _, repeat = token.partition("*")
        try:
            number = float(value)
            count = int(repeat) if repeat else 1
        except ValueError as error:
            raise _ShapeError(f"non-numeric shape token {token!r}") from error
        numbers.extend([number] * count)
    return letter, numbers


def _round(value: float) -> float:
    return round(value, 2)


def _rects(data: str) -> list[list[float]]:
    letter, numbers = _numbers(data)
    if not numbers:
        return []
    if letter not in "BP" or len(numbers) % 4:
        raise _ShapeError(f"{letter!r} shape with {len(numbers)} numbers is not x1,y1,x2,y2 groups")
    rects = []
    for index in range(0, len(numbers), 4):
        x1, y1, x2, y2 = numbers[index:index + 4]
        rects.append([_round(min(x1, x2)), _round(min(y1, y2)), _round(max(x1, x2)), _round(max(y1, y2))])
    return rects


def _polygon(data: str) -> list[list[float]]:
    letter, numbers = _numbers(data)
    if letter != "G" or len(numbers) % 2:
        raise _ShapeError(f"{letter!r} shape is not a polygon of x,y pairs")
    return [[_round(numbers[index]), _round(numbers[index + 1])] for index in range(0, len(numbers), 2)]


def _points(data: str) -> list[list[float]]:
    letter, numbers = _numbers(data)
    if not numbers:
        return []
    if letter != "C" or len(numbers) % 3:
        raise _ShapeError(f"{letter!r} shape is not x,y,radius triples")
    return [[_round(numbers[index]), _round(numbers[index + 1])] for index in range(0, len(numbers), 3)]


def parse_imageplot(text: str) -> tuple[dict[str, Any], list[str]]:
    """(geometry fragment, unrecognized section names). The fragment has
    whichever of `die`/`boundary`/`ports`/`drc`/`hotspots` this entry
    carries."""
    fragment: dict[str, Any] = {}
    unknown: list[str] = []
    if not text.strip():
        return fragment, unknown
    for section, body in split_dict(text).items():
        if section == "bounding_box":
            numbers = [float(word) for word in split_list(body)]
            if len(numbers) != 4:
                raise _ShapeError("bounding_box is not four numbers")
            fragment["die"] = [_round(number) for number in numbers]
        elif section == "boundary":
            fragment["boundary"] = _polygon(split_dict(body).get("data", ""))
        elif section == "ports":
            fragment["ports"] = _points(split_dict(body).get("data", ""))
        elif section == "drcs":
            fragment["drc"] = [
                {"type": category, "rect": rect}
                for category, category_body in split_dict(body).items()
                for rect in _rects(split_dict(category_body).get("data", ""))
            ]
        elif section == "hotspots":
            hotspots = []
            for key, hotspot_body in split_dict(body).items():
                match = _HOTSPOT_KEY_RE.match(key)
                if match is None:
                    raise _ShapeError(f"hotspot key {key!r} is not <rank>(<score>)")
                for rect in _rects(split_dict(hotspot_body).get("data", "")):
                    hotspots.append({
                        "rank": int(match.group("rank")), "score": float(match.group("score")),
                        "rect": rect,
                    })
            fragment["hotspots"] = hotspots
        else:
            unknown.append(section)
    return fragment, unknown


def _cap_geometry(geometry: dict[str, Any]) -> dict[str, Any]:
    """At most MAX_GEOMETRY_ITEMS shapes per stage, filled in priority
    order (hotspots, drc, boundary points, ports); `truncated` counts
    what was left out."""
    budget = MAX_GEOMETRY_ITEMS
    truncated = 0
    for key in ("hotspots", "drc", "boundary", "ports"):
        items = geometry.get(key)
        if not isinstance(items, list):
            continue
        kept = items[:max(budget, 0)]
        truncated += len(items) - len(kept)
        budget -= len(kept)
        geometry[key] = kept
    geometry["truncated"] = truncated
    return geometry


def _path_record(raw: dict[str, Any], with_design_names: bool) -> Optional[dict[str, Any]]:
    parsed = parse_metric_value(raw.get("slack"))
    if parsed is None:
        return None
    slack, unit = parsed
    record: dict[str, Any] = {
        "check_type": raw.get("check_type"), "slack": slack, "unit": unit,
        "path_group": raw.get("path_group_name"), "view": raw.get("view_name"),
        "launch_clock": raw.get("launch_clock"), "capture_clock": raw.get("capture_clock"),
        "depth": raw.get("depth") if isinstance(raw.get("depth"), int) else None,
    }
    if with_design_names:
        record["start"] = raw.get("begin_point")
        record["end"] = raw.get("end_point")
    return record


def parse_timing_data(text: str, with_design_names: bool) -> list[dict[str, Any]]:
    raw = json.loads(text)
    if not isinstance(raw, list):
        raise ValueError("timing_data is not a list of paths")
    return [
        record for record in (
            _path_record(entry, with_design_names) for entry in raw if isinstance(entry, dict)
        ) if record is not None
    ]


def _worst_paths(paths: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_check: dict[str, list[dict[str, Any]]] = {}
    for path in paths:
        by_check.setdefault(path.get("check_type") or "unknown", []).append(path)
    worst: list[dict[str, Any]] = []
    for check in sorted(by_check):
        worst.extend(sorted(by_check[check], key=lambda path: path["slack"])[:MAX_PATHS_PER_CHECK])
    return worst


def stage_details(data: dict[str, Any], *, with_design_names: bool = False) -> dict[str, dict[str, Any]]:
    """{stage: {histograms, geometry, paths, unparsed}} for every stage
    whose own metrics reference at least one metadata entry."""
    index = _metadata_index(data)
    details: dict[str, dict[str, Any]] = {}
    for stage, references in references_by_stage(data).items():
        histograms: list[dict[str, Any]] = []
        geometry: dict[str, Any] = {}
        unparsed: list[dict[str, Any]] = []
        paths_by_name: dict[str, list[dict[str, Any]]] = {}
        for name, (uuid, step, kind) in references.items():
            if kind is None:
                unparsed.append({"kind": None, "name": name, "reason": "no metadata entry for this reference"})
                continue
            text = index[uuid][1]
            try:
                if kind == "histogram":
                    histograms.extend({**record, "step": step} for record in parse_histogram(name, text))
                elif kind == "imageplot":
                    fragment, unknown = parse_imageplot(text)
                    geometry.update(fragment)
                    unparsed.extend(
                        {"kind": kind, "name": name, "reason": f"unrecognized section {section!r}"}
                        for section in unknown
                    )
                elif kind == "timing_data":
                    paths_by_name[name] = parse_timing_data(text, with_design_names)
                else:
                    unparsed.append({"kind": kind, "name": name, "reason": "unrecognized metadata type"})
            except (TclParseError, _ShapeError, ValueError) as error:
                unparsed.append({"kind": kind, "name": name, "reason": str(error)})
        # The untagged `timing.<check>.paths` already covers every path
        # group; a path-group-tagged subset is used only when it is all
        # a stage has for that check.
        paths: list[dict[str, Any]] = []
        for check in ("setup", "hold"):
            untagged = paths_by_name.get(f"timing.{check}.paths")
            if untagged is not None:
                paths.extend(untagged)
            else:
                for name, records in paths_by_name.items():
                    if name.startswith(f"timing.{check}.paths."):
                        paths.extend(records)
        for name, records in paths_by_name.items():
            if not any(name.startswith(f"timing.{check}.paths") for check in ("setup", "hold")):
                paths.extend(records)
        details[stage] = {
            "histograms": histograms,
            "geometry": _cap_geometry(geometry) if geometry else None,
            "paths": _worst_paths(paths),
            "unparsed": unparsed,
        }
    return details
