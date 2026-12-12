"""Stage and step progress for a YAML-native Flowtool flow: a running
stage's own elapsed time, feature-gated subflow members, and flows a
stage starts with `schedule_flow` (its report flow). The fixture mirrors
the record formats of a real project-flow run (design_core.10)."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

import yaml

from wolf.backend.flow_features import disabled_flow_members, evaluate_feature_condition
from wolf.process_watch import RunProcess

FLOW_YAML = """\
flow_current:
  - implementation
features:
flows:
  implementation:
    args: -tool innovus -skip_metric -tool_options -disable_user_startup
    steps:
      - floorplan:
          steps:
            - block_start:
            - block_finish:
      - prects:
          steps:
            - block_start:
            - init_design_requirements:
            - run_place_opt:
            - block_finish:
            - report_place_subflow:
      - cts:
          steps:
            - block_start:
            - init_design_requirements:
            - add_clock_tree:
            - block_finish:
            - report_postcts_subflow:
      - postroute_signoff_opt:
          enabled: "postroute_signoff_opt"
          steps:
            - block_start:
            - block_finish:
  init_design_requirements:
    args: -owner site -tool innovus
    steps:
      - set_ocv:
      - tmr_set_place_distance:
          enabled: "tmr_design"
"""

PRECTS = "flow_current.implementation.prects"
_LIVE = (RunProcess(pid=4242, start=time.time(), rss_gib=1.0, command="innovus -batch", cwd="", orphaned=False),)
CTS = "flow_current.implementation.cts"
REPORT = f"{PRECTS}.report_place_subflow.report_place"
CHILD_OF = "{flow:flow_current flow:implementation flow:prects flow:report_place_subflow}"


def _main_record(status: str, when: float, relative_path: str, extra: str = "") -> str:
    return (
        f"{{tool innovus time {when} status {status} flow flow:flow_current "
        f"steps_run {{tool innovus flow flow:flow_current str {relative_path}}}{extra}}}\n"
    )


def _report_record(status: str, when: float, relative_path: str) -> str:
    return (
        f"{{tool innovus time {when} status {status} flow flow:report_place "
        f"steps_run {{tool innovus flow flow:report_place str {relative_path} child_of {CHILD_OF}}} "
        f"child_of {CHILD_OF}}}\n"
    )


class StageProgressFixture(unittest.TestCase):
    """A run that finished floorplan and prects (whose report flow ran
    for 4 hours after its last own step) and is now in cts."""

    report_finished = True

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-stage-progress-")
        self.run = Path(self.temporary.name) / "demo.10"
        self.run.mkdir()
        scripts = self.run / "scripts.1"
        scripts.mkdir()
        flow_yaml = self.run / "flow.demo.yaml"
        flow_yaml.write_text(FLOW_YAML, encoding="utf-8")
        (self.run / "wolf.resolved.yaml").write_text(yaml.safe_dump({
            "environment": "demo-env", "backend": {"name": "cadence-flowtool"},
            "scripts_directory": str(scripts), "flow_yaml": str(flow_yaml),
        }), encoding="utf-8")
        now = time.time()
        self.run_start = now - 20 * 3600
        self.cts_start = now - 3600
        t0 = self.run_start
        report_start = t0 + 10 * 3600
        report_end = report_start + 4 * 3600
        self.report_start, self.report_end = report_start, report_end
        schedule = (
            " flow_schedule {{flow flow:report_place tool innovus no_sync 0 sync 0}}"
        )
        status = [
            "{script flowtool status invoked arguments {-from floorplan -to floorplan}}\n",
            _main_record("starting", t0, "implementation.floorplan.block_start"),
            _main_record("success", t0 + 1, "implementation.floorplan.block_start"),
            _main_record("starting", t0 + 2, "implementation.floorplan.block_finish"),
            _main_record("success", t0 + 600, "implementation.floorplan.block_finish"),
            "{script flowtool status invoked arguments {-from prects -to prects}}\n",
            _main_record("starting", t0 + 700, "implementation.prects.block_start"),
            _main_record("success", t0 + 701, "implementation.prects.block_start"),
            _main_record("starting", t0 + 702, "implementation.prects.init_design_requirements.set_ocv"),
            _main_record("success", t0 + 720, "implementation.prects.init_design_requirements.set_ocv"),
            _main_record("starting", t0 + 730, "implementation.prects.run_place_opt"),
            _main_record("success", report_start - 1000, "implementation.prects.run_place_opt"),
            _main_record("starting", report_start - 900, "implementation.prects.block_finish"),
            _main_record("success", report_start - 899, "implementation.prects.block_finish"),
            _main_record(
                "starting", report_start - 60, "implementation.prects.report_place_subflow.schedule_report_place",
            ),
            _main_record(
                "success", report_start - 50, "implementation.prects.report_place_subflow.schedule_report_place",
                schedule,
            ),
            _report_record("starting", report_start, "report_start"),
            _report_record("success", report_start + 5, "report_start"),
            _report_record("starting", report_start + 10, "report_area_innovus"),
        ]
        report_file = [
            _report_record("starting", report_start, "report_start"),
            _report_record("success", report_start + 5, "report_start"),
            _report_record("starting", report_start + 10, "report_area_innovus"),
        ]
        if self.report_finished:
            finish = [
                _report_record("success", report_end - 10, "report_area_innovus"),
                _report_record("starting", report_end - 5, "report_finish"),
                _report_record("success", report_end, "report_finish"),
            ]
            status += finish
            report_file += finish + [
                f"{{script run_flow tool innovus time {report_end + 5} status complete "
                f"steps_run {{canonical_path {{}}}} flow flow:report_place child_of {CHILD_OF}}}\n"
            ]
        status += [
            "{script flowtool status invoked arguments {-from cts -to cts}}\n",
            _main_record("starting", self.cts_start, "implementation.cts.block_start"),
            _main_record("success", self.cts_start + 1, "implementation.cts.block_start"),
        ]
        (self.run / "flow.status").write_text("".join(status), encoding="utf-8")
        status_d = self.run / "flow.status.d"
        status_d.mkdir()
        (status_d / "prects").write_text("", encoding="utf-8")
        (status_d / "prects.report_place_subflow.report_place").write_text(
            "".join(report_file), encoding="utf-8",
        )
        # wolf.step-status, like the real file: kept for the whole
        # `wolf run`, a scheduled flow's lines relative to that flow.
        step_lines = [
            f"block_start|starting|{t0}|flow_current.implementation.floorplan.block_start",
            f"block_start|success|{t0 + 1}|flow_current.implementation.floorplan.block_start",
            f"block_finish|starting|{t0 + 2}|flow_current.implementation.floorplan.block_finish",
            f"block_finish|success|{t0 + 600}|flow_current.implementation.floorplan.block_finish",
            f"set_ocv|starting|{t0 + 702}|{PRECTS}.init_design_requirements.set_ocv",
            f"set_ocv|success|{t0 + 720}|{PRECTS}.init_design_requirements.set_ocv",
            f"report_start|starting|{report_start}|report_place.report_start",
            f"report_start|success|{report_start + 5}|report_place.report_start",
            f"block_start|starting|{self.cts_start}|{CTS}.block_start",
            f"block_start|success|{self.cts_start + 1}|{CTS}.block_start",
            f"set_ocv|starting|{self.cts_start + 10}|{CTS}.init_design_requirements.set_ocv",
            f"set_ocv|success|{self.cts_start + 40}|{CTS}.init_design_requirements.set_ocv",
            f"add_clock_tree|starting|{self.cts_start + 50}|{CTS}.add_clock_tree",
        ]
        (self.run / "wolf.step-status").write_text("\n".join(step_lines) + "\n", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def detail(self, stage):
        from wolf.backend.cadence_genus import stage_step_detail
        return {name: (state, elapsed) for name, state, elapsed in stage_step_detail(self.run, stage)}


class RunningStageElapsedTests(StageProgressFixture):
    def test_active_elapsed_counts_from_the_running_stage_not_the_run(self):
        from wolf.backend.cadence_genus import genus_run_active_elapsed
        self.assertAlmostEqual(genus_run_active_elapsed(self.run), 3600, delta=30)

    def test_status_gives_the_running_stage_its_own_elapsed_and_a_labelled_wall_clock(self):
        from unittest import mock

        from wolf.status import elapsed_fields, load_status
        with mock.patch("wolf.process_watch.run_processes", return_value=_LIVE):
            status = load_status(self.run)
        cts = next(stage for stage in status.stages if stage.name == "cts")
        self.assertEqual(cts.status, "running")
        self.assertAlmostEqual(cts.elapsed_seconds, 3600, delta=30)
        run = status.as_dict()["run"]
        self.assertEqual(run["elapsed_basis"], "wall-clock")
        self.assertAlmostEqual(run["elapsed_seconds"], 20 * 3600, delta=30)
        self.assertEqual([label for label, _ in elapsed_fields(status)][0], "Elapsed (wall clock)")
        self.assertNotIn("stage_timestamps", status.metrics)


class FeatureGatedMemberTests(StageProgressFixture):
    def test_a_subflow_whose_gated_member_never_runs_is_complete(self):
        self.assertEqual(self.detail("prects")["init_design_requirements"][0], "complete")
        self.assertEqual(self.detail("cts")["init_design_requirements"][0], "complete")

    def test_a_feature_disabled_stage_is_skipped_from_the_start(self):
        from wolf.status import load_status
        stages = {stage.name: stage.status for stage in load_status(self.run).stages}
        self.assertEqual(stages["postroute_signoff_opt"], "skipped")


class ScheduledFlowTests(StageProgressFixture):
    def test_the_report_subflow_shows_the_scheduled_flow_and_its_time(self):
        state, elapsed = self.detail("prects")["report_place_subflow"]
        self.assertEqual(state, "complete")
        self.assertAlmostEqual(elapsed, self.report_end - (self.report_start - 60), delta=1)

    def test_relative_step_status_lines_are_placed_under_the_scheduling_step(self):
        from wolf.backend.cadence_genus import genus_run_step_events
        events = genus_run_step_events(self.run)
        self.assertIn(f"{REPORT}.report_start", events)
        self.assertNotIn("report_place.report_start", events)

    def test_the_stage_span_includes_its_scheduled_flow(self):
        from wolf.backend.cadence_genus import genus_run_stage_timestamps
        started, ended = genus_run_stage_timestamps(self.run)["prects"]
        self.assertAlmostEqual(ended, self.report_end, delta=1)

    def test_scheduled_flows_are_listed_per_stage(self):
        from wolf.backend.cadence_genus import stage_scheduled_flows
        flows = stage_scheduled_flows(self.run, "prects")
        self.assertEqual([(entry["flow"], entry["state"]) for entry in flows], [("report_place", "complete")])
        self.assertEqual(stage_scheduled_flows(self.run, "cts"), [])

    def test_snapshot_carries_scheduled_flows(self):
        from wolf.snapshot import build_snapshot
        snapshot = build_snapshot(self.run)
        prects = next(stage for stage in snapshot["stages"] if stage["name"] == "prects")
        self.assertEqual(prects["scheduled_flows"][0]["status"], "succeeded")
        self.assertEqual(prects["scheduled_flows"][0]["path"], REPORT)
        report = next(step for step in prects["steps"] if step["name"] == "report_place_subflow")
        self.assertEqual(report["status"], "succeeded")
        json.dumps(snapshot)


class RunningScheduledFlowTests(StageProgressFixture):
    report_finished = False

    def setUp(self):
        super().setUp()
        # The report flow is still running: drop cts, which only starts
        # after it.
        status = (self.run / "flow.status").read_text(encoding="utf-8").splitlines(keepends=True)
        (self.run / "flow.status").write_text(
            "".join(line for line in status if "cts" not in line), encoding="utf-8",
        )
        steps = (self.run / "wolf.step-status").read_text(encoding="utf-8").splitlines(keepends=True)
        (self.run / "wolf.step-status").write_text(
            "".join(line for line in steps if ".cts." not in line), encoding="utf-8",
        )

    def test_the_stage_and_its_report_subflow_run_while_the_report_flow_runs(self):
        from wolf.backend.cadence_genus import genus_run_stage_timestamps, rollup_stage_states, genus_run_status
        self.assertEqual(self.detail("prects")["report_place_subflow"][0], "running")
        _, states = genus_run_status(self.run)
        rolled = rollup_stage_states(states, ("floorplan", "prects", "cts"), run_directory=self.run)
        self.assertEqual(rolled["prects"], "running")
        self.assertIsNone(genus_run_stage_timestamps(self.run)["prects"][1])


class RerunStageTests(StageProgressFixture):
    """cts was killed mid-stage (its records only ever reached
    flow.status.d/cts), then rerun in the same run directory: a new
    invocation marker, an empty flow.status.d/cts_1, and a fresh
    wolf.step-status holding only the new session's pre-steps."""

    def setUp(self):
        super().setUp()
        status = (self.run / "flow.status").read_text(encoding="utf-8").splitlines(keepends=True)
        main = [line for line in status if "implementation.cts" not in line]
        main.append("{script flowtool status invoked arguments {-from cts -to cts}}\n")
        (self.run / "flow.status").write_text("".join(main), encoding="utf-8")
        status_d = self.run / "flow.status.d"
        (status_d / "cts").write_text("".join([
            _main_record("starting", self.cts_start, "implementation.cts.block_start"),
            _main_record("success", self.cts_start + 1, "implementation.cts.block_start"),
            _main_record("starting", self.cts_start + 10, "implementation.cts.init_design_requirements.set_ocv"),
            _main_record("success", self.cts_start + 40, "implementation.cts.init_design_requirements.set_ocv"),
            _main_record("starting", self.cts_start + 50, "implementation.cts.add_clock_tree"),
        ]), encoding="utf-8")
        (status_d / "cts_1").write_text("", encoding="utf-8")
        self.rerun_start = time.time() - 300
        (self.run / "wolf.step-status").write_text("".join(
            f"{name}|{state}|{self.rerun_start + offset}|{CTS}.{name}\n"
            for name, state, offset in (
                ("activate_views", "starting", 0), ("activate_views", "success", 1),
                ("init_mcpu", "starting", 2), ("init_mcpu", "success", 3),
            )
        ), encoding="utf-8")

    def status(self):
        from unittest import mock

        from wolf.status import load_status
        with mock.patch("wolf.process_watch.run_processes", return_value=_LIVE):
            return load_status(self.run)

    def test_a_rerun_stage_runs_from_its_own_attempt_start(self):
        status = self.status()
        stages = {stage.name: stage for stage in status.stages}
        self.assertEqual(stages["cts"].status, "running")
        self.assertAlmostEqual(stages["cts"].elapsed_seconds, 300, delta=30)
        self.assertEqual(stages["prects"].status, "complete")
        self.assertEqual(status.state, "running")
        self.assertAlmostEqual(status.wall_elapsed_seconds, 20 * 3600, delta=30)

    def test_the_rerun_is_numbered_and_the_old_attempt_is_not_reported_as_current(self):
        from wolf.backend.cadence_genus import stage_attempts
        attempt, started = stage_attempts(self.run)["cts"]
        self.assertEqual(attempt, 2)
        self.assertLessEqual(started, self.rerun_start)
        detail = self.detail("cts")
        self.assertEqual(detail["add_clock_tree"][0], "pending")
        self.assertEqual(detail["block_start"][0], "pending")

    def test_earlier_stages_keep_their_history(self):
        detail = self.detail("prects")
        self.assertEqual(detail["run_place_opt"][0], "complete")
        self.assertIsNotNone(detail["run_place_opt"][1])

    def test_the_new_attempts_own_records_are_read_from_its_status_file(self):
        (self.run / "flow.status.d" / "cts_1").write_text("".join([
            _main_record("starting", self.rerun_start + 10, "implementation.cts.block_start"),
            _main_record("success", self.rerun_start + 11, "implementation.cts.block_start"),
            _main_record("starting", self.rerun_start + 20, "implementation.cts.init_design_requirements.set_ocv"),
        ]), encoding="utf-8")
        detail = self.detail("cts")
        self.assertEqual(detail["block_start"][0], "complete")
        self.assertEqual(detail["init_design_requirements"][0], "running")
        self.assertEqual(detail["add_clock_tree"][0], "pending")


