"""Backend identity and backend-local validation metadata."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Mapping, Optional, Sequence

if TYPE_CHECKING:
    from wolf.context import ResolvedContext


@dataclass(frozen=True)
class ValidationItem:
    name: str
    available: bool
    detail: str


class Backend(ABC):
    """Installed-CLI view of a built-in execution backend.

    Legacy execution remains in the shell adapter named by ``adapter_filename``.
    The shell adapter implements validate/plan/prepare/stages/run_stage until the
    generic run lifecycle migrates to Python.
    """

    name: str
    description: str
    adapter_filename: str

    @abstractmethod
    def validate(
        self, context: Optional[Mapping[str, str]] = None
    ) -> Sequence[ValidationItem]:
        """Return backend-local dependency/configuration checks."""

    def execution_environment(
        self, context: Optional[Mapping[str, str]] = None
    ) -> Mapping[str, str]:
        """Return backend-local values resolved for the execution subprocess."""
        return {}

    def prepare_execution(self, context: "ResolvedContext") -> Mapping[str, str]:
        """Prepare backend-native inputs and return subprocess-only values."""
        return self.execution_environment(context.values)

    def extract_metrics(self, run_directory):
        """Return optional semantic metrics parsed from a completed run."""
        return {}

    def infer_stage_results(self, run_directory):
        """Return backend-owned stage evidence for legacy runs."""
        return {}

    def stage_step_detail(
        self, run_directory, stage: str
    ) -> Sequence[tuple[str, str, Optional[float]]]:
        """Return (label, status, elapsed_seconds) triples for one
        stage's own immediate real sub-steps, in execution order, for
        `wolf status --watch`'s expanded live view of whichever stage
        is currently running -- elapsed_seconds is None unless a
        backend has a live source for how long that one step has
        actually been running (see cadence_genus.stage_step_detail for
        the one real implementation). Defaults to () -- a backend with
        no finer-than-stage granularity (e.g. ORFS, tracked only via
        wolf.stage-results) simply has nothing more to show, and the
        watch panel omits the tree."""
        return ()

    def stage_log(
        self, run_directory: Path, stage: str, step: Optional[str] = None,
    ) -> Optional[tuple[Path, Optional[str]]]:
        """The log of a stage, or of one of its steps, as (file,
        pattern of the line the step starts at in it, or None). None
        when there is no log."""
        return None

    def latest_log(self, run_directory) -> Optional[Path]:
        """The log the run is writing now (or wrote last), for `wolf
        monitor`'s log panel. None when the backend names none."""
        return None
