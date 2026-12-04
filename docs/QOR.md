# `wolf snapshot --qor` -- the full per-stage QoR companion

A separate, read-only, on-demand document listing every real, safe QoR
metric a cadence-flowtool run's own `flow.metrics` carries. Kept
separate from `wolf.snapshot/v1` itself (see `docs/SNAPSHOT.md`)
because the full catalog can run into the thousands of records on a
real implementation run -- too much to fold into a document meant to
stay small and cheap to read on every call. `wolf.snapshot/v1`'s own
`stages[].metrics` carries only a small, fixed headline subset; this
document carries everything safe to carry.

Like `wolf snapshot` itself, this writes nothing anywhere -- it only
ever prints to stdout.

```bash
wolf snapshot --run <run-directory> --qor > snapshot.qor.json
```

`null` (with an informational message, not an error) when the run has
no `flow.metrics` yet.

## Where the data actually comes from

Cadence Flowtool's `flow.metrics` carries a top-level `snapshots` list,
one entry per completed stage, each with its own nested `snapshots`
(that stage's real steps) and `metrics` (that step's own real
name/value pairs) -- see `wolf.backend.cadence_metrics`'s module
docstring for the full, confirmed-against-a-real-run shape. A metric's
own dotted name encodes its dimensions directly, e.g.
`timing.setup.wns.path_group:default.analysis_view:av_normal_...`.

## Schema `wolf.qor/v1`

```json
{
  "schema": "wolf.qor/v1",
  "wolf_version": "0.1.9",
  "run_id": "demo.3",
  "environment": "golden",
  "generated_at": "2026-12-03T18:00:00Z",
  "source": {"tool": "cadence-flowtool", "file": "flow.metrics"},
  "stages": [
    {
      "name": "postroute",
      "role": "routing",
      "metrics": [
        {"name": "timing.setup.wns", "kind": "setup", "value": -0.12, "unit": "ns",
         "better": "moreBetter", "tool": "innovus", "tool_version": "21.1",
         "path_group": "default", "analysis_view": "av_typ"},
        {"name": "design.density", "kind": "density", "value": 0.71, "unit": null,
         "better": null, "tool": "innovus", "tool_version": "21.1"}
      ]
    }
  ]
}
```

## Fields

| Field | Meaning |
|---|---|
| `source` | Always `{"tool": "cadence-flowtool", "file": "flow.metrics"}` today -- the one real source this extracts from. |
| `stages[].role` | A heuristic (first matching kind among this stage's own records wins, see `_ROLE_BY_KIND_PRIORITY` in `src/wolf/qor.py`) -- a real, if approximate, signal, not a declared fact; a project's own flow package declaring its stage roles explicitly is the intended longer-term source. `null` when none of this stage's own kinds match. |
| `stages[].metrics[]` | Every real metric record extracted from this stage's own `flow.metrics` subtree. `name` is the metric's base name (tag segments stripped); any tag the name carried (`path_group`, `analysis_view`, `layer`, `skew_group`, `delay_corner`, ...) appears as its own key on the same record. `kind` groups related names (`setup`, `hold`, `electrical`, `area`, `density`, `power`, `congestion`, `design`) -- see `_ALLOWED_METRICS`/`_ALLOWED_PREFIXES`. `unit`/`better` come from Cadence's own embedded `metric_cfgs` catalog (`units`/`cmp`) when it declares them, `null` otherwise -- never guessed. `tool`/`tool_version` are this record's own, or inherited from its nearest ancestor step/stage that declared one. |

## Allowlist, not blocklist

`flow.metrics` carries roughly 800 possible metric names, and at least
one confirmed way for a metric's own *name* to embed a real design
hierarchy instance (`design.area.hinst:cby_5__23_`,
`design.instances.hinst:*`) -- a per-tile physical-design identifier,
not safe to publish. `extract_qor_metrics` (in
`src/wolf/backend/cadence_metrics.py`) only ever emits a metric whose
base name is on a curated, exact-or-prefix allowlist, **and** whose
tags contain none of `hinst`/`inst`/`cell`/`net`/`pin` as a key. A
metric this module doesn't recognize, or that carries one of those
tag keys, is simply left out -- never passed through on a guess. This
mirrors `docs/DIGEST.md`'s own established "closed vocabulary" rule.

## What this document does not have, and why

Three pieces sometimes requested alongside QoR data are deliberately
**not** in this document, because no safe, real source for them exists
in `flow.metrics` today -- not a parsing gap, a data gap:

- **Histograms and floorplan/geometry blobs.** `flow.metrics`'s own
  catalog declares metric names of type `histogram`/`timing_data`/
  `html` (clock transition histograms, setup/hold path details,
  timing-path detail reports) -- but on a real run (confirmed against
  `efpga_fabric.9`) every one of them carries a `null` value. This
  project's flow never invokes whatever report step would populate
  them. Producing this data would need a new Innovus/Tempus flow step
  that reads the live design database and writes it out -- a change to
  the project's own flow package, not something `wolf` can derive from
  an existing run after the fact. Not attempted here; flagged instead
  of guessed.
- **Worst-N timing paths with real start/end points.** Same root
  cause (`timing.setup.paths`/`timing.hold.paths`, type `timing_data`,
  also `null` on a real run) -- and even if populated, a path's own
  start/end points are real flop/pin names, which this project's
  never-leak-instance/net/pin-name rule would require stripping before
  publishing anyway.
- **Per-block area (`blocks_area`).** The only real per-block area
  data `flow.metrics` carries is tagged by real physical instance name
  (`design.area.hinst:<tile>`) -- exactly the leak vector the allowlist
  above excludes by design. Publishing it by block would mean
  publishing the block's own real name.

## Never in it

No library/cell/instance/net/pin name, no absolute path, no host or
user name, no raw secret -- the same guarantees `wolf.snapshot/v1`
makes.
