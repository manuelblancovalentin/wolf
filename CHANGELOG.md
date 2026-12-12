# Changelog

All notable user-visible changes to the installed `wolf` CLI and its bundled
shell/flow files are listed here, newest first.

## 0.2.0a1

First release on PyPI, as `wolf-eda` (import `wolf`, command `wolf`). Alpha: interfaces may still
change. The releases from 0.1.7 to 0.1.14 below were never published; their changes are part of
this release.

### Compatibility

- Python 3.10 to 3.14, Linux. **Python 3.9 is no longer supported.**
- No format identifier changed. Environments written by 0.1.6 are read by this release and the
  reverse (checked by `tools/check_dist.py`); see `docs/compatibility.md`.
- Install with `pipx install "wolf-eda==0.2.0a1"`. An unpinned install ignores pre-releases. The
  `wolf` project on PyPI is an unrelated package.

### Changed behaviour

- `wolf upgrade` no longer downloads or installs anything. It reports whether a newer `wolf-eda`
  exists on PyPI and prints the commands that install that exact version. `--check` and `-y` are
  accepted and ignored.
- `wolf-latest-Linux-x86_64.sh` no longer installs anything: it prints the pipx command and exits
  1. It is removed in the following release.
- The shell integration is printed by the installed command: `eval "$(command wolf shell-init
  bash)"` (or `zsh`). The printed code calls the command that printed it by its full path.
  `wolf init` adds that line after asking, and rewrites an older block that sourced a file by path.
- The runtime files (Bash runner, built-in flow, registry, shell integrations) now live inside the
  package (`wolf/_data`) and are found through `wolf.resources`.
- The Textual floor is 8.2.

### Added

- `wolf shell-init [bash|zsh]` and `wolf paths` (where the bundled files, man page, quick reference
  and skills are installed).
- `wolf doctor` also reports Bash, the bundled runtime files and the shell integration.
- Documentation: install, managed deployment with locks, quick start, troubleshooting,
  compatibility, design notes and a generated CLI reference.
- A release process: rehearsal on TestPyPI, promotion of the same files to PyPI, dependency locks and
  attestations. See `docs/maintainers/releasing.md`.

### Removed

- The unreachable Bash scripts `wolf.init.sh`, `wolf.process`, `wolf.wizard` and
  `wolf.autocomplete.sh`, and `autorecursivelink.tcl`.
- The per-process starter templates (`gf22`, `tsmc28`, `tsmc65`) and `config/technodes`, which held
  process-specific names, and the Bash `auto-setup` handler of `wolf.env` that needed them,
  together with `WOLF_TEMPLATES_DIR`. `wolf env auto-setup` as a native command is unchanged.
- The `rtl/ibex-fabulous-mvp` entry of the built-in registry. A site that has such a package keeps
  its manifest in its own registry.

## 0.1.14

- `wolf monitor`: the banner no longer wraps when the window is too
  short for every pane and the screen has a scrollbar, and such a window
  opens at the top instead of scrolled down to the stage table.

## 0.1.13

