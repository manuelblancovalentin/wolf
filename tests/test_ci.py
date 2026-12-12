"""The CI workflow is part of the product's contract: what it tests must be
what the package claims to support, and nothing in it may move under it."""

from pathlib import Path
import re
import unittest

import yaml

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)(?:\s*#\s*(\S+))?\s*$", re.M)
FULL_SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


class WorkflowTests(unittest.TestCase):
    def test_there_is_a_ci_workflow(self):
        self.assertIn("ci.yml", [path.name for path in WORKFLOWS])

    def test_every_action_is_pinned_to_a_full_commit_sha_with_its_version(self):
        for path in WORKFLOWS:
            for reference, version in USES.findall(path.read_text(encoding="utf-8")):
                if reference.startswith("./"):
                    continue
                self.assertRegex(reference, FULL_SHA, f"{path.name}: {reference}")
                self.assertRegex(version or "", r"^v\d", f"{path.name}: {reference} has no version comment")

    def test_permissions_are_minimal_at_the_top(self):
        for path in WORKFLOWS:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertIn("permissions", document, path.name)
            if path.name == "release.yml":  # nothing by default; every job states its own (tests/test_release.py)
                self.assertEqual(document["permissions"], {})
                continue
            self.assertEqual(document["permissions"].get("contents"), "read", path.name)

    def test_the_matrix_is_the_supported_python_versions(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        classified = sorted(
            entry.rsplit(" ", 1)[1] for entry in project["classifiers"]
            if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", entry)
        )
        document = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
        matrix = document["jobs"]["test"]["strategy"]["matrix"]["python"]
        self.assertEqual(sorted(matrix), classified)
        self.assertEqual(project["requires-python"], f">={min(classified, key=lambda v: int(v.split('.')[1]))}")

    def test_checkout_does_not_keep_credentials(self):
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("persist-credentials: false", text)


if __name__ == "__main__":
    unittest.main()
