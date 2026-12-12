"""The release workflow's structure, and tools/release_check.py's refusals.

No network and no uploads: the checks run on a small synthetic tree and on fake
distribution files."""

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

import yaml

from wolf import __version__

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.2.0a1"


def load(name):
    with open(ROOT / ".github" / "workflows" / name) as handle:
        return yaml.load(handle, Loader=yaml.BaseLoader)  # 'on' stays a string key


def load_release_check():
    spec = importlib.util.spec_from_file_location("release_check", ROOT / "tools" / "release_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkflowTests(unittest.TestCase):
    def test_every_action_is_pinned_to_a_commit(self):
        for name in ("release.yml", "ci.yml"):
            for job in load(name)["jobs"].values():
                for step in job["steps"]:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", name)

    def test_permissions_are_minimal_and_job_scoped(self):
        workflow = load("release.yml")
        self.assertEqual(workflow["permissions"], {})
        self.assertEqual(load("ci.yml")["permissions"], {"contents": "read"})
        for name, job in workflow["jobs"].items():
            permissions = job["permissions"]  # every job states its own
            if name == "locks-attest":  # signs the locks' provenance; uploads nothing
                self.assertEqual(permissions, {"id-token": "write", "attestations": "write"})
                self.assertNotIn("environment", job)
            elif "id-token" in permissions:
                self.assertEqual(permissions, {"id-token": "write"}, name)
                self.assertIn(job["environment"]["name"], ("pypi", "testpypi"), name)
            self.assertTrue("attestations" not in permissions or name == "locks-attest", name)
            self.assertTrue(permissions.get("contents", "read") == "read" or name == "github-release", name)
            self.assertNotIn("packages", permissions)
            self.assertNotIn("pull-requests", permissions)

    def test_upload_jobs_run_no_repository_code(self):
        for name, job in load("release.yml")["jobs"].items():
            if "id-token" not in job["permissions"]:
                self.assertFalse(any("pypi-publish" in step.get("uses", "") for step in job["steps"]), name)
                continue
            uses = [step.get("uses", "").split("@")[0] for step in job["steps"]]
            self.assertNotIn("actions/checkout", uses, name)
            self.assertNotIn("actions/setup-python", uses, name)
            if name == "locks-attest":
                self.assertEqual(uses, ["actions/download-artifact", "actions/attest-build-provenance"])
                self.assertFalse(any("run" in step for step in job["steps"]))
                continue
            self.assertEqual(uses[-1], "pypa/gh-action-pypi-publish", name)
            runs = [step["run"] for step in job["steps"] if "run" in step]
            # the checksum check, and only waits between attempts: no other code runs beside the token
            self.assertEqual(runs, ["sha256sum --check --strict SHA256SUMS && rm SHA256SUMS candidate.json",
                                    "sleep 90", "sleep 300"], name)
            publishes = [step for step in job["steps"] if "pypi-publish" in step.get("uses", "")]
            self.assertEqual(len(publishes), 3, name)
            self.assertEqual(len({json.dumps(p["with"], sort_keys=True) for p in publishes}), 1, name)
            self.assertTrue(all(p["with"]["skip-existing"] == "true" for p in publishes), name)  # a retry resumes
            self.assertNotIn("if", publishes[0])
            self.assertEqual(publishes[0]["id"], "attempt1")
            self.assertEqual(publishes[0]["continue-on-error"], "true")
            self.assertEqual(publishes[1]["if"], "steps.attempt1.outcome == 'failure'")
            self.assertEqual(publishes[1]["continue-on-error"], "true")
            self.assertEqual(publishes[2]["if"], "steps.attempt2.outcome == 'failure'")
            self.assertNotIn("continue-on-error", publishes[2])

    def test_environments_match_their_refs_and_production_never_builds(self):
        workflow = load("release.yml")
        jobs = workflow["jobs"]
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch", "push"})
        self.assertEqual(workflow["on"]["push"], {"tags": ["v*"]})
        self.assertEqual(jobs["testpypi-publish"]["environment"]["name"], "testpypi")
        self.assertEqual(jobs["pypi-publish"]["environment"]["name"], "pypi")

        def reaches(job, start):  # does *job* depend (transitively) on *start*?
            needs = jobs[job].get("needs", [])
            needs = [needs] if isinstance(needs, str) else needs
            return start in needs or any(reaches(n, start) for n in needs)
        self.assertEqual(jobs["build"]["if"], "github.event_name == 'workflow_dispatch'")
        self.assertEqual(jobs["promote"]["if"], "github.event_name == 'push'")
        self.assertTrue(reaches("testpypi-publish", "build"))
        self.assertFalse(reaches("testpypi-publish", "promote"))
        self.assertTrue(reaches("pypi-publish", "promote"))
        self.assertFalse(reaches("pypi-publish", "build"))
        self.assertTrue(reaches("github-release", "pypi-verify"))
        # the published locks come from what PyPI serves, after the upload, and are attested first
        self.assertTrue(reaches("locks", "pypi-verify"))
        self.assertTrue(reaches("github-release", "locks-attest"))
        self.assertNotIn("--find-links", str(jobs["locks"]["steps"]))
        self.assertIn("--pypi", str(jobs["locks"]["steps"]))
        self.assertIn("--find-links dist", str(jobs["install"]["steps"]))  # the rehearsal locks the candidate
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        production = text[text.index("  promote:"):]
        self.assertNotIn("python -m build", production)
        self.assertIn("find-rehearsal", production)
        self.assertIn("run-id:", production)
        self.assertIn("--draft", production)
        self.assertNotIn("gh release edit", production)
        self.assertNotIn("--latest", production)

    def test_the_package_names_are_wolf_eda_throughout(self):
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        self.assertNotRegex(text, r"https://(test\.)?pypi\.org/project/wolf/")
        self.assertNotRegex(text, r'pip install[^\n]*"wolf==')
        self.assertIn("https://pypi.org/project/wolf-eda/", text)

    def test_the_versions_the_workflow_pins_exist_in_the_tooling(self):
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        self.assertRegex(text, r'BUILD_REQS: "build==[\d.]+ twine==[\d.]+"')
        self.assertRegex(text, r'LOCK_PIP: "pip==2[5-9]\.\d+')  # pip lock needs pip 25.1 or newer


class SyntheticTree(unittest.TestCase):
    """A small git repository holding only the files release_check reads."""

    def setUp(self):
        self.rc = load_release_check()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "tree"
        self.write("src/wolf/__init__.py", f'__version__ = "{VERSION}"\n')
        self.write("pyproject.toml", '[project]\nname = "wolf-eda"\ndynamic = ["version"]\n')
        self.write("CHANGELOG.md", f"# Changelog\n\n## {VERSION}\n\n- The first release.\n\n## 0.1.14\n\n- Earlier.\n")
        self.write("docs/man/wolf.1", f'.TH WOLF 1 "December 2026" "WOLF {VERSION}" "User Commands"\n')
        self.write("README.md", f"> **Status: alpha ({VERSION}).** Linux.\n\n" + self.badge(VERSION))
        self.write("CITATION.cff", f"cff-version: 1.2.0\nversion: {VERSION}\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        patcher = mock.patch.object(self.rc, "ROOT", str(self.path))
        patcher.start()
        self.addCleanup(patcher.stop)
        outputs = mock.patch.dict("os.environ", {}, clear=False)
        outputs.start()
        self.addCleanup(outputs.stop)
        import os
        os.environ.pop("GITHUB_OUTPUT", None)
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    @staticmethod
    def badge(version):
        phase = {"a": "alpha", "b": "beta", "rc": "release%20candidate"}[re.search(r"(a|b|rc)\d+$", version).group(1)]
        return (f'<a href="https://pypi.org/project/wolf-eda/{version}/"><img src="https://img.shields.io/badge/'
                f'PyPI-{version}%20%28{phase}%29-blue" alt="PyPI"/></a>\n')

    def write(self, name, text):
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=self.path, check=True, capture_output=True, text=True).stdout.strip()


class SourceTests(SyntheticTree):
    def test_source_agreement_and_tag(self):
        self.git("tag", f"v{VERSION}")
        self.assertEqual(self.rc.check_source(f"v{VERSION}", "main"), VERSION)

    def test_a_conduct_placeholder_blocks_the_release(self):
        self.write("CODE_OF_CONDUCT.md", "Report to CONDUCT_CONTACT_PLACEHOLDER.\n")
        with self.assertRaisesRegex(self.rc.Refused, "CONDUCT_CONTACT"):
            self.rc.check_source(None, None)

    def test_the_tag_must_name_the_version(self):
        with self.assertRaisesRegex(self.rc.Refused, "does not match the package version"):
            self.rc.check_source("v9.9.9", None)

    def test_a_commit_main_never_reviewed_is_refused(self):
        self.git("tag", f"v{VERSION}")
        self.git("checkout", "-q", "-b", "side")
        self.write("README.md", (self.path / "README.md").read_text() + "\nside\n")
        self.git("commit", "-qam", "side")
        with self.assertRaisesRegex(self.rc.Refused, "not in the history of main"):
            self.rc.check_source(None, "main")
        with self.assertRaisesRegex(self.rc.Refused, "points at"):
            self.rc.check_source(f"v{VERSION}", None)

    def test_the_changelog_must_be_final(self):
        changelog = (self.path / "CHANGELOG.md").read_text()
        for edit, why in (
            (changelog.replace(f"## {VERSION}\n", f"## {VERSION} (unreleased)\n", 1), "still marks"),
            (changelog.replace(f"## {VERSION}\n", f"## 9.9.9\n\n- x\n\n## {VERSION}\n", 1), "newest CHANGELOG.md section"),
        ):
            self.write("CHANGELOG.md", edit)
            with self.assertRaisesRegex(self.rc.Refused, why):
                self.rc.check_source(None, None)

    def test_the_man_page_must_name_the_version(self):
        self.write("docs/man/wolf.1", '.TH WOLF 1 "December 2026" "WOLF 0.1.14" "User Commands"\n')
        with self.assertRaisesRegex(self.rc.Refused, "man page|wolf.1"):
            self.rc.check_source(None, None)

    def test_the_readme_status_line_must_name_the_version(self):
        self.write("README.md", "> **Status: alpha (0.1.14).**\n\n" + self.badge(VERSION))
        with self.assertRaisesRegex(self.rc.Refused, "status line"):
            self.rc.check_source(None, None)

    def test_the_version_has_a_single_source(self):
        self.write("pyproject.toml", '[project]\nname = "wolf-eda"\nversion = "1.0"\n')
        with self.assertRaisesRegex(self.rc.Refused, "dynamic"):
            self.rc.source_version()

    def test_the_citation_must_agree(self):
        self.write("CITATION.cff", "cff-version: 1.2.0\nversion: 0.0.1\n")
        with self.assertRaisesRegex(self.rc.Refused, "CITATION.cff"):
            self.rc.check_source(None, None)

    def test_a_zenodo_json_is_refused(self):
        self.write(".zenodo.json", "{}")
        with self.assertRaisesRegex(self.rc.Refused, "zenodo"):
            self.rc.check_source(None, None)


class BadgeTests(unittest.TestCase):
    def test_prerelease_badge_must_name_the_version(self):
        rc = load_release_check()
        good = SyntheticTree.badge("0.2.0a2")
        rc.check_pypi_badge(good, "0.2.0a2", prerelease=True)
        dynamic = ('<a href="https://pypi.org/project/wolf-eda/"><img src="https://img.shields.io/pypi/v/wolf-eda" '
                   'alt="PyPI"/></a>')
        for stale in (dynamic, good.replace("0.2.0a2", "0.2.0a1")):
            with self.assertRaisesRegex(rc.Refused, "PyPI badge"):
                rc.check_pypi_badge(stale, "0.2.0a2", prerelease=True)
        rc.check_pypi_badge(dynamic, "0.2.0", prerelease=False)  # a final release: back to the dynamic badge
        with self.assertRaisesRegex(rc.Refused, "dynamic one again"):
            rc.check_pypi_badge(good, "0.2.0", prerelease=False)


def fake_dist(directory, version, wheel_version=None, code_version=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    wheel = directory / f"wolf_eda-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"wolf_eda-{version}.dist-info/METADATA",
                         f"Metadata-Version: 2.4\nName: wolf-eda\nVersion: {wheel_version or version}\n")
        archive.writestr("wolf/__init__.py", f'__version__ = "{code_version or version}"\n')
    sdist = directory / f"wolf_eda-{version}.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        data = f"Metadata-Version: 2.4\nName: wolf-eda\nVersion: {version}\n".encode()
        info = tarfile.TarInfo(f"wolf_eda-{version}/PKG-INFO")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return wheel, sdist


class ArtifactTests(SyntheticTree):
    def test_artifacts_hashes_and_tampering(self):
        directory = Path(self.directory.name) / "dist"
        wheel, _ = fake_dist(directory, VERSION)
        self.rc.check_artifacts(str(directory), "a" * 40)
        candidate = json.loads((directory / "candidate.json").read_text())
        self.assertEqual(candidate["version"], VERSION)
        self.assertEqual(candidate["commit"], "a" * 40)
        self.assertEqual(candidate["files"][wheel.name], hashlib.sha256(wheel.read_bytes()).hexdigest())
        self.assertEqual(self.rc.verify(str(directory), "a" * 40, VERSION)["version"], VERSION)
        with self.assertRaisesRegex(self.rc.Refused, "built from"):
            self.rc.verify(str(directory), "b" * 40, None)
        with open(wheel, "ab") as handle:
            handle.write(b"tampered")
        with self.assertRaisesRegex(self.rc.Refused, "does not match the recorded"):
            self.rc.verify(str(directory), None, None)

    def test_wrong_metadata_or_code_version_is_refused(self):
        bad = Path(self.directory.name) / "bad"
        fake_dist(bad, VERSION, wheel_version="0.0.1")
        with self.assertRaisesRegex(self.rc.Refused, "wheel metadata says"):
            self.rc.check_artifacts(str(bad), None)
        other = Path(self.directory.name) / "other"
        fake_dist(other, VERSION, code_version="0.0.1")
        with self.assertRaisesRegex(self.rc.Refused, "__version__"):
            self.rc.check_artifacts(str(other), None)

    def test_a_directory_with_other_files_is_refused(self):
        extra = Path(self.directory.name) / "extra"
        fake_dist(extra, VERSION)
        fake_dist(extra, "0.0.1")
        with self.assertRaisesRegex(self.rc.Refused, "must hold exactly"):
            self.rc.check_artifacts(str(extra), None)

    def test_index_state_resumes_or_refuses(self):
        directory = Path(self.directory.name) / "dist"
        fake_dist(directory, VERSION)
        self.rc.check_artifacts(str(directory), None)
        ours = json.loads((directory / "candidate.json").read_text())["files"]
        wheel = next(name for name in ours if name.endswith(".whl"))
        for served, state in ((None, "absent"), ({wheel: ours[wheel]}, "partial"), (dict(ours), "complete")):
            with mock.patch.object(self.rc, "index_files", lambda index, version, s=served: s):
                self.assertEqual(self.rc.index_state(str(directory), "pypi"), state)
        foreign = (
            {wheel: "0" * 64},
            dict(ours, **{f"wolf_eda-{VERSION}-cp312-cp312-linux_x86_64.whl": "1" * 64}),
        )
        for served in foreign:
            with mock.patch.object(self.rc, "index_files", lambda index, version, s=served: s):
                with self.assertRaisesRegex(self.rc.Refused, "never be replaced"):
                    self.rc.index_state(str(directory), "pypi")
                with self.assertRaisesRegex(self.rc.Refused, "serves different files"):
                    self.rc.index_verify(str(directory), "pypi", 0)
        with mock.patch.object(self.rc, "index_files", lambda index, version: {wheel: ours[wheel]}):
            with self.assertRaisesRegex(self.rc.Refused, "still lacks"):
                self.rc.index_verify(str(directory), "pypi", 0)

    def test_release_notes_come_from_the_changelog(self):
        head, body = self.rc.changelog_section(VERSION)
        self.assertEqual(head.split()[0], VERSION)
        self.assertIn("first release", body)
        self.assertNotIn("Earlier", body)  # this version's section only


class RealTreeTests(unittest.TestCase):
    def test_the_real_version_and_changelog_are_readable_by_the_release_check(self):
        rc = load_release_check()
        self.assertEqual(rc.source_version(), __version__)
        head, body = rc.changelog_section(__version__)
        self.assertTrue(body)

    def test_citation_metadata(self):
        cff = yaml.safe_load((ROOT / "CITATION.cff").read_text())
        self.assertEqual(cff["cff-version"], "1.2.0")
        self.assertEqual(cff["type"], "software")
        for key in ("message", "title", "authors", "license", "version", "repository-code"):
            self.assertTrue(cff.get(key), key)
        for author in cff["authors"]:
            self.assertTrue(author.get("family-names") and author.get("given-names"))
            self.assertLessEqual(set(author), {"given-names", "family-names", "name-particle", "orcid",
                                               "affiliation", "email", "website", "alias"})
            if "orcid" in author:
                self.assertRegex(author["orcid"], r"^https://orcid\.org/\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
        self.assertEqual(cff["version"], __version__)
        self.assertEqual(cff["license"], "MIT")
        dois = [cff.get("doi")] + [i["value"] for i in cff.get("identifiers", []) if i["type"] == "doi"]
        for doi in dois:
            self.assertTrue(doi is None or re.fullmatch(r"10\.5281/zenodo\.\d+", doi), doi)  # only Zenodo's DOIs
        self.assertFalse((ROOT / ".zenodo.json").exists())  # CITATION.cff is the one source


LOCK = """lock-version = "1.0"
created-by = "pip"
requires-python = "==3.12.*"
environments = ["python_version == '3.12' and sys_platform == 'linux' and platform_machine == 'x86_64'"]

[[packages]]
name = "wolf-eda"
version = "1.2.3"

[[packages.wheels]]
name = "wolf_eda-1.2.3-py3-none-any.whl"
url = "https://files.pythonhosted.org/packages/aa/bb/cc/wolf_eda-1.2.3-py3-none-any.whl"

[packages.wheels.hashes]
sha256 = "%s"

[[packages]]
name = "pyyaml"
version = "6.0.3"

[[packages.wheels]]
name = "pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"
url = "https://files.pythonhosted.org/packages/dd/ee/ff/pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"

[packages.wheels.hashes]
sha256 = "%s"
"""


class LockTests(unittest.TestCase):
    def setUp(self):
        self.rc = load_release_check()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.name = "pylock.wolf-eda-1-2-3-py312-x86_64.toml"
        self.sums = self.path / "SHA256SUMS"
        self.sums.write_text(f"{'a' * 64}  wolf_eda-1.2.3-py3-none-any.whl\n{'c' * 64}  wolf_eda-1.2.3.tar.gz\n")
        self.good = LOCK % ("a" * 64, "b" * 64)

    def refused(self, text, name=None, version="1.2.3", match=""):
        target = self.path / (name or self.name)
        target.write_text(text)
        with self.assertRaisesRegex(self.rc.Refused, match):
            self.rc.check_lock(str(target), version, str(self.sums))
        target.unlink()

    def test_a_good_lock_passes_and_names_follow_the_scheme(self):
        (self.path / self.name).write_text(self.good)
        packages = self.rc.check_lock(str(self.path / self.name), "1.2.3", str(self.sums))
        self.assertEqual(set(packages), {"wolf-eda", "pyyaml"})
        self.assertEqual(self.rc.lock_name("1.2.3", "3.12"), self.name)

    def test_a_lock_that_does_not_match_is_refused(self):
        self.refused(self.good, version="1.2.4", match="expected 1.2.4")
        self.refused(LOCK % ("d" * 64, "b" * 64), match="the release records")  # not the released wheel
        self.refused(self.good.replace("==3.12.*", "==3.11.*"), match="requires-python")  # label disagrees with name
        self.refused(self.good.replace('sha256 = "' + "b" * 64 + '"', 'md5 = "x"'), match="no SHA-256")
        self.refused(self.good.replace("https://files.pythonhosted.org/packages/dd", "https://example.org/dd"),
                     match="not https")
        self.refused(self.good.replace('[[packages.wheels]]\nname = "pyyaml', '[packages.sdist]\nname = "pyyaml'),
                     match="sdist")
        self.refused(self.good, name="pylock.toml", match="expected a name like")

    def test_only_pure_or_manylinux_wheels_of_the_locked_architecture_are_allowed(self):
        wrong_arch = self.good.replace("manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64",
                                       "manylinux2014_aarch64.manylinux_2_17_aarch64.manylinux_2_28_aarch64")
        self.refused(wrong_arch, match="neither a pure-Python wheel nor a manylinux x86_64 wheel")
        self.refused(self.good.replace("cp312-manylinux2014", "cp312-win_amd64").replace(
            "manylinux_2_17_x86_64.manylinux_2_28_x86_64", "x"), match="neither a pure-Python")


if __name__ == "__main__":
    unittest.main()
