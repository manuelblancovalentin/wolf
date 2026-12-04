import json
from pathlib import Path
import tempfile
import unittest

from wolf.qor import QOR_SCHEMA, build_qor_companion, headline_metrics_by_stage


def _write_flow_metrics(run_directory: Path, document: dict) -> None:
    (run_directory / "flow.metrics").write_text(json.dumps(document), encoding="utf-8")


class HeadlineMetricsByStageTests(unittest.TestCase):
    def test_only_headline_names_are_kept(self):
        records = [
            {"name": "timing.setup.wns", "stage": "cts", "value": 1.0},
            {"name": "design.area.std_cell", "stage": "cts", "value": 2.0},  # not headline
        ]
        headline = headline_metrics_by_stage(records)
        names = {m["name"] for m in headline["cts"]}
        self.assertEqual(names, {"timing.setup.wns"})

    def test_a_tagged_variant_is_not_the_headline_value(self):
        records = [
            {"name": "timing.setup.wns", "stage": "cts", "value": 1.0},
            {"name": "timing.setup.wns", "stage": "cts", "value": 0.5, "analysis_view": "av_x"},
        ]
        headline = headline_metrics_by_stage(records)
        self.assertEqual(len(headline["cts"]), 1)
        self.assertEqual(headline["cts"][0]["value"], 1.0)

    def test_the_last_untagged_record_for_a_name_wins(self):
        records = [
            {"name": "design.density", "stage": "floorplan", "value": 0.5},
            {"name": "design.density", "stage": "floorplan", "value": 0.9},
        ]
        headline = headline_metrics_by_stage(records)
        self.assertEqual(headline["floorplan"][0]["value"], 0.9)


class BuildQorCompanionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-qor-")
        self.run_directory = Path(self.temporary.name) / "demo.5"
        self.run_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def test_no_flow_metrics_returns_none(self):
        self.assertIsNone(build_qor_companion(self.run_directory))

    def test_schema_and_run_id(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [{"name": "floorplan", "metrics": [
                {"name": "design.density", "value": "0.71"},
            ]}],
        })
        companion = build_qor_companion(self.run_directory, environment_name="golden")
        self.assertEqual(companion["schema"], QOR_SCHEMA)
        self.assertEqual(companion["run_id"], "demo.5")
        self.assertEqual(companion["environment"], "golden")
        self.assertEqual(companion["source"], {"tool": "cadence-flowtool", "file": "flow.metrics"})

    def test_a_stage_with_routing_check_metrics_gets_the_routing_role(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [{"name": "route", "metrics": [
                {"name": "check.place.pin_access", "value": "0"},
            ]}],
        })
        companion = build_qor_companion(self.run_directory)
        route = next(s for s in companion["stages"] if s["name"] == "route")
        self.assertEqual(route["role"], "signoff")

    def test_a_stage_with_only_setup_metrics_gets_the_placement_role(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [{"name": "prects", "metrics": [
                {"name": "timing.setup.wns", "value": "1.0 ns"},
            ]}],
        })
        companion = build_qor_companion(self.run_directory)
        prects = next(s for s in companion["stages"] if s["name"] == "prects")
        self.assertEqual(prects["role"], "placement")

    def _write_detail_run(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "metadata": {"timing_data": {"t1": {"id": "t1", "type": "timing_data", "value": json.dumps([{
                "slack": "-0.1 ns", "check_type": "setup", "view_name": "av", "path_group_name": "g",
                "begin_point": "blk_a/q", "end_point": "blk_b/d",
            }])}}},
            "snapshots": [{"name": "route", "metrics": [
                {"name": "design.density", "value": "0.5"},
                {"name": "design.area.hinst:blk_a", "value": "4.0"},
                {"metadata": {"id": "t1"}, "name": "timing.setup.paths"},
            ]}],
        })
        (self.run_directory / "wolf.layout.route.json").write_text(json.dumps({
            "schema": "wolf.layout-summary/v1", "stage": "route", "die": [0, 0, 1, 1],
            "blocks": [{"name": "blk_a", "instances": 2, "rect": [0, 0, 1, 1]}],
        }), encoding="utf-8")

    def test_every_stage_carries_detail_and_no_design_names_by_default(self):
        self._write_detail_run()
        companion = build_qor_companion(self.run_directory)
        route = companion["stages"][0]
        self.assertFalse(companion["design_names"])
        self.assertEqual(route["paths"][0]["slack"], -0.1)
        self.assertEqual(route["layout"]["blocks"], [{"instances": 2, "rect": [0, 0, 1, 1]}])
        self.assertNotIn("blocks_area", route)
        self.assertNotIn("blk_", json.dumps(companion))

    def test_with_design_names_adds_blocks_area_end_points_and_block_names(self):
        self._write_detail_run()
        companion = build_qor_companion(self.run_directory, with_design_names=True)
        route = companion["stages"][0]
        self.assertTrue(companion["design_names"])
        self.assertEqual(route["blocks_area"]["rows"], [{"name": "blk_a", "area": 4.0, "instances": None}])
        self.assertEqual(route["paths"][0]["start"], "blk_a/q")
        self.assertEqual(route["layout"]["blocks"][0]["name"], "blk_a")


if __name__ == "__main__":
    unittest.main()
