"""`wolf flow describe <package>` -- a flow package's own real stage/step
structure and each leaf step's own real Tcl body, read directly from its
installed content, independent of any particular environment or run.
Schema ``wolf.flow-describe/v1``.

Lets an external tool (a project website, a review slide generator)
link a run to its flow's structure through the run's own
`package`/`revision` alone, without needing read access to WOLF's
package registry itself -- the project publishes this document once
per flow package revision, next to its runs' own snapshots.

Per-step `description`/`inputs`/`outputs`/`options` are not populated:
no real convention for them exists in either a bundled Tcl flow or a
YAML-native (Flowkit-style) project flow today -- a step's own name and
real Tcl/YAML body are the only genuinely available facts. Documented
as a real gap, not silently guessed.

A step's own Tcl body is project-authored code, not WOLF-generated --
it can itself embed a real design hierarchy instance/pin path (seen in
practice inside an illustrative `if {0} {...}` example block in a
project's own clock-tree step). A body matching `_HIERARCHY_PATH_RE`
is withheld whole rather than redacted: a regex can't safely edit Tcl
without risking either a false negative (a leak slips through) or
broken syntax, so the safer, auditable move is to omit the body and
say why, the same "omit, never guess" posture as the metric allowlist
in `backend/cadence_metrics.py`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import yaml

from wolf.backend.flow_features import member_conditions

# A `/`-joined chain of two or more identifier-like segments, each at
# least 3 characters -- matches a real hierarchical instance/pin path
# (`Periphery/Clk_manager/Clksync_dA_reg/CP`) while not matching short
# single-letter enumerations a comment might use (`A/B/C`).
_HIERARCHY_PATH_RE = re.compile(r"/[A-Za-z][A-Za-z0-9_]{2,}(?:/[A-Za-z][A-Za-z0-9_]{2,})+")


def _looks_like_hierarchy_reference(body: str) -> bool:
    return _HIERARCHY_PATH_RE.search(body) is not None

FLOW_DESCRIBE_SCHEMA = "wolf.flow-describe/v1"

# "A few hundred lines at most" -- a step body past this is truncated,
# never silently dropped (the `truncated` flag says so).
_MAX_STEP_BODY_LINES = 400


def _default_flow_steps_files(document: Any, flow_yaml: Path) -> list[Path]:
    """The real Tcl files a YAML-native flow's own top-level
    `default_flow_steps:` key declares (confirmed real, e.g. a project's
    own `flow.template.yaml`) -- absolute paths used as-is, a relative
    one resolved against `flow_yaml`'s own directory. `[]` when the
    document has no such key, the caller's own signal to fall back to
    WOLF's bundled flow file-name convention instead."""
    if not isinstance(document, dict):
        return []
    raw = document.get("default_flow_steps")
    if not isinstance(raw, list):
        return []
    files: list[Path] = []
    for entry in raw:
        if not isinstance(entry, str):
            continue
        candidate = Path(entry)
        if not candidate.is_absolute():
            candidate = flow_yaml.parent / candidate
        if candidate.is_file():
            files.append(candidate)
    return files


def _load_step_bodies(content_path: Path, document: Any, flow_yaml: Path) -> dict[str, str]:
    from wolf.backend.cadence_genus import _FLOW_SCRIPT_NAMES, _extract_step_bodies

    tcl_files = _default_flow_steps_files(document, flow_yaml)
    if not tcl_files:
        tcl_files = [
            content_path / name for name in _FLOW_SCRIPT_NAMES if (content_path / name).is_file()
        ]
    bodies: dict[str, str] = {}
    for path in tcl_files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        bodies.update(_extract_step_bodies(text))
    return bodies


