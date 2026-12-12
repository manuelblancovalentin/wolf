# Command-line reference

Generated from WOLF 0.2.0a1 by `tools/gen_reference.py`; do not edit by hand. For prose, see the [man page](../man/wolf.1) and [CLI](../CLI.md).

## `wolf`

WOLF EDA workflow and environment manager

**Options**

- `-h`, `--help`: show this help message and exit
- `--version`: show program's version number and exit

**Commands**

- `env`: manage WOLF environments
- `pdk`: manage PDK registry manifests
- `process`: inspect legacy process definitions
- `flow`: bootstrap independently editable, project-owned flow scripts
- `backend`: inspect built-in execution backends
- `config`: manage global WOLF configuration
- `init`: configure WOLF for first use
- `status`: inspect execution state of a WOLF run
- `snapshot`: assemble a read-only bundle of one WOLF run's identity/config/inputs/stages
- `monitor`: full-screen live TUI for watching a WOLF run (richer than status --watch)
- `registry`: manage package-manifest registries
- `package`: inspect locally managed packages
- `install`: install a pinned WOLF package
- `run`: resolve and run the selected WOLF environment
- `doctor`: report basic WOLF runtime facts
- `info`: show a stored or active WOLF environment
- `activate`: activate a WOLF environment in the current shell
- `deactivate`: deactivate the current WOLF environment
- `catalog`: print WOLF's canonical-concepts catalog
- `upgrade`: report whether a newer wolf release exists on PyPI (never installs)
- `shell-init`: print the shell integration for a startup file to evaluate
- `paths`: print where the files bundled with this installation are (tab-separated)

### `wolf activate`

**Arguments**

- `environment`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf backend`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list built-in backends
- `info`: show backend details

#### `wolf backend info`

**Arguments**

- `name`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf backend list`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf catalog`

**Options**

- `-h`, `--help`: show this help message and exit
- `--json`: emit wolf.catalog/v1 JSON

### `wolf config`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: show effective configuration
- `get`: print one effective value
- `set`: persist one value
- `unset`: remove one persisted value
- `path`: print the configuration file path
- `edit`: open configuration in VISUAL or EDITOR
- `menu`: interactively view and edit configuration

#### `wolf config edit`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config get`

**Arguments**

- `key`:  (choices: paths.data, paths.packages, paths.environments, paths.registries, paths.cache, workspace.default, container.preferred_runtime, shell.prompt)

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config list`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config menu`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config path`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config set`

**Arguments**

- `key`:  (choices: paths.data, paths.packages, paths.environments, paths.registries, paths.cache, workspace.default, container.preferred_runtime, shell.prompt)
- `value`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf config unset`

**Arguments**

- `key`:  (choices: paths.data, paths.packages, paths.environments, paths.registries, paths.cache, workspace.default, container.preferred_runtime, shell.prompt)

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf deactivate`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf doctor`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf env`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list environments
- `create`: create an environment
- `menu`: interactively create or edit an environment
- `remove`: remove an environment
- `set`: persist an environment variable
- `unset`: remove an environment variable or design-level setup.yaml key
- `clone`: clone a declarative environment
- `auto-setup`: scaffold a project's inputs/outputs/workspace directories
- `describe`: print a sanitized, website-safe description of an environment

#### `wolf env auto-setup`

**Arguments**

- `name`: defaults to the active environment

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf env clone`

**Arguments**

- `source`: defaults to the active environment
- `destination`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf env create`

**Arguments**

- `name`

**Options**

- `-h`, `--help`: show this help message and exit
- `--from` `FILE`: create from a declarative WOLF YAML file

#### `wolf env describe`

**Arguments**

- `name`: defaults to the active environment

**Options**

- `-h`, `--help`: show this help message and exit
- `--file` `FILE`: describe a wolf.yaml file directly, not a stored environment
- `--json`: emit wolf.describe/v1 JSON

#### `wolf env list`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf env menu`

**Arguments**

- `name`: defaults to the active environment

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf env remove`

**Arguments**

- `name`: defaults to the active environment

**Options**

- `-h`, `--help`: show this help message and exit
- `-y`, `--yes`: do not prompt

#### `wolf env set`

**Arguments**

- `name`: defaults to the active environment
- `key`
- `value`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf env unset`

**Arguments**

