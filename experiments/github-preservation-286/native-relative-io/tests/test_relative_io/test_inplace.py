"""Supporting: inplace-copy-v1 primitives, runner steps and report labels."""

from contextlib import ExitStack
import ctypes
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from tests.support import (
    fake_kernel32,
    inplace_report,
    owned_test_handle,
    windows_error,
)

from relative_io.errors import NativeStatusError
from relative_io.inplace import InplaceProtocol
from relative_io.models import InplaceCase, StandardFacts
from relative_io.native import HeldDirectory, NativeApi, OwnedHandle
from relative_io.settings import (
    DELETE,
    FILE_BEGIN,
    FILE_FLAG_OPEN_REPARSE_POINT,
    FILE_NON_DIRECTORY_FILE,
    FILE_OPEN,
    GENERIC_READ,
    GENERIC_WRITE,
    INPLACE_CASES,
    MAX_FIXTURE_BYTES,
    SHRINK_STAGE_PAYLOAD,
)


class PrototypeTest(unittest.TestCase):
    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "64-bit only")
    def test_new_kernel32_prototypes_are_exact(self):
        with (
            patch("relative_io.native.os.name", "nt"),
            patch(
                "relative_io.native.ctypes.WinDLL",
                side_effect=lambda *_a, **_k: MagicMock(),
                create=True,
            ),
        ):
            k = NativeApi().kernel32
        self.assertEqual(
            k.SetFilePointerEx.argtypes,
            [
                ctypes.c_void_p,
                ctypes.c_longlong,
                ctypes.POINTER(ctypes.c_longlong),
                ctypes.c_ulong,
            ],
        )
        self.assertEqual(k.SetEndOfFile.argtypes, [ctypes.c_void_p])
        self.assertEqual(k.FlushFileBuffers.argtypes, [ctypes.c_void_p])
        for function in (k.SetFilePointerEx, k.SetEndOfFile, k.FlushFileBuffers):
            self.assertIs(function.restype, ctypes.c_int)

    def test_relative_read_write_open_is_share_zero_without_delete(self):
        directory = HeldDirectory(MagicMock(), 5)
        with patch.object(HeldDirectory, "_child", return_value=9) as child:
            opened = directory.open_read_write_exclusive("flow.db")
        child.assert_called_once_with(
            "flow.db",
            GENERIC_READ | GENERIC_WRITE,
            0,
            FILE_OPEN,
            FILE_NON_DIRECTORY_FILE,
        )
        self.assertFalse(child.call_args.args[1] & DELETE)
        self.assertEqual(opened.value, 9)

    def test_ordinary_writer_is_open_existing_generic_write_all_share(self):
        api = object.__new__(NativeApi)
        api.open_path = MagicMock(return_value=11)
        writer = api.open_ordinary_writer(Path("fixture"))
        api.open_path.assert_called_once_with(
            Path("fixture"),
            GENERIC_WRITE,
            NativeApi.ALL_SHARE,
            FILE_FLAG_OPEN_REPARSE_POINT,
        )
        self.assertEqual(writer.value, 11)

    def test_standard_exposes_64_bit_end_of_file(self):
        info = SimpleNamespace(number_of_links=1, directory=0, end_of_file=1 << 40)
        with patch.object(OwnedHandle, "_query", return_value=info):
            facts = owned_test_handle(MagicMock()).standard()
        self.assertEqual(facts, StandardFacts(1, False, 1 << 40))


