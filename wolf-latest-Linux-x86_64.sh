#!/bin/sh
# This installer has been retired. WOLF is a Python package, installed with pipx.
cat >&2 <<'MESSAGE'
wolf-latest-Linux-x86_64.sh no longer installs anything.

Install WOLF for yourself with pipx (Python 3.10 or newer):

    pipx install "wolf-eda==0.2.0a1"

The distribution is named wolf-eda; "wolf" on PyPI is a different project.
A pre-release is installed by naming its exact version, as above.
MESSAGE
exit 1
