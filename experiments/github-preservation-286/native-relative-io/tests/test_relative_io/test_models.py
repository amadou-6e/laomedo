"""Supporting: report models never invent passes or leak identities."""

import json
import unittest

from tests.support import report

from relative_io.models import (
    AttributeFacts,
    FileId,
    Observation,
    ProtocolReport,
)
from relative_io.settings import CASES


class FileIdTest(unittest.TestCase):
    def test_refuses_truncated_or_null_identifiers(self):
        for identifier in (b"\x01" * 15, b"\x00" * 16, b"\x01" * 17):
            with self.subTest(identifier=identifier):
                with self.assertRaises(ValueError):
                    FileId(7, identifier)

    def test_equality_is_volume_and_identifier(self):
        self.assertEqual(FileId(7, b"\x01" * 16), FileId(7, b"\x01" * 16))
        self.assertNotEqual(FileId(7, b"\x01" * 16), FileId(8, b"\x01" * 16))


class AttributeFactsTest(unittest.TestCase):
    def test_reparse_by_attribute_or_tag(self):
        self.assertTrue(AttributeFacts(0x400, 0).is_reparse)
        self.assertTrue(AttributeFacts(0x10, 0xA0000003).is_reparse)
        self.assertFalse(AttributeFacts(0x10, 0).is_reparse)
        self.assertTrue(AttributeFacts(0x10, 0).is_directory)


class ObservationTest(unittest.TestCase):
    def test_refuses_unknown_case_outcome_and_coded_not_reached(self):
        for arguments in (
            ("invented_case", "passed"),
            (CASES[0], "skipped"),
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaises(ValueError):
                    Observation(*arguments)
        with self.assertRaises(ValueError):
            Observation(CASES[0], "not_reached", nt_status="0xC0000035")


class ProtocolReportTest(unittest.TestCase):
    def test_requires_every_case_in_order(self):
        with self.assertRaises(ValueError):
            report(["passed"] * (len(CASES) - 1))

    def test_completed_only_when_all_passed(self):
        self.assertEqual(report(["passed"] * len(CASES)).status, "completed")
        partial = ["passed", "failed"] + ["not_reached"] * (len(CASES) - 2)
        self.assertEqual(report(partial).status, "failed")

    def test_json_has_safe_fields_only(self):
        payload = json.loads(report(["passed"] * len(CASES)).to_json())
        self.assertEqual(
            set(payload),
            {
                "protocol",
                "source_sha256",
                "python",
                "windows_build",
                "fixture_name",
                "observations",
                "status",
                "lifecycle_error_type",
                "lifecycle_winerror",
            },
        )
        self.assertEqual([o["case"] for o in payload["observations"]], list(CASES))


if __name__ == "__main__":
    unittest.main()
