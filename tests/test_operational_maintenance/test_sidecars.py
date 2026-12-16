"""Verify exact stopped sidecar placement without moving anything in observation."""

import os
import unittest
from unittest.mock import patch

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    IdentityRewriteMethod,
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    PENDING_NAME,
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
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
    WindowsFileRename,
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
        fixture._write_manifest(IdentityRewriteMethod.TRUNCATE_AND_COPY)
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

    def test_fresh_binding_refuses_a_sidecar_that_appears_after_preparation(self):
        live = SidecarSlot.OPERATIONS_WAL.installed(self.fixture.root)
        live.write_bytes(b"late fixture WAL")
        with self.assertRaises(MaintenanceError):
            self.custody.bind(self.fixture.operation_id, require_absent=True)
        self.assertEqual(live.read_bytes(), b"late fixture WAL")
        self.assertFalse((self.directory / SIDECAR_MANIFEST_NAME).exists())
        self.assertEqual(
            self.fixture.journal.read(self.fixture.operation_id), self.fixture.record
        )

    @unittest.skipUnless(os.name == "nt", "Windows held-file publication")
    def test_native_publication_archives_original_and_moves_the_exact_guard(self):
        slot = SidecarSlot.OPERATIONS_WAL
        live = slot.installed(self.fixture.root)
        staged = slot.staged(self.directory)
        live.write_bytes(b"fixture stale WAL")
        original_info = live.stat()
        guard_info = staged.stat()
        self.custody.bind(self.fixture.operation_id)
        archive = slot.archived(self.directory)
        advance = self.fixture.journal.advance

        def verify_held_at_advance(record, phase):
            with self.assertRaises(OSError):
                archive.read_bytes()
            return advance(record, phase)

        with (
            WindowsFileAccess.open(staged, allow_rename=True) as guard,
            patch.object(
                self.fixture.journal, "advance", side_effect=verify_held_at_advance
            ),
        ):
            result = self.custody.publish_guard(self.fixture.record, slot, guard)
            self.assertIs(result.phase, MaintenancePhase.OPERATIONS_WAL_ARCHIVED)
            self.assertTrue(os.path.samestat(guard_info, os.fstat(guard.fileno())))
            with self.assertRaises(MaintenanceError):
                self.custody.publish_guard(self.fixture.record, slot, guard)
        self.assertTrue(os.path.samestat(original_info, archive.stat()))
        self.assertTrue(os.path.samestat(guard_info, live.stat()))
        self.assertEqual(archive.read_bytes(), b"fixture stale WAL")
        self.assertEqual(live.read_bytes(), b"")
        self.assertEqual(self.fixture.journal.read(self.fixture.operation_id), result)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    @unittest.skipUnless(os.name == "nt", "Windows held-file publication")
    def test_late_collision_leaves_the_unknown_file_guard_and_checkpoint(self):
        slot = SidecarSlot.OPERATIONS_WAL
        live = slot.installed(self.fixture.root)
        staged = slot.staged(self.directory)
        self.custody.bind(self.fixture.operation_id)
        move = WindowsFileRename.move_without_replacement

        def insert_conflict(handle, destination):
            self.assertEqual(destination, live)
            live.write_bytes(b"late file")
            return move(handle, destination)

        with (
            WindowsFileAccess.open(staged, allow_rename=True) as guard,
            patch.object(
                WindowsFileRename,
                "move_without_replacement",
                side_effect=insert_conflict,
            ),
            self.assertRaises(MaintenanceError),
        ):
            self.custody.publish_guard(self.fixture.record, slot, guard)
        self.assertEqual(live.read_bytes(), b"late file")
        self.assertEqual(staged.read_bytes(), b"")
        self.assertFalse(slot.archived(self.directory).exists())
        self.assertEqual(
            self.fixture.journal.read(self.fixture.operation_id), self.fixture.record
        )

    @unittest.skipUnless(os.name == "nt", "Windows held-file recovery")
    def test_operator_recovers_only_the_next_exact_guard(self):
        fixture = self.fixture
        operation = fixture.operation_id
        maintenance = MaintenanceInspection(fixture.root)
        wal = SidecarSlot.OPERATIONS_WAL
        shm = SidecarSlot.OPERATIONS_SHM
        live = wal.installed(fixture.root)
        archive = wal.archived(self.directory)
        staged = wal.staged(self.directory)
        live.write_bytes(b"fixture original")
        original_info = live.stat()
        guard_info = staged.stat()
        self.custody.bind(operation)
        with self.assertRaises(MaintenanceError):
            maintenance.recover_sidecar(operation, wal)
        self.assertEqual(live.read_bytes(), b"fixture original")

        live.rename(archive)
        live.touch()
        with self.assertRaises(MaintenanceError):
            maintenance.recover_sidecar(operation, wal)
        self.assertEqual(fixture.journal.read(operation), fixture.record)
        live.unlink()
        shm.staged(self.directory).rename(shm.installed(fixture.root))
        with self.assertRaises(MaintenanceError):
            maintenance.recover_sidecar(operation, wal)
        shm.installed(fixture.root).rename(shm.staged(self.directory))
        self.assertIs(
            maintenance.recover_sidecar(operation, wal),
            MaintenancePhase.OPERATIONS_WAL_ARCHIVED,
        )
        self.assertTrue(os.path.samestat(guard_info, live.stat()))
        self.assertTrue(os.path.samestat(original_info, archive.stat()))
        self.assertEqual(archive.read_bytes(), b"fixture original")
        self.assertFalse(staged.exists())
        with self.assertRaises(MaintenanceError):
            maintenance.recover_sidecar(operation, wal)

        shm_stage = shm.staged(self.directory)
        shm_live = shm.installed(fixture.root)
        shm_stage.rename(shm_live)
        moved = shm_live.stat()
        self.assertIs(
            maintenance.recover_sidecar(operation, shm),
            MaintenancePhase.OPERATIONS_SHM_ARCHIVED,
        )
        self.assertTrue(os.path.samestat(moved, shm_live.stat()))
        self.assertEqual(shm_live.stat().st_mtime_ns, moved.st_mtime_ns)

        fixture.record = fixture.journal.read(operation)
        maintenance.recover_sidecar(operation, SidecarSlot.OPERATIONS_JOURNAL)
        fixture.record = fixture.journal.read(operation)
        fixture._advance(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING)
        fixture.operations.rename(fixture.destination)
        fixture._advance(MaintenancePhase.OPERATIONS_PUBLISHED)
        protected = (fixture.identity, fixture.destination, fixture.root / PENDING_NAME)
        before = {path: (path.stat().st_ino, path.read_bytes()) for path in protected}
        self.assertIs(
            maintenance.recover_sidecar(operation, SidecarSlot.IDENTITY_WAL),
            MaintenancePhase.IDENTITY_WAL_ARCHIVED,
        )
        self.assertEqual(
            {path: (path.stat().st_ino, path.read_bytes()) for path in protected},
            before,
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(fixture.root)