class PrimitiveCallTest(unittest.TestCase):
    def test_rewind_seeks_to_zero_from_begin(self):
        k = fake_kernel32()
        self.assertIsNone(owned_test_handle(k).rewind())
        args = k.SetFilePointerEx.call_args.args
        self.assertEqual((args[0], args[1], args[3]), (7, 0, FILE_BEGIN))
        k.SetEndOfFile.assert_not_called()

    def test_set_length_seeks_then_sets_end_of_file(self):
        k = fake_kernel32()
        self.assertIsNone(owned_test_handle(k).set_length(64))
        self.assertEqual(
            [c[0] for c in k.mock_calls], ["SetFilePointerEx", "SetEndOfFile"]
        )
        self.assertEqual(k.SetFilePointerEx.call_args.args[1], 64)
        k.SetEndOfFile.assert_called_once_with(7)

    def test_flush_uses_same_handle(self):
        k = fake_kernel32()
        self.assertIsNone(owned_test_handle(k).flush())
        k.FlushFileBuffers.assert_called_once_with(7)

    def test_seek_mismatch_stops_before_end_of_file(self):
        k = fake_kernel32(position=3)
        with self.assertRaises(ValueError) as caught:
            owned_test_handle(k).set_length(64)
        self.assertEqual(caught.exception.args, ("fixture_seek_mismatch",))
        k.SetEndOfFile.assert_not_called()

    def test_win32_failures_raise_and_stop(self):
        for k, call in (
            (fake_kernel32(seek=0), lambda h: h.rewind()),
            (fake_kernel32(seek=0), lambda h: h.set_length(8)),
            (fake_kernel32(end=0), lambda h: h.set_length(8)),
            (fake_kernel32(flush=0), lambda h: h.flush()),
        ):
            with self.subTest(call=call), self.assertRaises(OSError):
                call(owned_test_handle(k))
        k = fake_kernel32(seek=0)
        with self.assertRaises(OSError):
            owned_test_handle(k).set_length(8)
        k.SetEndOfFile.assert_not_called()

    def test_closed_handle_refuses_before_any_api_call(self):
        for call in (
            lambda h: h.rewind(),
            lambda h: h.set_length(0),
            lambda h: h.flush(),
        ):
            k = fake_kernel32()
            owned = owned_test_handle(k)
            owned.closed = True
            with self.subTest(call=call), self.assertRaises(ValueError) as caught:
                call(owned)
            self.assertEqual(caught.exception.args, ("handle_closed",))
            self.assertEqual(k.mock_calls, [])

    def test_set_length_refuses_non_exact_lengths_before_seek(self):
        for length in (-1, True, False, MAX_FIXTURE_BYTES + 1, 64.0, "64", None):
            k = fake_kernel32()
            with self.subTest(length=length), self.assertRaises(ValueError) as caught:
                owned_test_handle(k).set_length(length)
            self.assertEqual(caught.exception.args, ("fixture_length_refused",))
            self.assertEqual(k.mock_calls, [])


