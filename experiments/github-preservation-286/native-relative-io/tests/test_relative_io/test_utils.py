"""Supporting: pure name admission and NTSTATUS normalisation."""

import pickle
import unittest

from relative_io.errors import FixtureNameRefused, NativeStatusError
from relative_io.fixture_steps import step_code
from relative_io.settings import FIXTURE_NAMES
from relative_io.utils import admit_component, format_status, nt_status, nt_success


class AdmitComponentTest(unittest.TestCase):
    def test_admits_every_fixed_fixture_name(self):
        for name in FIXTURE_NAMES:
            with self.subTest(name=name):
                self.assertEqual(admit_component(name), name)

    def test_refuses_unlisted_relative_or_multi_component_names(self):
        for name in (
            "",
            ".",
            "..",
            "source\\fixture-move.txt",
            "source/fixture-move.txt",
            "C:fixture-move.txt",
            "fixture-move.txt.",
            "fixture-move.txt ",
            "fixture-move.txt\x00",
            "FIXTURE-MOVE.TXT",
            "langflow.db",
            "flow.db.snapshot-tmp",
            "x" * 300,
            None,
        ):
            with self.subTest(name=name):
                with self.assertRaises(FixtureNameRefused):
                    admit_component(name)

    def test_refusal_never_carries_the_name(self):
        with self.assertRaises(FixtureNameRefused) as caught:
            admit_component("secret-name")
        self.assertEqual(caught.exception.args, ("fixture_name_refused",))
        restored = pickle.loads(pickle.dumps(caught.exception))
        self.assertEqual(restored.code, "fixture_name_refused")


class StatusTest(unittest.TestCase):
    def test_win32_error_keeps_priority_over_optional_sqlite_metadata(self):
        error = OSError()
        error.winerror = 32
        error.sqlite_errorcode = 14
        self.assertEqual(step_code(error), "winerror:32")

    def test_signed_and_unsigned_forms_normalise(self):
        collision = 0xC0000035
        self.assertEqual(nt_status(collision - (1 << 32)), collision)
        self.assertEqual(format_status(collision - (1 << 32)), "0xC0000035")
        self.assertEqual(format_status(0), "0x00000000")

    def test_nt_success_matches_severity_bit(self):
        self.assertTrue(nt_success(0))
        self.assertTrue(nt_success(0x00000103))  # STATUS_PENDING is success.
        self.assertFalse(nt_success(0xC0000034 - (1 << 32)))
        self.assertFalse(nt_success(0x80000005))  # Warning severity.

    def test_native_status_error_keeps_only_status(self):
        error = pickle.loads(pickle.dumps(NativeStatusError(0xC0000035)))
        self.assertEqual(error.status, 0xC0000035)
        self.assertEqual(error.code, "native_status_failed")


if __name__ == "__main__":
    unittest.main()
