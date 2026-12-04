"""Admission and planning through an injected transport; no filesystem."""

import unittest
from uuid import UUID

from custody.admission import CustodyAdmission
from custody.errors import CustodyRefused, CustodyTransportError
from custody.models import JournalPhase, StoreRole
from tests.custody_support.fixtures import transport
from tests.custody_support.observations import (
    OPERATION_ID,
    destination_store,
    identity,
    maintenance,
    manifest,
    source_store,
    stage,
)

OBSERVE_ALL = [
    ("store", StoreRole.IDENTITY),
    ("store", StoreRole.OPERATIONS),
    ("maintenance", OPERATION_ID),
]


class CustodyAdmissionTest(unittest.TestCase):
    def test_admits_and_observes_source_before_destination(self):
        fake = transport()
        self.assertEqual(CustodyAdmission(fake).admit(OPERATION_ID), manifest())
        self.assertEqual(fake.calls, OBSERVE_ALL)

    def test_transport_domain_failures_refuse_without_diagnostics(self):
        for failure in (OSError(5, "native detail"), CustodyTransportError()):
            with self.subTest(failure=type(failure)):
                with self.assertRaises(CustodyRefused) as caught:
                    CustodyAdmission(transport(failure=failure)).admit(OPERATION_ID)
                self.assertNotIn("native detail", str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)
                self.assertTrue(caught.exception.__suppress_context__)

    def test_defects_outside_transport_domain_propagate_unchanged(self):
        # Documented boundary: programming defects are not translated.
        fake = transport(failure=RuntimeError("defect"))
        with self.assertRaisesRegex(RuntimeError, "defect"):
            CustodyAdmission(fake).admit(OPERATION_ID)

    def test_unadmissible_observation_refuses(self):
        fake = transport(
            stores={
                StoreRole.IDENTITY: source_store(),
                StoreRole.OPERATIONS: source_store(),
            }
        )
        with self.assertRaises(CustodyRefused):
            CustodyAdmission(fake).admit(OPERATION_ID)

    def test_confirm_refuses_any_change_since_admission(self):
        fake = transport()
        admission = CustodyAdmission(fake)
        admitted = admission.admit(OPERATION_ID)
        admission.confirm(admitted)
        fake.stores[StoreRole.IDENTITY] = source_store(wal=False)
        with self.assertRaises(CustodyRefused):
            admission.confirm(admitted)


class CustodyPlanTest(unittest.TestCase):
    def setUp(self):
        self.fake = transport()
        self.admission = CustodyAdmission(self.fake)
        self.admitted = self.admission.admit(OPERATION_ID)
        self.fake.calls.clear()

    def plan(self, operation_id=OPERATION_ID, phase=JournalPhase.STAGED):
        return self.admission.plan(self.admitted, operation_id, phase)

    def test_plans_after_reobservation_then_stage_observation(self):
        self.assertEqual(len(self.plan()), 7)
        self.assertEqual(
            self.fake.calls,
            [
                *OBSERVE_ALL,
                ("stage", StoreRole.IDENTITY),
                ("stage", StoreRole.OPERATIONS),
            ],
        )

    def test_journal_preconditions_refuse_before_any_observation(self):
        cases = (
            (UUID(int=1), JournalPhase.STAGED),
            (OPERATION_ID, JournalPhase.BACKED_UP),
            (OPERATION_ID, JournalPhase.OPERATIONS_WAL_ARCHIVED),
        )
        for operation_id, phase in cases:
            with self.subTest(phase=phase, operation_id=operation_id):
                with self.assertRaises(CustodyRefused):
                    self.plan(operation_id, phase)
        self.assertEqual(self.fake.calls, [])

    def test_changed_custody_refuses_before_stages_are_observed(self):
        self.fake.maintenance = maintenance(anchor=identity(1031))
        with self.assertRaises(CustodyRefused):
            self.plan()
        self.assertEqual(self.fake.calls, OBSERVE_ALL)

    def test_misplaced_stage_refuses(self):
        self.fake.stages[StoreRole.IDENTITY] = stage(
            StoreRole.IDENTITY, 40, parent=identity(20)
        )
        with self.assertRaises(CustodyRefused):
            self.plan()

    def test_stage_transport_failure_refuses(self):
        self.fake.stage_failure = CustodyTransportError()
        with self.assertRaises(CustodyRefused):
            self.plan()


if __name__ == "__main__":
    unittest.main()
