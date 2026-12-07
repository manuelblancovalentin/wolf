# `wolf snapshot` -- a read-only, on-demand bundle for one run

Unlike `wolf.digest.json` (written automatically by wolf after every stage,
see `docs/DIGEST.md`), `wolf snapshot` writes nothing anywhere, ever. It
only ever prints to stdout; where that output goes from there (a terminal,
redirected to a file, piped into another tool) is entirely the caller's
own shell, never wolf's choice.

```bash
wolf snapshot --run <run-directory> --json > snapshot.json
wolf snapshot --environment <name>              # latest run, human-readable
wolf snapshot --run <run-directory> --json --skip-pending > snapshot.json
wolf snapshot --run <run-directory> --qor > snapshot.qor.json   # see docs/QOR.md
wolf snapshot --run <run-directory> --qor --with-design-names > snapshot.qor.json
wolf snapshot --run <run-directory> --setup > snapshot.setup.json   # see docs/SETUP.md
```

Schema `wolf.snapshot/v1`:

```json
{
  "schema": "wolf.snapshot/v1",
  "wolf_version": "0.1.11",
  "generated_at": "2026-12-03T18:00:00Z",
  "run": {
    "directory": "/path/to/workspace/demo/demo.asap7/demo.3",
    "environment": "golden",
    "design": "demo",
    "process": "asap7",
    "backend": "cadence-flowtool",
    "flow_sha": "a1b2c3d4e5f6",
    "status": "partial/incomplete",
    "failed_stage": null,
    "stalled_stage": null,
    "killed_stage": null,
    "processes": [],
    "totals_as_of": "2026-12-03T18:00:00Z",
    "qor": "demo.3.qor.json",
    "setup": "demo.3.setup.json"
  },
  "config": {
    "schema": "wolf.describe/v1",
    "variables": {"GENUS_NUM_CPUS": "64", "SOME_PATH": "<library>"},
    "activation_commands": ["wolf activate golden", "wolf run"]
  },
  "inputs": {
    "sources": [{"path": "/x/demo.sv", "sha256": "...", "library": "work", "language": "verilog"}],
    "constraints": {"files": [], "lines": []},
    "technology": {"package": "pdk/asap7", "revision": "r1", "...": "..."},
    "packages": [{"id": "pdk/asap7", "revision": "r1"}]
  },
  "stages": [
    {"name": "postroute", "status": "succeeded", "attempts": 1, "elapsed_seconds": 900.0,
     "inferred": false, "log": "flowtool.postroute.log",
     "started": "2026-12-03T17:40:00Z", "ended": "2026-12-03T17:55:00Z",
     "outputs": ["outputs/demo.postroute.gds"], "reports": ["reports/postroute/area.postroute.rpt"],
     "metrics": [{"name": "timing.setup.wns", "value": "0.120 ns"}],
     "steps": [
       {"name": "block_start", "path": "block.implementation.postroute.block_start",
        "status": "succeeded", "started": "2026-12-03T17:40:00Z", "ended": "2026-12-03T17:40:05Z",
        "log": "logs/postroute.log", "invocation": 1},
       {"name": "block_finish", "path": "block.implementation.postroute.block_finish",
        "status": "pending", "started": null, "ended": null,
        "log": "logs/postroute.log", "invocation": 1}
     ],
     "scheduled_flows": [
       {"flow": "report_postroute", "path": "block.implementation.postroute.report_postroute_subflow.report_postroute",
        "status": "succeeded", "started": "2026-12-03T17:55:10Z", "ended": "2026-12-03T18:20:00Z",
        "elapsed_seconds": 1490.0}
     ]},
    {"name": "export", "status": "pending", "attempts": 0, "elapsed_seconds": null,
     "inferred": false, "started": null, "ended": null,
     "outputs": [], "reports": [], "metrics": [], "steps": [], "scheduled_flows": []}
  ],
  "metrics": [{"name": "total_area_um2", "value": 12345.6, "unit": "um2", "stage": "postroute"}],
  "checks": {"drc": {"status": "pass", "violations": 0, "report": "demo.geom.rpt"}},
  "limitations": {
    "dependency_graph": "stage order is a linear sequence ... not a true dependency graph.",
    "config": "the config section is the environment's current declared configuration ...",
    "inferred": "stages[].inferred is true when that stage's status came from the tolerant ... fallback ...",
    "totals_as_of": "run.totals_as_of is this snapshot's own generation time, not a timestamp frozen by the run itself ...",
    "qor": "run.qor is a suggested companion file name, not a path wolf itself wrote anywhere ...",
    "setup": "run.setup is a suggested companion file name ..., not a path wolf itself wrote anywhere ...",
    "step_log_and_invocation": "stages[].steps[].invocation is stage-level, not step-level ..."
  }
}
```

