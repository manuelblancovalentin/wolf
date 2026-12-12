"""Where the files WOLF ships with itself live.

The Bash runner, the bundled flow scripts, the package registry and the
shell integration are plain files, not Python modules. Every place that
needs one asks here, so there is a single list of locations to search:

1. `WOLF_LEGACY_ROOT`, an explicit override (a directory laid out like the
   bundled data: `bin/`, `flows/`, `registry/`, `shell/`, `templates/`).
2. `wolf/_data` inside the installed package (the normal case).
3. The top of a source checkout, for a tree that has not been moved yet.
4. `<prefix>/share/wolf`, the location of older wheels.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Iterator, Optional


def _candidates() -> Iterator[Path]:
    configured = os.environ.get("WOLF_LEGACY_ROOT")
    if configured:
        yield Path(configured).expanduser()
    yield Path(__file__).resolve().parent / "_data"
    yield Path(__file__).resolve().parents[2]
    yield Path(sys.prefix) / "share" / "wolf"


def data_root(marker: str) -> Optional[Path]:
    """The first location that contains `marker` (a path below the root,
    for example `bin/wolf.env`), or None."""
    for candidate in _candidates():
        if (candidate / marker).exists():
            return candidate.resolve()
    return None


def data_path(relative: str) -> Optional[Path]:
    """The bundled file or directory at `relative`, or None."""
    root = data_root(relative)
    return None if root is None else root / relative
