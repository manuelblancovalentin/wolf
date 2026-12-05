import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

import json
from unittest import mock

from wolf.process_watch import (
    PROCESS_RECORD, record_wolf_process, recorded_processes, run_is_alive, run_processes,
    run_recorded_process, tool_name,
)


class RunProcessesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-process-watch-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_no_process_in_an_empty_run_directory(self):
        run_directory = self.root / "run"
        run_directory.mkdir()
        self.assertEqual(run_processes(run_directory), ())
        self.assertFalse(run_is_alive(run_directory))

    def test_a_real_process_whose_cwd_is_the_run_directory_is_found(self):
        run_directory = self.root / "run"
        run_directory.mkdir()
        process = subprocess.Popen(["sleep", "5"], cwd=str(run_directory))
        try:
            deadline = time.time() + 2
            found = ()
            while time.time() < deadline:
                found = run_processes(run_directory)
                if found:
                    break
                time.sleep(0.05)
            self.assertEqual({p.pid for p in found}, {process.pid})
            self.assertTrue(run_is_alive(run_directory))
            self.assertFalse(found[0].orphaned)
            self.assertIn("sleep", found[0].command)
            self.assertGreater(found[0].rss_gib, 0)
        finally:
            process.terminate()
            process.wait()

    def test_a_process_in_a_subdirectory_of_the_run_is_still_found(self):
        run_directory = self.root / "run"
        nested = run_directory / "backend" / "cadence-genus"
        nested.mkdir(parents=True)
        process = subprocess.Popen(["sleep", "5"], cwd=str(nested))
        try:
            deadline = time.time() + 2
            found = ()
            while time.time() < deadline:
                found = run_processes(run_directory)
                if found:
                    break
                time.sleep(0.05)
            self.assertEqual({p.pid for p in found}, {process.pid})
        finally:
            process.terminate()
            process.wait()

    def test_a_process_outside_the_run_directory_is_not_found(self):
        run_directory = self.root / "run"
        run_directory.mkdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        process = subprocess.Popen(["sleep", "5"], cwd=str(elsewhere))
        try:
            time.sleep(0.2)
            self.assertEqual(run_processes(run_directory), ())
        finally:
            process.terminate()
            process.wait()

    def test_a_process_still_working_in_a_deleted_run_directory_is_flagged_orphaned(self):
        run_directory = self.root / "run"
        run_directory.mkdir()
        process = subprocess.Popen(["sleep", "5"], cwd=str(run_directory))
        try:
            deadline = time.time() + 2
            while time.time() < deadline and not run_processes(run_directory):
                time.sleep(0.05)
            os.rmdir(run_directory)
            found = run_processes(run_directory)
            self.assertEqual({p.pid for p in found}, {process.pid})
            self.assertTrue(found[0].orphaned)
        finally:
            process.terminate()
            process.wait()

    def test_a_finished_process_is_no_longer_found(self):
        run_directory = self.root / "run"
        run_directory.mkdir()
        process = subprocess.Popen(["true"], cwd=str(run_directory))
        process.wait()
        self.assertEqual(run_processes(run_directory), ())
        self.assertFalse(run_is_alive(run_directory))


