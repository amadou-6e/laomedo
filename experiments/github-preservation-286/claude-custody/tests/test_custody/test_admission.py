"""Admission through an injected transport; no filesystem is touched."""

import unittest

from custody.admission import CustodyAdmission
from custody.errors import CustodyRefused
from custody.models import StoreRole
from tests.custody_support.fake_transport import FakeTransport
from tests.custody_support.observations import (
    OPERATION_ID,
    destination_store,
    directory,
    manifest,
    source_store,
)


class CustodyAdmissionTest(unittest.TestCase):
    def transport(self, **changes):
        values = dict(
            stores={
                StoreRole.IDENTITY: source_store(),
                StoreRole.OPERATIONS: destination_store(),
            },
            maintenance=directory(30),
        )
        values.update(changes)
        return FakeTransport(**values)

    def test_admits_and_observes_source_before_destination(self):
        transport = self.transport()
        admitted = CustodyAdmission(transport).admit(OPERATION_ID)
        self.assertEqual(admitted, manifest())
        self.assertEqual(
            transport.calls, [StoreRole.IDENTITY, StoreRole.OPERATIONS, OPERATION_ID]
        )

    def test_transport_failure_refuses_without_diagnostics(self):
        transport = self.transport(failure=OSError(5, "native detail"))
        with self.assertRaises(CustodyRefused) as caught:
            CustodyAdmission(transport).admit(OPERATION_ID)
        self.assertNotIn("native detail", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_unadmissible_observation_refuses(self):
        transport = self.transport(
            stores={
                StoreRole.IDENTITY: source_store(),
                StoreRole.OPERATIONS: source_store(),
            }
        )
        with self.assertRaises(CustodyRefused):
            CustodyAdmission(transport).admit(OPERATION_ID)

    def test_confirm_refuses_any_change_since_admission(self):
        transport = self.transport()
        admission = CustodyAdmission(transport)
        admitted = admission.admit(OPERATION_ID)
        admission.confirm(admitted)
        transport.stores[StoreRole.IDENTITY] = source_store(wal=False)
        with self.assertRaises(CustodyRefused):
            admission.confirm(admitted)


if __name__ == "__main__":
    unittest.main()
