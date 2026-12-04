"""PublicationRecord.to_record_bytes / parse_record: strict, bounded, bound codec.

Pure byte-level tests only; no file is created and nothing here is a native or
integration acceptance.
"""

import json
import sys
import unittest
from unittest.mock import patch
from uuid import UUID

from pydantic import ValidationError

from custody.errors import CustodyRefused
from custody.models import PublicationRecord
from custody.settings import MAX_PUBLICATION_RECORD_BYTES
from tests.custody_support.observations import (
    OPERATION_ID,
    identity,
    publication_record,
)

SIDECAR_SCENARIOS = ((True, True), (True, False), (False, False), (False, True))
R = identity(50)


class CanonicalRoundTripTest(unittest.TestCase):
    def test_round_trip_for_every_admitted_sidecar_scenario(self):
        for scenario in SIDECAR_SCENARIOS:
            with self.subTest(scenario=scenario):
                record = publication_record(*scenario)
                raw = record.to_record_bytes()
                self.assertIsInstance(raw, bytes)
                self.assertLessEqual(len(raw), MAX_PUBLICATION_RECORD_BYTES)
                self.assertEqual(
                    PublicationRecord.parse_record(raw, OPERATION_ID, R), record
                )
                self.assertEqual(raw, record.to_record_bytes())

    def test_payload_shape_is_independently_readable(self):
        document = json.loads(publication_record().to_record_bytes())
        self.assertEqual(
            set(document),
            {
                "version",
                "operation_id",
                "manifest",
                "identity_stage",
                "operations_stage",
                "record_identity",
            },
        )
        self.assertEqual(document["version"], 2)
        self.assertEqual(document["operation_id"], str(OPERATION_ID))
        self.assertEqual(
            document["record_identity"], {"volume": 7, "file_id": f"{50:032x}"}
        )
        # UUID and R are separate fields; R does not appear inside the UUID.
        self.assertNotIn(f"{50:032x}", document["operation_id"].replace("-", ""))

    def test_ceiling_applies_to_raw_bytes_before_parsing(self):
        raw = publication_record().to_record_bytes()
        at_limit = raw + b" " * (MAX_PUBLICATION_RECORD_BYTES - len(raw))
        self.assertEqual(
            PublicationRecord.parse_record(at_limit, OPERATION_ID, R),
            publication_record(),
        )
        with self.assertRaises(CustodyRefused):
            PublicationRecord.parse_record(at_limit + b" ", OPERATION_ID, R)


class BindingTest(unittest.TestCase):
    def test_wrong_operation_or_held_identity_is_refused(self):
        raw = publication_record().to_record_bytes()
        for operation_id, held in (
            (UUID(int=1), R),
            (OPERATION_ID, identity(51)),
            (OPERATION_ID, identity(50, volume=8)),
            (str(OPERATION_ID), R),
        ):
            with self.subTest(operation_id=operation_id, held=held):
                with self.assertRaises(CustodyRefused):
                    PublicationRecord.parse_record(raw, operation_id, held)


class RefusalTest(unittest.TestCase):
    @staticmethod
    def mutated(changes) -> bytes:
        """Change actual JSON fixture data; refuse no-op test mutations."""
        document = json.loads(publication_record().to_record_bytes())
        before = json.dumps(document)
        changes(document)
        after = json.dumps(document)
        if after == before:
            raise AssertionError("record_mutation_has_no_effect")
        return after.encode("utf-8")

    def assertRefused(self, raw):
        with self.assertRaises(CustodyRefused) as caught:
            PublicationRecord.parse_record(raw, OPERATION_ID, R)
        self.assertEqual(str(caught.exception), "operational_maintenance_refused")
        self.assertIsNone(caught.exception.__cause__)

    def test_only_exact_bytes_are_accepted(self):
        raw = publication_record().to_record_bytes()
        for value in (raw.decode("utf-8"), bytearray(raw), memoryview(raw), None):
            with self.subTest(kind=type(value).__name__):
                self.assertRefused(value)

    def test_malformed_encodings_and_json(self):
        raw = publication_record().to_record_bytes()
        cases = {
            "invalid_utf8": b"\xff" + raw,
            "utf8_bom": b"\xef\xbb\xbf" + raw,
            "trailing_garbage": raw + b"x",
            "second_document": raw + raw,
            "top_level_array": b"[" + raw + b"]",
            "empty": b"",
            "nan": self.mutated(
                lambda d: d["record_identity"].update(volume=float("nan"))
            ),
            "infinity": self.mutated(
                lambda d: d["record_identity"].update(volume=float("inf"))
            ),
            "overflow_float": raw.replace(b'"volume":7', b'"volume":1e999', 1),
            "overlong_integer": raw.replace(
                b'"volume":7', b'"volume":' + b"9" * 5000, 1
            ),
            "float_version": raw.replace(b'"version":2', b'"version":2.0', 1),
        }
        for label, value in cases.items():
            with self.subTest(label=label):
                self.assertRefused(value)

    def test_duplicate_keys_at_top_level_and_nested(self):
        raw = publication_record().to_record_bytes()
        top = raw.replace(b'{"version":2,', b'{"version":2,"version":2,', 1)
        nested = raw.replace(
            b'"record_identity":{', b'"record_identity":{"volume":7,', 1
        )
        for label, value in (("top", top), ("nested", nested)):
            with self.subTest(label=label):
                self.assertNotEqual(value, raw)
                self.assertRefused(value)

    def test_decoder_depth_refusal_is_a_safe_boundary_error(self):
        raw = b'{"unused":' + b"[" * 300 + b"0" + b"]" * 300 + b"}"
        previous = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(256)
            self.assertRefused(raw)
        finally:
            sys.setrecursionlimit(previous)

    def test_model_programming_defects_are_not_hidden(self):
        raw = publication_record().to_record_bytes()
        with patch.object(
            PublicationRecord,
            "model_validate_json",
            side_effect=RuntimeError("fixture defect"),
        ):
            with self.assertRaisesRegex(RuntimeError, "fixture defect"):
                PublicationRecord.parse_record(raw, OPERATION_ID, R)

    def test_unknown_version_is_refused(self):
        self.assertRefused(self.mutated(lambda d: d.update(version=99)))

    def test_corrupt_fields_are_refused(self):
        cases = {
            "uuid_text": lambda d: d.update(operation_id="not-a-uuid"),
            "uppercase_file_id": lambda d: d["manifest"]["identity"]["directory"][
                "anchor"
            ].update(file_id=f"{1010:032X}"),
            "missing_field": lambda d: d.pop("identity_stage"),
            "extra_field": lambda d: d.update(path="C:/anything"),
            "unbound_maintenance": lambda d: d["manifest"]["maintenance"].update(
                name=str(UUID(int=1))
            ),
            "record_collides_with_main": lambda d: d.update(
                record_identity={"volume": 7, "file_id": f"{11:032x}"}
            ),
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                self.assertRefused(self.mutated(change))


class ConstructorContractTest(unittest.TestCase):
    def test_direct_construction_still_raises_validation_error(self):
        with self.assertRaises(ValidationError):
            publication_record(version=99)


if __name__ == "__main__":
    unittest.main()
