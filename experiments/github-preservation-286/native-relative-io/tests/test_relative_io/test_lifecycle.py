"""Supporting regressions for closed handles and lifecycle reporting; no native IO."""

from contextlib import ExitStack
import unittest
from unittest.mock import MagicMock, patch

from relative_io.native import OwnedHandle
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import CASES


class ClosedHandleTest(unittest.TestCase):
    def test_closed_source_refuses_before_native_access(self):
        handle = OwnedHandle(None, 1)
        handle.closed = True
        for method, arguments in (
            (handle.read_all, ()),
            (handle.write_all, (b"fixture",)),
            (handle.move_without_replace, (OwnedHandle(None, 2), "fixture-moved.txt")),
            (handle.replace_by_name, (OwnedHandle(None, 2), "fixture-occupied.txt")),
        ):
            with self.subTest(method=method.__name__):
                with self.assertRaisesRegex(ValueError, "handle_closed"):
                    method(*arguments)

    def test_closed_destination_refuses_before_native_access(self):
        source, destination = OwnedHandle(None, 1), OwnedHandle(None, 2)
        destination.closed = True
        for method in (source.move_without_replace, source.replace_by_name):
            with self.subTest(method=method.__name__):
                with self.assertRaisesRegex(ValueError, "handle_closed"):
                    method(destination, "fixture-moved.txt")


class LifecycleReportTest(unittest.TestCase):
    def test_setup_failure_preserves_a_complete_safe_report(self):
        protocol = RelativeIoProtocol(None)
        with patch(
            "relative_io.runner.tempfile.mkdtemp", side_effect=OSError("detail")
        ):
            report = protocol.run()
        self.assertEqual(report.status, "failed")
        self.assertEqual(report.lifecycle_error_type, "OSError")
        self.assertTrue(all(o.outcome == "not_reached" for o in report.observations))
        self.assertNotIn("detail", report.to_json())

    def test_teardown_failure_preserves_collected_observations(self):
        protocol = RelativeIoProtocol(None)
        protocol.stack = MagicMock()
        protocol.stack.__exit__.side_effect = OSError("private detail")
        with ExitStack() as patches:
            patches.enter_context(
                patch("relative_io.runner.tempfile.mkdtemp", return_value="fixture")
            )
            for case in CASES:
                patches.enter_context(
                    patch.object(protocol, case, return_value=(True, {}))
                )
            report = protocol.run()
        self.assertEqual(report.status, "failed")
        self.assertTrue(all(o.outcome == "passed" for o in report.observations))
        self.assertEqual(report.lifecycle_error_type, "OSError")
        self.assertNotIn("private detail", report.to_json())
