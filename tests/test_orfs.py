import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"
BASH = shutil.which("bash") or "/bin/bash"

import sys

sys.path.insert(0, str(SOURCE_ROOT))

from wolf.backend import get_backend
from wolf.backend.orfs import ORFS_STAGES, RuntimeDiagnostic, _git_revision
from wolf.commands import run as run_command
from wolf.context import ResolvedContext
from wolf.package import InstalledPackage, PackageRegistry


class OrfsPythonBackendTests(unittest.TestCase):
    def setUp(self):
        self._config_home = tempfile.TemporaryDirectory(prefix="wolf-orfs-config-")
        self._config_environment = mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": self._config_home.name}, clear=False
        )
        self._config_environment.start()

    def tearDown(self):
        self._config_environment.stop()
        self._config_home.cleanup()

    def test_registry_exposes_orfs_and_native_stages(self):
        backend = get_backend("orfs")
        self.assertEqual(backend.name, "orfs")
        self.assertEqual(backend.stages(), ORFS_STAGES)

    def test_revision_detection_accepts_flow_subdirectory(self):
        with tempfile.TemporaryDirectory(prefix="wolf-orfs-revision-") as temporary:
            repository = Path(temporary)
            subprocess.run(["git", "init", "--quiet"], cwd=repository, check=True)
            subprocess.run(
                ["git", "config", "user.email", "wolf-tests@example.invalid"],
                cwd=repository, check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "WOLF Tests"], cwd=repository, check=True
            )
            flow = repository / "flow"
            flow.mkdir()
            flow.joinpath("Makefile").write_text("", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repository, check=True)
            subprocess.run(
                ["git", "commit", "--quiet", "-m", "fixture"], cwd=repository, check=True
            )
            expected = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repository, text=True,
                stdout=subprocess.PIPE, check=True,
            ).stdout.strip()
            self.assertEqual(_git_revision(flow), expected)

    def test_missing_orfs_root_is_reported_clearly(self):
        with tempfile.TemporaryDirectory(prefix="wolf-empty-packages-") as temporary, mock.patch.dict(
            os.environ, {"ORFS_ROOT": "", "WOLF_HOME": temporary}, clear=False
        ):
            checks = {item.name: item for item in get_backend("orfs").validate({})}
        self.assertFalse(checks["ORFS_ROOT"].available)
        self.assertEqual(checks["ORFS_ROOT"].detail, "not configured or installed")

    def test_installed_flow_package_supplies_orfs_root(self):
        manifest = PackageRegistry().get("flow/orfs")
        with tempfile.TemporaryDirectory(prefix="wolf-installed-orfs-") as temporary:
            content = Path(temporary) / "source"
            flow = content / "flow"
            (flow / "util").mkdir(parents=True)
            (flow / "Makefile").write_text("", encoding="utf-8")
            (flow / "util" / "docker_shell").write_text("", encoding="utf-8")
            installed = InstalledPackage(
                manifest=manifest,
                installation_path=Path(temporary),
                content_path=content,
                installed_at="test",
                source_revision=manifest.revision,
            )
            with mock.patch("wolf.backend.orfs.PackageStore.read", return_value=installed):
                metadata = get_backend("orfs").metadata({})
                execution = get_backend("orfs").execution_environment({})
        self.assertEqual(metadata.root, flow)
        self.assertEqual(metadata.root_source, "installed flow/orfs package")
        self.assertEqual(execution["ORFS_ROOT"], str(flow))

    def test_explicit_orfs_root_overrides_installed_package(self):
        with tempfile.TemporaryDirectory(prefix="wolf-explicit-orfs-") as temporary, mock.patch(
            "wolf.backend.orfs.PackageStore.read"
        ) as read:
            metadata = get_backend("orfs").metadata({"ORFS_ROOT": temporary})
        self.assertEqual(metadata.root, Path(temporary))
        self.assertEqual(metadata.root_source, "explicit/environment ORFS_ROOT")
        read.assert_not_called()

    def test_generic_run_injects_installed_orfs_root_into_backend_subprocess(self):
        manifest = PackageRegistry().get("flow/orfs")
        with tempfile.TemporaryDirectory(prefix="wolf-run-installed-orfs-") as temporary:
            root = Path(temporary)
            content = root / "source"
            flow = content / "flow"
            flow.mkdir(parents=True)
            installed = InstalledPackage(
                manifest=manifest,
                installation_path=root,
                content_path=content,
                installed_at="test",
                source_revision=manifest.revision,
            )
            context = ResolvedContext(
                state_root=root,
                environment_name="test",
                environment_directory=root / "env",
                workspace_root=root / "work",
                design_name="ibex",
                process="asap7",
                backend="orfs",
                run_tag="ibex",
                run_directory=root / "work" / "ibex" / "ibex.asap7" / "ibex",
                values={"WORKSPACE_DIR": str(root / "work")},
            )
            args = mock.Mock(
                plan=False, yes=False, from_stage=None, to_stage=None, passthrough=[]
            )
            with mock.patch("wolf.backend.orfs.PackageStore.read", return_value=installed), mock.patch(
                "wolf.commands.run._context", return_value=context
            ), mock.patch("wolf.commands.run.run_legacy", return_value=0) as legacy:
                self.assertEqual(run_command.command_run(args), 0)
        execution_environment = legacy.call_args.args[1]
        self.assertEqual(execution_environment["ORFS_ROOT"], str(flow))

    def test_generic_run_passes_declared_env_vars_through_untouched(self):
        manifest = PackageRegistry().get("flow/orfs")
        with tempfile.TemporaryDirectory(prefix="wolf-run-env-passthrough-") as temporary:
            root = Path(temporary)
            content = root / "source"
            flow = content / "flow"
            flow.mkdir(parents=True)
            installed = InstalledPackage(
                manifest=manifest,
                installation_path=root,
                content_path=content,
                installed_at="test",
                source_revision=manifest.revision,
            )
            context = ResolvedContext(
                state_root=root,
                environment_name="test",
                environment_directory=root / "env",
                workspace_root=root / "work",
                design_name="ibex",
                process="asap7",
                backend="orfs",
                run_tag="ibex",
                run_directory=root / "work" / "ibex" / "ibex.asap7" / "ibex",
                values={"WORKSPACE_DIR": str(root / "work")},
                env_vars={"GENUS_NUM_CPUS": "64"},
            )
            args = mock.Mock(
                plan=False, yes=False, from_stage=None, to_stage=None, passthrough=[]
            )
            with mock.patch("wolf.backend.orfs.PackageStore.read", return_value=installed), mock.patch(
                "wolf.commands.run._context", return_value=context
            ), mock.patch("wolf.commands.run.run_legacy", return_value=0) as legacy:
                self.assertEqual(run_command.command_run(args), 0)
        execution_environment = legacy.call_args.args[1]
        self.assertEqual(execution_environment["GENUS_NUM_CPUS"], "64")

    def test_invalid_orfs_root_is_reported_clearly(self):
        checks = {
            item.name: item
            for item in get_backend("orfs").validate({"ORFS_ROOT": "/missing/orfs"})
        }
        self.assertFalse(checks["ORFS_ROOT"].available)
        self.assertIn("not a directory", checks["ORFS_ROOT"].detail)

    def test_validation_does_not_require_host_openroad_tools(self):
        with tempfile.TemporaryDirectory(prefix="wolf-orfs-python-") as temporary:
            root = Path(temporary)
            (root / "Makefile").write_text("", encoding="utf-8")
            (root / "util").mkdir()
            (root / "util" / "docker_shell").write_text("", encoding="utf-8")
            with mock.patch(
                "wolf.backend.orfs.shutil.which",
                side_effect=lambda name: "/mock/docker" if name == "docker" else None,
            ), mock.patch(
                "wolf.backend.orfs.subprocess.run",
                return_value=subprocess.CompletedProcess(["docker", "info"], 0, "", ""),
            ):
                checks = {
                    item.name: item
                    for item in get_backend("orfs").validate({"ORFS_ROOT": str(root)})
                }
        self.assertTrue(checks["selected container runtime"].available)
        self.assertNotIn("yosys", {name.lower() for name in checks})
        self.assertNotIn("openroad", {name.lower() for name in checks})

    def test_validation_prefers_usable_podman_and_reports_docker_rejection(self):
        with mock.patch(
            "wolf.backend.orfs._runtime_diagnostic",
            side_effect=lambda name: RuntimeDiagnostic(
                name,
                name == "podman",
                "usable (/mock/podman)" if name == "podman" else "binary absent",
            ),
        ):
            checks = {item.name: item for item in get_backend("orfs").validate({})}
        self.assertTrue(checks["selected container runtime"].available)
        self.assertIn("podman", checks["selected container runtime"].detail)
        self.assertFalse(checks["docker runtime"].available)
        self.assertIn("binary absent", checks["docker runtime"].detail)

    def test_extract_metrics_accepts_optional_golden_reports(self):
        with tempfile.TemporaryDirectory(prefix="wolf-orfs-metrics-") as temporary:
            reports = Path(temporary) / "reports"
            reports.mkdir()
            (reports / "metadata.json").write_text(
                '{"finish": {"setup": {"ws": 13.31}, "max_slew_violation_count": 64}, "detailedroute": {"drc": {"errors": 0}}}'
            )
            (reports / "6_finish.rpt").write_text(
                "finish setup_violation_count setup violation count 0\n"
                "finish hold_violation_count hold violation count 0\n"
            )
            self.assertEqual(get_backend("orfs").extract_metrics(Path(temporary)), {
                "timing.worst_slack_ps": 13.31,
                "physical.drc_violations": 0,
                "timing.setup_violations": 0,
                "timing.hold_violations": 0,
                "electrical.max_slew_violations": 64,
            })

    def test_extract_metrics_accepts_real_finish_report_syntax(self):
        with tempfile.TemporaryDirectory(prefix="wolf-orfs-real-metrics-") as temporary:
            reports = Path(temporary) / "reports"
            reports.mkdir()
            (reports / "6_finish.rpt").write_text(
                "worst slack max 13.31\nmax slew violation count 64\n"
                "max fanout violation count 0\nmax cap violation count 0\n"
                "setup violation count 0\nhold violation count 0\n",
                encoding="utf-8",
            )
            (reports / "5_route_drc.rpt").write_text("", encoding="utf-8")
            metrics = get_backend("orfs").extract_metrics(Path(temporary))
            self.assertEqual(metrics["timing.worst_slack_ps"], 13.31)
            self.assertEqual(metrics["timing.setup_violations"], 0)
            self.assertEqual(metrics["timing.hold_violations"], 0)
            self.assertEqual(metrics["electrical.max_slew_violations"], 64)
            self.assertEqual(metrics["electrical.max_fanout_violations"], 0)
            self.assertEqual(metrics["electrical.max_cap_violations"], 0)
            self.assertEqual(metrics["physical.drc_violations"], 0)