class RecordedProcessTests(unittest.TestCase):
    """wolf.processes: the run's own record of its processes, and how
    each one ended."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-process-record-")
        self.run = Path(self.temporary.name) / "demo.3"
        self.run.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, lines, logs=None):
        (self.run / PROCESS_RECORD).write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        for name, text in (logs or {}).items():
            path = self.run / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def by_pid(self):
        return {process.pid: process for process in recorded_processes(self.run)}

    def test_no_record_is_an_empty_list(self):
        self.assertEqual(recorded_processes(self.run), [])

    def test_exit_codes_and_signals(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0}|900001|flowtool|floorplan|kind=invocation",
            f"exit|{t0 + 10}|900001|flowtool|floorplan|code=0",
            f"start|{t0 + 11}|900002|flowtool|prects|kind=invocation",
            f"exit|{t0 + 20}|900002|flowtool|prects|code=2",
            f"start|{t0 + 21}|900003|flowtool|cts|kind=invocation",
            f"exit|{t0 + 30}|900003|flowtool|cts|signal=SIGKILL",
        ])
        processes = self.by_pid()
        self.assertEqual(processes[900001].state, "exited")
        self.assertEqual((processes[900002].state, processes[900002].exit_code), ("failed", 2))
        self.assertEqual((processes[900003].state, processes[900003].signal), ("killed", "SIGKILL"))
        self.assertEqual(processes[900003].ended, t0 + 30)

    def test_a_signal_the_log_reports_makes_a_failed_exit_a_kill(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0}|900011|flowtool|cts|kind=invocation;log=flowtool.cts.log",
            f"exit|{t0 + 30}|900011|flowtool|cts|code=1",
        ], logs={"flowtool.cts.log": "Waiting for flows...\n**INFO (SIGNAL): Exiting on SIGTERM\n"})
        process = self.by_pid()[900011]
        self.assertEqual((process.state, process.signal), ("killed", "SIGTERM"))

    def test_a_tool_session_gone_without_a_normal_end_is_killed(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0}|900021|flowtool|cts|kind=invocation;log=flowtool.cts.log",
            f"start|{t0 + 5}|900022|innovus|flow_current.implementation.cts|log=logs/cts.log",
        ], logs={
            "flowtool.cts.log": "**INFO (SIGNAL): Exiting on SIGTERM\n",
            "logs/cts.log": "*** Starting place_detail ***\n",
        })
        processes = self.by_pid()
        tool = processes[900022]
        self.assertEqual((tool.state, tool.stage, tool.signal), ("killed", "cts", "SIGTERM"))
        self.assertIsNotNone(tool.ended)
        self.assertEqual(processes[900021].state, "killed")

    def test_a_tool_session_that_ended_normally_is_exited(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0 + 5}|900031|innovus|flow_current.implementation.floorplan|log=logs/floorplan.log",
        ], logs={"logs/floorplan.log": '--- Ending "Innovus" (totcpu=0:25:12, real=0:15:11) ---\n'})
        self.assertEqual(self.by_pid()[900031].state, "exited")

    def test_a_tool_session_under_a_clean_invocation_is_exited(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0}|900041|flowtool|floorplan|kind=invocation",
            f"start|{t0 + 5}|900042|genus|block.synthesis.syn_generic",
            f"exit|{t0 + 30}|900041|flowtool|floorplan|code=0",
        ])
        self.assertEqual(self.by_pid()[900042].state, "exited")

    def test_an_oom_kill_is_named_when_the_cgroup_counted_one(self):
        t0 = time.time() - 100
        self.write([
            f"start|{t0}|900051|wolf|cts..cts|cgroup=/user.slice/demo.scope;oom_kill=0",
            f"start|{t0 + 1}|900052|flowtool|cts|kind=invocation;cgroup=/user.slice/demo.scope;oom_kill=0",
            f"start|{t0 + 5}|900053|innovus|flow_current.implementation.cts|log=logs/cts.log",
        ], logs={"logs/cts.log": "*** Starting place_detail ***\n"})
        with mock.patch("wolf.process_watch._oom_kill_count", return_value=1):
            tool = self.by_pid()[900053]
        self.assertEqual((tool.state, tool.cause), ("killed", "oom-kill"))

    def test_a_live_recorded_process_is_running(self):
        process = subprocess.Popen(["sleep", "5"], cwd=str(self.run))
        try:
            self.write([f"start|{time.time()}|{process.pid}|innovus|flow_current.implementation.cts"])
            entry = self.by_pid()[process.pid]
            self.assertEqual(entry.state, "running")
            self.assertGreater(entry.rss_gib, 0)
        finally:
            process.terminate()
            process.wait()

    def test_a_reused_pid_is_not_the_recorded_process(self):
        process = subprocess.Popen(["sleep", "5"], cwd=str(self.run))
        try:
            self.write([f"start|{time.time() - 3600}|{process.pid}|innovus|flow_current.implementation.cts"])
            self.assertEqual(self.by_pid()[process.pid].state, "killed")
        finally:
            process.terminate()
            process.wait()

    def test_a_rotated_log_is_the_sessions_own(self):
        old = self.run / "logs" / "cts.log"
        old.parent.mkdir()
        old.write_text("old session\n", encoding="utf-8")
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        (self.run / "logs" / "cts.log1").write_text('--- Ending "Innovus" ---\n', encoding="utf-8")
        self.write([f"start|{time.time() - 60}|900061|innovus|flow_current.implementation.cts|log=logs/cts.log"])
        entry = self.by_pid()[900061]
        self.assertEqual((entry.log, entry.state), ("logs/cts.log1", "exited"))

    def test_run_recorded_process_records_the_exit_code_and_signal(self):
        code = run_recorded_process(self.run, ["sh", "-c", "exit 3"], role="flowtool", stage="floorplan")
        self.assertEqual(code, 3)
        code = run_recorded_process(self.run, ["sh", "-c", "kill -TERM $$"], role="flowtool", stage="prects")
        self.assertEqual(code, -15)
        states = [(process.stage, process.state, process.exit_code, process.signal)
                  for process in recorded_processes(self.run)]
        self.assertEqual(states, [("floorplan", "failed", 3, None), ("prects", "killed", None, "SIGTERM")])

    def test_record_wolf_process_records_a_normal_end(self):
        with record_wolf_process(self.run, "cts..cts"):
            pass
        (process,) = recorded_processes(self.run)
        self.assertEqual((process.role, process.state), ("wolf", "exited"))

    def test_entries_carry_no_paths(self):
        t0 = time.time() - 100
        self.write([f"start|{t0}|900071|innovus|flow_current.implementation.cts|log=logs/cts.log"],
                   logs={"logs/cts.log": "Exiting on SIGTERM\n"})
        entry = recorded_processes(self.run)[0].as_dict()
        self.assertEqual(set(entry) - {"pid", "tool", "state", "stage", "started", "ended", "signal"}, set())
        self.assertNotIn(str(self.run), json.dumps(entry))

    def test_tool_names_carry_no_paths(self):
        self.assertEqual(tool_name("/opt/cadence/innovus/bin/64bit/innovus -batch"), "innovus")
        self.assertEqual(tool_name("/envs/wolf/bin/python3.12 /site/bin/wolf run"), "wolf")


if __name__ == "__main__":
    unittest.main()
