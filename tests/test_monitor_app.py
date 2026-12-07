import asyncio
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from textual.widgets import Tree

from wolf.log_view import LineIndex, LogView
from wolf.monitor_app import MonitorApp
from wolf.ui import WOLF_HEADER, fitted_banner


def _run_async(coro):
    return asyncio.run(coro)


class MonitorAppTests(unittest.TestCase):
    """Drives the real TUI (Textual's own headless Pilot), the same bar
    `wolf env menu`/`wolf config menu` are held to. One merged
    tree-table: every stage is a top-level row, expandable in place
    into its own step detail -- not a table alongside a separate
    detail pane."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-monitor-")
        self.root = Path(self.temporary.name)
        self.run_directory = self.root / "work" / "demo.1"
        self.run_directory.mkdir(parents=True)
        (self.run_directory / "wolf.resolved.yaml").write_text(
            "schema: wolf.resolved-run/v1\nenvironment: demo-env\n"
            "backend:\n  name: cadence-flowtool\n", encoding="utf-8",
        )
        # A real placeholder process working in the run directory: a
        # "running" stage is now cross-checked against the real process
        # table (see wolf.process_watch), so a fixture that wants a
        # stage to actually show as running, not "stalled", needs one.
        self._worker = subprocess.Popen(["sleep", "30"], cwd=str(self.run_directory))

        def _stop_worker():
            self._worker.kill()
            self._worker.wait()

        self.addCleanup(_stop_worker)

    def tearDown(self):
        self.temporary.cleanup()

    def _write_status(self, text: str) -> None:
        (self.run_directory / "flow.status").write_text(text, encoding="utf-8")

    def _write_events(self, text: str) -> None:
        (self.run_directory / "wolf.step-status").write_text(text, encoding="utf-8")

    @staticmethod
    def _stage_nodes(app):
        return list(app.query_one("#stages", Tree).root.children)

    def _node_for(self, app, stage_name):
        for node in self._stage_nodes(app):
            if node.data == stage_name:
                return node
        raise AssertionError(f"no stage row for {stage_name!r}")

    def test_the_running_stage_is_auto_expanded_on_startup(self):
        self._write_status(
            "{script flowtool status invoked arguments "
            "{-from syn_map -to syn_map -interactive}}\n"
        )
        self._write_events("block_start|starting|1700000000\n")

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                self.assertEqual(app._expanded_stage, "syn_map")
                nodes = self._stage_nodes(app)
                self.assertEqual(len(nodes), 9)
                syn_map = self._node_for(app, "syn_map")
                self.assertTrue(syn_map.is_expanded)
                labels = [str(child.label) for child in syn_map.children]
                self.assertTrue(any("block_start" in label for label in labels))
                # Every other stage row stays collapsed, with no
                # children materialized at all.
                other = self._node_for(app, "syn_generic")
                self.assertFalse(other.is_expanded)
                self.assertEqual(len(other.children), 0)

        _run_async(drive())

    def test_selecting_a_different_row_switches_the_expanded_stage(self):
        self._write_status(
            "{script flowtool status invoked arguments "
            "{-from syn_map -to syn_map -interactive}}\n"
        )
        self._write_events("block_start|starting|1700000000\n")

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                self.assertEqual(app._expanded_stage, "syn_map")
                tree = app.query_one("#stages", Tree)
                tree.move_cursor(self._node_for(app, "syn_generic"))
                await pilot.press("enter")
                await pilot.pause()
                self.assertEqual(app._expanded_stage, "syn_generic")
                self.assertTrue(self._node_for(app, "syn_generic").is_expanded)
                self.assertFalse(self._node_for(app, "syn_map").is_expanded)

        _run_async(drive())

    def test_selecting_the_already_expanded_row_collapses_it(self):
        self._write_status(
            "{script flowtool status invoked arguments "
            "{-from syn_map -to syn_map -interactive}}\n"
        )
        self._write_events("block_start|starting|1700000000\n")

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                tree = app.query_one("#stages", Tree)
                tree.move_cursor(self._node_for(app, "syn_map"))
                await pilot.press("enter")
                await pilot.pause()
                self.assertIsNone(app._expanded_stage)
                self.assertEqual(len(self._node_for(app, "syn_map").children), 0)

        _run_async(drive())

    def test_selecting_a_leaf_step_row_does_not_toggle_the_stage(self):
        """A leaf step row is itself selectable (Tree fires
        NodeSelected for it too), but it must not be mistaken for a
        stage row and toggle the expansion."""
        self._write_status(
            "{script flowtool status invoked arguments "
            "{-from syn_map -to syn_map -interactive}}\n"
        )
        self._write_events("block_start|starting|1700000000\n")

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                tree = app.query_one("#stages", Tree)
                leaf = self._node_for(app, "syn_map").children[0]
                tree.move_cursor(leaf)
                await pilot.press("enter")
                await pilot.pause()
                self.assertEqual(app._expanded_stage, "syn_map")

        _run_async(drive())

    def test_the_cursor_position_survives_a_periodic_refresh(self):
        """Regression: TreeNode._line (what move_cursor reads to pick a
        line) is only populated once Tree's own _tree_lines is built --
        lazily, on next access -- not synchronously when a node is
        added. Without forcing that build before move_cursor, the
        cursor silently snapped back to the first row on every single
        periodic refresh, making it impossible to navigate away from
        row 0 while the panel kept auto-updating."""
        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                tree = app.query_one("#stages", Tree)
                tree.move_cursor(self._node_for(app, "syn_opt"))
                await pilot.pause()
                self.assertEqual(tree.cursor_node.data, "syn_opt")
                app._refresh()
                await pilot.pause()
                self.assertEqual(tree.cursor_node.data, "syn_opt")

        _run_async(drive())

    def test_no_running_stage_leaves_nothing_expanded_by_default(self):
        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                self.assertIsNone(app._expanded_stage)
                self.assertEqual(len(self._stage_nodes(app)), 9)

        _run_async(drive())

    def test_qor_columns_populate_from_real_reports(self):
        reports = self.run_directory / "reports" / "syn_generic"
        reports.mkdir(parents=True)
        (reports / "area.syn_generic.rpt").write_text(
            "-------------------------------------------------------------\n"
            "ESP_ASIC_TOP                 3286713 24485968.048    87.318  24486055.365 \n",
            encoding="utf-8",
        )
        (reports / "timing.syn_generic.rpt").write_text(
            " View: ALL            -607.6  -34174.8    66 \n", encoding="utf-8",
        )
        (reports / "power.syn_generic.rpt").write_text(
            "    Subtotal     1.26162e-01  8.46601e-01  1.89968e-05  9.72781e-01 100.00%\n",
            encoding="utf-8",
        )

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                node = self._node_for(app, "syn_generic")
                row = str(node.label)
                self.assertIn("24.49", row)
                self.assertIn("-607.6", row)
                self.assertIn("972.8", row)

        _run_async(drive())

    def _running_syn_map(self):
        self._write_status(
            "{script flowtool status invoked arguments "
            "{-from syn_map -to syn_map -interactive}}\n"
        )
        self._write_events("block_start|starting|1700000000\n")

    def test_skipped_stages_can_be_hidden_and_shown_again(self):
        self._running_syn_map()

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                names = [node.data for node in self._stage_nodes(app)]
                self.assertIn("syn_generic", names)  # Skipped: syn_map, after it, started.
                self.assertTrue(app.check_action("hide_skipped", ()))
                self.assertFalse(app.check_action("show_skipped", ()))
                titles = [command.title for command in app.get_system_commands(app.screen)]
                self.assertIn("Hide skipped stages and steps", titles)
                await pilot.press("s")
                await pilot.pause()
                names = [node.data for node in self._stage_nodes(app)]
                self.assertNotIn("syn_generic", names)
                self.assertIn("syn_map", names)
                self.assertTrue(app.check_action("show_skipped", ()))
                titles = [command.title for command in app.get_system_commands(app.screen)]
                self.assertIn("Show skipped stages and steps", titles)
                await pilot.press("s")
                await pilot.pause()
                self.assertIn("syn_generic", [node.data for node in self._stage_nodes(app)])

        _run_async(drive())

    def test_the_processes_working_in_the_run_are_listed(self):
        self._running_syn_map()

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await pilot.pause()
                widget = app.query_one("#processes")
                self.assertTrue(widget.display)
                rendered = self._plain(app, widget)
                self.assertIn(str(self._worker.pid), rendered)
                self.assertIn("sleep", rendered)
                self.assertIn("running", rendered)

        _run_async(drive())

    @staticmethod
    def _plain(app, widget):
        from rich.console import Console

        with open(os.devnull, "w", encoding="utf-8") as sink:
            console = Console(width=150, record=True, file=sink)
            console.print(widget.content)
            return console.export_text()

    def _syn_map_logs(self, lines: int = 500):
        self._running_syn_map()
        logs = self.run_directory / "logs"
        logs.mkdir()
        (logs / "syn_map.log").write_text("".join(f"line {n}\n" for n in range(lines)), encoding="utf-8")
        (self.run_directory / "flow.latest.log").symlink_to("logs/syn_map.log")
        return logs

    @staticmethod
    async def _settle(pilot):
        for _ in range(3):
            await pilot.pause()

    def test_the_log_panel_follows_the_latest_log_and_fills_the_space(self):
        logs = self._syn_map_logs()

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await self._settle(pilot)
                view = app.query_one("#log", LogView)
                self.assertEqual(view.border_title, "flow.latest.log → logs/syn_map.log")
                self.assertGreater(view.content_size.height, 3)
                self.assertEqual(view.visible_lines()[-1], "line 499")
                with open(logs / "syn_map.log", "a", encoding="utf-8") as handle:
                    handle.write("line 500\n")
                app._refresh()
                await self._settle(pilot)
                self.assertEqual(view.visible_lines()[-1], "line 500")
                (logs / "syn_map.log1").write_text("new session \x1b[1;31mred\x1b[0m\n", encoding="utf-8")
                (self.run_directory / "flow.latest.log").unlink()
                (self.run_directory / "flow.latest.log").symlink_to("logs/syn_map.log1")
                app._refresh()
                await self._settle(pilot)
                self.assertEqual(view.border_title, "flow.latest.log → logs/syn_map.log1")
                self.assertEqual(view.visible_lines(), ["new session red"])

        _run_async(drive())

    def test_the_log_stops_following_while_scrolled_up(self):
        logs = self._syn_map_logs()

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await self._settle(pilot)
                view = app.query_one("#log", LogView)
                await pilot.press("pageup")
                await self._settle(pilot)
                self.assertFalse(view.follow)
                self.assertIn("End: follow", view.border_subtitle)
                shown = view.visible_lines()
                with open(logs / "syn_map.log", "a", encoding="utf-8") as handle:
                    handle.write("line 500\n")
                app._refresh()
                await self._settle(pilot)
                self.assertEqual(view.visible_lines(), shown)
                await pilot.press("home")
                await self._settle(pilot)
                self.assertEqual(view.visible_lines()[0], "line 0")
                await pilot.press("end")
                await self._settle(pilot)
                self.assertTrue(view.follow)
                self.assertEqual(view.visible_lines()[-1], "line 500")

        _run_async(drive())

    def test_enter_on_a_stage_or_step_opens_its_log(self):
        logs = self._syn_map_logs()
        (logs / "syn_generic.log").write_text(
            "".join(f"early {n}\n" for n in range(200))
            + "#@ Begin verbose flow_step synthesis.syn_generic.run_syn_generic\n"
            + "".join(f"later {n}\n" for n in range(200)), encoding="utf-8",
        )

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await self._settle(pilot)
                view = app.query_one("#log", LogView)
                tree = app.query_one("#stages", Tree)
                self.assertFalse(app.check_action("latest_log", ()))
                tree.move_cursor(self._node_for(app, "syn_generic"))
                await pilot.press("enter")
                await self._settle(pilot)
                self.assertEqual(view.border_title, "logs/syn_generic.log")
                self.assertEqual(view.visible_lines()[-1], "later 199")
                step = next(
                    node for node in self._node_for(app, "syn_generic").children
                    if node.data[1] == "run_syn_generic"
                )
                tree.move_cursor(step)
                await pilot.press("enter")
                await self._settle(pilot)
                self.assertEqual(
                    view.visible_lines()[0], "#@ Begin verbose flow_step synthesis.syn_generic.run_syn_generic",
                )
                app._refresh()
                await self._settle(pilot)
                self.assertEqual(tree.cursor_node.data, ("syn_generic", "run_syn_generic"))
                self.assertEqual(view.border_title, "logs/syn_generic.log")
                await pilot.press("l")
                await self._settle(pilot)
                self.assertEqual(view.border_title, "flow.latest.log → logs/syn_map.log")
                self.assertEqual(view.visible_lines()[-1], "line 499")

        _run_async(drive())

    def test_each_pane_can_be_turned_off_and_on(self):
        self._syn_map_logs()

        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await self._settle(pilot)
                view = app.query_one("#log", LogView)
                before = view.content_size.height
                for key, selector in (
                    ("1", "#banner"), ("2", "#info"), ("4", "#processes"),
                ):
                    await pilot.press(key)
                    await self._settle(pilot)
                    self.assertFalse(app.query_one(selector).display, selector)
                self.assertGreater(view.content_size.height, before)
                titles = [command.title for command in app.get_system_commands(app.screen)]
                self.assertIn("Show banner", titles)
                self.assertIn("Hide log", titles)
                await pilot.press("5")
                await self._settle(pilot)
                self.assertFalse(view.display)
                self.assertFalse(app.check_action("scroll_log", ("end",)))
                self.assertGreater(app.query_one("#stages-pane").size.height, 30)
                await pilot.press("5", "3")
                await self._settle(pilot)
                self.assertFalse(app.query_one("#stages-pane").display)
                self.assertTrue(view.display)

        _run_async(drive())

    def test_the_stage_column_fits_the_longest_name(self):
        async def drive():
            app = MonitorApp(self.run_directory)
            async with app.run_test(size=(160, 55)) as pilot:
                await self._settle(pilot)
                longest = "a_stage_with_a_much_longer_name"
                status = app._status
                stages = (replace(status.stages[0], name=longest), *status.stages[1:])
                app._update_tree(replace(status, stages=stages))
                await self._settle(pilot)
                labels = [str(node.label) for node in self._stage_nodes(app)]
                self.assertEqual(len({label.index("○") for label in labels}), 1)
                header = str(app.query_one("#columns-header").content)
                self.assertEqual(header.index("Status"), labels[0].index("○") + 2)

        _run_async(drive())


class FittedBannerTests(unittest.TestCase):
    def test_the_fill_is_trimmed_around_whole_letters(self):
        full = WOLF_HEADER.split("\n")
        self.assertEqual(fitted_banner(WOLF_HEADER, 200).plain, WOLF_HEADER)
        for width in (80, 50, 38):
            lines = fitted_banner(WOLF_HEADER, width).plain.split("\n")
            self.assertEqual({len(line) for line in lines}, {width})
            for cut, line in zip(lines, full):
                self.assertEqual(cut.strip("░"), line.strip("░"))

    def test_a_plain_title_when_the_letters_do_not_fit(self):
        self.assertEqual(fitted_banner(WOLF_HEADER, 30).plain, "WOLF")


class BannerTests(unittest.TestCase):
    def test_the_banner_keeps_its_rows_beside_a_screen_scrollbar(self):
        async def drive(run_directory):
            app = MonitorApp(run_directory)
            # Too short for every pane, so the screen scrolls and the
            # banner is narrower than the window.
            async with app.run_test(size=(75, 24)) as pilot:
                for _ in range(3):
                    await pilot.pause()
                banner = app.query_one("#banner")
                self.assertTrue(app.screen.show_vertical_scrollbar)
                self.assertEqual(app.screen.scroll_y, 0)
                self.assertIs(app.focused, app.query_one("#stages", Tree))
                self.assertLess(banner.size.width, 75)
                self.assertEqual(banner.size.height, len(WOLF_HEADER.split("\n")))
                self.assertEqual(
                    {len(line) for line in str(banner.content).split("\n")}, {banner.size.width},
                )
                await pilot.resize_terminal(60, 60)
                for _ in range(3):
                    await pilot.pause()
                self.assertEqual(
                    {len(line) for line in str(banner.content).split("\n")}, {banner.size.width},
                )

        with tempfile.TemporaryDirectory(prefix="wolf-monitor-") as directory:
            run_directory = Path(directory) / "demo.1"
            run_directory.mkdir()
            (run_directory / "wolf.resolved.yaml").write_text(
                "schema: wolf.resolved-run/v1\nbackend:\n  name: cadence-flowtool\n", encoding="utf-8",
            )
            _run_async(drive(run_directory))


class LineIndexTests(unittest.TestCase):
    def test_lines_are_indexed_as_the_file_grows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            path.write_bytes(b"one\ntw")
            index = LineIndex(path)
            self.assertTrue(index.update())
            self.assertEqual(index.lines(0, 10), ["one", "tw"])
            with open(path, "ab") as handle:
                handle.write(b"o\r\nthree\n")
            self.assertTrue(index.update())
            self.assertFalse(index.update())
            self.assertEqual(index.lines(0, 10), ["one", "two", "three"])
            self.assertEqual(index.lines(2, 1), ["three"])
            self.assertEqual(index.find(r"^thr"), 2)
            path.write_bytes(b"new\n")
            self.assertTrue(index.update())
            self.assertEqual(index.lines(0, 10), ["new"])


if __name__ == "__main__":
    unittest.main()
