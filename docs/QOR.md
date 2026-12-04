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
  "wolf_version": "0.1.10",
  "run_id": "demo.3",
  "environment": "golden",
  "generated_at": "2026-12-03T18:00:00Z",
  "source": {"tool": "cadence-flowtool", "file": "flow.metrics"},
  "design_names": false,
  "stages": [
    {
      "name": "postroute",
      "role": "routing",
      "metrics": [
        {"name": "timing.setup.wns", "kind": "setup", "value": -0.12, "unit": "ns",
         "better": "moreBetter", "tool": "innovus", "tool_version": "21.1",
         "path_group": "default", "analysis_view": "av_typ"}
      ],
      "histograms": [
        {"name": "timing.hold.histogram", "series": "clk", "clock": "clk", "unit": "ns",
         "step": "block.implementation.postroute.report_postroute",
         "bins": [{"label": -0.05, "count": 0}, {"label": 0.0, "count": 12}]},
        {"name": "clock.transition.primary_half_corner.data.histogram", "series": "Under Target",
         "target": 0.1, "unit": "ns", "step": "...", "bins": [{"label": 0.02, "count": 40}]}
      ],
      "geometry": {
        "die": [0.0, 0.0, 120.0, 80.0],
        "boundary": [[0.0, 0.0], [120.0, 0.0], [120.0, 80.0], [0.0, 80.0]],
        "ports": [[0.0, 10.5]],
        "drc": [{"type": "routing", "rect": [10.0, 10.0, 10.2, 10.4]}],
        "hotspots": [{"rank": 1, "score": 3.5, "rect": [40.0, 40.0, 44.0, 44.0]}],
        "truncated": 0
      },
      "paths": [
        {"check_type": "setup", "slack": -0.12, "unit": "ns", "path_group": "default",
         "view": "av_typ", "launch_clock": "clk", "capture_clock": "clk", "depth": 14}
      ],
      "layout": null,
      "unparsed": []
    }
  ]
}
```

## Fields

| Field | Meaning |
|---|---|
| `source` | Always `{"tool": "cadence-flowtool", "file": "flow.metrics"}` today -- the one real source this extracts from. |
| `design_names` | `true` only when `--with-design-names` was passed (see below). |
| `stages[]` | One entry for every stage that has metrics, structured detail, or a layout summary. |
| `stages[].role` | A heuristic (first matching kind among this stage's own records wins, see `_ROLE_BY_KIND_PRIORITY` in `src/wolf/qor.py`) -- a real, if approximate, signal, not a declared fact; a project's own flow package declaring its stage roles explicitly is the intended longer-term source. `null` when none of this stage's own kinds match. |
| `stages[].metrics[]` | Every real metric record extracted from this stage's own `flow.metrics` subtree. `name` is the metric's base name (tag segments stripped); any tag the name carried (`path_group`, `analysis_view`, `layer`, `skew_group`, `delay_corner`, ...) appears as its own key on the same record. `kind` groups related names (`setup`, `hold`, `electrical`, `area`, `density`, `power`, `congestion`, `design`) -- see `_ALLOWED_METRICS`/`_ALLOWED_PREFIXES`. `unit`/`better` come from Cadence's own embedded `metric_cfgs` catalog (`units`/`cmp`) when it declares them, `null` otherwise -- never guessed. `tool`/`tool_version` are this record's own, or inherited from its nearest ancestor step/stage that declared one. |
| `stages[].histograms[]` | One record per histogram series: `name` (the metric's base name), `series`, `unit` (from the axis caption, or the target's own unit), `bins[]` (`label` = the bin's own label, `count`), `step` (the step that recorded it), plus `clock` (timing histograms whose series are clocks), `view` (`*.views` histograms, whose series are analysis views), `target` (clock-transition histograms, whose series are "Over Target"/"Under Target"), and any `path_group`/`analysis_view` tag. `[]` when the stage has none. |
| `stages[].geometry` | The stage's layout plot data: `die` (x1,y1,x2,y2), `boundary` (polygon points), `ports` (points), `drc[]` (`type` = the violation category, `rect`), `hotspots[]` (`rank`, `score`, `rect`). Microns, rounded to 0.01. At most 20,000 shapes per stage, kept in priority order hotspots, drc, boundary points, ports; `truncated` counts what was left out. `null` when the stage has no plot data. |
| `stages[].paths[]` | The worst 20 paths per check type (`setup`, `hold`, ...), worst slack first: `check_type`, `slack`/`unit`, `path_group`, `view`, `launch_clock`, `capture_clock`, `depth`. The untagged `timing.<check>.paths` list is used when the stage has one (it already spans every path group); path-group subsets only when it does not. |
| `stages[].layout` | The stage's `wolf.layout.<stage>.json` (see "Layout summary" below), with `file` naming it, or `null`. |
| `stages[].unparsed[]` | Every detail entry that could not be read, as `{kind, name, reason}` (`kind` is `histogram`/`imageplot`/`timing_data`, or `null` when the referenced entry does not exist) -- reported, never guessed at or silently dropped. |
| `stages[].blocks_area` | Only with `--with-design-names`, see below. |

## Where the structured detail comes from

Histograms, layout plots and timing paths are not metric values. A metric
such as `timing.hold.histogram`, `design.floorplan.image` or
`timing.setup.paths` carries only a reference, `{"metadata": {"id":
"<uuid>"}, "name": ...}`, into `flow.metrics`'s own top-level `metadata`
object, keyed by type (`histogram`, `imageplot`, `timing_data`) and then
by uuid. Earlier versions of this document said this data was `null` in
`flow.metrics`; that was wrong -- the values live in `metadata`, and on a
real implementation run every entry is populated and referenced.

When a stage references the same metric from several steps, its last
reference wins, so a stage reports its own final state.

- **`histogram`** entries are Tcl dict text (`labels`, `series`, axis
  captions), read with a real Tcl list parser (`src/wolf/tcl_list.py`),
  not regular expressions.
- **`imageplot`** entries are Tcl dicts of layers whose `data` is a
  compact shape string: a letter, then comma-separated numbers, with `v*n`
  meaning `v` repeated `n` times. `B`/`P` are read as rectangles
  (x1,y1,x2,y2), `G` as a polygon's points, `C` as x,y,radius (the centre
  is kept). These meanings are **inferred** from real data, not taken from
  Cadence documentation; an entry that does not fit them goes to
  `unparsed` with the reason.
- **`timing_data`** entries are JSON path lists. A path's `pins` list
  (pin and library cell names) is never emitted.

## `--with-design-names`

Off by default; without it the document is exactly as described above,
and no instance, block, pin or cell name appears anywhere in it. With it
(`wolf snapshot --run <dir> --qor --with-design-names`):

- `stages[].blocks_area` -- `{"rows": [{"name", "area", "instances"}],
  "truncated": n}`: the stage's per-hierarchy-block area and instance
  count (`design.area.hinst:<block>`/`design.instances.hinst:<block>`),
  blocks in the top three hierarchy levels only, largest area first, at
  most 300 rows; `truncated` counts the blocks left out.
- `stages[].paths[]` gain `start`/`end` (the path's real begin and end
  points).
- Other metrics tagged by hierarchy instance are emitted, with that tag
  as an `hinst` key.
- `stages[].layout.blocks[]` keep their `name`.
- The document says `"design_names": true`.

Passing `--with-design-names` without `--qor` is an error.

## Layout summary (opt-in, untested)

`flow.metrics` has no placement-density grid and no per-block outline.
An environment can ask for both with an extra step WOLF runs **after**
each successful stage:

```yaml
# wolf.yaml of an environment
backend:
  cadence-flowtool:
    layout_summary: true          # every stage after floorplan with a saved database
    # layout_summary: [route, postroute]   # or only these stages
