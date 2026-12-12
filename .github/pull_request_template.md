## What and why

<!-- What does this change, and what problem does it solve? Link the issue: "Fixes #123". -->

## How it was tested

<!-- New or changed tests, and anything checked by hand (Python version, backend). -->

## Checklist

- [ ] `ruff check src tests tools` and `python -m pytest -q` pass locally.
- [ ] Tests cover the change (a regression test for a bug).
- [ ] `CHANGELOG.md` is updated.
- [ ] User-visible behaviour is documented: README, `docs/`, `docs/man/wolf.1`, `docs/tldr/wolf.md`,
      and `docs/reference/` regenerated if the CLI changed.
- [ ] No proprietary content, and no private paths, hostnames or names in code, tests or docs.
