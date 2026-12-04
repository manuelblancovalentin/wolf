# `wolf snapshot --setup` -- every setup value a run passed to Flowtool

A separate, read-only, on-demand document listing every variable a
cadence-flowtool run set and handed to Flowtool, where each one came from,
and which layers it replaced. Like `wolf snapshot` itself, it writes
nothing anywhere -- it only ever prints to stdout.

```bash
wolf snapshot --run <run-directory> --setup > snapshot.setup.json
```

When the run has no frozen setup YAML, it prints an informational message
and no document (not an error). `--setup` and `--qor` print different
documents; pass one at a time.

## Read only from the run itself

Every value comes from files frozen inside the run directory when the run
was prepared -- never from the environment's, flow package's or PDK's
current state, which may have changed since:

| File (relative to the run directory) | What it contributes |
|---|---|
| `setup.<design>.yaml` | The merged setup Flowtool reads through `get_flow_config`: one row per leaf value. |
| `wolf.setup-origins.yaml` | Which layer set each top-level key, and which layers it replaced (written next to the setup YAML since 0.1.10). |
| `wolf.resolved.yaml` | The Flowtool command line: run tag, stage range, interactive mode. |
| `flow.<design>.yaml` | The enabled flow `features`, when there are any. |

## Schema `wolf.setup/v1`

```json
{
  "schema": "wolf.setup/v1",
  "wolf_version": "0.1.10",
  "run_id": "demo.4",
  "generated_at": "2026-12-03T18:00:00Z",
  "tool": "flowtool",
  "origins_recorded": true,
  "withheld": 0,
  "variables": [
    {"name": "cts_target_skew", "value": 0.05, "group": "cts", "origin": "setup",
     "overridden": ["flow"], "file": "setup.demo.yaml", "type": "float"},
    {"name": "library_sets.tt.library_files.9T.lvt", "value": ["/pdk/lib/a.lib", "/pdk/lib/b.lib"],
     "group": "technology", "origin": "technology", "file": "setup.demo.yaml", "type": "list"},
    {"name": "run_tag", "value": "demo.4", "group": "run", "origin": "command-line",
     "file": "wolf.resolved.yaml", "type": "string"}
  ]
}
```

## Fields

| Field | Meaning |
|---|---|
| `run_id` | The run directory's own name. |
| `tool` | Always `flowtool` today. |
| `origins_recorded` | `true` when the run has `wolf.setup-origins.yaml`. A run prepared before 0.1.10 does not; see "Origins" below. |
| `withheld` | How many values were left out because their name contains `/` (a design hierarchy path, e.g. an `inject` entry keyed by instance). |
| `variables[].name` | The setup key. Nested mappings are flattened to dotted names (`library_sets.tt.library_files.9T.lvt`); a list that contains mappings or lists is flattened with numeric segments (`constraint_modes.0.name`). An empty mapping produces no row. |
| `variables[].value` | The value exactly as Flowtool receives it: a string, number, boolean, `null`, or a list of those -- never a nested object. |
| `variables[].type` | `string`, `integer`, `float`, `boolean`, `null` or `list`. |
| `variables[].group` | A display grouping from the key's name (`run`, `design`, `technology`, `timing`, `synthesis`, `floorplan`, `init`, `place`, `cts`, `route`, `signoff`, `flow`, otherwise `other`) -- a heuristic, see `_GROUP_RULES` in `src/wolf/run_setup.py`. |
| `variables[].origin` | Which layer set the value, or `null` when unknown. |
| `variables[].overridden` | Present only when the value replaced others: the layers it replaced, earliest first. |
| `variables[].inferred` | Present (`true`) only when `origin` was inferred rather than recorded. |
| `variables[].file` | The run file the value was read from, relative to the run directory. |

## Origins

WOLF renders `setup.<design>.yaml` by merging these layers, each replacing
whole top-level keys of the ones before it:

| `origin` | Layer |
|---|---|
| `flow` | The flow package's setup template. |
| `technology` | The technology package's setup fragment, and the library/technology values WOLF derives from it (`library_sets`, `technology_lefs`, `tracks`, ...). |
| `environment` | Values WOLF takes from the environment itself (`design_name`, `design_top`, `power_nets`, `ground_nets`, `floorplan_def`, `max_cpus_per_server`). |
| `run` | The run's own paths (`run_directory`, `reports_dir`, `outputs_dir`, ...). |
| `setup` | The design's own `setup.<design>.yaml` under the project's `inputs/env/<design>/` (`wolf env set` writes it). |
| `command-line` | The Flowtool command line (`run_tag`, `from_stage`, `to_stage`, `interactive`), from `wolf.resolved.yaml`. |

There is no `default` origin: a Flowtool default that nothing in WOLF set
is not in the setup YAML, so it has no row. Because the merge replaces
whole top-level values, every dotted row under one top-level key shares
that key's origin.

Origins are recorded when the run is prepared, in `wolf.setup-origins.yaml`
(schema `wolf.setup-origins/v1`). They cannot be reconstructed from the
merged file afterwards, so for a run without that file only the keys WOLF
itself injects get an origin (`environment`, `technology` or `run`,
marked `inferred: true`), and every other row has `origin: null` -- never
a guess. A run picks the file up the next time it is prepared.

## Paths and names

Values are kept as Flowtool received them, absolute paths included -- this
is the one WOLF document that does, because its purpose is letting the run's
owner check every value. Library paths, license servers, host names and
addresses must be masked by whatever publishes it. Names containing `/`
(design hierarchy paths) are always left out and counted in `withheld`.

`wolf snapshot`'s own `run.setup` is a suggested file name for this
document (`<run_id>.setup.json`), or `null` when the run has no frozen setup
YAML; WOLF never writes that file itself.
