"""Each stage's final QoR figures from flow.metrics, and how they are shown."""

import io
import json
from pathlib import Path
import tempfile
import unittest

from rich.console import Console

from wolf.backend.cadence_metrics import stage_qor
from wolf.status import load_status, qor_cells, _stages_table


def _node(path, end, *metrics, children=()):
    return {
        "name": path.rsplit("/", 1)[-1], "path": path, "real_end": end,
        "metrics": [
            {"name": name, "value": value, **({"inherited": True} if inherited else {})}
            for name, value, inherited in metrics
        ],
        "snapshots": list(children),
    }


def _write(path: Path, *stages) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "metric_cfgs": [{"metric": "power", "units": "mW"}], "snapshots": list(stages),
    }), encoding="utf-8")


class StageQorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="wolf-qor-")
        self.addCleanup(temporary.cleanup)
        self.run_directory = Path(temporary.name) / "demo.1"
        self.run_directory.mkdir()

    def test_the_last_value_each_stage_reported_wins_and_inherited_ones_do_not(self):
        _write(self.run_directory / "flow.metrics", _node("cts", 100, children=[
            _node("cts/opt/initial_summary", 110, ("timing.setup.wns", "1.000 ns", False),
                  ("design.area", "50.5 um^2", False)),
            _node("cts/report/late_summary", 130, ("timing.setup.wns", "0.250 ns", False),
                  ("timing.setup.tns", "-0.000 ns", False), ("design.area", "99 um^2", True)),
            _node("cts/report/early_summary", 120, ("timing.hold.wns", "-0.289 ns", False),
                  ("timing.hold.tns", "-92.988 ns", False), ("timing.hold.feps", "4332", False),
                  ("power", "209.5", False), ("route.drc", "3", False),
                  ("timing.setup.wns.path_group:in2reg", "-9 ns", False)),
        ]))
        self.assertEqual(stage_qor(self.run_directory), {"cts": {
            "area_um2": 50.5, "drc_violations": 3.0, "hold_failing_endpoints": 4332.0,
            "hold_tns_ps": -92988.0, "hold_wns_ps": -289.0, "power_mw": 209.5,
            "setup_tns_ps": 0.0, "setup_wns_ps": 250.0,
        }})

    def test_per_stage_files_add_what_the_main_file_lacks(self):
        _write(self.run_directory / "flow.metrics",
               _node("prects", 100, ("design.area", "10 um^2", False)))
        _write(self.run_directory / "flow.metrics.d" / "cts",
               _node("cts", 200, ("design.area", "12 um^2", False)))
        self.assertEqual(
            stage_qor(self.run_directory),
            {"prects": {"area_um2": 10.0}, "cts": {"area_um2": 12.0}},
        )

    def test_figures_of_an_earlier_attempt_are_left_out(self):
        _write(self.run_directory / "flow.metrics.d" / "cts",
               _node("cts", 100, ("design.area", "10 um^2", False), ("route.drc", "7", False)))
        _write(self.run_directory / "flow.metrics.d" / "cts_1",
               _node("cts", 500, ("design.area", "11 um^2", False)))
        self.assertEqual(stage_qor(self.run_directory, {"cts": 400.0}), {"cts": {"area_um2": 11.0}})

    def test_unreadable_files_give_nothing(self):
        (self.run_directory / "flow.metrics").write_text("{", encoding="utf-8")
        self.assertEqual(stage_qor(self.run_directory), {})

    def test_status_carries_the_figures_per_stage(self):
        (self.run_directory / "wolf.resolved.yaml").write_text(
            "schema: wolf.resolved-run/v1\nbackend:\n  name: cadence-flowtool\n", encoding="utf-8",
        )
        _write(self.run_directory / "flow.metrics", _node(
            "cts", 100, ("design.area", "5231483.46 um^2", False), ("timing.setup.feps", "0", False),
            ("timing.hold.feps", "4332", False), ("timing.hold.wns", "-0.289 ns", False),
        ))
        status = load_status(self.run_directory)
        stage = next(stage for stage in status.stages if stage.name == "cts")
        self.assertEqual(stage.as_dict()["qor"], {
            "area_um2": 5231483.46, "hold_failing_endpoints": 4332,
            "hold_wns_ps": -289.0, "setup_failing_endpoints": 0,
        })
        self.assertNotIn("stage_qor", status.metrics)
        self.assertEqual(qor_cells(stage.qor), ("5.23", "-", "-", "-289", "-", "4332", "-", "-"))
        for width, tables in ((200, 1), (50, 2)):
            console = Console(width=width, file=io.StringIO())
            console.print(_stages_table(status))
            text = console.file.getvalue()
            self.assertIn("Hold WNS", " ".join(text.split()))
            self.assertIn("-289", text)
            self.assertNotIn("…", text)
            self.assertEqual(sum(line.startswith("Stage ") for line in text.splitlines()), tables)


if __name__ == "__main__":
    unittest.main()
