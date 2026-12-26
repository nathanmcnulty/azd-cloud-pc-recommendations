"""Exercise the validation entry point in disposable test packages."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests import run_validation


PASSING = """import unittest
class Example(unittest.TestCase):
    def test_example(self):
        pass
"""


class ValidationRunnerTests(unittest.TestCase):
    def run_fixture(self, overrides, *, through_validator=False):
        with tempfile.TemporaryDirectory() as directory:
            tests = Path(directory) / "tests"
            tests.mkdir()
            (tests / "__init__.py").touch()
            shutil.copyfile(run_validation.__file__, tests / "run_validation.py")
            modules = {name: PASSING for name in run_validation.REQUIRED_MODULES}
            modules.update(overrides)
            for name, source in modules.items():
                if source is not None:
                    (tests / (name.split(".")[-1] + ".py")).write_text(source, encoding="utf-8")
            command = [sys.executable, "-B", "-m", "tests.run_validation"]
            if through_validator:
                # Exercise the PowerShell dispatch and exit gate without Azure CLI or infrastructure.
                scripts = Path(directory) / "scripts"
                scripts.mkdir()
                (Path(directory) / "src/cloud-pc-monitor").mkdir(parents=True)
                shutil.copyfile(run_validation.ROOT / "scripts/validate.ps1", scripts / "validate.ps1")
                command = [
                    "pwsh", "-NoProfile", "-NonInteractive", "-Command",
                    "function az { $global:LASTEXITCODE = 0 }; & ./scripts/validate.ps1",
                ]
            return subprocess.run(
                command,
                cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
            )

    def test_omitted_deployment_wrapper_cannot_be_replaced_by_another_passing_suite(self):
        for source in (None, ""):
            with self.subTest(source=source):
                result = self.run_fixture(
                    {"tests.test_deployment_wrapper": source, "tests.test_extra": PASSING},
                    through_validator=True,
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("Missing Cloud PC test coverage from tests.test_deployment_wrapper", result.stdout)

    def test_complete_suite_still_discovers_new_tests(self):
        result = self.run_fixture({"tests.test_extra": PASSING}, through_validator=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f"Ran {len(run_validation.REQUIRED_MODULES) + 1} tests", result.stdout)

    def test_partial_or_failing_runs_are_rejected(self):
        for body in ("self.skipTest('incomplete')", "self.fail()"):
            with self.subTest(body=body):
                result = self.run_fixture({"tests.test_extra": PASSING.replace("pass", body)})
                self.assertEqual(result.returncode, 1, result.stdout)
        expected = PASSING.replace("    def test", "    @unittest.expectedFailure\n    def test")
        result = self.run_fixture({"tests.test_extra": expected.replace("pass", "self.fail()")})
        self.assertEqual(result.returncode, 1, result.stdout)
