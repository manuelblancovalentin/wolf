import json
from pathlib import Path
import tempfile
import unittest

import yaml

from wolf.snapshot import (
    SNAPSHOT_SCHEMA, attribute_outputs_and_reports, build_snapshot, resolve_run_identity,
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class ResolveRunIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-snapshot-identity-")
        self.root = Path(self.temporary.name)
        self.run_directory = self.root / "workspace" / "mydesign" / "mydesign.gf22" / "mydesign.3"
        self.run_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def test_design_name_comes_from_the_manifest_when_present(self):
        identity = resolve_run_identity(
            self.run_directory, {"design": {"name": "mydesign"}, "backend": {"name": "cadence-flowtool"}},
        )
        self.assertEqual(identity.design_name, "mydesign")
        self.assertEqual(identity.backend, "cadence-flowtool")

    def test_process_always_comes_from_the_path_never_the_manifest(self):
        """wolf.resolved.yaml has no top-level process key at all --
        even a manifest that (incorrectly) claimed one would be
        ignored; process is always parsed from the run directory's
        own path shape."""
        identity = resolve_run_identity(
            self.run_directory, {"design": {"name": "mydesign"}, "process": "not-the-real-one"},
        )
        self.assertEqual(identity.process, "gf22")

    def test_no_manifest_at_all_falls_back_to_the_path(self):
        identity = resolve_run_identity(self.run_directory, {})
        self.assertEqual(identity.design_name, "mydesign")
        self.assertEqual(identity.process, "gf22")
        self.assertEqual(identity.backend, "cadence-flowtool")

    def test_technology_is_always_none(self):
        identity = resolve_run_identity(self.run_directory, {"design": {"name": "mydesign"}})
        self.assertIsNone(identity.technology)


class AttributeOutputsAndReportsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-snapshot-attribution-")
        self.root = Path(self.temporary.name)
        self.run_directory = self.root / "run"
        self.run_directory.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_an_output_file_is_attributed_to_its_own_stage(self):
        _write(self.run_directory / "outputs" / "demo.postroute.gds", "x")
        result = attribute_outputs_and_reports(self.run_directory, "demo", ["floorplan", "postroute"])
        self.assertEqual(result["postroute"]["outputs"], ["outputs/demo.postroute.gds"])
        self.assertEqual(result["floorplan"]["outputs"], [])

    def test_an_output_file_naming_an_unknown_stage_is_attributed_nowhere(self):
        _write(self.run_directory / "outputs" / "demo.not_a_real_stage.gds", "x")
        result = attribute_outputs_and_reports(self.run_directory, "demo", ["floorplan", "postroute"])
        self.assertEqual(result["floorplan"]["outputs"], [])
        self.assertEqual(result["postroute"]["outputs"], [])

    def test_a_report_is_attributed_by_its_own_parent_directory(self):
        _write(self.run_directory / "reports" / "postroute" / "area.postroute.rpt", "x")
        result = attribute_outputs_and_reports(self.run_directory, "demo", ["postroute"])
        self.assertEqual(result["postroute"]["reports"], ["reports/postroute/area.postroute.rpt"])

    def test_empty_or_missing_directories_report_empty_lists_not_an_error(self):
        result = attribute_outputs_and_reports(self.run_directory, "demo", ["floorplan"])
        self.assertEqual(result, {"floorplan": {"outputs": [], "reports": []}})

    def test_paths_are_relative_posix_never_absolute(self):
        _write(self.run_directory / "outputs" / "demo.postroute.v", "x")
        result = attribute_outputs_and_reports(self.run_directory, "demo", ["postroute"])
        path = result["postroute"]["outputs"][0]
        self.assertFalse(path.startswith("/"))
        self.assertNotIn(str(self.run_directory), path)


class BuildSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-snapshot-build-")
        self.root = Path(self.temporary.name)
        self.run_directory = self.root / "workspace" / "demo" / "demo.asap7" / "demo.1"
        self.run_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def _write_manifest(self, **extra) -> None:
        manifest = {
            "schema": "wolf.resolved-run/v1",
            "design": {"name": "demo", "top": "demo_top"},
            "backend": {"name": "cadence-flowtool"},
            "environment": "golden",
            "sources": [{"path": "/x/demo.sv", "order": 0, "language": "verilog",
                         "library": "work", "sha256": "abc123"}],
            "constraints": {"files": [], "lines": []},
            "technology": {"package": "pdk/asap7", "revision": "r1"},
            "packages": [{"id": "pdk/asap7", "revision": "r1"}],
        }
        manifest.update(extra)
        (self.run_directory / "wolf.resolved.yaml").write_text(
            yaml.safe_dump(manifest), encoding="utf-8",
        )

    def test_schema_and_run_identity(self):
        self._write_manifest()
        snapshot = build_snapshot(self.run_directory)
        self.assertEqual(snapshot["schema"], SNAPSHOT_SCHEMA)
        self.assertEqual(snapshot["run"]["design"], "demo")
        self.assertEqual(snapshot["run"]["process"], "asap7")
        self.assertEqual(snapshot["run"]["backend"], "cadence-flowtool")

    def test_inputs_reflect_the_frozen_manifest(self):
        self._write_manifest()
        snapshot = build_snapshot(self.run_directory)
        self.assertEqual(snapshot["inputs"]["sources"][0]["sha256"], "abc123")
        self.assertEqual(snapshot["inputs"]["technology"]["package"], "pdk/asap7")
        self.assertEqual(snapshot["inputs"]["packages"], [{"id": "pdk/asap7", "revision": "r1"}])

    def test_a_stage_carries_its_own_attributed_outputs_and_reports(self):
        self._write_manifest()
        _write(self.run_directory / "outputs" / "demo.postroute.gds", "x")
        _write(self.run_directory / "reports" / "postroute" / "area.postroute.rpt", "x")
        snapshot = build_snapshot(self.run_directory)
        postroute = next(stage for stage in snapshot["stages"] if stage["name"] == "postroute")
        self.assertEqual(postroute["outputs"], ["outputs/demo.postroute.gds"])
        self.assertEqual(postroute["reports"], ["reports/postroute/area.postroute.rpt"])

    def test_a_run_with_no_manifest_at_all_still_returns_a_valid_document(self):
        snapshot = build_snapshot(self.run_directory)
        self.assertEqual(snapshot["schema"], SNAPSHOT_SCHEMA)
        self.assertEqual(snapshot["run"]["design"], "demo")
        self.assertEqual(snapshot["run"]["process"], "asap7")
        self.assertEqual(snapshot["inputs"]["sources"], [])
        self.assertEqual(snapshot["config"], None)

    def test_config_section_is_sanitized_from_the_current_environment(self):
        import os
        from unittest import mock

        environments_root = self.root / "wolf-home" / "envs"
        environment_directory = environments_root / "golden"
        environment_directory.mkdir(parents=True)
        (environment_directory / "wolf.yaml").write_text(
            yaml.safe_dump({
                "schema": "wolf.environment/v1",
                "name": "golden",
                "design": {"name": "demo"},
                "technology": {"name": "asap7"},
                "flow": {"backend": "cadence-flowtool"},
                "workspace": {"root": str(self.root / "workspace")},
                "env": {"SOME_FLAG": "1"},
            }),
            encoding="utf-8",
        )
        self._write_manifest()
        with mock.patch.dict(os.environ, {"WOLF_HOME": str(self.root / "wolf-home")}):
            snapshot = build_snapshot(self.run_directory, environment_name="golden")
        self.assertIsNotNone(snapshot["config"])
        self.assertEqual(snapshot["config"]["variables"]["SOME_FLAG"], "1")

    def test_config_section_is_none_when_the_environment_no_longer_exists(self):
        import os
        from unittest import mock

        self._write_manifest()
        with mock.patch.dict(os.environ, {"WOLF_HOME": str(self.root / "wolf-home-missing")}):
            snapshot = build_snapshot(self.run_directory, environment_name="golden")
        self.assertIsNone(snapshot["config"])

    def test_limitations_key_is_always_present(self):
        self._write_manifest()
        snapshot = build_snapshot(self.run_directory)
        self.assertIn("dependency_graph", snapshot["limitations"])
        self.assertIn("config", snapshot["limitations"])

    def test_run_carries_status_failed_stage_stalled_stage_and_generated_at(self):
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\nsyn_opt|failed|30.0\n", encoding="utf-8",
        )
        snapshot = build_snapshot(self.run_directory)
        self.assertEqual(snapshot["run"]["status"], "failed")
        self.assertEqual(snapshot["run"]["failed_stage"], "syn_opt")
        self.assertIsNone(snapshot["run"]["stalled_stage"])
        self.assertIsInstance(snapshot["generated_at"], str)
        self.assertTrue(snapshot["generated_at"].endswith("Z"))

    def test_every_planned_stage_is_listed_by_default_pending_included(self):
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\n", encoding="utf-8",
        )
        snapshot = build_snapshot(self.run_directory)
        names = {stage["name"] for stage in snapshot["stages"]}
        self.assertIn("syn_generic", names)
        self.assertIn("postroute", names)  # never reached, still listed
        postroute = next(s for s in snapshot["stages"] if s["name"] == "postroute")
        self.assertEqual(postroute["status"], "pending")
        self.assertIsNone(postroute["started"])
        self.assertIsNone(postroute["ended"])
        # postroute is a recognized bundled STAGE_ORDER name, so its
        # own real (bundled) step tree is still listed, every member
        # pending -- an unrecognized/no-flow-snapshot stage is the
        # only case that gets [].
        self.assertTrue(all(step["status"] == "pending" for step in postroute["steps"]))
        self.assertTrue(len(postroute["steps"]) > 0)
        # Never reached -- no log file, no flow.status.d attempt record.
        self.assertTrue(all(step["log"] is None for step in postroute["steps"]))
        self.assertTrue(all(step["invocation"] is None for step in postroute["steps"]))

    def test_a_steps_log_is_its_stages_latest_attempt_and_invocation_its_count(self):
        """Flowtool retries a whole stage at a time and rotates its logs:
        the first attempt writes logs/<stage>.log, the Nth retry
        logs/<stage>.log<N>. Every step shares the latest one."""
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\n", encoding="utf-8",
        )
        (self.run_directory / "logs").mkdir()
        (self.run_directory / "logs" / "syn_generic.log").write_text("first\n", encoding="utf-8")
        (self.run_directory / "logs" / "syn_generic.log1").write_text("retry\n", encoding="utf-8")
        (self.run_directory / "flow.status.d").mkdir()
        (self.run_directory / "flow.status.d" / "syn_generic").write_text("", encoding="utf-8")
        (self.run_directory / "flow.status.d" / "syn_generic_1").write_text("", encoding="utf-8")
        snapshot = build_snapshot(self.run_directory)
        syn_generic = next(s for s in snapshot["stages"] if s["name"] == "syn_generic")
        self.assertTrue(len(syn_generic["steps"]) > 0)
        for step in syn_generic["steps"]:
            self.assertEqual(step["log"], "logs/syn_generic.log1")
            self.assertEqual(step["invocation"], 2)

    def test_a_first_attempt_without_a_tool_log_falls_back_to_the_wrapper_log(self):
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\n", encoding="utf-8",
        )
        (self.run_directory / "flowtool.syn_generic.log").write_text("ok\n", encoding="utf-8")
        snapshot = build_snapshot(self.run_directory)
        syn_generic = next(s for s in snapshot["stages"] if s["name"] == "syn_generic")
        self.assertEqual({step["log"] for step in syn_generic["steps"]}, {"flowtool.syn_generic.log"})

    def test_a_scheduled_subflow_step_points_at_its_own_log(self):
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\n", encoding="utf-8",
        )
        (self.run_directory / "logs").mkdir()
        (self.run_directory / "logs" / "syn_generic.log").write_text("x\n", encoding="utf-8")
        snapshot = build_snapshot(self.run_directory)
        syn_generic = next(s for s in snapshot["stages"] if s["name"] == "syn_generic")
        step = syn_generic["steps"][-1]["name"]
        (self.run_directory / "logs" / f"syn_generic.{step}.inner.log").write_text("x\n", encoding="utf-8")
        snapshot = build_snapshot(self.run_directory)
        syn_generic = next(s for s in snapshot["stages"] if s["name"] == "syn_generic")
        logs = {entry["name"]: entry["log"] for entry in syn_generic["steps"]}
        self.assertEqual(logs[step], f"logs/syn_generic.{step}.inner.log")

    def test_setup_pointer_follows_the_frozen_setup_yaml(self):
        self._write_manifest()
        self.assertIsNone(build_snapshot(self.run_directory)["run"]["setup"])
        (self.run_directory / "setup.demo.yaml").write_text("design_name: demo\n", encoding="utf-8")
        self.assertEqual(
            build_snapshot(self.run_directory)["run"]["setup"], f"{self.run_directory.name}.setup.json",
        )

    def test_skip_pending_drops_stages_with_no_evidence(self):
        self._write_manifest()
        (self.run_directory / "wolf.stage-results").write_text(
            "syn_generic|complete|120.0\n", encoding="utf-8",
        )
        snapshot = build_snapshot(self.run_directory, skip_pending=True)
        names = {stage["name"] for stage in snapshot["stages"]}
        self.assertIn("syn_generic", names)
        self.assertNotIn("postroute", names)

    def test_totals_as_of_is_none_without_any_run_level_metric(self):
        self._write_manifest()
        snapshot = build_snapshot(self.run_directory)
        self.assertIsNone(snapshot["run"]["totals_as_of"])

    def test_qor_pointer_is_none_without_flow_metrics(self):
        self._write_manifest()
        snapshot = build_snapshot(self.run_directory)
        self.assertIsNone(snapshot["run"]["qor"])

    def test_qor_pointer_and_headline_metrics_once_flow_metrics_exists(self):
        import json

        self._write_manifest()
        (self.run_directory / "flow.metrics").write_text(json.dumps({
            "metric_cfgs": [], "snapshots": [{"name": "syn_generic", "metrics": [
                {"name": "design.density", "value": "0.5"},
            ]}],
        }), encoding="utf-8")
        snapshot = build_snapshot(self.run_directory)
        self.assertEqual(snapshot["run"]["qor"], f"{self.run_directory.name}.qor.json")
        syn_generic = next(s for s in snapshot["stages"] if s["name"] == "syn_generic")
        self.assertEqual(syn_generic["metrics"][0]["name"], "design.density")

    def test_no_absolute_run_directory_path_leaks_into_stage_or_input_entries(self):
        """The run directory's own absolute path is legitimately shown
        once, in run.directory -- but never duplicated anywhere else
        (stage output/report pointers must stay relative)."""
        self._write_manifest()
        _write(self.run_directory / "outputs" / "demo.postroute.gds", "x")
        snapshot = build_snapshot(self.run_directory)
        serialized = json.dumps(snapshot)
        serialized_without_run_directory_field = serialized.replace(
            json.dumps(str(self.run_directory)), "",
        )
        self.assertNotIn(str(self.run_directory), serialized_without_run_directory_field)


if __name__ == "__main__":
    unittest.main()
