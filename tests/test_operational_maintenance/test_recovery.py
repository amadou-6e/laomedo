"""Verify stopped recovery using owned files and the real maintenance journal."""

from contextlib import ExitStack
from importlib.util import find_spec
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import prepare_private_directory
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    IdentityRecoveryState,
    IdentityRewriteMethod,
    MaintenancePhase,
    OperationsRecoveryState,
    PreparationOrigin,
    PreparedDatabases,
    ProfileMarkerState,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.recovery import (
    DatabaseRecovery,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    BACKUP_NAME,
    DIRECTORY_NAME,
    IDENTITY_STAGE_NAME,
    OPERATIONS_STAGE_NAME,
    PENDING_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)


class DatabaseRecoveryTests(unittest.TestCase):
    """Keep retained files distinct and permit only fixture-authored changes."""

    def setUp(self):
        if os.name == "nt" and find_spec("win32api") is None:
            self.skipTest("Install the runner extra for Windows ACL/journal operations")
        temporary = TemporaryDirectory(prefix="laomedo-recovery-test-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "state"
        self.root = root
        policy = DirectoryPermissionPolicy.from_host(deadline=time.monotonic() + 120)
        prepare_private_directory(root, policy=policy)
        self.journal = MaintenanceJournal(root, policy)
        self.operation_id = uuid4()
        self.record = self.journal.begin(self.operation_id)
        directory = root / DIRECTORY_NAME / str(self.operation_id)
        self.identity = root / "langflow" / "flow.db"
        self.identity.parent.mkdir()
        self.destination = root / "operations" / "flow.db"
        self.destination.parent.mkdir()
        self.backup = directory / BACKUP_NAME
        self.stage = directory / IDENTITY_STAGE_NAME
        self.operations = directory / OPERATIONS_STAGE_NAME
        self.manifest = directory / PREPARATION_MANIFEST_NAME
        self.identity.write_bytes(b"aaaabb")
        self.backup.write_bytes(b"aaaabb")
        self.stage.write_bytes(b"xyzccc")
        self.operations.write_bytes(b"operations fixture")
        (root / PROFILE_RUNTIME_MARKER_NAME).write_text(
            '{"purpose":"laomedo-local-profiles","version":1,"port":17867}',
            encoding="utf-8",
        )
        self.identity.with_name("secret_key").write_bytes(b"synthetic fixture")
        self._write_manifest()
        self._advance(MaintenancePhase.STAGED)

    def _write_manifest(self, method=IdentityRewriteMethod.OVERWRITE):
        with ExitStack() as stack:
            source, backup, identity, operations = (
                ColdDatabaseBackup.measure(stack.enter_context(path.open("rb")))
                for path in (self.identity, self.backup, self.stage, self.operations)
            )
        manifest = PreparedDatabases(
            version=2,
            operation_id=self.operation_id,
            source=source,
            backup=backup,
            identity=identity,
            operations=operations,
            identity_rewrite_method=method,
        )
        self.manifest.write_text(manifest.model_dump_json(), encoding="utf-8")
        origin = PreparationOrigin(
            version=manifest.version,
            operation_id=manifest.operation_id,
            source=source,
            profile_marker=ColdDatabaseBackup.measure_named(
                self.root / PROFILE_RUNTIME_MARKER_NAME
            ),
            signing_key=ColdDatabaseBackup.measure_named(
                self.identity.with_name("secret_key")
            ),
        )
        self.manifest.with_name(PREPARATION_ORIGIN_NAME).write_text(
            origin.model_dump_json(), encoding="utf-8"
        )

    def _advance(self, last):
        phases = tuple(MaintenancePhase)
        for phase in phases[
            phases.index(self.record.phase) + 1 : phases.index(last) + 1
        ]:
            if phase is MaintenancePhase.OPERATIONS_WAL_ARCHIVED:
                fence = ProfileMarkerTransition(self.journal)
                if fence.observe(self.operation_id) is ProfileMarkerState.ORIGINAL:
                    fence.publish(self.operation_id)
            self.record = self.journal.advance(self.record, phase)

    def _observe(self, *, published=False):
        with ExitStack() as stack:
            identity = stack.enter_context(self.identity.open("rb"))
            operations = (
                stack.enter_context(self.destination.open("rb")) if published else None
            )
            result = DatabaseRecovery(self.journal).observe(
                self.operation_id, identity, operations
            )
            self.assertFalse(identity.closed)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)
        self.assertEqual(self.journal.read(self.operation_id), self.record)
        return result

    def test_exact_staged_pair_before_publication(self):
        observation = self._observe()
        self.assertEqual(observation.identity, IdentityRecoveryState.ORIGINAL)
        self.assertEqual(observation.operations, OperationsRecoveryState.STAGED)

    def test_renamed_operations_ahead_of_checkpoint(self):
        self._advance(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING)
        self.operations.rename(self.destination)
        observation = self._observe(published=True)
        self.assertEqual(observation.identity, IdentityRecoveryState.ORIGINAL)
        self.assertEqual(observation.operations, OperationsRecoveryState.PUBLISHED)

    def _prepare_guarded_publication(self):
        directory = self.manifest.parent
        ProfileMarkerTransition(self.journal).publish(self.operation_id)
        for slot in SidecarSlot:
            slot.staged(directory).touch()
        SidecarCustody(self.journal).bind(self.operation_id)
        for slot in (
            SidecarSlot.OPERATIONS_WAL,
            SidecarSlot.OPERATIONS_SHM,
            SidecarSlot.OPERATIONS_JOURNAL,
        ):
            slot.staged(directory).rename(slot.installed(self.root))
        self._advance(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING)

    def test_guarded_publication_distinguishes_locations_and_refuses_early_identity_moves(
        self,
    ):
        directory = self.manifest.parent
        original_slot = SidecarSlot.IDENTITY_JOURNAL
        original = original_slot.installed(self.root)
        original.write_bytes(b"fixture legacy auxiliary")
        self._prepare_guarded_publication()
        recovery = DatabaseRecovery(self.journal)
        with self.identity.open("rb") as identity:
            report = recovery.observe_publication(self.operation_id, identity, None)
            self.assertIs(report.operations, OperationsRecoveryState.STAGED)
            self.assertIs(report.identity, IdentityRecoveryState.ORIGINAL)
            with self.operations.open("rb") as staged:
                report = recovery.observe_publication(
                    self.operation_id, identity, None, staged_operations=staged
                )
                self.assertIs(report.operations, OperationsRecoveryState.STAGED)
                self.assertFalse(staged.closed)
            self.operations.rename(self.destination)
            with self.destination.open("rb") as operations:
                report = recovery.observe_publication(
                    self.operation_id, identity, operations
                )
                self.assertIs(report.operations, OperationsRecoveryState.PUBLISHED)
                self.assertIs(report.identity, IdentityRecoveryState.ORIGINAL)
                original.rename(original_slot.archived(directory))
                with self.assertRaises(MaintenanceError):
                    recovery.observe_publication(
                        self.operation_id, identity, operations
                    )
        self.assertEqual(self.journal.read(self.operation_id), self.record)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    @unittest.skipUnless(os.name == "nt", "Requires Windows file custody")
    def test_record_publication_advances_only_the_exact_completed_move(self):
        self._prepare_guarded_publication()
        inspection = MaintenanceInspection(self.root)
        payload = self.operations.read_bytes()
        marker = self.root / PENDING_NAME
        with self.assertRaises(MaintenanceError):
            inspection.record_publication(self.operation_id)
        self.destination.write_bytes(payload)
        with self.assertRaises(MaintenanceError):
            inspection.record_publication(self.operation_id)
        self.assertEqual(self.journal.read(self.operation_id), self.record)
        self.assertEqual(self.operations.read_bytes(), payload)
        self.assertEqual(self.destination.read_bytes(), payload)
        self.destination.unlink()
        self.operations.rename(self.destination)
        paths = (self.identity, self.destination, marker)
        before = {
            path: (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
            for path in paths
        }
        self.assertIs(
            inspection.record_publication(self.operation_id),
            MaintenancePhase.OPERATIONS_PUBLISHED,
        )
        self.assertEqual(
            self.journal.read(self.operation_id).phase,
            MaintenancePhase.OPERATIONS_PUBLISHED,
        )
        for path, state in before.items():
            self.assertEqual(
                (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes()), state
            )
        with self.assertRaises(MaintenanceError):
            inspection.record_publication(self.operation_id)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.root)

    def test_identity_readback_observes_partial_unrecognized_and_complete(self):
        self.operations.rename(self.destination)
        self._advance(MaintenancePhase.IDENTITY_REWRITE_PENDING)
        for payload, expected in (
            (
                b"xyzabb",
                IdentityRecoveryState.POSSIBLE_PARTIAL_REWRITE,
            ),
            (b"xazabb", IdentityRecoveryState.UNRECOGNIZED),
            (b"", IdentityRecoveryState.UNRECOGNIZED),
            (b"xyzccc", IdentityRecoveryState.COMPLETE),
        ):
            with self.subTest(expected=expected):
                self.identity.write_bytes(payload)
                observation = self._observe(published=True)
                self.assertEqual(observation.identity, expected)
                self.assertEqual(self.identity.read_bytes(), payload)

    def test_identity_and_stage_may_have_identical_contents(self):
        self.stage.write_bytes(self.identity.read_bytes())
        self._write_manifest()
        self.assertEqual(
            self._observe().identity, IdentityRecoveryState.ORIGINAL_AND_COMPLETE
        )

    def test_truncate_and_copy_reports_only_short_exact_prefixes(self):
        self._write_manifest(IdentityRewriteMethod.TRUNCATE_AND_COPY)
        self.operations.rename(self.destination)
        self._advance(MaintenancePhase.IDENTITY_REWRITE_PENDING)
        for payload, expected in (
            (b"", IdentityRecoveryState.POSSIBLE_INTERRUPTED_TRUNCATION),
            (b"xyzc", IdentityRecoveryState.POSSIBLE_INTERRUPTED_TRUNCATION),
            (b"xyzabb", IdentityRecoveryState.UNRECOGNIZED),
            (b"xyzccc-tail", IdentityRecoveryState.UNRECOGNIZED),
            (b"xyzccc", IdentityRecoveryState.COMPLETE),
        ):
            with self.subTest(payload=payload):
                self.identity.write_bytes(payload)
                self.assertEqual(self._observe(published=True).identity, expected)
                self.assertEqual(self.identity.read_bytes(), payload)

    def test_empty_truncate_and_copy_before_rewrite_pending_refuses(self):
        self._write_manifest(IdentityRewriteMethod.TRUNCATE_AND_COPY)
        self.operations.rename(self.destination)
        self._advance(MaintenancePhase.OPERATIONS_PUBLISHED)
        self.identity.write_bytes(b"")
        with self.assertRaises(MaintenanceError):
            self._observe(published=True)

    def test_completed_rewrite_phase_requires_complete_identity_bytes(self):
        self.operations.rename(self.destination)
        self._advance(MaintenancePhase.IDENTITY_REWRITTEN)
        for payload in (b"aaaabb", b"xyzabb", b"xazabb", b""):
            with self.subTest(payload=payload):
                self.identity.write_bytes(payload)
                with self.assertRaises(MaintenanceError):
                    self._observe(published=True)
                self.assertEqual(self.identity.read_bytes(), payload)
        self.identity.write_bytes(b"xyzccc")
        self.assertEqual(
            self._observe(published=True).identity, IdentityRecoveryState.COMPLETE
        )

    def test_sidecar_and_modified_backup_each_refuse(self):
        sidecar = self.identity.with_suffix(".db-wal")
        sidecar.touch()
        with self.assertRaises(MaintenanceError):
            self._observe()
        sidecar.unlink()
        self.backup.write_bytes(b"changed")
        with self.assertRaises(MaintenanceError):
            self._observe()

    def test_operations_cannot_appear_early_or_be_replaced(self):
        self.operations.rename(self.destination)
        with self.assertRaises(MaintenanceError):
            self._observe(published=True)
        self._advance(MaintenancePhase.OPERATIONS_PUBLICATION_PENDING)
        self.destination.rename(self.destination.with_suffix(".retained"))
        self.destination.write_bytes(b"operations fixture")
        with self.assertRaises(MaintenanceError):
            self._observe(published=True)
