"""The documentation is tested: references are current, the quick start runs as
written, install commands pin the current version, relative links resolve, and no
private material is published."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from wolf import __version__

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def _tracked_files():
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, stdout=subprocess.PIPE, check=False,
    )
    if listing.returncode != 0:  # an sdist has no repository
        return [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]
    return [ROOT / name for name in listing.stdout.decode().split("\0") if name]


def _text(path):
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


class GeneratedReferenceTests(unittest.TestCase):
    def test_the_cli_reference_is_current(self):
        import gen_reference

        self.assertEqual(
            (ROOT / "docs" / "reference" / "cli.md").read_text(encoding="utf-8"),
            gen_reference.render(),
            "docs/reference/cli.md is out of date: run python tools/gen_reference.py",
        )


class QuickStartTests(unittest.TestCase):
    def test_the_quick_start_runs_as_written(self):
        text = (ROOT / "docs" / "quickstart.md").read_text(encoding="utf-8")
        block = re.search(r"```bash\n(.*?)```", text, re.S).group(1)
        with tempfile.TemporaryDirectory() as directory:
            shim = Path(directory) / "bin"
            shim.mkdir()
            (shim / "wolf").write_text(f'#!/bin/sh\nexec "{sys.executable}" -m wolf.cli "$@"\n')
            (shim / "wolf").chmod(0o755)
            home = Path(directory) / "home"
            home.mkdir()
            env = dict(os.environ, HOME=str(home), NO_COLOR="1",
                       PATH=f"{shim}{os.pathsep}{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
                       PYTHONPATH=str(ROOT / "src"))
            env.pop("WOLF_HOME", None)
            result = subprocess.run(["bash", "-e", "-c", block], env=env, cwd=directory,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn(f"wolf {__version__}", result.stdout)
        self.assertRegex(result.stdout, r"(?m)^\W*demo\s*$")
        self.assertIn("orfs", result.stdout)
        self.assertIn("wolf.catalog/v1", result.stdout)


class InstallDocsTests(unittest.TestCase):
    PINNED = f'wolf-eda=={__version__}'

    def test_install_commands_pin_the_current_version(self):
        for name in ("README.md", "docs/install.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(self.PINNED, text, name)

    def test_no_install_command_leaves_the_version_unpinned(self):
        for name in ("README.md", "docs/install.md", "docs/quickstart.md", "docs/troubleshooting.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for block in re.findall(r"```(?:bash|text|sh)?\n(.*?)```", text, re.S):
                for line in block.splitlines():
                    if re.search(r"(pip|pipx|uv tool)\s+install\b", line) and "wolf-eda" in line:
                        self.assertRegex(line, r"wolf-eda(==|\")|<version>|\$V|git\+https", f"{name}: {line}")

    def test_the_unrelated_wolf_package_is_warned_about(self):
        for name in ("README.md", "docs/install.md"):
            self.assertIn("unrelated", (ROOT / name).read_text(encoding="utf-8"), name)

    def test_all_three_profiles_are_documented(self):
        text = (ROOT / "docs" / "install.md").read_text(encoding="utf-8")
        for heading in ("## 1. Personal", "## 2. Global", "## 3. Managed"):
            self.assertIn(heading, text)

    def test_the_readme_status_line_and_badge_name_the_current_version(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"**Status: alpha ({__version__}).**", text)
        self.assertIn(f"/project/wolf-eda/{__version__}/", text)

    def test_the_citation_names_the_current_version(self):
        text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
        self.assertRegex(text, rf"(?m)^version: {re.escape(__version__)}$")
        self.assertNotIn(".zenodo.json", [p.name for p in _tracked_files()])


class LinkTests(unittest.TestCase):
    LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")

    def test_relative_links_in_markdown_resolve(self):
        problems = []
        for path in _tracked_files():
            if path.suffix != ".md":
                continue
            text = _text(path) or ""
            text = re.sub(r"```.*?```", "", text, flags=re.S)
            for target in self.LINK.findall(text):
                if re.match(r"[a-z]+:", target) or target.startswith("#"):
                    continue
                relative = target.split("#", 1)[0]
                if relative and not (path.parent / relative).exists():
                    problems.append(f"{path.relative_to(ROOT)} -> {target}")
        self.assertEqual(problems, [])


GENERIC_BANNED = re.compile(
    r"/home/(?!you\b|user\b)[a-z]|/Users/[a-z]|/mnt/raid|/asic/|/projects/|\.fnal\.gov|"
    r"rebuild-wolf|@gmail\.|@[\w-]+\.(?:edu|gov)\b|PLACEHOLDER_REMOVE",
    re.I,
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.(?:com|edu|gov|org|net|me|io)\b")
ALLOWED_EMAIL = re.compile(r"(?:noreply|example)\b", re.I)


class PrivacyTests(unittest.TestCase):
    """A maintained list of banned patterns. This file holds only classes of private
    material (home and institutional paths, personal email); names of private hosts and
    projects are not written here, because this file is published. Put those, one regular
    expression per line, in a file named by WOLF_BANNED_PATTERNS_FILE: the maintainer's
    own runs apply them, and CI applies the generic list."""

    SELF = Path(__file__).resolve()
    DEFINES_PATTERNS = {SELF, (ROOT / "tools" / "check_dist.py").resolve()}  # they state the classes they refuse

    def _scan(self, pattern):
        hits = []
        for path in _tracked_files():
            if path.resolve() in self.DEFINES_PATTERNS:
                continue
            text = _text(path)
            if text is None:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{number}")
        return hits

    def test_no_private_paths_or_addresses_are_published(self):
        self.assertEqual(self._scan(GENERIC_BANNED), [])

    def test_no_email_address_is_published_but_placeholders_and_noreply(self):
        hits = []
        for path in _tracked_files():
            if path.resolve() in self.DEFINES_PATTERNS:
                continue
            text = _text(path)
            if text is None:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                for address in EMAIL.findall(line):
                    if not ALLOWED_EMAIL.search(address):
                        hits.append(f"{path.relative_to(ROOT)}:{number}: {address}")
        self.assertEqual(hits, [])

    def test_the_maintainers_private_list_matches_nothing(self):
        listing = os.environ.get("WOLF_BANNED_PATTERNS_FILE")
        if not listing:
            self.skipTest("WOLF_BANNED_PATTERNS_FILE is not set")
        patterns = [line.strip() for line in Path(listing).read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")]
        self.assertTrue(patterns)
        self.assertEqual(self._scan(re.compile("|".join(patterns), re.I)), [])


if __name__ == "__main__":
    unittest.main()
