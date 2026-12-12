import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from wolf.cli import main
from wolf.shell import integration_path


class ShellInitTests(unittest.TestCase):
    def _run(self, *arguments):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = main(list(arguments))
        return code, stream.getvalue()

    def test_it_prints_exactly_the_bundled_integration_and_nothing_else(self):
        for shell in ("bash", "zsh"):
            code, output = self._run("shell-init", shell)
            self.assertEqual(code, 0)
            self.assertEqual(output, integration_path(shell).read_text(encoding="utf-8"))

    def test_without_a_shell_it_uses_the_detected_one(self):
        with mock.patch("wolf.commands.shell_init.detect_shell", return_value="zsh"):
            _, output = self._run("shell-init")
        self.assertEqual(output, integration_path("zsh").read_text(encoding="utf-8"))

    def test_an_unknown_shell_is_rejected(self):
        with self.assertRaises(SystemExit):
            self._run("shell-init", "fish")

    def test_the_output_is_valid_shell_code(self):
        import subprocess
        for shell in ("bash",):
            _, output = self._run("shell-init", shell)
            result = subprocess.run([shell, "-n"], input=output, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
