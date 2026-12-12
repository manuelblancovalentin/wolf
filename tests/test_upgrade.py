import json
import unittest
from unittest import mock
import urllib.error

from wolf import __version__
from wolf.upgrade import (
    UpgradeError, UpgradeReport, _default_fetch_pypi_releases, check_latest, install_commands,
    parse_version,
)


def _releases(*versions, yanked=()):
    """What PyPI's JSON API returns: one file per version."""
    return {"releases": {
        version: [{"filename": f"wolf_eda-{version}.whl", "yanked": version in yanked}]
        for version in versions
    }}


class VersionParsingTests(unittest.TestCase):
    def test_the_published_forms_parse(self):
        self.assertEqual(parse_version("0.2.0"), (0, 2, 0, 3, 0))
        self.assertEqual(parse_version("0.2.0a1"), (0, 2, 0, 0, 1))
        self.assertEqual(parse_version("0.2.0b2"), (0, 2, 0, 1, 2))
        self.assertEqual(parse_version("0.2.0rc3"), (0, 2, 0, 2, 3))

    def test_other_forms_are_not_versions_wolf_offers(self):
        for value in ("0.2.0.dev1", "0.2", "v0.2.0", "0.2.0.post1", "unknown", ""):
            self.assertIsNone(parse_version(value), value)

    def test_versions_order_numerically_and_by_phase(self):
        ordered = ["0.9.0", "0.10.0a1", "0.10.0a2", "0.10.0b1", "0.10.0rc1", "0.10.0", "0.10.1"]
        keys = [parse_version(value) for value in ordered]
        self.assertEqual(keys, sorted(keys))


class CheckLatestTests(unittest.TestCase):
    def test_a_newer_final_release_is_reported(self):
        report = check_latest(fetch_pypi_releases=lambda: _releases("0.2.0", "99.0.0"), installed="0.2.0")
        self.assertEqual(report, UpgradeReport("0.2.0", "99.0.0", True))

    def test_the_same_version_is_not_newer(self):
        report = check_latest(fetch_pypi_releases=lambda: _releases(__version__), installed=__version__)
        self.assertFalse(report.is_newer)

    def test_a_final_install_is_not_offered_a_pre_release(self):
        report = check_latest(
            fetch_pypi_releases=lambda: _releases("1.0.0", "1.1.0a1", "1.1.0rc1"), installed="1.0.0",
        )
        self.assertEqual((report.latest, report.is_newer), ("1.0.0", False))

    def test_a_pre_release_install_is_offered_newer_pre_releases_and_finals(self):
        data = _releases("0.2.0a1", "0.2.0a2", "0.2.0b1")
        self.assertEqual(
            check_latest(fetch_pypi_releases=lambda: data, installed="0.2.0a1").latest, "0.2.0b1",
        )
        data = _releases("0.2.0a1", "0.2.0")
        report = check_latest(fetch_pypi_releases=lambda: data, installed="0.2.0a1")
        self.assertEqual((report.latest, report.is_newer), ("0.2.0", True))

    def test_yanked_and_unparsable_versions_are_ignored(self):
        data = _releases("0.3.0", "0.2.0", "0.4.0.dev1", yanked=("0.3.0",))
        report = check_latest(fetch_pypi_releases=lambda: data, installed="0.1.0")
        self.assertEqual(report.latest, "0.2.0")

    def test_no_usable_release_raises(self):
        for data in ({"releases": {}}, _releases("0.1.0", yanked=("0.1.0",)), {}):
            with self.assertRaises(UpgradeError):
                check_latest(fetch_pypi_releases=lambda data=data: data, installed="0.1.0")

    def test_a_fetch_failure_propagates_as_upgrade_error(self):
        def fail():
            raise UpgradeError("cannot reach PyPI: boom")

        with self.assertRaises(UpgradeError):
            check_latest(fetch_pypi_releases=fail)

    def test_the_commands_pin_the_exact_version(self):
        pipx, pip = install_commands("0.2.0a2")
        self.assertEqual(pipx, 'pipx install --force "wolf-eda==0.2.0a2"')
        self.assertEqual(pip, 'python3 -m pip install "wolf-eda==0.2.0a2"')


class DefaultFetchTests(unittest.TestCase):
    def test_a_url_error_is_wrapped_as_upgrade_error(self):
        with mock.patch("wolf.upgrade.urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            with self.assertRaises(UpgradeError):
                _default_fetch_pypi_releases("https://example.invalid/x")

    def test_invalid_json_is_wrapped_as_upgrade_error(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"not json"
        with mock.patch("wolf.upgrade.urllib.request.urlopen", return_value=response):
            with self.assertRaises(UpgradeError):
                _default_fetch_pypi_releases("https://example.invalid/x")

    def test_a_non_object_response_is_rejected(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps([1]).encode()
        with mock.patch("wolf.upgrade.urllib.request.urlopen", return_value=response):
            with self.assertRaises(UpgradeError):
                _default_fetch_pypi_releases("https://example.invalid/x")

    def test_a_good_response_is_returned(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(_releases("1.0.0")).encode()
        with mock.patch("wolf.upgrade.urllib.request.urlopen", return_value=response):
            self.assertIn("1.0.0", _default_fetch_pypi_releases("https://example.invalid/x")["releases"])


if __name__ == "__main__":
    unittest.main()
