"""Structured QoR detail referenced from flow.metrics' own top-level
`metadata` object. Fixtures reproduce the shapes found in a real run
(histogram/imageplot Tcl dict text, timing_data JSON text), with made-up
names and numbers."""

import json
import unittest
from unittest import mock

from wolf.backend import cadence_metadata
from wolf.backend.cadence_metadata import (
    parse_histogram, parse_imageplot, references_by_stage, stage_details,
)

HISTOGRAM = (
    "labels {-0.2 -0.1 0.0} series {clk_a {values {1 0 4}} clk_b {values {0 2 0}}} "
    "axis_x {WNS(ns)} axis_y {Failing End Points} y_max 4"
)
VIEW_HISTOGRAM = "labels {-0.2 -0.1} series {av_slow {values {3 1}}} axis_x {WNS(ns)}"
CLOCK_HISTOGRAM = (
    "labels {0.120ns 0.160ns >0.300ns} x_axis {Transition Distribution} "
    "y_axis {Transition Count} series {{Over Target} {values {0 1 2} color #FF0000} "
    "{Under Target} {values {9 8 0} color #008000}}"
)
FLOORPLAN = (
    "bounding_box {0.0 0.0 100.0 200.0} "
    "boundary {data G0.0*3,200.0,100.0,200.0,100.0,0.0 fill_color #FFFFFF stroke_color #002794} "
    "ports {data C100.0,10.123,2,0.0,20.0,2 fill_color #000000 stroke_color #000000}"
)
HOTSPOTS = (
    "hotspots {1(0.35) {data B10.0,10.0,20.0,20.0 fill_color #E31837 stroke_color #E31837} "
    "2(0.17) {data B30.0,30.0,40.0,40.0 fill_color #ED6B7F stroke_color #ED6B7F}}"
)
DRCS = (
    "drcs {routing {data P5.0,6.0,1.0,2.0 fill_color #FF0000 stroke_color #FF0000} "
    "check {data {} fill_color #00AA00 stroke_color #00AA00}}"
)


def _path(check, slack, view="av_slow", group="reg2reg"):
    return {
        "slack": f"{slack} ns", "check_type": check, "view_name": view, "path_group_name": group,
        "launch_clock": "clk_a", "capture_clock": "clk_a", "depth": 3,
        "begin_point": "blk_1/reg_q/CP", "end_point": "blk_2/reg_d/D",
        "pins": [{"pin_name": "blk_1/u1/A", "cell_name": "LIBCELLX1"}],
    }


SETUP_PATHS = json.dumps([_path("setup", 0.5), _path("setup", -0.1)])
HOLD_PATHS = json.dumps([_path("hold", 0.02)])


def _flow_metrics(**metadata_overrides):
    metadata = {
        "histogram": {
            "h1": {"id": "h1", "type": "histogram", "value": HISTOGRAM},
            "h2": {"id": "h2", "type": "histogram", "value": VIEW_HISTOGRAM},
            "h3": {"id": "h3", "type": "histogram", "value": CLOCK_HISTOGRAM},
        },
        "imageplot": {
            "i1": {"id": "i1", "type": "imageplot", "value": FLOORPLAN},
            "i2": {"id": "i2", "type": "imageplot", "value": HOTSPOTS},
            "i3": {"id": "i3", "type": "imageplot", "value": DRCS},
            "i4": {"id": "i4", "type": "imageplot", "value": ""},
        },
        "timing_data": {
            "t1": {"id": "t1", "type": "timing_data", "value": SETUP_PATHS},
            "t2": {"id": "t2", "type": "timing_data", "value": HOLD_PATHS},
        },
    }
    for kind, entries in metadata_overrides.items():
        metadata.setdefault(kind, {}).update(entries)

    def ref(uuid, name):
        return {"metadata": {"id": uuid}, "name": name}

    return {
        "metadata": metadata,
        "snapshots": [{
            "name": "route", "metrics": [],
            "snapshots": [
                {"name": "early", "metrics": [ref("i1", "design.floorplan.image")]},
                {"name": "report", "metrics": [
                    ref("h1", "timing.hold.histogram"),
                    ref("h2", "timing.hold.histogram.views"),
                    ref("h3", "clock.transition.primary_half_corner.leaf.0\\.200ns.histogram"),
                    ref("i1", "design.floorplan.image"),
                    ref("i2", "design.hotspot.image"),
                    ref("i3", "design.route.drc.image"),
                    ref("i4", "design.macro.image"),
                    ref("t1", "timing.setup.paths"),
                    ref("t2", "timing.hold.paths"),
                ]},
            ],
        }],
    }


class ReferencesTests(unittest.TestCase):
    def test_the_last_reference_to_a_name_in_a_stage_wins(self):
        references = references_by_stage(_flow_metrics())
        self.assertEqual(references["route"]["design.floorplan.image"], ("i1", "report", "imageplot"))

    def test_a_reference_to_a_missing_entry_has_no_type(self):
        data = _flow_metrics()
        data["snapshots"][0]["metrics"].append({"metadata": {"id": "gone"}, "name": "timing.setup.histogram"})
        self.assertEqual(references_by_stage(data)["route"]["timing.setup.histogram"][2], None)


