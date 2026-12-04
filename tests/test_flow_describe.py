"""`wolf flow describe` -- a flow package's own real stage/step
structure and each leaf step's own real Tcl body, independent of any
particular run. Fixture mirrors the YAML-native (Flowkit-style) flow
shape already exercised in `tests/test_cadence_genus.py`'s
`FlowkitProjectFlowTests`, installed as a local-path package so
`build_flow_description` resolves it exactly as it would a real one."""

import datetime
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import yaml

from wolf.flow_describe import FLOW_DESCRIBE_SCHEMA, build_flow_description


class FlowDescribeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-flow-describe-")
        self.root = Path(self.temporary.name)

        self.content_path = self.root / "content"
        self.content_path.mkdir(parents=True)
        (self.content_path / "flow.yaml").write_text(
            "flow_current:\n"
            "  - implementation\n"
            "default_flow_steps:\n"
            "  - common_steps.tcl\n"
            "flows:\n"
            "  implementation:\n"
            "    args: -tool innovus -skip_metric\n"
            "    steps:\n"
            "      - floorplan:\n"
            "          steps:\n"
            "            - block_start:\n"
            "            - block_finish:\n"
            "      - prects:\n"
            "          steps:\n"
            "            - block_start:\n"
            "            - cts_manage_skew_groups:\n"
            "            - long_step:\n"
            "            - undocumented_step:\n"
            "                enabled: \"tmr_design && !report_none\"\n",
            encoding="utf-8",
        )
        (self.content_path / "common_steps.tcl").write_text(
            "create_flow_step -name block_start -owner cadence {\n"
            "    set_db flow_write_db_common false\n"
            "}\n"
            "create_flow_step -name block_finish -owner cadence {\n"
            "    puts done\n"
            "}\n"
            "create_flow_step -name cts_manage_skew_groups -owner cadence {\n"
            "    if {0} {\n"
            "        create_skew_group -name SG_Clksync_d -exclusive_sinks {\n"
            "            Periphery/Clk_manager/Clksync_dA_reg/CP\n"
            "        }\n"
            "    }\n"
            "}\n"
            "create_flow_step -name long_step -owner cadence {\n"
            + "\n".join(f"    puts {index}" for index in range(500)) + "\n"
            "}\n",
            encoding="utf-8",
        )

        self.registry_root = self.root / "registry"
        (self.registry_root / "flow").mkdir(parents=True)
        (self.registry_root / "flow" / "fixture.yaml").write_text(
            yaml.safe_dump({
                "schema_version": 1, "kind": "flow", "name": "fixture",
                "description": "fixture flow package",
                "source": {
                    "type": "local-path", "root": str(self.content_path),
                    "revision": "fixture-revision-1",
                },
                "validation": {"required_paths": ["flow.yaml"]},
                "metadata": {"flow": {
                    "backend": "cadence-flowtool",
                    "scripts": {"flow_template": "flow.yaml"},
                }},
            }),
            encoding="utf-8",
        )

        self.environment = mock.patch.dict(
            os.environ,
            {
                "WOLF_HOME": str(self.root / "wolf-home"),
                "XDG_CONFIG_HOME": str(self.root / "config"),
                "WOLF_REGISTRY": str(self.registry_root),
            },
            clear=False,
        )
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def _install(self):
        from wolf.package import PackageRegistry, PackageStore

        manifest = PackageRegistry().get("flow/fixture")
        store = PackageStore()
        installation = store.installation_path(manifest)
        installation.mkdir(parents=True)
        (installation / "installed.yaml").write_text(
            yaml.safe_dump({
                "package": str(manifest.identifier), "revision": manifest.revision,
                "content_path": str(self.content_path),
                "installed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "source_revision": manifest.revision,
                "registry": {"name": manifest.registry_name, "type": manifest.registry_type},
            }),
            encoding="utf-8",
        )

    def test_not_installed_raises_value_error(self):
        with self.assertRaisesRegex(ValueError, "not installed"):
            build_flow_description("flow/fixture")

    def test_schema_package_and_revision(self):
        self._install()
        document = build_flow_description("flow/fixture")
        self.assertEqual(document["schema"], FLOW_DESCRIBE_SCHEMA)
        self.assertEqual(document["package"], "flow/fixture")
        self.assertEqual(document["revision"], "fixture-revision-1")

    def test_stage_and_step_structure_matches_the_yaml_flow(self):
        self._install()
        document = build_flow_description("flow/fixture")
        self.assertEqual([stage["name"] for stage in document["stages"]], ["floorplan", "prects"])
        prects = next(stage for stage in document["stages"] if stage["name"] == "prects")
        self.assertEqual(
            [step["name"] for step in prects["steps"]],
            ["block_start", "cts_manage_skew_groups", "long_step", "undocumented_step"],
        )

    def test_a_feature_condition_is_shown_on_its_step(self):
        self._install()
        prects = next(stage for stage in build_flow_description("flow/fixture")["stages"] if stage["name"] == "prects")
        steps = {step["name"]: step for step in prects["steps"]}
        self.assertEqual(steps["undocumented_step"]["enabled"], "tmr_design && !report_none")
        self.assertNotIn("enabled", steps["block_start"])

    def test_a_leaf_steps_real_tcl_body_is_extracted(self):
        self._install()
        document = build_flow_description("flow/fixture")
        floorplan = next(stage for stage in document["stages"] if stage["name"] == "floorplan")
        block_start = next(step for step in floorplan["steps"] if step["name"] == "block_start")
        self.assertIn("flow_write_db_common", block_start["definition"])
        self.assertFalse(block_start["truncated"])
        self.assertIsNone(block_start["description"])

    def test_a_body_past_the_line_cap_is_truncated_not_dropped(self):
        self._install()
        document = build_flow_description("flow/fixture")
        prects = next(stage for stage in document["stages"] if stage["name"] == "prects")
        long_step = next(step for step in prects["steps"] if step["name"] == "long_step")
        self.assertIsNotNone(long_step["definition"])
        self.assertTrue(long_step["truncated"])

    def test_a_step_with_no_known_body_reports_none_not_a_guess(self):
        self._install()
        document = build_flow_description("flow/fixture")
        prects = next(stage for stage in document["stages"] if stage["name"] == "prects")
        undocumented = next(step for step in prects["steps"] if step["name"] == "undocumented_step")
        self.assertIsNone(undocumented["definition"])
        self.assertFalse(undocumented["truncated"])

    def test_a_body_with_a_hierarchical_path_is_withheld_not_leaked(self):
        self._install()
        document = build_flow_description("flow/fixture")
        prects = next(stage for stage in document["stages"] if stage["name"] == "prects")
        skew = next(step for step in prects["steps"] if step["name"] == "cts_manage_skew_groups")
        self.assertIsNone(skew["definition"])
        self.assertEqual(skew["withheld"], "design-hierarchy-reference")
        blob = yaml.safe_dump(document)
        self.assertNotIn("Clksync_dA_reg", blob)
        self.assertNotIn("Clk_manager", blob)

    def test_no_absolute_content_path_leaks_into_the_document(self):
        self._install()
        document = build_flow_description("flow/fixture")
        blob = yaml.safe_dump(document)
        self.assertNotIn(str(self.content_path), blob)


if __name__ == "__main__":
    unittest.main()
