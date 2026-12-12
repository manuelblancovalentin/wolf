# Compatibility and shared state

WOLF keeps state that outlives a version. This page says what each kind is, where it lives, and
what happens when more than one version of WOLF touches it.

## What WOLF stores

| State | Where | Written by | Format |
|---|---|---|---|
| Configuration | `~/.wolf/config.yaml` | `wolf init`, `wolf config` | `wolf.config/v1` |
| Environments | `~/.wolf/envs/<name>/` | `wolf env ...` | legacy `vars.env` files, or declarative `wolf.environment/v1` |
| Installed packages | `~/.wolf/packages/` | `wolf install` | package manifests, keyed by pinned revision |
| Registries | `~/.wolf/registries/` | `wolf registry` | checkouts of local or Git registries |
| Runs | `<workspace>/<design>/<design>.<process>/<design>.<N>/` | `wolf run` | `wolf.resolved-run/v1` manifest, logs, reports, results |
| Run indexes | next to the runs: `.latest` links, history | `wolf run` | plain files and links |
| Documents on demand | stdout only | `wolf status --json`, `wolf snapshot`, `wolf env describe`, `wolf flow describe`, `wolf catalog` | `wolf.status/v1`, `wolf.snapshot/v1`, `wolf.qor/v1`, `wolf.setup/v1`, `wolf.describe/v1`, `wolf.flow-describe/v1`, `wolf.catalog/v1` |

The human-readable manifests in a run directory are the reproducibility record; WOLF writes no
document anywhere unless a command is documented to.

## Between 0.1.x and 0.2

0.2.0a1 is the first release on PyPI. Earlier versions (the last published one is 0.1.6, a GitHub
release wheel) were installed some other way, and 0.2.0a1 changes how WOLF is packaged and installed
(see [the changelog](../CHANGELOG.md)). No format identifier changed.

- **Can the old and the new version share data?** Environments are shared: `tools/check_dist.py`
  creates one with 0.1.6, upgrades in place, lists and inspects it, creates another with 0.2.0a1, then
  rolls back and lists both. Packages, registries and runs follow the same rules and are not part of
  that check.
- **Can you roll back?** Yes. 0.1.x is not on PyPI, so install the wheel attached to the
  [GitHub release](https://github.com/manuelblancovalentin/wolf/releases) of the version you want
  (for example `v0.1.6`). Nothing 0.2.0a1 wrote needed a migration for 0.1.6 to read it.
- **Removed:** the Bash `auto-setup` handler and the per-process starter files are gone from the
  package. `wolf env auto-setup` is the native command and is unchanged.

## Several versions sharing one state directory

Two versions can run at once, for example during a managed upgrade ([deploy.md](deploy.md)). The rules:

- A run directory is written by the version that started the run, until the run ends. A newer
  version reading it is always safe; its manifest is frozen.
- The next run number is chosen from the directories that exist when a run starts, and the
  directory is created afterwards. Two runs of the same design and process started at the same
  moment, by the same or by different versions, can therefore pick the same number. Start them
  one after the other.
- A release that changes a format will say so first thing in its changelog, bump the schema
  identifier, and state what the previous version can still read. Until then, assume formats are
  stable within a minor version.
- Keep one `WOLF_HOME` per user; do not share one state directory between users.

## Python and operating-system support

Python 3.10 to 3.14, Linux. Dropping a Python version is a changed behaviour and is listed in the
changelog. 0.2 drops 3.9.
