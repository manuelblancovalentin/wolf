import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from wolf.cli import main


class PathsCommandTests(unittest.TestCase):
    def test_every_bundled_location_is_listed_and_exists(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            self.assertEqual(main(["paths"]), 0)
        rows = dict(line.split("\t") for line in stream.getvalue().splitlines())
        self.assertEqual(
            set(rows),
            {"runtime", "flow:cadence-genus", "registry", "shell:bash", "shell:zsh", "man", "tldr", "skills"},
        )
        for name, location in rows.items():
            self.assertNotEqual(location, "(not found)", name)
            self.assertTrue(Path(location).exists(), name)

    def test_the_bundled_flow_can_seed_a_project_flow(self):
        stream = io.StringIO()
        with redirect_stdout(stream):
            main(["paths"])
        rows = dict(line.split("\t") for line in stream.getvalue().splitlines())
        self.assertTrue((Path(rows["flow:cadence-genus"]) / "common_steps.tcl").is_file())


if __name__ == "__main__":
    unittest.main()
