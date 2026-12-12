#!/usr/bin/env python3
"""Build WOLF's distribution files and check what users would actually install. Linux only.

    python tools/check_dist.py [--python PY]... [--previous-wheel WHL] [--work DIR] [--keep]

Everything happens in a throw-away work directory outside the source tree (state directories,
a fake HOME, virtual environments, pipx homes): nothing is installed for the user and no real
state is touched. Network access is needed for the build tools and dependencies (from PyPI) only.

1. Build the wheel and sdist (``python -m build``), ``twine check --strict``, inspect their files and
   metadata, scan the wheel for private paths and addresses, print SHA-256.
2. For each interpreter given and each artifact: install it alone into an empty venv and run the
   release smoke test from outside the source tree (version, import path, doctor, every bundled
   location, shell integration, an environment created through the Bash runner, every --help).
3. ``pipx install`` of the wheel in a home of its own, and that the man page is linked.
4. With ``--previous-wheel`` (an earlier release): the state directory the older version wrote is read
   by the new one, and the older version still reads it after the new one has been used (rollback).

Writes ``report.json`` and ``report.md`` in the work directory; exits 1 if anything failed.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS: list[dict] = []

# the same classes of private material tests/test_docs.py refuses in tracked files
PRIVATE = re.compile(r"/home/(?!you\b|user\b)[a-z]|/Users/[a-z]|/mnt/raid|/asic/|/projects/|@gmail\.|"
                     r"rebuild-wolf|PLACEHOLDER_REMOVE", re.I)


def record(check: str, ok: bool | None, detail: str = "", **ctx) -> bool:
    status = "pass" if ok else ("untested" if ok is None else "FAIL")
    RESULTS.append({"check": check, "status": status, "detail": detail[-600:], **ctx})
    where = " ".join(f"{k}={v}" for k, v in ctx.items())
    print(f"  [{status:8}] {check}  {where}  {detail.splitlines()[0][:140] if detail else ''}", flush=True)
    return bool(ok)


def run(cmd, *, env=None, cwd=None, timeout=900, check=False) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, cmd))} -> {r.returncode}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return r


def clean_env(**extra) -> dict:
    """The caller's environment without anything that would leak the source tree or a venv in."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME", "PIP_REQUIRE_VIRTUALENV", "WOLF_HOME",
                        "WOLF_LEGACY_ROOT", "WOLF_REGISTRY", "CONDA_PREFIX")}
    env["PYTHONNOUSERSITE"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["NO_COLOR"] = "1"
    env.update(extra)
    return env


def venv(path: str, python: str, *pkgs: str, env=None) -> str:
    run([python, "-m", "venv", path], check=True, env=env)
    py = os.path.join(path, "bin", "python")
    if pkgs:
        run([py, "-m", "pip", "install", "-q", *pkgs], check=True, env=env, timeout=1200)
    return py


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_sha() -> str:
    r = run(["git", "-C", ROOT, "rev-parse", "HEAD"])
    dirty = run(["git", "-C", ROOT, "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    return r.stdout.strip() + ("+dirty" if dirty else "")


def release_check():
    spec = importlib.util.spec_from_file_location("release_check", os.path.join(ROOT, "tools", "release_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def py_version(py: str) -> str:
    return run([py, "-c", "import platform; print(platform.python_version())"], check=True).stdout.strip()


# --------------------------------------------------------------------------- 1. build and inspect


def build(work: str, tools_py: str) -> tuple[str, str]:
    out = os.path.join(work, "dist")
    run([tools_py, "-m", "build", "--outdir", out, ROOT], check=True, env=clean_env(), timeout=1200)
    whl = next(os.path.join(out, f) for f in os.listdir(out) if f.endswith(".whl"))
    sdist = next(os.path.join(out, f) for f in os.listdir(out) if f.endswith(".tar.gz"))
    return whl, sdist


def inspect_artifacts(whl: str, sdist: str, tools_py: str, version: str) -> dict:
    r = run([tools_py, "-m", "twine", "check", "--strict", whl, sdist], env=clean_env())
    record("twine check --strict", r.returncode == 0, re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr).replace(
        os.path.dirname(whl) + "/", ""))
    z = zipfile.ZipFile(whl)
    names = z.namelist()
    di, data = f"wolf_eda-{version}.dist-info", f"wolf_eda-{version}.data/data"
    skills = os.path.join(ROOT, "skills")
    need = ["wolf/__init__.py", "wolf/cli.py", "wolf/resources.py",
            "wolf/_data/bin/wolf.run", "wolf/_data/bin/wolf.env", "wolf/_data/bin/defs",
            "wolf/_data/shell/wolf.bash", "wolf/_data/shell/wolf.zsh",
            "wolf/_data/flows/cadence-genus/common_flows.tcl",
            f"{di}/METADATA", f"{di}/entry_points.txt", f"{di}/licenses/LICENSE",
            f"{data}/share/man/man1/wolf.1", f"{data}/share/wolf/tldr/wolf.md"] + [
        f"{data}/share/wolf/skills/{k}/SKILL.md" for k in sorted(os.listdir(skills))
        if os.path.isdir(os.path.join(skills, k))]
    missing = [n for n in need if n not in names]
    junk = [n for n in names if re.search(r"(__pycache__|\.pyc$|^tests/|\.claude|\.github|AGENTS\.md)", n)]
    record("wheel contents", not missing and not junk, f"missing={missing} junk={junk}; {len(names)} files")
    private = []
    for n in names:
        if n.endswith((".py", ".sh", ".tcl", ".md", ".yaml", ".yml", ".1", ".json", ".jsonl", "wolf.env", "wolf.run",
                       "defs", "METADATA", ".template", ".bash", ".zsh")):
            for number, line in enumerate(z.read(n).decode("utf-8", "replace").splitlines(), 1):
                if PRIVATE.search(line):
                    private.append(f"{n}:{number}")
    record("wheel holds no private path or address", not private, ", ".join(private[:6]))
    meta = z.read(f"{di}/METADATA").decode()
    fields: dict[str, list[str]] = {}
    for line in meta.split("\n\n", 1)[0].splitlines():
        if ": " in line:
            k, v = line.split(": ", 1)
            fields.setdefault(k, []).append(v)
    problems = []
    for k, want in (("Name", "wolf-eda"), ("Version", version), ("Requires-Python", ">=3.10"),
                    ("License-Expression", "MIT")):
        if fields.get(k, [None])[0] != want:
            problems.append(f"{k}={fields.get(k)} (want {want})")
    urls = " ".join(fields.get("Project-URL", []))
    for label in ("Homepage", "Documentation", "Changelog", "Issues", "Source"):
        if label not in urls:
            problems.append(f"no Project-URL {label}")
    required = " ".join(fields.get("Requires-Dist", [])).lower()
    for dep in ("pyyaml", "rich", "textual"):
        if dep not in required:
            problems.append(f"{dep} is not a dependency")
    if "Operating System :: POSIX :: Linux" not in fields.get("Classifier", []):
        problems.append("no Linux classifier")
    if "wolf = wolf.cli:main" not in z.read(f"{di}/entry_points.txt").decode():
        problems.append("console script wolf = wolf.cli:main missing")
    if "Linux" not in meta.split("\n\n", 1)[1][:4000]:
        problems.append("the long description does not say Linux early on")
    record("wheel metadata", not problems, "; ".join(problems) or f"Requires-Dist={fields.get('Requires-Dist')}")
    with tarfile.open(sdist) as t:
        snames = t.getnames()
    top = f"wolf_eda-{version}/"
    sneed = [top + n for n in ("pyproject.toml", "README.md", "LICENSE", "CHANGELOG.md", "CITATION.cff",
                               "docs/man/wolf.1", "src/wolf/__init__.py", "src/wolf/_data/bin/wolf.run",
                               "tests/test_cli.py")]
    smissing = [n for n in sneed if n not in snames]
    sjunk = [n for n in snames if re.search(r"(__pycache__|\.pyc$|\.pytest_cache|\.ruff_cache|/\.claude/|/AGENTS\.md|"
                                            r"/dist/|\.egg-info|wolf-venv)", n)]
    record("sdist contents", not smissing and not sjunk, f"missing={smissing} junk={sjunk[:5]}; {len(snames)} files")
    return {"wheel": {"file": os.path.basename(whl), "bytes": os.path.getsize(whl), "sha256": sha256(whl)},
            "sdist": {"file": os.path.basename(sdist), "bytes": os.path.getsize(sdist), "sha256": sha256(sdist)}}


# --------------------------------------------------------------------------- 2. clean installs


def smoke_each(py: str, whl: str, sdist: str, work: str) -> None:
    rc = release_check()
    pyv = py_version(py)
    for kind, art in (("wheel", whl), ("sdist", sdist)):
        label = {"artifact": kind, "python": pyv}
        try:
            rc.smoke(art, py)
        except (rc.Refused, subprocess.CalledProcessError) as e:
            record("clean install and smoke test", False, str(e), **label)
        else:
            record("clean install and smoke test", True, os.path.basename(art), **label)


# --------------------------------------------------------------------------- 3. pipx


def pipx_install(whl: str, work: str, base_py: str, version: str) -> str | None:
    home = os.path.join(work, "pipx")
    env = clean_env(PIPX_HOME=os.path.join(home, "home"), PIPX_BIN_DIR=os.path.join(home, "bin"),
                    PIPX_MAN_DIR=os.path.join(home, "man"), WOLF_HOME=os.path.join(work, "state-pipx"))
    pipx_py = venv(os.path.join(work, "pipx-env"), base_py, "pipx", env=clean_env())
    pv = run([pipx_py, "-m", "pipx", "--version"]).stdout.strip()
    r = run([pipx_py, "-m", "pipx", "install", "--python", base_py, whl], env=env, timeout=1200)
    exe = os.path.join(home, "bin", "wolf")
    got = run([exe, "--version"], env=env).stdout.strip() if os.path.exists(exe) else r.stderr
    record("pipx install (wheel)", r.returncode == 0 and got == f"wolf {version}",
           f"pipx {pv}: {got}" if r.returncode == 0 else f"pipx {pv}: {(r.stdout + r.stderr)[-400:]}")
    man = os.path.join(home, "man", "man1", "wolf.1")
    record("pipx links the man page", os.path.exists(man), man if os.path.exists(man) else f"not linked by pipx {pv}")
    return exe if os.path.exists(exe) else None


# --------------------------------------------------------------------------- 4. upgrade and rollback


def previous_checks(previous: str, whl: str, work: str, base_py: str, version: str) -> None:
    """State the older version wrote is read by the new one, and by the older one again after the new one ran."""
    home = os.path.join(work, "state-upgrade")
    env = clean_env(WOLF_HOME=home, HOME=os.path.join(work, "home-upgrade"))
    os.makedirs(env["HOME"], exist_ok=True)
    py = venv(os.path.join(work, "env-upgrade"), base_py, previous, env=env)
    wolf = os.path.join(os.path.dirname(py), "wolf")

    def cli(*args):
        return run([wolf, *args], env=dict(env, PATH=os.path.dirname(py) + os.pathsep + env["PATH"]), cwd=work)
    old = cli("--version").stdout.strip()
    r = cli("env", "create", "carried")
    record("previous version creates an environment", r.returncode == 0, f"{old}: {r.stdout[-200:]}{r.stderr[-200:]}")
    run([py, "-m", "pip", "install", "-q", whl], check=True, env=env, timeout=1200)
    new = cli("--version").stdout.strip()
    record("upgrade: the same install now runs the new version", new == f"wolf {version}", f"{old} -> {new}")
    listed = cli("env", "list")
    record("upgrade: an environment made by the previous version is listed", "carried" in listed.stdout, listed.stdout[-200:])
    info = cli("info", "carried")
    record("upgrade: and can be inspected", info.returncode == 0, info.stderr[-200:])
    cli("env", "create", "made-by-new")
    run([py, "-m", "pip", "install", "-q", previous], check=True, env=env, timeout=1200)
    back = cli("--version").stdout.strip()
    both = cli("env", "list").stdout
    record("rollback: the previous version still reads what the new one wrote",
           back == old and "carried" in both and "made-by-new" in both, f"{back}; {both[-160:]}")


# --------------------------------------------------------------------------- main


def main() -> int:
    if not sys.platform.startswith("linux"):
        print("check_dist.py runs on Linux only (WOLF is Linux-only)", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", action="append", default=[], help="interpreter to test with (repeatable)")
    ap.add_argument("--previous-wheel", help="an earlier release (a wheel file or a requirement such as wolf_eda-0.1.6-py3-none-any.whl)")
    ap.add_argument("--work", help="work directory (default: a new temporary one)")
    ap.add_argument("--keep", action="store_true", help="keep the work directory")
    a = ap.parse_args()
    work = os.path.abspath(a.work or tempfile.mkdtemp(prefix="wolf-dist-"))
    os.makedirs(work, exist_ok=True)
    os.chmod(work, 0o700)  # pipx refuses a home below a directory others can write to
    if os.path.commonpath([work, ROOT]) == ROOT:
        print("the work directory must be outside the source tree", file=sys.stderr)
        return 2
    version, sha = release_check().source_version(), git_sha()
    pythons = a.python or [sys.executable]
    print(f"wolf-eda {version} at {sha}; work dir {work}", flush=True)
    t0 = time.time()
    tools_py = venv(os.path.join(work, "tools-env"), pythons[0], "build", "twine", env=clean_env())
    whl, sdist = build(work, tools_py)
    arts = inspect_artifacts(whl, sdist, tools_py, version)
    for k, v in arts.items():
        print(f"  {k}: {v['file']}  {v['bytes']} bytes  sha256 {v['sha256']}")
    for py in pythons:
        smoke_each(py, whl, sdist, work)
    for step, args in ((pipx_install, (whl, work, pythons[0], version)),):
        try:
            step(*args)
        except RuntimeError as e:
            record(step.__name__, False, str(e))
    if a.previous_wheel:
        previous = os.path.abspath(a.previous_wheel) if os.path.exists(a.previous_wheel) else a.previous_wheel
        try:
            previous_checks(previous, whl, work, pythons[0], version)
        except RuntimeError as e:
            record("upgrade from an earlier release and rollback", False, str(e))
    else:
        record("upgrade from an earlier release and rollback", None, "no --previous-wheel given")
    report = {"version": version, "git": sha, "artifacts": arts, "seconds": round(time.time() - t0),
              "host": {"kernel": os.uname().release, "python": [py_version(p) for p in pythons]}, "results": RESULTS}
    with open(os.path.join(work, "report.json"), "w") as f:
        json.dump(report, f, indent=1)
    lines = [f"# wolf-eda {version} distribution check ({sha})", "",
             *(f"- {k}: `{v['file']}` {v['bytes']} bytes, sha256 `{v['sha256']}`" for k, v in arts.items()), "",
             "| Check | Artifact | Python | Status | Detail |", "|---|---|---|---|---|"]
    for r in RESULTS:
        detail = r["detail"].replace("|", "/").replace("\n", " ")[:160]
        lines.append(f"| {r['check']} | {r.get('artifact', '')} | {r.get('python', '')} | {r['status']} | {detail} |")
    with open(os.path.join(work, "report.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    failed = [r for r in RESULTS if r["status"] == "FAIL"]
    print(f"\n{len(RESULTS)} checks: {len(failed)} failed; report: {work}/report.md")
    if not a.keep and not a.work:
        print("(use --keep to keep the work directory)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