class RunnerStepTest(unittest.TestCase):
    def setUp(self):
        self.api = MagicMock()
        self.protocol = InplaceProtocol(self.api)
        self.store, self.maintenance = MagicMock(), MagicMock()
        patcher = patch("relative_io.inplace.create_synthetic", return_value="id")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_step(self, case):
        facts = dict.fromkeys(InplaceCase.FACTS[case])
        with ExitStack() as stack:
            getattr(self.protocol, case)(
                stack, Path("store"), self.store, self.maintenance, facts
            )
        return facts

    def test_reparse_root_refuses_every_case_before_children(self):
        for case in INPLACE_CASES:
            root = MagicMock()
            root.attribute_tag.return_value = SimpleNamespace(
                is_directory=True, is_reparse=True
            )
            context = MagicMock()
            context.__enter__.return_value = root
            with (
                self.subTest(case=case),
                patch(
                    "relative_io.inplace.tempfile.mkdtemp",
                    return_value="laomedo-286-inplace-x",
                ),
                patch(
                    "relative_io.fixture_steps.HeldDirectory.open_root",
                    return_value=context,
                ),
            ):
                result = self.protocol.run_case(case)
                root.create_directory.assert_not_called()
                self.assertEqual(result.lifecycle_error_type, "ValueError")
                self.assertEqual(result.fixture_name, "laomedo-286-inplace-x")
                self.assertTrue(all(v is None for v in result.facts.values()))

    def test_teardown_failure_preserves_facts_and_marks_incomplete(self):
        facts_seen = {}

        def observe(_stack, _path, _store, _maintenance, facts):
            facts["m_open"] = "succeeded"
            facts_seen.update(facts)

        stack = MagicMock()
        stack.__enter__.return_value = stack
        stack.__exit__.side_effect = OSError("private close detail")
        with (
            patch(
                "relative_io.inplace.tempfile.mkdtemp",
                return_value="laomedo-286-inplace-test",
            ),
            patch("relative_io.inplace.ExitStack", return_value=stack),
            patch(
                "relative_io.inplace.open_admitted_fixture",
                return_value=(self.store, self.maintenance),
            ),
            patch.object(self.protocol, "shrink", side_effect=observe),
        ):
            case = self.protocol.run_case("shrink")
        self.assertEqual(case.facts, facts_seen)
        self.assertEqual(case.lifecycle_error_type, "OSError")
        report = inplace_report(
            {"shrink": case.facts}, lifecycle={"shrink": case.lifecycle_error_type}
        )
        self.assertEqual(report.status, "incomplete")
        self.assertNotIn("private close detail", report.to_json())

    def test_control_closes_unexpected_success_without_writing(self):
        facts, opened = {}, MagicMock()
        InplaceProtocol.control(facts, "open", lambda: opened)
        self.assertEqual(facts["open"], "succeeded")
        opened.close.assert_called_once_with()
        opened.write_all.assert_not_called()

    def test_control_records_refusal_code(self):
        facts = {}

        def refuse():
            raise NativeStatusError(0xC0000043)

        InplaceProtocol.control(facts, "open", refuse)
        self.assertEqual(facts["open"], "0xC0000043")

    def test_refused_main_open_stops_before_stage_and_write(self):
        self.store.open_read_write_exclusive.side_effect = NativeStatusError(0xC0000043)
        facts = self.run_step("shrink")
        self.assertEqual(facts["m_open"], "0xC0000043")
        self.maintenance.open_exclusive.assert_not_called()
        self.assertTrue(all(v is None for k, v in facts.items() if k != "m_open"))

    def test_unexpected_stage_bytes_are_never_written(self):
        held_m = self.store.open_read_write_exclusive.return_value
        held_si = self.maintenance.open_exclusive.return_value
        held_si.read_all.return_value = b"X" * len(SHRINK_STAGE_PAYLOAD)
        facts = self.run_step("shrink")
        self.assertIs(facts["stage_read_matches"], False)
        held_m.rewind.assert_not_called()
        held_m.write_all.assert_not_called()
        held_m.set_length.assert_not_called()

    def test_failed_write_stops_before_length_or_flush(self):
        held_m = self.store.open_read_write_exclusive.return_value
        held_m.write_all.side_effect = windows_error(33)
        held_si = self.maintenance.open_exclusive.return_value
        held_si.read_all.return_value = SHRINK_STAGE_PAYLOAD
        facts = self.run_step("shrink")
        self.assertEqual(facts["m_write"], "winerror:33")
        held_m.set_length.assert_not_called()
        held_m.flush.assert_not_called()
        self.assertIsNone(facts["m_readback_length"])

    def test_copy_sets_exact_stage_length_and_rewinds_stage_before_reread(self):
        held_m = self.store.open_read_write_exclusive.return_value
        held_si = self.maintenance.open_exclusive.return_value
        held_si.read_all.return_value = SHRINK_STAGE_PAYLOAD
        with patch("relative_io.inplace.locate", return_value="M"):
            self.run_step("shrink")
        held_m.write_all.assert_called_once_with(SHRINK_STAGE_PAYLOAD)
        held_m.set_length.assert_called_once_with(len(SHRINK_STAGE_PAYLOAD))
        steps = ("read_all", "rewind", "file_id")
        names = [c[0] for c in held_si.mock_calls if c[0] in steps]
        self.assertEqual(names, ["read_all", "rewind", "file_id", "read_all"])
        held_si.write_all.assert_not_called()

    def test_writer_holder_is_never_written_and_readback_uses_fresh_reader(self):
        writer = self.api.open_ordinary_writer.return_value
        self.store.open_read_write_exclusive.side_effect = NativeStatusError(0xC0000043)
        reader = self.store.open_reader.return_value
        reader.read_all.return_value = b"A" * 96
        with patch("relative_io.inplace.locate", return_value="M"):
            facts = self.run_step("existing_writer")
        writer.write_all.assert_not_called()
        writer.read_all.assert_not_called()
        reader.read_all.assert_called_once_with()
        self.assertEqual(facts["exclusive_open"], "0xC0000043")
        self.assertIs(facts["m_bytes_unchanged"], True)

    def test_reserved_sidecar_releases_before_contrast_and_never_acts(self):
        guard, released = MagicMock(), MagicMock()
        guard.standard.return_value = StandardFacts(1, False, 0)
        self.store.create_file.side_effect = [guard, NativeStatusError(0xC0000035)]
        self.api.open_ordinary_writer.side_effect = windows_error(32)
        attributes = self.store.open_attributes.return_value.__enter__.return_value
        attributes.standard.return_value = StandardFacts(1, False, 0)
        released.__enter__.return_value = released
        released.file_id.return_value = guard.file_id.return_value

        def delete_open(_name):
            if not guard.close.called:
                raise NativeStatusError(0xC0000043)
            return released

        self.store.open_delete_only.side_effect = delete_open
        with patch("relative_io.inplace.locate", return_value="G"):
            facts = self.run_step("reserved_sidecar")
        self.assertEqual(self.store.open_delete_only.call_count, 2)
        for holder in (guard, released):
            holder.write_all.assert_not_called()
            holder.move_without_replace.assert_not_called()
            holder.replace_by_name.assert_not_called()
        report = inplace_report({"reserved_sidecar": facts})
        self.assertEqual(report.sidecar_name_reserved, "reserved_while_held")


