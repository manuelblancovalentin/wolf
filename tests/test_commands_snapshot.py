"""CLI-level tests for `wolf snapshot` -- an on-demand, read-only
command that never writes anything itself."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


class WolfSnapshotCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-snapshot-cli-")
        self.root = Path(self.temporary.name)
        self.run_directory = self.root / "workspace" / "demo" / "demo.asap7" / "demo.1"
        self.run_directory.mkdir(parents=True)
        (self.run_directory / "wolf.resolved.yaml").write_text(
            yaml.safe_dump({
                "schema": "wolf.resolved-run/v1",
                "design": {"name": "demo", "top": "demo_top"},
                "backend": {"name": "cadence-flowtool"},
                "sources": [], "constraints": {"files": [], "lines": []},
                "technology": {"package": "pdk/asap7", "revision": "r1"},
                "packages": [{"id": "pdk/asap7", "revision": "r1"}],
            }),
            encoding="utf-8",
        )
        (self.run_directory / "outputs").mkdir()
        (self.run_directory / "outputs" / "demo.postroute.gds").write_text("x", encoding="utf-8")
        (self.run_directory / "reports" / "postroute").mkdir(parents=True)
        (self.run_directory / "reports" / "postroute" / "area.postroute.rpt").write_text(
            "x", encoding="utf-8",
        )
        self.environment = os.environ.copy()
        self.environment.update({
            "WOLF_HOME": str(self.root / "wolf-home"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        })

    def tearDown(self):
        self.temporary.cleanup()

    def wolf(self, *arguments):
        return subprocess.run(
            [sys.executable, "-m", "wolf.cli", *arguments], cwd="/",
            env=self.environment, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False,
        )

    def _all_files(self) -> list[str]:
        return sorted(str(p) for p in self.root.rglob("*") if p.is_file())

    def test_json_output_parses_as_the_documented_schema(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["schema"], "wolf.snapshot/v1")
        self.assertEqual(document["run"]["design"], "demo")
        postroute = next(stage for stage in document["stages"] if stage["name"] == "postroute")
        self.assertEqual(postroute["outputs"], ["outputs/demo.postroute.gds"])

    def test_human_output_prints_without_raising(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("postroute", result.stdout)
        self.assertIn("No dependency graph", result.stdout)

    def test_a_nonexistent_run_fails_with_the_same_message_shape_as_status(self):
        missing = self.root / "does" / "not" / "exist"
        result = self.wolf("snapshot", "--run", str(missing))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)

    def test_skip_pending_drops_stages_with_no_evidence(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        names = {stage["name"] for stage in json.loads(result.stdout)["stages"]}
        self.assertIn("syn_generic", names)  # never reached, still listed by default

        result = self.wolf("snapshot", "--run", str(self.run_directory), "--json", "--skip-pending")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        names = {stage["name"] for stage in json.loads(result.stdout)["stages"]}
        self.assertNotIn("syn_generic", names)

    def test_qor_flag_emits_the_companion_schema(self):
        (self.run_directory / "flow.metrics").write_text(json.dumps({
            "metric_cfgs": [], "snapshots": [{"name": "postroute", "metrics": [
                {"name": "design.density", "value": "0.5"},
            ]}],
        }), encoding="utf-8")
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--qor")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        companion = json.loads(result.stdout)
        self.assertEqual(companion["schema"], "wolf.qor/v1")
        self.assertEqual(companion["stages"][0]["name"], "postroute")

    def test_qor_flag_with_no_flow_metrics_reports_nothing_to_report(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--qor")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("No flow.metrics", result.stdout + result.stderr)

    def test_with_design_names_requires_qor(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--with-design-names")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--with-design-names only applies to --qor", result.stderr)

    def test_qor_flag_with_design_names_marks_the_document(self):
        (self.run_directory / "flow.metrics").write_text(json.dumps({
            "metric_cfgs": [], "snapshots": [{"name": "postroute", "metrics": []}],
        }), encoding="utf-8")
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--qor", "--with-design-names")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(json.loads(result.stdout)["design_names"])

    def test_setup_flag_emits_the_setup_schema(self):
        (self.run_directory / "setup.demo.yaml").write_text(
            yaml.safe_dump({"design_name": "demo", "cts_target_skew": 0.05}), encoding="utf-8",
        )
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--setup")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        document = json.loads(result.stdout)
        self.assertEqual(document["schema"], "wolf.setup/v1")
        self.assertIn("cts_target_skew", {row["name"] for row in document["variables"]})

    def test_setup_flag_with_no_setup_yaml_reports_nothing_to_report(self):
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--setup")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("No frozen setup YAML", result.stdout + result.stderr)

    def test_the_command_never_writes_anything(self):
        before = self._all_files()
        result = self.wolf("snapshot", "--run", str(self.run_directory), "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        after = self._all_files()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
