# Design notes

How WOLF is put together and what must stay true. The target architecture, with the resolver,
backend and executor in detail, is in [ARCHITECTURE.md](ARCHITECTURE.md); this page is the short
version a contributor needs before changing behaviour, and the list of invariants the tests pin.

## Layers

| Layer | Owns | Does not own |
|---|---|---|
| Environment and resolver | named, mutable, optionally partial profiles; resolving one into a complete, unambiguous run context | any backend's native configuration |
| Run lifecycle | numbered run directories, `.latest` links, the frozen `wolf.resolved.yaml`, snapshots, history, stage results | how a stage executes |
| Backend (`cadence-flowtool`, `orfs`) | dependency checks, generating native configuration, stage discovery, invocation, interpreting results | the run lifecycle |
| Executor | where the backend's tools run (native, or in a container) | what they run |
| CLI and UI | commands, the shared Rich-backed output layer (`wolf.ui`), shell integration | state |

The Bash runner (`wolf env create/remove/set`, `wolf run`) is the original implementation. It ships
unchanged inside the package under `wolf/_data`, and the Python CLI reaches it through `wolf.legacy`.
Everything else is Python.

## Invariants

1. **Execution location does not define experiment location.** Workspace, run, source, technology,
   flow and backend paths come from the selected environment and explicit inputs, never from the
   caller's current directory.
2. **A run uses a complete resolved context.** An environment may be partial; a run is not.
3. **Backend identity is explicit in every resolved run**, and is separate from the executor.
4. **Runs are numbered and never overwritten.** Run numbers, snapshot retention, `.latest` links,
   history and stage selection are pinned by characterization tests; add one before changing them.
5. **Human-readable manifests are the reproducibility record.** An index of executions, stages and
   metrics may exist, but it never is the only provenance.
6. **Provenance and results are separate.** `wolf.resolved.yaml` is immutable configuration; stage
   status and metrics are mutable execution state.
7. **Documents WOLF prints never leak names.** `wolf snapshot` and `wolf env describe` withhold
   library, cell, instance, net and pin names, hostnames and absolute paths (see [SNAPSHOT.md](SNAPSHOT.md)).
8. **No proprietary content in the repository.** Process and library collateral stay on the user's
   machine and are referenced, never copied.
9. **User values are data.** Nothing a user provides is interpreted as terminal markup or shell code.

## On-disk formats

See [compatibility.md](compatibility.md) for the table of what lives where and who reads it. The
schema identifiers WOLF writes are `wolf.config/v1`, `wolf.environment/v1`, `wolf.resolved-run/v1`,
`wolf.status/v1`, `wolf.snapshot/v1`, `wolf.qor/v1`, `wolf.setup/v1`, `wolf.describe/v1`,
`wolf.flow-describe/v1`, `wolf.catalog/v1`, `wolf.layout-summary/v1` and `wolf.digest/v1`. A change to
one is a new version of its identifier, listed in the changelog.

## Where files are found

The runtime files (the Bash runner, the built-in flow, the registry and the shell integrations) are
package data under `wolf/_data`. `wolf.resources` is the only module that locates them; it searches
`WOLF_LEGACY_ROOT`, the installed package, the source tree and `<prefix>/share/wolf`, in that order.
`wolf paths` prints the result, and `wolf doctor` checks it.