class LabelTest(unittest.TestCase):
    def test_hypothetical_full_observation_derives_labels(self):
        report = inplace_report()
        self.assertEqual(report.status, "collected")
        self.assertEqual(report.shrink_copy_feasible, "yes")
        self.assertEqual(report.grow_copy_feasible, "yes")
        self.assertEqual(report.competing_opens_refused, "refused")
        self.assertEqual(report.existing_reader_blocks, "refused")
        self.assertEqual(report.existing_writer_blocks, "refused")
        self.assertEqual(report.sidecar_name_reserved, "reserved_while_held")
        self.assertIs(report.migration_ready, False)

    def test_every_copy_fact_unknown_none_or_false_is_unclassified(self):
        for case in ("shrink", "grow"):
            for key in InplaceCase.COPY_FACTS:
                if key in InplaceCase.LENGTH_FACTS:
                    bad = (None, 0, 63, 4096)
                else:
                    bad = (None, False, "0xC0000001", "other", "winerror:5")
                for value in bad:
                    with self.subTest(case=case, key=key, value=value):
                        report = inplace_report({case: {key: value}})
                        self.assertEqual(
                            getattr(report, f"{case}_copy_feasible"), "unclassified"
                        )

    def test_grow_with_shrink_length_is_unclassified(self):
        lengths = dict.fromkeys(
            ("m_readback_length", "m_held_end_of_file", "m_fresh_end_of_file"), 64
        )
        self.assertEqual(
            inplace_report({"grow": lengths}).grow_copy_feasible, "unclassified"
        )

    def test_competing_opens_require_exact_codes(self):
        for key in InplaceCase.FACTS["competing_opens"]:
            if key.startswith("attributes_"):
                continue
            for value in (None, False, "succeeded", "0xC0000022", "winerror:5"):
                if value == "succeeded" and key == "m_rewind":
                    continue
                if value == "succeeded" and key == "m_open":
                    continue
                with self.subTest(key=key, value=value):
                    report = inplace_report({"competing_opens": {key: value}})
                    self.assertEqual(report.competing_opens_refused, "unclassified")

    def test_attributes_only_observation_is_recorded_but_excluded(self):
        for changes in (
            {"attributes_open": "0xC0000043", "attributes_identity_matches": None},
            {"attributes_open": "succeeded", "attributes_identity_matches": False},
        ):
            with self.subTest(changes=changes):
                report = inplace_report({"competing_opens": changes})
                self.assertEqual(report.competing_opens_refused, "refused")

    def test_existing_holder_labels(self):
        for case, prop in (
            ("existing_reader", "existing_reader_blocks"),
            ("existing_writer", "existing_writer_blocks"),
        ):
            with self.subTest(case=case):
                success = inplace_report({case: {"exclusive_open": "succeeded"}})
                self.assertEqual(getattr(success, prop), "unexpected_success")
                for key in InplaceCase.FACTS[case]:
                    if key == "exclusive_open":
                        bad = (None, "0xC0000022", "winerror:32")
                    else:
                        bad = (None, False, "other", "0xC0000043")
                    for value in bad:
                        report = inplace_report({case: {key: value}})
                        self.assertEqual(getattr(report, prop), "unclassified")

    def test_sidecar_requires_every_exact_fact(self):
        for key in InplaceCase.FACTS["reserved_sidecar"]:
            if key in InplaceCase.LENGTH_FACTS:
                bad = (None, 1)
            else:
                bad = (None, False, "other", "0xC0000001")
            for value in bad:
                with self.subTest(key=key, value=value):
                    report = inplace_report({"reserved_sidecar": {key: value}})
                    self.assertEqual(report.sidecar_name_reserved, "unclassified")

    def test_missing_fact_or_lifecycle_error_is_incomplete(self):
        self.assertEqual(
            inplace_report({"grow": {"m_flush": None}}).status, "incomplete"
        )
        self.assertEqual(
            inplace_report(lifecycle={"shrink": "OSError"}).status, "incomplete"
        )

    def test_json_is_safe_and_never_a_pass(self):
        payload = json.loads(inplace_report().to_json())
        self.assertIs(payload["migration_ready"], False)
        self.assertNotIn(payload["status"], ("passed", "completed", "approved"))
        self.assertEqual([c["case"] for c in payload["cases"]], list(INPLACE_CASES))
        self.assertNotIn("FACTS", payload["cases"][0])
        self.assertEqual(
            list(payload["cases"][0]["facts"]), list(InplaceCase.COPY_FACTS)
        )


