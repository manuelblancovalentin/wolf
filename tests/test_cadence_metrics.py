import json
from pathlib import Path
import tempfile
import unittest

from wolf.backend.cadence_metrics import (
    extract_qor_metrics, metric_kind, parse_metric_name, parse_metric_value,
)


class ParseMetricNameTests(unittest.TestCase):
    def test_a_plain_dotted_name_has_no_tags(self):
        base, tags = parse_metric_name("design.area")
        self.assertEqual(base, "design.area")
        self.assertEqual(tags, {})

    def test_a_tagged_segment_is_pulled_out_as_a_tag(self):
        base, tags = parse_metric_name(
            "timing.setup.wns.path_group:default.analysis_view:av_normal_tt",
        )
        self.assertEqual(base, "timing.setup.wns")
        self.assertEqual(tags, {"path_group": "default", "analysis_view": "av_normal_tt"})

    def test_a_tag_value_may_itself_contain_an_escaped_colon(self):
        base, tags = parse_metric_name(
            r"clock.skew.skew_group:clk\/mode_normal.delay_corner:dc_tt_25c_rctyp\:both.late",
        )
        self.assertEqual(base, "clock.skew.late")
        self.assertEqual(tags["delay_corner"], "dc_tt_25c_rctyp:both")

    def test_an_instance_tagged_name_keeps_hinst_as_its_own_tag_key(self):
        base, tags = parse_metric_name("design.area.hinst:cby_5__23_")
        self.assertEqual(base, "design.area")
        self.assertEqual(tags, {"hinst": "cby_5__23_"})


class ParseMetricValueTests(unittest.TestCase):
    def test_a_number_with_a_unit_suffix(self):
        self.assertEqual(parse_metric_value("34.913 ns"), (34.913, "ns"))

    def test_a_bare_number_has_no_unit(self):
        self.assertEqual(parse_metric_value("0.717257"), (0.717257, None))

    def test_a_percent_unit(self):
        self.assertEqual(parse_metric_value("62.53%"), (62.53, "%"))

    def test_an_already_numeric_json_value(self):
        self.assertEqual(parse_metric_value(7357977), (7357977.0, None))

    def test_a_non_numeric_string_is_not_a_metric_value(self):
        self.assertIsNone(parse_metric_value("av_normal_tt_25c_rctyp"))

    def test_a_boolean_is_never_mistaken_for_a_number(self):
        self.assertIsNone(parse_metric_value(True))


class MetricKindTests(unittest.TestCase):
    def test_an_exact_allowlisted_name(self):
        self.assertEqual(metric_kind("timing.setup.wns"), "setup")

    def test_a_prefix_allowlisted_family(self):
        self.assertEqual(metric_kind("design.area.std_cell"), "area")
        self.assertEqual(metric_kind("check.place.pin_access"), "place_check")

    def test_an_unrecognized_name_is_none(self):
        self.assertIsNone(metric_kind("flow.machine.hostname"))
        self.assertIsNone(metric_kind("design.name"))


def _write_flow_metrics(run_directory: Path, document: dict) -> None:
    (run_directory / "flow.metrics").write_text(json.dumps(document), encoding="utf-8")


class ExtractQorMetricsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-cadence-metrics-")
        self.run_directory = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_no_flow_metrics_file_returns_empty(self):
        self.assertEqual(extract_qor_metrics(self.run_directory), [])

    def test_a_safe_metric_is_extracted_with_catalog_unit_and_better(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [
                {"metric": "design.area", "units": "um^2", "description": "Total design area",
                 "cmp": "lessBetter"},
            ],
            "snapshots": [
                {"name": "floorplan", "metrics": [
                    {"name": "flow.tool.name.short", "value": "innovus"},
                    {"name": "flow.tool.version", "value": "23.18-s051_1"},
                ], "snapshots": [
                    {"name": "report_floorplan", "metrics": [
                        {"name": "design.area", "value": "5984123.292"},
                    ]},
                ]},
            ],
        })
        records = extract_qor_metrics(self.run_directory)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["name"], "design.area")
        self.assertEqual(record["kind"], "area")
        self.assertEqual(record["value"], 5984123.292)
        self.assertEqual(record["unit"], "um^2")
        self.assertEqual(record["better"], "less")
        self.assertEqual(record["stage"], "floorplan")
        self.assertEqual(record["step"], "report_floorplan")
        self.assertEqual(record["tool"], "innovus")
        self.assertEqual(record["tool_version"], "23.18-s051_1")

    def test_an_instance_tagged_metric_is_never_extracted(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [
                {"name": "floorplan", "metrics": [
                    {"name": "design.area.hinst:cby_5__23_", "value": "953.694"},
                ]},
            ],
        })
        self.assertEqual(extract_qor_metrics(self.run_directory), [])

    def test_an_unrecognized_metric_name_is_never_extracted(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [
                {"name": "floorplan", "metrics": [
                    {"name": "flow.machine.hostname", "value": "some-host"},
                ]},
            ],
        })
        self.assertEqual(extract_qor_metrics(self.run_directory), [])

    def test_a_tagged_dimension_is_kept_as_its_own_field(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [{"metric": "timing.setup.wns", "units": "ns", "cmp": "moreBetterBelowTarget"}],
            "snapshots": [
                {"name": "cts", "metrics": [], "snapshots": [
                    {"name": "report_postcts", "metrics": [
                        {"name": "timing.setup.wns.analysis_view:av_normal_tt", "value": "1.5 ns"},
                    ]},
                ]},
            ],
        })
        records = extract_qor_metrics(self.run_directory)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["analysis_view"], "av_normal_tt")
        self.assertEqual(records[0]["better"], "more")

    def test_a_step_with_no_tool_identity_of_its_own_inherits_its_ancestors(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [
                {"name": "prects", "metrics": [
                    {"name": "flow.tool.name.short", "value": "innovus"},
                    {"name": "flow.tool.version", "value": "23.18-s051_1"},
                ], "snapshots": [
                    {"name": "run_place_opt", "metrics": [
                        {"name": "timing.setup.feps", "value": "0"},
                    ]},
                ]},
            ],
        })
        records = extract_qor_metrics(self.run_directory)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["tool"], "innovus")
        self.assertEqual(records[0]["tool_version"], "23.18-s051_1")

    def test_a_non_numeric_value_like_a_view_name_is_never_extracted(self):
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [
                {"name": "prects", "metrics": [
                    {"name": "timing.setup.worst_path.view", "value": "av_normal_tt"},
                ]},
            ],
        })
        self.assertEqual(extract_qor_metrics(self.run_directory), [])


class DesignNamesOptInTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-cadence-metrics-names-")
        self.run_directory = Path(self.temporary.name)
        _write_flow_metrics(self.run_directory, {
            "metric_cfgs": [],
            "snapshots": [{"name": "route", "metrics": [], "snapshots": [
                {"name": "early", "metrics": [
                    {"name": "design.area.hinst:blk_old", "value": "1.0"},
                ]},
                {"name": "report", "metrics": [
                    {"name": "design.area.hinst:blk_a", "value": "10.0"},
                    {"name": "design.instances.hinst:blk_a", "value": "7"},
                    {"name": "design.area.hinst:blk_b", "value": "30.0"},
                    {"name": "design.instances.hinst:blk_b", "value": "3"},
                    {"name": "design.area.hinst:a/b/c/deep", "value": "99.0"},
                    {"name": "design.density.hinst:blk_a", "value": "0.5"},
                    {"name": "design.area.inst:leaf_cell", "value": "2.0"},
                ]},
            ]}],
        })

    def tearDown(self):
        self.temporary.cleanup()

    def test_off_by_default_no_hinst_record_at_all(self):
        self.assertNotIn("hinst", json.dumps(extract_qor_metrics(self.run_directory)))

    def test_on_a_non_area_hinst_metric_keeps_its_tag_but_leaf_instances_stay_out(self):
        records = extract_qor_metrics(self.run_directory, with_design_names=True)
        self.assertEqual([(record["name"], record["hinst"]) for record in records],
                         [("design.density", "blk_a")])

    def test_block_areas_come_from_the_last_reporting_step_largest_first(self):
        from wolf.backend.cadence_metrics import extract_block_areas

        route = extract_block_areas(self.run_directory)["route"]
        self.assertEqual(route["rows"], [
            {"name": "blk_b", "area": 30.0, "instances": 3},
            {"name": "blk_a", "area": 10.0, "instances": 7},
        ])
        self.assertEqual(route["truncated"], 1)  # a/b/c/deep is four levels down

    def test_block_rows_are_capped(self):
        from unittest import mock

        from wolf.backend import cadence_metrics

        with mock.patch.object(cadence_metrics, "MAX_BLOCK_ROWS", 1):
            route = cadence_metrics.extract_block_areas(self.run_directory)["route"]
        self.assertEqual([row["name"] for row in route["rows"]], ["blk_b"])
        self.assertEqual(route["truncated"], 2)


if __name__ == "__main__":
    unittest.main()