class RunningStageInStatusDirectoryTests(StageProgressFixture):
    """Flowtool keeps a running stage's records in flow.status.d/<stage>
    and copies them into flow.status only when the stage ends."""

    def setUp(self):
        super().setUp()
        status = (self.run / "flow.status").read_text(encoding="utf-8").splitlines(keepends=True)
        cts = [line for line in status if "implementation.cts" in line]
        (self.run / "flow.status").write_text(
            "".join(line for line in status if line not in cts), encoding="utf-8",
        )
        (self.run / "flow.status.d" / "cts").write_text("".join(cts), encoding="utf-8")
        (self.run / "wolf.step-status").write_text("", encoding="utf-8")

    def test_the_running_stage_is_read_from_its_status_file(self):
        from wolf.backend.cadence_genus import genus_run_stage_timestamps
        self.assertEqual(self.detail("cts")["block_start"][0], "complete")
        started, ended = genus_run_stage_timestamps(self.run)["cts"]
        self.assertAlmostEqual(started, self.cts_start, delta=1)
        self.assertIsNone(ended)


class KilledStageTests(StageProgressFixture):
    """cts's session died an hour ago (killed, nothing left running in
    the run directory)."""

    def setUp(self):
        super().setUp()
        self.died = time.time() - 1800
        logs = self.run / "logs"
        logs.mkdir()
        (logs / "cts.log").write_text("*** Starting place_detail ***\n", encoding="utf-8")
        (self.run / "flowtool.cts.log").write_text(
            "Waiting for flows to return... (1 running)\n**INFO (SIGNAL): Exiting on SIGTERM\n", encoding="utf-8",
        )
        for path in (logs / "cts.log", self.run / "flowtool.cts.log"):
            os.utime(path, (self.died, self.died))

    def status(self):
        from unittest import mock

        from wolf.status import load_status
        with mock.patch("wolf.process_watch.run_processes", return_value=()):
            return load_status(self.run)

    def test_a_stage_whose_log_reports_a_signal_is_killed_and_stops_counting(self):
        status = self.status()
        cts = next(stage for stage in status.stages if stage.name == "cts")
        self.assertEqual(cts.status, "killed")
        self.assertEqual(cts.termination["signal"], "SIGTERM")
        self.assertAlmostEqual(cts.elapsed_seconds, self.died - self.cts_start, delta=5)
        self.assertEqual((status.state, status.killed_stage), ("killed", "cts"))
        self.assertAlmostEqual(status.wall_elapsed_seconds, self.died - self.run_start, delta=5)
        self.assertNotIn("cadence.current_activity", status.metrics)
        stage = status.as_dict()["stages"][[s.name for s in status.stages].index("cts")]
        self.assertEqual(stage["termination"]["signal"], "SIGTERM")
        self.assertNotIn("ended_unix", stage["termination"])

    def test_a_recorded_tool_session_names_the_process(self):
        (self.run / "wolf.processes").write_text(
            f"start|{self.cts_start - 5}|900101|flowtool|cts|kind=invocation;log=flowtool.cts.log\n"
            f"start|{self.cts_start}|900102|innovus|{CTS}|log=logs/cts.log\n",
            encoding="utf-8",
        )
        status = self.status()
        cts = next(stage for stage in status.stages if stage.name == "cts")
        self.assertEqual((cts.termination["tool"], cts.termination["pid"]), ("innovus", 900102))
        self.assertEqual({entry["pid"]: entry["state"] for entry in status.processes},
                         {900101: "killed", 900102: "killed"})
        from wolf.status import termination_text
        self.assertIn("innovus pid 900102 killed (SIGTERM)", termination_text(status))

    def test_without_evidence_a_dead_stage_is_stalled(self):
        (self.run / "flowtool.cts.log").write_text("Waiting for flows to return...\n", encoding="utf-8")
        os.utime(self.run / "flowtool.cts.log", (self.died, self.died))
        status = self.status()
        self.assertEqual((status.state, status.stalled_stage), ("stalled", "cts"))
        cts = next(stage for stage in status.stages if stage.name == "cts")
        self.assertAlmostEqual(cts.elapsed_seconds, self.died - self.cts_start, delta=5)

    def test_the_snapshot_reports_the_kill(self):
        from unittest import mock

        from wolf.snapshot import build_snapshot
        with mock.patch("wolf.process_watch.run_processes", return_value=()):
            snapshot = build_snapshot(self.run)
        cts = next(stage for stage in snapshot["stages"] if stage["name"] == "cts")
        self.assertEqual(cts["status"], "killed")
        self.assertEqual(cts["termination"]["signal"], "SIGTERM")
        self.assertIsNotNone(cts["ended"])
        self.assertEqual(snapshot["run"]["killed_stage"], "cts")
        json.dumps(snapshot)


