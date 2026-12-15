"""Verify exact stopped sidecar placement without moving anything in observation."""

import unittest

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarPlacement,
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
    publish_record,
)
from test_operational_maintenance import test_recovery


class SidecarCustodyTests(unittest.TestCase):
    def setUp(self):
        fixture = test_recovery.DatabaseRecoveryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.custody = SidecarCustody(fixture.journal)
        self.directory = fixture.manifest.parent
        for slot in SidecarSlot:
            slot.staged(self.directory).touch()
        self.fence = ProfileMarkerTransition(fixture.journal)
        self.original = self.fence.marker.read_bytes()
        self.fence.publish(fixture.operation_id)

    def test_binding_refuses_when_the_legacy_marker_is_still_installed(self):
        self.fence.marker.write_bytes(self.original)
        with self.assertRaises(MaintenanceError):
            self.custody.bind(self.fixture.operation_id)
        self.assertFalse((self.directory / SIDECAR_MANIFEST_NAME).exists())
        self.assertEqual(self.fence.marker.read_bytes(), self.original)

    def test_observes_archive_and_guard_move_boundaries(self):
        slot = SidecarSlot.OPERATIONS_WAL
        original = slot.installed(self.fixture.root)
        original.write_bytes(b"synthetic stale WAL")
        self.custody.bind(self.fixture.operation_id)
        self.assertIs(
            self.custody.observe(self.fixture.operation_id).placements[slot],
            SidecarPlacement.ORIGINAL_LIVE,
        )
        original.rename(slot.archived(self.directory))
        self.assertIs(
            self.custody.observe(self.fixture.operation_id).placements[slot],
            SidecarPlacement.VACANT,
        )
        slot.staged(self.directory).rename(original)
        self.assertIs(
            self.custody.observe(self.fixture.operation_id).placements[slot],
            SidecarPlacement.GUARD_LIVE,
        )
        original.rename(slot.released(self.directory))
        self.assertIs(
            self.custody.observe(self.fixture.operation_id).placements[slot],
            SidecarPlacement.GUARD_RELEASED,
        )
        self.assertEqual(
            slot.archived(self.directory).read_bytes(), b"synthetic stale WAL"
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_populated_guard_or_same_length_substitution_refuses(self):
        slot = SidecarSlot.IDENTITY_SHM
        live = slot.installed(self.fixture.root)
        staged = slot.staged(self.directory)
        self.custody.bind(self.fixture.operation_id)
        staged.rename(live)
        live.write_bytes(b"unexpected data")
        with self.assertRaises(MaintenanceError):
            self.custody.observe(self.fixture.operation_id)
        live.write_bytes(b"")
        live.rename(self.directory / "fixture-kept")
        live.touch()
        with self.assertRaises(MaintenanceError):
            self.custody.observe(self.fixture.operation_id)
        self.assertTrue(live.exists())

    def test_missing_guard_or_changed_archived_original_refuses(self):
        slot = SidecarSlot.IDENTITY_JOURNAL
        live = slot.installed(self.fixture.root)
        live.touch()
        self.custody.bind(self.fixture.operation_id)
        archive = slot.archived(self.directory)
        live.rename(archive)
        self.assertIs(
            self.custody.observe(self.fixture.operation_id).placements[slot],
            SidecarPlacement.VACANT,
        )
        archive.write_bytes(b"changed")
        with self.assertRaises(MaintenanceError):
            self.custody.observe(self.fixture.operation_id)
        archive.write_bytes(b"")
        slot.staged(self.directory).unlink()
        with self.assertRaises(MaintenanceError):
            self.custody.observe(self.fixture.operation_id)

    def test_binding_and_record_publication_never_replace(self):
        self.custody.bind(self.fixture.operation_id)
        path = self.directory / SIDECAR_MANIFEST_NAME
        content = path.read_bytes()
        with self.assertRaises(MaintenanceError):
            self.custody.bind(self.fixture.operation_id)
        with self.assertRaises((MaintenanceError, FileExistsError)):
            publish_record(path, "unexpected", replace=False)
        self.assertEqual(path.read_bytes(), content)