class ParseHistogramTests(unittest.TestCase):
    def test_one_record_per_clock_series_with_the_axis_unit(self):
        records = parse_histogram("timing.hold.histogram", HISTOGRAM)
        self.assertEqual([record["clock"] for record in records], ["clk_a", "clk_b"])
        self.assertEqual(records[0]["unit"], "ns")
        self.assertEqual(records[0]["bins"][0], {"label": -0.2, "count": 1})
        self.assertNotIn("view", records[0])

    def test_a_views_histogram_names_the_view(self):
        records = parse_histogram("timing.hold.histogram.views", VIEW_HISTOGRAM)
        self.assertEqual(records[0]["name"], "timing.hold.histogram")
        self.assertEqual(records[0]["view"], "av_slow")

    def test_a_clock_transition_histogram_carries_its_target(self):
        records = parse_histogram(
            "clock.transition.primary_half_corner.leaf.0\\.200ns.histogram", CLOCK_HISTOGRAM,
        )
        self.assertEqual(records[0]["name"], "clock.transition.primary_half_corner.leaf.histogram")
        self.assertEqual((records[0]["target"], records[0]["unit"]), (0.2, "ns"))
        self.assertEqual(records[0]["series"], "Over Target")
        self.assertEqual(records[0]["bins"][2], {"label": ">0.300ns", "count": 2})

    def test_mismatched_bins_raise_rather_than_guess(self):
        with self.assertRaises(ValueError):
            parse_histogram("timing.hold.histogram", "labels {1 2} series {c {values {1}}}")


class ParseImageplotTests(unittest.TestCase):
    def test_die_boundary_with_run_length_and_ports(self):
        fragment, unknown = parse_imageplot(FLOORPLAN)
        self.assertEqual(unknown, [])
        self.assertEqual(fragment["die"], [0.0, 0.0, 100.0, 200.0])
        self.assertEqual(fragment["boundary"], [[0.0, 0.0], [0.0, 200.0], [100.0, 200.0], [100.0, 0.0]])
        self.assertEqual(fragment["ports"], [[100.0, 10.12], [0.0, 20.0]])

    def test_hotspots_carry_rank_and_score(self):
        fragment, _ = parse_imageplot(HOTSPOTS)
        self.assertEqual(fragment["hotspots"][0], {"rank": 1, "score": 0.35, "rect": [10.0, 10.0, 20.0, 20.0]})

    def test_drc_rects_are_normalized_and_typed(self):
        fragment, _ = parse_imageplot(DRCS)
        self.assertEqual(fragment["drc"], [{"type": "routing", "rect": [1.0, 2.0, 5.0, 6.0]}])

    def test_an_unknown_section_is_reported_not_dropped_silently(self):
        _, unknown = parse_imageplot("macros {data B0,0,1,1}")
        self.assertEqual(unknown, ["macros"])

    def test_a_shape_that_does_not_fit_its_letter_raises(self):
        with self.assertRaises(ValueError):
            parse_imageplot("ports {data C1.0,2.0}")


class StageDetailsTests(unittest.TestCase):
    def test_everything_is_extracted_and_nothing_unparsed(self):
        route = stage_details(_flow_metrics())["route"]
        self.assertEqual(route["unparsed"], [])
        self.assertEqual(len(route["histograms"]), 5)
        self.assertEqual(route["geometry"]["truncated"], 0)
        self.assertEqual(len(route["geometry"]["hotspots"]), 2)

    def test_paths_are_worst_first_per_check_without_design_names_by_default(self):
        paths = stage_details(_flow_metrics())["route"]["paths"]
        self.assertEqual([(path["check_type"], path["slack"]) for path in paths],
                         [("hold", 0.02), ("setup", -0.1), ("setup", 0.5)])
        self.assertNotIn("start", paths[0])
        self.assertNotIn("pins", paths[0])
        self.assertNotIn("blk_1", json.dumps(paths))

    def test_with_design_names_paths_gain_start_and_end_but_never_pins(self):
        paths = stage_details(_flow_metrics(), with_design_names=True)["route"]["paths"]
        self.assertEqual((paths[0]["start"], paths[0]["end"]), ("blk_1/reg_q/CP", "blk_2/reg_d/D"))
        self.assertNotIn("LIBCELLX1", json.dumps(paths))

    def test_an_entry_that_does_not_parse_is_reported_as_unparsed(self):
        data = _flow_metrics(histogram={"h1": {"id": "h1", "type": "histogram", "value": "labels {1"}})
        route = stage_details(data)["route"]
        self.assertEqual([entry["name"] for entry in route["unparsed"]], ["timing.hold.histogram"])
        self.assertEqual(route["unparsed"][0]["kind"], "histogram")

    def test_geometry_is_capped_with_a_truncated_count(self):
        with mock.patch.object(cadence_metadata, "MAX_GEOMETRY_ITEMS", 5):
            geometry = stage_details(_flow_metrics())["route"]["geometry"]
        kept = sum(len(geometry[key]) for key in ("hotspots", "drc", "boundary", "ports"))
        self.assertEqual(kept, 5)
        self.assertEqual(geometry["truncated"], 2 + 1 + 4 + 2 - 5)


if __name__ == "__main__":
    unittest.main()