- `wolf monitor`, `wolf status` and `wolf status --json` / `wolf snapshot
  --json` show each stage's final QoR: area, setup and hold WNS/TNS and
  failing endpoints, power and DRC violations (`stages[].qor`). The
  columns stayed empty for implementation stages before; the figures now
  come from Flowtool's `flow.metrics`. New columns: `Hold WNS`, `Hold
  TNS` and `DRC`; `Viol` counts setup and hold endpoints.
- `wolf status` shows only the QoR columns that have values, and puts
  them in a table of their own when the terminal is too narrow.
- `wolf monitor`:
  - The log pane scrolls through the whole log (mouse wheel, PgUp, PgDn,
    Home, End) and stops following while scrolled up.
  - Enter on a stage or step opens its log, finished ones included; `l`
    goes back to the latest log.
  - The stage table and processes are boxed like the log.
  - Keys `1`-`5` hide or show the banner, run fields, stages, processes
    and log.
  - The banner fits narrow windows with its letters whole.
  - Columns are sized to their contents, so long stage names no longer
    shift their row.

## 0.1.12

- A stage rerun in the same run directory (`wolf run -from cts ...` after
  a killed cts) now shows `running` from its own attempt's start, not
  `complete`, in `wolf status`, `wolf monitor` and `wolf snapshot`.
  Earlier stages keep their history, the run's wall-clock elapsed keeps
  the original start, and `wolf status --json` numbers the stage's
  `attempt`. WOLF now reads Flowtool's per-stage `flow.status.d/` files,
  where a running or killed stage's records live.
- The run status is `running` while a stage runs (it was
  `partial/incomplete`).
- `wolf run` records its own PID and each flowtool's, with exit status
  or signal and the cgroup's OOM-kill count, in the run directory's
  `wolf.processes`; the bundled Cadence flow adds each Innovus/Genus
  session's PID and log.
- A stage whose process is gone without a normal finish is `killed`
  (run status `killed`) when WOLF can tell how: a recorded signal, an
  `Exiting on SIG...` line in its log, a new OOM kill counted in the
  cgroup, or a recorded tool session that never ended normally.
  Otherwise it stays `stalled`. Either way its elapsed time and the
  run's wall clock stop at its last log write, and the "Activity:
  Running flows" line is dropped. `wolf status --json` and
  `wolf snapshot --json` gain `run.processes`, `run.killed_stage` and a
  stage's `termination` (tool, pid, signal, cause, ended).
- `wolf status` shows a Processes table (PID, tool, stage, elapsed,
  RSS, state) and a "Killed" line naming the process, signal and time.
- `wolf monitor` shows the same Processes table below the stages and a
  boxed tail of the run's current log (`flow.latest.log`, followed as it
  moves to each new session's log), as many lines as fit the window.
  `s` (shown in the footer, and in the `ctrl+p` palette) hides or shows
  skipped stages and steps.

## 0.1.11

- `wolf status`, `wolf monitor`, `wolf status --watch`: a running stage's
  elapsed time now counts from that stage's own start, not from the
  start of the run. `wolf status --json` gives the running stage an
  `elapsed_seconds` too.
- The run's elapsed time is labelled: "Elapsed (wall clock)" is the time
  from the first stage's start to the last recorded end (or now), and
  "Stage time (sum)" the sum of the stages' own times. In
  `wolf status --json`, `run.elapsed_seconds` is now the wall-clock time
  when stage times are known (`run.elapsed_basis: wall-clock`), and
  `run.stage_seconds` the sum, which `run.elapsed_seconds` used to be.
- A YAML-native flow's `enabled:` feature conditions are evaluated: a
  subflow no longer stays "running" forever waiting for a member its
  feature leaves out, and a feature-disabled stage shows `skipped` from
  the start. No step stays "running" inside a stage that has ended.
- Flows a stage starts with `schedule_flow` (report flows) are now
  attributed to the step that scheduled them: the report subflow shows
  `running` while its report flow runs and `succeeded` after, with its
  time, and the stage stays running until its report flow ends.
  `wolf snapshot` gains `stages[].scheduled_flows[]`, and a step status
  `unknown`.
- `wolf flow describe`: a stage or step with an `enabled:` feature
  condition carries it as `enabled`.
- Status views read the frozen flow YAML once per change instead of
  several times per refresh.

## 0.1.10

- `wolf snapshot --qor` now reads the structured detail in `flow.metrics`'s
  top-level `metadata` object: per stage `histograms[]`, `geometry` (die,
  boundary, ports, DRC markers, hotspots; capped at 20,000 shapes with a
  `truncated` count), the worst 20 `paths[]` per check type, and an
  `unparsed[]` list of entries it could not read. 0.1.9's `docs/QOR.md`
  said this data was null in `flow.metrics`; it is not -- metrics only
  reference it by id. Tcl-formatted entries are read with a real Tcl list
  parser.
- `wolf snapshot --qor --with-design-names` (off by default) adds design
  hierarchy names: per-stage `blocks_area` (top three hierarchy levels, at
  most 300 rows), timing path start/end points, and hierarchy-instance
  tagged metrics. Without the flag the document carries no such names, and
  says `"design_names": false`.
- `wolf snapshot --setup` prints a new `wolf.setup/v1` document: every
  value a run's frozen `setup.<design>.yaml` passed to Flowtool, plus its
  command line, with group, origin, overridden layers and source file (see
  `docs/SETUP.md`). Runs prepared from now on record origins in
  `wolf.setup-origins.yaml`; older runs report origins only for keys WOLF
  injects. `wolf snapshot`'s `run` section gains `setup`, the suggested
  file name for it.
- `wolf snapshot`: `stages[].steps[].log` now points at the stage's
  latest attempt's real log (`logs/<stage>.log`, `.log1`, ... per retry),
  or a step's own sub-flow log, instead of `flowtool.<stage>.log`.
- New opt-in, untested layout-summary step
  (`backend.cadence-flowtool.layout_summary: true | [stages]`): a
  separate batch Innovus process after each successful stage writes
  `wolf.layout.<stage>.json` (density grid, top-level block outlines),
  which `wolf snapshot --qor` reads. It has not yet run in a live Innovus
  session; a run that does not enable it is unchanged.

## 0.1.9

- `wolf snapshot --qor`: a new, separate, read-only, on-demand
  companion document (schema `wolf.qor/v1`) carrying every real, safe
  QoR metric a cadence-flowtool run's own `flow.metrics` contains --
  not just the small fixed headline subset `wolf.snapshot/v1` itself
  now carries per stage (`stages[].metrics`). Extracted from
  `flow.metrics`'s own `snapshots` tree through a curated, closed
  allowlist (`wolf.backend.cadence_metrics`) that never emits a metric
  tagged with an instance/net/cell/pin-identifying key, mirroring
  `wolf.digest.json`'s own "closed vocabulary" rule. See `docs/QOR.md`
  for what this intentionally omits (histograms, floorplan geometry,
  worst-N timing paths, per-block area) and why: no safe, populated
  real data source for any of them exists in `flow.metrics` today.
- `wolf snapshot`: `stages[].steps[]` gained `log`/`invocation` (the
  owning stage's own real log file and retry count -- Flowtool logs
  and retries a whole stage at a time, so every step in it shares both).
- `wolf flow describe <package-id> [--json]`: a new command describing
  a flow package's own real stage/step structure and each leaf step's
  own real Tcl/YAML body, read from its installed content independent
  of any run (schema `wolf.flow-describe/v1`, see
  `docs/FLOW_DESCRIBE.md`). Describes the package's own currently
  pinned revision -- WOLF's package model has no history of older
  ones to select from. A leaf step's body is withheld (not redacted)
  whenever it looks like it embeds a real design hierarchy
  instance/pin path, rather than guessing at a safe edit.

## 0.1.8

- `wolf.digest.json`/`wolf snapshot`: a stage recorded `stalled` or
  `skipped` by `wolf status` now carries that same status into the
  digest and the snapshot, instead of both collapsing to a misleading
  `pending`.
- `wolf snapshot`: `run.status`/`run.failed_stage`/`run.stalled_stage`
  (the same vocabulary `wolf status`'s own JSON form already uses),
  `generated_at` (this snapshot's own generation time), and
  `run.totals_as_of` (when the run has a run-level totals metric at
  all) are new. Every stage this run's own flow plans is now listed by
  default, in flow order -- one not yet reached shows `pending` (or
  `skipped`) with empty `outputs`/`reports`/`steps` instead of being
  left out; pass `--skip-pending` to list only stages/steps with real
  evidence, matching the previous behavior. Each stage gains real
  `started`/`ended` timestamps and a new `steps[]` (name/path/status/
  started/ended), mirroring `wolf status --watch`'s own expanded view
  (cadence-flowtool only for now).

## 0.1.7

- A project flow that declares its own flow structure directly in its
  rendered flow.<design>.yaml (a `flows:` key with nested `steps:`
  lists, and a `flow_current:` that lists several top flows run in
  sequence rather than naming one single top flow -- CERN's
  hep-digital-flow-tsmc-28nm recipe, confirmed real on a live run) is
  now recognized the same way WOLF's own bundled Tcl `create_flow`
  convention always was: `wolf status`/`wolf monitor` show that
  project's real stage names (e.g. `prects`, not the bundled
  `floorplan`/`cts`/...) and real step trees under them, for both an
  existing run and `wolf run --plan`/shell completion before one
  exists. A `flow_current:` YAML list used to render as the literal
  flow name "-", leaving every stage unrecognized.
- `wolf status`/`wolf monitor`: a stage with no evidence it ever ran,
  while nothing later in the same run has either, now reports
  "pending" like it always should have -- it used to read "unknown"
  the moment *any other* stage in the same run had already resolved,
  which was every normal in-progress run past its very first stage.

## 0.1.6

- `wolf snapshot [--run PATH | --environment NAME] [--json]`: a new,
  purely read-only, on-demand command assembling one run's full identity
  (design/process/backend/`flow_sha`), the environment's current sanitized
  configuration, resolved inputs with checksums, and per-stage status/
  metrics/checks each listing the real output/report files that stage
  produced. Schema `wolf.snapshot/v1`, see `docs/SNAPSHOT.md`. Unlike
  `wolf.digest.json`, this is never written anywhere by wolf itself --
  it only ever prints to stdout, and where that output goes (a file, a
  pipe) is entirely the caller's own choice. Stage order is a linear
  sequence, not a file-level dependency graph -- a documented boundary,
  not an oversight (see the document's own `limitations` key).

## 0.1.5

- `wolf status`/`wolf monitor` no longer show the bundled flow's own step
  tree, every step marker empty, and a stage stuck reporting "complete"
  while it was still running, for a project flow that reuses a bundled
  stage name (e.g. `floorplan`) for one of its own. A run's own frozen
  flow snapshot is now preferred for a stage's real step tree and path
  whenever it declares that stage at all, not only for a stage name
  outside the bundled nine.
- `wolf.digest.json` (cadence-flowtool runs) gains `flow_sha` -- a short
  content hash of the run's own frozen flow scripts plus its rendered
  setup/flow yaml, so two runs sharing it used the identical recipe and
  two that don't changed at least one of flow, setup, or config -- plus
  relative (never absolute) `report`/`log` pointers on `checks.drc`/
  `checks.lvs` and each stage. `write_digest` no longer writes a second
  copy under `<project_root>/shared/wolf-digests/`; collecting digests
  across a project's own runs is a reader's own job, not wolf's.
  `tools/wolf_digest_backfill.py` drops its now-removed `--project-root`
  flag to match.

## 0.1.4

- `setup.<design>.yaml` (a design's own Cadence Flowtool tuning knobs) is
  now generated as a fully commented template -- every accepted key, with
  its description, value shape, WOLF's own default, and a commented
  example (never a real cell name) -- the first time a design-setup key
  is set, or `wolf env create --from` resolves one. A project's own flow
  package can add its own per-design keys by declaring
  `metadata.flow.scripts.design_setup_template` (or shipping a
  `design_setup.template.yaml` by convention in its own scripts root);
  its section is appended under its own header, and its keys become
  usable the same way as WOLF's own. `DESIGN_SETUP_TEMPLATE`, an ordinary
  environment variable, overrides which template that section comes
  from; `wolf env menu` shows the resolved path and where it came from
  (set/package/convention/none). `wolf env set`/`unset`/`menu` now edit
  the file's text in place -- only the one key's own stanza changes,
  never the rest of the file, so a user's own comments survive. Setting
  a key's value also runs the same shape/choice validator a run's own
  render would, immediately, instead of only the next time a run
  actually renders setup.yaml.

## 0.1.3

- `wolf run -from/-to`, `wolf status`/`wolf monitor`, `wolf run --plan`, and
  shell completion now derive their valid Cadence Flowtool stage names from
  the active environment's own flow instead of a fixed nine-name list. A
  project flow package declaring more than the bundled nine (its own
  stages past `postroute`, or separate sections like `export`/
  `signoff_checks`) can now run and be watched through WOLF the same way
  the bundled flow always could; an unsupported-stage error now names that
  environment's own real choices, and a name used more than once in the
  flow is accepted as a dotted path. `wolf status`/`wolf monitor` also gain
  a `skipped` stage status -- a stage with no evidence it ever ran, while a
  later one in the same run did, shows `skipped` instead of a misleading
  `pending` (a retroactive heuristic, not real feature-flag introspection --
  WOLF has no visibility into which flag, if any, disabled it). An existing
  run's own expanded step detail now reflects its own frozen flow snapshot
  rather than always the bundled flow's steps.

## 0.1.2

- Cadence Genus backend (`genus_run_status`): a project flow package with
  its own top flow name and step set (e.g. `flow_current.implementation.
  floorplan.<step>` instead of the bundled flow's `block.implementation.
  floorplan.<step>`) kept every stage showing `pending`/`not started` in
  `wolf status`/`wolf monitor`, even while the run was genuinely working --
  `wolf.step-status`'s own live events never matched the bundled flow's
  canonical paths, by path or by bare name. A live event whose own real
  path still names the stage as one of its own dotted components is now
  picked up by `rollup_stage_states`'s existing tolerant fallback, marking
  the stage `running` (and `inferred`) instead of leaving it stuck. The
  stage's own expanded step list in `wolf monitor` still reflects the
  bundled flow's steps, not the project flow's real ones -- a separate,
  not-yet-fixed limitation.

## 0.1.1

- Cadence Genus backend (`genus_run_status`): a non-empty `errors` list on a
  `flow.status` record no longer overrides a literal success status word.
  Innovus attaches every error-severity message a step printed to that
  step's own `errors` list even when the step itself succeeded, so a
  finished, successful run could be reported `failed` by `wolf status`/
  `wolf monitor` at its first implementation stage. A known success or
  failure status word now always wins; a non-empty `errors` list only
  marks a step failed when the word is neither.

## 0.1.0

Changes since the previously installed build (`0.1.0.dev0`):

- `wolf activate`/`wolf deactivate`: the `«env»` prompt marker in both Bash
  and zsh now hides itself while another prompt manager is drawing its own wolf token
  in the same prompt, and reappears once `proj` stops drawing it or once the
  environment is deactivated. Recomputed on every prompt, not frozen at
  activation.
- Registry commands (`wolf registry add`/`remove`, and anything that reads
  `config.yaml`) now honor `WOLF_HOME` for the configuration file itself,
  matching the priority `WOLF_HOME` already had for packages, environments,
  and registry content.
- Cadence Genus backend: fixed an invalid `check_design -unresolved` call in
  the post-route stage, switched metal-density checking to
  `check_metal_density`, and implemented `export` (GDS/netlist/DEF/LEF/SDC,
  with optional SPEF), including a fix to the exported GDS's merge/unit
  handling and moving `gds_layermap` to the PDK-package level. These affect
  `wolf run` and `wolf run --plan` for the `cadence-flowtool` backend only.
- `wolf catalog [--json]`: prints WOLF's canonical-concepts catalog
  (variables, processes, flow stages, commands), generated from WOLF's own
  code and documentation each time it runs.
- `wolf env describe [NAME] [--json]`: prints a sanitized, website-safe
  description of an environment (schema `wolf.describe/v1`); refreshed
  automatically on `wolf env set`/`unset`.
- A run now gets its own small `wolf.digest.json` (schema `wolf.digest/v1`),
  written into the run directory after every stage attempt and once more at
  run end: per-stage status/attempts/elapsed, a closed metric vocabulary,
  and DRC/LVS checks. QoR reports are now scanned for every implementation
  stage, not just synthesis, for the `cadence-flowtool` backend.
- `wolf status`/`wolf monitor`: a stage recorded "running" with no process
  actually still working in its run directory now reports as `stalled`
  instead of a misleading "running", and both commands show a `Processes`
  section (PID, elapsed, memory) for whatever is genuinely still running.
- Added `skills/`: short, tested usage guides (`SKILL.md` + `smoke.sh` +
  `golden.jsonl`) for running a flow, browsing environments, creating or
  adapting one, troubleshooting common failures, pre-flight tool checks, and
  monitoring a run -- bundled with the installed package under
  `share/wolf/skills/`.

## 0.1.0.dev0

Previously installed build; no changelog entry was kept for it.
