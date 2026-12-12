# Command-line reference

Generated from WOLF 0.1.14 by `tools/gen_reference.py`; do not edit by hand. For prose, see the [man page](../man/wolf.1) and [CLI](../CLI.md).

## `wolf`

```text
usage: wolf [-h] [--version]
            {env,pdk,process,flow,backend,config,init,status,snapshot,monitor,registry,package,install,run,doctor,info,activate,deactivate,catalog,upgrade,shell-init,paths}
            ...

WOLF EDA workflow and environment manager

positional arguments:
  {env,pdk,process,flow,backend,config,init,status,snapshot,monitor,registry,package,install,run,doctor,info,activate,deactivate,catalog,upgrade,shell-init,paths}
    env                 manage WOLF environments
    pdk                 manage PDK registry manifests
    process             inspect legacy process definitions
    flow                bootstrap independently editable, project-owned flow scripts
    backend             inspect built-in execution backends
    config              manage global WOLF configuration
    init                configure WOLF for first use
    status              inspect execution state of a WOLF run
    snapshot            assemble a read-only bundle of one WOLF run's
                        identity/config/inputs/stages
    monitor             full-screen live TUI for watching a WOLF run (richer than status --watch)
    registry            manage package-manifest registries
    package             inspect locally managed packages
    install             install a pinned WOLF package
    run                 resolve and run the selected WOLF environment
    doctor              report basic WOLF runtime facts
    info                show a stored or active WOLF environment
    activate            activate a WOLF environment in the current shell
    deactivate          deactivate the current WOLF environment
    catalog             print WOLF's canonical-concepts catalog
    upgrade             report whether a newer wolf release exists on PyPI (never installs)
    shell-init          print the shell integration for a startup file to evaluate
    paths               print where the files bundled with this installation are (tab-separated)

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
```

### `wolf activate`

```text
usage: wolf activate [-h] environment

positional arguments:
  environment

options:
  -h, --help   show this help message and exit
```

### `wolf backend`

```text
usage: wolf backend [-h] {list,info} ...

positional arguments:
  {list,info}
    list       list built-in backends
    info       show backend details

options:
  -h, --help   show this help message and exit
```

#### `wolf backend info`

```text
usage: wolf backend info [-h] name

positional arguments:
  name

options:
  -h, --help  show this help message and exit
```

#### `wolf backend list`

```text
usage: wolf backend list [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf catalog`

```text
usage: wolf catalog [-h] [--json]

options:
  -h, --help  show this help message and exit
  --json      emit wolf.catalog/v1 JSON
```

### `wolf config`

```text
usage: wolf config [-h] {list,get,set,unset,path,edit,menu} ...

positional arguments:
  {list,get,set,unset,path,edit,menu}
    list                show effective configuration
    get                 print one effective value
    set                 persist one value
    unset               remove one persisted value
    path                print the configuration file path
    edit                open configuration in VISUAL or EDITOR
    menu                interactively view and edit configuration

options:
  -h, --help            show this help message and exit
```

#### `wolf config edit`

```text
usage: wolf config edit [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf config get`

```text
usage: wolf config get [-h]
                       {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}

positional arguments:
  {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}

options:
  -h, --help            show this help message and exit
```

#### `wolf config list`

```text
usage: wolf config list [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf config menu`

```text
usage: wolf config menu [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf config path`

```text
usage: wolf config path [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf config set`

```text
usage: wolf config set [-h]
                       {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}
                       value

positional arguments:
  {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}
  value

options:
  -h, --help            show this help message and exit
```

#### `wolf config unset`

```text
usage: wolf config unset [-h]
                         {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}

positional arguments:
  {paths.data,paths.packages,paths.environments,paths.registries,paths.cache,workspace.default,container.preferred_runtime,shell.prompt}

options:
  -h, --help            show this help message and exit
```

### `wolf deactivate`

```text
usage: wolf deactivate [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf doctor`

```text
usage: wolf doctor [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf env`

```text
usage: wolf env [-h] {list,create,menu,remove,set,unset,clone,auto-setup,describe} ...

positional arguments:
  {list,create,menu,remove,set,unset,clone,auto-setup,describe}
    list                list environments
    create              create an environment
    menu                interactively create or edit an environment
    remove              remove an environment
    set                 persist an environment variable
    unset               remove an environment variable or design-level setup.yaml key
    clone               clone a declarative environment
    auto-setup          scaffold a project's inputs/outputs/workspace directories
    describe            print a sanitized, website-safe description of an environment

options:
  -h, --help            show this help message and exit
```

#### `wolf env auto-setup`

```text
usage: wolf env auto-setup [-h] [name]

positional arguments:
  name        defaults to the active environment

options:
  -h, --help  show this help message and exit
```

#### `wolf env clone`

```text
usage: wolf env clone [-h] [source] destination

positional arguments:
  source       defaults to the active environment
  destination

options:
  -h, --help   show this help message and exit
```

#### `wolf env create`

