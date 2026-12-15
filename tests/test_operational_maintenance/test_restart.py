"""Verify catalog-broker restart admission for a completed disposable pair."""

from contextlib import closing
import os
import sqlite3
import sys
import unittest
from uuid import uuid4

from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.guard_release import (
    GuardRelease,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    IdentityRewriteMethod,
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    GUARD_RELEASE_INTENT_NAME,
    PENDING_NAME,
    RELEASED_INTENT_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarSlot,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecars import (
    SidecarCustody,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    OPERATIONAL_TABLES,
)
from test_operational_maintenance import test_profile_marker


@unittest.skipUnless(sys.platform == "win32", "Native Windows catalog broker")
class CatalogRestartAdmissionTests(unittest.TestCase):
    """Run the actual startup admission against controlled completed records."""

    def setUp(self):
        test = test_profile_marker.ProfileMarkerTransitionTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        self.test = test
        self.fixture = test.fixture
        root = self.fixture.root
        for path, statements in (
            (
                self.fixture.identity,
                (
                    'CREATE TABLE "user" (id INTEGER PRIMARY KEY)',
                    "CREATE TABLE alembic_version (version_num TEXT)",
                    "CREATE TABLE flow (id INTEGER PRIMARY KEY)",
                ),
            ),
            (
                self.fixture.operations,
                tuple(
                    f'CREATE TABLE "{name}" (id INTEGER PRIMARY KEY)'
                    for name in sorted(OPERATIONAL_TABLES)
                ),
            ),
        ):
            path.write_bytes(b"")
            with closing(sqlite3.connect(path)) as database, database:
                for statement in statements:
                    database.execute(statement)
        self.fixture.backup.write_bytes(self.fixture.identity.read_bytes())
        self.fixture.stage.write_bytes(self.fixture.identity.read_bytes())
        self.fixture._write_manifest(IdentityRewriteMethod.TRUNCATE_AND_COPY)
        test.transition.publish(self.fixture.operation_id)
        directory = self.fixture.manifest.parent
        for slot in SidecarSlot:
            slot.staged(directory).touch()
        SidecarCustody(self.fixture.journal).bind(self.fixture.operation_id)
        for slot in SidecarSlot:
            slot.staged(directory).rename(slot.installed(root))
        self.fixture.operations.rename(self.fixture.destination)
        assets = root.parent / "assets"
        assets.mkdir()
        (assets / "index.html").write_text("disposable frontend")
        (assets / "laomedo").mkdir()
        (assets / "laomedo" / "codex_agent.py").write_text("disposable component")
        lease = root.parent / "lease"
        lease.mkdir()
        self.settings = Settings(
            state=root,
            frontend=assets,
            components=assets,
            port=17867,
            private_connections=True,
            worker_image="sha256:" + "a" * 64,
            worker_lease_state=lease,
        )

    def _launcher(self):
        from laomedo.integrations.langflow.launch.broker import CatalogAppLauncher

        return CatalogAppLauncher(self.settings)

    def _complete_fixture(self, *, release=True, stop_at_verified=False):
        fixture = self.fixture
        fixture._advance(MaintenancePhase.IDENTITY_REWRITTEN)
        inspection = MaintenanceInspection(fixture.root)
        with (
            inspection._read_store("langflow") as identity,
            inspection._read_store("operations") as operations,
        ):
            with self.assertRaises(PermissionError):
                with fixture.identity.open("rb"):
                    self.fail(
                        "The identity store admitted another open during verification"
                    )
            GuardRelease(fixture.journal).record(
                fixture.operation_id, identity, operations
            )
            for slot in SidecarSlot:
                slot.installed(fixture.root).rename(
                    slot.released(fixture.manifest.parent)
                )
            fixture.record = fixture.journal.verify_released(
                fixture.record, identity, operations
            )
            self.assertIs(fixture.record.phase, MaintenancePhase.VERIFIED)
            self.assertFalse(any(fixture.manifest.parent.glob("verification-*")))
            with self.assertRaises(PermissionError), fixture.destination.open("rb"):
                self.fail("The operations store lost its exclusive handle")
            if not stop_at_verified:
                fixture._advance(MaintenancePhase.COMPLETED)
            with self.assertRaises(MaintenanceError):
                assert_startable(fixture.root)
        if release:
            pending = fixture.root / PENDING_NAME
            original = pending.stat()
            payload = pending.read_bytes()
            self.assertIs(
                inspection.release_startup(fixture.operation_id),
                MaintenancePhase.COMPLETED,
            )
            receipt = fixture.manifest.parent / RELEASED_INTENT_NAME
            self.assertTrue(os.path.samestat(original, receipt.stat()))
            self.assertEqual(receipt.read_bytes(), payload)
            self.assertFalse(pending.exists())

    def test_completed_pair_admits_and_can_restart_after_ordinary_activity(self):
        self._complete_fixture()
        launcher = self._launcher()
        launcher.admit_state()
        self.assertEqual(
            launcher.catalog_marker.operation_id, self.fixture.operation_id
        )
        with closing(sqlite3.connect(self.fixture.destination)) as database, database:
            database.execute("INSERT INTO flow VALUES (1)")
        launcher.admit_state()
        self.assertEqual(launcher.catalog_marker.port, 17867)

    def test_explicit_recovery_preserves_released_guard_and_pending_marker(self):
        fixture = self.fixture
        directory = fixture.manifest.parent
        inspection = MaintenanceInspection(fixture.root)
        first = SidecarSlot.OPERATIONS_WAL
        moved = first.released(directory)
        fixture._advance(MaintenancePhase.IDENTITY_REWRITTEN)
        with (
            inspection._read_store("langflow") as identity,
            inspection._read_store("operations") as operations,
        ):
            GuardRelease(fixture.journal).record(
                fixture.operation_id, identity, operations
            )
        first.installed(fixture.root).rename(moved)
        original_info = moved.stat()
        intent = (directory / GUARD_RELEASE_INTENT_NAME).read_bytes()
        self.assertIs(
            inspection.recover_release(fixture.operation_id), MaintenancePhase.COMPLETED
        )
        self.assertTrue(os.path.samestat(original_info, moved.stat()))
        self.assertEqual((directory / GUARD_RELEASE_INTENT_NAME).read_bytes(), intent)
        for slot in SidecarSlot:
            self.assertFalse(slot.installed(fixture.root).exists())
            self.assertEqual(slot.released(directory).read_bytes(), b"")
        with self.assertRaises(MaintenanceError):
            assert_startable(fixture.root)
        with self.assertRaises(MaintenanceError):
            inspection.recover_release(fixture.operation_id)

    def test_explicit_recovery_rechecks_verified_pair(self):
        self._complete_fixture(release=False, stop_at_verified=True)
        fixture = self.fixture
        inspection = MaintenanceInspection(fixture.root)
        content = fixture.destination.read_bytes()
        fixture.destination.write_bytes(b"fixture unknown database")
        with self.assertRaises(MaintenanceError):
            inspection.recover_release(fixture.operation_id)
        self.assertIs(
            inspection.status(fixture.operation_id), MaintenancePhase.VERIFIED
        )
        fixture.destination.write_bytes(content)
        self.assertIs(
            inspection.recover_release(fixture.operation_id), MaintenancePhase.COMPLETED
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(fixture.root)

    def test_recovery_refuses_missing_intent(self):
        fixture = self.fixture
        fixture._advance(MaintenancePhase.IDENTITY_REWRITTEN)
        with self.assertRaises(MaintenanceError):
            MaintenanceInspection(fixture.root).recover_release(fixture.operation_id)
        for slot in SidecarSlot:
            self.assertTrue(slot.installed(fixture.root).is_file())
            self.assertFalse(slot.released(fixture.manifest.parent).exists())

    def test_explicit_rewrite_recovery_refuses_unknown_bytes_and_repairs_a_bound_prefix(
        self,
    ):
        fixture = self.fixture
        fixture._advance(MaintenancePhase.IDENTITY_REWRITE_PENDING)
        operator = MaintenanceInspection(fixture.root)
        original_info = fixture.identity.stat()
        pending = fixture.root / PENDING_NAME
        pending_bytes = pending.read_bytes()
        target = fixture.stage.read_bytes()
        unexpected = b"fixture unrelated identity bytes"
        fixture.identity.write_bytes(unexpected)
        with self.assertRaises(MaintenanceError):
            operator.recover_rewrite(fixture.operation_id)
        self.assertEqual(fixture.identity.read_bytes(), unexpected)
        self.assertIs(
            operator.status(fixture.operation_id),
            MaintenancePhase.IDENTITY_REWRITE_PENDING,
        )
        fixture.identity.write_bytes(target[:100])
        self.assertIs(
            operator.recover_rewrite(fixture.operation_id), MaintenancePhase.COMPLETED
        )
        self.assertEqual(fixture.identity.read_bytes(), target)
        self.assertTrue(os.path.samestat(original_info, fixture.identity.stat()))
        self.assertEqual(pending.read_bytes(), pending_bytes)
        with self.assertRaises(MaintenanceError):
            assert_startable(fixture.root)

    def test_pending_or_unfinished_operation_refuses(self):
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()
        (self.fixture.root / PENDING_NAME).unlink()
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()

    def test_completed_operation_without_a_release_receipt_refuses(self):
        self._complete_fixture(release=False)
        (self.fixture.root / PENDING_NAME).unlink()
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()

    def test_release_refuses_wrong_operation_changed_pair_and_receipt_collision(self):
        self._complete_fixture(release=False)
        fixture = self.fixture
        inspection = MaintenanceInspection(fixture.root)
        pending = fixture.root / PENDING_NAME
        original = pending.read_bytes()
        receipt = fixture.manifest.parent / RELEASED_INTENT_NAME
        operation_bytes = fixture.destination.read_bytes()
        with self.assertRaises(MaintenanceError):
            inspection.release_startup(uuid4())
        fixture.destination.write_bytes(b"fixture changed operations")
        with self.assertRaises(MaintenanceError):
            inspection.release_startup(fixture.operation_id)
        fixture.destination.write_bytes(operation_bytes)
        receipt.write_bytes(b"unexpected receipt")
        with self.assertRaises(MaintenanceError):
            inspection.release_startup(fixture.operation_id)
        self.assertEqual(pending.read_bytes(), original)
        self.assertEqual(receipt.read_bytes(), b"unexpected receipt")
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()

    def test_repeat_release_and_replaced_receipt_refuse(self):
        self._complete_fixture()
        fixture = self.fixture
        inspection = MaintenanceInspection(fixture.root)
        with self.assertRaises(MaintenanceError):
            inspection.release_startup(fixture.operation_id)
        receipt = fixture.manifest.parent / RELEASED_INTENT_NAME
        receipt.write_text(f'{{"version":2,"operation_id":"{uuid4()}"}}')
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()

    def test_changed_signing_key_and_replaced_operations_store_refuse(self):
        self._complete_fixture()
        key_bytes = self.test.key.read_bytes()
        self.test.key.write_bytes(b"changed")
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()
        self.test.key.write_bytes(key_bytes)
        retained = self.fixture.destination.with_suffix(".retained")
        self.fixture.destination.rename(retained)
        self.fixture.destination.write_bytes(retained.read_bytes())
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()

    def test_co_located_operational_history_refuses(self):
        self._complete_fixture()
        with closing(sqlite3.connect(self.fixture.identity)) as database, database:
            database.execute("INSERT INTO flow VALUES (1)")
        with self.assertRaises(MaintenanceError):
            self._launcher().admit_state()
