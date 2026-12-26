"""Run discovered tests and require each registered Cloud PC suite to participate."""

from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# Keep this independent of the files currently present in the checkout.
REQUIRED_MODULES = frozenset({
    "tests.test_ack_ordering",
    "tests.test_acknowledgements",
    "tests.test_component_assessment",
    "tests.test_config",
    "tests.test_deployment_wrapper",
    "tests.test_graph_client",
    "tests.test_notification_safety",
    "tests.test_notifications",
    "tests.test_release_attestation",
    "tests.test_rules",
    "tests.test_table_acknowledgements",
    "tests.test_validation_runner",
})


class ValidationResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.modules_run = set()

    def startTest(self, test):
        super().startTest(test)
        self.modules_run.add(type(test).__module__)

    def wasSuccessful(self):
        return (super().wasSuccessful() and REQUIRED_MODULES <= self.modules_run
                and not self.skipped and not self.expectedFailures)


def main():
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py", top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(resultclass=ValidationResult).run(suite)
    missing = sorted(REQUIRED_MODULES - result.modules_run)
    if missing:
        print("Missing Cloud PC test coverage from " + ", ".join(missing), file=sys.stderr)
    if result.skipped or result.expectedFailures:
        print(f"Incomplete Cloud PC validation, {len(result.skipped)} skipped and "
              f"{len(result.expectedFailures)} expected failures.", file=sys.stderr)
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
