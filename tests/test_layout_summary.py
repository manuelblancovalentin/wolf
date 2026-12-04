"""The opt-in, untested layout-summary step: the Python runner/reader,
and the Tcl script's own logic under tclsh with Innovus commands stubbed
(the Innovus API calls themselves remain unverified until a live run)."""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

from wolf.layout_summary import read_layout_summaries, run_layout_summary, script_path

TCLSH = shutil.which("tclsh")


class RunLayoutSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-layout-")
        self.root = Path(self.temporary.name)
        self.run = self.root / "demo.2"
        (self.run / "dbs" / "route.enc").mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def _fake_innovus(self, body: str) -> str:
        path = self.root / "innovus"
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def test_no_database_is_a_skip(self):
        self.assertTrue(run_layout_summary(self.run, "cts", innovus="/bin/true").startswith("skipped"))

    def test_no_innovus_is_a_skip(self):
        from unittest import mock

        with mock.patch("wolf.layout_summary.shutil.which", return_value=None):
            status = run_layout_summary(self.run, "route")
        self.assertEqual(status, "skipped: innovus not found on PATH")

    def test_success_writes_the_output_the_tool_produced(self):
        innovus = self._fake_innovus('printf \'{"schema": "wolf.layout-summary/v1"}\' > "$WOLF_LAYOUT_OUT"\n')
        self.assertEqual(run_layout_summary(self.run, "route", innovus=innovus), "written")
        self.assertTrue((self.run / "wolf.layout.route.json").is_file())

    def test_a_failing_tool_is_reported_never_raised(self):
        innovus = self._fake_innovus("exit 3\n")
        self.assertTrue(run_layout_summary(self.run, "route", innovus=innovus).startswith("failed: innovus exited 3"))

    def test_a_missing_executable_is_reported_never_raised(self):
        status = run_layout_summary(self.run, "route", innovus=str(self.root / "does-not-exist"))
        self.assertTrue(status.startswith("failed"))


class ReadLayoutSummariesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-layout-read-")
        self.run = Path(self.temporary.name)
        (self.run / "wolf.layout.route.json").write_text(json.dumps({
            "schema": "wolf.layout-summary/v1", "stage": "route", "die": [0, 0, 10, 10],
            "blocks": [{"name": "blk_a", "instances": 3, "rect": [0, 0, 5, 5]}],
        }), encoding="utf-8")
        (self.run / "wolf.layout.cts.json").write_text("{not json", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_block_names_only_with_design_names(self):
        plain = read_layout_summaries(self.run)
        self.assertEqual(list(plain), ["route"])
        self.assertEqual(plain["route"]["blocks"], [{"instances": 3, "rect": [0, 0, 5, 5]}])
        self.assertEqual(plain["route"]["file"], "wolf.layout.route.json")
        named = read_layout_summaries(self.run, with_design_names=True)
        self.assertEqual(named["route"]["blocks"][0]["name"], "blk_a")


# Stand-ins for the only Innovus commands the script uses: read_db and
# get_db. A design of three placed cells in two top-level blocks plus one
# top-level cell, on a 10 x 10 die.
_STUBS = r"""
proc read_db {path} { set ::read_db_path $path }
proc get_db {args} {
    set query [join $args " "]
    switch -glob -- $query {
        "current_design .bbox" { return {{0.0 0.0 10.0 10.0}} }
        "current_design .core_bbox" { error "no core_bbox here" }
        "insts -if *" { return {i1 i2 i3} }
        "* .name" { return {blk_a/u1 blk_a/u2 top_cell} }
        "* .bbox" { return {{{1.0 1.0 2.0 2.0}} {{7.0 7.0 9.0 9.0}} {{6.0 1.0 7.0 2.0}}} }
        "* .area" { return {1.0 4.0 1.0} }
    }
    error "unexpected get_db $query"
}
proc exit {args} {}
"""


@unittest.skipUnless(TCLSH, "tclsh not available")
class LayoutSummaryTclTests(unittest.TestCase):
    def test_the_script_writes_valid_json_with_grid_and_blocks(self):
        with tempfile.TemporaryDirectory(prefix="wolf-layout-tcl-") as directory:
            directory = Path(directory)
            driver = directory / "driver.tcl"
            driver.write_text(_STUBS + f"source {{{script_path()}}}\n", encoding="utf-8")
            output = directory / "out.json"
            environment = {
                **os.environ, "WOLF_LAYOUT_DB": "dbs/route.enc", "WOLF_LAYOUT_OUT": str(output),
                "WOLF_LAYOUT_STAGE": "route", "WOLF_LAYOUT_BINS": "2",
            }
            result = subprocess.run(
                [TCLSH, str(driver)], env=environment, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            document = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(document["schema"], "wolf.layout-summary/v1")
        self.assertEqual(document["stage"], "route")
        self.assertEqual(document["die"], [0.0, 0.0, 10.0, 10.0])
        self.assertIsNone(document["core"])
        self.assertEqual(len(document["errors"]), 1)  # the stubbed core_bbox failure, recorded
        # 2 x 2 bins of 25 um^2: u1 (1.0) and top_cell (1.0) bottom row,
        # u2 (4.0) top right.
        self.assertEqual(document["density"]["rows"], [[0.04, 0.04], [0.0, 0.16]])
        self.assertTrue(document["density"]["excludes_physical_only"])
        self.assertEqual(document["blocks"], [{"name": "blk_a", "instances": 2, "rect": [1.0, 1.0, 9.0, 9.0]}])


if __name__ == "__main__":
    unittest.main()
