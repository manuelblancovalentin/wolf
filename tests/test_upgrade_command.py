import argparse
import unittest
from unittest import mock

from wolf.commands.upgrade import command_upgrade, register
from wolf.upgrade import UpgradeError, UpgradeReport


def _run(report=None, error=None):
    check = mock.patch(
        "wolf.commands.upgrade.check_latest", return_value=report, side_effect=error,
    )
    with check, mock.patch("wolf.commands.upgrade.ui") as ui:
        result = command_upgrade(argparse.Namespace())
    shown = " ".join(str(call.args[0]) for call in ui.method_calls if call.args)
    return result, shown


class UpgradeCommandTests(unittest.TestCase):
    def test_an_up_to_date_install_says_so(self):
        result, shown = _run(UpgradeReport("0.2.0", "0.2.0", False))
        self.assertEqual(result, 0)
        self.assertIn("already the latest", shown)

    def test_a_newer_release_prints_the_commands_and_installs_nothing(self):
        result, shown = _run(UpgradeReport("0.2.0", "0.3.0", True))
        self.assertEqual(result, 0)
        self.assertIn('pipx install --force "wolf-eda==0.3.0"', shown)
        self.assertIn("does not install itself", shown)

    def test_a_failed_check_is_an_error(self):
        result, shown = _run(error=UpgradeError("cannot reach PyPI"))
        self.assertEqual(result, 1)
        self.assertIn("cannot reach PyPI", shown)

    def test_the_older_flags_are_still_accepted(self):
        parser = argparse.ArgumentParser()
        register(parser.add_subparsers())
        for flags in ([], ["--check"], ["-y"], ["--yes", "--check"]):
            args = parser.parse_args(["upgrade", *flags])
            self.assertIs(args.handler, command_upgrade)

    def test_the_command_cannot_install_anything(self):
        import wolf.commands.upgrade as module
        import wolf.upgrade as library

        for source in (module, library):
            self.assertFalse(hasattr(source, "subprocess"), source.__name__)
            self.assertFalse(hasattr(source, "download_and_install"), source.__name__)


if __name__ == "__main__":
    unittest.main()
