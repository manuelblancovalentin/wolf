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


if __name__ == "__main__":
    unittest.main()