- `name`: defaults to the active environment
- `key`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf flow`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `init`: copy a base flow's scripts into a new directory the caller can freely edit
- `snapshot`: cut a versioned, inspectable copy of an environment's flow scripts under inputs/flows/<design>/
- `describe`: describe a flow package's own real stage/step structure and step bodies

#### `wolf flow describe`

**Arguments**

- `package`: flow package id, e.g. flow/my-flow

**Options**

- `-h`, `--help`: show this help message and exit
- `--json`: emit wolf.flow-describe/v1 JSON

#### `wolf flow init`

**Arguments**

- `name`: flow package name, e.g. ibex-fabulous-genus-tsmc65

**Options**

- `-h`, `--help`: show this help message and exit
- `--from` `SOURCE`: base flow scripts directory to copy
- `--to` `DESTINATION`: destination directory for the new, independently editable copy
- `--manifest` `MANIFEST`: path to write the flow package manifest
- `--backend` `BACKEND`: backend this flow targets, e.g. cadence-flowtool
- `--revision` `REVISION`: human-readable provenance label for this copy, e.g. a project repo commit
- `--description` `DESCRIPTION`
- `--license` `LICENSE`
- `--setup-common-template` `SETUP_COMMON_TEMPLATE`: path, relative to --to, of the common setup template
- `--setup-host-template` `SETUP_HOST_TEMPLATE`: path, relative to --to, of the host-specific setup template
- `--flow-template` `FLOW_TEMPLATE`: path, relative to --to, of the flow step template
- `--required-path` `REQUIRED_PATH`: relative path that must exist for this flow to validate; repeatable

#### `wolf flow snapshot`

**Arguments**

- `environment`: defaults to the active environment

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf info`

**Arguments**

- `environment`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf init`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf install`

**Arguments**

- `package`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf monitor`

**Options**

- `-h`, `--help`: show this help message and exit
- `--run` `RUN`: run directory or active-environment run ID
- `--environment` `ENVIRONMENT`: environment used for latest-run lookup

### `wolf package`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list installed packages
- `info`: show registry and installation metadata

#### `wolf package info`

**Arguments**

- `package`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf package list`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf paths`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf pdk`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list pdk/* registry manifests
- `info`: show one pdk/NAME manifest's details
- `menu`: interactively create or edit a pdk/NAME registry manifest

#### `wolf pdk info`

**Arguments**

- `name`: the pdk package name, e.g. tsmc65 (pdk/tsmc65)

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf pdk list`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf pdk menu`

**Arguments**

- `name`: pdk package name, optionally dotted into a track/vth (tsmc65, tsmc65.9T, tsmc65.9T.lvt); omit to pick from existing packages or create one

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf process`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list configured processes

#### `wolf process list`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf registry`

**Options**

- `-h`, `--help`: show this help message and exit

**Commands**

- `list`: list configured registries
- `add`: add a local or Git registry
- `info`: show registry details
- `sync`: explicitly update Git registries
- `remove`: remove a configured registry

#### `wolf registry add`

**Arguments**

- `name`
- `source`

**Options**

- `-h`, `--help`: show this help message and exit
- `--type` `TYPE`:  (choices: git, local)
- `--priority` `PRIORITY`

#### `wolf registry info`

**Arguments**

- `name`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf registry list`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf registry remove`

**Arguments**

- `name`

**Options**

- `-h`, `--help`: show this help message and exit

#### `wolf registry sync`

**Arguments**

- `name`

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf run`

**Arguments**

- `passthrough`

**Options**

- `-h`, `--help`: show this help message and exit
- `--environment` `ENVIRONMENT`: named WOLF environment to resolve
- `--design` `DESIGN`
- `--process` `PROCESS`
- `--backend` `BACKEND`
- `--workspace` `WORKSPACE`: invocation-relative workspace override
- `--runtag` `RUNTAG`
- `-from` `FROM_STAGE`
- `-to` `TO_STAGE`
- `-y`, `--yes`
- `-c`, `--clean`: allocate a new numbered implementation run
- `--plan`: show resolved paths without execution
- `--interactive`: leave the underlying tool's own CLI open at a prompt instead of exiting automatically when the run finishes or fails (cadence-flowtool only)
- `--force`: continue an allocated run even if its resolved provenance disagrees with this invocation's (cadence-flowtool only); records what changed in the run's own wolf.resolved.drift.yaml instead of silently overwriting it

### `wolf shell-init`

**Arguments**

- `shell`: default: the current shell (choices: bash, zsh)

**Options**

- `-h`, `--help`: show this help message and exit

### `wolf snapshot`

**Options**

- `-h`, `--help`: show this help message and exit
- `--run` `RUN`: run directory or active-environment run ID
- `--environment` `ENVIRONMENT`: environment used for latest-run lookup and the config section
- `--json`: emit wolf.snapshot/v1 JSON
- `--skip-pending`: list only stages/steps with real evidence, instead of every planned one
- `--qor`: emit the wolf.qor/v1 QoR companion (every real metric flow.metrics carries) instead
- `--with-design-names`: with --qor: also include block names, timing path end points, and hinst tags
- `--setup`: emit the wolf.setup/v1 document (every variable the run passed to Flowtool) instead

### `wolf status`

**Options**

- `-h`, `--help`: show this help message and exit
- `--run` `RUN`: run directory or active-environment run ID
- `--environment` `ENVIRONMENT`: environment used for latest-run lookup
- `--json`: emit wolf.status/v1 JSON
- `--watch`: auto-refresh in place (live spinner/tree for the active stage) until the run finishes

### `wolf upgrade`

**Options**

- `-h`, `--help`: show this help message and exit