```text
usage: wolf env create [-h] [--from FILE] name

positional arguments:
  name

options:
  -h, --help   show this help message and exit
  --from FILE  create from a declarative WOLF YAML file
```

#### `wolf env describe`

```text
usage: wolf env describe [-h] [--file FILE] [--json] [name]

positional arguments:
  name         defaults to the active environment

options:
  -h, --help   show this help message and exit
  --file FILE  describe a wolf.yaml file directly, not a stored environment
  --json       emit wolf.describe/v1 JSON
```

#### `wolf env list`

```text
usage: wolf env list [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf env menu`

```text
usage: wolf env menu [-h] [name]

positional arguments:
  name        defaults to the active environment

options:
  -h, --help  show this help message and exit
```

#### `wolf env remove`

```text
usage: wolf env remove [-h] [-y] [name]

positional arguments:
  name        defaults to the active environment

options:
  -h, --help  show this help message and exit
  -y, --yes   do not prompt
```

#### `wolf env set`

```text
usage: wolf env set [-h] [name] key value

positional arguments:
  name        defaults to the active environment
  key
  value

options:
  -h, --help  show this help message and exit
```

#### `wolf env unset`

```text
usage: wolf env unset [-h] [name] key

positional arguments:
  name        defaults to the active environment
  key

options:
  -h, --help  show this help message and exit
```

### `wolf flow`

```text
usage: wolf flow [-h] {init,snapshot,describe} ...

positional arguments:
  {init,snapshot,describe}
    init                copy a base flow's scripts into a new directory the caller can freely edit
    snapshot            cut a versioned, inspectable copy of an environment's flow scripts under
                        inputs/flows/<design>/
    describe            describe a flow package's own real stage/step structure and step bodies

options:
  -h, --help            show this help message and exit
```

#### `wolf flow describe`

```text
usage: wolf flow describe [-h] [--json] package

positional arguments:
  package     flow package id, e.g. flow/my-flow

options:
  -h, --help  show this help message and exit
  --json      emit wolf.flow-describe/v1 JSON
```

#### `wolf flow init`

```text
usage: wolf flow init [-h] --from SOURCE --to DESTINATION --manifest MANIFEST --backend BACKEND
                      --revision REVISION [--description DESCRIPTION] [--license LICENSE]
                      [--setup-common-template SETUP_COMMON_TEMPLATE]
                      [--setup-host-template SETUP_HOST_TEMPLATE] [--flow-template FLOW_TEMPLATE]
                      [--required-path REQUIRED_PATH]
                      name

positional arguments:
  name                  flow package name, e.g. ibex-fabulous-genus-tsmc65

options:
  -h, --help            show this help message and exit
  --from SOURCE         base flow scripts directory to copy
  --to DESTINATION      destination directory for the new, independently editable copy
  --manifest MANIFEST   path to write the flow package manifest
  --backend BACKEND     backend this flow targets, e.g. cadence-flowtool
  --revision REVISION   human-readable provenance label for this copy, e.g. a project repo commit
  --description DESCRIPTION
  --license LICENSE
  --setup-common-template SETUP_COMMON_TEMPLATE
                        path, relative to --to, of the common setup template
  --setup-host-template SETUP_HOST_TEMPLATE
                        path, relative to --to, of the host-specific setup template
  --flow-template FLOW_TEMPLATE
                        path, relative to --to, of the flow step template
  --required-path REQUIRED_PATH
                        relative path that must exist for this flow to validate; repeatable
```

#### `wolf flow snapshot`

```text
usage: wolf flow snapshot [-h] [environment]

positional arguments:
  environment  defaults to the active environment

options:
  -h, --help   show this help message and exit
```

### `wolf info`

```text
usage: wolf info [-h] [environment]

positional arguments:
  environment

options:
  -h, --help   show this help message and exit
```

### `wolf init`

```text
usage: wolf init [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf install`

```text
usage: wolf install [-h] package

positional arguments:
  package

options:
  -h, --help  show this help message and exit
```

### `wolf monitor`

```text
usage: wolf monitor [-h] [--run RUN] [--environment ENVIRONMENT]

options:
  -h, --help            show this help message and exit
  --run RUN             run directory or active-environment run ID
  --environment ENVIRONMENT
                        environment used for latest-run lookup
```

### `wolf package`

```text
usage: wolf package [-h] {list,info} ...

positional arguments:
  {list,info}
    list       list installed packages
    info       show registry and installation metadata

options:
  -h, --help   show this help message and exit
```

#### `wolf package info`

```text
usage: wolf package info [-h] package

positional arguments:
  package

options:
  -h, --help  show this help message and exit
```

#### `wolf package list`

```text
usage: wolf package list [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf paths`

```text
usage: wolf paths [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf pdk`

```text
usage: wolf pdk [-h] {list,info,menu} ...

positional arguments:
  {list,info,menu}
    list            list pdk/* registry manifests
    info            show one pdk/NAME manifest's details
    menu            interactively create or edit a pdk/NAME registry manifest

options:
  -h, --help        show this help message and exit
```

