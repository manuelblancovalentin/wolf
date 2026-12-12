# Troubleshooting

Start with `wolf doctor`: it reports Python, Bash, Git, the state directory and the container
runtimes. Paste its output into a bug report.

| Symptom | Likely cause | Fix |
|---|---|---|
| `wolf: command not found` after `pipx install` | pipx's bin directory is not on `PATH` | `pipx ensurepath`, then open a new shell |
| `pip install wolf` installs something else | `wolf` on PyPI is an unrelated package | `pip uninstall wolf`, then `pipx install "wolf-eda==<version>"` |
| `No matching distribution found for wolf-eda` | only pre-releases exist and the install was unpinned | name the exact version: `pipx install "wolf-eda==<version>"` |
| `WOLF's legacy compatibility files could not be located; reinstall WOLF` | a damaged or partial install | reinstall with the same pinned command; `wolf paths` shows where WOLF looks |
| `wolf activate` says it needs the shell integration | the integration is not loaded in this shell | `eval "$(wolf shell-init bash)"` (or `zsh`), or run `wolf init` |
| The prompt shows no `«name»` marker | another prompt manager is drawing it, or the integration is not loaded | see "Active environments" in [CLI](CLI.md); open a new shell after `wolf init` |
| `incomplete WOLF run context; missing ...` | the environment lacks a design, process or workspace | `wolf info <environment>` lists what is missing; `wolf env set` supplies it |
| `unknown WOLF package 'pdk/<name>'` | the package was never installed in this state directory | `wolf install pdk/<name>`; check `WOLF_HOME` is what you expect |
| An ORFS run cannot start a container | no usable Docker or Podman | `wolf doctor` names what it found; `wolf config set container.preferred_runtime podman` |
| A stage still says `running` but nothing moves | the process died | `wolf status` and `wolf monitor` detect a dead process; see the `wolf-monitoring` skill |
| `wolf upgrade` says a newer version exists | it only reports | install that exact version with the command it prints |

Environment variables WOLF reads: `WOLF_HOME` (state directory, mainly for testing),
`WOLF_REGISTRY`, `WOLF_LEGACY_ROOT` (an alternative directory of the bundled runtime files) and
`NO_COLOR`.

If something else goes wrong, open an
[issue](https://github.com/manuelblancovalentin/wolf/issues/new/choose) with `wolf --version`,
`wolf doctor` and the failing command, after removing private paths and names.
