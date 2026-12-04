"""`wolf snapshot --setup`: every variable a run set and passed to
Flowtool, read only from the run's own frozen files. Schema
``wolf.setup/v1``; see docs/SETUP.md.

Sources, all inside the run directory:

* `setup.<design>.yaml` -- the merged setup Flowtool reads through
  `get_flow_config`; one row per leaf value (nested mappings flattened to
  dotted names).
* `wolf.setup-origins.yaml` -- which layer set each top-level key, written
  next to the setup YAML when the run was prepared. A run that predates it
  gets origins only for the keys WOLF itself injects (flagged
  `inferred`), and `null` for the rest -- never a guess.
* `wolf.resolved.yaml` -- the Flowtool command line (run tag, stage range,
  interactive mode).
* `flow.<design>.yaml` -- the enabled flow `features`, when any.

Values are reported as the tool receives them, paths included: this
document exists so the run's owner can check every value, and masking
happens in whatever publishes it. A name containing `/` (a design
hierarchy path) is left out and counted in `withheld`.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Optional

import yaml

from wolf import __version__
from wolf.digest import now_iso
from wolf.status import load_resolved_manifest

SETUP_SCHEMA = "wolf.setup/v1"

# First match wins; a name-based grouping for display only.
_GROUP_RULES: tuple[tuple[str, str], ...] = (
    (r"^(run_directory|reports_dir|outputs_dir|handoff_dir|sources_script|constraints_file|"
     r"technology_script|mmmc_script|overrides_script|cpu_settings|max_cpus_per_server|"
     r"copy_libraries_on_local_tmp_dir|run_tag|from_stage|to_stage|interactive)$", "run"),
    (r"^(design_|top_level_chip$|netlist_in$|uniquify_design$|use_modulename|power_nets$|"
     r"ground_nets$|postsyn_netlists$)", "design"),
    (r"^(library_sets|init_physical_files|std_cell_GDS_files|technology_lefs|cell_lefs|tracks$|"
     r"vths$|metal_stack$|gds_layermap$|dont_use_cells$|wolf_library_corners|analysis_views|"
     r"delay_corners|rc_corners|opconds|timing_conditions|constraint_modes|active_views)", "technology"),
    (r"^(timing_analysis|ocv_mode$|delta_v$)", "timing"),
    (r"^(genus_set_db|syn_)", "synthesis"),
    (r"^(floorplan|init_floorplan|init_def|main_core_site|welltap|add_endcaps|physical_only_cells)", "floorplan"),
    (r"^(init_)", "init"),
    (r"^(place_|tmr_|add_tieoffs|scan_chain|decap_|filler_|add_fillers)", "place"),
    (r"^(cts_|clock_routing)", "cts"),
    (r"^(route_|routing_)", "route"),
    (r"^(signoff_|drc_|lvs_|export_)", "signoff"),
    (r"^(inject)", "flow"),
)


def _group(name: str) -> str:
    top = name.split(".", 1)[0]
    for pattern, group in _GROUP_RULES:
        if re.search(pattern, top):
            return group
    return "other"


def _type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, list):
        return "list"
    return "string"


def _scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)  # dates and other YAML scalars, as text


def _flatten(prefix: str, value: Any, rows: list[tuple[str, Any]]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            _flatten(f"{prefix}.{key}", nested, rows)
    elif isinstance(value, list) and any(isinstance(item, (dict, list)) for item in value):
        for index, item in enumerate(value):
            _flatten(f"{prefix}.{index}", item, rows)
    elif isinstance(value, list):
        rows.append((prefix, [_scalar(item) for item in value]))
    else:
        rows.append((prefix, _scalar(value)))


def _load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None


def _recorded_origins(run_directory: Path) -> Optional[dict[str, dict[str, Any]]]:
    document = _load_yaml(run_directory / "wolf.setup-origins.yaml")
    if not isinstance(document, dict) or document.get("schema") != "wolf.setup-origins/v1":
        return None
    keys = document.get("keys")
    return keys if isinstance(keys, dict) else None


def _inferred_origin(key: str) -> Optional[str]:
    from wolf.backend.cadence_genus import (
        SETUP_ENVIRONMENT_KEYS, SETUP_RUN_PATH_KEYS, SETUP_TECHNOLOGY_KEYS,
    )

    if key in SETUP_RUN_PATH_KEYS:
        return "run"
    if key in SETUP_ENVIRONMENT_KEYS:
        return "environment"
    if key in SETUP_TECHNOLOGY_KEYS:
        return "technology"
    return None


def _command_line_rows(manifest: dict[str, Any], run_directory: Path) -> list[dict[str, Any]]:
    execution = manifest.get("execution")
    commands = execution.get("commands") if isinstance(execution, dict) else None
    if not isinstance(commands, list) or not commands:
        return []
    values: dict[str, Any] = {"run_tag": run_directory.name}
    for key in ("from_stage", "to_stage"):
        if isinstance(manifest.get(key), str):
            values[key] = manifest[key]
    values["interactive"] = any(isinstance(command, list) and "-interactive" in command for command in commands)
    return [
        {"name": name, "value": value, "group": "run", "origin": "command-line",
         "file": "wolf.resolved.yaml", "type": _type(value)}
        for name, value in values.items()
    ]


def setup_file(run_directory: Path, manifest: Optional[dict[str, Any]] = None) -> Optional[Path]:
    """The run's own frozen setup.<design>.yaml, or `None`."""
    manifest = manifest if manifest is not None else (load_resolved_manifest(run_directory) or {})
    design = manifest.get("design")
    design_name = design.get("name") if isinstance(design, dict) else None
    candidates = [run_directory / f"setup.{design_name}.yaml"] if design_name else []
    candidates.extend(sorted(run_directory.glob("setup.*.yaml")))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def build_setup_document(run_directory: Path) -> Optional[dict[str, Any]]:
    """The `wolf.setup/v1` document, or `None` when the run has no frozen
    setup YAML (a backend that doesn't use one, or a run never prepared)."""
    run_directory = Path(run_directory).expanduser().resolve()
    manifest = load_resolved_manifest(run_directory) or {}
    path = setup_file(run_directory, manifest)
    if path is None:
        return None
    document = _load_yaml(path)
    if not isinstance(document, dict):
        return None
    recorded = _recorded_origins(run_directory)
    rows: list[dict[str, Any]] = []
    withheld = 0
    for key, value in document.items():
        flattened: list[tuple[str, Any]] = []
        _flatten(str(key), value, flattened)
        if recorded is not None:
            entry = recorded.get(str(key)) or {}
            origin, overridden, inferred = entry.get("origin"), list(entry.get("overridden") or []), False
        else:
            origin, overridden = _inferred_origin(str(key)), []
            inferred = origin is not None
        for name, leaf in flattened:
            if "/" in name:
                withheld += 1
                continue
            row: dict[str, Any] = {
                "name": name, "value": leaf, "group": _group(name), "origin": origin,
                "file": path.name, "type": _type(leaf),
            }
            if overridden:
                row["overridden"] = overridden
            if inferred:
                row["inferred"] = True
            rows.append(row)
    flow_yaml = path.with_name(path.name.replace("setup.", "flow.", 1))
    flow_document = _load_yaml(flow_yaml) if flow_yaml.is_file() else None
    features = flow_document.get("features") if isinstance(flow_document, dict) else None
    if features:
        value = [_scalar(item) for item in features] if isinstance(features, list) else _scalar(features)
        rows.append({
            "name": "features", "value": value, "group": "flow", "origin": "flow",
            "file": flow_yaml.name, "type": _type(value),
        })
    rows.extend(_command_line_rows(manifest, run_directory))
    return {
        "schema": SETUP_SCHEMA,
        "wolf_version": __version__,
        "run_id": run_directory.name,
        "generated_at": now_iso(),
        "tool": "flowtool",
        "origins_recorded": recorded is not None,
        "withheld": withheld,
        "variables": rows,
    }
