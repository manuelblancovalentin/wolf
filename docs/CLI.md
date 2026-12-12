# WOLF command-line presentation

The installed Python CLI preserves the vibrant terminal identity of the legacy
WOLF interface. Human-facing commands display a command-specific banner and a
section title, followed by consistently styled status messages and values.

Python commands must use `wolf.ui` rather than embedding ANSI escape sequences
or importing Rich throughout individual command modules. This keeps headers,
colors, error routing, and treatment of user-provided text consistent. Values
are rendered as literal `Text` objects and are never interpreted as Rich markup.

The initial header mapping is:

- general commands and `wolf doctor`: WOLF;
- `wolf env ...` and shell-activation messages: WOLF ENV;
- `wolf process ...`: WOLF PROCESS;
- `wolf backend ...`: WOLF;
- future run commands: WOLF RUN.

Rich performs normal terminal capability detection and honors `NO_COLOR`.
Redirected and captured output remains plain text without escape sequences.
`wolf --version` deliberately remains a single unadorned line for scripting.

Package commands use `wolf package info KIND/NAME` for the same terminology as
environment and backend inspection. `wolf package list` shows installed
versions, while `wolf install KIND/NAME` resolves a pinned built-in manifest.

Declarative environments are imported with `wolf env create NAME --from FILE`.
`wolf env clone SOURCE DEST` creates an independent declarative profile, and
`wolf env set NAME constraints.clocks.0.period_ps 1100` demonstrates the narrow
structured setter. `wolf info` labels profiles as `declarative-v1` or `legacy`
and presents canonical semantic values rather than dumping raw YAML.

`wolf env auto-setup [NAME]` scaffolds a `project.root`-configured
environment's `inputs/`, `outputs/`, and `workspace/` directories -- the same
shape regardless of backend. See [Environments](ENVIRONMENTS.md#project-directory-structure).

`wolf info` describes environment configuration. `wolf status` describes run
execution and results, selecting the active environment's `run.latest.d`
without using cwd. Use `wolf status --run PATH` for an explicit run and
`wolf status --json` for the same status model as machine-readable JSON.
For older ORFS runs without `wolf.stage-results`, status reconstructs stages
from backend-owned artifacts without changing frozen provenance.

The Bash implementation continues to use `src/wolf/_data/bin/defs` and `src/wolf/_data/bin/utils`. It should
remain visually compatible, but its rendering implementation does not need to
be shared with Python.

## Active environments

After loading the Bash integration, `wolf activate NAME` sets
`WOLF_ACTIVE_ENV=NAME` in the current shell. It selects configuration only and
does not change the working directory. `wolf deactivate` restores the original
prompt and removes WOLF-owned state. Activating another environment switches
in place.

`wolf info NAME` describes a stored profile using the same semantic view as
`wolf info` inside an active environment. Without an active environment the
name is required. `wolf run --plan` describes a prospective run. Explicit
`wolf run --environment NAME` overrides the active environment for that
invocation only.

Execution location does not define experiment location. The active/resolved
WOLF environment does.

The installed Python CLI passes its exact interpreter to the legacy runner for
internal provenance operations, so an activated virtual environment or PATH
cannot silently select a different Python that lacks WOLF. Intentional direct
invocation of `src/wolf/_data/bin/wolf.run` retains a compatibility fallback to `python3` from
PATH; installed-CLI use is recommended when provenance freezing is required.

The runner replaces `run.latest.d` as a symlink itself, without dereferencing
the previous run directory. Existing numbered runs are never modified when the
latest association advances.

An environment's `env:` map (see [Environments](ENVIRONMENTS.md)) is exported
into the shell on `wolf activate` and restored on `wolf deactivate`, using the
same save-once/restore-on-deactivate pattern already used for the prompt
marker: each key's prior value (or absence) is saved the first time it is
overwritten, and restored exactly once deactivation runs. `wolf run` merges
the same map into whatever subprocess the selected backend execs, at the
generic run-orchestration layer; no backend has any code that interprets what
a key means.

Use `eval "$(wolf shell-init bash)"` (or `zsh`) in a startup file. Both integrations
recompute the marker at every prompt (Bash via `PROMPT_COMMAND`, zsh via a
`precmd` hook) rather than freezing it at activation, so theme-managed
prompts retain it and other tools that also affect the prompt take effect
immediately rather than after the next `wolf activate`/`deactivate`.

`WOLF_ACTIVE_ENV` is a stable, documented contract: set to the active
environment's name exactly while one is active, and unset otherwise -- any
tool may read it to know whether a WOLF environment is active. One such
tool is kona's `proj`: while a `proj` environment is active, `proj` draws
its own prompt segment and may include a wolf emoji (🐺, wolf's entry in
the shared emoji list documented in kona's `docs/prompt-markers.md`) in
place of WOLF's own marker. `proj` tells WOLF this is happening via
`PROJ_PROMPT_TOKENS` (space-separated token names it is currently drawing);
WOLF hides its own marker whenever `wolf` appears in that list, and shows it
exactly as it would outside `proj` otherwise. WOLF never invokes `proj`
itself to check this -- it only reads the variable `proj` already exports.

## Shell completion

The Bash and zsh integration files also register native completion for the
installed `wolf` command. Completion currently covers public commands and
subcommands, their current options, stored environment names, built-in backend
names, and built-in package identifiers. Dynamic candidates come from a private machine-readable Python
protocol; shell code does not scrape WOLF's formatted output or duplicate state
discovery.

Examples include `wolf <TAB>`, `wolf env <TAB>`,
`wolf activate <TAB>`, `wolf backend info <TAB>`, and environment/backend values
for `wolf run`. Completion uses `WOLF_HOME`, so an isolated or non-default state
root is reflected automatically.

This is the initial completion surface. Later CLI work should extend the same
protocol with stage names, executor choices, canonical configuration keys, and
other contextual values as those interfaces become stable. Automatic shell RC
initialization remains an installation concern; for now completion is enabled
when the appropriate shell integration file is sourced.

## Global configuration and registries

`wolf config list|get|set|unset|path|edit` manages installation-wide XDG
configuration. `wolf init` provides a confirmed first-use wizard and can add a
marked Bash startup snippet without duplicating it. Package manifests come
from the always-available built-in registry plus configured local or Git
registries managed by `wolf registry list|add|info|sync|remove`.

Use `wolf run -y` or `--yes` to skip confirmations while retaining normal
progress and summaries. Package installs stream Git progress and report
elapsed wall time. Declarative runs print canonical semantic pre-run values;
legacy profiles retain their compatibility summary. A completed run reports
stage timing and a small set of backend-owned optional metrics.

`wolf run --interactive` (cadence-flowtool declarative runs only) leaves
Genus at its own interactive prompt at the end of a run, or after a failure,
instead of exiting automatically; type `exit` there to return control. Batch
mode (the default) always exits so its process status is a reliable
automation signal. See [Cadence Genus backend](CADENCE_GENUS.md#interactive-runs).

For cadence-flowtool declarative runs, `wolf run -from STAGE -to STAGE`
(`elaborate`, `syn_generic`, `syn_map`, or `syn_opt`) selects which stages
this invocation executes; earlier stages are skipped by resuming from a
prior run's checkpoint instead of being re-run. See
[Checkpointing and resuming a run](CADENCE_GENUS.md#checkpointing-and-resuming-a-run).