class OrfsShellBackendTests(unittest.TestCase):
    def setUp(self):
        self._temporary_directory = tempfile.TemporaryDirectory(prefix="wolf-orfs-shell-")
        self.root = Path(self._temporary_directory.name)
        self.flow_root = self.root / "flow"
        self.flow_root.mkdir()
        (self.flow_root / "Makefile").write_text("", encoding="utf-8")
        config_dir = self.flow_root / "designs" / "asap7" / "ibex"
        config_dir.mkdir(parents=True)
        self.config = config_dir / "config.mk"
        self.config.write_text("DESIGN_NAME := ibex\n", encoding="utf-8")
        self.sdc = config_dir / "constraint.sdc"
        self.sdc.write_text("create_clock -period 1.050\n", encoding="utf-8")
        util_dir = self.flow_root / "util"
        util_dir.mkdir()
        self.call_log = self.root / "docker-shell-calls"
        self._write_executable(
            util_dir / "docker_shell",
            """#!/bin/sh
printf '%s\\n' "$@" >> "$ORFS_CALL_LOG"
if [ "${ORFS_FAIL_TARGET:-}" = "${!#}" ]; then
    exit 27
fi
""".replace("${!#}", "$(eval \"printf %s \\\"\\${$#}\\\"\")"),
        )
        self.stub_bin = self.root / "bin"
        self.stub_bin.mkdir()
        self.python_fallback_log = self.root / "python3-fallback.log"
        self._write_executable(
            self.stub_bin / "python3",
            f"#!/bin/sh\nprintf '%s\\n' called > \"$ORFS_PYTHON_FALLBACK_LOG\"\n"
            f"PYTHONPATH={SOURCE_ROOT} exec {sys.executable} \"$@\"\n",
        )
        self._write_executable(
            self.stub_bin / "docker",
            """#!/bin/sh
printf '%s\\n' "$@" >> "$ORFS_CALL_LOG"
if [ "$1" = info ] && [ -n "${ORFS_DOCKER_INFO_ERROR:-}" ]; then
    printf '%s\\n' "$ORFS_DOCKER_INFO_ERROR" >&2
    exit 1
fi
last=""
for argument in "$@"; do last="$argument"; done
if [ "${ORFS_FAIL_TARGET:-}" = "$last" ]; then exit 27; fi
exit 0
""",
        )
        self._write_executable(
            self.stub_bin / "podman",
            """#!/bin/sh
printf '%s\\n' "$@" >> "$ORFS_CALL_LOG"
if [ "$1" = info ] && [ -n "${ORFS_PODMAN_INFO_ERROR:-}" ]; then
    printf '%s\\n' "$ORFS_PODMAN_INFO_ERROR" >&2
    exit 1
fi
last=""
for argument in "$@"; do last="$argument"; done
if [ "${ORFS_FAIL_TARGET:-}" = "$last" ]; then exit 27; fi
exit 0
""",
        )
        self.runtime_missing_bin = self.root / "no-runtime-bin"
        self.runtime_missing_bin.mkdir()
        for command in ("sed", "tr", "id", "uname"):
            source = shutil.which(command)
            if source:
                (self.runtime_missing_bin / command).symlink_to(source)

    def tearDown(self):
        self._temporary_directory.cleanup()

    @staticmethod
    def _write_executable(path, content):
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def shell(self, body, *, extra_env=None):
        environment = os.environ.copy()
        environment.update(
            {
                "PATH": str(self.stub_bin) + os.pathsep + environment.get("PATH", ""),
                "ORFS_ROOT": str(self.flow_root),
                "ORFS_DESIGN_CONFIG": "designs/asap7/ibex/config.mk",
                "ORFS_SDC_FILE": "designs/asap7/ibex/constraint.sdc",
                "ORFS_FLOW_VARIANT": "wolf-test",
                "ORFS_CALL_LOG": str(self.call_log),
                "ORFS_CONTAINER_RUNTIME": "docker",
                "WOLF_HOME": str(self.root / "wolf-home"),
                "WOLF_BIN": str(REPO_ROOT / "src" / "wolf" / "_data" / "bin"),
                "SCRIPTS_DIR": str(self.root / "snapshot"),
            }
        )
        if extra_env:
            environment.update(extra_env)
        return subprocess.run(
            [BASH, "--noprofile", "--norc", "-c", textwrap.dedent(body)],
            cwd=self.root,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def prepare_script(self):
        return """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            mkdir -p "$SCRIPTS_DIR"
            _wolf_backend_plan
            _wolf_backend_associate_run
            _wolf_backend_prepare
        """

    def test_missing_root_fails_before_execution(self):
        result = self.shell(
            """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            """,
            extra_env={"ORFS_ROOT": ""},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ORFS_ROOT", result.stdout + result.stderr)

    def test_invalid_checkout_fails_clearly(self):
        invalid = self.root / "not-orfs"
        invalid.mkdir()
        result = self.shell(
            """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            """,
            extra_env={"ORFS_ROOT": str(invalid)},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing Makefile", result.stdout + result.stderr)

    def test_missing_container_runtime_fails_clearly(self):
        result = self.shell(
            """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            """,
            extra_env={
                "PATH": str(self.runtime_missing_bin),
                "ORFS_CONTAINER_RUNTIME": "docker",
            },
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("binary absent", result.stdout + result.stderr)

    def test_podman_is_preferred_when_usable(self):
        result = self.shell(self.prepare_script(), extra_env={"ORFS_CONTAINER_RUNTIME": ""})
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        prepared = (self.root / "snapshot" / "orfs.command").read_text(encoding="utf-8")
        self.assertIn("Container runtime: podman", prepared)

    def test_docker_is_used_when_podman_is_unusable(self):
        result = self.shell(
            self.prepare_script(),
            extra_env={
                "ORFS_CONTAINER_RUNTIME": "",
                "ORFS_PODMAN_INFO_ERROR": "socket unavailable",
            },
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        prepared = (self.root / "snapshot" / "orfs.command").read_text(encoding="utf-8")
        self.assertIn("Container runtime: docker", prepared)

    def test_permission_denied_runtime_error_is_clear(self):
        result = self.shell(
            """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            """,
            extra_env={
                "ORFS_CONTAINER_RUNTIME": "docker",
                "ORFS_DOCKER_INFO_ERROR": "permission denied while trying to connect to the docker API",
            },
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("permission denied", result.stdout + result.stderr)

    def test_missing_flow_variant_fails_before_execution(self):
        result = self.shell(
            """
            source "$WOLF_BIN/utils"
            source "$WOLF_BIN/backend.sh"
            source "$WOLF_BIN/container_executor.sh"
            _wolf_load_backend orfs
            _wolf_backend_validate
            """,
            extra_env={"ORFS_FLOW_VARIANT": ""},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ORFS_FLOW_VARIANT", result.stdout + result.stderr)

    def test_stage_list_and_full_command_construction(self):
        result = self.shell(
            self.prepare_script()
            + """
            _wolf_backend_stages
            printf 'stages:%s\\n' "${WOLF_BACKEND_STAGES[*]}"
            for stage in "${WOLF_BACKEND_STAGES[@]}"; do
                _wolf_backend_run_stage "$stage"
            done
            """
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("stages:synth floorplan place cts route finish", result.stdout)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        targets = [value for value in calls if value in ORFS_STAGES]
        self.assertEqual(targets, list(ORFS_STAGES))
        self.assertIn("DESIGN_CONFIG=/OpenROAD-flow-scripts/flow/designs/asap7/ibex/config.mk", calls)
        self.assertIn("SDC_FILE=/OpenROAD-flow-scripts/flow/designs/asap7/ibex/constraint.sdc", calls)
        self.assertIn("FLOW_VARIANT=wolf-test", calls)

    def test_passthrough_make_variables_preserve_empty_and_spaced_values(self):
        result = self.shell(
            self.prepare_script()
            + """
            _wolf_backend_run_stage synth SWAP_ARITH_OPERATORS= 'EXTRA_SETTING=value with spaces'
            """
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("SWAP_ARITH_OPERATORS=", calls)
        self.assertIn("EXTRA_SETTING=value with spaces", calls)

    def test_podman_executor_uses_explicit_image_and_work_mount(self):
        result = self.shell(
            self.prepare_script() + "\n_wolf_backend_run_stage synth\n",
            extra_env={
                "ORFS_CONTAINER_RUNTIME": "podman",
                "ORFS_CONTAINER_IMAGE": "example/orfs@sha256:test",
            },
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("run", calls)
        self.assertIn(f"{self.flow_root}:/OpenROAD-flow-scripts/flow:Z", calls)
        self.assertIn("/OpenROAD-flow-scripts/flow", calls)
        self.assertIn("FLOW_HOME=/OpenROAD-flow-scripts/flow", calls)
        self.assertIn("example/orfs@sha256:test", calls)
        self.assertIn("DESIGN_CONFIG=/OpenROAD-flow-scripts/flow/designs/asap7/ibex/config.mk", calls)

    def test_native_generated_inputs_use_explicit_read_only_mounts(self):
        generated = self.root / "generated"
        generated.mkdir()
        config = generated / "config.mk"
        sdc = generated / "constraints.sdc"
        config.write_text("DESIGN_NAME := ibex_core\n", encoding="utf-8")
        sdc.write_text("create_clock -period 1050 clk_i\n", encoding="utf-8")
        result = self.shell(
            self.prepare_script() + "\n_wolf_backend_run_stage synth\n",
            extra_env={
                "ORFS_DESIGN_CONFIG": str(config),
                "ORFS_SDC_FILE": str(sdc),
                "WOLF_CONTAINER_MOUNTS": f"{generated}|/wolf/generated",
            },
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("DESIGN_CONFIG=/wolf/generated/config.mk", calls)
        self.assertIn("SDC_FILE=/wolf/generated/constraints.sdc", calls)
        self.assertIn(f"{generated}:/wolf/generated:ro,Z", calls)

    def test_native_orfs_outputs_are_placed_in_the_wolf_run(self):
        (self.root / "wolf-run").mkdir()
        result = self.shell(
            self.prepare_script() + "\n_wolf_backend_run_stage synth\n",
            extra_env={
                "ORFS_NATIVE_WORKSPACE": "1",
                "RUNDIR": str(self.root / "wolf-run"),
            },
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("WORK_HOME=/wolf/run", calls)
        self.assertIn(f"{self.root / 'wolf-run'}:/wolf/run:Z", calls)

    def test_headless_execution_sets_supported_qt_environment(self):
        result = self.shell(self.prepare_script() + "\n_wolf_backend_run_stage finish\n")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("DISPLAY=", calls)
        self.assertIn("QT_QPA_PLATFORM=offscreen", calls)

    def test_non_gui_failure_still_propagates(self):
        result = self.shell(
            self.prepare_script() + "\n_wolf_backend_run_stage finish\n",
            extra_env={"ORFS_FAIL_TARGET": "finish"},
        )
        self.assertEqual(result.returncode, 27, msg=result.stderr)

    def test_legacy_runner_dispatches_orfs_through_generic_orchestration(self):
        result = self.shell(
            """
            mkdir -p "$WOLF_ENV_DIR"
            bash "$WOLF_BIN/wolf.run" \
                --backend orfs \
                --design ibex \
                --process asap7 \
                --runtag wolf-orfs-test \
                --yes \
                -from synth \
                -to floorplan
            """,
            extra_env={"WOLF_ENV_DIR": str(self.root / "wolf-home" / "envs" / "orfs")},
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        targets = [value for value in calls if value in ORFS_STAGES]
        self.assertEqual(targets, ["synth", "floorplan"])

    def test_direct_runner_retains_python3_provenance_fallback(self):
        manifest = self.root / "resolved.yaml"
        manifest.write_text(
            "schema: wolf.resolved-run/v1\n"
            "environment: direct\n"
            "workspace:\n"
            f"  root: {self.root / 'workspace'}\n"
            "execution: {}\n",
            encoding="utf-8",
        )
        environment_directory = self.root / "wolf-home" / "envs" / "direct"
        result = self.shell(
            """
            mkdir -p "$WOLF_ENV_DIR"
            unset WOLF_PYTHON_EXECUTABLE
            bash "$WOLF_BIN/wolf.run" --backend orfs --design ibex --process asap7 \
                --runtag direct-fallback --yes -from synth -to synth
            """,
            extra_env={
                "WOLF_ENV_DIR": str(environment_directory),
                "WOLF_RESOLVED_MANIFEST": str(manifest),
                "WOLF_EXECUTOR": "container",
                "WOLF_EXECUTOR_RUNTIME": "docker",
                "WOLF_EXECUTOR_CONTAINER_IMAGE": "example/orfs@sha256:fixed",
                "WOLF_WORKSPACE_DIR": str(self.root / "workspace"),
                "ORFS_PYTHON_FALLBACK_LOG": str(self.python_fallback_log),
            },
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(self.python_fallback_log.is_file())
        self.assertTrue(
            (
                self.root / "workspace" / "ibex" / "ibex.asap7" / "direct-fallback"
                / "wolf.resolved.yaml"
            ).is_file(),
            msg=f"stdout={result.stdout}\nstderr={result.stderr}",
        )

    def test_generic_range_stops_after_orfs_failure(self):
        result = self.shell(
            self.prepare_script()
            + """
            _wolf_run_backend_stages place route ''
            """,
            extra_env={"ORFS_FAIL_TARGET": "cts"},
        )
        self.assertEqual(result.returncode, 27, msg=result.stderr)
        calls = self.call_log.read_text(encoding="utf-8").splitlines()
        targets = [value for value in calls if value in ORFS_STAGES]
        self.assertEqual(targets, ["place", "cts"])


if __name__ == "__main__":
    unittest.main()
