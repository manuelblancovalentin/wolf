"""`wolf snapshot --setup` (wolf.setup/v1): every variable a run set and
passed to Flowtool, read only from the run's own frozen files."""

from pathlib import Path
import tempfile
import unittest

import yaml

from wolf.run_setup import SETUP_SCHEMA, build_setup_document


class BuildSetupDocumentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-run-setup-")
        self.run = Path(self.temporary.name) / "demo.4"
        self.run.mkdir()
        (self.run / "wolf.resolved.yaml").write_text(yaml.safe_dump({
            "design": {"name": "demo"}, "from_stage": "route", "to_stage": "postroute",
            "execution": {"commands": [["flowtool", "-from", "route", "-to", "route", "-interactive"]]},
        }), encoding="utf-8")
        (self.run / "setup.demo.yaml").write_text(yaml.safe_dump({
            "design_name": "demo",
            "max_cpus_per_server": 16,
            "run_directory": "/abs/run/demo.4",
            "cts_target_skew": 0.05,
            "library_sets": {"tt": {"library_files": {"9T": {"lvt": ["/pdk/a.lib", "/pdk/b.lib"]}}}},
            "constraint_modes": [{"name": "func", "sdc": ["/x.sdc"]}],
            "inject": {"top/blk_a": {"pre": ["echo"]}},
            "empty_map": {},
            "init_power_intent_files": None,
        }, sort_keys=False), encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def _rows(self, document):
        return {row["name"]: row for row in document["variables"]}

    def test_no_setup_yaml_means_no_document(self):
        (self.run / "setup.demo.yaml").unlink()
        self.assertIsNone(build_setup_document(self.run))

    def test_values_are_leaves_with_dotted_names_and_paths_kept(self):
        document = build_setup_document(self.run)
        self.assertEqual(document["schema"], SETUP_SCHEMA)
        self.assertEqual(document["run_id"], "demo.4")
        rows = self._rows(document)
        self.assertEqual(rows["library_sets.tt.library_files.9T.lvt"]["value"], ["/pdk/a.lib", "/pdk/b.lib"])
        self.assertEqual(rows["library_sets.tt.library_files.9T.lvt"]["type"], "list")
        self.assertEqual(rows["constraint_modes.0.name"]["value"], "func")
        self.assertEqual(rows["run_directory"]["value"], "/abs/run/demo.4")
        self.assertEqual(rows["init_power_intent_files"]["type"], "null")
        self.assertNotIn("empty_map", rows)
        for row in document["variables"]:
            self.assertNotIsInstance(row["value"], dict)

    def test_a_name_with_a_hierarchy_path_is_withheld_and_counted(self):
        document = build_setup_document(self.run)
        self.assertEqual(document["withheld"], 1)
        self.assertFalse(any("blk_a" in row["name"] for row in document["variables"]))

    def test_without_recorded_origins_only_wolf_injected_keys_are_inferred(self):
        document = build_setup_document(self.run)
        rows = self._rows(document)
        self.assertFalse(document["origins_recorded"])
        self.assertEqual((rows["run_directory"]["origin"], rows["run_directory"].get("inferred")), ("run", True))
        self.assertEqual(rows["design_name"]["origin"], "environment")
        self.assertEqual(rows["library_sets.tt.library_files.9T.lvt"]["origin"], "technology")
        self.assertIsNone(rows["cts_target_skew"]["origin"])
        self.assertNotIn("inferred", rows["cts_target_skew"])

    def test_recorded_origins_and_overrides_apply_to_every_nested_leaf(self):
        (self.run / "wolf.setup-origins.yaml").write_text(yaml.safe_dump({
            "schema": "wolf.setup-origins/v1", "setup_yaml": "setup.demo.yaml",
            "keys": {
                "cts_target_skew": {"origin": "setup", "overridden": ["flow"]},
                "library_sets": {"origin": "technology", "overridden": []},
            },
        }), encoding="utf-8")
        document = build_setup_document(self.run)
        rows = self._rows(document)
        self.assertTrue(document["origins_recorded"])
        self.assertEqual(rows["cts_target_skew"]["origin"], "setup")
        self.assertEqual(rows["cts_target_skew"]["overridden"], ["flow"])
        self.assertNotIn("overridden", rows["library_sets.tt.library_files.9T.lvt"])
        self.assertIsNone(rows["design_name"]["origin"])

    def test_command_line_and_groups(self):
        rows = self._rows(build_setup_document(self.run))
        self.assertEqual(rows["run_tag"], {
            "name": "run_tag", "value": "demo.4", "group": "run", "origin": "command-line",
            "file": "wolf.resolved.yaml", "type": "string",
        })
        self.assertTrue(rows["interactive"]["value"])
        self.assertEqual(rows["from_stage"]["value"], "route")
        self.assertEqual(rows["cts_target_skew"]["group"], "cts")
        self.assertEqual(rows["max_cpus_per_server"]["group"], "run")
        self.assertEqual(rows["cts_target_skew"]["file"], "setup.demo.yaml")

    def test_enabled_flow_features_are_listed(self):
        (self.run / "flow.demo.yaml").write_text(yaml.safe_dump({"features": ["report_inline"]}), encoding="utf-8")
        rows = self._rows(build_setup_document(self.run))
        self.assertEqual(rows["features"]["value"], ["report_inline"])
        self.assertEqual(rows["features"]["file"], "flow.demo.yaml")


if __name__ == "__main__":
    unittest.main()
