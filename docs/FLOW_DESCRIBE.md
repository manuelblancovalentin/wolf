# `wolf flow describe` -- a flow package's own real stage/step structure

A flow package's own real stage/step structure and each leaf step's
own real Tcl/YAML body, read directly from its installed content --
independent of any particular environment or run. Schema
`wolf.flow-describe/v1`.

Lets an external tool (a project website, a review slide generator)
link a run to its flow's structure through the run's own
`package`/`revision` alone (both already in `wolf.resolved.yaml`,
see `docs/SNAPSHOT.md`), without needing read access to WOLF's package
registry itself. A project publishes this document once per flow
package revision, next to its runs' own snapshots -- `wolf` never
writes it anywhere; it only ever prints to stdout.

```bash
wolf flow describe <package-id> --json > flow.json
wolf flow describe flow/cern-tsmc28-efpga-fabric    # human-readable
```

## Schema `wolf.flow-describe/v1`

```json
{
  "schema": "wolf.flow-describe/v1",
  "package": "flow/cern-tsmc28-efpga-fabric",
  "revision": "cern-v5.0.0-wolf-adapter",
  "description": "CERN TSMC28 eFPGA fabric flow",
  "backend": "cadence-flowtool",
  "technology": null,
  "stages": [
    {
      "name": "prects",
      "path": "flow_current.implementation.prects",
      "steps": [
        {"id": "flow_current.implementation.prects.block_start", "name": "block_start",
         "description": null, "definition": "{\n    ...\n}", "truncated": false},
        {"id": "flow_current.implementation.prects.cts_manage_skew_groups",
         "name": "cts_manage_skew_groups", "description": null,
         "definition": null, "truncated": false, "withheld": "design-hierarchy-reference"}
      ]
    }
  ]
}
```

## Fields

| Field | Meaning |
|---|---|
| `revision` | WOLF's package model has no multi-revision history per package id -- only one currently-pinned revision at a time. This describes that current pin; `revision` is how a consumer confirms which one. There is no way to describe an older, no-longer-pinned revision. |
| `stages[]` | This package's own real stage order, derived the same way a run's own frozen flow snapshot is (`_flow_structure_from`/`derive_stage_order`, shared with `wolf.backend.cadence_genus`) -- reused at the package's own installed content, not a run's frozen copy. |
| `stages[].steps[]` | Recursive: a container member has its own nested `steps[]` and no `definition`; a leaf step has `definition` (its real Tcl body, truncated past a few hundred lines -- see `truncated`) instead. |
| `description` | Always `null` today. No real convention for a per-step description, inputs, outputs, or options exists in either a bundled Tcl flow or a YAML-native project flow -- only a generic `# STEP <name>` comment banner, not worth extracting. A genuine, documented gap, not a guess. |
| `definition` | A leaf step's real Tcl (or YAML) body, verbatim, up to `truncated`'s cutoff -- **except** when `withheld` is set (see below), where it is `null` instead. |
| `enabled` | Present only on a stage or step the flow YAML gives an `enabled:` feature condition (e.g. `"tmr_design"`, `"!report_none && report_inline"`), verbatim. The step is listed either way: this document describes the package, not a run, so whether a run includes it depends on that run's enabled features (`wolf status`/`wolf snapshot` evaluate it per run). |
| `withheld` | Present only when a leaf step's own body was found to contain something that looks like a real design hierarchy instance/pin path (a `/`-joined chain of identifier-like segments) -- the whole body is withheld, not redacted. A regex can't safely edit Tcl without risking either a leak slipping through or broken syntax, so the safer move is to omit the body and say why. Confirmed real: this project's own `cts_manage_skew_groups` step embeds an illustrative example referencing real clock-tree instance/pin names. |

## Never in it

No absolute filesystem path (the package's own installed content
path never appears), no host or user name. A withheld step's body is
never partially shown.
