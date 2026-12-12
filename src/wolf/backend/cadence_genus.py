"""Generic mixed-language Cadence Genus input preparation.

This module consumes resolved WOLF source metadata only.  It deliberately has
no knowledge of ESP, FABulous, or any generator-specific conventions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Mapping, NamedTuple, Optional, Union

import yaml

from wolf.backend.cadence_genus_setup import (
    design_setup_path, flow_design_setup_keys, load_design_setup,
)
from wolf.context import ResolvedContext, ResolvedTechnology
from wolf import flow_snapshot
from wolf.paths import builtin_flow_root


@dataclass(frozen=True)
class GenusValidation:
    name: str
    available: bool
    detail: str


@dataclass(frozen=True)
class GenusInputs:
    directory: Path
    scripts_directory: Path
    technology_script: Path | None
    mmmc_script: Path | None
    overrides_script: Path | None
    source_script: Path
    flow_config_script: Path
    flow_root: Path
    setup_yaml: Path | None
    flow_yaml: Path
    manifest: Path


# Genus must parse RTL in synthesis mode.  These are backend policy, not
# package metadata, and are therefore added only to emitted Genus inputs.
GENUS_REQUIRED_DEFINES = ("SYNTHESIS",)

# backend.cadence-flowtool (wolf.yaml) now carries only genuinely
# environment-level choices -- which setup/flow Flowtool templates to
# render. Every design-tuning knob that used to live here (genus set_db
# overrides, active_views, cts, tieoffs, clock_routing, postsyn_netlists,
# inject) moved to the design's own setup.<design_name>.yaml -- see
# cadence_genus_setup.DESIGN_SETUP_ALLOWED_KEYS and _design_setup, below.
_ALLOWED_CADENCE_FLOWTOOL_OVERRIDES = frozenset({"flowtool", "layout_summary"})
_ALLOWED_ACTIVE_VIEWS_KEYS = frozenset({"setup", "hold"})
_ALLOWED_INJECT_PHASES = frozenset({"pre", "post"})
_ALLOWED_CLOCK_ROUTING_TYPE_NAMES = frozenset({"top", "trunk", "leaf"})
_ALLOWED_CLOCK_ROUTING_TYPE_KEYS = frozenset(
    {"route_rule", "top_preferred_layer", "bottom_preferred_layer"}
)

# The institution-supplied Flowtool project descriptors this backend renders
# WOLF's resolved values into (see _flowtool_templates/_render_template).
# WOLF does not know or ship Cadence's YAML flow-descriptor schema -- these
# are the institution's own files, referenced only by path.
_ALLOWED_FLOWTOOL_OVERRIDES = frozenset({"setup_template", "flow_template"})

_SCRIPTS_DIR_RE = re.compile(r"^scripts\.(\d+)$")

# Canonical stage order -- must match the real create_flow names in
# _data/flows/cadence-genus/common_flows.tcl exactly, since these are passed
# verbatim as Flowtool's own -from/-to flow-range arguments (see
# `_resolve_stage_range`). elaborate is no longer independently selectable:
# it is a step *inside* the syn_generic flow now (real Flowtool -from/-to
# selects by flow name, not by step name within one), matching how the
# real Stylus flow this was adapted from also only exposes
# syn_generic/syn_map/syn_opt/floorplan/prects/cts/postcts/route/postroute
# as resumable flows -- the exact same split the reference flow's own
# `synthesis`/`implementation` top-level flows draw.
#
# Both sections run through the exact same mechanism (run_genus allocates
# one numbered run and invokes the real `flowtool` binary once per stage,
# never `genus`/`innovus` directly) -- there is no separate "Innovus
# path"; a stage name here is just which named Flowtool flow this
# invocation selects.
SYNTHESIS_STAGES = ("syn_generic", "syn_map", "syn_opt")
IMPLEMENTATION_STAGES = ("floorplan", "prects", "cts", "postcts", "route", "postroute")
STAGE_ORDER = SYNTHESIS_STAGES + IMPLEMENTATION_STAGES

# `flow.name` values remain supported as shorthand for the common "run
# everything through X" range -- not a separate mechanism.
FLOW_GENUS_SYN_GENERIC = "genus-syn-generic"
FLOW_GENUS_SYN_MAP = "genus-syn-map"
FLOW_GENUS_SYN_OPT = "genus-syn-opt"

_FLOW_NAME_STAGE_RANGE: Mapping[str, str] = {
    FLOW_GENUS_SYN_GENERIC: "syn_generic",
    FLOW_GENUS_SYN_MAP: "syn_map",
    FLOW_GENUS_SYN_OPT: "syn_opt",
}

_SYNTHESIS_STAGE_NETLIST_SUFFIX = {
    "syn_generic": "generic",
    "syn_map": "mapped",
    "syn_opt": "opt",
}


_YAML_CACHE: dict[str, tuple[tuple[int, int], Any]] = {}


def _load_yaml_cached(path: Path) -> Any:
    """`yaml.safe_load` of a file, reused while the file is unchanged
    (same modification time and size). The status views (`wolf
    monitor` refreshes every 1.5 s) read the same frozen manifest and
    flow YAML many times per refresh. Callers must not modify the
    returned object. Raises OSError/yaml.YAMLError like a plain load."""
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    key = str(path)
    cached = _YAML_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    if len(_YAML_CACHE) > 64:
        _YAML_CACHE.clear()
    _YAML_CACHE[key] = (stamp, document)
    return document


def _context_stage_order(context: ResolvedContext) -> tuple["StageSpec", ...]:
    """The real, selectable -from/-to vocabulary for this context's own
    flow (bundled or a project's own) -- see `derive_stage_order`. The
    top flow's name is read directly from whichever flow_template this
    context resolves to (`flow_current:`, never a `${TOKEN}`), so this
    works even before a run exists yet (`wolf run --plan`, shell
    completion)."""
    flow_root = _flow_root(context)
    _, flow_template = _flowtool_templates(context, flow_root)
    top_flow, membership, flags = _flow_structure_from(flow_root, flow_template)
    return derive_stage_order(flow_root, top_flow, membership, flags) or _bundled_stage_order()


def _bundled_stage_order() -> tuple["StageSpec", ...]:
    """WOLF's fixed STAGE_ORDER/topology, as StageSpecs -- the fallback
    for a flow_root with no parseable create_flow declarations at all
    (a minimal fixture exercising something unrelated, a genuinely
    unparseable custom flow, or a run too old to carry the manifest
    keys `_run_stage_order` needs), as if this derivation never
    existed."""
    return tuple(
        StageSpec(
            name=stage, path=f"block.{_STAGE_TOPLEVEL_FLOW[stage]}.{stage}",
            toplevel=_STAGE_TOPLEVEL_FLOW[stage], ambiguous=False,
        )
        for stage in STAGE_ORDER
    )


def _run_stage_order(run_directory: Path) -> tuple["StageSpec", ...]:
    """The real, selectable stage vocabulary for an *existing* run,
    derived from its own frozen flow-script snapshot
    (generated.files.flowtool_scripts_directory in wolf.resolved.yaml)
    -- not the live project flow package, which may have moved on
    since this run started. This is the direct fix for the gap
    `rollup_stage_states`'s own docstring and the CHANGELOG both
    flagged: a project's own expanded step list used to always reflect
    the bundled flow's steps, never the run's real ones.

    Degrades to `_bundled_stage_order()` for a run with no manifest,
    an unreadable one, or one too old to carry these keys -- never
    raises."""
    structure = _run_flow_structure(run_directory)
    if structure is None:
        return _bundled_stage_order()
    flow_root, top_flow, membership, flags = structure
    return derive_stage_order(flow_root, top_flow, membership, flags) or _bundled_stage_order()


def _run_flow_structure(
    run_directory: Path,
) -> Optional[tuple[Path, str, dict[str, tuple[str, ...]], dict[str, str]]]:
    """`_run_stage_order`'s own lookup, factored out so
    `stage_step_detail` and `_run_stage_canonical_path_prefixes` can
    reuse the exact same frozen flow identity and membership/flag maps
    for an extra (non-STAGE_ORDER) stage, instead of the bundled ones.
    Returns None wherever `_run_stage_order` would have degraded to the
    bundled fallback.

    `scripts_directory`/`flow_yaml` are themselves frozen top-level
    wolf.resolved.yaml keys (prepare_genus_inputs' own manifest,
    carried through freeze_run_manifest unchanged) -- the run's own
    real flow identity, not the live project package, which may have
    moved on since this run started. Whether the membership/flags come
    from that frozen flow_yaml's own YAML-native `flows:` key or its
    frozen Tcl scripts is `_flow_structure_from`'s own decision, made
    the same way here as for a not-yet-run context
    (`_context_stage_order`)."""
    manifest_path = run_directory / "wolf.resolved.yaml"
    try:
        manifest = _load_yaml_cached(manifest_path)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(manifest, dict):
        return None
    scripts_directory = manifest.get("scripts_directory")
    flow_yaml = manifest.get("flow_yaml")
    if not scripts_directory or not flow_yaml:
        return None
    try:
        top_flow, membership, flags = _flow_structure_from(
            Path(scripts_directory), Path(flow_yaml),
        )
    except OSError:
        return None
    return Path(scripts_directory), top_flow, membership, flags


def _resolve_stage_token(derived: tuple["StageSpec", ...], token: str) -> Optional[int]:
    """The derived-order index `token` selects: an exact dotted path
    always works (even for a name that's ambiguous elsewhere); a bare
    name works only when it is unique across the whole derived order."""
    for index, stage in enumerate(derived):
        if token == stage.path:
            return index
    for index, stage in enumerate(derived):
        if not stage.ambiguous and token == stage.name:
            return index
    return None


def _resolve_stage_indices(
    context: ResolvedContext, from_stage: Optional[str], to_stage: Optional[str],
) -> tuple[tuple["StageSpec", ...], int, int]:
    """`_resolve_stage_range`'s real implementation, returning the full
    derived order plus the resolved (from, to) positions within it --
    `prepare_genus_inputs` needs the positions themselves to slice the
    derived order correctly even for an ambiguous name (resolved via its
    caller-given dotted path, not by re-searching for the bare name
    afterward, which could land on the wrong one of two same-named
    stages)."""
    derived = _context_stage_order(context)
    choices = [stage.selector() for stage in derived] or list(STAGE_ORDER)

    def group_bounds(toplevel: str) -> tuple[int, int]:
        indices = [index for index, stage in enumerate(derived) if stage.toplevel == toplevel]
        return indices[0], indices[-1]

    if from_stage is None and to_stage is None:
        # `flow.name` is recognized as shorthand for "all stages through
        # X" only when it's one of the three known genus-syn-*/
        # FLOW_GENUS_SYN_* values -- `flow.name` is also just a plain
        # label in every other case (the bundled default flow's own
        # literal "default", or a real installed flow package's own
        # manifest name, e.g. "orfs" or an institution's own flow name),
        # and must never block the sensible default range just because
        # it doesn't happen to match one of the three shorthands. With
        # neither given and no recognized shorthand, the default is the
        # complete synthesis flow (unchanged: a project flow with extra
        # stages past postroute must not make an existing bare `wolf
        # run` suddenly run all the way through them).
        flow_name = context.flow_name or FLOW_GENUS_SYN_OPT
        default_to = _FLOW_NAME_STAGE_RANGE.get(flow_name, SYNTHESIS_STAGES[-1])
        start = _resolve_stage_token(derived, STAGE_ORDER[0])
        end = _resolve_stage_token(derived, default_to)
        if start is None or end is None:
            raise ValueError(f"unsupported stage {STAGE_ORDER[0]!r}; expected one of {choices}")
        return derived, start, end

    # A single explicit endpoint fills the other end with the *same
    # section's* boundary, not the whole derived order's edge -- `-from
    # syn_map` alone still means "through syn_opt", and `-from
    # floorplan` alone means "through this flow's last implementation-
    # section stage" (postroute for the bundled flow; a project flow
    # extending implementation past postroute fills through its own
    # last one instead). Giving both endpoints explicitly may still
    # cross sections (e.g. `-from syn_generic -to postroute` for the
    # whole `block`, or crossing from `implementation` into `export`),
    # matching the reference flow's own `block` flow spanning
    # `synthesis`+`implementation`.
    if from_stage is None:
        to_index = _resolve_stage_token(derived, to_stage)
        if to_index is None:
            raise ValueError(f"unsupported stage {to_stage!r}; expected one of {choices}")
        start, _ = group_bounds(derived[to_index].toplevel)
        from_stage = derived[start].selector()
    if to_stage is None:
        from_index = _resolve_stage_token(derived, from_stage)
        if from_index is None:
            raise ValueError(f"unsupported stage {from_stage!r}; expected one of {choices}")
        _, end = group_bounds(derived[from_index].toplevel)
        to_stage = derived[end].selector()

    from_index = _resolve_stage_token(derived, from_stage)
    if from_index is None:
        raise ValueError(f"unsupported stage {from_stage!r}; expected one of {choices}")
    to_index = _resolve_stage_token(derived, to_stage)
    if to_index is None:
        raise ValueError(f"unsupported stage {to_stage!r}; expected one of {choices}")
    if from_index > to_index:
        raise ValueError(f"-from {from_stage!r} comes after -to {to_stage!r}")
    return derived, from_index, to_index


def _resolve_stage_range(
    context: ResolvedContext, from_stage: Optional[str], to_stage: Optional[str]
) -> tuple[str, str]:
    """Return the (from, to) stage *names* this run should execute --
    see `_resolve_stage_indices` for the real logic. An explicit
    -from/-to pair (checkpoint reuse's real primitive) always wins over
    any default."""
    derived, start, end = _resolve_stage_indices(context, from_stage, to_stage)
    return derived[start].name, derived[end].name


def _requires_physical_views(
    context: ResolvedContext, from_stage: str, to_stage: str,
) -> bool:
    """Any stage outside the pure-synthesis section needs LEF/RC before
    Flowtool is even invoked -- Innovus cannot do anything physical
    without them, unlike Genus's synthesis stages where physical views
    are optional. Generalized off this context's own derived stage
    order: a range is synthesis-only (no physical views needed) only
    when every stage in it shares the bundled flow's own "synthesis"
    toplevel; any other toplevel (the bundled "implementation", or any
    project-declared section like "export"/"signoff_checks") assumes
    physical views are required -- a safe, imprecise default for an
    unrecognized toplevel (an unnecessary check costs a validation
    message, not a broken run)."""
    derived, start, end = _resolve_stage_indices(context, from_stage, to_stage)
    return any(stage.toplevel != "synthesis" for stage in derived[start:end + 1])


def _tcl_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _tcl_quote(value)
    raise ValueError(f"Genus set_db override values must be scalar, got {type(value).__name__}")


def _effective_genus_threads(context: ResolvedContext) -> Optional[int]:
    """Resolve the CPU/thread count Genus should use, if any.

    WOLF's own canonical ``resources.threads`` wins when set. Otherwise, the
    backend honors GENUS_NUM_CPUS if the environment declared it -- a
    long-standing Cadence-flow convention, recognized here as backend-native
    policy rather than promoted into canonical WOLF semantics. Reading it
    from context.env_vars (not the ambient process environment) keeps the
    resolved value reproducible and recorded in provenance.
    """
    if context.threads:
        return context.threads
    raw = context.env_vars.get("GENUS_NUM_CPUS")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"env.GENUS_NUM_CPUS must be an integer, got {raw!r}") from None


def _flow_root(context: ResolvedContext) -> Path:
    """Locate the real, editable Tcl scripts that define this run's flow.

    An installed flow package (a project's own `wolf flow init` clone) wins
    when the environment references one *and* it actually contains Genus's
    real create_flow sequencing (common_flows.tcl) -- an environment's flow
    package may belong to a different backend entirely (e.g. flow/orfs),
    which is not this flow's root. Otherwise WOLF's own bundled default flow
    scripts are used. Either way, these are ordinary files on disk --
    readable, browsable, and never regenerated by WOLF.
    """
    package_path = context.package_paths.get("flow")
    if package_path is not None and (package_path / "common_flows.tcl").is_file():
        return package_path
    return builtin_flow_root("cadence-genus")


_TCL_LIST_WORD_SPECIAL = set(' \t\n{}[]$;"\\')


def _tcl_list_word(value: str) -> str:
    """Render one Tcl list element, quoting only when the element
    actually needs it (whitespace or Tcl-special characters) -- a plain
    bareword like `typical` or `M6:M5` is written as-is.

    This matters because the *outer* `{...}` added by `_tcl_list` is
    itself only ever a single level of Tcl quoting: whatever parses
    that outer brace (`set`, or the Tcl command
    the list literal is embedded directly into, e.g. `-library_sets
    {...}`) strips it once and stores/passes the *inner* text as-is.
    Brace-quoting every element unconditionally -- the previous
    behaviour -- added a second, un-stripped layer: a direct variable
    substitution (`set_analysis_view -setup $wolf_setup_views`, a plain
    word substitution, not a list-reparsing command) then received the
    literal text `{typical}`, braces included, instead of `typical`.
    Confirmed empirically with real tclsh: `set v {{typical}}` stores
    the literal string `{typical}`; substituting `$v` into a command
    argument position passes that string verbatim, braces and all.

    Quoting only when needed avoids that extra layer while still
    producing a valid Tcl list: `llength`/`lindex`/`foreach` (which
    *do* re-parse their argument as a list) see exactly the intended
    elements either way, and a bareword word needs no quoting at all
    for either consumption style to see it clean.
    """
    if value == "":
        return "{}"
    if not any(ch in _TCL_LIST_WORD_SPECIAL for ch in value):
        return value
    if "{" in value or "}" in value:
        raise ValueError(f"cannot represent Tcl list element containing braces: {value!r}")
    return "{" + value + "}"


def _tcl_list(values: tuple[str, ...]) -> str:
    """A real Tcl list literal, written as a single `{...}`-quoted word
    whose elements are each quoted only when necessary (see
    `_tcl_list_word`).

    Confirmed real production bug this fixes: the original writer
    double-quoted each element (`"typical"`); the later first attempt
    at a fix brace-quoted every element *and* kept the outer brace,
    adding an un-stripped extra quoting layer instead. Either bug was
    invisible to Tcl's own list-aware commands (`foreach`/`llength`/
    `lindex`/`concat`, which re-parse a string as a Tcl list and strip
    one layer of embedded quoting transparently), but not to a command
    that receives its argument via plain word substitution without
    re-parsing it as a list -- confirmed real: `set_analysis_view
    -setup $wolf_setup_views` failed with `Can not find 'analysis
    view' object with the name '"wcl"'` (quote-character bug) and,
    after the first fix attempt, would have received `{wcl}` (brace
    bug) instead of a clean `wcl`.
    """
    return "{" + " ".join(_tcl_list_word(value) for value in values) + "}"


def _cadence_flowtool_overrides(context: ResolvedContext) -> Mapping[str, Any]:
    overrides = context.backend_overrides.get("cadence-flowtool", {})
    if not isinstance(overrides, Mapping):
        raise ValueError("backend.cadence-flowtool must be a mapping")
    unknown = set(overrides) - _ALLOWED_CADENCE_FLOWTOOL_OVERRIDES
    if unknown:
        raise ValueError(f"unsupported backend.cadence-flowtool override: {sorted(unknown)[0]}")
    return overrides


def _design_setup(context: ResolvedContext) -> Mapping[str, Any]:
    """The parsed, top-level-key-validated content of this design's
    setup.<design_name>.yaml (<project_root>/inputs/env/<design_name>/),
    if a project root and design name are both known and the file exists
    -- {} otherwise, same as an unconfigured design-level knob always
    did. Every function below reads from this single source instead of
    backend_overrides["cadence-flowtool"] -- cts/tieoffs/clock_routing/
    active_views/genus_set_db/postsyn_netlists/inject all moved out of
    wolf.yaml into this file (see cadence_genus_setup's own module
    docstring for why)."""
    if context.project_root is None or not context.design_name:
        return {}
    extra_keys = flow_design_setup_keys(context.design_setup_template)
    return load_design_setup(
        design_setup_path(context.project_root, context.design_name), extra_keys=extra_keys,
    )


def _genus_set_db_overrides(setup: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    """Return ordered, validated set_db overrides from this design's
    setup.yaml genus_set_db key. `setup` is this design's own parsed
    setup.<design>.yaml (see _design_setup) -- passed in directly, not
    a full ResolvedContext, so `wolf env set` can run this same
    validation eagerly against just the one key being set, before a
    run context exists at all."""
    set_db = setup.get("genus_set_db") or {}
    if not isinstance(set_db, Mapping):
        raise ValueError("genus_set_db must be a mapping")
    return tuple(sorted(set_db.items()))


def _active_views_overrides(
    setup: Mapping[str, Any], technology: Optional[ResolvedTechnology] = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Validate this design's setup.yaml active_views.{setup,hold} -> an
    (setup_views, hold_views) pair, each a tuple of declared analysis-view
    (corner) names -- empty when not overridden, which keeps today's
    default behaviour (every declared view active for both setup and
    hold, applied by genus_turn_on_analysis_views in every implementation
    stage after the Genus handoff). A real run with every corner active
    throughout place/CTS/route is far heavier than needed; this lets a
    project narrow which views matter for early implementation stages
    (e.g. just the slowest/fastest corner) while still checking every
    corner later (route/signoff), without touching the Tcl.

    Every named view is validated against the resolved technology's own
    declared timing corners when any are resolved -- a typo here should
    fail before Innovus ever starts, not produce a confusing
    set_analysis_view error. One uniform pair applies to every
    implementation stage (not yet selectable per stage); narrowing that
    further is a real possible follow-up, not implemented here.
    """
    active_views = setup.get("active_views") or {}
    if not isinstance(active_views, Mapping):
        raise ValueError("active_views must be a mapping")
    unknown = set(active_views) - _ALLOWED_ACTIVE_VIEWS_KEYS
    if unknown:
        raise ValueError(f"unsupported active_views key: {sorted(unknown)[0]}")
    declared = (
        {corner.name for corner in technology.timing_corners}
        if technology else set()
    )
    result = []
    for key in ("setup", "hold"):
        views = active_views.get(key) or []
        if not isinstance(views, list) or not all(isinstance(view, str) and view for view in views):
            raise ValueError(f"active_views.{key} must be a list of strings")
        if declared:
            unknown_views = sorted(set(views) - declared)
            if unknown_views:
                raise ValueError(
                    f"active_views.{key} names undeclared view(s): "
                    f"{unknown_views[0]} -- declared views are {sorted(declared)}"
                )
        result.append(tuple(views))
    return result[0], result[1]


def _optional_float(value: Any, field: str) -> Optional[float]:
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{field} must be a number")
    return float(value)


_CTS_TARGET_KEYWORDS = frozenset({"default", "auto", "ignore", "double"})


def _optional_cts_target(value: Any, field: str) -> Optional[Union[float, str]]:
    """cts_target_skew/cts_target_max_transition_time (man 20.15): either a
    numeric target, or one of the four literal keywords Innovus itself
    recognizes -- a plain float-only check rejects legitimate values like
    "auto"/"ignore", which real CCOpt methodology (and CHKCTS-51's own
    cousin checks) uses routinely."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value in _CTS_TARGET_KEYWORDS:
        return value
    raise ValueError(
        f"{field} must be a number or one of {sorted(_CTS_TARGET_KEYWORDS)}"
    )


def _optional_int(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{field} must be an integer")
    return value


def _cell_pattern_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{field} must be a list of nonempty strings")
    return tuple(value)


class CtsOverrides(NamedTuple):
    buffer_cells: tuple[str, ...] = ()
    buffer_cells_top: tuple[str, ...] = ()
    buffer_cells_leaf: tuple[str, ...] = ()
    inverter_cells: tuple[str, ...] = ()
    inverter_cells_top: tuple[str, ...] = ()
    inverter_cells_leaf: tuple[str, ...] = ()
    clock_gating_cells: tuple[str, ...] = ()
    target_skew: Optional[Union[float, str]] = None
    target_max_transition_time: Optional[Union[float, str]] = None
    max_fanout: Optional[int] = None


def _cts_overrides(setup: Mapping[str, Any]) -> CtsOverrides:
    """Validate this design's setup.yaml cts_* keys -> CCOpt cell
    selection and timing targets applied before clock tree synthesis
    (set_cts_config, re-applied at the start of both prects and cts --
    see docs on why).

    Cell lists are real Innovus cts_buffer_cells/cts_inverter_cells/
    cts_clock_gating_cells values directly (confirmed real, man 20.15):
    each one takes either exact cell names or name *patterns* ("bufAX*"),
    expanded against the loaded library by CCOpt itself. Left unset
    here, set_cts_config's own Tcl (common_steps.tcl) defaults to every
    base_cell the loaded library itself reports as is_buffer/is_inverter/
    is_integrated_clock_gating (excluding dont_use) -- not CCOpt's own
    unguided pick, since a name pattern that happens to collide with an
    unrelated cell family (confirmed real: a plain "CKND*" prefix also
    matched the unrelated CKND2D* NAND family) is exactly the mistake
    querying the real attributes avoids. A project supplying its own
    pattern(s) here still overrides that default outright, same as
    before. target_skew/target_max_transition_time each take either a
    numeric target or one of "default"/"auto"/"ignore"/"double" (also
    confirmed real, man 20.15) -- see _optional_cts_target.
    """

    def _cells(key: str) -> tuple[str, ...]:
        # setup.get(key) or [] (not setup.get(key, [])): a commented-out
        # YAML list under a key that's still present parses as an
        # explicit null, not an absent key -- confirmed real, a project
        # commenting out cts_buffer_cells: [- CKBD*] to fall back to the
        # library default kept the key with a null value. Treat both the
        # same: an empty/absent value here means "no override", and
        # set_cts_config's own Tcl already falls back to the library
        # default for exactly that case.
        return _cell_pattern_list(setup.get(key) or [], key)

    return CtsOverrides(
        buffer_cells=_cells("cts_buffer_cells"),
        buffer_cells_top=_cells("cts_buffer_cells_top"),
        buffer_cells_leaf=_cells("cts_buffer_cells_leaf"),
        inverter_cells=_cells("cts_inverter_cells"),
        inverter_cells_top=_cells("cts_inverter_cells_top"),
        inverter_cells_leaf=_cells("cts_inverter_cells_leaf"),
        clock_gating_cells=_cells("cts_clock_gating_cells"),
        target_skew=_optional_cts_target(setup.get("cts_target_skew"), "cts_target_skew"),
        target_max_transition_time=_optional_cts_target(
            setup.get("cts_target_max_transition_time"), "cts_target_max_transition_time",
        ),
        max_fanout=_optional_int(setup.get("cts_max_fanout"), "cts_max_fanout"),
    )


class TieoffOverrides(NamedTuple):
    cells: tuple[str, ...] = ()
    honor_dont_use: Optional[bool] = None
    max_fanout: Optional[int] = None
    max_distance: Optional[float] = None


def _tieoff_overrides(setup: Mapping[str, Any]) -> TieoffOverrides:
    """Validate this design's setup.yaml add_tieoffs_* keys -> the real
    Innovus add_tieoffs_cells (max two: one tie-high, one tie-low
    driver, man 20.15) and its companion attributes. Left unset (today's
    default): add_tieoffs_cells stays empty and add_tieoffs's own guard
    ([get_db add_tieoffs_cells] ne "") keeps the step a no-op, same as
    before this existed.
    """
    cells = _cell_pattern_list(setup.get("add_tieoffs_cells") or [], "add_tieoffs_cells")
    if len(cells) > 2:
        raise ValueError(
            "add_tieoffs_cells accepts at most two cells (one tie-high driver, one tie-low driver)"
        )
    honor_dont_use = setup.get("add_tieoffs_honor_dont_use")
    if honor_dont_use is not None and not isinstance(honor_dont_use, bool):
        raise ValueError("add_tieoffs_honor_dont_use must be a boolean")
    return TieoffOverrides(
        cells=cells,
        honor_dont_use=honor_dont_use,
        max_fanout=_optional_int(setup.get("add_tieoffs_max_fanout"), "add_tieoffs_max_fanout"),
        max_distance=_optional_float(setup.get("add_tieoffs_max_distance"), "add_tieoffs_max_distance"),
    )


class FillerOverrides(NamedTuple):
    cells: tuple[str, ...] = ()


def _filler_overrides(setup: Mapping[str, Any]) -> FillerOverrides:
    """Validate this design's setup.yaml add_fillers_cells -> the real
    Innovus add_fillers_cells attribute (man 20.15: exact cell names,
    no pattern expansion documented, unlike cts_buffer_cells/etc).

    Confirmed real gap: route.tcl's add_fillers step has always guarded
    on `[get_db add_fillers_cells] ne ""`, but nothing ever set this
    attribute -- its own documented default is empty, so add_fillers
    (the command that actually inserts filler-cell instances) silently
    never ran. Left unset (today's post-fix default): still empty,
    same no-op behavior as before this existed, now at least reachable
    by setup.yaml instead of unreachable entirely.
    """
    return FillerOverrides(
        cells=_cell_pattern_list(setup.get("add_fillers_cells") or [], "add_fillers_cells"),
    )


class RouteDesignOverrides(NamedTuple):
    top_routing_layer: Optional[str] = None
    bottom_routing_layer: Optional[str] = None
    antenna_cell_name: tuple[str, ...] = ()


def _route_design_overrides(setup: Mapping[str, Any]) -> RouteDesignOverrides:
    """Validate this design's setup.yaml design_top_routing_layer/
    design_bottom_routing_layer/route_design_antenna_cell_name -> the
    real Innovus design_top_routing_layer/design_bottom_routing_layer/
    route_design_antenna_cell_name attributes (confirmed real, man
    20.15). Left unset (today's default, both ""): route_design has no
    layer-range constraint at all, which is a real risk -- routing
    into layers outside a project's own signed-off methodology,
    silently. Layer names are taken as given, not checked against the
    PDK's own declared layer set -- same as clock_routing_* below,
    deliberately deferred to Innovus itself (see its docstring).
    """

    def _layer(key: str) -> Optional[str]:
        value = setup.get(key)
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise ValueError(f"{key} must be a nonempty string")
        return value

    return RouteDesignOverrides(
        top_routing_layer=_layer("design_top_routing_layer"),
        bottom_routing_layer=_layer("design_bottom_routing_layer"),
        antenna_cell_name=_cell_pattern_list(
            setup.get("route_design_antenna_cell_name") or [], "route_design_antenna_cell_name",
        ),
    )


class ExportOverrides(NamedTuple):
    gds_layermap: Optional[str] = None
    export_spef: Optional[bool] = None


def _export_overrides(setup: Mapping[str, Any]) -> ExportOverrides:
    """Validate this design's setup.yaml gds_layermap/export_spef.

    gds_layermap -> write_stream's own -map_file argument (man 20.15).
    Left unset: write_stream still runs without -map_file -- confirmed
    real, Innovus then generates its own generic layer-map file rather
    than refusing to run -- so this is a quality knob, not a hard
    requirement.

    export_spef -> whether `export` also runs extract_rc (confirmed
    real, man 20.15: no required args, run after routing) followed by
    write_parasitics -spef_file (confirmed real, needs extract_rc run
    first). Opt-in, unlike the always-on GDS/netlist/DEF/LEF/SDC
    writes: extract_rc is a real-time cost on a large design, not a
    cheap write.
    """
    gds_layermap = setup.get("gds_layermap")
    if gds_layermap is not None and (not isinstance(gds_layermap, str) or not gds_layermap):
        raise ValueError("gds_layermap must be a nonempty string")
    export_spef = setup.get("export_spef")
    if export_spef is not None and not isinstance(export_spef, bool):
        raise ValueError("export_spef must be a boolean")
    return ExportOverrides(gds_layermap=gds_layermap, export_spef=export_spef)


class ClockRoutingType(NamedTuple):
    use_rule: bool = False
    top_preferred_layer: Optional[str] = None
    bottom_preferred_layer: Optional[str] = None


class ClockRoutingOverrides(NamedTuple):
    width_multiplier: tuple[tuple[str, float], ...] = ()
    spacing_multiplier: tuple[tuple[str, float], ...] = ()
    types: tuple[tuple[str, ClockRoutingType], ...] = ()


def _clock_routing_overrides(setup: Mapping[str, Any]) -> ClockRoutingOverrides:
    """Validate this design's setup.yaml clock_routing_* keys -> a
    non-default routing rule (create_route_rule -width_multiplier/
    -spacing_multiplier, confirmed real, man 20.15) and top/trunk/leaf
    route types (create_route_type -route_rule/-top_preferred_layer/
    -bottom_preferred_layer) for add_clock_route_types. Layer names are
    taken exactly as given here -- WOLF does not know the loaded
    technology's own layer set at config-generation time (that only
    exists once Innovus has actually loaded the tech LEF), so
    add_clock_route_types itself validates each one against
    `get_db layers .name` and fails clearly if a layer does not exist,
    rather than Python guessing. Left unset (today's default):
    add_clock_route_types stays a no-op.
    """

    def _multiplier_map(value: Any, field: str) -> tuple[tuple[str, float], ...]:
        if not isinstance(value, Mapping):
            raise ValueError(f"{field} must be a mapping of layer range to multiplier")
        result = []
        for layer, multiplier in value.items():
            if not isinstance(layer, str) or not layer:
                raise ValueError(f"{field} keys must be nonempty layer range strings")
            if not isinstance(multiplier, (int, float)) or isinstance(multiplier, bool):
                raise ValueError(f"{field}.{layer} must be a number")
            result.append((layer, float(multiplier)))
        return tuple(sorted(result))

    width_multiplier = _multiplier_map(
        setup.get("clock_routing_width_multiplier") or {}, "clock_routing_width_multiplier",
    )
    spacing_multiplier = _multiplier_map(
        setup.get("clock_routing_spacing_multiplier") or {}, "clock_routing_spacing_multiplier",
    )

    types_value = setup.get("clock_routing_types") or {}
    if not isinstance(types_value, Mapping):
        raise ValueError("clock_routing_types must be a mapping")
    unknown_type_names = set(types_value) - _ALLOWED_CLOCK_ROUTING_TYPE_NAMES
    if unknown_type_names:
        raise ValueError(
            f"unsupported clock_routing_types key: {sorted(unknown_type_names)[0]} "
            f"-- must be one of {sorted(_ALLOWED_CLOCK_ROUTING_TYPE_NAMES)}"
        )
    types = []
    for name, spec in sorted(types_value.items()):
        field = f"clock_routing_types.{name}"
        if not isinstance(spec, Mapping):
            raise ValueError(f"{field} must be a mapping")
        unknown_spec = set(spec) - _ALLOWED_CLOCK_ROUTING_TYPE_KEYS
        if unknown_spec:
            raise ValueError(f"unsupported {field} key: {sorted(unknown_spec)[0]}")
        use_rule = spec.get("route_rule", False)
        if not isinstance(use_rule, bool):
            raise ValueError(f"{field}.route_rule must be a boolean")
        top_layer = spec.get("top_preferred_layer")
        if top_layer is not None and not (isinstance(top_layer, str) and top_layer):
            raise ValueError(f"{field}.top_preferred_layer must be a nonempty string")
        bottom_layer = spec.get("bottom_preferred_layer")
        if bottom_layer is not None and not (isinstance(bottom_layer, str) and bottom_layer):
            raise ValueError(f"{field}.bottom_preferred_layer must be a nonempty string")
        types.append((name, ClockRoutingType(use_rule, top_layer, bottom_layer)))
    return ClockRoutingOverrides(width_multiplier, spacing_multiplier, tuple(types))


def _postsyn_netlists(setup: Mapping[str, Any]) -> tuple[str, ...]:
    """Pre-synthesized sub-block netlists genus_to_innovus reads by reference.

    For hierarchical synthesis of a repeated block (e.g. one eFPGA tile
    synthesized once and instantiated many times in the fabric): point this
    at that block's own synthesized netlist so the handoff includes it
    directly instead of every instance being re-elaborated and re-optimized.
    """
    values = setup.get("postsyn_netlists") or []
    if not isinstance(values, list) or not all(isinstance(value, str) and value for value in values):
        raise ValueError("postsyn_netlists must be a list of paths")
    return tuple(values)


def _inject_snippets(setup: Mapping[str, Any]) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Validate this design's setup.yaml inject.<step>.<pre|post> ->
    [snippets].

    Each snippet is either a file path (sourced) or inline Tcl (eval'd) --
    see presentation.tcl's wolf_inject, read via
    `get_flow_config -quiet inject $step $phase` in
    wolf_inject_for_step. Returns a flat, ordered sequence of (step,
    phase, snippets) -- validation only now (the real values reach Tcl
    through setup.yaml's own merged design-setup content, see
    _render_setup_yaml), same as the other _*_overrides functions.
    """
    inject = setup.get("inject") or {}
    if not isinstance(inject, Mapping):
        raise ValueError("inject must be a mapping")
    result = []
    for step, phases in sorted(inject.items()):
        if not isinstance(step, str) or not step:
            raise ValueError("inject keys must be step names")
        if not isinstance(phases, Mapping):
            raise ValueError(f"inject.{step} must be a mapping")
        unknown = set(phases) - _ALLOWED_INJECT_PHASES
        if unknown:
            raise ValueError(f"inject.{step} must only set pre/post")
        for phase, snippets in sorted(phases.items()):
            if not isinstance(snippets, list) or not all(
                isinstance(snippet, str) and snippet for snippet in snippets
            ):
                raise ValueError(f"inject.{step}.{phase} must be a list of strings")
            if snippets:
                result.append((step, phase, tuple(snippets)))
    return tuple(result)


def _flowtool_templates(context: ResolvedContext, flow_root: Path) -> tuple[Optional[Path], Path]:
    """Return the (setup_template, flow_template) paths Flowtool should render.

    WOLF ships its own generic flow_template (flow_root/flow.template.yaml)
    that only lists this flow's real Tcl scripts, and its own generic
    setup_template (flow_root/setup.template.yaml, if the flow package
    provides one -- WOLF's own bundled flow_root always does) -- every
    cadence-flowtool run gets a real setup.yaml with get_flow_config access
    to design_name/tracks/vths/metal_stack/the PDK catalog by default, no
    per-project configuration required (see _catalog_document). This is
    the *only* access pattern now: the bundled flow's own step bodies read
    every resolved value through get_flow_config too, not a separate
    flow-config.tcl plain-Tcl-variable layer. A project can still override
    either or both via backend.cadence-flowtool.flowtool.{setup_template,flow_template}
    -- e.g. to supply an institution's existing Flowtool project
    descriptors -- the same escape hatch used for set_db overrides; a
    custom flow package with no setup.template.yaml of its own and no
    override simply gets no setup.yaml, same as before this existed.
    """
    flowtool = _cadence_flowtool_overrides(context).get("flowtool", {})
    if not isinstance(flowtool, Mapping):
        raise ValueError("backend.cadence-flowtool.flowtool must be a mapping")
    if not flowtool:
        default_setup_template = flow_root / "setup.template.yaml"
        return (
            default_setup_template if default_setup_template.is_file() else None,
            flow_root / "flow.template.yaml",
        )
    unknown = set(flowtool) - _ALLOWED_FLOWTOOL_OVERRIDES
    if unknown:
        raise ValueError(f"unsupported backend.cadence-flowtool.flowtool override: {sorted(unknown)[0]}")
    missing = sorted(_ALLOWED_FLOWTOOL_OVERRIDES - set(flowtool))
    if missing:
        raise ValueError(
            "backend.cadence-flowtool.flowtool requires " + " and ".join(missing)
            + " when overriding either -- omit both to use WOLF's bundled flow_template"
        )
    paths = []
    for key in ("setup_template", "flow_template"):
        value = flowtool[key]
        if not isinstance(value, str) or not value:
            raise ValueError(f"backend.cadence-flowtool.flowtool.{key} must be a nonempty string")
        path = Path(value).expanduser()
        if not path.is_file():
            raise ValueError(f"backend.cadence-flowtool.flowtool.{key} does not exist: {path}")
        paths.append(path.resolve())
    return paths[0], paths[1]


def _render_template(template: Path, placeholders: Mapping[str, str]) -> str:
    """Substitute ``${KEY}`` placeholders into a copy of an institution template.

    WOLF never inspects or requires anything about the surrounding Flowtool
    YAML structure -- it only replaces tokens the institution's own template
    chooses to reference, the same plain substitution the legacy Bash runner
    already does with ``sed``.
    """
    text = template.read_text(encoding="utf-8")
    for key, value in placeholders.items():
        text = text.replace("${" + key + "}", value)
    return text


_SETUP_YAML_TOKEN_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _concatenate_setup_fragments(primary: Path, *fragments: Path) -> str:
    """Concatenate a Flowtool setup.yaml's primary (institution-supplied)
    template with any number of additional fragments -- a PDK's own
    technology.setup_yaml_fragment, say -- mirroring the legacy
    `cp primary; tail -n +3 fragment >> ...` mechanism in
    _data/bin/backends/cadence-flowtool.sh: a fragment's own first two lines
    (the `%TAG !.../---` document header every one of these templates
    starts with) are dropped, so concatenating several never produces
    more than the one document-start marker the result actually needs.
    """
    text = primary.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    for fragment in fragments:
        lines = fragment.read_text(encoding="utf-8").splitlines(keepends=True)
        text += "".join(lines[2:])
    return text


def _setup_yaml_tokens(
    context: ResolvedContext, destination: Path, scripts_directory: Path, constraints: Path,
) -> dict[str, str]:
    """The flat ${TOKEN} values WOLF itself can resolve for a Flowtool
    setup.yaml, matching _data/bin/backends/cadence-flowtool.sh's own sed
    substitution map exactly (DESIGN_NAME, CONSTRAINTS_FILES, ...) so an
    institution template authored against that legacy mechanism needs no
    changes to work here instead. A token with no WOLF equivalent (an
    institution-specific directory convention, say) is deliberately not
    included here -- see _render_setup_yaml's technology.generic fallback
    and its error for anything still unresolved after that.

    TRACKS/VTHS render as yaml lists (even for a single value), not bare
    scalars -- confirmed real usage: a real legacy setup.yaml's own
    `vths: ${VTHS}` (VTHS a bash array) is consumed by synthesis.tcl's
    `foreach trk [get_flow_config tracks] { foreach vth [get_flow_config
    vths] { ... } }`, unioning every (track, vth) pair's library/lef
    files -- so a run mixing lvt+rvt library sets needs the real list,
    not a single name.
    """
    technology = context.technology
    tokens = {
        "DESIGN_NAME": context.design_name,
        "CONSTRAINTS_FILES": yaml.safe_dump([str(constraints)], default_flow_style=True).strip(),
        "WORKSPACE_DIR": str(context.workspace_root),
        "SCRIPTS_DIR": str(scripts_directory),
        "RUNDIR": str(destination),
    }
    if context.floorplan_def:
        tokens["FLOORPLAN_FILE"] = str(context.floorplan_def)
    if technology is not None:
        tokens["PDK_DIR"] = str(technology.root)
        if technology.metal_stack:
            tokens["METAL_STACK"] = technology.metal_stack
        selected_tracks = technology.selected_tracks or (
            (technology.track,) if technology.track else ()
        )
        selected_vths = technology.selected_vths or ((technology.vth,) if technology.vth else ())
        if selected_tracks:
            tokens["TRACKS"] = yaml.safe_dump(list(selected_tracks), default_flow_style=True).strip()
        if selected_vths:
            tokens["VTHS"] = yaml.safe_dump(list(selected_vths), default_flow_style=True).strip()
    return tokens


def _catalog_document(context: ResolvedContext) -> dict:
    """The get_flow_config-indexed keys injected directly into every run's
    setup.yaml -- not via ${TOKEN} substitution, so these are always
    present regardless of what the template text itself declares, and
    never a "${TOKEN} is undefined" error for a flat/no-technology run:

      get_flow_config design_name / design_top
      get_flow_config tracks / get_flow_config vths / get_flow_config metal_stack
      get_flow_config design_process_node
      get_flow_config power_nets / get_flow_config ground_nets
      get_flow_config floorplan_def / get_flow_config max_cpus_per_server
      get_flow_config dont_use_cells / technology_lefs / cell_lefs
      get_flow_config library_sets $corner library_files $track $vth
      get_flow_config init_physical_files lef_files $track $vth
      get_flow_config std_cell_GDS_files $track $vth

    design_name/design_top are always set; everything else here is set
    only when declared/resolved -- the same values run_init_design
    (synthesis.tcl) applies as Genus's init_power_nets/init_ground_nets
    before init_design, so a design with no power intent file still gets
    real VDD/VSS nets through the Genus->Innovus handoff instead of
    Innovus needing a manual create_net workaround. tracks/vths/
    metal_stack are set only when the resolved technology actually has
    them (a flat, non-tracked package has no track/vth axis at all). The
    library_sets/init_physical_files/std_cell_GDS_files catalog keys and
    nesting are
    fixed, confirmed against a real legacy synthesis.tcl's own
    get_flow_config calls -- not WOLF's invention; they cover the PDK's
    full track/vth/corner catalog (see wolf.environment's
    technology.catalog_library_sets/catalog_lef_files/catalog_gds_files),
    not just the one this run selected, so the same get_flow_config call
    works regardless of which $trk/$vth a flow's own Tcl happens to be
    given. Neither lef nor gds indexes by metal_stack -- WOLF already
    resolved that to one value while building the catalog (see
    wolf.environment._build_catalog). verilog/spice/qrc_techfiles have no
    confirmed get_flow_config access pattern yet, so they're deliberately
    not injected here.
    """
    document: dict[str, Any] = {
        "design_name": context.design_name, "design_top": context.design_top,
    }
    if context.power_nets:
        document["power_nets"] = list(context.power_nets)
    if context.ground_nets:
        document["ground_nets"] = list(context.ground_nets)
    if context.floorplan_def:
        document["floorplan_def"] = str(context.floorplan_def)
    threads = _effective_genus_threads(context)
    if threads is not None:
        document["max_cpus_per_server"] = threads
    technology = context.technology
    if technology is None:
        return document
    if technology.dont_use_cells:
        document["dont_use_cells"] = list(technology.dont_use_cells)
    if technology.technology_lefs:
        document["technology_lefs"] = [str(path) for path in technology.technology_lefs]
    if technology.cell_lefs:
        document["cell_lefs"] = [str(path) for path in technology.cell_lefs]
    selected_tracks = technology.selected_tracks or ((technology.track,) if technology.track else ())
    selected_vths = technology.selected_vths or ((technology.vth,) if technology.vth else ())
    if selected_tracks:
        document["tracks"] = list(selected_tracks)
    if selected_vths:
        document["vths"] = list(selected_vths)
    if technology.metal_stack:
        document["metal_stack"] = technology.metal_stack
    if technology.process_node_nm:
        document["design_process_node"] = technology.process_node_nm
    if technology.gds_layermap:
        document["gds_layermap"] = str(technology.gds_layermap)
    library_sets: dict[str, Any] = {}
    for entry in technology.catalog_library_sets:
        corner = library_sets.setdefault(entry.corner, {"library_files": {}})
        corner["library_files"].setdefault(entry.track, {})[entry.vth] = [
            str(path) for path in entry.libraries
        ]
    lef_files: dict[str, Any] = {}
    for entry in technology.catalog_lef_files:
        lef_files.setdefault(entry.track, {})[entry.vth] = [str(path) for path in entry.files]
    gds_files: dict[str, Any] = {}
    for entry in technology.catalog_gds_files:
        gds_files.setdefault(entry.track, {})[entry.vth] = [str(path) for path in entry.files]
    if library_sets:
        document["library_sets"] = library_sets
    if lef_files:
        document["init_physical_files"] = {"lef_files": lef_files}
    if gds_files:
        document["std_cell_GDS_files"] = gds_files
    return document


def _render_setup_yaml(
    setup_template: Path, context: ResolvedContext, tokens: Mapping[str, str],
    run_paths: Optional[Mapping[str, str]] = None,
) -> str:
    """Render one run's Flowtool setup.yaml: concatenate the institution's
    primary template with the PDK's own setup_yaml_fragment (if declared --
    see wolf.environment's technology.setup_yaml_fragment), substitute
    every ${TOKEN} WOLF can resolve (see _setup_yaml_tokens), falling back
    to technology.generic for anything else a fragment references -- an
    institution-specific directory root with no general WOLF model, say
    -- then inject, as fixed top-level keys always present regardless of
    whether the template text itself references them:

      1. design_name/design_top/tracks/vths/metal_stack/dont_use_cells/
         technology_lefs/cell_lefs/power_nets/ground_nets and the PDK's
         full track/vth/corner catalog (see _catalog_document) -- package-
         and environment-resolved facts, never user-edited here;
      2. `run_paths` -- this run's own generated file/directory paths
         (run_directory, reports_dir, outputs_dir, sources_script, ...),
         passed in by the caller since they are prepare_genus_inputs'
         own local run-specific values, not derivable from `context`
         alone;
      3. this design's own setup.<design_name>.yaml content (see
         _design_setup) -- the one layer a user actually hand-edits,
         applied last so it would win on the (today nonexistent) chance
         any of its own keys collided with the two layers above.

    Any ${TOKEN} still unresolved after both substitution passes is a
    real error: a run's actual setup.yaml should never be written with a
    literal placeholder still sitting in it.
    """
    technology = context.technology
    fragments = (technology.setup_yaml_fragment,) if technology and technology.setup_yaml_fragment else ()
    text = _concatenate_setup_fragments(setup_template, *fragments)
    for key, value in tokens.items():
        text = text.replace("${" + key + "}", value)
    generic = technology.generic if technology else {}

    def substitute_from_generic(match: "re.Match[str]") -> str:
        key = match.group(1)
        return str(generic[key]) if key in generic else match.group(0)
    text = _SETUP_YAML_TOKEN_RE.sub(substitute_from_generic, text)
    leftover = sorted(set(_SETUP_YAML_TOKEN_RE.findall(text)))
    if leftover:
        raise ValueError(
            "setup.yaml references undefined token(s): " + ", ".join(leftover)
            + " -- define them under technology.generic in the pdk manifest, or add support "
            "for them in wolf.backend.cadence_genus._setup_yaml_tokens"
        )
    document = yaml.safe_load(text)
    if document is None:
        document = {}
    elif not isinstance(document, dict):
        raise ValueError(f"rendered setup.yaml is not a yaml mapping: {setup_template}")
    document.update(_catalog_document(context))
    document.update(run_paths or {})
    # None-valued design-setup keys (a commented-out YAML list/value
    # with the key left in place -- the established "null means no
    # override" convention, see _cell_pattern_list's own callers)
    # don't participate in this merge: gds_layermap is now set by
    # _catalog_document too (the PDK package's own shared default), and
    # a stray `gds_layermap:` left in a design's setup.yaml must not
    # blank that default back out.
    document.update({
        key: value for key, value in _design_setup(context).items() if value is not None
    })
    return yaml.safe_dump(document, sort_keys=False)


# _catalog_document keys that come from the environment/design (wolf.yaml)
# rather than the technology package, and the per-run paths
# prepare_genus_inputs passes as `run_paths` -- shared with
# wolf.run_setup, which uses them to infer origins for a run that predates
# wolf.setup-origins.yaml.
SETUP_ENVIRONMENT_KEYS = frozenset({
    "design_name", "design_top", "power_nets", "ground_nets", "floorplan_def", "max_cpus_per_server",
})
SETUP_TECHNOLOGY_KEYS = frozenset({
    "dont_use_cells", "technology_lefs", "cell_lefs", "tracks", "vths", "metal_stack",
    "design_process_node", "gds_layermap", "library_sets", "init_physical_files", "std_cell_GDS_files",
})
SETUP_RUN_PATH_KEYS = frozenset({
    "run_directory", "reports_dir", "outputs_dir", "handoff_dir", "sources_script",
    "constraints_file", "technology_script", "mmmc_script", "overrides_script",
})


def _yaml_keys(text: str) -> set[str]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        return set()
    return {str(key) for key in document} if isinstance(document, dict) else set()


def _setup_yaml_origins(
    setup_template: Path, context: ResolvedContext, tokens: Mapping[str, str],
    run_paths: Optional[Mapping[str, str]] = None,
) -> dict[str, dict[str, Any]]:
    """{top-level key: {"origin", "overridden"}} for the setup.yaml
    `_render_setup_yaml` writes, layer by layer in the same order it
    merges them: the flow package's template ("flow"), the PDK fragment
    ("technology"), `_catalog_document` ("environment" or "technology"),
    `run_paths` ("run"), and the design's own setup.<design>.yaml
    ("setup"). The merge replaces whole top-level values, so a nested key
    always shares its top-level key's origin. A template or fragment that
    does not parse on its own contributes no keys here (its keys then
    show the next layer that sets them, or none)."""
    technology = context.technology

    def substituted(text: str) -> str:
        for key, value in tokens.items():
            text = text.replace("${" + key + "}", value)
        generic = technology.generic if technology else {}
        return _SETUP_YAML_TOKEN_RE.sub(
            lambda match: str(generic[match.group(1)]) if match.group(1) in generic else match.group(0),
            text,
        )

    layers: list[tuple[str, set[str]]] = [
        ("flow", _yaml_keys(substituted(setup_template.read_text(encoding="utf-8")))),
    ]
    if technology and technology.setup_yaml_fragment:
        fragment_lines = technology.setup_yaml_fragment.read_text(encoding="utf-8").splitlines(keepends=True)
        layers.append(("technology", _yaml_keys(substituted("".join(fragment_lines[2:])))))
    catalog = set(_catalog_document(context))
    layers.append(("environment", catalog & SETUP_ENVIRONMENT_KEYS))
    layers.append(("technology", catalog - SETUP_ENVIRONMENT_KEYS))
    layers.append(("run", set(run_paths or {})))
    layers.append(("setup", {
        key for key, value in _design_setup(context).items() if value is not None
    }))
    origins: dict[str, dict[str, Any]] = {}
    for origin, keys in layers:
        for key in keys:
            previous = origins.get(key)
            overridden = [] if previous is None else [*previous["overridden"], previous["origin"]]
            origins[key] = {"origin": origin, "overridden": overridden}
    return origins


def _snapshot_scripts(base_directory: Path, files: Mapping[str, str]) -> Path:
    """Materialize flow scripts into a deduplicated, numbered scripts.<N> dir.

    Mirrors the legacy Bash runner's own scripts.<N>/scripts.latest
    mechanism (_data/bin/wolf.run): reuse the most recent scripts.<N> whose
    recorded digest matches this run's content instead of writing a
    duplicate snapshot, and always repoint scripts.latest at whichever
    directory is current.
    """
    existing = sorted(
        (int(match.group(1)), path)
        for path in base_directory.glob("scripts.*")
        if path.is_dir() and (match := _SCRIPTS_DIR_RE.match(path.name))
    )
    digest = flow_snapshot.content_digest(files)

    if existing:
        latest_index, latest_directory = existing[-1]
        checksum_file = latest_directory / "scripts.sha256checksum"
        if checksum_file.is_file() and checksum_file.read_text(encoding="utf-8").strip() == digest:
            _relink_scripts_latest(base_directory, latest_directory)
            return latest_directory
        next_index = latest_index + 1
    else:
        next_index = 1

    scripts_directory = base_directory / f"scripts.{next_index}"
    scripts_directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = scripts_directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (scripts_directory / "scripts.sha256checksum").write_text(digest, encoding="utf-8")
    _relink_scripts_latest(base_directory, scripts_directory)
    return scripts_directory


def _relink_scripts_latest(base_directory: Path, target: Path) -> None:
    link = base_directory / "scripts.latest"
    link.unlink(missing_ok=True)
    link.symlink_to(target.name)


def _normalize_vhdl_standard(value: Any) -> str:
    canonical = str(value or "93")
    normalized = {"87": "1987", "1987": "1987", "93": "1993", "1993": "1993",
                  "08": "2008", "2008": "2008"}.get(canonical)
    if normalized is None:
        raise ValueError(
            f"unsupported VHDL standard {canonical!r}; supported values are 1987, 1993, and 2008"
        )
    return normalized


def allocate_genus_run(context: ResolvedContext, *, clean: bool = False) -> Path:
    """Allocate a numbered run (<design>.<N>) -- confirmed real legacy
    convention: every run is numbered starting at .1, there is never an
    unnumbered run alongside them. Without --clean, continues the latest
    already-allocated numbered run (so an earlier invocation's Flowtool
    checkpoints are still there for a later -from); --clean, or no
    existing numbered run at all, allocates a fresh one. Read-only: only
    computes a path, by globbing what's already on disk -- never creates
    anything itself, safe to call from `wolf run --plan` too.
    """
    base = context.workspace_root / context.design_name / f"{context.design_name}.{context.process}"
    existing = sorted(
        int(p.name.rsplit(".", 1)[-1])
        for p in base.glob(f"{context.design_name}.*")
        if p.is_dir() and p.name.rsplit(".", 1)[-1].isdigit()
    )
    if not clean and existing:
        return base / f"{context.design_name}.{existing[-1]}"
    index = existing[-1] + 1 if existing else 1
    return base / f"{context.design_name}.{index}"


def _update_latest_run_link(context: ResolvedContext, run_directory: Path) -> None:
    """Maintain <environment_directory>/run.latest.d -- the same symlink
    convention the legacy shell runner already writes and `wolf status`
    already reads (_latest_for_environment), so `wolf status --environment
    NAME` finds a declarative-v1 Genus run without any new resolution
    path. Only in run_genus (real execution), never allocate_genus_run
    itself, which stays read-only/safe for `wolf run --plan`. Best-effort:
    an environment with no environment_directory (CLI-only context) or a
    filesystem that rejects symlinks simply doesn't get one.
    """
    if context.environment_directory is None:
        return
    link = context.environment_directory / "run.latest.d"
    try:
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(run_directory, target_is_directory=True)
    except OSError:
        pass


def _tcl_list_elements(text: str) -> list[str]:
    """Split one line of real Tcl list/dict syntax into its top-level
    elements, respecting {...} brace-grouping (an element containing
    whitespace, or itself a nested list/dict, is wrapped in one brace
    pair -- standard Tcl list syntax, not guessed: this is exactly the
    format flow.status, flow.metrics, and report_flow all actually use)."""
    elements: list[str] = []
    depth = 0
    start = 0
    current: list[str] = []
    for index, char in enumerate(text):
        if char == "{":
            if depth == 0:
                start = index + 1
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                elements.append(text[start:index])
        elif depth == 0:
            if char.isspace():
                if current:
                    elements.append("".join(current))
                    current = []
            else:
                current.append(char)
    if current:
        elements.append("".join(current))
    return elements


def _tcl_dict(text: str) -> dict[str, str]:
    """One line/element of Tcl dict syntax (alternating key value key
    value ...) as a Python dict. A later duplicate key overwrites an
    earlier one, same as Tcl's own `dict` semantics."""
    elements = _tcl_list_elements(text.strip())
    return dict(zip(elements[0::2], elements[1::2]))


_FLOW_STATUS_SUCCESS_STATES = frozenset({"success", "complete", "completed", "done"})
_FLOW_STATUS_RUNNING_STATES = frozenset({"starting", "running", "in_progress"})
_FLOW_STATUS_FAILED_STATES = frozenset({"failed", "failure", "error"})


def _flow_word(word: Optional[str]) -> str:
    """`flow:prects` / `flow_step:report_start` -> the bare name."""
    if not word:
        return ""
    return word.split(":", 1)[1] if ":" in word else word


def _run_top_flow(run_directory: Path) -> Optional[str]:
    structure = _run_flow_structure(run_directory)
    return structure[1] if structure is not None else None


def _flow_status_path(record: Mapping[str, str], top_flow: Optional[str]) -> Optional[str]:
    """A flow.status record's step as a full canonical dotted path, the
    same form wolf.step-status and `_expand_canonical_paths` use.

    Two real cases need more than the record's own `steps_run.str`:

    * A flow started by `schedule_flow` (a report flow, say) records
      paths relative to itself (`report_start`,
      `init_innovus.init_innovus_preconfig`) plus a `child_of` list
      naming the flows it was scheduled from (`flow:flow_current
      flow:implementation flow:prects flow:report_place_subflow`). Its
      full path is those flows, then the scheduled flow's own name,
      then the relative path.
    * A YAML-native flow whose top flow is the synthetic
      `flow_current` list records `implementation.prects.block_start`
      under `flow flow:flow_current`; the top flow's name is prefixed
      so it matches the run's own canonical paths. Only the run's own
      top flow is prefixed this way, so a flow whose records already
      start with it is left unchanged."""
    steps_run = record.get("steps_run")
    if not steps_run:
        return None
    inner = _tcl_dict(steps_run)
    path = inner.get("str")
    if not path:
        return None
    flow = _flow_word(record.get("flow") or inner.get("flow"))
    child_of = inner.get("child_of") or record.get("child_of") or ""
    parents = [_flow_word(word) for word in _tcl_list_elements(child_of)]
    if parents:
        return ".".join([*parents, flow, path] if flow else [*parents, path])
    if flow and top_flow and flow == top_flow and not path.startswith(f"{flow}."):
        return f"{flow}.{path}"
    return path


def _flow_status_records(path: Path) -> list[tuple[int, dict[str, str]]]:
    """(line index, record) for every non-empty line of a flow.status-
    format file, the one enclosing brace pair stripped."""
    if not path.is_file():
        return []
    records: list[tuple[int, dict[str, str]]] = []
    for index, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        line = line.strip()
        if not line:
            continue
        if line.startswith("{") and line.endswith("}"):
            line = line[1:-1]
        records.append((index, _tcl_dict(line)))
    return records


def _record_time(record: Mapping[str, str]) -> Optional[float]:
    try:
        return float(record.get("time", ""))
    except ValueError:
        return None


def stage_attempt_files(run_directory: Path, stage_names: Optional[set[str]] = None) -> dict[str, list[Path]]:
    """{stage: its per-attempt status files in `flow.status.d/`, first
    attempt first}. Flowtool writes a stage's records to
    `flow.status.d/<stage>` while it runs (and copies them into
    `flow.status` only when the stage finishes); each rerun of the
    stage in the same run directory gets a file of its own,
    `<stage>_1`, `<stage>_2`, ... `stage_names` defaults to the run's
    own stage vocabulary."""
    directory = run_directory / "flow.status.d"
    if not directory.is_dir():
        return {}
    if stage_names is None:
        stage_names = {spec.name for spec in _run_stage_order(run_directory)}
    found: dict[str, list[tuple[int, Path]]] = {}
    try:
        entries = [entry for entry in directory.iterdir() if entry.is_file()]
    except OSError:
        return {}
    for entry in entries:
        if entry.name in stage_names:
            found.setdefault(entry.name, []).append((0, entry))
            continue
        base, separator, number = entry.name.rpartition("_")
        if separator and number.isdigit() and base in stage_names:
            found.setdefault(base, []).append((int(number), entry))
    return {stage: [path for _, path in sorted(items)] for stage, items in found.items()}


class _StatusStream(NamedTuple):
    """Every Flowtool status record that describes this run's current
    state, oldest first.

    `records`: `flow.status` in file order (invocation markers
    included), then the records that so far exist only in a per-stage
    `flow.status.d/` file -- the running stage's, or those of an attempt
    that was killed before Flowtool could copy them -- in time order.

    `attempts`: {stage: (attempt number, attempt start)} for a stage
    Flowtool ran more than once in this run directory. Records of the
    stage from before its latest attempt started are left out of
    `records` and kept in `superseded`: a rerun stage reports its own
    attempt, while every other stage keeps its history."""
    records: list[dict[str, str]]
    attempts: dict[str, tuple[int, Optional[float]]]
    superseded: list[dict[str, str]]


_STREAM_CACHE: dict[str, tuple[tuple, _StatusStream]] = {}


def _file_signature(path: Path) -> tuple:
    try:
        stat = path.stat()
    except OSError:
        return (path.name, None)
    return (path.name, stat.st_mtime_ns, stat.st_size)


def _raw_step_status_times(run_directory: Path) -> list[tuple[str, float]]:
    """(key, time) of every wolf.step-status line, unremapped."""
    try:
        text = (run_directory / "wolf.step-status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    result: list[tuple[str, float]] = []
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) < 3:
            continue
        try:
            event_time = float(parts[2])
        except ValueError:
            continue
        result.append((parts[3] if len(parts) > 3 and parts[3] else parts[0], event_time))
    return result


def _status_stream(run_directory: Path) -> _StatusStream:
    status_file = run_directory / "flow.status"
    directory = run_directory / "flow.status.d"
    try:
        extra_files = sorted(entry for entry in directory.iterdir() if entry.is_file()) if directory.is_dir() else []
    except OSError:
        extra_files = []
    signature = (
        _file_signature(status_file), _file_signature(run_directory / "wolf.step-status"),
        _file_signature(run_directory / "wolf.resolved.yaml"),
        tuple(_file_signature(path) for path in extra_files),
    )
    cache_key = str(run_directory)
    cached = _STREAM_CACHE.get(cache_key)
    if cached is not None and cached[0] == signature:
        return cached[1]

    top_flow = _run_top_flow(run_directory)
    specs = _run_stage_order(run_directory)
    stage_paths = {spec.name: spec.path for spec in specs}

    def key_of(record: Mapping[str, str]) -> tuple:
        return (record.get("time"), record.get("status", "").lower(), _flow_status_path(record, top_flow))

    main = [record for _, record in _flow_status_records(status_file)]
    seen = {key_of(record) for record in main if record.get("script") != "flowtool"}
    pending: list[tuple[float, int, dict[str, str]]] = []
    order = 0
    for path in extra_files:
        for _, record in _flow_status_records(path):
            if record.get("script") == "flowtool":
                continue
            key = key_of(record)
            if key in seen:
                continue
            seen.add(key)
            event_time = _record_time(record)
            pending.append((event_time if event_time is not None else float("inf"), order, record))
            order += 1
    records = main + [record for _, _, record in sorted(pending, key=lambda item: (item[0], item[1]))]

    attempts: dict[str, tuple[int, Optional[float]]] = {}
    step_times = _raw_step_status_times(run_directory)
    for stage, files in stage_attempt_files(run_directory, set(stage_paths)).items():
        if len(files) < 2:
            continue
        latest = files[-1]
        latest_records = [record for _, record in _flow_status_records(latest)]
        prefix = f"{stage_paths[stage]}."
        candidates = [
            event_time for event_time in (_record_time(record) for record in latest_records)
            if event_time is not None
        ]
        candidates += [event_time for key, event_time in step_times if key.startswith(prefix)]
        if not latest_records:
            try:
                candidates.append(latest.stat().st_mtime)
            except OSError:
                pass
        attempts[stage] = (len(files), min(candidates) if candidates else None)

    superseded: list[dict[str, str]] = []
    if attempts:
        kept: list[dict[str, str]] = []
        for record in records:
            path = _flow_status_path(record, top_flow) if record.get("script") != "flowtool" else None
            event_time = _record_time(record)
            stale = False
            if path and event_time is not None:
                for stage, (_, start) in attempts.items():
                    if start is not None and event_time < start and path.startswith(f"{stage_paths[stage]}."):
                        stale = True
                        break
            (superseded if stale else kept).append(record)
        records = kept
    stream = _StatusStream(records, attempts, superseded)
    _STREAM_CACHE[cache_key] = (signature, stream)
    return stream


def _newest_rotated(base: Path) -> Optional[Path]:
    """The newest of `base`, `base`1, `base`2, ... (a Cadence tool never
    overwrites a log; each new session asked for `x.log` writes the next
    free `x.log<N>`)."""
    try:
        siblings = [
            entry for entry in base.parent.iterdir()
            if entry.name == base.name
            or (entry.name.startswith(base.name) and entry.name[len(base.name):].isdigit())
        ]
    except OSError:
        return None
    dated = []
    for entry in siblings:
        try:
            dated.append((entry.stat().st_mtime, entry))
        except OSError:
            continue
    return max(dated)[1] if dated else None


def stage_logs(run_directory: Path, stage: str) -> list[tuple[str, str, float]]:
    """(tool, run-relative path, last write) for the logs of `stage`'s
    latest session: Flowtool's own `flowtool.<stage>.log*` and the tool's
    `logs/<stage>.log*`. The tool is named from the stage's own status
    records (`tool innovus`), "tool" when none says."""
    tool = "tool"
    spec = next((candidate for candidate in _run_stage_order(run_directory) if candidate.name == stage), None)
    if spec is not None:
        top_flow = _run_top_flow(run_directory)
        for record in reversed(_status_stream(run_directory).records):
            path = _flow_status_path(record, top_flow) if record.get("script") != "flowtool" else None
            if path and path.startswith(f"{spec.path}.") and record.get("tool"):
                tool = record["tool"]
                break
    result: list[tuple[str, str, float]] = []
    for name, base in (("flowtool", run_directory / f"flowtool.{stage}.log"),
                       (tool, run_directory / "logs" / f"{stage}.log")):
        newest = _newest_rotated(base)
        if newest is None:
            continue
        try:
            result.append((name, newest.relative_to(run_directory).as_posix(), newest.stat().st_mtime))
        except (OSError, ValueError):
            continue
    return result


def stage_log_location(
    run_directory: Path, stage: str, step: Optional[str] = None,
) -> Optional[tuple[Path, Optional[str]]]:
    """(log file, line pattern) for a stage's latest session, or for one
    step of it. A step that is a flow of its own, run in its own session
    (`logs/<stage>.<step>.<flow>.log`), has its own log. Any other step
    ran in the stage's session, so it is the stage's log, with the
    pattern of the line Flowtool writes when the step begins."""
    logs = run_directory / "logs"
    if step:
        own = re.compile(rf"{re.escape(stage)}\.{re.escape(step)}\..+\.log\d*")
        found = []
        try:
            for entry in logs.iterdir():
                if own.fullmatch(entry.name):
                    found.append((entry.stat().st_mtime, entry))
        except OSError:
            found = []
        if found:
            return max(found)[1], None
    newest = _newest_rotated(logs / f"{stage}.log") or _newest_rotated(run_directory / f"flowtool.{stage}.log")
    if newest is None:
        return None
    pattern = None
    if step:
        pattern = (
            rf"^#@ Begin (?:verbose )?flow_step (?:\S+\.)?{re.escape(stage)}\.{re.escape(step)}(?=\.|\s|$)"
        )
    return newest, pattern


def stage_attempts(run_directory: Path) -> dict[str, tuple[int, Optional[float]]]:
    """{stage: (attempt number, unix time the attempt started)} for
    every stage Flowtool ran more than once in this run directory."""
    return dict(_status_stream(run_directory).attempts)


def genus_run_scheduled_flows(run_directory: Path) -> dict[str, dict[str, Any]]:
    """Every flow a step started with `schedule_flow` (a report flow
    run in its own tool session, say), keyed by its full canonical path
    (`<scheduling flow path>.<scheduled flow>`, e.g.
    `flow_current.implementation.prects.report_place_subflow.report_place`).

    Each value is `{"flow", "state", "started"}`: `state` is "queued"
    (a scheduling record says it was scheduled, nothing of its own
    recorded yet), "running" (its own status file has records but no
    end record), or "complete"/"failed" (its own `script run_flow` end
    record). Sources, all written by Flowtool: the scheduling step's
    `flow_schedule` field in flow.status, and the scheduled flow's own
    status file `flow.status.d/<stage>.<subflow>.<flow>`, whose records
    carry `child_of` (the flows it was scheduled from). The same report
    flow is often reused by several stages; each scheduling is its own
    entry, told apart by that context, never by the step path alone."""
    top_flow = _run_top_flow(run_directory)
    flows: dict[str, dict[str, Any]] = {}
    for record in _status_stream(run_directory).records:
        schedule = record.get("flow_schedule")
        if not schedule or schedule == "{}":
            continue
        step_path = _flow_status_path(record, top_flow)
        if not step_path or "." not in step_path:
            continue
        parent = step_path.rsplit(".", 1)[0]
        for item in _tcl_list_elements(schedule):
            name = _flow_word(_tcl_dict(item).get("flow"))
            if name:
                flows.setdefault(f"{parent}.{name}", {
                    "flow": name, "state": "queued", "started": _record_time(record),
                })
    status_directory = run_directory / "flow.status.d"
    if status_directory.is_dir():
        for path in sorted(status_directory.iterdir()):
            if path.name.count(".") < 2 or not path.is_file():
                continue
            instance: Optional[str] = None
            name = ""
            first_time: Optional[float] = None
            state = "running"
            for _, record in _flow_status_records(path):
                child_of = record.get("child_of") or _tcl_dict(record.get("steps_run", "")).get("child_of")
                name = _flow_word(record.get("flow")) or name
                if child_of and name and instance is None:
                    parents = [_flow_word(word) for word in _tcl_list_elements(child_of)]
                    if parents:
                        instance = ".".join([*parents, name])
                event_time = _record_time(record)
                if event_time is not None and first_time is None:
                    first_time = event_time
                if record.get("script") == "run_flow":
                    status = record.get("status", "").lower()
                    if status in _FLOW_STATUS_SUCCESS_STATES:
                        state = "complete"
                    elif status in _FLOW_STATUS_FAILED_STATES:
                        state = "failed"
            if instance is None:
                continue
            entry = flows.setdefault(instance, {"flow": name, "state": state, "started": first_time})
            entry["state"] = state
            if entry.get("started") is None:
                entry["started"] = first_time
    return flows


def _remap_scheduled_key(
    key: str, event_time: float, scheduled: Mapping[str, Mapping[str, Any]],
) -> str:
    """A wolf.step-status key recorded inside a scheduled flow is
    relative to that flow (`report_place.report_start`). Prefix it with
    the scheduling context: the scheduled instance of that flow most
    recently started at or before the event (the earliest one when none
    has started yet). Any other key is returned unchanged."""
    first = key.split(".", 1)[0]
    candidates = [
        (info.get("started"), path) for path, info in scheduled.items() if info.get("flow") == first
    ]
    if not candidates or "." not in key:
        return key
    timed = sorted((start, path) for start, path in candidates if start is not None)
    chosen = None
    for start, path in timed:
        if start <= event_time:
            chosen = path
    if chosen is None:
        chosen = timed[0][1] if timed else sorted(path for _, path in candidates)[0]
    return f"{chosen}{key[len(first):]}"


def _read_step_status(run_directory: Path) -> list[tuple[str, str, float, str]]:
    """(step name, lowercase status word, unix time, key) for every
    readable wolf.step-status line, in file order. `key` is the line's
    canonical path when it has one (the bare step name otherwise), with
    a scheduled flow's relative paths placed under the step that
    scheduled it (see `_remap_scheduled_key`)."""
    events_file = run_directory / "wolf.step-status"
    if not events_file.is_file():
        return []
    lines: list[tuple[str, str, float, str]] = []
    scheduled: Optional[dict[str, dict[str, Any]]] = None
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split("|")
        if len(parts) < 3:
            continue
        name, status = parts[0], parts[1].lower()
        try:
            event_time = float(parts[2])
        except ValueError:
            continue
        key = parts[3] if len(parts) > 3 and parts[3] else name
        if "." in key:
            if scheduled is None:
                scheduled = genus_run_scheduled_flows(run_directory)
            if scheduled:
                key = _remap_scheduled_key(key, event_time, scheduled)
        lines.append((name, status, event_time, key))
    return lines


def run_disabled_members(run_directory: Path) -> set[tuple[Optional[str], str]]:
    """The flow members this run's own frozen flow YAML leaves out
    through a false `enabled:` feature condition (see
    `wolf.backend.flow_features`). Empty for a Tcl-declared flow, whose
    `get_feature` conditions are not evaluated."""
    from wolf.backend.flow_features import disabled_flow_members

    manifest_path = run_directory / "wolf.resolved.yaml"
    try:
        manifest = _load_yaml_cached(manifest_path)
        flow_yaml = manifest.get("flow_yaml") if isinstance(manifest, dict) else None
        document = _load_yaml_cached(Path(flow_yaml)) if flow_yaml else None
    except (OSError, yaml.YAMLError):
        return set()
    return disabled_flow_members(document) if isinstance(document, dict) else set()


def _expand_enabled_paths(
    prefix: str, name: str, membership: Mapping[str, tuple[str, ...]],
    disabled: set[tuple[Optional[str], str]], out: list[str],
) -> None:
    """`_expand_canonical_paths`, leaving out members the run's feature
    conditions disable."""
    if name not in membership:
        out.append(f"{prefix}.{name}")
        return
    nested_prefix = f"{prefix}.{name}"
    for member in membership[name]:
        if (name, member) in disabled or (None, member) in disabled:
            continue
        _expand_enabled_paths(nested_prefix, member, membership, disabled, out)


def _effective_leaf_paths(
    prefix: str, name: str, membership: Mapping[str, tuple[str, ...]],
    disabled: set[tuple[Optional[str], str]], observed: Mapping[str, Any],
    scheduled: Mapping[str, Mapping[str, Any]], *, include_queued: bool = True,
) -> tuple[list[str], dict[str, str]]:
    """The leaf paths `name` (under `prefix`) really has in this run,
    and extra states for scheduled flows that have no step records of
    their own yet.

    Starts from the static flow tree, without feature-disabled members.
    A static leaf that has recorded descendants in this run (a subflow
    the flow YAML lists without steps, whose real members come from Tcl
    or from a scheduled flow) is replaced by those recorded paths. A
    scheduled flow under it that is still running or failed counts as
    one more leaf in that state; one only queued counts as running
    unless `include_queued` is false (a later stage already started)."""
    static: list[str] = []
    _expand_enabled_paths(prefix, name, membership, disabled, static)
    leaves: list[str] = []
    extra: dict[str, str] = {}
    for path in static:
        children = [candidate for candidate in observed if candidate.startswith(f"{path}.")]
        leaves.extend(children or [path])
        for instance, info in scheduled.items():
            if instance != path and not instance.startswith(f"{path}."):
                continue
            state = info.get("state")
            if state == "failed":
                extra[instance] = "failed"
            elif state == "running" or (state == "queued" and include_queued):
                extra[instance] = "running"
            else:
                continue
            leaves.append(instance)
    return list(dict.fromkeys(leaves)), extra


class _RunEvidence(NamedTuple):
    """Everything the stage/step views read about one run, read once."""
    specs: tuple["StageSpec", ...]
    membership: dict[str, tuple[str, ...]]
    states: dict[str, str]
    events: dict[str, tuple[str, float]]
    times: dict[str, tuple[float, Optional[float]]]
    observed: dict[str, None]
    scheduled: dict[str, dict[str, Any]]
    disabled: set[tuple[Optional[str], str]]


def _run_evidence(run_directory: Path) -> Optional[_RunEvidence]:
    structure = _run_flow_structure(run_directory)
    if structure is None:
        return None
    flow_root, top_flow, membership, flags = structure
    _, states = genus_run_status(run_directory)
    events = genus_run_step_events(run_directory)
    status_times = genus_run_status_timestamps(run_directory)
    times = {**status_times, **genus_run_step_timestamps(run_directory)}
    observed = dict.fromkeys([*states, *events, *times])
    return _RunEvidence(
        specs=tuple(derive_stage_order(flow_root, top_flow, membership, flags)),
        membership=membership, states=states, events=events, times=times, observed=observed,
        scheduled=genus_run_scheduled_flows(run_directory),
        disabled=run_disabled_members(run_directory),
    )


def _stages_followed_by_evidence(evidence: _RunEvidence) -> set[str]:
    """Stage names some later stage (in flow order) has records for."""
    has_evidence = [
        any(path.startswith(f"{spec.path}.") for path in evidence.observed) for spec in evidence.specs
    ]
    return {
        spec.name for index, spec in enumerate(evidence.specs) if any(has_evidence[index + 1:])
    }


def _stage_effective_leaves(
    evidence: _RunEvidence, spec: "StageSpec", *, include_queued: bool,
) -> tuple[list[str], dict[str, str]]:
    parent = spec.path.rsplit(".", 1)[0] if "." in spec.path else spec.path
    return _effective_leaf_paths(
        parent, spec.name, evidence.membership, evidence.disabled, evidence.observed,
        evidence.scheduled, include_queued=include_queued,
    )


def _known_states(
    evidence: _RunEvidence, leaves: list[str], extra: Mapping[str, str],
) -> dict[str, str]:
    """Each leaf's current state: flow.status (with the live overlay
    genus_run_status applies), else wolf.step-status, plus the states of
    scheduled flows without step records of their own."""
    known: dict[str, str] = {}
    for path in leaves:
        if path in evidence.states:
            known[path] = evidence.states[path]
        elif path in evidence.events:
            known[path] = evidence.events[path][0]
    known.update(extra)
    return known


def _span(
    evidence: _RunEvidence, leaves: list[str], extra: Mapping[str, str],
) -> Optional[tuple[Optional[float], Optional[float]]]:
    """(earliest start, latest end) over `leaves`; end is None while any
    started leaf (or a scheduled flow in `extra` still running) is
    unfinished. None when nothing has started."""
    starts: list[float] = []
    ends: list[float] = []
    unfinished = any(state == "running" for state in extra.values())
    for path in leaves:
        pair = evidence.times.get(path)
        if pair is None:
            bare = path.rsplit(".", 1)[-1]
            pair = evidence.times.get(bare)
        if pair is None:
            continue
        start, end = pair
        starts.append(start)
        if end is None:
            unfinished = True
        else:
            ends.append(end)
    if not starts:
        return None
    return min(starts), (max(ends) if ends and not unfinished else None)


def genus_run_status(run_directory: Path) -> tuple[str, dict[str, str]]:
    """Read Flowtool's own real per-run execution record directly --
    `<run_directory>/flow.status`, confirmed real and already present on
    disk for any run that has actually invoked Flowtool (written by
    Flowtool itself, one real Tcl dict per line: a `{script flowtool
    status invoked ...}` line marks the start of one flowtool invocation
    and is skipped; every other line is one step's status transition,
    carrying a `status` (`starting`/`success`/...), a `time` (unix
    seconds), and a nested `steps_run` dict whose own `str` field is the
    step's real canonical dotted path, e.g.
    "block.synthesis.syn_generic.report_synth.report_finish" --
    disambiguating a step name several stages share, like `block_start`,
    by which stage actually ran it). A plain file read, no flowtool
    subprocess invocation needed at all.

    Returns (raw_text, {canonical_path: state}) -- state is one of
    "complete"/"running"/"failed", keyed by the exact dotted path
    flow.status itself uses (see stage_canonical_paths to map a
    STAGE_ORDER name to the set of paths it owns). A later record for
    the same path always overwrites an earlier one (file order is
    chronological), so the result reflects the latest known state per
    step. An unparseable or missing status word degrades to leaving that
    record out rather than raising. Returns ("", {}) when no flow.status
    exists yet (e.g. `wolf run --plan` was the only thing that's
    happened).

    One real wrinkle, hit continuing an actual run after fixing a bug
    that had made it fail mid-stage: Flowtool's own `{script flowtool
    status invoked arguments {... -from X -to Y ...}}` marker lines are
    real too, and the most recent one names the stage range a brand new
    invocation is about to (re)run -- but that fresh attempt may not
    have logged anything for those canonical paths yet (e.g. it's an
    interactive session still sitting at a prompt before running its
    first step). Left alone, a path's stale "failed" from the *previous*
    attempt would keep showing "failed" even though a new attempt is
    actively under way and hasn't reported anything of its own yet. The
    most recent invocation marker, if any, is used to demote a stale
    "failed" within its own `-from`/`-to` range to "running" when
    nothing has been logged for that path since -- a new invocation
    starting is itself real, observed evidence that supersedes the old
    outcome, not a guess at Flowtool's internals.

    A second, related wrinkle, hit for real continuing past that same
    fix into the next stage: a stage flow.status has logged *nothing at
    all* for yet (not even a stale failure to demote) still needs to
    show as "running" the moment WOLF's own `wolf.step-status` (see
    genus_run_step_events' own docstring -- written independently of
    Flowtool's buffering) has a live record for it. That overlay is
    deliberately scoped to the same invocation's own `-from`/`-to`
    range as the demotion above, not applied blindly across every
    STAGE_ORDER name -- wolf.step-status is keyed by bare step name,
    and a name several stages share (like block_start) would otherwise
    falsely promote an unrelated, not-yet-reached stage too."""
    status_file = run_directory / "flow.status"
    if not status_file.is_file():
        return "", {}
    raw = status_file.read_text(encoding="utf-8", errors="replace")
    top_flow = _run_top_flow(run_directory)
    states: dict[str, str] = {}
    last_update_index: dict[str, int] = {}
    last_invocation: Optional[tuple[int, Optional[str], Optional[str]]] = None
    # flow.status plus the records still only in flow.status.d/ (the
    # running stage's, or a killed attempt's), without a rerun stage's
    # earlier attempts -- see _status_stream.
    for index, record in enumerate(_status_stream(run_directory).records):
        if record.get("script") == "flowtool":
            arguments = _tcl_list_elements(record.get("arguments", ""))
            from_stage = (
                arguments[arguments.index("-from") + 1] if "-from" in arguments else None
            )
            to_stage = arguments[arguments.index("-to") + 1] if "-to" in arguments else None
            if from_stage or to_stage:
                last_invocation = (index, from_stage, to_stage)
            continue  # An invocation-boundary marker, not a step event.
        path = _flow_status_path(record, top_flow)
        status = record.get("status", "").lower()
        if not path or not status:
            continue
        # A success status word always wins, whatever "errors" holds --
        # confirmed real on a finished Cadence run: Innovus attaches
        # every error-severity message a step printed to its own
        # "errors" list even when the step itself succeeded (an
        # OpenAccess library failing to load, a best-case library
        # missing an attribute, a check_design warning, ...), so a
        # non-empty "errors" list is not on its own reliable evidence
        # of failure. It still catches a real failure recorded under a
        # status word this module doesn't otherwise recognize: only
        # when the word is neither a known success nor a known failure
        # word does a non-empty "errors" list mark the step failed.
        errors = record.get("errors", "")
        has_errors = bool(errors) and errors not in ("{}", "")
        if status in _FLOW_STATUS_SUCCESS_STATES:
            states[path] = "complete"
        elif status in _FLOW_STATUS_FAILED_STATES:
            states[path] = "failed"
        elif status in _FLOW_STATUS_RUNNING_STATES:
            states[path] = "running"
        elif has_errors:
            states[path] = "failed"
        last_update_index[path] = index
    if last_invocation is not None:
        invocation_index, from_stage, to_stage = last_invocation
        # The run's own real stage vocabulary -- a project flow's extra
        # stages (past STAGE_ORDER) get this same live-event overlay
        # too, not just the original nine.
        stage_names = [stage.name for stage in _run_stage_order(run_directory)]
        if from_stage in stage_names:
            start = stage_names.index(from_stage)
            end = stage_names.index(to_stage) if to_stage in stage_names else start
            run_prefixes, run_membership = _run_stage_canonical_path_prefixes(run_directory)
            live_events = genus_run_step_events(run_directory)
            for stage in stage_names[start:end + 1]:
                # _canonical_paths_for_stage prefers the run's own
                # frozen flow snapshot for this stage, never the
                # bundled tree just because the name happens to
                # collide with a STAGE_ORDER one (see its own
                # docstring) -- the bundled prefix for a same-named
                # stage used to match a shared leaf step name like
                # block_finish by bare name alone, reporting its real
                # live state under the wrong canonical path.
                canonical_paths = _canonical_paths_for_stage(stage, run_prefixes, run_membership)
                matched = False
                for path in canonical_paths:
                    bare_name = path.rsplit(".", 1)[-1]
                    # Exact canonical-path match first (unambiguous,
                    # the real fix for a bare name reused more than
                    # once within the same stage), bare name only as a
                    # fallback for an older-format wolf.step-status
                    # line with no path recorded.
                    live_event = live_events.get(path) or live_events.get(bare_name)
                    if live_event is not None:
                        # Live evidence always wins within this
                        # invocation's own stage range, whether
                        # promoting a path flow.status never mentioned
                        # at all or correcting a stale one.
                        states[path] = live_event[0]
                        matched = True
                    elif (
                        states.get(path) == "failed"
                        and last_update_index.get(path, -1) < invocation_index
                    ):
                        states[path] = "running"
                if not matched:
                    # The run's own flow package doesn't share a single
                    # bundled canonical path with this stage at all --
                    # confirmed real for a project flow package with its
                    # own top flow name and step set (e.g.
                    # "flow_current.implementation.floorplan.<step>"
                    # instead of "block.implementation.floorplan.
                    # <step>"), where wolf.step-status's own real paths
                    # never match flow_membership()'s bundled tree by
                    # path or by bare name. Fall back to any live event
                    # whose own real path still names this stage as one
                    # of its own dotted components, inserted under that
                    # real path (not a bundled canonical one) rather
                    # than dropped -- rollup_stage_states's own tolerant
                    # fallback (see its docstring) picks these up the
                    # same way it already does for flow.status records,
                    # and marks the stage inferred.
                    for key, (status, _) in live_events.items():
                        if stage in key.split("."):
                            states[key] = status
    return raw, states


def genus_run_step_events(run_directory: Path) -> dict[str, tuple[str, float]]:
    """Read WOLF's own live per-step status record directly --
    `<run_directory>/wolf.step-status`, written by presentation.tcl's
    own create_flow_step wrapper (one real step's own bookkeeping, not
    Flowtool's) as `<step_name>|<status>|<unix_time>|<canonical_path>`
    lines, truncated fresh by `prepare_genus_inputs` at the start of
    every flowtool invocation.

    This exists specifically because Flowtool's own `flow.status`/
    `flow.metrics` are confirmed NOT promptly updated per step when a
    step runs as part of a manually-typed `run_flow` at an interactive
    Genus/Innovus prompt -- real, observed on an actual run: `flow.status`
    sat unchanged for well over an hour while the console clearly showed
    steps completing one after another. wolf.step-status instead reflects
    each step directly, independent of Flowtool's own buffering.

    Returns {key: (state, unix_time)}, state one of "running"/
    "complete"/"failed" via the same vocabulary genus_run_status itself
    uses, and unix_time the real timestamp of that latest record (used
    by stage_step_detail to compute how long a still-running step has
    actually been running). `key` is the real canonical dotted path
    (flow.status's own form, via presentation.tcl's own
    `wolf_step_canonical_path`) when the Tcl side could compute one,
    which fully disambiguates a step name reused more than once within
    the *same* stage (e.g. init_genus, both syn_opt's own direct member
    and one of report_synth's own nested leaf steps -- confirmed hit
    for real: report_synth falsely showed "running" because syn_opt's
    own already-complete direct init_genus cross-matched, by bare name
    alone, into report_synth's own unrelated, not-yet-started nested
    init_genus). Falls back to the bare step name as `key` for an
    older-format line with no canonical path recorded (a session still
    running the previous presentation.tcl -- the same "won't affect an
    already-running session" limit every Tcl change this session has
    had). A caller matching a specific canonical path should check that
    key first and the bare step name second (`stage_step_detail` and
    genus_run_status's own live overlay both do), which correctly
    handles either format without needing to know which is in effect.
    A later record for the same key always overwrites an earlier one,
    same as genus_run_status. Degrades to {} rather than raising on a
    missing file -- e.g. before any step has executed yet this
    invocation."""
    events: dict[str, tuple[str, float]] = {}
    for _name, status, event_time, key in _read_step_status(run_directory):
        if status in _FLOW_STATUS_FAILED_STATES:
            events[key] = ("failed", event_time)
        elif status in _FLOW_STATUS_SUCCESS_STATES:
            events[key] = ("complete", event_time)
        elif status in _FLOW_STATUS_RUNNING_STATES:
            events[key] = ("running", event_time)
    return events


def genus_run_active_elapsed(
    run_directory: Path,
    stage_times: Optional[Mapping[str, tuple[Optional[float], Optional[float]]]] = None,
) -> Optional[float]:
    """How long the running stage has been running, in seconds: now
    minus the start of the most recently started stage that has not
    finished (see genus_run_stage_timestamps). Independent of
    flow.metrics' own total_real_seconds, which (like flow.status) is
    confirmed not promptly updated during a manually-typed run_flow.

    A single `wolf run` covers several stages and wolf.step-status is
    only truncated once per `wolf run`, so the file's earliest
    timestamp is the run's start, not the stage's -- used only as a
    fallback for a run with no resolvable stage structure. Returns None
    when nothing has started (a missing or empty wolf.step-status)."""
    unfinished = [
        start for start, end in (
            stage_times if stage_times is not None else genus_run_stage_timestamps(run_directory)
        ).values()
        if start is not None and end is None
    ]
    if unfinished:
        # The running stage's own start, never the run's: a single
        # `wolf run` covers several stages, and wolf.step-status keeps
        # every one of them.
        return time.time() - max(unfinished)
    timestamps = [event_time for _, _, event_time, _ in _read_step_status(run_directory)]
    return time.time() - min(timestamps) if timestamps else None


def genus_run_step_elapsed(run_directory: Path) -> dict[str, float]:
    """Real per-step duration -- how long a step that has finished
    actually took, or how long a still-running one has been running so
    far -- derived from wolf.step-status's own `starting` and later
    terminal (`success`/`failed`) records for the same key.
    genus_run_step_events only ever keeps the *latest* record per key
    (by design, for current status), which discards the earlier
    `starting` timestamp a completed step would need to compute its own
    duration from; this re-reads the same file to keep both.

    Returns {key: elapsed_seconds} -- keyed the same way
    genus_run_step_events is (the real canonical dotted path when
    presentation.tcl recorded one, the bare step name as a fallback for
    an older-format line). A key with no `starting` record seen (a run
    continuing from a checkpoint older than this file, say) is simply
    left out rather than guessed."""
    start_times: dict[str, float] = {}
    latest: dict[str, tuple[str, float]] = {}
    for _name, status, event_time, key in _read_step_status(run_directory):
        if status in _FLOW_STATUS_RUNNING_STATES:
            start_times[key] = event_time
            latest[key] = ("running", event_time)
        elif status in _FLOW_STATUS_SUCCESS_STATES:
            latest[key] = ("complete", event_time)
        elif status in _FLOW_STATUS_FAILED_STATES:
            latest[key] = ("failed", event_time)
    now = time.time()
    elapsed: dict[str, float] = {}
    for key, (state, event_time) in latest.items():
        start = start_times.get(key)
        if start is None:
            continue
        elapsed[key] = (now - start) if state == "running" else (event_time - start)
    return elapsed


def genus_run_step_timestamps(run_directory: Path) -> dict[str, tuple[float, Optional[float]]]:
    """The same real `starting`/terminal record pairs as
    genus_run_step_elapsed, exposing the raw unix timestamps instead of
    a derived duration -- for `wolf.snapshot`'s own per-step
    started/ended fields. Returns {key: (start, end)}; `end` is `None`
    for a step genus_run_step_elapsed would report as still running."""
    start_times: dict[str, float] = {}
    latest: dict[str, tuple[str, float]] = {}
    for _name, status, event_time, key in _read_step_status(run_directory):
        if status in _FLOW_STATUS_RUNNING_STATES:
            start_times[key] = event_time
            latest[key] = ("running", event_time)
        elif status in _FLOW_STATUS_SUCCESS_STATES:
            latest[key] = ("complete", event_time)
        elif status in _FLOW_STATUS_FAILED_STATES:
            latest[key] = ("failed", event_time)
    timestamps: dict[str, tuple[float, Optional[float]]] = {}
    for key, (state, event_time) in latest.items():
        start = start_times.get(key)
        if start is None:
            continue
        timestamps[key] = (start, None if state == "running" else event_time)
    return timestamps


def genus_run_status_elapsed(run_directory: Path) -> dict[str, float]:
    """The same real per-step duration as genus_run_step_elapsed, from
    flow.status instead of wolf.step-status -- Flowtool's own
    `starting`/terminal record pairs per canonical path, confirmed real
    (each one carries its own real unix `time`). This covers a
    completed step that finished before wolf.step-status existed for
    this run (an older stage, run under a previous presentation.tcl),
    or any step genuinely driven by Flowtool's own prompt invocation
    rather than a manually-typed `run_flow` (where flow.status itself
    is confirmed to stay prompt). `stage_step_detail` tries
    genus_run_step_elapsed first and falls back to this.

    Returns {canonical_path: elapsed_seconds}, left out for a path
    whose own `starting` record this run hasn't seen."""
    status_file = run_directory / "flow.status"
    if not status_file.is_file():
        return {}
    top_flow = _run_top_flow(run_directory)
    start_times: dict[str, float] = {}
    latest: dict[str, tuple[str, float]] = {}
    for record in _status_stream(run_directory).records:
        if record.get("script") == "flowtool":
            continue
        path = _flow_status_path(record, top_flow)
        status = record.get("status", "").lower()
        time_field = record.get("time")
        if not path or not status or time_field is None:
            continue
        try:
            event_time = float(time_field)
        except ValueError:
            continue
        if status in _FLOW_STATUS_RUNNING_STATES:
            start_times[path] = event_time
            latest[path] = ("running", event_time)
        elif status in _FLOW_STATUS_SUCCESS_STATES:
            latest[path] = ("complete", event_time)
        elif status in _FLOW_STATUS_FAILED_STATES:
            latest[path] = ("failed", event_time)
    now = time.time()
    elapsed: dict[str, float] = {}
    for path, (state, event_time) in latest.items():
        start = start_times.get(path)
        if start is None:
            continue
        elapsed[path] = (now - start) if state == "running" else (event_time - start)
    return elapsed


def genus_run_status_timestamps(run_directory: Path) -> dict[str, tuple[float, Optional[float]]]:
    """The same real `starting`/terminal record pairs as
    genus_run_status_elapsed, exposing the raw unix timestamps instead
    of a derived duration -- see genus_run_step_timestamps, this is its
    flow.status-sourced counterpart."""
    status_file = run_directory / "flow.status"
    if not status_file.is_file():
        return {}
    top_flow = _run_top_flow(run_directory)
    start_times: dict[str, float] = {}
    latest: dict[str, tuple[str, float]] = {}
    for record in _status_stream(run_directory).records:
        if record.get("script") == "flowtool":
            continue
        path = _flow_status_path(record, top_flow)
        status = record.get("status", "").lower()
        time_field = record.get("time")
        if not path or not status or time_field is None:
            continue
        try:
            event_time = float(time_field)
        except ValueError:
            continue
        if status in _FLOW_STATUS_RUNNING_STATES:
            start_times[path] = event_time
            latest[path] = ("running", event_time)
        elif status in _FLOW_STATUS_SUCCESS_STATES:
            latest[path] = ("complete", event_time)
        elif status in _FLOW_STATUS_FAILED_STATES:
            latest[path] = ("failed", event_time)
    timestamps: dict[str, tuple[float, Optional[float]]] = {}
    for path, (state, event_time) in latest.items():
        start = start_times.get(path)
        if start is None:
            continue
        timestamps[path] = (start, None if state == "running" else event_time)
    return timestamps


def genus_run_stage_timestamps(run_directory: Path) -> dict[str, tuple[Optional[float], Optional[float]]]:
    """Per-stage real (started, ended) unix timestamps -- the earliest
    start and latest end across the stage's own real leaf steps (this
    run's own frozen flow snapshot, without members its feature
    conditions disable, plus steps of flows the stage scheduled, such as
    its report flow), preferring wolf.step-status over flow.status for a
    leaf path both sources have a record for.

    `ended` is `None` while any leaf that has started hasn't finished
    yet, or a flow the stage scheduled is still running (the stage is
    still running); a stage with no evidence at all is left out of the
    returned dict, matching load_status's own absence-means-no-
    evidence-yet convention."""
    evidence = _run_evidence(run_directory)
    if evidence is None:
        return {}
    followed = _stages_followed_by_evidence(evidence)
    rolled = rollup_stage_states(
        evidence.states, tuple(spec.name for spec in evidence.specs),
        run_directory=run_directory, evidence=evidence,
    )
    attempts = stage_attempts(run_directory)
    result: dict[str, tuple[Optional[float], Optional[float]]] = {}
    for spec in evidence.specs:
        leaves, extra = _stage_effective_leaves(evidence, spec, include_queued=spec.name not in followed)
        # Records under the stage that are not planned steps (a
        # session's own pre-steps) still mark when it started.
        leaf_set = set(leaves)
        leaves = leaves + [
            path for path in evidence.observed
            if path.startswith(f"{spec.path}.") and path not in leaf_set
            and not any(path.startswith(f"{leaf}.") for leaf in leaf_set)
        ]
        span = _span(evidence, leaves, extra)
        if span is None:
            continue
        attempt_start = attempts.get(spec.name, (None, None))[1]
        if attempt_start is not None and span[0] is not None and attempt_start < span[0]:
            # A rerun stage starts when its attempt did: a session's
            # pre-steps can repeat, and only their latest start is kept.
            span = (attempt_start, span[1])
        if rolled.get(spec.name) == "running":
            span = (span[0], None)
        result[spec.name] = span
    return result


def _memory_mb(value: Optional[str]) -> Optional[float]:
    """Flowtool reports memory as a free-text string like "39197 MB" --
    pull out just the leading number, degrading to None (left out of the
    result) for anything that doesn't look like that."""
    if not value:
        return None
    match = re.match(r"\s*([-+]?\d+(?:\.\d+)?)\s*MB\b", value, flags=re.IGNORECASE)
    return float(match.group(1)) if match else None


def genus_run_metrics(run_directory: Path) -> dict[str, Any]:
    """Read Flowtool's own real per-run metrics record directly --
    `<run_directory>/flow.metrics`, a single JSON object (confirmed real
    against an actual run, written alongside flow.status): a top-level
    `metrics` list holds the *current* in-progress snapshot's own
    key/value pairs (including `flowtool.status`, Flowtool's own
    free-text one-line summary of what's running right now -- e.g.
    "Running flows... (1 running)\\n* flow_current @ genus:
    block.synthesis.syn_map.block_start -> ..."), `total_real`/
    `total_cpu` are the whole flow's own cumulative wall/CPU seconds so
    far, and `snapshots` holds one entry per *completed* child stage at
    the current nesting level, each with its own `key` (a Tcl list
    ending in "flow:<stage name>", not the step-level canonical path
    genus_run_status uses) and `metrics` (that stage's own
    `flow.realtime`/`flow.cputime`/memory totals).

    Returns a flat dict of display-ready metrics, plus one internal
    convention key, "stage_elapsed_seconds" (a {stage: seconds} dict
    pulled out of `snapshots`) -- `load_status` pops that back out
    before showing the metrics table or JSON, using it only to fill in
    `StageResult.elapsed_seconds` for a Cadence run's completed stages
    (which, unlike a generically-tracked `wolf.stage-results` run, have
    no other source of real timing). Degrades to {} rather than raising
    on a missing or malformed file."""
    metrics_file = run_directory / "flow.metrics"
    if not metrics_file.is_file():
        return {}
    try:
        data = json.loads(metrics_file.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    current = {
        entry.get("name"): entry.get("value")
        for entry in data.get("metrics", []) if isinstance(entry, dict)
    }
    result: dict[str, Any] = {}
    if "flowtool.status" in current:
        result["cadence.current_activity"] = current["flowtool.status"]
    for key, source in (
        ("cadence.total_real_seconds", "total_real"), ("cadence.total_cpu_seconds", "total_cpu"),
    ):
        value = data.get(source)
        if isinstance(value, (int, float)):
            result[key] = float(value)
    memory_mb = _memory_mb(current.get("flow.memory.resident"))
    if memory_mb is not None:
        result["cadence.memory_resident_mb"] = memory_mb
    peak_mb = _memory_mb(current.get("flow.memory.resident.peak"))
    if peak_mb is not None:
        result["cadence.memory_resident_peak_mb"] = peak_mb
    stage_elapsed: dict[str, float] = {}
    for snapshot in data.get("snapshots", []):
        if not isinstance(snapshot, dict):
            continue
        key = snapshot.get("key", "")
        stage = key.split()[-1].removeprefix("flow:") if key else ""
        if stage not in STAGE_ORDER:
            continue
        snapshot_metrics = {
            entry.get("name"): entry.get("value")
            for entry in snapshot.get("metrics", []) if isinstance(entry, dict)
        }
        realtime = snapshot_metrics.get("flow.realtime")
        try:
            stage_elapsed[stage] = float(realtime)
        except (TypeError, ValueError):
            continue
    if stage_elapsed:
        result["stage_elapsed_seconds"] = stage_elapsed
    return result


# area/timing/power.<stage>.rpt -- Genus's own real, already-written report
# files (named via flow_report_name, see common_flows.tcl's own header on
# report_synth), confirmed real and already present on disk for any
# completed synthesis stage, same naming convention for the implementation
# (Innovus) stages below -- same flow_report_name mechanism, no separate
# format confirmed yet for the implementation side, so this parses them
# with the exact same parsers as synthesis until real evidence says
# otherwise.
_QOR_REPORT_KINDS = ("area", "timing", "power")

# {report path: (mtime, parsed)} -- a report file is Genus's own static
# snapshot from whichever step wrote it, never rewritten again once that
# step finishes, so re-parsing it every `wolf status --watch` tick (the
# whole point of this cache) would be pure waste; the mtime check itself
# is one cheap stat() call either way.
_qor_report_cache: dict[Path, tuple[float, dict[str, float]]] = {}


def _cached_qor_parse(path: Path, parser) -> Optional[dict[str, float]]:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    cached = _qor_report_cache.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    result = parser(path)
    if result is not None:
        _qor_report_cache[path] = (mtime, result)
    return result


def _parse_area_report(path: Path) -> Optional[dict[str, float]]:
    """The design's own top-level row from a real Genus area report --
    confirmed real shape: a `---`-only separator line, then one row per
    hierarchy level, each indented except the top (design) row, whose
    own last four whitespace-separated fields are Cell Count/Cell Area/
    Net Area/Total Area regardless of how many name columns precede
    them (the design's own instance name has no separate Module
    column, unlike every child row)."""
    in_table = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not in_table:
            if line.strip().startswith("---"):
                in_table = True
            continue
        if not line.strip() or line[0].isspace():
            continue  # blank, or an indented (non-top-level) row.
        tokens = line.split()
        if len(tokens) < 4:
            return None
        try:
            cell_count = float(tokens[-4])
            cell_area, net_area, total_area = (float(token) for token in tokens[-3:])
        except ValueError:
            return None
        return {
            "cell_count": cell_count, "cell_area_um2": cell_area,
            "net_area_um2": net_area, "total_area_um2": total_area,
        }
    return None


def _parse_timing_report(path: Path) -> Optional[dict[str, float]]:
    """The real SETUP `View: ALL` summary row from a Genus timing
    report -- confirmed real shape: `View: ALL  <wns>  <tns>  <fep>`.
    A second, DRV-section `View: ALL` line (no trailing numbers, "N/A"
    checks) is skipped automatically since it has too few fields."""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith("View:"):
            continue
        tokens = stripped.split()
        if len(tokens) < 5:
            continue
        try:
            wns, tns, fep = (float(token) for token in tokens[2:5])
        except ValueError:
            continue
        return {"worst_slack_ps": wns, "total_negative_slack_ps": tns, "failing_endpoints": fep}
    return None


def _parse_power_report(path: Path) -> Optional[dict[str, float]]:
    """The real `Subtotal` row from a Genus power report -- confirmed
    real shape: `Subtotal  <leakage>  <internal>  <switching>  <total>
    <row%>`, watts, scientific notation."""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith("Subtotal"):
            continue
        tokens = stripped.split()
        if len(tokens) < 5:
            return None
        try:
            leakage, internal, switching, total = (float(token) for token in tokens[1:5])
        except ValueError:
            return None
        return {
            "leakage_w": leakage, "internal_w": internal,
            "switching_w": switching, "total_w": total,
        }
    return None


_QOR_PARSERS = {
    "area": _parse_area_report, "timing": _parse_timing_report, "power": _parse_power_report,
}


def genus_run_qor(run_directory: Path) -> dict[str, dict[str, dict[str, float]]]:
    """Real QoR figures straight from Genus's own already-written
    area/timing/power reports for every stage that has
    produced one so far -- `wolf status --watch`'s QoR table. Each
    report is Genus's own static snapshot (never rewritten once its
    own step finishes), so this is mtime-cached per file rather than
    re-parsed every call.

    Returns {stage: {kind: {field: value}}}, only for (stage, kind)
    pairs whose report file actually exists and parsed successfully --
    a stage with no reports directory yet, or with some but not all
    three report kinds (report_synth hasn't finished, say), simply has
    whatever is real and present, not a guess at the rest."""
    reports_directory = run_directory / "reports"
    if not reports_directory.is_dir():
        return {}
    result: dict[str, dict[str, dict[str, float]]] = {}
    for stage in STAGE_ORDER:
        for kind in _QOR_REPORT_KINDS:
            # flow_report_name (common_flows.tcl's flow_header_tcl) names
            # this same per-stage subdirectory every real report write
            # joins in now -- confirmed real, a project opening the run
            # directory by hand found every reports/<stage>/ subdirectory
            # Flowtool itself pre-creates sitting empty, with every
            # actual report still landing flat one level up.
            report_path = reports_directory / stage / f"{kind}.{stage}.rpt"
            if not report_path.is_file():
                continue
            parsed = _cached_qor_parse(report_path, _QOR_PARSERS[kind])
            if parsed is not None:
                result.setdefault(stage, {})[kind] = parsed
    return result


_ATTEMPT_FILE = re.compile(r"^(?P<stage>[a-z_]+)(?:_(?P<retry>\d+))?$")


def stage_attempt_counts(run_directory: Path) -> dict[str, int]:
    """How many times Flowtool actually (re)ran each stage, counted from
    file *names* alone in `flow.status.d/` -- confirmed real naming from
    a real run: one file per stage for the first attempt (bare stage
    name, e.g. `postroute`) and one more per retry (`postroute_1`,
    `postroute_2`, ...). Never opens any of these files -- a retry count
    is exactly the number of names present, nothing inside them is
    needed.

    `flow.status` itself (see genus_run_status) only ever keeps the
    latest outcome per step, so a stage that failed twice and then
    succeeded shows as plain "complete" there with no sign it was ever
    retried -- this is the only source of that count. Returns {} for a
    run whose Flowtool is too old to write `flow.status.d` at all (no
    directory), not a guess of zero attempts for every stage."""
    status_directory = run_directory / "flow.status.d"
    if not status_directory.is_dir():
        return {}
    counts: dict[str, int] = {}
    try:
        names = [entry.name for entry in status_directory.iterdir() if entry.is_file()]
    except OSError:
        return {}
    for name in names:
        match = _ATTEMPT_FILE.fullmatch(name)
        if not match or match.group("stage") not in STAGE_ORDER:
            continue
        counts[match.group("stage")] = counts.get(match.group("stage"), 0) + 1
    return counts


# Innovus verifyGeometry/verifyConnectivity reports -- confirmed real
# file names (`*.geom.rpt`/`*.conn.rpt`, sitting directly in the run
# directory) and confirmed real *shapes* from a masked (words/numbers
# replaced, never pasted verbatim) rendering of both, real for this
# flow:
#
#   geom.rpt, the all-clear case:
#     No DRC violations <word> found
#
#   conn.rpt: a header line, then zero or more per-violation lines each
#   starting with the literal word "Net", then a "<word> Summary" block
#   ending "End Summary" whose own numbered lines include one of the
#   shape "<N> total <word>(<word>)<id>".
#
# `reports/DRC/`/`reports/LVS/` are deliberately NOT scanned here --
# confirmed real for this flow that `reports/DRC/` holds unrelated
# timing/netlist checks and `reports/LVS/` is empty; scanning those
# with a DRC/LVS-shaped parser risked misreading an unrelated report as
# a real check result. Calibre's own `calibre/<stage>/{drc,lvs,fill}`
# is a known, confirmed-real second source this does not cover yet --
# its own file names inside those folders aren't known, so nothing is
# guessed there.
_GEOM_CLEAN_LINE = re.compile(r"^\s*No\s+DRC\s+violations\b", re.IGNORECASE)
# Unconfirmed: no real nonzero geom.rpt has been seen, only the
# all-clear case above. This is a best-effort guess at the nonzero
# shape, pending real confirmation via the self-check tool.
_GEOM_COUNT_LINE = re.compile(r"^\s*(\d+)\s+DRC\s+violations?\b", re.IGNORECASE)
_CONN_NET_LINE = re.compile(r"^\s*Net\b")
_CONN_TOTAL_LINE = re.compile(r"^\s*(\d+)\s+total\b", re.IGNORECASE)


def _parse_geom_report(path: Path) -> Optional[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if _GEOM_CLEAN_LINE.match(line):
            return {"status": "pass", "violations": 0}
        count_match = _GEOM_COUNT_LINE.match(line)
        if count_match:
            count = int(count_match.group(1))
            return {"status": "pass" if count == 0 else "fail", "violations": count}
    return None


def _parse_conn_report(path: Path) -> Optional[dict[str, Any]]:
    net_violation_lines = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        total_match = _CONN_TOTAL_LINE.match(line)
        if total_match:
            count = int(total_match.group(1))
            return {"status": "pass" if count == 0 else "fail", "violations": count}
        if _CONN_NET_LINE.match(line):
            net_violation_lines += 1
    if net_violation_lines:
        # No authoritative "<N> total ..." summary line found, but real
        # per-violation "Net ..." lines were -- a weaker, but still
        # real, count.
        return {"status": "fail", "violations": net_violation_lines}
    return None


def genus_run_checks(run_directory: Path) -> dict[str, dict[str, Any]]:
    """DRC/LVS pass/fail and violation count, from Innovus's own
    verifyGeometry (`*.geom.rpt`)/verifyConnectivity (`*.conn.rpt`)
    reports in the run directory -- see the parsers above for exactly
    what shape is confirmed real versus still a best-effort guess."""
    result: dict[str, dict[str, Any]] = {}
    for kind, root_glob, parser in (
        ("drc", "*.geom.rpt", _parse_geom_report), ("lvs", "*.conn.rpt", _parse_conn_report),
    ):
        try:
            candidates = sorted(run_directory.glob(root_glob))
        except OSError:
            continue
        for candidate in candidates:
            parsed = _cached_qor_parse(candidate, parser)
            if parsed is not None:
                # A pointer to the real report, relative to the run
                # directory -- never an absolute path (see digest.py's
                # own module docstring on what never reaches a digest).
                result[kind] = {**parsed, "report": candidate.name}
                break
    return result


def _period_ns(period_ps: Any) -> str:
    value = Decimal(str(period_ps)) / Decimal("1000")
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def validate_genus(
    context: ResolvedContext,
    *,
    executable_lookup=shutil.which,
    physical: bool = False,
) -> tuple[GenusValidation, ...]:
    """Validate Genus and any explicitly configured technology inputs.

    Technology-independent elaboration may omit physical views.  When a view
    is configured, however, it must exist before a run is allocated.
    """
    checks = []
    flowtool = executable_lookup("flowtool")
    checks.append(GenusValidation("flowtool", flowtool is not None, flowtool or "unavailable"))
    try:
        setup_template, flow_template = _flowtool_templates(context, _flow_root(context))
        detail = f"{setup_template}, {flow_template}" if setup_template else str(flow_template)
        checks.append(GenusValidation("flowtool templates", True, detail))
    except ValueError as error:
        checks.append(GenusValidation("flowtool templates", False, str(error)))
    technology = context.technology
    if technology is not None:
        checks.append(GenusValidation(
            "technology timing libraries", bool(technology.timing_libraries),
            ", ".join(str(path) for path in technology.timing_libraries) or "none configured",
        ))
        if physical:
            # Split so a real gap says exactly which piece is missing --
            # a combined "technology and cell LEF" message left someone
            # with only one of the two guessing which one Innovus
            # actually lacks. A tracked package that ships one real
            # merged LEF (technology + cell geometry together) has both
            # non-empty from the same file (see environment.py's own
            # _technology_inputs), so this isn't asking for two separate
            # files -- only that Innovus's own real minimum (routing-
            # layer/site geometry, and standard-cell abstracts) is
            # actually present, however it got there.
            checks.append(GenusValidation(
                "technology LEF", bool(technology.technology_lefs),
                "technology LEF (routing layers/sites) required for physical implementation"
                if not technology.technology_lefs else
                ", ".join(str(path) for path in technology.technology_lefs),
            ))
            checks.append(GenusValidation(
                "cell LEF", bool(technology.cell_lefs),
                "cell LEF (standard-cell abstracts) required for physical implementation"
                if not technology.cell_lefs else
                ", ".join(str(path) for path in technology.cell_lefs),
            ))
            checks.append(GenusValidation(
                "technology RC", bool(technology.rc_files),
                "RC setup/extraction collateral (qrc techfiles/captables) required for "
                "physical implementation" if not technology.rc_files else
                ", ".join(str(path) for path in technology.rc_files),
            ))
    for key in ("LIBRARY_FILES", "LEF_FILES", "QRC_TECH_FILE", "TECHNOLOGY_SETUP"):
        value = context.values.get(key)
        if value:
            paths = [Path(item) for item in value.split()]
            missing = [str(path) for path in paths if not path.is_file()]
            checks.append(GenusValidation(key, not missing, ", ".join(missing) or value))
    return tuple(checks)


def _tcl_quote(value: str) -> str:
    return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""


def _digest(files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.read_bytes())
    return digest.hexdigest()


# Must match prepare_genus_inputs' own _snapshot_scripts call -- the real
# step-definition files a run actually executes.
_FLOW_SCRIPT_NAMES = (
    "presentation.tcl", "common_flows.tcl", "common_steps.tcl", "synthesis.tcl",
    "floorplanning.tcl", "cts.tcl", "route.tcl", "postroute.tcl",
)


def bundled_flow_digest() -> str:
    """A short content hash identifying exactly which revision of WOLF's
    own bundled flow Tcl (_data/flows/cadence-genus/*.tcl) a run actually
    executes -- "default" alone doesn't say which one. Hashing the real
    file content, not a git commit, means it's accurate even for an
    editable/dev install with uncommitted local changes, which is
    exactly the case this was built under."""
    flow_root = builtin_flow_root("cadence-genus")
    return _digest([flow_root / name for name in _FLOW_SCRIPT_NAMES])[:12]


def run_identity_sha(run_directory: Path) -> Optional[str]:
    """A short content hash identifying this run's own frozen recipe --
    its flow scripts snapshot (scripts_directory), rendered
    setup.<design>.yaml, and rendered flow.<design>.yaml. Two runs
    sharing this hash used the identical flow, setup, and config;
    two that don't diverged in at least one of them -- a quick way for
    an external tool to tell consecutive runs of the same environment
    apart from a real recipe change, without comparing file contents
    itself. Deliberately excludes anything run-directory- or
    run-number-specific (paths, timestamps): re-running the same
    environment unchanged reproduces the same hash. None when the run
    has no frozen manifest, or none of the three inputs exist."""
    manifest_path = run_directory / "wolf.resolved.yaml"
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(manifest, dict):
        return None
    files: list[Path] = []
    scripts_directory = manifest.get("scripts_directory")
    if scripts_directory:
        scripts_path = Path(scripts_directory)
        if scripts_path.is_dir():
            files.extend(sorted(path for path in scripts_path.iterdir() if path.is_file()))
    design = manifest.get("design")
    design_name = design.get("name") if isinstance(design, dict) else None
    if design_name:
        for candidate in (
            run_directory / f"setup.{design_name}.yaml", run_directory / f"flow.{design_name}.yaml",
        ):
            if candidate.is_file():
                files.append(candidate)
    if not files:
        return None
    return _digest(files)[:12]


_CREATE_FLOW_STEP_RE = re.compile(r"create_flow_step\s+-name\s+(\S+)[^{]*\{")
_CREATE_FLOW_RE = re.compile(r"create_flow\s+-name\s+(\S+)([^{]*)\{")


def _braced_block(text: str, open_brace_index: int) -> str:
    """The real `{...}` block starting at `text[open_brace_index]`, by
    brace-depth matching rather than a non-greedy regex -- both a step
    body (an `if`, a `foreach`, ...) and a flow's own member list can
    legitimately contain nested braces that a regex would truncate at
    the first inner `}`."""
    depth = 0
    end = open_brace_index
    for index in range(open_brace_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                end = index
                break
    return text[open_brace_index:end + 1]


def _extract_step_bodies(text: str) -> dict[str, str]:
    """Pull out each create_flow_step's raw Tcl body by brace-matching."""
    bodies: dict[str, str] = {}
    for match in _CREATE_FLOW_STEP_RE.finditer(text):
        bodies[match.group(1)] = _braced_block(text, match.end() - 1)
    return bodies


def _extract_flow_members(text: str) -> dict[str, tuple[str, ...]]:
    """Pull out each create_flow's own member list (step names and/or
    other flow names, in execution order) by the same brace-matching."""
    members: dict[str, tuple[str, ...]] = {}
    for match in _CREATE_FLOW_RE.finditer(text):
        block = _braced_block(text, match.end() - 1)
        # Tcl line-continuation: a backslash immediately before a newline
        # joins the next line into this one, the backslash itself is not
        # a member -- without this, a wrapped member list (every real one
        # here) leaves a literal "\" token behind.
        block = re.sub(r"\\\s*\n", " ", block)
        members[match.group(1)] = tuple(block.strip("{}").split())
    return members


def _extract_flow_flags(text: str) -> dict[str, str]:
    """Pull out each create_flow's own flag text (everything between
    `-name X` and the opening member-list brace), keyed by flow name --
    `derive_stage_order` below tests this for the real Flowtool/Stylus
    `-skip_metric` flag, the one generic (not WOLF- or project-specific)
    signal that a create_flow is a pure orchestration container rather
    than a selectable stage."""
    return {match.group(1): match.group(2) for match in _CREATE_FLOW_RE.finditer(text)}


def flow_membership(flow_root: Optional[Path] = None) -> dict[str, tuple[str, ...]]:
    """Every real create_flow's own member list across `flow_root`
    (defaulting to WOLF's bundled flow; currently all in
    common_flows.tcl, but scans every flow file in case a fork adds
    more) -- e.g. "syn_generic" -> ("block_start", "avoid_module_renaming",
    ..., "report_synth"). A member is either a real create_flow_step name
    (a leaf -- see flow_step_digests) or another flow name (nested, like
    report_synth inside syn_generic, or synthesis/implementation inside
    block); the caller expands those recursively with
    flow_descendant_steps.

    A caller with a project's own flow package (or a run's own frozen
    flow-script snapshot) passes its root explicitly; that root is
    scanned by the same fixed file-name list, skipping any that don't
    exist there (a project's own package need not define every one of
    WOLF's bundled file names), rather than failing outright."""
    root = flow_root if flow_root is not None else builtin_flow_root("cadence-genus")
    members: dict[str, tuple[str, ...]] = {}
    for name in _FLOW_SCRIPT_NAMES:
        path = root / name
        if not path.is_file():
            continue
        members.update(_extract_flow_members(path.read_text(encoding="utf-8")))
    return members


def _flow_flags(flow_root: Optional[Path] = None) -> dict[str, str]:
    """Same scan as `flow_membership`, but returning each flow's own
    flag text instead of its members -- kept as a separate pass (not
    folded into `flow_membership`'s return) so every existing caller of
    `flow_membership()` keeps its exact `dict[str, tuple[str, ...]]`
    shape."""
    root = flow_root if flow_root is not None else builtin_flow_root("cadence-genus")
    flags: dict[str, str] = {}
    for name in _FLOW_SCRIPT_NAMES:
        path = root / name
        if not path.is_file():
            continue
        flags.update(_extract_flow_flags(path.read_text(encoding="utf-8")))
    return flags


def flow_descendant_steps(
    name: str, membership: Optional[dict[str, tuple[str, ...]]] = None,
) -> tuple[str, ...]:
    """Every real create_flow_step reachable under a flow name, expanded
    recursively and flattened in execution order -- e.g.
    flow_descendant_steps("syn_generic") includes every leaf step
    syn_generic itself lists plus every leaf step its nested
    report_synth reference expands to. `name` that is itself already a
    real step (not a flow) returns just (name,) -- the recursion's own
    base case, so a caller doesn't need to know in advance which kind of
    name it has."""
    membership = membership if membership is not None else flow_membership()
    if name not in membership:
        return (name,)
    steps: list[str] = []
    seen: set[str] = set()
    for member in membership[name]:
        for step in flow_descendant_steps(member, membership):
            if step not in seen:
                steps.append(step)
                seen.add(step)
    return tuple(steps)


@dataclass(frozen=True)
class StageSpec:
    """One selectable `-from`/`-to` stage, as actually declared by a
    flow (bundled or a project's own) rather than WOLF's own fixed
    9-name list -- see `derive_stage_order`."""
    name: str
    path: str
    toplevel: str
    ambiguous: bool

    def selector(self) -> str:
        """The string a caller should pass as -from/-to: the bare
        name when it's unique across the whole derived order, the
        dotted disambiguation path otherwise."""
        return self.path if self.ambiguous else self.name


def flow_current_name(flow_template: Path) -> str:
    """The literal top-level flow a run actually executes, read out of
    `flow_template`'s own `flow_current:` key -- WOLF's bundled
    template says `block`; a project's own override says whatever its
    own top flow is named (e.g. "flow_current", confusingly reusing the
    YAML key's own name). This is never a `${TOKEN}` substitution --
    confirmed real in both the bundled template and every override this
    was built against -- so reading the template directly (not the
    run's own rendered flow.<design>.yaml) is safe even before a run
    exists yet, which `wolf run --plan` and shell completion both need.

    `flow_current:` is sometimes a YAML list rather than a single name
    -- CERN's hep-digital-flow-tsmc-28nm recipe runs several top flows
    in sequence (`[synthesis, implementation, export, signoff_checks]`)
    instead of naming one single container flow. That case returns the
    literal string "flow_current" -- the same synthetic container name
    a single-flow override already reuses for its own real top flow
    (see this docstring's own first paragraph), so every existing
    caller treats it identically whichever form it came from; the
    caller sources that name's own membership accordingly (see
    `_flow_structure_from`).

    A template with no readable `flow_current:` at all (a minimal
    fixture exercising something else entirely, or a genuinely
    nonstandard override) falls back to WOLF's own bundled top flow
    name ("block") rather than raising -- the safe default for a
    template that doesn't otherwise follow this convention."""
    text = flow_template.read_text(encoding="utf-8")
    try:
        document = _load_yaml_cached(flow_template)
    except yaml.YAMLError:
        document = None
    if isinstance(document, dict):
        flow_current = document.get("flow_current")
        if isinstance(flow_current, str):
            return flow_current
        if isinstance(flow_current, list) and any(
            isinstance(item, str) for item in flow_current
        ):
            return "flow_current"
    # The regex fallback below is for a document yaml.safe_load couldn't
    # parse at all; a bare "-" (the first token after "flow_current:\n"
    # when the value is a YAML list) is never a real flow name, so it's
    # excluded rather than returned as one.
    match = re.search(r"^flow_current:\s*(\S+)", text, re.MULTILINE)
    if match and match.group(1) != "-":
        return match.group(1)
    return "block"


def _collect_flow_yaml_members(
    name: str, body: Any,
    membership: dict[str, tuple[str, ...]], flags: dict[str, str],
) -> None:
    """Recursively fill `membership`/`flags` for one YAML-native flow
    name and everything nested under its own `steps:` list -- see
    `_flow_yaml_membership_and_flags`. A step whose own value isn't a
    mapping with a `steps:` list of its own (the common case: a bare
    leaf like `- block_start:`, or a leaf with only an `enabled:`
    condition like `- report_voters:\\n    enabled: "tmr_design"`) is
    never added to `membership` -- exactly flow_membership's own leaf
    convention, so every existing caller (flow_descendant_steps,
    derive_stage_order, stage_step_detail, ...) tells a leaf from a
    nested flow the same way regardless of which source it came from."""
    if name in membership:
        return
    args = body.get("args") if isinstance(body, dict) else None
    flags[name] = args if isinstance(args, str) else ""
    steps = body.get("steps") if isinstance(body, dict) else None
    members: list[str] = []
    if isinstance(steps, list):
        for item in steps:
            if not isinstance(item, dict):
                continue
            for member_name, member_body in item.items():
                if not isinstance(member_name, str):
                    continue
                members.append(member_name)
                if isinstance(member_body, dict) and isinstance(member_body.get("steps"), list):
                    _collect_flow_yaml_members(member_name, member_body, membership, flags)
    membership[name] = tuple(members)


def _flow_yaml_membership_and_flags(
    document: Mapping[str, Any],
) -> tuple[dict[str, tuple[str, ...]], dict[str, str]]:
    """The YAML-native equivalent of `flow_membership()`/`_flow_flags()`
    for a project flow package that declares its own flow structure
    directly in a rendered flow.<design>.yaml's `flows:` key (steps
    nested as single-key mappings), rather than in Tcl `create_flow`
    calls -- confirmed real for CERN's hep-digital-flow-tsmc-28nm
    recipe. `derive_stage_order`'s own `-skip_metric`-in-args
    convention for telling a pure container from a real stage carries
    over unchanged: a flow's `args:` text (e.g. "-tool innovus
    -skip_metric -tool_options -disable_user_startup") is read the
    same way flow flag text from Tcl already is.

    `flow_current:` being a YAML list rather than one flow name (see
    flow_current_name) is folded in here under the synthetic container
    name "flow_current", forced to act as a container (`-skip_metric`)
    regardless of whether the document ever says so explicitly, so
    every one of its own listed top flows is walked into rather than
    emitted as one single giant stage.

    A step's own `enabled:`/`features:` condition is never evaluated --
    the same documented limitation flow_membership's own Tcl scan
    already has for an `if {[get_feature ...]}`-wrapped create_flow:
    every member is recorded whether or not its own condition would
    actually be true for this run."""
    flows = document.get("flows")
    membership: dict[str, tuple[str, ...]] = {}
    flags: dict[str, str] = {}
    if isinstance(flows, dict):
        for name, body in flows.items():
            if isinstance(name, str):
                _collect_flow_yaml_members(name, body, membership, flags)
    flow_current = document.get("flow_current")
    if isinstance(flow_current, list):
        names = tuple(item for item in flow_current if isinstance(item, str))
        if names:
            membership["flow_current"] = names
            flags["flow_current"] = "-skip_metric"
    return membership, flags


def _flow_structure_from(
    flow_root: Path, flow_yaml: Path,
) -> tuple[str, dict[str, tuple[str, ...]], dict[str, str]]:
    """The real top-flow name plus the membership/flag maps to derive
    a flow's real stage order from -- read from `flow_yaml`'s own
    YAML-native `flows:` key when it declares one (see
    `_flow_yaml_membership_and_flags`), else from `flow_root`'s own Tcl
    `create_flow` declarations (`flow_membership`/`_flow_flags`). The
    one place both `_context_stage_order` (planning, before a run
    exists) and `_run_flow_structure` (an existing run's own frozen
    snapshot) decide which source is authoritative, so a YAML-native
    project flow is recognized the same way in both."""
    top_flow = flow_current_name(flow_yaml)
    try:
        document = _load_yaml_cached(flow_yaml)
    except (OSError, yaml.YAMLError):
        document = None
    if isinstance(document, dict) and isinstance(document.get("flows"), dict):
        return top_flow, *_flow_yaml_membership_and_flags(document)
    return top_flow, flow_membership(flow_root), _flow_flags(flow_root)


def derive_stage_order(
    flow_root: Path, top_flow: str,
    membership: Optional[dict[str, tuple[str, ...]]] = None,
    flags: Optional[dict[str, str]] = None,
) -> tuple[StageSpec, ...]:
    """The real, selectable `-from`/`-to` vocabulary for a flow, derived
    from its own `create_flow` declarations instead of WOLF's fixed
    9-name STAGE_ORDER.

    Walking every create_flow name reachable from `top_flow` would
    wrongly surface pure containers (block, synthesis, implementation)
    and nested reporting sub-flows (report_synth, report_floorplan,
    ...) alongside real stages -- neither belongs in today's STAGE_ORDER.
    The real, generic (not WOLF- or project-specific) signal that
    distinguishes them is Flowtool/Stylus's own `-skip_metric` flag:
    in the bundled flow it marks exactly the four pure-orchestration
    containers (synthesis, implementation, block, signoff) and nothing
    else. So: descend into a member only while it is itself a
    `-skip_metric` container; the moment a member isn't, emit it as a
    selectable stage and stop -- do not descend into its own nested
    sub-flows at all. This reproduces STAGE_ORDER exactly for the
    bundled flow (verified by `DeriveStageOrderTests`), and generalizes
    the same way to a project flow with extra trailing stages or its
    own container sub-flows (e.g. a signoff_checks container exposing
    physical_verification/extract/sta as siblings).

    A flow that never uses -skip_metric at all (no generic container
    signal present) falls back to just `top_flow`'s own direct members,
    emitted in order with no further descent -- a safe, documented
    degradation, not a crash.

    A bare name reached more than once (two different containers each
    declaring a stage of the same name) is marked `ambiguous=True` on
    every one of its occurrences; a caller must then use `StageSpec.path`
    (e.g. "implementation.design_finishing") to select it, the same
    dotted-path convention `stage_canonical_paths` already uses one
    level further down."""
    membership = membership if membership is not None else flow_membership(flow_root)
    flags = flags if flags is not None else _flow_flags(flow_root)
    any_container = any("-skip_metric" in flag.split() for flag in flags.values())

    ordered: list[tuple[str, str, str]] = []  # (name, path, toplevel)

    def walk(prefix: str, name: str, toplevel: str) -> None:
        for member in membership.get(name, ()):
            if member not in membership:
                continue  # a bare create_flow_step leaf, never a selectable stage
            is_container = any_container and "-skip_metric" in flags.get(member, "").split()
            if is_container:
                walk(f"{prefix}.{member}", member, toplevel or member)
            else:
                ordered.append((member, f"{prefix}.{member}", toplevel or member))

    walk(top_flow, top_flow, "")
    counts: dict[str, int] = {}
    for name, _, _ in ordered:
        counts[name] = counts.get(name, 0) + 1
    return tuple(
        StageSpec(name=name, path=path, toplevel=toplevel, ambiguous=counts[name] > 1)
        for name, path, toplevel in ordered
    )


_STAGE_TOPLEVEL_FLOW = {
    **{stage: "synthesis" for stage in SYNTHESIS_STAGES},
    **{stage: "implementation" for stage in IMPLEMENTATION_STAGES},
}


def _expand_canonical_paths(
    prefix: str, name: str, membership: dict[str, tuple[str, ...]], out: list[str],
) -> None:
    if name not in membership:
        out.append(f"{prefix}.{name}")
        return
    nested_prefix = f"{prefix}.{name}"
    for member in membership[name]:
        _expand_canonical_paths(nested_prefix, member, membership, out)


def stage_canonical_paths(
    stage: str, membership: Optional[dict[str, tuple[str, ...]]] = None,
) -> tuple[str, ...]:
    """Every real canonical dotted path (flow.status's own step key, e.g.
    "block.synthesis.syn_generic.report_synth.report_finish") that
    `stage` (a STAGE_ORDER name) owns -- unlike flow_descendant_steps,
    which flattens nested sub-flows away to their bare leaf step names,
    this keeps every intermediate flow name (block, synthesis/
    implementation, the stage itself, and any further nested flow like
    report_synth) as its own path segment, exactly matching how
    flow.status disambiguates a step name several stages share (like
    block_start) by which stage actually ran it.

    The "block.synthesis"/"block.implementation" prefix reflects the
    real, fixed create_flow topology in common_flows.tcl (block owns
    synthesis and implementation; each owns its own STAGE_ORDER
    sub-flows) -- not derived generically, since nothing else in the
    bundled flow needs that generality."""
    membership = membership if membership is not None else flow_membership()
    prefix = f"block.{_STAGE_TOPLEVEL_FLOW[stage]}"
    paths: list[str] = []
    _expand_canonical_paths(prefix, stage, membership, paths)
    return tuple(paths)


def _run_stage_canonical_path_prefixes(
    run_directory: Optional[Path],
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Once per call (not once per stage): this run's own derived
    stage order, as a {stage_name: parent_prefix} map (the dotted path
    *up to but not including* the stage itself, the same shape
    stage_canonical_paths' own "block.<toplevel>" prefix has) plus the
    membership tree it was derived from -- ({}, {}) when the run has
    no frozen flow snapshot at all (an older run, or none yet).

    A stage name appearing more than once in the run's own derived
    order (ambiguous, see derive_stage_order) keeps only its first
    occurrence here -- status rollup/display is keyed by bare stage
    name, one row per name, same limitation -from/-to's own dotted-path
    disambiguation doesn't need to solve for this."""
    if run_directory is None:
        return {}, {}
    structure = _run_flow_structure(run_directory)
    if structure is None:
        return {}, {}
    flow_root, top_flow, membership, flags = structure
    prefixes: dict[str, str] = {}
    for spec in derive_stage_order(flow_root, top_flow, membership, flags):
        prefixes.setdefault(spec.name, spec.path.rsplit(".", 1)[0])
    return prefixes, membership


def _canonical_paths_for_stage(
    stage: str, run_prefixes: dict[str, str], run_membership: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Every real canonical dotted path for `stage`, preferring the
    run's own frozen flow snapshot (`run_prefixes`/`run_membership`,
    see `_run_stage_canonical_path_prefixes`) whenever it declares this
    stage at all -- never the bundled STAGE_ORDER tree just because
    `stage`'s own name happens to collide with one of its names.
    Confirmed real bug this fixes: a project flow reusing a bundled
    name like "floorplan" has its own real path prefix (e.g.
    "flow_current.implementation.floorplan", not
    "block.implementation.floorplan"); using the bundled prefix for a
    same-named stage matched nothing by real path, and a shared leaf
    step name (block_start, block_finish, export, lec, ... -- ordinary
    Flowtool/Innovus step names many flows reuse) could still match by
    *bare name alone*, reporting the right live state under the wrong
    (bundled) canonical path while the stage's real steps went
    unaccounted for -- exactly the "wrong step tree, stuck at complete
    while still running" symptom this was built against. Falls back to
    the bundled tree only when the run has no snapshot at all, or its
    own derived order doesn't include this stage."""
    if stage in run_prefixes:
        paths: list[str] = []
        _expand_canonical_paths(run_prefixes[stage], stage, run_membership, paths)
        return tuple(paths)
    if stage in _STAGE_TOPLEVEL_FLOW:
        return stage_canonical_paths(stage)
    return ()


def flow_step_digests() -> dict[str, str]:
    """A short content hash per real create_flow_step in the bundled
    flow -- lets a run (or a human reading two runs' logs) tell exactly
    which steps changed between them, not just that *something* in the
    bundled flow did (bundled_flow_digest alone can't distinguish "the
    report step changed" from "the synthesis step changed"). Keyed by
    step name, sorted by the caller as needed."""
    flow_root = builtin_flow_root("cadence-genus")
    digests: dict[str, str] = {}
    for name in _FLOW_SCRIPT_NAMES:
        text = (flow_root / name).read_text(encoding="utf-8")
        for step_name, body in _extract_step_bodies(text).items():
            digests[step_name] = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
    return digests


def _rollup_one_state(known: dict[str, str], descendant_count: int) -> str:
    values = list(known.values())
    if "failed" in values:
        return "failed"
    if "running" in values:
        return "running"
    # "complete" only counts for the *stage* once every one of its real
    # descendant steps is accounted for -- a partial sample (e.g. only
    # block_start, a name several stages share) all happening to read
    # "complete" says nothing about the steps genus_run_status had no
    # line for at all, and must not be mistaken for the whole stage
    # being done.
    if len(known) == descendant_count and all(value == "complete" for value in values):
        return "complete"
    if "complete" in values:
        # Some real work has happened (seen directly, or implied by full
        # coverage not yet reached) and more remains -- the stage itself
        # is in progress, not simply "not started yet".
        return "running"
    return "pending"


def _rollup_one_state_tolerant(known: dict[str, str]) -> str:
    """Same precedence as `_rollup_one_state`, but with no exact
    descendant count to compare against -- the tolerant fallback below
    has no reliable total for an older flow revision's own step count,
    so "complete" here means every path this fallback actually found
    says complete, not that every path there ever was does."""
    values = list(known.values())
    if "failed" in values:
        return "failed"
    if "running" in values:
        return "running"
    if all(value == "complete" for value in values):
        return "complete"
    return "running"


def rollup_stage_states(
    states: dict[str, str], stages: tuple[str, ...] = STAGE_ORDER,
    *, inferred: Optional[set[str]] = None, run_directory: Optional[Path] = None,
    evidence: Optional["_RunEvidence"] = None,
) -> dict[str, str]:
    """Fill in a state for every name in `stages` from the real,
    canonical-path-keyed detail `genus_run_status` reads out of
    flow.status.

    flow.status disambiguates a step name several stages share (like
    block_start or init_genus) by which stage actually ran it --
    `stage_canonical_paths` computes exactly that stage's own set of
    real dotted paths (block.synthesis.syn_generic.block_start, not the
    bare "block_start" every other synthesis stage also happens to
    list), so a stage's rollup only ever counts its *own* steps, never
    an unrelated stage's run of a same-named one.

    A stage with no state at all for any of its *current* canonical
    paths falls back to a tolerant match: any path in `states` that
    still names the stage as one of its own dot-separated components,
    wherever it falls -- confirmed real need, not a hypothetical: a run
    with no `wolf.resolved.yaml` (pre-dates the Python backend, so an
    older flow Tcl revision) whose `flow.status` has hundreds of real
    per-step states, none matching today's bundled membership tree
    exactly, every one of them silently dropped before this existed.
    `inferred`, when given, gets the name of every stage resolved this
    tolerant way added to it -- the caller's signal to mark that
    stage's status as inferred rather than exact, e.g. in a digest. A
    stage matched by neither path is simply left absent -- `wolf
    status`'s own existing fallback ("pending") already handles that.

    Returns a new dict with every original canonical-path-keyed entry
    preserved alongside the stage-level rollup, for a future renderer
    that wants the full detail, not just the one load_status reads
    today.

    A final pass marks a stage "skipped" instead of leaving it absent
    (-> "pending") when it has no evidence at all that it ever ran but
    a LATER stage in `stages` does -- most plausibly a stage Flowtool
    itself never invoked because a feature flag disabled it (see the
    handoff this was built for: `postroute_signoff_opt`, off by
    default). This is a heuristic, not real Tcl feature-flag
    introspection -- no Python-visible registry of which steps are
    feature-gated or by what flag exists (gating is opaque per-step
    `get_flow_config -quiet` conditionals) -- so it cannot tell
    "skipped by a feature flag" from "skipped for any other reason",
    and never fires for a stage nobody has reached yet, which still
    correctly stays "pending".

    `run_directory`, when given, prefers that run's own frozen flow
    snapshot for a stage's canonical paths over the bundled tree, even
    for a stage whose name collides with one of STAGE_ORDER's own --
    see `_canonical_paths_for_stage`'s own docstring for the real bug
    this closes.
    """
    rolled = dict(states)
    run_prefixes, run_membership = _run_stage_canonical_path_prefixes(run_directory)
    if evidence is None and run_directory is not None and run_prefixes:
        evidence = _run_evidence(run_directory)
    specs = {spec.name: spec for spec in evidence.specs} if evidence is not None else {}
    followed = _stages_followed_by_evidence(evidence) if evidence is not None else set()
    # Stages whose rollup says "running" only because some planned leaf
    # never reported anything (nothing is running or failed).
    unaccounted: set[str] = set()
    for stage in stages:
        if stage in rolled:
            continue
        if evidence is not None and stage in specs:
            spec = specs[stage]
            leaves, extra = _stage_effective_leaves(evidence, spec, include_queued=stage not in followed)
            known = {path: states[path] for path in leaves if path in states}
            for path, state in _known_states(evidence, leaves, extra).items():
                known.setdefault(path, state)
            parent_flow = spec.path.rsplit(".", 2)[-2] if spec.path.count(".") >= 1 else None
            if not known and (
                not leaves or (parent_flow, stage) in evidence.disabled or (None, stage) in evidence.disabled
            ):
                # Left out by the run's own feature conditions.
                rolled[stage] = "skipped"
                continue
            if known:
                rolled[stage] = _rollup_one_state(known, len(leaves))
                if rolled[stage] == "running" and not {"running", "failed"} & set(known.values()):
                    unaccounted.add(stage)
                continue
            under = {
                path: state
                for path, state in {
                    **{key: event[0] for key, event in evidence.events.items()}, **states,
                }.items()
                if path.startswith(f"{spec.path}.")
            }
            if under:
                # Records under the stage, but none for its own planned
                # steps: Flowtool's own pre-steps of a session (loading
                # the starting database: activate_views, init_mcpu, ...)
                # have run. The stage has started; it is complete only
                # once a later stage has started too.
                rolled[stage] = _rollup_one_state_tolerant(under)
                if rolled[stage] == "complete":
                    rolled[stage] = "running"
                    unaccounted.add(stage)
                if inferred is not None:
                    inferred.add(stage)
                continue
        else:
            canonical_paths = _canonical_paths_for_stage(stage, run_prefixes, run_membership)
            known = {path: states[path] for path in canonical_paths if path in states}
            if known:
                rolled[stage] = _rollup_one_state(known, len(canonical_paths))
                continue
        tolerant = {path: value for path, value in states.items() if stage in path.split(".")}
        if not tolerant:
            continue
        rolled[stage] = _rollup_one_state_tolerant(tolerant)
        if inferred is not None:
            inferred.add(stage)
    has_later_evidence = False
    for stage in reversed(stages):
        state = rolled.get(stage)
        if stage in unaccounted and has_later_evidence:
            # Every step that reported has finished, a later stage has
            # started, and nothing is running: the steps that never
            # reported were left out (a Tcl `get_feature` condition WOLF
            # does not evaluate), not still to come.
            rolled[stage] = "complete"
        elif has_later_evidence and state in (None, "pending"):
            rolled[stage] = "skipped"
        if rolled.get(stage) in ("complete", "running", "failed", "stalled"):
            has_later_evidence = True
    return rolled


def stage_step_detail(
    run_directory: Path, stage: str, membership: Optional[dict[str, tuple[str, ...]]] = None,
) -> tuple[tuple[str, str, Optional[float]], ...]:
    """One level of real detail under `stage` -- its own direct
    create_flow members, in execution order, each paired with its
    current state and (when known) how long it's been running -- for
    `wolf status --watch`'s expanded live view of whichever stage is
    currently running.

    A member that's itself a leaf create_flow_step reports its own
    canonical path's state directly; a member that's a nested sub-flow
    (e.g. report_synth inside syn_generic) reports the same rollup
    `rollup_stage_states` itself uses -- "complete" only once every one
    of *its* own real leaf descendants is accounted for, "failed" if
    any is, otherwise "running" once anything has started. Returns ()
    for an unrecognized stage name or a run with no flow.status yet.

    genus_run_step_events' own live data (see its own docstring for why
    it exists -- Flowtool's own flow.status isn't promptly updated per
    step during an interactive `run_flow`) always wins over
    flow.status's own canonical-path state for a leaf it has an entry
    for, matched by exact canonical path first (unambiguous even for a
    step name reused more than once within the same stage, like
    init_genus as both a direct member and one of report_synth's own
    nested leaf steps) and the bare step name only as a fallback for an
    older-format wolf.step-status line with no path recorded.
    genus_run_status's own states already carry this same overlay for
    paths within the active invocation's own stage range.

    The elapsed seconds (third tuple element) is a direct leaf
    member's own real duration -- how long it actually took once it
    finished, or how long it's been running so far -- from
    genus_run_step_elapsed, falling back to genus_run_status_elapsed
    (the same real `starting`/terminal timestamp pairs, from
    flow.status instead, for a step that finished before this run's
    wolf.step-status existed). None when neither source has a
    `starting` record for it; a nested sub-flow's own aggregate row
    never gets one either, since there is no single real "start" for
    an aggregate."""
    run_directory = Path(run_directory)
    evidence = _run_evidence(run_directory)
    spec = None
    if evidence is not None:
        spec = next((candidate for candidate in evidence.specs if candidate.name == stage), None)
    if spec is None:
        return _bundled_stage_step_detail(run_directory, stage, membership)
    if membership is None:
        membership = evidence.membership
    prefix = spec.path
    followed = _stages_followed_by_evidence(evidence)
    include_queued = stage not in followed
    stage_state = rollup_stage_states(
        evidence.states, tuple(candidate.name for candidate in evidence.specs),
        run_directory=run_directory,
    ).get(stage)
    live_elapsed = genus_run_step_elapsed(run_directory)
    flow_status_elapsed = genus_run_status_elapsed(run_directory)
    now = time.time()
    detail: list[tuple[str, str, Optional[float]]] = []
    for member in membership.get(stage, ()):
        if (stage, member) in evidence.disabled or (None, member) in evidence.disabled:
            detail.append((member, "skipped", None))
            continue
        leaves, extra = _effective_leaf_paths(
            prefix, member, membership, evidence.disabled, evidence.observed, evidence.scheduled,
            include_queued=include_queued,
        )
        known = _known_states(evidence, leaves, extra)
        for path in leaves:
            live_event = evidence.events.get(path) or evidence.events.get(path.rsplit(".", 1)[-1])
            if live_event is not None and path not in extra:
                known[path] = live_event[0]
        state = _rollup_one_state(known, len(leaves)) if leaves else "skipped"
        state = _settle_step_state(state, known, stage_state)
        member_elapsed: Optional[float] = None
        member_path = f"{prefix}.{member}"
        if leaves == [member_path]:
            # A direct leaf step. Not `a or b` -- a real 0.0-second
            # duration is falsy.
            member_elapsed = live_elapsed.get(member_path)
            if member_elapsed is None:
                member_elapsed = live_elapsed.get(member)
            if member_elapsed is None:
                member_elapsed = flow_status_elapsed.get(member_path)
        else:
            span = _span(evidence, leaves, extra)
            if span is not None and span[0] is not None:
                end = span[1] if span[1] is not None else (now if state == "running" else None)
                if end is not None:
                    member_elapsed = end - span[0]
        detail.append((member, state, member_elapsed))
    return tuple(detail)


def _settle_step_state(state: str, known: Mapping[str, str], stage_state: Optional[str]) -> str:
    """No step stays "running" inside a stage that has ended. In a
    complete stage, a step whose reported leaves all finished is
    complete (its unreported leaves were left out of this run); one with
    a leaf still marked running, or any step in a failed stage, is
    "unknown" -- its last record never got an end."""
    if state != "running" or stage_state not in ("complete", "failed"):
        return state
    if stage_state == "complete" and known and all(value == "complete" for value in known.values()):
        return "complete"
    return "unknown"


def _bundled_stage_step_detail(
    run_directory: Path, stage: str, membership: Optional[dict[str, tuple[str, ...]]],
) -> tuple[tuple[str, str, Optional[float]], ...]:
    """stage_step_detail for a run with no frozen flow snapshot: WOLF's
    bundled flow tree, as before."""
    if stage not in STAGE_ORDER:
        return ()
    prefix = f"block.{_STAGE_TOPLEVEL_FLOW[stage]}.{stage}"
    if membership is None:
        membership = flow_membership()
    _, states = genus_run_status(run_directory)
    events = genus_run_step_events(run_directory)
    live_elapsed = genus_run_step_elapsed(run_directory)
    flow_status_elapsed = genus_run_status_elapsed(run_directory)
    detail: list[tuple[str, str, Optional[float]]] = []
    for member in membership.get(stage, ()):
        leaf_paths: list[str] = []
        _expand_canonical_paths(prefix, member, membership, leaf_paths)
        known = {path: states[path] for path in leaf_paths if path in states}
        member_elapsed: Optional[float] = None
        for path in leaf_paths:
            bare_name = path.rsplit(".", 1)[-1]
            live_event = events.get(path) or events.get(bare_name)
            if live_event is not None:
                known[path] = live_event[0]
            if bare_name == member:
                member_elapsed = live_elapsed.get(path)
                if member_elapsed is None:
                    member_elapsed = live_elapsed.get(bare_name)
                if member_elapsed is None:
                    member_elapsed = flow_status_elapsed.get(path)
        detail.append((member, _rollup_one_state(known, len(leaf_paths)), member_elapsed))
    return tuple(detail)


def stage_scheduled_flows(run_directory: Path, stage: str) -> list[dict[str, Any]]:
    """The flows `stage` started with `schedule_flow` (its report flow,
    say), in start order: `{"flow", "path", "state", "started",
    "ended"}`. `state` is "queued", "running", "complete" or "failed"
    (see genus_run_scheduled_flows); `started`/`ended` are the unix
    times of the scheduled flow's own first and last recorded step
    (`ended` None until it finishes)."""
    evidence = _run_evidence(Path(run_directory))
    if evidence is None:
        return []
    spec = next((candidate for candidate in evidence.specs if candidate.name == stage), None)
    if spec is None:
        return []
    flows: list[dict[str, Any]] = []
    for path, info in evidence.scheduled.items():
        if not path.startswith(f"{spec.path}."):
            continue
        children = [candidate for candidate in evidence.observed if candidate.startswith(f"{path}.")]
        extra = {path: "running"} if info.get("state") in ("running", "queued") else {}
        span = _span(evidence, children, extra)
        flows.append({
            "flow": info.get("flow"), "path": path, "state": info.get("state"),
            "started": span[0] if span else None, "ended": span[1] if span else None,
        })
    return sorted(flows, key=lambda entry: (entry["started"] is None, entry["started"] or 0))


def stage_path_prefix(run_directory: Path, stage: str) -> Optional[str]:
    """This run's own real canonical path prefix for `stage` (e.g.
    "flow_current.implementation.prects") -- the same prefix
    stage_step_detail/stage_step_timestamps resolve internally, for a
    caller (`wolf.snapshot`) that needs to spell out a direct member's
    own full dotted path itself. `None` for an unrecognized stage name
    or a run with no frozen flow snapshot and no bundled-flow match."""
    run_directory = Path(run_directory)
    structure = _run_flow_structure(run_directory)
    if structure is not None:
        flow_root, top_flow, run_membership, run_flags = structure
        spec = next(
            (
                s for s in derive_stage_order(flow_root, top_flow, run_membership, run_flags)
                if s.name == stage
            ),
            None,
        )
        if spec is not None:
            return spec.path
    if stage in STAGE_ORDER:
        return f"block.{_STAGE_TOPLEVEL_FLOW[stage]}.{stage}"
    return None


def stage_step_timestamps(
    run_directory: Path, stage: str, membership: Optional[dict[str, tuple[str, ...]]] = None,
) -> dict[str, tuple[Optional[float], Optional[float]]]:
    """Real (started, ended) unix timestamps for `stage`'s own direct
    members, keyed by member name -- the same one level of detail
    stage_step_detail reports state/elapsed for, but exposing the raw
    timestamps `wolf.snapshot`'s own `stages[].steps[]` needs instead
    of a derived duration. A member missing from the result had no
    `starting` record from either source; a nested sub-flow member's
    own `ended` is `None` until every one of its own leaf descendants
    that has started has also finished (the same rollup
    stage_step_detail's own state column uses, applied to time
    instead)."""
    run_directory = Path(run_directory)
    evidence = _run_evidence(run_directory)
    spec = None
    if evidence is not None:
        spec = next((candidate for candidate in evidence.specs if candidate.name == stage), None)
    if spec is not None:
        prefix = spec.path
        if membership is None:
            membership = evidence.membership
        followed = _stages_followed_by_evidence(evidence)
        result: dict[str, tuple[Optional[float], Optional[float]]] = {}
        for member in membership.get(stage, ()):
            if (stage, member) in evidence.disabled or (None, member) in evidence.disabled:
                continue
            leaves, extra = _effective_leaf_paths(
                prefix, member, membership, evidence.disabled, evidence.observed, evidence.scheduled,
                include_queued=stage not in followed,
            )
            span = _span(evidence, leaves, extra)
            if span is not None:
                result[member] = span
        return result
    if stage not in STAGE_ORDER:
        return {}
    prefix = f"block.{_STAGE_TOPLEVEL_FLOW[stage]}.{stage}"
    if membership is None:
        membership = flow_membership()
    step_times = genus_run_step_timestamps(run_directory)
    status_times = genus_run_status_timestamps(run_directory)

    def _lookup(path: str) -> Optional[tuple[float, Optional[float]]]:
        pair = step_times.get(path) or status_times.get(path)
        if pair is not None:
            return pair
        bare = path.rsplit(".", 1)[-1]
        return step_times.get(bare) or status_times.get(bare)

    result = {}
    for member in membership.get(stage, ()):
        leaf_paths: list[str] = []
        _expand_canonical_paths(prefix, member, membership, leaf_paths)
        starts: list[float] = []
        ends: list[float] = []
        any_started = False
        any_unfinished = False
        for path in leaf_paths:
            pair = _lookup(path)
            if pair is None:
                continue
            any_started = True
            start, end = pair
            starts.append(start)
            if end is None:
                any_unfinished = True
            else:
                ends.append(end)
        if any_started:
            result[member] = (
                min(starts) if starts else None,
                max(ends) if ends and not any_unfinished else None,
            )
    return result


def _effective_genus_defines(context: ResolvedContext) -> tuple[str, ...]:
    """Return stable, de-duplicated package plus Genus policy defines."""
    effective: list[str] = []
    seen: set[str] = set()
    for define in (*context.defines, *GENUS_REQUIRED_DEFINES):
        value = str(define)
        if value not in seen:
            effective.append(value)
            seen.add(value)
    return tuple(effective)


def prepare_genus_inputs(
    context: ResolvedContext, destination: Path, *,
    interactive: bool = False, from_stage: Optional[str] = None, to_stage: Optional[str] = None,
) -> GenusInputs:
    """Write deterministic Flowtool/Genus inputs and a provenance manifest.

    Two distinct kinds of file live under `destination`:

    - the flow *scripts* (presentation.tcl, common_flows.tcl,
      common_steps.tcl, synthesis.tcl, floorplanning.tcl, cts.tcl, route.tcl,
      postroute.tcl) -- the real, version-controlled step definitions that
      decide what each stage does. These land in a deduplicated, numbered
      scripts.<N> snapshot (with a scripts.latest symlink), mirroring the
      legacy Bash runner's own PROCESS_SCRIPTS snapshot mechanism, so
      history of exactly which flow logic a run used is preserved and
      unchanged runs don't re-snapshot;
    - the resolved *values* this run supplies to them (sources.tcl,
      technology.tcl, overrides.tcl, constraints.sdc, flow-config.tcl, and
      the flow.yaml Flowtool project descriptor -- WOLF's own bundled
      flow.template.yaml by default, or an institution-/project-supplied
      override, rendered with those values) -- written directly, fresh
      every call, same as before.
    """
    if not context.sources:
        raise ValueError("Cadence Genus preparation requires ordered resolved sources")
    if not context.design_top:
        raise ValueError("Cadence Genus preparation requires design.top")
    derived_stages, _stage_start, _stage_end = _resolve_stage_indices(context, from_stage, to_stage)
    # Kept named synthesis_stages for provenance/manifest compatibility --
    # a frozen wolf.resolved.yaml key -- even though a range reaching into
    # IMPLEMENTATION_STAGES (or a project flow's own extra stages) now
    # legitimately lands non-synthesis stage names in here too. Sliced
    # by position (not by re-searching for the bare name), so a stage
    # name used more than once in this flow still slices the exact
    # occurrence the caller's own -from/-to selected.
    synthesis_stages = tuple(
        stage.name for stage in derived_stages[_stage_start:_stage_end + 1]
    )
    resolved_from_stage = derived_stages[_stage_start].name
    resolved_to_stage = derived_stages[_stage_end].name
    genus_vhdl_standard = _normalize_vhdl_standard(context.vhdl_standard)
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    reports_directory = destination / "reports"
    outputs_directory = destination / "outputs"
    reports_directory.mkdir(exist_ok=True)
    outputs_directory.mkdir(exist_ok=True)
    source_script = destination / "sources.tcl"
    flow_root = _flow_root(context)
    setup_template, flow_template = _flowtool_templates(context, flow_root)
    # Every resolved, run-specific value the bundled flow's own step
    # bodies read comes from setup.yaml via get_flow_config -- a single
    # access pattern, not two parallel ones. mmmc.tcl/technology.tcl are
    # still their own separate generated Tcl scripts (real
    # create_library_set/set_db library commands, not plain data), but
    # which one (if either) to source is itself a get_flow_config lookup
    # (technology_script/mmmc_script, see run_paths below) like
    # everything else.
    has_corners = bool(context.technology and context.technology.timing_corners)
    technology_script = (
        destination / "technology.tcl" if (context.technology and not has_corners) else None
    )
    mmmc_script = destination / "mmmc.tcl" if has_corners else None
    design_setup = _design_setup(context)
    genus_overrides = _genus_set_db_overrides(design_setup)
    overrides_script = destination / "overrides.tcl" if genus_overrides else None
    # Only ever consumed as validation now (max two tieoff cells, numeric
    # target types, a view name actually declared by the technology, ...)
    # -- their real values reach Tcl through setup.yaml's own merged
    # design-setup content (_design_setup, see _render_setup_yaml), not a
    # separately-formatted flow-config.tcl rendering of them.
    _active_views_overrides(design_setup, context.technology)
    _cts_overrides(design_setup)
    _tieoff_overrides(design_setup)
    _filler_overrides(design_setup)
    _route_design_overrides(design_setup)
    _export_overrides(design_setup)
    _clock_routing_overrides(design_setup)
    flow_config_script = destination / "flow-config.tcl"
    manifest = destination / "genus-inputs.yaml"
    constraints = destination / "constraints.sdc"
    package_defines = tuple(str(value) for value in context.defines)
    backend_defines = tuple(GENUS_REQUIRED_DEFINES)
    effective_defines = _effective_genus_defines(context)

    if technology_script is not None:
        libraries = " ".join(_tcl_quote(str(path)) for path in context.technology.timing_libraries)
        technology_script.write_text(
            "# Generated by WOLF; package-resolved Genus technology inputs.\n"
            f"set_db library [list {libraries}]\n",
            encoding="utf-8",
        )

    if mmmc_script is not None:
        mmmc_lines = []
        for corner in context.technology.timing_corners:
            name = _tcl_quote(corner.name)
            libraries = _tcl_list(tuple(str(path) for path in corner.libraries))
            mmmc_lines.append(f"create_library_set -name {name} -timing {libraries}")
            mmmc_lines.append(
                f"create_timing_condition -name {name} -library_sets {_tcl_list((corner.name,))}"
            )
            if corner.qrc_tech_file is not None:
                qrc = _tcl_quote(str(corner.qrc_tech_file))
                mmmc_lines.append(f"create_rc_corner -name {name} -qrc_tech_file {qrc}")
                mmmc_lines.append(
                    f"create_delay_corner -name {name} -timing_condition {name} -rc_corner {name}"
                )
            else:
                mmmc_lines.append(f"create_delay_corner -name {name} -timing_condition {name}")
            mmmc_lines.append(
                f"create_constraint_mode -name {name} -sdc_files {_tcl_list((str(constraints),))}"
            )
            mmmc_lines.append(
                f"create_analysis_view -name {name} -constraint_mode {name} -delay_corner {name}"
            )
        all_names = _tcl_list(tuple(corner.name for corner in context.technology.timing_corners))
        mmmc_lines.append(f"set_analysis_view -setup {all_names} -hold {all_names}")
        mmmc_script.write_text(
            "# Generated by WOLF; package-resolved multi-corner Genus MMMC inputs.\n"
            "#\n"
            "# Every declared corner is active for both setup and hold checks --\n"
            "# WOLF does not infer which corner is electrically slow/fast from its\n"
            "# name or voltage, so this is the conservative default: timing is\n"
            "# evaluated against every declared corner for both checks.\n"
            + "\n".join(mmmc_lines) + "\n",
            encoding="utf-8",
        )

    if overrides_script is not None:
        overrides_script.write_text(
            "# Generated by WOLF; explicit backend.cadence-flowtool.genus.set_db overrides.\n"
            + "".join(f"set_db {key} {_tcl_scalar(value)}\n" for key, value in genus_overrides),
            encoding="utf-8",
        )

    if context.floorplan_def and not (context.technology and (
        context.technology.technology_lefs or context.technology.cell_lefs
    )):
        raise ValueError(
            "constraints.floorplan_def requires the technology package to declare "
            "physical.technology_lefs or physical.cell_lefs"
        )

    lines = [
        "# Generated by WOLF; source order is part of the resolved context.",
        f"set_db hdl_vhdl_read_version {genus_vhdl_standard}",
    ]
    if context.include_directories:
        include_values = " ".join(_tcl_quote(str(path)) for path in context.include_directories)
        lines.append(f"set_db hdl_search_path {{{include_values}}}")
    if effective_defines:
        defines = " ".join(_tcl_quote(value) for value in effective_defines)
        lines.append(f"set_db hdl_verilog_define {{{defines}}}")
    for source in context.sources:
        language = "-vhdl" if source.language == "vhdl" else "-sv"
        lines.append(f"read_hdl {language} -library {source.library} {_tcl_quote(str(source.path))}")
    source_script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    constraint_lines = [
        f"create_clock -name {clock.name} -period {_period_ns(clock.period_ps)} [get_ports {clock.port}]"
        for clock in context.clocks
    ]
    # Extra SDC content is appended after the generated clocks, verbatim and
    # unparsed -- WOLF stays ignorant of what timing exceptions mean, the
    # same boundary as the env/inject passthroughs.
    for extra_file in context.constraint_files:
        if not extra_file.is_file():
            raise ValueError(f"constraints.files entry does not exist: {extra_file}")
        constraint_lines.append(f"# From {extra_file}")
        constraint_lines.append(extra_file.read_text(encoding="utf-8").rstrip("\n"))
    if context.constraint_lines:
        constraint_lines.append("# Inline constraints.lines")
        constraint_lines.extend(context.constraint_lines)
    constraints.write_text(
        "\n".join(constraint_lines) + ("\n" if constraint_lines else ""), encoding="utf-8"
    )

    effective_threads = _effective_genus_threads(context)
    dont_use_cells = context.technology.dont_use_cells if context.technology else ()
    handoff_directory = destination / "handoff"
    # Validation only (a real path/non-empty-string list, pre/post are the
    # only phases, ...) -- see the _active_views_overrides/_cts_overrides/
    # etc. comment above for why the actual values aren't used here.
    _postsyn_netlists(design_setup)
    _inject_snippets(design_setup)

    # The flow *scripts* -- the real step definitions -- get a deduplicated,
    # numbered snapshot. Their dedup digest covers only these files, so
    # unrelated per-run values never force a new snapshot.
    scripts_directory = _snapshot_scripts(destination, {
        name: (flow_root / name).read_text(encoding="utf-8")
        for name in (
            "presentation.tcl", "common_flows.tcl", "common_steps.tcl", "synthesis.tcl",
            "floorplanning.tcl", "cts.tcl", "route.tcl", "postroute.tcl",
        )
    })

    # flow-config.tcl is the *last* file Flowtool sources during setup
    # (flow.template.yaml's user_flow_steps, after every create_flow/
    # create_flow_step above has already registered) -- the natural place
    # for something to run automatically once setup finishes and before
    # control passes to the user (interactive or not), with no need for
    # a separate -inject_tcl flag. The identity banner means a log (or a
    # user's own eyes, comparing two runs) can tell not just "the bundled
    # flow ran" but exactly which content each step actually had.
    #
    # Deliberately NOT also calling the real report_flow command here:
    # confirmed against a real run that invoking it this early, while
    # Flowtool is still sourcing user_flow_steps, throws its own internal
    # Tcl error ("expected boolean value but got \"\"") -- some Flowtool
    # db attribute report_flow depends on apparently isn't initialized
    # yet at this point in setup. report_flow itself is a native
    # Flowtool command outside WOLF's control (see AGENTS.md: don't
    # reimplement or guess at backend internals), so the fix is to not
    # call it automatically from here at all; the identity banner alone
    # (no report_flow dependency) is safe, and a user who wants
    # report_flow's own output can still type it by hand once control
    # reaches the prompt.
    step_digests = flow_step_digests()
    setup_report_tail = (
        "\nputs [wolf_sep]\n"
        f'wolf_step "Bundled flow identity -- sha256:{bundled_flow_digest()}"\n'
        + "".join(
            f'wolf_info "  {name}: sha256:{digest}"\n'
            for name, digest in sorted(step_digests.items())
        )
        + "puts [wolf_sep]\n"
    )
    # Truncated fresh on every invocation (not just the first) -- a
    # step name several stages share (like block_start) is otherwise
    # ambiguous in wolf.step-status across invocations the way a
    # canonical dotted path in Flowtool's own flow.status is not; a
    # fresh, empty file per invocation means the only entries present
    # ever belong to whichever stage *this* invocation is actually
    # running. See presentation.tcl's own create_flow_step wrapper for
    # why this file exists at all: Flowtool's own flow.status/
    # flow.metrics are confirmed NOT promptly updated per step when a
    # step runs as part of a manually-typed `run_flow` at an
    # interactive prompt.
    (destination / "wolf.step-status").write_text("", encoding="utf-8")
    # Every resolved, run-specific value the bundled flow's own step
    # bodies read comes from setup.yaml via get_flow_config now (see
    # _render_setup_yaml/_catalog_document/_design_setup) -- flow-config.tcl
    # itself carries nothing but this run's bundled-flow identity banner,
    # printed once Flowtool setup finishes (see the comment above for why
    # it lives here and not a real report_flow call).
    flow_config_script.write_text(setup_report_tail.lstrip("\n"), encoding="utf-8")

    # Render the Flowtool project descriptor(s). WOLF's own bundled
    # flow_template only ever uses WOLF_SCRIPTS_DIR/WOLF_FLOW_CONFIG_SCRIPT
    # below; an institution- or project-supplied override may reference any
    # of the others, exactly as it already does for the legacy Bash runner.
    placeholders = {
        "WOLF_DESIGN_NAME": context.design_name,
        "WOLF_DESIGN_TOP": context.design_top,
        "WOLF_SCRIPTS_DIR": str(scripts_directory),
        "WOLF_FLOW_CONFIG_SCRIPT": str(flow_config_script),
        "WOLF_WORKSPACE_DIR": str(context.workspace_root),
        "WOLF_RUN_DIRECTORY": str(destination),
        # destination's own name, not context.run_tag -- the run
        # directory is always named after the real allocated run tag
        # (<design>.<N> for a Genus run; see allocate_genus_run),
        # matching the -run_tag flag run_genus itself passes to Flowtool.
        "WOLF_RUN_TAG": destination.name,
        "WOLF_REPORTS_DIR": str(reports_directory),
        "WOLF_OUTPUTS_DIR": str(outputs_directory),
        # Always present (not only when a setup.yaml is actually
        # rendered below): flow.template.yaml's own design_yaml attribute
        # references this unconditionally, since that is what tells
        # Flowtool's get_flow_config which file to read at all -- a flow
        # package with no setup.yaml gets an intentionally empty, valid
        # attribute instead of a dangling unresolved ${TOKEN}.
        "WOLF_SETUP_YAML": "",
    }
    flow_yaml = destination / f"flow.{context.design_name}.yaml"
    if setup_template is not None:
        setup_yaml = destination / f"setup.{context.design_name}.yaml"
        tokens = _setup_yaml_tokens(context, destination, scripts_directory, constraints)
        run_paths = {
            "run_directory": str(destination),
            "reports_dir": str(reports_directory),
            "outputs_dir": str(outputs_directory),
            "handoff_dir": str(handoff_directory),
            "sources_script": str(source_script),
            "constraints_file": str(constraints),
        }
        if technology_script is not None:
            run_paths["technology_script"] = str(technology_script)
        if mmmc_script is not None:
            run_paths["mmmc_script"] = str(mmmc_script)
        if overrides_script is not None:
            run_paths["overrides_script"] = str(overrides_script)
        setup_yaml.write_text(
            _render_setup_yaml(setup_template, context, tokens, run_paths), encoding="utf-8",
        )
        (destination / "wolf.setup-origins.yaml").write_text(
            yaml.safe_dump({
                "schema": "wolf.setup-origins/v1",
                "setup_yaml": setup_yaml.name,
                "keys": _setup_yaml_origins(setup_template, context, tokens, run_paths),
            }, sort_keys=True),
            encoding="utf-8",
        )
        placeholders = {**placeholders, "WOLF_SETUP_YAML": str(setup_yaml)}
    else:
        setup_yaml = None
    flow_yaml.write_text(_render_template(flow_template, placeholders), encoding="utf-8")

    # None for an implementation-only range -- floorplan/prects/cts/
    # postcts/route/postroute don't write_hdl a netlist the way the three
    # Genus synthesis stages do.
    netlist_relative: str | None = None
    if synthesis_stages and synthesis_stages[-1] in _SYNTHESIS_STAGE_NETLIST_SUFFIX:
        suffix = _SYNTHESIS_STAGE_NETLIST_SUFFIX[synthesis_stages[-1]]
        netlist_relative = f"outputs/{context.design_name}.{suffix}.v"

    records = [
        {
            "path": str(source.path), "order": source.order, "language": source.language,
            "library": source.library, "role": source.role,
            **({"sha256": source.checksum} if source.checksum else {}),
        }
        for source in context.sources
    ]
    data: Mapping[str, Any] = {
        "schema": "wolf.cadence-genus-inputs/v1",
        "design": {"name": context.design_name, "top": context.design_top},
        "vhdl_standard": context.vhdl_standard or "93",
        "sources": records,
        "include_directories": [str(path) for path in context.include_directories],
        # ``defines`` is the exact emitted set for compatibility and quick
        # inspection.  The detailed sets preserve package/backend provenance.
        "defines": list(effective_defines),
        "define_sets": {
            "package_requested": list(package_defines),
            "backend_required": list(backend_defines),
            "effective": list(effective_defines),
        },
        "constraints": {
            "clocks": [
                {"name": clock.name, "port": clock.port, "period_ps": clock.period_ps}
                for clock in context.clocks
            ],
            "files": [str(path) for path in context.constraint_files],
            "lines": list(context.constraint_lines),
        },
        "outputs": {
            "reports": str(reports_directory),
            "netlist": str(destination / netlist_relative) if netlist_relative else None,
            "constraints": str(constraints),
        },
        "flow": context.flow_name or FLOW_GENUS_SYN_OPT,
        "flow_root": str(flow_root),
        "scripts_directory": str(scripts_directory),
        "setup_yaml": str(setup_yaml) if setup_yaml else None,
        "flow_yaml": str(flow_yaml),
        "from_stage": resolved_from_stage,
        "to_stage": resolved_to_stage,
        "synthesis_stages": list(synthesis_stages),
        "dont_use_cells": list(dont_use_cells),
        "floorplan_def": str(context.floorplan_def) if context.floorplan_def else None,
        "technology": ({
            "package": context.technology.package,
            "revision": context.technology.revision,
            "name": context.technology.name,
            "track": context.technology.track,
            "vth": context.technology.vth,
            "selected_tracks": list(context.technology.selected_tracks),
            "selected_vths": list(context.technology.selected_vths),
            "metal_stack": context.technology.metal_stack,
            "timing_corner": context.technology.timing_corner,
            "timing_libraries": [str(path) for path in context.technology.timing_libraries],
            "timing_corners": [
                {
                    "name": corner.name,
                    "libraries": [str(path) for path in corner.libraries],
                    "qrc_tech_file": str(corner.qrc_tech_file) if corner.qrc_tech_file else None,
                    "format": corner.format,
                }
                for corner in context.technology.timing_corners
            ],
            "technology_lefs": [str(path) for path in context.technology.technology_lefs],
            "cell_lefs": [str(path) for path in context.technology.cell_lefs],
            "rc_files": [str(path) for path in context.technology.rc_files],
            "gds_files": [str(path) for path in context.technology.gds_files],
            "verilog_models": [str(path) for path in context.technology.verilog_models],
            "spice_models": [str(path) for path in context.technology.spice_models],
            "qrc_techfiles": [str(path) for path in context.technology.qrc_techfiles],
            "generic": dict(context.technology.generic),
            "checksums": dict(context.technology.checksums),
        } if context.technology else None),
        "packages": [
            {"id": identifier, "revision": revision}
            for identifier, revision in sorted(context.package_revisions.items())
        ],
        "genus_overrides": {key: value for key, value in genus_overrides},
        "max_cpus_per_server": effective_threads,
        "source_checksum": _digest([source.path for source in context.sources]),
    }
    manifest.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return GenusInputs(
        destination, scripts_directory, technology_script, mmmc_script, overrides_script,
        source_script, flow_config_script, flow_root, setup_yaml, flow_yaml, manifest,
    )


def validate_genus_or_raise(context: ResolvedContext, *, physical: bool = False) -> str:
    checks = validate_genus(context, physical=physical)
    failures = [f"{item.name}: {item.detail}" for item in checks if not item.available]
    if failures:
        raise ValueError("Cadence Genus validation failed: " + "; ".join(failures))
    return next(item.detail for item in checks if item.name == "flowtool")


# Continuing the same run with a later -from/-to is the whole point of
# not passing --clean -- these are exactly the fields that trivially
# differ just from picking a different stage range or re-invoking, not
# from the run actually being a different one.
#
# scripts_directory is volatile too, deliberately: it names a
# deduplicated scripts.<N> snapshot of the bundled flow Tcl
# (_snapshot_scripts), and really does get a new number the moment that
# Tcl's own content changes -- which legitimately happens mid-run during
# active flow development (fixing a real bug in synthesis.tcl/
# common_flows.tcl and continuing the same physical-design run with the
# fix, not starting over). Flowtool checkpoint resume is Genus/Innovus
# session state, independent of which exact snapshot loaded it, so this
# was never really part of a run's *physical* identity the way
# design/technology are. The real safety net already exists and stays
# non-negotiable: flow_step_digests/bundled_flow_digest print
# automatically (flow-config.tcl's own tail, and again on every `wolf
# run` exit) specifically so a content difference between two
# invocations of the same run is always visible, even though it no
# longer blocks continuing.
#
# "generated" (directory + every generated_files path) is volatile for
# the same reason as scripts_directory above -- flowtool_scripts_directory
# inside it references that same snapshot number, and the rest
# (genus_sources, genus_constraints, ...) are freshly (re)written every
# single invocation by design (see prepare_genus_inputs's own docstring:
# "written directly, fresh every call"), never part of what makes this
# run this run.
#
# setup_yaml specifically: confirmed real, a run allocated while
# _data/flows/cadence-genus/setup.template.yaml was missing from the install (a
# packaging bug, now fixed -- see pyproject.toml's data-files entry)
# froze setup_yaml as null, since prepare_genus_inputs had no template to
# render a setup.yaml from at all. Continuing that same run after
# reinstalling correctly produces a real setup_yaml path -- a WOLF-side
# fix becoming effective mid-run, not a design identity change, so it
# must not block continuing, the same reasoning as
# technology.cell_lefs/technology.rc_files below.
_RUN_MANIFEST_VOLATILE_KEYS = (
    "from_stage", "to_stage", "synthesis_stages", "outputs", "execution",
    "scripts_directory", "generated", "setup_yaml",
)

# technology.cell_lefs/technology.rc_files specifically (not all of
# "technology" -- a genuine mid-run PDK package/revision/track/vth swap
# must still raise): confirmed real, a tracked technology package's
# cell_lefs/rc_files were always hardcoded empty before a WOLF bug fix,
# regardless of what the package manifest actually declared, so an
# already-allocated run from before that fix landed would otherwise be
# stuck forever, unable to continue into floorplan with the very fix
# meant to unblock it.
_RUN_MANIFEST_VOLATILE_PATHS = ("technology.cell_lefs", "technology.rc_files")

_RUN_MANIFEST_DRIFT_LOG = "wolf.resolved.drift.yaml"


def _force_freeze_run_manifest(
    source: Path, run_directory: Path, *,
    generated_directory: Path, generated_files: Mapping[str, str],
) -> Path:
    """`run_genus`'s `force=True` path: a real mismatch
    `_RUN_MANIFEST_VOLATILE_KEYS`/`_RUN_MANIFEST_VOLATILE_PATHS` doesn't
    already tolerate, overridden on purpose. Records exactly which
    top-level keys disagreed (and their old/new values) as one more
    entry appended to this run's own `wolf.resolved.drift.yaml` -- an
    append-only audit trail, not a silent overwrite -- before replacing
    `wolf.resolved.yaml` outright (every key, nothing left volatile).
    """
    from wolf.provenance import RUN_MANIFEST_FILENAME, freeze_run_manifest

    run_directory = run_directory.expanduser().resolve()
    existing_path = run_directory / RUN_MANIFEST_FILENAME
    existing = (
        yaml.safe_load(existing_path.read_text(encoding="utf-8"))
        if existing_path.is_file() else {}
    )
    fresh = yaml.safe_load(source.read_text(encoding="utf-8"))
    changed_keys = sorted(
        key for key in set(existing) | set(fresh) if existing.get(key) != fresh.get(key)
    )
    drift_log = run_directory / _RUN_MANIFEST_DRIFT_LOG
    entries = (
        (yaml.safe_load(drift_log.read_text(encoding="utf-8")) or [])
        if drift_log.is_file() else []
    )
    entries.append({
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "changed_keys": {
            key: {"old": existing.get(key), "new": fresh.get(key)} for key in changed_keys
        },
    })
    drift_log.write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")
    if existing_path.is_file():
        os.chmod(existing_path, 0o644)
        existing_path.unlink()
    return freeze_run_manifest(
        source, run_directory,
        generated_directory=generated_directory, generated_files=generated_files,
    )


def run_genus(
    context: ResolvedContext, *, clean: bool = False, interactive: bool = False,
    from_stage: Optional[str] = None, to_stage: Optional[str] = None, force: bool = False,
) -> tuple[int, Path]:
    """Allocate, prepare, freeze provenance, and execute one Flowtool run --
    for any stage in STAGE_ORDER, Genus (syn_generic/syn_map/syn_opt) or
    Innovus (floorplan/prects/cts/postcts/route/postroute) alike.

    Execution always goes through the real `flowtool` binary, never
    `genus`/`innovus` directly, so the create_flow_step/-write_db
    checkpointing in _data/flows/cadence-genus/common_steps.tcl is meaningful:
    Flowtool's own engine saves each step's checkpoint and, on a later
    -from, loads the nearest preceding one automatically -- WOLF does not
    reimplement that itself, and does not care which tool a given stage
    happens to run under; that distinction lives entirely in the Tcl flow
    definitions, not here.
    A run without -c/--clean reuses the same numbered run directory, so an
    earlier invocation's checkpoints are still there for a later -from --
    this is exactly how `-from syn_opt` (Genus) and a later `-from
    floorplan` (Innovus) share one run directory and one provenance
    record.

    `force` is the explicit escape hatch for a real identity mismatch
    `_RUN_MANIFEST_VOLATILE_KEYS`/`_RUN_MANIFEST_VOLATILE_PATHS` doesn't
    already cover -- intended for a human who has looked at the mismatch
    and judges it safe to continue anyway (not a default-on retry). It
    does not silently discard the disagreement: `_force_freeze_run_manifest`
    overwrites the manifest but first appends an entry to this run's
    `wolf.resolved.drift.yaml`, recording exactly which top-level keys
    differed and their old/new values, so a forced continuation is still
    visible in the run's own provenance record afterward, not just in
    whoever's terminal happened to be open when `--force` was typed.
    """
    resolved_from_stage, resolved_to_stage = _resolve_stage_range(context, from_stage, to_stage)
    flowtool = validate_genus_or_raise(
        context, physical=_requires_physical_views(context, resolved_from_stage, resolved_to_stage),
    )
    from wolf.layout_summary import layout_summary_stages, script_path, wants_stage
    layout_stages = layout_summary_stages(_cadence_flowtool_overrides(context).get("layout_summary"))
    run_directory = allocate_genus_run(context, clean=clean)
    _update_latest_run_link(context, run_directory)
    inputs = prepare_genus_inputs(
        context, run_directory, interactive=interactive,
        from_stage=from_stage, to_stage=to_stage,
    )
    resolved = yaml.safe_load(inputs.manifest.read_text(encoding="utf-8"))
    resolved["schema"] = "wolf.resolved-run/v1"
    # The real, numbered run tag (<design>.<N>, from allocate_genus_run) --
    # not context.run_tag, which only ever defaults to the bare design
    # name and would otherwise collide every run doesn't explicitly pass
    # --runtag.
    run_tag = run_directory.name
    process_directory = str(
        context.workspace_root / context.design_name / f"{context.design_name}.{context.process}"
    )
    # One flowtool invocation per stage, not one spanning the whole
    # range: Flowtool loses -interactive (and would lose any other
    # per-invocation flag) past the first stage of a multi-stage single
    # call. The real legacy runner (_data/bin/backends/cadence-flowtool.sh's
    # _wolf_backend_run_stage, looped by _data/bin/backend.sh) always ran one
    # flowtool process per stage with -from stage -to stage, passing the
    # full original argument set to every one of them; mirror that here
    # rather than the single wide-range call this used to make.
    stages: list[str] = list(resolved["synthesis_stages"]) or [resolved["from_stage"]]
    commands: list[list[str]] = []
    for stage in stages:
        command = [
            flowtool, "-files", str(inputs.flow_yaml), "-run_tag", run_tag,
            "-from", stage, "-to", stage,
            "-directory", process_directory,
            "-log", str(inputs.directory / f"flowtool.{stage}.log"),
        ]
        if interactive:
            command.append("-interactive")
        commands.append(command)
    resolved["execution"] = {
        "executor": "native", "tool": "flowtool", "executable": flowtool,
        "working_directory": str(inputs.directory),
        "commands": commands,
    }
    # wolf status's own backend lookup (wolf/status.py's _manifest) reads
    # this exact shape (backend.name) to decide which Backend.
    # infer_stage_results/extract_metrics/stages to call -- without it,
    # it falls back to "unknown" and silently skips all three.
    resolved["backend"] = {"name": context.backend}
    resolved["environment"] = context.environment_name
    resolved["workspace"] = {
        "root": str(context.workspace_root), "run_directory": str(run_directory),
    }
    if layout_stages is not None:
        # Recorded only when enabled, so a run without it keeps exactly
        # the manifest it always had.
        resolved["execution"]["layout_summary"] = {
            "stages": sorted(layout_stages) or "all after floorplan",
            "script_sha256": _digest([script_path()]),
            "status": "untested",
        }
    resolved_source = inputs.directory / "resolved.yaml"
    resolved_source.write_text(yaml.safe_dump(resolved, sort_keys=False), encoding="utf-8")
    from wolf.provenance import freeze_run_manifest
    generated_files = {
        **({"genus_technology": str(inputs.technology_script)} if inputs.technology_script else {}),
        **({"genus_mmmc": str(inputs.mmmc_script)} if inputs.mmmc_script else {}),
        **({"genus_overrides": str(inputs.overrides_script)} if inputs.overrides_script else {}),
        "genus_sources": str(inputs.source_script),
        "genus_constraints": str(inputs.directory / "constraints.sdc"),
        "genus_flow_config": str(inputs.flow_config_script),
        **({"flowtool_setup_yaml": str(inputs.setup_yaml)} if inputs.setup_yaml else {}),
        "flowtool_flow_yaml": str(inputs.flow_yaml),
        "flowtool_scripts_directory": str(inputs.scripts_directory),
    }
    try:
        freeze_run_manifest(
            resolved_source, run_directory,
            volatile_keys=_RUN_MANIFEST_VOLATILE_KEYS,
            volatile_paths=_RUN_MANIFEST_VOLATILE_PATHS,
            generated_directory=inputs.directory,
            generated_files=generated_files,
        )
    except ValueError:
        if not force:
            raise
        _force_freeze_run_manifest(
            resolved_source, run_directory,
            generated_directory=inputs.directory,
            generated_files=generated_files,
        )
    returncode = 0
    from wolf.process_watch import record_wolf_process, run_recorded_process

    with record_wolf_process(run_directory, f"{stages[0]}..{stages[-1]}" if stages else ""):
        for stage, command in zip(stages, commands):
            returncode = run_recorded_process(
                run_directory, command, role="flowtool", stage=stage, cwd=inputs.directory,
                log=_relative_to(inputs.directory / f"flowtool.{stage}.log", run_directory),
            )
            _update_run_digest(context, run_directory, run_tag)  # stage end
            if returncode != 0:
                break  # Matches the legacy runner: stop the sequence at the first failing stage.
            if layout_stages is not None and wants_stage(layout_stages, stage):
                from wolf import ui
                from wolf.layout_summary import run_layout_summary
                ui.info(
                    f"Layout summary for {stage} (opt-in, untested step): "
                    f"{run_layout_summary(run_directory, stage)}"
                )
    _update_run_digest(context, run_directory, run_tag, ended=True)  # run end
    return returncode, run_directory


def _relative_to(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _update_run_digest(context: ResolvedContext, run_directory: Path, run_tag: str, *, ended: bool = False) -> None:
    """Refresh `wolf.digest.json` after every stage -- best-effort: a
    digest failure must never fail a real Flowtool run, so any
    exception here is swallowed, not raised."""
    try:
        from wolf.digest import build_digest, now_iso, write_digest

        run_number = run_tag.rsplit(".", 1)[-1] if "." in run_tag else run_tag
        existing_started_at = None
        existing_path = run_directory / "wolf.digest.json"
        if existing_path.is_file():
            try:
                existing_started_at = json.loads(existing_path.read_text(encoding="utf-8")).get("started_at")
            except (OSError, ValueError):
                existing_started_at = None
        digest = build_digest(
            context, run_directory, run_number=run_number,
            started_at=existing_started_at or now_iso(),
            ended_at=now_iso() if ended else None,
        )
        write_digest(run_directory, digest)
    except Exception:
        pass
