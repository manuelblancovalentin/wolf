import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from wolf import resources
from wolf.legacy import LegacyCommandError, _legacy_root
from wolf.package.registry import registry_root
from wolf.paths import builtin_flow_root
from wolf.shell import integration_path


class BundledFileLookupTests(unittest.TestCase):
    """Every kind of bundled file is found from where WOLF is installed."""

    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("WOLF_LEGACY_ROOT", "WOLF_REGISTRY"):
            os.environ.pop(name, None)

    def test_the_runner_and_environment_handler_are_found(self):
        root = _legacy_root()
        self.assertTrue((root / "bin" / "wolf.env").is_file())
        self.assertTrue((root / "bin" / "wolf.run").is_file())
        self.assertTrue((root / "bin" / "backends" / "orfs.sh").is_file())
        self.assertTrue((root / "bin" / "yaml_helper.py").is_file())

    def test_the_activation_templates_are_found(self):
        for name in ("activate.template", "deactivate.template"):
            self.assertTrue((resources.data_path(f"templates/{name}")).is_file(), name)

    def test_the_bundled_flow_is_found(self):
        flow = builtin_flow_root("cadence-genus")
        self.assertTrue((flow / "common_steps.tcl").is_file())

    def test_the_registry_is_found(self):
        self.assertTrue(registry_root().is_dir())
        self.assertTrue(any(registry_root().rglob("*.yaml")))

    def test_the_shell_integrations_are_found(self):
        for shell in ("bash", "zsh"):
            self.assertTrue(integration_path(shell).is_file(), shell)


class OverrideAndMissingTests(unittest.TestCase):
    def test_an_override_directory_wins(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "bin").mkdir()
            (Path(directory) / "bin" / "wolf.env").write_text("# stub\n")
            with mock.patch.dict(os.environ, {"WOLF_LEGACY_ROOT": directory}):
                self.assertEqual(_legacy_root(), Path(directory).resolve())

    def test_an_override_without_the_file_falls_through_to_the_install(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"WOLF_LEGACY_ROOT": directory}):
                self.assertNotEqual(_legacy_root(), Path(directory).resolve())

    def test_a_file_nobody_ships_is_none_and_a_missing_flow_raises(self):
        self.assertIsNone(resources.data_path("bin/does-not-exist"))
        with self.assertRaises(FileNotFoundError):
            builtin_flow_root("no-such-flow")

    def test_a_missing_legacy_root_is_a_clear_error(self):
        with mock.patch("wolf.legacy.data_root", return_value=None):
            with self.assertRaises(LegacyCommandError):
                _legacy_root()


if __name__ == "__main__":
    unittest.main()
