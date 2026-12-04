"""CLI-level tests for `wolf flow describe`."""

import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


class WolfFlowDescribeCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-flow-describe-cli-")
        self.root = Path(self.temporary.name)

        self.content_path = self.root / "content"
        self.content_path.mkdir(parents=True)
        (self.content_path / "flow.yaml").write_text(
            "flow_current:\n"
            "  - implementation\n"
            "flows:\n"
            "  implementation:\n"
            "    args: -tool innovus -skip_metric\n"
            "    steps:\n"
            "      - floorplan:\n"
            "          steps:\n"
            "            - block_start:\n",
            encoding="utf-8",
        )
        (self.content_path / "common_steps.tcl").write_text(
            "create_flow_step -name block_start -owner cadence {\n"
            "    set_db flow_write_db_common false\n"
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

        self.environment = os.environ.copy()
        self.environment.update({
            "WOLF_HOME": str(self.root / "wolf-home"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "WOLF_REGISTRY": str(self.registry_root),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        })

        installation = self.root / "wolf-home" / "packages" / "flow" / "fixture" / "fixture-revision-1"
        installation.mkdir(parents=True)
        (installation / "installed.yaml").write_text(
            yaml.safe_dump({
                "package": "flow/fixture", "revision": "fixture-revision-1",
                "content_path": str(self.content_path),
                "installed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "source_revision": "fixture-revision-1",
                "registry": {"name": "builtin", "type": "builtin"},
            }),
            encoding="utf-8",
        )

    def tearDown(self):
        self.temporary.cleanup()

    def wolf(self, *arguments):
        return subprocess.run(
            [sys.executable, "-m", "wolf.cli", *arguments], cwd="/",
            env=self.environment, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False,
        )

    def test_json_output_parses_as_the_documented_schema(self):
        result = self.wolf("flow", "describe", "flow/fixture", "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["schema"], "wolf.flow-describe/v1")
        self.assertEqual(document["package"], "flow/fixture")
        floorplan = next(stage for stage in document["stages"] if stage["name"] == "floorplan")
        block_start = next(step for step in floorplan["steps"] if step["name"] == "block_start")
        self.assertIn("flow_write_db_common", block_start["definition"])

    def test_human_output_prints_without_raising(self):
        result = self.wolf("flow", "describe", "flow/fixture")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("floorplan", result.stdout)

    def test_an_unknown_package_fails_with_a_clear_message(self):
        result = self.wolf("flow", "describe", "flow/does-not-exist")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown WOLF package", result.stderr)


if __name__ == "__main__":
    unittest.main()
