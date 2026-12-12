"""One version source (wolf.__version__); every other place that names the
current version is checked against it."""

from pathlib import Path
import re
import unittest

from wolf import __version__

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
FORM = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?$")


class VersionTests(unittest.TestCase):
    def test_the_version_has_a_form_wolf_publishes(self):
        self.assertRegex(__version__, FORM)

    def test_the_build_reads_the_version_from_the_package_only(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("version", project["project"]["dynamic"])
        self.assertNotIn("version", {key for key in project["project"] if key != "dynamic"})
        self.assertEqual(project["tool"]["hatch"]["version"]["path"], "src/wolf/__init__.py")

    def test_the_top_changelog_section_is_the_current_version(self):
        headings = re.findall(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        self.assertEqual(headings[0], __version__)

    def test_the_man_page_header_names_the_current_version(self):
        header = (ROOT / "docs" / "man" / "wolf.1").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn(f'"WOLF {__version__}"', header)

    def test_the_supported_python_versions_have_classifiers(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(project["requires-python"], ">=3.10")
        for minor in range(10, 15):
            self.assertIn(f"Programming Language :: Python :: 3.{minor}", project["classifiers"])


if __name__ == "__main__":
    unittest.main()