class SettledStepStateTests(unittest.TestCase):
    def test_no_step_stays_running_in_an_ended_stage(self):
        from wolf.backend.cadence_genus import _settle_step_state
        self.assertEqual(_settle_step_state("running", {"a": "complete"}, "complete"), "complete")
        self.assertEqual(_settle_step_state("running", {"a": "running"}, "complete"), "unknown")
        self.assertEqual(_settle_step_state("running", {"a": "complete"}, "failed"), "unknown")
        self.assertEqual(_settle_step_state("running", {"a": "running"}, "running"), "running")


class FeatureConditionTests(unittest.TestCase):
    def test_expressions(self):
        self.assertIs(evaluate_feature_condition("tmr_design", []), False)
        self.assertIs(evaluate_feature_condition("tmr_design", ["tmr_design"]), True)
        self.assertIs(evaluate_feature_condition("!report_none && report_inline", ["report_inline"]), True)
        self.assertIs(evaluate_feature_condition("sta_eco && !sta_dmmmc", ["sta_eco", "sta_dmmmc"]), False)
        self.assertIs(evaluate_feature_condition("(a || b) && !c", ["b"]), True)

    def test_unreadable_conditions_are_none(self):
        for expression in ("", "a &&", "a b", "(a", 3, None, "a == b"):
            self.assertIsNone(evaluate_feature_condition(expression, []))

    def test_disabled_members_follow_global_and_flow_features(self):
        document = yaml.safe_load(FLOW_YAML)
        disabled = disabled_flow_members(document)
        self.assertIn(("init_design_requirements", "tmr_set_place_distance"), disabled)
        self.assertIn(("implementation", "postroute_signoff_opt"), disabled)
        document["features"] = ["tmr_design"]
        self.assertNotIn(("init_design_requirements", "tmr_set_place_distance"), disabled_flow_members(document))


if __name__ == "__main__":
    unittest.main()