## Fields

| Field | Meaning |
|---|---|
| `generated_at` | ISO-8601 UTC, this snapshot's own generation time -- not frozen by the run, recomputed fresh every call. |
| `run` | Identity: run directory (absolute, the one place an absolute path is legitimate here), environment name, design/process/backend, `flow_sha` (see `docs/DIGEST.md` -- same field, same meaning), `status`/`failed_stage`/`stalled_stage`/`killed_stage` (identical vocabulary and meaning to `wolf status`'s own JSON form, see `docs/man/wolf.1`), `processes[]` (the run's recorded and live processes: `pid`, `tool`, `stage`, `state` -- `running`, `exited`, `failed` or `killed` -- `started`/`ended`, and `exit_code`, `signal`, `cause` (`oom-kill`) and `rss_gib` when known; no paths or command lines), `totals_as_of` (see `limitations.totals_as_of`; `null` when this run has no run-level totals metric at all yet), `qor` (see `limitations.qor` and `docs/QOR.md`; `null` when this run has no `flow.metrics` yet), and `setup` (see `limitations.setup` and `docs/SETUP.md`; `null` when this run has no frozen setup YAML). |
| `config` | The named environment's own **current** declared configuration (sanitized the same way `wolf env describe` sanitizes it -- see `docs/DIGEST.md`'s `wolf.describe/v1` section). `null` when no environment name is resolvable, or it no longer exists -- never an exception. |
| `inputs` | A reshape, not a re-derivation, of this run's own frozen `wolf.resolved.yaml`: sources with checksums, constraints, technology (with its own checksums), and package revisions. |
| `stages[]` | By default, **every** stage this run's own flow plans, in flow order -- one not yet reached shows `status: "pending"` (or `"skipped"` once a later stage has evidence and this one never did), `attempts: 0`, `elapsed_seconds`/`started`/`ended`: `null`, and empty `outputs`/`reports`/`metrics`/`steps`. Pass `--skip-pending` to list only stages/steps with real evidence instead. Each entry is `wolf.digest.json`'s own per-stage fields (status/attempts/elapsed/inferred/log) plus `started`/`ended` (ISO-8601, the real earliest-start/latest-end across the stage's own leaf steps; `ended` stays `null` while any started leaf hasn't finished), `outputs`/`reports` (real files found in `outputs/`/`reports/<stage>/`, attributed by filename/directory convention), `metrics[]` (a small, fixed headline subset -- see `docs/QOR.md`; `[]` for a non-cadence-flowtool backend, or a stage `flow.metrics` has no record for yet), `qor` (the stage's final figures, see below; absent when there are none), `steps[]`, and `scheduled_flows[]`. `elapsed_seconds` is Flowtool's own time for the stage; `started`/`ended` also span the flows the stage scheduled, so a stage whose report flow ran for hours after its last own step ends when that report flow ends. A stage the run's own feature conditions leave out (`enabled:` in the flow YAML) is `skipped` from the start. A stage rerun in the same run directory reports only its latest attempt. A `killed` stage (its process gone without a normal finish, with evidence of how) carries `termination` (`tool`, `pid`, `signal`, `cause`, `ended`), and its `ended` is when the process ended; a `stalled` or `killed` stage's `elapsed_seconds` stops at its last log write. |
| `stages[].scheduled_flows[]` | Flows the stage started with Flowtool's `schedule_flow` (its report flow, typically), in start order: `flow` (the scheduled flow's name), `path` (its canonical path under the scheduling step, e.g. `flow_current.implementation.prects.report_place_subflow.report_place`), `status` (`pending` while queued, then `running`, `succeeded` or `failed`), `started`/`ended` and `elapsed_seconds` (its own first to last recorded step). The same report flow reused by several stages is attributed to each by the scheduling context (Flowtool's `child_of` records and `flow.status.d/<stage>.<subflow>.<flow>`), never by its step paths alone. `[]` for a stage that scheduled nothing, or a non-cadence-flowtool backend. |
| `stages[].qor` | The stage's final figures, the same object `wolf status --json` gives each stage: `area_um2`, `setup_wns_ps`, `setup_tns_ps`, `setup_failing_endpoints`, `hold_wns_ps`, `hold_tns_ps`, `hold_failing_endpoints`, `power_mw`, `drc_violations`. Only the ones the stage reported. For cadence-flowtool, each is the latest design-wide value a step of the stage wrote to `flow.metrics` or `flow.metrics.d/` (the report flow's, when the stage ran one), not counting values carried over from an earlier step or an earlier attempt of a rerun stage; a synthesis stage's area, setup timing and power come from its reports. |
| `stages[].steps[]` | One level of real detail under the stage -- its own direct members, in execution order: `name`, `path` (the real dotted canonical path, cadence-flowtool only), `status` (same succeeded/running/pending/failed/stalled/killed/skipped vocabulary as `stages[].status`, plus `unknown`: a step left without an end record inside a stage that has already ended -- no step stays `running` in a finished stage; a step whose feature condition leaves it out of the run is `skipped`, and a subflow is complete once every member that ran has finished), `started`/`ended` (a subflow's span includes any flow it scheduled), `invocation` (the owning stage's attempt count -- Flowtool retries a whole stage, so every step in it shares it), and `log`: the tool log of the stage's latest attempt (`logs/<stage>.log` for the first, `logs/<stage>.log1`, `.log2`, ... for each retry, falling back to `flowtool.<stage>.log<N>`), or the step's own sub-flow log when Flowtool wrote one (`logs/<stage>.<step>.*.log`). See `limitations.step_log_and_invocation`. `[]` for a backend with no step-detail hook yet. |
| `metrics[]`, `checks` | Identical in shape to `wolf.digest.json`'s own fields -- see `docs/DIGEST.md`. `checks` is run-level, not per-stage (`genus_run_checks` has never recorded a per-stage DRC/LVS result). |
| `limitations` | A permanent part of the schema, not a TODO comment -- states the real boundaries of this document so a consumer never has to guess whether something is an oversight. |

## Never in it

The same guarantees `wolf.digest.json`/`wolf env describe` already make: no
absolute paths other than `run.directory` itself, no library/cell/instance/net
names, no raw secrets, no host or user names.

## Not a dependency graph

`stages[]` is a **linear sequence** -- this run's own real stage order,
each annotated with whichever output/report files its own name matches by
convention. Nothing in wolf records which specific output file fed which
specific later stage as an input; Flowtool's own checkpointing handles
stage-to-stage continuity invisibly to wolf. Building a true dependency DAG
would need either instrumenting every flow step to log its own real file
reads/writes (a flow-file change, and no longer purely read-only/on-demand),
or inferring edges from filenames alone -- a guess dressed up as a fact.
This command ships the honest, scoped answer instead: a real file listing,
clearly labeled as a sequence, not a graph.

## For a human at the terminal

This is an on-demand command, not a file wolf ever writes on its own. Run it
when you want the bundle, and decide where it goes yourself:

```bash
wolf snapshot --run <run-directory> --json > snapshot.json
```

A reader (human or tool) should treat a relative `outputs`/`reports`/`log`
pointer as naming a file inside the same run directory -- wolf never opens
it on the reader's behalf, and never writes an absolute path into the
document.
