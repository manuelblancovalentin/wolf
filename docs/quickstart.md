# Quick start

This tour runs offline, in a throw-away state directory, and needs no EDA software or
container. Every command in the code blocks below is run as written by the test suite.

```bash
export WOLF_HOME="$(mktemp -d)"
wolf --version
wolf doctor
wolf env create demo
wolf env list
wolf info demo
wolf backend list
wolf catalog --json
```

What you should see:

- `wolf doctor` lists your Python, Bash, Git, the state directory under `$WOLF_HOME` and the
  container runtimes it can find.
- `wolf env list` prints `demo`: a named, initially empty configuration profile.
- `wolf info demo` says the environment is partial and that remaining run inputs must be
  supplied: a run needs a complete, unambiguous context, so WOLF refuses to guess.
- `wolf backend list` shows `cadence-flowtool` and `orfs`.
- `wolf catalog --json` prints WOLF's catalog of concepts as machine-readable JSON.

## Next: a real run

The open-source flow needs network access once and Docker or Podman. Follow
[the Ibex/ASAP7 example](../examples/ibex-asap7-orfs/README.md):

```text
wolf install flow/orfs
wolf install rtl/ibex
wolf install pdk/asap7
wolf env create ibex-asap7 --from examples/ibex-asap7-orfs/wolf.yaml
wolf activate ibex-asap7
wolf run --plan
wolf run -y
wolf status
```

`wolf run --plan` prints the resolved run without executing it. A run allocates a numbered
directory (`<workspace>/ibex/ibex.asap7/ibex.1/`), freezes `wolf.resolved.yaml` into it and
moves the `.latest` links. `wolf status` reports the stages; `wolf monitor` shows them live.
