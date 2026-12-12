#!/usr/bin/env python3
"""Release checks for wolf-eda (WOLF), used by .github/workflows/release.yml and runnable locally.

Stdlib only. Every subcommand either succeeds, or prints why and exits 1; none uploads anything.

    source     [--tag vX] [--main-ref REF]  version agreement: __init__, changelog, man, README,
                                            CITATION.cff, tag; PEP 440; no .zenodo.json; the
                                            commit belongs to REF's history
    artifacts  DIR [--commit SHA]           exactly one wheel and one sdist for the version, their
                                            metadata, SHA256SUMS and candidate.json
    verify     DIR [--commit SHA] [--version V]  the files match SHA256SUMS and candidate.json
    index-state DIR --index pypi|testpypi   what the index already has for this version: absent,
                                            partial or complete with *our* hashes (safe to upload or
                                            resume), or anything else (refused: version reuse)
    index-verify DIR --index ... [--wait S] the index serves exactly our files, with our hashes
    smoke      FILE [--python PY]           install one artifact into a fresh venv and use it
    find-rehearsal --commit SHA [--repo R]  the successful rehearsal run for SHA (needs `gh`)
    notes      [--version V]                the changelog section, for release notes
    lock       OUTDIR --version V [--python PY] [--find-links DIR] [--sums FILE]
                                            pylock.wolf-eda-<V>-py3NN.toml for PY's Python: wolf-eda and
                                            its dependencies, one wheel each, with SHA-256 hashes
    lock-verify LOCK... [--version V] [--sums FILE] [--pypi] [--local]
                                            a lock's structure and labels; wolf-eda's hash matches the
                                            release; with --pypi, every wheel and hash is what
                                            PyPI serves (an administrator's independent check)
    lock-smoke LOCK --pipx PIPX --python PY install from the lock with pipx as an administrator
                                            would (--global, --suffix, pin), and refuse a lock
                                            with one wrong hash

GITHUB_OUTPUT gets key=value results when it is set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from email.parser import HeaderParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "wolf-eda"          # the distribution name on PyPI
PKG = "wolf"               # the import name and the command
FILE = "wolf_eda"          # how wheel and sdist file names spell the distribution
INDEX = {"pypi": "https://pypi.org", "testpypi": "https://test.pypi.org"}
PEP440 = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")  # the forms WOLF releases use
LOCK_ARCH = "x86_64"       # PyYAML has only compiled wheels, so a lock is for one CPU architecture


class Refused(Exception):
    pass


def out(**kv) -> None:
    for k, v in kv.items():
        print(f"  {k} = {v}")
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- the version


def source_version() -> str:
    text = open(os.path.join(ROOT, "src", PKG, "__init__.py")).read()
    found = re.findall(r'^__version__ = "([^"]+)"', text, re.M)
    if len(found) != 1:
        raise Refused("src/wolf/__init__.py must set __version__ exactly once")
    pyproject = open(os.path.join(ROOT, "pyproject.toml")).read()
    if not re.search(r'^dynamic = \[[^\]]*"version"', pyproject, re.M) or re.search(r"^version\s*=", pyproject, re.M):
        raise Refused("pyproject.toml must take the version from the package (dynamic), not set its own")
    return found[0]


def changelog_section(version: str) -> tuple[str, str]:
    """(the heading line, the section body) of *version* in CHANGELOG.md."""
    text = open(os.path.join(ROOT, "CHANGELOG.md")).read()
    heads = list(re.finditer(r"^## (.+)$", text, re.M))
    for i, m in enumerate(heads):
        if m.group(1).split()[0] == version:
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            return m.group(1), text[m.end():end].strip()
    raise Refused(f"CHANGELOG.md has no section for {version}")


PHASE = {"a": "alpha", "b": "beta", "rc": "release candidate"}


def check_pypi_badge(readme: str, v: str, prerelease: bool) -> None:
    """Shields' dynamic PyPI badge shows only the newest *stable* version (0.1.14 would show nothing here),
    whatever `include_prereleases` says, so a pre-release names itself in a static badge linking to
    its own PyPI page. A final release goes back to the dynamic badge."""
    badge = re.search(r'<a href="(https://pypi\.org/project/wolf-eda/[^"]*)"><img src="([^"]+)"', readme)
    if not badge:
        raise Refused("README.md has no PyPI badge linking to https://pypi.org/project/wolf-eda/")
    href, img = badge.groups()
    if prerelease:
        phase = PHASE[re.match(r"\d+\.\d+\.\d+(a|b|rc)", v).group(1)]
        want_img = f"https://img.shields.io/badge/PyPI-{v}%20%28{phase.replace(' ', '%20')}%29-blue"
        if href != f"https://pypi.org/project/wolf-eda/{v}/" or img != want_img:
            raise Refused(f"README.md's PyPI badge must be the static one for {v}: link "
                          f"https://pypi.org/project/wolf-eda/{v}/ and image {want_img}")
    elif href != "https://pypi.org/project/wolf-eda/" or img != "https://img.shields.io/pypi/v/wolf-eda":
        raise Refused("README.md's PyPI badge must be the dynamic one again for a final release: link "
                      "https://pypi.org/project/wolf-eda/ and image https://img.shields.io/pypi/v/wolf-eda")


def check_source(tag: str | None, main_ref: str | None) -> str:
    v = source_version()
    m = PEP440.match(v)
    if not m:
        raise Refused(f"version {v!r} is not of the form X.Y.Z[aN|bN|rcN]")
    first = re.search(r"^## (\S+)", open(os.path.join(ROOT, "CHANGELOG.md")).read(), re.M)
    if not first or first.group(1) != v:
        raise Refused(f"the newest CHANGELOG.md section must be {v}, not {first.group(1) if first else 'missing'}")
    head, body = changelog_section(v)
    if re.search(r"unreleased|unpublished|draft", head, re.I):
        raise Refused(f"CHANGELOG.md still marks {v} as {head!r}: finish the section before releasing it")
    if not body:
        raise Refused(f"CHANGELOG.md's {v} section is empty")
    man = open(os.path.join(ROOT, "docs", "man", "wolf.1")).readline()
    if f'"WOLF {v}"' not in man:
        raise Refused(f"docs/man/wolf.1's header does not name WOLF {v}")
    readme = open(os.path.join(ROOT, "README.md")).read()
    if f"**Status: alpha ({v}).**" not in readme and m.group(4):
        raise Refused(f"README.md's status line does not name {v}")
    check_pypi_badge(readme, v, prerelease=bool(m.group(4)))
    cff = open(os.path.join(ROOT, "CITATION.cff")).read()
    cv = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', cff, re.M)
    if not cv or cv.group(1) != v:
        raise Refused(f"CITATION.cff's version is {cv.group(1) if cv else 'missing'}, expected {v}")
    coc = os.path.join(ROOT, "CODE_OF_CONDUCT.md")
    if os.path.exists(coc) and "CONDUCT_CONTACT" in open(coc).read():
        raise Refused("CODE_OF_CONDUCT.md still has the CONDUCT_CONTACT placeholder: name a private contact")
    if os.path.exists(os.path.join(ROOT, ".zenodo.json")):
        raise Refused(".zenodo.json exists: Zenodo would use it instead of CITATION.cff. Keep one source")
    commit = git("rev-parse", "HEAD")
    if tag is not None:
        if tag != f"v{v}":
            raise Refused(f"tag {tag!r} does not match the package version {v} (expected v{v})")
        tagged = git("rev-parse", f"refs/tags/{tag}^{{commit}}")
        if tagged != commit:
            raise Refused(f"tag {tag} points at {tagged[:12]}, but this checkout is {commit[:12]}")
    if main_ref is not None:
        r = subprocess.run(["git", "merge-base", "--is-ancestor", commit, main_ref], cwd=ROOT)
        if r.returncode != 0:
            raise Refused(f"{commit[:12]} is not in the history of {main_ref}: release only reviewed main commits")
    out(version=v, commit=commit, prerelease="true" if m.group(4) else "false")
    return v


# --------------------------------------------------------------------------- artifacts


def _find(dirname: str, version: str) -> tuple[str, str]:
    files = sorted(f for f in os.listdir(dirname) if f.endswith((".whl", ".tar.gz")))
    want = {f"{FILE}-{version}-py3-none-any.whl", f"{FILE}-{version}.tar.gz"}
    if set(files) != want:
        raise Refused(f"{dirname} must hold exactly {sorted(want)}, found {files}")
    return os.path.join(dirname, f"{FILE}-{version}-py3-none-any.whl"), os.path.join(dirname, f"{FILE}-{version}.tar.gz")


def _metadata(wheel: str, sdist: str) -> tuple[dict, dict]:
    with zipfile.ZipFile(wheel) as z:
        meta = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
        if len(meta) != 1:
            raise Refused("the wheel must contain one METADATA")
        wm = HeaderParser().parsestr(z.read(meta[0]).decode())
        init = [n for n in z.namelist() if n == f"{PKG}/__init__.py"]
        if not init:
            raise Refused("the wheel has no wolf/__init__.py")
        wv = re.search(r'^__version__ = "([^"]+)"', z.read(init[0]).decode(), re.M)
    with tarfile.open(sdist) as t:
        pk = [m for m in t.getmembers() if m.name.count("/") == 1 and m.name.endswith("/PKG-INFO")]
        if len(pk) != 1:
            raise Refused("the sdist must contain one top-level PKG-INFO")
        sm = HeaderParser().parsestr(t.extractfile(pk[0]).read().decode())
    return {"name": wm["Name"], "version": wm["Version"], "code": wv.group(1) if wv else None}, \
        {"name": sm["Name"], "version": sm["Version"]}


def check_artifacts(dirname: str, commit: str | None) -> None:
    v = source_version()
    wheel, sdist = _find(dirname, v)
    wm, sm = _metadata(wheel, sdist)
    for what, m in (("wheel", wm), ("sdist", sm)):
        if m["name"] != NAME or m["version"] != v:
            raise Refused(f"{what} metadata says {m['name']} {m['version']}, expected {NAME} {v}")
    if wm["code"] != v:
        raise Refused(f"the wheel's wolf.__version__ is {wm['code']}, expected {v}")
    sums = {os.path.basename(p): sha256(p) for p in (wheel, sdist)}
    with open(os.path.join(dirname, "SHA256SUMS"), "w") as f:
        for n, h in sorted(sums.items()):
            f.write(f"{h}  {n}\n")
    cand = {"name": NAME, "version": v, "commit": commit or git("rev-parse", "HEAD"), "files": sums,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run": os.environ.get("GITHUB_RUN_ID")}
    with open(os.path.join(dirname, "candidate.json"), "w") as f:
        json.dump(cand, f, indent=1, sort_keys=True)
        f.write("\n")
    for n, h in sorted(sums.items()):
        print(f"  {h}  {n}")
    out(version=v)


def verify(dirname: str, commit: str | None, version: str | None) -> dict:
    try:
        cand = json.load(open(os.path.join(dirname, "candidate.json")))
        lines = open(os.path.join(dirname, "SHA256SUMS")).read().split("\n")
    except (OSError, ValueError) as e:
        raise Refused(f"{dirname}: no readable candidate.json and SHA256SUMS ({e})") from None
    sums = {ln.split()[1]: ln.split()[0] for ln in lines if ln.strip()}
    if sums != cand["files"]:
        raise Refused("SHA256SUMS and candidate.json disagree")
    if version and cand["version"] != version:
        raise Refused(f"the candidate is {cand['version']}, expected {version}")
    if commit and cand["commit"] != commit:
        raise Refused(f"the candidate was built from {cand['commit'][:12]}, not {commit[:12]}")
    _find(dirname, cand["version"])
    for n, h in sums.items():
        got = sha256(os.path.join(dirname, n))
        if got != h:
            raise Refused(f"{n}: sha256 {got} does not match the recorded {h}")
        print(f"  ok  {h}  {n}")
    out(version=cand["version"], commit=cand["commit"])
    return cand


# --------------------------------------------------------------------------- the index


def index_files(index: str, version: str) -> dict[str, str] | None:
    """{filename: sha256} the index serves for this version, or None if it has none."""
    url = f"{INDEX[index]}/pypi/{NAME}/{version}/json"
    req = urllib.request.Request(url, headers={"User-Agent": "wolf-eda-release-check", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return {u["filename"]: u["digests"]["sha256"] for u in data.get("urls", [])}


def index_state(dirname: str, index: str) -> str:
    cand = verify(dirname, None, None)
    ours, have = cand["files"], index_files(index, cand["version"])
    if not have:
        state = "absent"
    else:
        foreign = {n: h for n, h in have.items() if ours.get(n) != h}
        if foreign:
            raise Refused(f"{index} already has {cand['version']} with files that are not this candidate's: "
                          f"{sorted(foreign)}. A published version can never be replaced: release a new version")
        state = "complete" if set(have) == set(ours) else "partial"
    out(state=state, upload="false" if state == "complete" else "true")
    return state


def index_verify(dirname: str, index: str, wait: float) -> None:
    cand = verify(dirname, None, None)
    deadline = time.time() + wait
    while True:
        have = index_files(index, cand["version"]) or {}
        if have == cand["files"]:
            print(f"  {index} serves exactly this candidate's files")
            return
        if any(cand["files"].get(n) != h for n, h in have.items()):
            raise Refused(f"{index} serves different files for {cand['version']}: {have}")
        if time.time() > deadline:
            raise Refused(f"{index} still lacks {sorted(set(cand['files']) - set(have))} after {wait:.0f}s")
        time.sleep(15)


# --------------------------------------------------------------------------- using it


def smoke(artifact: str, python: str) -> None:
    v = source_version() if os.path.exists(os.path.join(ROOT, "src")) else None
    with tempfile.TemporaryDirectory(prefix="wolf-smoke-") as d:
        venv, home = os.path.join(d, "venv"), os.path.join(d, "state")
        subprocess.run([python, "-m", "venv", venv], check=True)
        pip = os.path.join(venv, "bin", "pip")
        subprocess.run([pip, "install", "-q", "--disable-pip-version-check", artifact], check=True)
        env = dict(os.environ, WOLF_HOME=home, HOME=d, NO_COLOR="1",  # as a user who just installed it
                   PATH=os.path.join(venv, "bin") + os.pathsep + os.environ.get("PATH", ""))
        for k in ("PYTHONPATH", "WOLF_LEGACY_ROOT", "WOLF_REGISTRY"):
            env.pop(k, None)
        wolf = os.path.join(venv, "bin", "wolf")

        def run(*args, ok=(0,)):
            r = subprocess.run(args, env=env, cwd=d, capture_output=True, text=True, timeout=180)
            if r.returncode not in ok:
                raise Refused(f"{' '.join(args)} -> {r.returncode}\n{r.stdout}\n{r.stderr}")
            return r.stdout
        got = run(wolf, "--version").strip()
        if v and got != f"wolf {v}":
            raise Refused(f"wolf --version printed {got!r}, expected 'wolf {v}'")
        mod = run(os.path.join(venv, "bin", "python"), "-I", "-c", "import wolf; print(wolf.__file__)").strip()
        if not mod.startswith(venv):
            raise Refused(f"imported wolf from {mod}, not the fresh environment")
        run(wolf, "doctor", ok=(0, 1))  # 1: warnings about the machine, not about WOLF
        # every bundled location `wolf paths` reports must exist, and lie inside the installation
        listing = dict(line.split("\t", 1) for line in run(wolf, "paths").splitlines() if "\t" in line)
        for key in ("runtime", "flow:cadence-genus", "registry", "shell:bash", "shell:zsh", "man", "tldr", "skills"):
            path = listing.get(key, "")
            if not path or not os.path.exists(path) or not os.path.realpath(path).startswith(os.path.realpath(venv)):
                raise Refused(f"wolf paths: {key} is {path!r}: missing, or outside {venv}")
        code = run(wolf, "shell-init", "bash")
        if wolf not in code:
            raise Refused("wolf shell-init bash does not call the installed command by its full path")
        run("bash", "-n", "-c", code)
        run(wolf, "env", "create", "smoke")        # the Bash runner, from inside the package
        if "smoke" not in run(wolf, "env", "list"):
            raise Refused("an environment created by `wolf env create` is not listed")
        json.loads(run(wolf, "catalog", "--json"))
        if "orfs" not in run(wolf, "backend", "list"):
            raise Refused("`wolf backend list` does not name the orfs backend")
        for c in ("env", "pdk", "process", "flow", "backend", "config", "init", "status", "snapshot", "monitor",
                  "registry", "package", "install", "run", "doctor", "info", "activate", "deactivate", "catalog",
                  "upgrade", "shell-init", "paths"):
            run(wolf, c, "--help")
        print(f"  ok  {got} from {os.path.basename(artifact)} on {os.path.basename(python)}")


def find_rehearsal(commit: str, repo: str | None) -> None:
    """The newest successful workflow_dispatch run of release.yml at *commit*, from main, whose
    TestPyPI verification succeeded: TestPyPI serves exactly that run's files. A run without
    the upload (a dry run) does not count."""
    def api(path: str) -> dict:
        r = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github+json", path],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise Refused(f"GitHub API {path.split('?')[0]}: {(r.stderr or r.stdout).strip()[:300]}")
        return json.loads(r.stdout)

    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise Refused("give --repo OWNER/NAME (or set GITHUB_REPOSITORY)")
    runs = api(f"repos/{repo}/actions/workflows/release.yml/runs?event=workflow_dispatch"
               f"&head_sha={commit}&status=success&per_page=20")["workflow_runs"]
    for r in sorted(runs, key=lambda r: r["run_number"], reverse=True):
        if r["head_branch"] != "main":
            continue
        jobs = api(f"repos/{repo}/actions/runs/{r['id']}/jobs?per_page=50")["jobs"]
        pub = [j for j in jobs if j["name"].startswith("TestPyPI: serves exactly")]
        if pub and all(j["conclusion"] == "success" for j in pub):
            out(run_id=r["id"], run_url=r["html_url"])
            return
    raise Refused(f"no successful TestPyPI rehearsal of {commit[:12]} from main: run the Release workflow on main "
                  "with 'Upload to TestPyPI' and approve it first")


def notes(version: str | None) -> None:
    v = version or source_version()
    _, body = changelog_section(v)
    print(body)


# ------------------------------------------------------------------ dependency locks (PEP 751)
#
# `pip lock` resolves for the interpreter that runs it: it has no option to lock for another
# Python version or platform. So each supported Python gets its own lock, labelled in its name and,
# enforced by installers, in `requires-python`. wolf-eda is a pure-Python wheel, but its dependency
# PyYAML has only compiled wheels, so each lock is also for one CPU architecture (LOCK_ARCH); the
# other architectures need a lock made on a machine of that kind.

LOCK_MIN_PIP = (25, 1)
WHEELS_HOST = "https://files.pythonhosted.org/packages/"


def lock_name(version: str, py: str) -> str:
    return f"pylock.{NAME}-{version.replace('.', '-')}-py{py.replace('.', '')}-{LOCK_ARCH}.toml"


def _toml():
    try:
        import tomllib
    except ImportError:  # Python 3.10: the copy pip carries
        from pip._vendor import tomli as tomllib
    return tomllib


def _sums(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    out = {}
    for line in open(path).read().splitlines():
        if line.strip():
            h, name = line.split(None, 1)
            out[name.lstrip("*")] = h
    return out


def make_lock(outdir: str, version: str, python: str, find_links: str | None, sums: str | None) -> str:
    """Lock wolf-eda==VERSION for *python*. With *find_links* (a rehearsal, before any index has the
    candidate), wolf-eda comes from that directory and its URL is a local file."""
    r = subprocess.run([python, "-c", "import sys, pip; print('%d.%d' % sys.version_info[:2], pip.__version__)"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"{python}: cannot run pip: {r.stderr.strip()}")
    py, pipv = r.stdout.split()
    if tuple(int(x) for x in re.findall(r"\d+", pipv)[:2]) < LOCK_MIN_PIP:
        raise Refused(f"pip {pipv} has no `pip lock`; need {'.'.join(map(str, LOCK_MIN_PIP))} or newer")
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, lock_name(version, py))
    args = [python, "-m", "pip", "lock", "--quiet", "--disable-pip-version-check", "--only-binary", ":all:",
            "--index-url", "https://pypi.org/simple/", "-o", path]
    if find_links:
        args += ["--find-links", os.path.abspath(find_links)]
    r = subprocess.run([*args, f"{NAME}=={version}"], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"pip lock failed:\n{r.stdout}\n{r.stderr}")
    text = open(path).read()
    head = 'created-by = "pip"\n'
    if not text.startswith('lock-version = "1.0"\n') or head not in text:
        raise Refused(f"{path}: not the pip lock format this check knows")
    label = (f"# wolf-eda {version} and its dependencies, one wheel each with its SHA-256 hash, for CPython {py} "
             f"on Linux {LOCK_ARCH}.\n# Made by `pip lock` ({pipv}); see docs/deploy.md.\n")
    text = label + text.replace(head, head + f'requires-python = "=={py}.*"\n'
                                f'environments = ["python_version == \'{py}\' and sys_platform == \'linux\' '
                                f'and platform_machine == \'{LOCK_ARCH}\'"]\n', 1)
    with open(path, "w") as f:
        f.write(text)
    check_lock(path, version, sums, local=bool(find_links))
    out(lock=path, lock_sha256=sha256(path))
    return path


def check_lock(path: str, version: str | None, sums: str | None, local: bool = False) -> dict:
    """The lock pins wolf-eda *version* and its whole closure as hashed wheels, and is labelled for one
    Python on Linux for one CPU architecture. Returns {name: (version, wheel file name, url, sha256)}."""
    try:
        data = _toml().load(open(path, "rb"))
    except Exception as e:  # noqa: BLE001
        raise Refused(f"{path}: not valid TOML ({e})") from None
    base = os.path.basename(path)
    m = re.fullmatch(r"pylock\.wolf-eda-([0-9a-z-]+)-py3(\d+)-" + LOCK_ARCH + r"\.toml", base)
    if not m:
        raise Refused(f"{base}: expected a name like {lock_name('X.Y.Z', '3.12')}")
    py = f"3.{m.group(2)}"
    if data.get("lock-version") != "1.0":
        raise Refused(f"{base}: lock-version {data.get('lock-version')!r}, expected '1.0'")
    if data.get("requires-python") != f"=={py}.*":
        raise Refused(f"{base}: requires-python is {data.get('requires-python')!r}, expected '=={py}.*'")
    pkgs = {}
    for p in data.get("packages", []):
        name = p.get("name")
        extra = {"sdist", "archive", "directory", "vcs"} & set(p)
        if extra:
            raise Refused(f"{base}: {name} comes as {', '.join(sorted(extra))}; only wheels are allowed")
        wheels = p.get("wheels") or []
        if len(wheels) != 1:
            raise Refused(f"{base}: {name} has {len(wheels)} wheels, expected exactly 1")
        w = wheels[0]
        h = (w.get("hashes") or {}).get("sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            raise Refused(f"{base}: {name} has no SHA-256 hash")
        url = w.get("url") or ""
        if not url.startswith(WHEELS_HOST) and not (local and name == NAME and url.startswith("file://")):
            raise Refused(f"{base}: {name} comes from {url or w.get('path')!r}, not {WHEELS_HOST}")
        wn = w.get("name", "")
        compiled = "manylinux" in wn and wn.endswith(f"_{LOCK_ARCH}.whl")
        if not (wn.endswith("-none-any.whl") or compiled):
            raise Refused(f"{base}: {wn} is neither a pure-Python wheel nor a manylinux {LOCK_ARCH} wheel")
        if name in pkgs:
            raise Refused(f"{base}: {name} appears twice")
        pkgs[name] = (p.get("version"), w["name"], url, h)
    if NAME not in pkgs:
        raise Refused(f"{base}: does not contain {NAME}")
    if version and (pkgs[NAME][0] != version or m.group(1) != version.replace(".", "-")):
        raise Refused(f"{base}: pins {NAME} {pkgs[NAME][0]}, expected {version}")
    want = _sums(sums)
    if want:
        wheel = pkgs[NAME][1]
        if want.get(wheel) != pkgs[NAME][3]:
            raise Refused(f"{base}: {wheel} has hash {pkgs[NAME][3]}, the release records {want.get(wheel)}")
    return pkgs


def verify_lock_on_pypi(path: str, pkgs: dict) -> None:
    """Every wheel in the lock is a file PyPI serves for that version, with that URL and hash."""
    for name, (ver, wheel, url, h) in sorted(pkgs.items()):
        try:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{ver}/json", timeout=60) as r:
                files = {u["filename"]: u for u in json.load(r)["urls"]}
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Refused(f"{name} {ver}: PyPI could not be asked ({e})") from None
        f = files.get(wheel)
        if f is None:
            raise Refused(f"{os.path.basename(path)}: PyPI has no {wheel} for {name} {ver}")
        if f["digests"]["sha256"] != h or f["url"] != url:
            raise Refused(f"{os.path.basename(path)}: {wheel} differs from what PyPI serves "
                          f"(sha256 {f['digests']['sha256']}, url {f['url']})")
        if f.get("yanked"):
            print(f"  warning: {wheel} is yanked on PyPI")
    print(f"  ok  {os.path.basename(path)}: {len(pkgs)} wheels, each exactly as PyPI serves it")


def lock_smoke(lock: str, pipx: str, python: str) -> None:
    """As an administrator would: pipx install --global --suffix --lock, pin; then the same with one
    dependency's hash changed, which must install nothing."""
    pkgs = check_lock(lock, None, None, local=True)
    version = pkgs[NAME][0]
    suffix = f"-{version}"
    app_name = PKG
    with tempfile.TemporaryDirectory(prefix="wolf-lock-") as d:
        env = dict(os.environ, PIPX_GLOBAL_HOME=os.path.join(d, "opt"), PIPX_GLOBAL_BIN_DIR=os.path.join(d, "bin"),
                   PIPX_GLOBAL_MAN_DIR=os.path.join(d, "man"), PIPX_HOME=os.path.join(d, "home"),
                   PIPX_BIN_DIR=os.path.join(d, "ubin"), PIPX_MAN_DIR=os.path.join(d, "uman"), HOME=d)
        env.pop("PYTHONPATH", None)

        def px(*args):
            return subprocess.run([pipx, *args], env=env, capture_output=True, text=True, timeout=600)
        r = px("install", "--global", "--python", python, f"--suffix={suffix}", "--lock", lock, f"{NAME}=={version}")
        if r.returncode != 0:
            raise Refused(f"pipx install --lock failed:\n{r.stdout}\n{r.stderr}")
        app = os.path.join(d, "bin", f"{app_name}{suffix}")
        got = subprocess.run([app, "--version"], env=env, capture_output=True, text=True).stdout.strip()
        if got != f"{app_name} {version}":
            raise Refused(f"{app} --version printed {got!r}")
        r = px("pin", "--global", f"{NAME}{suffix}")
        if r.returncode != 0:
            raise Refused(f"pipx pin failed: {r.stderr}")
        def envs():  # pipx keeps a .<name>.lock file beside each environment
            return [v for v in os.listdir(os.path.join(d, "opt", "venvs")) if not v.startswith(".")]
        venvs = envs()
        if len(venvs) != 1:
            raise Refused(f"expected one environment, found {venvs}")
        venv = os.path.join(d, "opt", "venvs", venvs[0])
        frozen = subprocess.run([os.path.join(venv, "bin", "python"), "-m", "pip", "list", "--format=json"],
                                capture_output=True, text=True)
        if frozen.returncode == 0:  # a uv-made environment has no pip; pipx then checked it itself
            have = {x["name"].lower().replace("_", "-"): x["version"] for x in json.loads(frozen.stdout)}
            for name, (ver, *_rest) in pkgs.items():
                if have.get(name) != ver:
                    raise Refused(f"{name}: installed {have.get(name)}, the lock says {ver}")
        listing = subprocess.run([app, "paths"], env=env, capture_output=True, text=True).stdout
        paths = dict(line.split("\t", 1) for line in listing.splitlines() if "\t" in line)
        for k in ("runtime", "registry", "man", "tldr", "skills"):
            if not paths.get(k) or not os.path.exists(paths[k]):
                raise Refused(f"the installed copy has no {k}: {paths.get(k)}")
        # one wrong hash: nothing may be installed
        bad = os.path.join(d, os.path.basename(lock))
        dep = next(n for n in sorted(pkgs) if n != NAME)
        text = open(lock).read().replace(pkgs[dep][3], "0" * 64)
        with open(bad, "w") as f:
            f.write(text)
        r = px("install", "--global", "--python", python, "--suffix=-bad", "--lock", bad, f"{NAME}=={version}")
        if r.returncode == 0:
            raise Refused(f"a lock with a wrong hash for {dep} was installed")
        if envs() != venvs:
            raise Refused("the refused install left an environment behind")
    print(f"  ok  {os.path.basename(lock)}: pipx --global --suffix --lock --pin works, {app.rsplit('/', 1)[1]} runs "
          f"{version}, runtime/registry/man/tldr/skills present; a wrong hash for {dep} installs nothing")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("source")
    p.add_argument("--tag")
    p.add_argument("--main-ref")
    p = sub.add_parser("artifacts")
    p.add_argument("dir")
    p.add_argument("--commit")
    p = sub.add_parser("verify")
    p.add_argument("dir")
    p.add_argument("--commit")
    p.add_argument("--version")
    for name in ("index-state", "index-verify"):
        p = sub.add_parser(name)
        p.add_argument("dir")
        p.add_argument("--index", choices=sorted(INDEX), required=True)
        if name == "index-verify":
            p.add_argument("--wait", type=float, default=0)
    p = sub.add_parser("smoke")
    p.add_argument("artifact")
    p.add_argument("--python", default=sys.executable)
    p = sub.add_parser("find-rehearsal")
    p.add_argument("--commit", required=True)
    p.add_argument("--repo")
    p = sub.add_parser("notes")
    p.add_argument("--version")
    p = sub.add_parser("lock")
    p.add_argument("outdir")
    p.add_argument("--version", required=True)
    p.add_argument("--python", default=sys.executable, help="the interpreter to lock for (runs its pip)")
    p.add_argument("--find-links", help="rehearsal: take wolf-eda from this directory")
    p.add_argument("--sums", help="SHA256SUMS of the release: wolf-eda's hash must match")
    p = sub.add_parser("lock-verify")
    p.add_argument("locks", nargs="+")
    p.add_argument("--version")
    p.add_argument("--sums")
    p.add_argument("--pypi", action="store_true", help="also check every wheel against what PyPI serves")
    p.add_argument("--local", action="store_true", help="accept wolf-eda from a local file (a rehearsal lock)")
    p = sub.add_parser("lock-smoke")
    p.add_argument("lock")
    p.add_argument("--pipx", required=True)
    p.add_argument("--python", required=True, help="the interpreter pipx builds the environment with")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "source":
            check_source(a.tag, a.main_ref)
        elif a.cmd == "artifacts":
            check_artifacts(a.dir, a.commit)
        elif a.cmd == "verify":
            verify(a.dir, a.commit, a.version)
        elif a.cmd == "index-state":
            index_state(a.dir, a.index)
        elif a.cmd == "index-verify":
            index_verify(a.dir, a.index, a.wait)
        elif a.cmd == "smoke":
            smoke(os.path.abspath(a.artifact), a.python)
        elif a.cmd == "find-rehearsal":
            find_rehearsal(a.commit, a.repo)
        elif a.cmd == "lock":
            make_lock(a.outdir, a.version, a.python, a.find_links, a.sums)
        elif a.cmd == "lock-verify":
            for lk in a.locks:
                pkgs = check_lock(lk, a.version, a.sums, local=a.local)
                py = "3." + re.search(r"-py3(\d+)-[a-z0-9_]+\.toml$", lk).group(1)
                print(f"  ok  {os.path.basename(lk)}: {NAME} {pkgs[NAME][0]} and {len(pkgs) - 1} dependencies, "
                      f"all hashed wheels, for Python {py}")
                if a.pypi:
                    verify_lock_on_pypi(lk, pkgs)
        elif a.cmd == "lock-smoke":
            lock_smoke(os.path.abspath(a.lock), a.pipx, a.python)
        else:
            notes(a.version)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
