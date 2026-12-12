import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from wolf.cli import build_parser, main
from wolf.commands.completion import candidates, command_complete
from wolf.config import ConfigStore


class CompletionProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-completion-")
        self.root = Path(self.temporary.name)
        for name in ("alpha", "analog test", "beta"):
            (self.root / "envs" / name).mkdir(parents=True)
        self.environment = mock.patch.dict(
            os.environ,
            {
                "WOLF_HOME": str(self.root),
                "WOLF_REGISTRY": str(Path(__file__).resolve().parents[1] / "src" / "wolf" / "_data" / "registry"),
                "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            },
            clear=False,
        )
        self.environment.start()
        self.parser = build_parser()

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_top_level_commands_and_options_exclude_internal_protocols(self):
        values = candidates(self.parser, [""])
        self.assertIn("activate", values)
        self.assertIn("run", values)
        self.assertIn("--help", values)
        self.assertIn("--version", values)
        self.assertNotIn("_complete", values)
        self.assertNotIn("_shell-activate", values)

    def test_nested_commands_and_options_are_contextual(self):
        self.assertEqual(candidates(self.parser, ["env", ""]),
                         ["auto-setup", "clone", "create", "describe", "list", "menu", "remove", "set", "unset"])
        self.assertEqual(candidates(self.parser, ["env", "remove", "--"]),
                         ["--help", "--yes"])
        self.assertIn("--environment", candidates(self.parser, ["run", "--e"]))

    def test_environment_names_complete_by_prefix_and_preserve_spaces(self):
        self.assertEqual(candidates(self.parser, ["activate", "a"]),
                         ["alpha", "analog test"])
        self.assertEqual(candidates(self.parser, ["info", "b"]), ["beta"])
        self.assertEqual(candidates(self.parser, ["env", "clone", "a"]),
                         ["alpha", "analog test"])
        self.assertEqual(candidates(self.parser, ["env", "set", "alpha", ""]), [])
        self.assertEqual(candidates(self.parser, ["run", "--environment", "a"]),
                         ["alpha", "analog test"])

    def test_backend_names_complete_for_info_and_run(self):
        self.assertEqual(candidates(self.parser, ["backend", "info", "o"]), ["orfs"])
        self.assertEqual(candidates(self.parser, ["run", "--backend=o"]),
                         ["--backend=orfs"])

    def test_stage_names_complete_for_run_from_and_to(self):
        """-from/-to (the flow stage range flags) complete against the
        real, fixed stage names Cadence Genus/Innovus runs validate
        against (STAGE_ORDER, both the Genus synthesis stages and the
        Innovus implementation stages) -- the one thing that makes
        "which stage do I even pass here" discoverable without reading
        the flow Tcl."""
        self.assertEqual(candidates(self.parser, ["run", "-from", ""]), [
            "cts", "floorplan", "postcts", "postroute", "prects", "route",
            "syn_generic", "syn_map", "syn_opt",
        ])
        self.assertEqual(candidates(self.parser, ["run", "-to", "syn_"]), ["syn_generic", "syn_map", "syn_opt"])

    def test_stage_names_fall_back_to_the_bundled_set_when_the_environment_cannot_resolve(self):
        """--environment alpha has no wolf.yaml at all in this fixture
        -- an unresolvable environment (or any other failure) must
        degrade to the bundled stage names, never hang or raise."""
        self.assertEqual(
            candidates(self.parser, ["run", "--environment", "alpha", "-from", ""]), [
                "cts", "floorplan", "postcts", "postroute", "prects", "route",
                "syn_generic", "syn_map", "syn_opt",
            ],
        )

    def test_package_identifiers_complete_for_info_and_install(self):
        self.assertEqual(candidates(self.parser, ["install", "r"]), ["rtl/aes", "rtl/ibex", "rtl/ibex-fabulous-mvp"])
        self.assertEqual(candidates(self.parser, ["package", "info", "p"]), ["pdk/asap7"])
        self.assertEqual(
            candidates(self.parser, ["install", ""]),
            ["flow/orfs", "pdk/asap7", "rtl/aes", "rtl/ibex", "rtl/ibex-fabulous-mvp"],
        )

    def test_config_and_registry_candidates_are_offline(self):
        local = self.root / "local-registry"
        local.mkdir()
        document = ConfigStore().load()
        document["registries"]["lab"] = {
            "type": "local", "source": str(local), "priority": 100,
        }
        ConfigStore().write(document)
        self.assertIn("paths.packages", candidates(self.parser, ["config", "get", "paths.p"]))
        self.assertEqual(candidates(self.parser, ["registry", "info", "l"]), ["lab"])
        self.assertEqual(candidates(self.parser, ["registry", "remove", ""]), ["lab"])

    def test_machine_protocol_has_no_ui_header(self):
        args = self.parser.parse_args(["_complete", "--", "activate", "b"])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(command_complete(args), 0)
        self.assertEqual(output.getvalue(), "beta\n")

    def test_completing_help_option_does_not_emit_a_ui_header(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["_complete", "--", "run", "-h"]), 0)
        self.assertEqual(output.getvalue(), "-h\n")


if __name__ == "__main__":
    unittest.main()
