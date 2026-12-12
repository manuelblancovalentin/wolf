"""The opt-in, untested layout-summary step: a separate Innovus process
WOLF starts after a stage finishes successfully, reading that stage's
saved database and writing `wolf.layout.<stage>.json` (schema
`wolf.layout-summary/v1`) next to `flow.metrics`. See
`_data/flows/layout-summary/layout_summary.tcl` and docs/QOR.md.

Off unless an environment sets `backend.cadence-flowtool.layout_summary`.
It never runs inside the flow, so a run that does not enable it is
unchanged (same flow_sha, stage list, and files), and a failure here is
recorded but never fails the run.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Mapping, Optional

from wolf.paths import builtin_flow_root

LAYOUT_SUMMARY_SCHEMA = "wolf.layout-summary/v1"
_SKIPPED_STAGES = frozenset({"syn_generic", "syn_map", "syn_opt", "floorplan"})


def layout_summary_stages(setting: Any) -> Optional[frozenset[str]]:
    """Validate `backend.cadence-flowtool.layout_summary`: `true` (every
    stage after floorplan that leaves a database), a list of stage
    names, or absent/`false` (off -- `None`)."""
    if setting is None or setting is False:
        return None
    if setting is True:
        return frozenset()
    if isinstance(setting, list) and setting and all(isinstance(stage, str) and stage for stage in setting):
        return frozenset(setting)
    raise ValueError(
        "backend.cadence-flowtool.layout_summary must be true, false, or a list of stage names"
    )


def wants_stage(stages: frozenset[str], stage: str) -> bool:
    return stage in stages if stages else stage not in _SKIPPED_STAGES


def script_path() -> Path:
    return builtin_flow_root("layout-summary") / "layout_summary.tcl"


def output_path(run_directory: Path, stage: str) -> Path:
    return run_directory / f"wolf.layout.{stage}.json"


def run_layout_summary(
    run_directory: Path, stage: str, *, innovus: Optional[str] = None,
    environment: Optional[Mapping[str, str]] = None,
) -> str:
    """Run the summary for one finished stage. Returns a short status
    ("written", or why not) and never raises."""
    try:
        database = run_directory / "dbs" / f"{stage}.enc"
        if not database.exists():
            return f"skipped: no database at dbs/{stage}.enc"
        executable = innovus or shutil.which("innovus")
        if not executable:
            return "skipped: innovus not found on PATH"
        output = output_path(run_directory, stage)
        logs = run_directory / "logs"
        logs.mkdir(exist_ok=True)
        variables = dict(os.environ if environment is None else environment)
        variables.update({
            "WOLF_LAYOUT_DB": str(database), "WOLF_LAYOUT_OUT": str(output),
            "WOLF_LAYOUT_STAGE": stage,
        })
        result = subprocess.run(
            [
                executable, "-stylus", "-no_gui", "-batch", "-files", str(script_path()),
                "-log", str(logs / f"wolf.layout.{stage}"),
            ],
            cwd=run_directory, env=variables, check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            return f"failed: innovus exited {result.returncode} (see logs/wolf.layout.{stage}.log)"
        return "written" if output.is_file() else "failed: no output written"
    except Exception as error:  # an opt-in diagnostic must never fail the run
        return f"failed: {error}"


def read_layout_summaries(
    run_directory: Path, *, with_design_names: bool = False,
) -> dict[str, dict[str, Any]]:
    """{stage: summary} for every readable `wolf.layout.<stage>.json` in
    the run. Block names are real design hierarchy names: kept only with
    `with_design_names`, otherwise each block keeps its rectangle and
    instance count without its name."""
    summaries: dict[str, dict[str, Any]] = {}
    for path in sorted(Path(run_directory).glob("wolf.layout.*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(document, dict) or document.get("schema") != LAYOUT_SUMMARY_SCHEMA:
            continue
        stage = document.get("stage")
        if not isinstance(stage, str):
            continue
        summary = {key: value for key, value in document.items() if key not in {"schema", "stage"}}
        blocks = summary.get("blocks")
        if isinstance(blocks, list) and not with_design_names:
            summary["blocks"] = [
                {key: value for key, value in block.items() if key != "name"}
                for block in blocks if isinstance(block, dict)
            ]
        summary["file"] = path.name
        summaries[stage] = summary
    return summaries