```

**This step is untested.** Its script,
`share/wolf/flows/layout-summary/layout_summary.tcl`, has not yet been run
in a live Innovus session; its own logic has been checked under `tclsh`
with the Innovus commands stubbed out, but the Innovus queries it makes
(`read_db`, `get_db current_design .bbox`/`.core_bbox`, `get_db insts`
with `.name`/`.bbox`/`.area`) are unverified. Enable it on a short test run
first.

How it runs, and why it cannot affect a run that does not enable it:

- It is not part of the flow. After a stage succeeds and has left
  `dbs/<stage>.enc`, WOLF starts a separate `innovus -stylus -no_gui
  -batch` process in the run directory that reads that database and
  writes `wolf.layout.<stage>.json` next to `flow.metrics` (log:
  `logs/wolf.layout.<stage>.log*`). Each one checks out an Innovus
  license for its duration.
- A failure (no database, no `innovus` on `PATH`, a non-zero exit, no
  output) is printed and the run continues; the step never fails a run.
- With the setting absent or `false`, nothing runs and nothing about the
  run changes -- same `flow_sha`, same stage list, same files. When it is
  enabled, `wolf.resolved.yaml` records `execution.layout_summary`
  (stages, script checksum, `status: untested`).

`wolf.layout.<stage>.json` (schema `wolf.layout-summary/v1`):

```json
{
  "schema": "wolf.layout-summary/v1",
  "stage": "route",
  "die": [0.0, 0.0, 120.0, 80.0],
  "core": [5.0, 5.0, 115.0, 75.0],
  "density": {"bins": 32, "bin_width": 3.75, "bin_height": 2.5,
              "excludes_physical_only": true, "rows": [[0.61, 0.58], [0.0, 0.7]]},
  "blocks": [{"name": "blk_a", "instances": 1234, "rect": [10.0, 10.0, 60.0, 40.0]}],
  "errors": []
}
```

`density.rows[0]` is the bottom row of the die; each value is the placed
cell area whose centre falls in that bin, divided by the bin's area.
`blocks[]` are the top-level hierarchy blocks (the first segment of
instance names) with their instance count and bounding box. `errors` lists
every query that failed, instead of aborting. `wolf snapshot --qor` reads
these files when they exist and puts each under its stage's `layout`,
dropping block `name`s unless `--with-design-names` is given.

A congestion grid is not produced: there is no confirmed Innovus query
for it to rely on, and `geometry.hotspots` already carries the routing
hotspots Innovus itself recorded.

## Allowlist, not blocklist

`flow.metrics` carries roughly 800 possible metric names, and at least
one confirmed way for a metric's own *name* to embed a real design
hierarchy instance (`design.area.hinst:cby_5__23_`,
`design.instances.hinst:*`) -- a per-tile physical-design identifier,
not safe to publish. `extract_qor_metrics` (in
`src/wolf/backend/cadence_metrics.py`) only ever emits a metric whose
base name is on a curated, exact-or-prefix allowlist, **and** whose
tags contain none of `hinst`/`inst`/`cell`/`net`/`pin` as a key
(`hinst` is let through only with `--with-design-names`). A
metric this module doesn't recognize, or that carries one of those
tag keys, is simply left out -- never passed through on a guess. This
mirrors `docs/DIGEST.md`'s own established "closed vocabulary" rule.

## What this document does not have

- **A congestion grid** -- see "Layout summary" above.
- **A density grid or block outlines** unless the environment enabled the
  opt-in layout summary and the run has produced `wolf.layout.<stage>.json`.
- **A path's pins and library cells** -- never emitted, with or without
  `--with-design-names`.

## Never in it

Without `--with-design-names`: no library/cell/instance/net/pin name,
no absolute path, no host or user name, no raw secret -- the same
guarantees `wolf.snapshot/v1` makes. Clock, path-group and analysis-view
names are kept: they are constraint names, already carried as metric tags.
With `--with-design-names`, hierarchy block names and path start/end
points are added (see above) -- nothing else changes.
