import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "/bin/bash"
ZSH = shutil.which("zsh")


class BashIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wolf-shell-")
        self.root = Path(self.temporary.name)
        (self.root / "envs" / "foo").mkdir(parents=True)
        (self.root / "envs" / "bar").mkdir()
        for name in ("foo", "bar"):
            (self.root / "envs" / name / "vars.env").write_text(
                'DESIGN_NAME="ibex"\nPROCESS="asap7"\nBACKEND="orfs"\nWORKSPACE_DIR="work"\n'
            )
        (self.root / "envs" / "withenv").mkdir()
        (self.root / "envs" / "withenv" / "wolf.yaml").write_text(
            "schema: wolf.environment/v1\nname: withenv\nenv:\n"
            "  GENUS_NUM_CPUS: \"64\"\n  WOLF_SHELL_TEST_VAR: passthrough\n"
        )
        self.env = os.environ.copy()
        self.env.update({
            "WOLF_HOME": str(self.root),
            "WOLF_REGISTRY": str(REPO_ROOT / "src" / "wolf" / "_data" / "registry"),
            "PYTHONPATH": str(REPO_ROOT / "src"),
        })

    def tearDown(self):
        self.temporary.cleanup()

    def bash(self, script):
        return subprocess.run([BASH, "--noprofile", "--norc", "-c", script], env=self.env,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def test_activation_is_in_place_and_restores_state(self):
        result = self.bash(
            rf'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.bash"
original_pid=$$; original_pwd=$PWD; original_path=$PATH; original_ps1='custom> '; PS1=$original_ps1; KEEP=value
wolf activate foo || exit $?
[ "$$" = "$original_pid" ] && [ "$PWD" = "$original_pwd" ] && [ "$PATH" = "$original_path" ] && [ "$KEEP" = value ] && [ "$WOLF_ACTIVE_ENV" = foo ] || exit 10
wolf activate bar || exit $?
[ "$WOLF_ACTIVE_ENV" = bar ] && [ "$PS1" = '\[\033[38;5;135m\]«bar»\[\033[0m\] custom> ' ] || exit 11
wolf info >/dev/null || exit $?
cd /; wolf run --plan >/dev/null || exit $?
wolf deactivate
[ -z "${{WOLF_ACTIVE_ENV+x}}" ] && [ "$PS1" = "$original_ps1" ] && [ "$$" = "$original_pid" ] && [ "$KEEP" = value ] || exit 12
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_activation_exports_and_restores_declared_env_vars(self):
        result = self.bash(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.bash"
GENUS_NUM_CPUS=preexisting
wolf activate withenv || exit $?
[ "$GENUS_NUM_CPUS" = 64 ] && [ "$WOLF_SHELL_TEST_VAR" = passthrough ] || exit 10
wolf deactivate
[ "$GENUS_NUM_CPUS" = preexisting ] && [ -z "${{WOLF_SHELL_TEST_VAR+x}}" ] || exit 11
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_invalid_activation_and_inactive_deactivation_are_safe(self):
        result = self.bash(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.bash"
PS1='original> '; wolf activate missing; wolf_result=$?
[ $wolf_result -ne 0 ] && [ -z "${{WOLF_ACTIVE_ENV+x}}" ] && [ "$PS1" = 'original> ' ] || exit 10
wolf deactivate
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_bash_marker_hidden_while_proj_draws_the_wolf_token(self):
        result = self.bash(
            f'''PROMPT_COMMAND="echo sentinel"
source "{REPO_ROOT}/src/wolf/_data/shell/wolf.bash"
wolf activate foo || exit $?
case "$PS1" in *foo*) ;; *) exit 10 ;; esac
PROJ_PROMPT_TOKENS="python wolf"
_wolf_bash_prompt
case "$PS1" in *foo*) exit 11 ;; esac
unset PROJ_PROMPT_TOKENS
_wolf_bash_prompt
case "$PS1" in *foo*) ;; *) exit 12 ;; esac
PROJ_PROMPT_TOKENS="python"
_wolf_bash_prompt
case "$PS1" in *foo*) ;; *) exit 13 ;; esac
case "$PROMPT_COMMAND" in *"echo sentinel"*"_wolf_bash_prompt"*) ;; *) exit 14 ;; esac
eval "$PROMPT_COMMAND" >/dev/null
wolf deactivate
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_bash_completion_preserves_dynamic_candidates(self):
        (self.root / "envs" / "foo space").mkdir()
        result = self.bash(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.bash"
COMP_WORDS=(wolf activate f); COMP_CWORD=2; _wolf_complete
printf '<%s>\n' "${{COMPREPLY[@]}}"
COMP_WORDS=(wolf install f); COMP_CWORD=2; _wolf_complete
printf 'package=<%s>\n' "${{COMPREPLY[@]}}"
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["<foo>", "<foo space>", "package=<flow/orfs>"],
        )


@unittest.skipUnless(ZSH, "zsh is not installed")
class ZshIntegrationTests(BashIntegrationTests):
    def zsh(self, script):
        return subprocess.run([ZSH, "-f", "-c", script], env=self.env,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def test_activation_marks_theme_managed_prompt_and_restores_it(self):
        result = self.zsh(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.zsh"
original_pid=$$; original_pwd=$PWD; original_path=$PATH; original_ps1='theme> '; PROMPT=$original_ps1; KEEP=value
wolf activate foo || exit $?
# Simulate a theme rebuilding the prompt before zsh's precmd hooks run.
PROMPT=$original_ps1; _wolf_zsh_prompt
[[ "$$" = "$original_pid" && "$PWD" = "$original_pwd" && "$PATH" = "$original_path" && "$KEEP" = value && "$WOLF_ACTIVE_ENV" = foo && "$PROMPT" == *foo* ]] || exit 10
wolf activate bar || exit $?
PROMPT=$original_ps1; _wolf_zsh_prompt
[[ "$WOLF_ACTIVE_ENV" = bar && "$PROMPT" == *bar* && "$PROMPT" != *foo* ]] || exit 11
wolf info >/dev/null || exit $?
cd /; wolf run --plan >/dev/null || exit $?
wolf deactivate
[[ -z "${{WOLF_ACTIVE_ENV+x}}" && "$PROMPT" = "$original_ps1" && "$$" = "$original_pid" && "$KEEP" = value ]] || exit 12
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_zsh_marker_hidden_while_proj_draws_the_wolf_token(self):
        result = self.zsh(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.zsh"
wolf activate foo || exit $?
case "$PROMPT" in *foo*) ;; *) exit 10 ;; esac
PROJ_PROMPT_TOKENS="python wolf"
_wolf_zsh_prompt
case "$PROMPT" in *foo*) exit 11 ;; esac
unset PROJ_PROMPT_TOKENS
_wolf_zsh_prompt
case "$PROMPT" in *foo*) ;; *) exit 12 ;; esac
PROJ_PROMPT_TOKENS="python"
_wolf_zsh_prompt
case "$PROMPT" in *foo*) ;; *) exit 13 ;; esac
wolf deactivate
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_zsh_activation_exports_and_restores_declared_env_vars(self):
        result = self.zsh(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.zsh"
GENUS_NUM_CPUS=preexisting
wolf activate withenv || exit $?
[[ "$GENUS_NUM_CPUS" = 64 && "$WOLF_SHELL_TEST_VAR" = passthrough ]] || exit 10
wolf deactivate
[[ "$GENUS_NUM_CPUS" = preexisting && -z "${{WOLF_SHELL_TEST_VAR+x}}" ]] || exit 11
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_zsh_completion_preserves_dynamic_candidates(self):
        (self.root / "envs" / "foo space").mkdir()
        result = self.zsh(
            f'''source "{REPO_ROOT}/src/wolf/_data/shell/wolf.zsh"
typeset -a reply
_wolf_zsh_completion_candidates activate f
printf '<%s>\n' "${{reply[@]}}"
_wolf_zsh_completion_candidates install f
printf 'package=<%s>\n' "${{reply[@]}}"
'''
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["<foo>", "<foo space>", "package=<flow/orfs>"],
        )
