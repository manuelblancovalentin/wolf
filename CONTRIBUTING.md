# Contributing to WOLF

Thank you for helping. WOLF is maintained by one person in research time, so small, focused
changes with tests get reviewed fastest.

## Before you start

- **Questions and ideas:** open an [issue](https://github.com/manuelblancovalentin/wolf/issues/new/choose)
  describing what you want to do.
- **Bugs:** open an issue with the output of `wolf --version` and `wolf doctor`.
- **Security problems:** don't open an issue. Follow [SECURITY.md](SECURITY.md).
- **Larger changes:** open an issue first, so we can agree on the behaviour before you write code.

## Development setup

WOLF runs on Linux with Python 3.10 or newer. Bash is required by `wolf run` and `wolf env`.

```bash
git clone https://github.com/manuelblancovalentin/wolf
cd wolf
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff check src tests tools
python -m pytest -q
```

The suite takes several minutes. It uses temporary directories and stub tools and needs no EDA
software, containers or network.

**Never commit proprietary PDK, library or design content**, or names that identify a machine,
a project or a person's home directory. Use synthetic fixtures.

## What a change needs

- **Tests:** a regression test for a bug, and tests for new behaviour. Behaviour of run
  numbering, snapshots, `.latest` links, history and stage selection is pinned by characterization
  tests; add one before changing it.
- **Backend separation:** generic WOLF concerns (environments, runs, provenance, history) stay
  apart from backend-specific ones (Cadence, ORFS).
- **No new runtime dependencies** without discussion.
- **Docs, in the same change:**
  - for behaviour: `CHANGELOG.md` (the draft for the next version, see below) and the relevant
    page in `docs/`;
  - for CLI changes, also `docs/man/wolf.1`, `docs/tldr/wolf.md` and `docs/reference/cli.md`
    (regenerate with `python tools/gen_reference.py`).
- **Terminal output** goes through the `wolf.ui` layer, never raw escape sequences, and honours
  `NO_COLOR`.

## Pull requests

- One topic per pull request, with a description of what changed and why.
- Commit messages: a short imperative subject, then a body explaining the change.
- CI runs ruff and the test suite on Python 3.10 to 3.14. It must pass.
- By contributing, you agree that your contribution is licensed under the project's
  [MIT license](LICENSE).

## Code of conduct

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
