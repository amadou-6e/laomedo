"""Supporting: replace-target-v1 report answers never become a pass verdict."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.support import replacement_report

from relative_io.models import ReplacementCase
from relative_io.replacement import ReplacementProtocol
from relative_io.fixture_steps import attempt

A = "target_held_denying_delete"
B = "target_held_sharing_delete"
C = "interleaved_target_substitution"


class AnswerTest(unittest.TestCase):
    def test_hypothetical_full_observation_derives_answers(self):
        report = replacement_report()
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.delete_denied_replace, "refused")
        self.assertEqual(report.direct_replace_supported, "yes")
        self.assertEqual(report.target_binding, "disproved")
        self.assertFalse(report.migration_ready)

    def test_delete_denied_classification(self):
        cases = (
            ({"replace": "0xC0000022"}, "refused"),
            ({"replace": "0x00000000", "target_name": "S"}, "replaced"),
            ({"replace": "0xC0000001"}, "unclassified"),
            ({"replace": "winerror:5"}, "unclassified"),
            ({"target_holder_bytes_unchanged": False}, "unclassified"),
            ({"target_name": "other"}, "unclassified"),
            ({"independent_delete_open": "succeeded"}, "unclassified"),
        )
        for changes, expected in cases:
            with self.subTest(changes=changes):
                report = replacement_report({A: changes})
                self.assertEqual(report.delete_denied_replace, expected)

    def test_direct_replace_answer(self):
        cases = (
            ({"replace": "0xC0000043", "target_name": "M"}, "no"),
            ({"replace": "0x00000000", "target_name": "M"}, "unknown"),
            ({"replace": "error:ValueError"}, "unknown"),
            ({"replace": None}, "unknown"),
        )
        for changes, expected in cases:
            with self.subTest(changes=changes):
                report = replacement_report({B: changes})
                self.assertEqual(report.direct_replace_supported, expected)

    def test_target_binding_is_only_disproved_by_the_exact_observation(self):
        for changes in (
            {"replace": "0xC0000043"},
            {"target_name": "X"},
            {"archive_name": "absent"},
            {"archived_bytes_unchanged": False},
            {"x_still_named": True},
            {"independent_delete_open": "0xC0000043", "replace": None},
        ):
            with self.subTest(changes=changes):
                report = replacement_report({C: changes})
                self.assertEqual(report.target_binding, "unknown")
                self.assertFalse(report.migration_ready)

    def test_unreached_facts_or_lifecycle_error_are_incomplete(self):
        self.assertEqual(
            replacement_report({C: {"archive_name": None}}).status, "incomplete"
        )
        self.assertEqual(
            replacement_report(lifecycle={B: "OSError"}).status, "incomplete"
        )

    def test_json_has_answers_and_no_pass_status(self):
        payload = json.loads(replacement_report().to_json())
        self.assertEqual(payload["migration_ready"], False)
        self.assertNotIn(payload["status"], ("passed", "completed"))
        self.assertEqual([case["case"] for case in payload["cases"]], [A, B, C])
        self.assertNotIn("FACTS", payload["cases"][0])


class FixtureAdmissionTest(unittest.TestCase):
    def test_reparse_root_refuses_before_creating_children(self):
        root = MagicMock()
        root.attribute_tag.return_value = SimpleNamespace(
            is_directory=True, is_reparse=True
        )
        context = MagicMock()
        context.__enter__.return_value = root
        with (
            patch("relative_io.replacement.tempfile.mkdtemp", return_value="fixture"),
            patch(
                "relative_io.fixture_steps.HeldDirectory.open_root",
                return_value=context,
            ),
        ):
            case = ReplacementProtocol(MagicMock()).run_case(A)
        root.create_directory.assert_not_called()
        self.assertEqual(case.lifecycle_error_type, "ValueError")
        self.assertTrue(all(value is None for value in case.facts.values()))


class AttemptLabelTest(unittest.TestCase):
    def test_handle_success_is_not_labelled_as_raw_status(self):
        facts = {}
        handle = object()
        succeeded, result = attempt(facts, "open", lambda: handle)
        self.assertTrue(succeeded)
        self.assertIs(result, handle)
        self.assertEqual(facts["open"], "succeeded")
        attempt(facts, "rename", lambda: 0)
        self.assertEqual(facts["rename"], "0x00000000")


class CaseValidationTest(unittest.TestCase):
    def facts(self, case):
        return dict.fromkeys(ReplacementCase.FACTS[case])

    def test_refuses_unknown_case_keys_and_unsafe_values(self):
        with self.assertRaises(ValueError):
            ReplacementCase("invented", None, {})
        extra = {**self.facts(B), "raw_path": "x"}
        with self.assertRaises(ValueError):
            ReplacementCase(B, None, extra)
        unsafe = {**self.facts(B), "replace": b"\x00" * 16}
        with self.assertRaises(ValueError):
            ReplacementCase(B, None, unsafe)

    def test_refuses_unstructured_strings_in_facts(self):
        for value in ("C:/private/path", "a" * 32, "raw diagnostic text"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    ReplacementCase(B, None, {**self.facts(B), "replace": value})

    def test_unreached_case_is_representable(self):
        self.assertIsNone(ReplacementCase(A, None, self.facts(A)).facts["replace"])


if __name__ == "__main__":
    unittest.main()
