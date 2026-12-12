# Installing WOLF

WOLF is published on PyPI as **`wolf-eda`** and installs a command named `wolf`.

> **The `wolf` project on PyPI is a different, unrelated package.** Never run
> `pip install wolf`. Always name `wolf-eda`.

## Requirements

| Needs | Why | Check |
|---|---|---|
| Linux, Python 3.10 to 3.14 | the CLI | `python3 --version` |
| Bash | `wolf run` and `wolf env` run the Bash runner | `bash --version` |
| Docker or Podman | the ORFS backend runs in a container (optional) | `docker --version`, `podman --version` |
| Cadence Flowtool, Genus, Innovus | only for the Cadence backend (optional) | provided by your site |
| Git | package registries (optional) | `git --version` |

`wolf doctor` reports each of these, and is what to paste into a bug report.

## Which command do I use?

While only pre-releases exist, **every instruction pins the exact version**.
An unpinned install ignores pre-releases, and `pipx upgrade` only moves to final
releases. To change version, run the install command again with the new version.

| I want | Command |
|---|---|
| WOLF for myself | `pipx install "wolf-eda==0.2.0a1"` |
| WOLF for every user of this machine | `sudo pipx install --global "wolf-eda==0.2.0a1"` |
| WOLF on a server, one version at a time | [Managed profile](deploy.md) |
| WOLF inside a project's virtual environment | `pip install "wolf-eda==0.2.0a1"` |
| To know whether a newer release exists | `wolf upgrade` (reports only, never installs) |

## 1. Personal

```bash
pipx install "wolf-eda==0.2.0a1"      # or: uv tool install "wolf-eda==0.2.0a1"
wolf --version
wolf doctor
```

Upgrade or roll back by installing the version you want:

```bash
pipx install --force "wolf-eda==<version>"
```

Remove it with `pipx uninstall wolf-eda`. Your environments, packages and runs live
in `~/.wolf` (see [Configuration](CONFIGURATION.md)) and in your workspaces; removing
the program leaves them alone.

## 2. Global (one version for the whole machine)

With pipx 1.5 or newer:

```bash
sudo pipx install --global "wolf-eda==0.2.0a1"
sudo pipx install --global --force "wolf-eda==<version>"   # change version or roll back
```

## 3. Managed (an administrator decides when a version becomes the default)

Versioned, locked, pinned and switched by a link: see [deploy.md](deploy.md).

## Shell integration

`wolf activate` and `wolf deactivate` change the current shell, which a command cannot
do by itself. The installed `wolf` prints the shell code, and you evaluate it:

```bash
eval "$(wolf shell-init bash)"     # or zsh
```

`wolf init` offers to add that line to `~/.bashrc` or `~/.zshrc`, after asking, and
rewrites an older block that sourced a file by path. To remove it, delete the block
between the `WOLF shell integration` marker lines. For a whole machine, an
administrator can put the same `eval` line in `/etc/profile.d/wolf.sh`; shells that
are already open pick it up the next time they start.

The code `wolf shell-init` prints calls the command that printed it by its full
path, so a shell follows the version you asked for.

## Man page and quick reference

The wheel installs `share/man/man1/wolf.1`, the quick-reference page
(`share/wolf/tldr/wolf.md`) and the agent skills (`share/wolf/skills`). `wolf paths`
prints where, and pipx links man pages into its own man directory.

## Verifying a download

```bash
pip download --no-deps "wolf-eda==0.2.0a1" -d /tmp/wolf-download
sha256sum /tmp/wolf-download/*.whl
```

Compare the hash with the one PyPI shows for that file, and with the `SHA256SUMS`
attached to the matching GitHub release.

## From the old installer

Releases before the formal process were installed from a wheel attached to a GitHub
release, or with a shell installer (`wolf-latest-Linux-x86_64.sh`). That installer no
longer installs anything: it prints the pipx command and exits. To move over:

1. `pip uninstall wolf-eda` in the Python environment that had it (or
   `conda remove wolf-eda`), and remove any `source .../shell/wolf.bash` line from your
   startup file.
2. Install with pipx as above, then run `wolf init` to add the one-line integration.
3. Your data stays where it was. See [compatibility](compatibility.md).

`wolf doctor` reports the Python, the state directory and whether the shell integration
is installed. The GitHub releases `v0.1.0` to `v0.1.6` predate the formal process: their
wheels were built locally and are not on PyPI. To go back to one, install its wheel from the
release page, for example `pipx install --force ./wolf_eda-0.1.6-py3-none-any.whl`.

## Installing unreleased work

From a clone: `pip install -e '.[dev]'`. From GitHub, pin a full 40-character commit
hash, never a branch name:

```bash
pipx install "git+https://github.com/manuelblancovalentin/wolf@<40-character-commit-hash>"
```
