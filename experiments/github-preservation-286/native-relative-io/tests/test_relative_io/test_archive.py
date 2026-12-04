"""Supporting checks for current archive facts; no native acceptance implied."""

from contextlib import ExitStack
import json
import unittest
from unittest.mock import MagicMock, patch

from relative_io.archive import ArchiveProtocol
from relative_io.errors import NativeStatusError
from relative_io.models import ArchiveCase
from relative_io.settings import STATUS_OBJECT_NAME_NOT_FOUND
from tests.support import archive_report


class ArchiveReportTest(unittest.TestCase):
    def test_exact_hypothetical_facts_are_not_migration_approval(self):
        report = archive_report()
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.archive_publish_feasible, "yes")
        self.assertEqual(report.publish_collision, "refused")
        self.assertEqual(report.archive_collision, "refused")
        self.assertFalse(report.migration_ready)
        self.assertEqual(json.loads(report.to_json())["status"], "collected")

    def test_every_required_fact_is_required_for_its_case_answer(self):
        answers = {
            "archive_then_publish": "archive_publish_feasible",
            "publish_collision": "publish_collision",
            "archive_collision": "archive_collision",
        }
        for case, answer in answers.items():
            for key in ArchiveCase.FACTS[case]:
                with self.subTest(case=case, fact=key):
                    report = archive_report({case: {key: None}})
                    self.assertEqual(getattr(report, answer), "unclassified")
                    self.assertEqual(report.status, "incomplete")

    def test_unknown_status_or_lost_identity_cannot_claim_feasibility(self):
        for changes in (
            {"archive_move": "0x40000000"},
            {"vacancy_open": "0xC0000022"},
            {"m_identity_unchanged": False},
            {"si_bytes_unchanged": False},
        ):
            with self.subTest(changes=changes):
                report = archive_report({"archive_then_publish": changes})
                self.assertEqual(report.archive_publish_feasible, "unclassified")
                self.assertFalse(report.migration_ready)

    def test_collision_success_is_explicit_and_never_accepted(self):
        for case, key in (
            ("publish_collision", "publish"),
            ("archive_collision", "archive_move"),
        ):
            with self.subTest(case=case):
                report = archive_report({case: {key: "0x00000000"}})
                self.assertEqual(getattr(report, case), "unexpected_success")
                self.assertFalse(report.migration_ready)

    def test_lifecycle_failure_keeps_facts_but_marks_incomplete(self):
        report = archive_report(lifecycle={"archive_then_publish": "OSError"})
        self.assertEqual(report.status, "incomplete")
        self.assertEqual(report.facts("archive_then_publish")["publish"], "0x00000000")

    def test_fact_shapes_refuse_raw_diagnostics(self):
        case = "archive_then_publish"
        baseline = dict.fromkeys(ArchiveCase.FACTS[case])
        for value in (b"private", "C:/private/path", "a" * 32, "raw error text", 123):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    ArchiveCase(case, None, {**baseline, "m_open": value})
        with self.assertRaises(ValueError):
            ArchiveCase(case, None, {**baseline, "raw_path": "other"})


class ArchiveObservationTest(unittest.TestCase):
    def test_vacancy_is_exact_native_absence_and_closes_unexpected_open(self):
        directory = MagicMock()
        facts = {}
        directory.open_attributes.side_effect = NativeStatusError(
            STATUS_OBJECT_NAME_NOT_FOUND
        )
        self.assertTrue(ArchiveProtocol.observe_vacancy(directory, facts))
        self.assertEqual(facts["vacancy_open"], "0xC0000034")
        directory.open_attributes.side_effect = NativeStatusError(0xC0000022)
        self.assertFalse(ArchiveProtocol.observe_vacancy(directory, facts))
        directory.open_attributes.side_effect = None
        handle = directory.open_attributes.return_value
        self.assertFalse(ArchiveProtocol.observe_vacancy(directory, facts))
        handle.close.assert_called_once()
        self.assertEqual(facts["vacancy_open"], "succeeded")

    def test_fresh_reader_checks_identity_and_bytes_together(self):
        directory = MagicMock()
        reader = directory.open_reader.return_value.__enter__.return_value
        reader.file_id.return_value = "unexpected"
        reader.read_all.return_value = b"fixed"
        self.assertFalse(
            ArchiveProtocol.bytes_if(
                directory, "flow.db", "X", "X", b"fixed", "expected"
            )
        )
        reader.file_id.return_value = "expected"
        self.assertTrue(
            ArchiveProtocol.bytes_if(
                directory, "flow.db", "X", "X", b"fixed", "expected"
            )
        )
        reader.read_all.return_value = b"changed"
        self.assertFalse(
            ArchiveProtocol.bytes_if(
                directory, "flow.db", "X", "X", b"fixed", "expected"
            )
        )

    def test_archive_collision_never_attempts_stage_publication(self):
        protocol = ArchiveProtocol(None)
        protocol.originals = MagicMock(return_value={"M": "main", "Si": "stage"})
        held = MagicMock()
        held.file_id.return_value = "main"
        protocol.archive_main = MagicMock(return_value=(held, False))
        protocol.publish_stage = MagicMock()
        protocol.bytes_if = MagicMock(return_value=True)
        facts = dict.fromkeys(ArchiveCase.FACTS["archive_collision"])
        with (
            ExitStack() as stack,
            patch("relative_io.archive.create_synthetic", return_value="occupant"),
            patch("relative_io.archive.locate", side_effect=["M", "Y", "Si"]),
        ):
            protocol.archive_collision(stack, MagicMock(), MagicMock(), facts)
        protocol.publish_stage.assert_not_called()
        self.assertEqual(facts["archive_name_after_archive"], "Y")

    def test_setup_failure_preserves_structured_not_reached_facts(self):
        with patch(
            "relative_io.archive.tempfile.mkdtemp",
            side_effect=OSError("never echo this"),
        ):
            case = ArchiveProtocol(None).run_case("archive_then_publish")
        self.assertEqual(case.lifecycle_error_type, "OSError")
        self.assertIsNone(case.fixture_name)
        self.assertTrue(all(value is None for value in case.facts.values()))