#### `wolf pdk info`

```text
usage: wolf pdk info [-h] name

positional arguments:
  name        the pdk package name, e.g. tsmc65 (pdk/tsmc65)

options:
  -h, --help  show this help message and exit
```

#### `wolf pdk list`

```text
usage: wolf pdk list [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf pdk menu`

```text
usage: wolf pdk menu [-h] [name]

positional arguments:
  name        pdk package name, optionally dotted into a track/vth (tsmc65, tsmc65.9T,
              tsmc65.9T.lvt); omit to pick from existing packages or create one

options:
  -h, --help  show this help message and exit
```

### `wolf process`

```text
usage: wolf process [-h] {list} ...

positional arguments:
  {list}
    list      list configured processes

options:
  -h, --help  show this help message and exit
```

#### `wolf process list`

```text
usage: wolf process list [-h]

options:
  -h, --help  show this help message and exit
```

### `wolf registry`

```text
usage: wolf registry [-h] {list,add,info,sync,remove} ...

positional arguments:
  {list,add,info,sync,remove}
    list                list configured registries
    add                 add a local or Git registry
    info                show registry details
    sync                explicitly update Git registries
    remove              remove a configured registry

options:
  -h, --help            show this help message and exit
```

#### `wolf registry add`

```text
usage: wolf registry add [-h] [--type {git,local}] [--priority PRIORITY] name source

positional arguments:
  name
  source

options:
  -h, --help           show this help message and exit
  --type {git,local}
  --priority PRIORITY
```

#### `wolf registry info`

```text
usage: wolf registry info [-h] name

positional arguments:
  name

options:
  -h, --help  show this help message and exit
```

#### `wolf registry list`

```text
usage: wolf registry list [-h]

options:
  -h, --help  show this help message and exit
```

#### `wolf registry remove`

```text
usage: wolf registry remove [-h] name

positional arguments:
  name

options:
  -h, --help  show this help message and exit
```

#### `wolf registry sync`

```text
usage: wolf registry sync [-h] [name]

positional arguments:
  name

options:
  -h, --help  show this help message and exit
```

### `wolf run`

```text
usage: wolf run [-h] [--environment ENVIRONMENT] [--design DESIGN] [--process PROCESS]
                [--backend BACKEND] [--workspace WORKSPACE] [--runtag RUNTAG] [-from FROM_STAGE]
                [-to TO_STAGE] [-y] [-c] [--plan] [--interactive] [--force]
                ...

positional arguments:
  passthrough

options:
  -h, --help            show this help message and exit
  --environment ENVIRONMENT
                        named WOLF environment to resolve
  --design DESIGN
  --process PROCESS
  --backend BACKEND
  --workspace WORKSPACE
                        invocation-relative workspace override
  --runtag RUNTAG
  -from FROM_STAGE
  -to TO_STAGE
  -y, --yes
  -c, --clean           allocate a new numbered implementation run
  --plan                show resolved paths without execution
  --interactive         leave the underlying tool's own CLI open at a prompt instead of exiting
                        automatically when the run finishes or fails (cadence-flowtool only)
  --force               continue an allocated run even if its resolved provenance disagrees with
                        this invocation's (cadence-flowtool only); records what changed in the
                        run's own wolf.resolved.drift.yaml instead of silently overwriting it
```

### `wolf shell-init`

```text
usage: wolf shell-init [-h] [{bash,zsh}]

positional arguments:
  {bash,zsh}  default: the current shell

options:
  -h, --help  show this help message and exit
```

### `wolf snapshot`

```text
usage: wolf snapshot [-h] [--run RUN] [--environment ENVIRONMENT] [--json] [--skip-pending]
                     [--qor] [--with-design-names] [--setup]

options:
  -h, --help            show this help message and exit
  --run RUN             run directory or active-environment run ID
  --environment ENVIRONMENT
                        environment used for latest-run lookup and the config section
  --json                emit wolf.snapshot/v1 JSON
  --skip-pending        list only stages/steps with real evidence, instead of every planned one
  --qor                 emit the wolf.qor/v1 QoR companion (every real metric flow.metrics
                        carries) instead
  --with-design-names   with --qor: also include block names, timing path end points, and hinst
                        tags
  --setup               emit the wolf.setup/v1 document (every variable the run passed to
                        Flowtool) instead
```

### `wolf status`

```text
usage: wolf status [-h] [--run RUN] [--environment ENVIRONMENT] [--json] [--watch]

options:
  -h, --help            show this help message and exit
  --run RUN             run directory or active-environment run ID
  --environment ENVIRONMENT
                        environment used for latest-run lookup
  --json                emit wolf.status/v1 JSON
  --watch               auto-refresh in place (live spinner/tree for the active stage) until the
                        run finishes
```

### `wolf upgrade`

```text
usage: wolf upgrade [-h]

options:
  -h, --help  show this help message and exit
```