class FactShapeTest(unittest.TestCase):
    def facts(self, case="shrink"):
        return dict.fromkeys(InplaceCase.FACTS[case])

    def test_integers_only_at_named_length_keys(self):
        for key, value in (
            ("m_readback_length", True),
            ("m_readback_length", -1),
            ("m_readback_length", 1 << 63),
            ("m_readback_length", 64.0),
            ("m_readback_length", "64"),
            ("m_open", 0),
            ("m_write", 64),
            ("m_identity_unchanged", 1),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                InplaceCase("shrink", None, {**self.facts(), key: value})
        accepted = InplaceCase(
            "shrink", None, {**self.facts(), "m_readback_length": (1 << 63) - 1}
        )
        self.assertEqual(accepted.facts["m_readback_length"], (1 << 63) - 1)

    def test_refuses_unknown_case_reordered_or_extra_keys(self):
        with self.assertRaises(ValueError):
            InplaceCase("invented", None, {})
        reordered = dict(reversed(list(self.facts().items())))
        with self.assertRaises(ValueError):
            InplaceCase("shrink", None, reordered)
        with self.assertRaises(ValueError):
            InplaceCase("shrink", None, {**self.facts(), "raw_path": None})

    def test_refuses_unstructured_strings(self):
        for value in ("C:/private/path", "a" * 32, "raw text", "0xc0000043", "Mx"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                InplaceCase("shrink", None, {**self.facts(), "main_name_label": value})

    def test_unreached_case_is_representable(self):
        case = InplaceCase("reserved_sidecar", None, self.facts("reserved_sidecar"))
        self.assertIsNone(case.facts["guard_create"])


if __name__ == "__main__":
    unittest.main()
