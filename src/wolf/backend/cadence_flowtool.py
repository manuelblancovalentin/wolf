"""Cadence Flowtool backend identity and local dependency checks."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Mapping, Optional, Sequence

from wolf.backend.base import Backend, ValidationItem
from wolf.backend.cadence_genus import (
    STAGE_ORDER, GenusInputs, _run_stage_order, genus_run_active_elapsed, genus_run_metrics,
    genus_run_stage_timestamps,
    genus_run_qor, genus_run_status, prepare_genus_inputs, rollup_stage_states, run_genus,
    stage_attempts, stage_log_location, stage_logs, stage_step_detail, validate_genus,
)
from wolf.backend.cadence_metrics import stage_qor
from wolf.context import ResolvedContext


# {(report kind, parsed field): (stage QoR field, factor)}
_REPORT_FIGURES = {
    ("area", "total_area_um2"): ("area_um2", 1.0),
    ("timing", "worst_slack_ps"): ("setup_wns_ps", 1.0),
    ("timing", "total_negative_slack_ps"): ("setup_tns_ps", 1.0),
    ("timing", "failing_endpoints"): ("setup_failing_endpoints", 1.0),
    ("power", "total_w"): ("power_mw", 1000.0),
}


def _stage_figures(reports: dict, metrics: dict) -> dict[str, dict[str, float]]:
    """One set of figures per stage from its Genus reports and from
    `flow.metrics`. A synthesis stage's reports come first (their area
    includes net area); elsewhere Flowtool's own metrics do. Either
    fills what the other lacks."""
    result: dict[str, dict[str, float]] = {}
    for stage in {*reports, *metrics}:
        parsed = {}
        for (kind, field), (name, factor) in _REPORT_FIGURES.items():
            value = reports.get(stage, {}).get(kind, {}).get(field)
            if value is not None:
                parsed[name] = round(value * factor, 6)
        measured = metrics.get(stage, {})
        merged = {**measured, **parsed} if stage.startswith("syn") else {**parsed, **measured}
        if merged:
            result[stage] = dict(sorted(merged.items()))
    return result


class CadenceFlowtoolBackend(Backend):
    name = "cadence-flowtool"
    description = "Cadence Flowtool/Genus/Innovus compatibility backend"
    adapter_filename = "cadence-flowtool.sh"

    def validate_genus(self, context: ResolvedContext, *, physical: bool = False):
        return validate_genus(context, physical=physical)

    def prepare_genus_inputs(self, context: ResolvedContext, destination) -> GenusInputs:
        return prepare_genus_inputs(context, destination)

    def run_genus(
        self, context: ResolvedContext, *, clean: bool = False, interactive: bool = False,
        from_stage: Optional[str] = None, to_stage: Optional[str] = None, force: bool = False,
    ):
        return run_genus(context, clean=clean, interactive=interactive,
                          from_stage=from_stage, to_stage=to_stage, force=force)

    def stages(self, run_directory: Optional[Path] = None) -> Sequence[str]:
        """The real, selectable stage vocabulary -- WOLF's bundled
        STAGE_ORDER when no run is given yet (shell completion with no
        resolvable environment), or an existing run's own frozen flow
        snapshot (see `_run_stage_order`) once one is -- a project
        flow's own extra stages (design_finishing, export,
        signoff_checks, ...) show up here too, not just the bundled
        nine."""
        if run_directory is None:
            return STAGE_ORDER
        return tuple(stage.name for stage in _run_stage_order(Path(run_directory)))

    def infer_stage_results(self, run_directory):
        """`wolf status`'s real backend-local hook -- genus_run_status
        (flow.status's own canonical-path states, overlaid with
        wolf.step-status's live bare-name data within the current
        invocation's own stage range -- see its own docstring for why:
        a stage flow.status hasn't logged anything for yet still needs
        to show "running" the moment wolf.step-status does), then rolls
        per-step detail up to each of this run's own real stage names
        (rollup_stage_states) -- load_status only ever asks about
        stages() names, so step-level detail alone would otherwise be
        silently dropped if neither source reports a line for the
        stage name itself."""
        run_directory = Path(run_directory)
        _, states = genus_run_status(run_directory)
        return rollup_stage_states(
            states, stages=tuple(self.stages(run_directory)), run_directory=run_directory,
        )

    def extract_metrics(self, run_directory):
        """`wolf status`'s real backend-local hook -- parses Flowtool's
        own `flow.metrics` (see genus_run_metrics's own docstring),
        confirmed real alongside flow.status for any run that has
        actually invoked Flowtool, plus WOLF's own live
        "cadence.active_stage_elapsed_seconds" (see
        genus_run_active_elapsed's own docstring) for however long the
        current invocation has actually been running -- independent of
        flow.metrics' own total_real_seconds, which like flow.status is
        confirmed not promptly updated during a manually-typed
        run_flow."""
        metrics = genus_run_metrics(Path(run_directory))
        stage_times = genus_run_stage_timestamps(Path(run_directory))
        if stage_times:
            # Internal convention, popped by load_status (see there).
            metrics["stage_timestamps"] = stage_times
        # Same convention: the logs of every unfinished stage, which
        # tell load_status when a stage whose process is gone was last
        # active and whether its tool logged a signal.
        logs = {
            stage: stage_logs(Path(run_directory), stage)
            for stage, (start, end) in stage_times.items() if start is not None and end is None
        }
        attempts = stage_attempts(Path(run_directory))
        if any(logs.values()):
            metrics["stage_logs"] = {stage: entries for stage, entries in logs.items() if entries}
        if attempts:
            metrics["stage_attempts"] = {stage: number for stage, (number, _) in attempts.items()}
        active_elapsed = genus_run_active_elapsed(Path(run_directory), stage_times=stage_times)
        if active_elapsed is not None:
            metrics["cadence.active_stage_elapsed_seconds"] = active_elapsed
        qor = genus_run_qor(Path(run_directory))
        if qor:
            metrics["cadence.qor_by_stage"] = qor
        # Same internal convention as above: each stage's final figures.
        figures = _stage_figures(
            qor, stage_qor(Path(run_directory), {stage: start for stage, (_, start) in attempts.items()}),
        )
        if figures:
            metrics["stage_qor"] = figures
        return metrics

    def stage_step_detail(self, run_directory, stage: str):
        """`wolf status --watch`'s expanded live view hook -- the real
        create_flow membership tree, qualified by flow.status's own
        current states (see stage_step_detail's own docstring)."""
        return stage_step_detail(Path(run_directory), stage)

    def latest_log(self, run_directory) -> Optional[Path]:
        """Flowtool's own `flow.latest.log`, a link it moves to each new
        tool session's log (`logs/cts.log1`, say)."""
        link = Path(run_directory) / "flow.latest.log"
        return link if link.exists() else None

    def stage_log(
        self, run_directory, stage: str, step: Optional[str] = None,
    ) -> Optional[tuple[Path, Optional[str]]]:
        return stage_log_location(Path(run_directory), stage, step)

    def validate(
        self, context: Optional[Mapping[str, str]] = None
    ) -> Sequence[ValidationItem]:
        items = []
        for executable in ("flowtool", "python3"):
            location = shutil.which(executable)
            items.append(
                ValidationItem(
                    name=executable,
                    available=location is not None,
                    detail=location or "unavailable",
                )
            )

        if context is not None:
            for key in (
                "RTL_YAML_FILE",
                "YAML_TEMPLATE_FILE",
                "PROCESS_SETUP_COMMON_TEMPLATE",
                "PROCESS_SETUP_HOST_TEMPLATE",
                "PROCESS_FLOW_TEMPLATE",
            ):
                value = context.get(key)
                items.append(
                    ValidationItem(
                        name=key,
                        available=bool(value),
                        detail=value or "not configured",
                    )
                )
        return tuple(items)


CADENCE_FLOWTOOL = CadenceFlowtoolBackend()
