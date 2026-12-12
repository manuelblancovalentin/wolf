# Security policy

## Supported versions

| Version | Supported |
|---|---|
| The newest release | yes: fixes go into the next release |
| Older releases | no: upgrade to the newest |

WOLF is distributed on PyPI as `wolf-eda`. The `wolf` project on PyPI is an unrelated package.

## Reporting a vulnerability

**Don't open a public issue.** Report it privately through GitHub:
[Report a vulnerability](https://github.com/manuelblancovalentin/wolf/security/advisories/new)
(the repository's Security tab, then "Report a vulnerability").

Please include:
- the WOLF version (`wolf --version`) and `wolf doctor` output;
- what an attacker could do, and under which conditions;
- steps to reproduce, ideally with a synthetic example that contains no proprietary data.

You should get an acknowledgement within 7 days. The maintainer works with you on a fix and a
disclosure date, and credits you in the advisory unless you prefer otherwise.

## Scope

WOLF runs as an unprivileged user and orchestrates that user's own flows. In scope:
- a crafted environment, package manifest, registry or run directory making WOLF run code the
  user did not ask for, or read or write outside the paths it was given;
- a package or registry source being installed without the checksums its manifest declares;
- `wolf snapshot` or `wolf env describe` output revealing values their documentation says are
  withheld (library, cell, instance, net or pin names, hostnames, absolute paths);
- the shell integration printed by `wolf shell-init` doing more than it documents.

Out of scope:
- what the user's own flows, scripts and EDA tools do;
- attackers who already have the same user's file access, since environments and runs are plain
  files owned by that user.