def _describe_member(
    member: str, path: str, membership: dict[str, tuple[str, ...]], step_bodies: dict[str, str],
    conditions: Optional[dict[tuple[Optional[str], str], str]] = None, parent: Optional[str] = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": path, "name": member, "description": None}
    conditions = conditions or {}
    condition = conditions.get((parent, member)) or conditions.get((None, member))
    if condition is not None:
        entry["enabled"] = condition
    if member in membership:
        entry["steps"] = [
            _describe_member(child, f"{path}.{child}", membership, step_bodies, conditions, member)
            for child in membership[member]
        ]
        return entry
    body = step_bodies.get(member)
    if body is None:
        entry["definition"] = None
        entry["truncated"] = False
        return entry
    if _looks_like_hierarchy_reference(body):
        entry["definition"] = None
        entry["truncated"] = False
        entry["withheld"] = "design-hierarchy-reference"
        return entry
    lines = body.splitlines()
    entry["definition"] = "\n".join(lines[:_MAX_STEP_BODY_LINES])
    entry["truncated"] = len(lines) > _MAX_STEP_BODY_LINES
    return entry


def build_flow_description(package_id: str) -> dict[str, Any]:
    """The full `wolf.flow-describe/v1` document for `package_id`'s own
    currently installed, pinned revision (WOLF's package model has no
    multi-revision history per id to select an older one from -- the
    document's own `revision` field is how a consumer confirms which
    one this is). Raises `ValueError` (never silently empty) when the
    package isn't a known identifier, or isn't installed yet."""
    from wolf.package.registry import PackageRegistry
    from wolf.package.store import PackageStore
    from wolf.backend.cadence_genus import _flow_structure_from, derive_stage_order

    manifest = PackageRegistry().get(package_id)
    installed = PackageStore().read(manifest)
    if installed is None:
        raise ValueError(
            f"package {package_id!r} is not installed; run `wolf package install {package_id}` first"
        )
    content_path = installed.content_path
    flow_metadata = manifest.metadata.get("flow", {}) if isinstance(manifest.metadata, dict) else {}
    scripts_metadata = flow_metadata.get("scripts", {}) if isinstance(flow_metadata, dict) else {}
    declared_template = scripts_metadata.get("flow_template")
    flow_yaml = (content_path / declared_template) if declared_template else (content_path / "flow.yaml")

    top_flow, membership, flags = _flow_structure_from(content_path, flow_yaml)
    stage_specs = derive_stage_order(content_path, top_flow, membership, flags)

    try:
        document = yaml.safe_load(flow_yaml.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        document = None
    step_bodies = _load_step_bodies(content_path, document, flow_yaml)
    conditions = member_conditions(document) if isinstance(document, dict) else {}

    stages = []
    for spec in stage_specs:
        stage: dict[str, Any] = {"name": spec.name, "path": spec.path}
        parent = spec.path.rsplit(".", 2)[-2] if "." in spec.path else None
        condition = conditions.get((parent, spec.name)) or conditions.get((None, spec.name))
        if condition is not None:
            stage["enabled"] = condition
        stage["steps"] = [
            _describe_member(member, f"{spec.path}.{member}", membership, step_bodies, conditions, spec.name)
            for member in membership.get(spec.name, ())
        ]
        stages.append(stage)

    return {
        "schema": FLOW_DESCRIBE_SCHEMA,
        "package": str(manifest.identifier),
        "revision": manifest.revision,
        "description": manifest.description,
        "backend": flow_metadata.get("backend"),
        "technology": None,
        "stages": stages,
    }


def _count_steps(steps: list[dict[str, Any]]) -> int:
    total = 0
    for step in steps:
        if "steps" in step:
            total += _count_steps(step["steps"])
        else:
            total += 1
    return total


def render_human(document: dict[str, Any]) -> None:
    """A readable terminal summary -- package identity, then one row
    per stage with its own leaf-step count, mirroring `wolf snapshot`'s
    own key-value-header-plus-table shape."""
    from rich.table import Table

    from wolf import ui

    ui.key_value("Package", document["package"])
    ui.key_value("Revision", document["revision"])
    if document.get("backend"):
        ui.key_value("Backend", document["backend"])
    ui.key_value("Description", document["description"])

    table = Table(show_header=True, header_style="bold cyan", box=None, pad_edge=False)
    table.add_column("Stage")
    table.add_column("Path")
    table.add_column("Steps", justify="right")
    for stage in document["stages"]:
        table.add_row(stage["name"], stage["path"], str(_count_steps(stage["steps"])))
    ui.console.print(table)
