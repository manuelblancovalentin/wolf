"""Report whether a newer `wolf-eda` release exists on PyPI.

WOLF never installs or replaces itself: an installed version belongs to
whoever installed it (a user with pipx, or an administrator who keeps one
environment per version), and replacing files under running work is
exactly what that arrangement avoids. This module only compares versions
and builds the command to run. The network call goes through a seam
(`fetch_pypi_releases`) so tests never touch the real network.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable, NamedTuple, Optional

from wolf import __version__

PYPI_PROJECT = "wolf-eda"
PYPI_URL = f"https://pypi.org/pypi/{PYPI_PROJECT}/json"
_TIMEOUT_SECONDS = 10

# The only version forms WOLF publishes: X.Y.Z, X.Y.ZaN, X.Y.ZbN, X.Y.ZrcN.
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_PHASE = {"a": 0, "b": 1, "rc": 2, None: 3}


class UpgradeError(ValueError):
    pass


class UpgradeReport(NamedTuple):
    installed: str
    latest: str
    is_newer: bool


def parse_version(value: str) -> Optional[tuple[int, int, int, int, int]]:
    """A sortable key for a published version, or None for any other
    form (a development build, say), which is never offered."""
    match = _VERSION.match(value.strip())
    if match is None:
        return None
    major, minor, patch, phase, number = match.groups()
    return int(major), int(minor), int(patch), _PHASE[phase], int(number or 0)


def _default_fetch_pypi_releases(url: str = PYPI_URL) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            payload = response.read().decode("utf-8")
    except urllib.error.URLError as error:
        raise UpgradeError(f"cannot reach {url}: {error}") from error
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as error:
        raise UpgradeError(f"invalid response from {url}: {error}") from error
    if not isinstance(data, dict):
        raise UpgradeError(f"invalid response from {url}: expected a JSON object")
    return data


def _available_versions(data: dict[str, Any]) -> list[str]:
    """Versions with at least one file that is not yanked."""
    releases = data.get("releases")
    if not isinstance(releases, dict):
        raise UpgradeError(f"invalid response from {PYPI_URL}: no release list")
    available = []
    for version, files in releases.items():
        if not isinstance(files, list):
            continue
        if any(isinstance(entry, dict) and not entry.get("yanked") for entry in files):
            available.append(str(version))
    return available


def check_latest(
    *, fetch_pypi_releases: Callable[[], dict[str, Any]] = _default_fetch_pypi_releases,
    installed: str = __version__,
) -> UpgradeReport:
    """The newest published version this install would move to. A final
    release is only compared with final releases, as pip does; an
    install of a pre-release is also offered newer pre-releases."""
    installed_key = parse_version(installed)
    candidates = []
    for version in _available_versions(fetch_pypi_releases()):
        key = parse_version(version)
        if key is None:
            continue
        if installed_key is not None and installed_key[3] == 3 and key[3] != 3:
            continue
        candidates.append((key, version))
    if not candidates:
        raise UpgradeError(f"{PYPI_PROJECT} has no release this install could move to on PyPI")
    key, latest = max(candidates)
    return UpgradeReport(installed, latest, installed_key is None or key > installed_key)


def install_commands(version: str) -> tuple[str, str]:
    """The commands that install exactly `version`, for a pipx install
    and for a plain pip environment."""
    return (
        f'pipx install --force "{PYPI_PROJECT}=={version}"',
        f'python3 -m pip install "{PYPI_PROJECT}=={version}"',
    )
