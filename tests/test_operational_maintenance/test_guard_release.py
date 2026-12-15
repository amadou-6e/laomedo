"""Verify exact stopped guard release evidence without moving files in production."""

from contextlib import ExitStack, contextmanager
import os
import unittest

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.guard_release import (
    GuardRelease,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenancePhase,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    GUARD_RELEASE_INTENT_NAME,
    SIDECAR_MANIFEST_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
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
)
from test_operational_maintenance import test_profile_marker


class GuardReleaseTests(unittest.TestCase):
    def setUp(self):
        test = test_profile_marker.ProfileMarkerTransitionTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        self.test = test
        self.fixture = test.fixture
        self.directory = self.fixture.manifest.parent
        self.operation = self.fixture.operation_id
        self.release = GuardRelease(self.fixture.journal)
        test.transition.publish(self.operation)
        for slot in SidecarSlot:
            slot.staged(self.directory).touch()
        SidecarCustody(self.fixture.journal).bind(self.operation)
        for slot in SidecarSlot:
            slot.staged(self.directory).rename(slot.installed(self.fixture.root))
        self.fixture.operations.rename(self.fixture.destination)
        self.fixture.identity.write_bytes(self.fixture.stage.read_bytes())
        self.fixture._advance(MaintenancePhase.IDENTITY_REWRITTEN)

    @contextmanager
    def _held_pair(self):
        with (
            self.fixture.identity.open("rb") as identity,
            self.fixture.destination.open("rb") as operations,
        ):
            yield identity, operations

    def test_partial_release_reports_exact_positions_and_keeps_startup_blocked(self):
        first = SidecarSlot.OPERATIONS_WAL
        with self._held_pair() as pair:
            self.release.record(self.operation, *pair)
            first.installed(self.fixture.root).rename(first.released(self.directory))
            report = self.release.observe(self.operation, *pair)
            with self.assertRaises(MaintenanceError):
                self.fixture.journal.verify_released(self.fixture.record, *pair)
        self.assertEqual(self.fixture.journal.read(self.operation), self.fixture.record)
        self.assertIs(report.placements[first], SidecarPlacement.GUARD_RELEASED)
        self.assertEqual(
            len(
                [
                    value
                    for value in report.placements.values()
                    if value is SidecarPlacement.GUARD_LIVE
                ]
            ),
            5,
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_release_without_prior_intent_is_not_adopted(self):
        slot = SidecarSlot.IDENTITY_WAL
        slot.installed(self.fixture.root).rename(slot.released(self.directory))
        with self._held_pair() as pair:
            with self.assertRaises(MaintenanceError):
                self.release.observe(self.operation, *pair)
            with self.assertRaises(MaintenanceError):
                self.release.record(self.operation, *pair)
        self.assertTrue(slot.released(self.directory).is_file())

    def test_same_file_content_change_refuses_record_and_observation(self):
        with self._held_pair() as pair:
            self.release.record(self.operation, *pair)
        self.fixture.identity.write_bytes(b"partial")
        with self._held_pair() as pair, self.assertRaises(MaintenanceError):
            self.release.observe(self.operation, *pair)
        self.assertEqual(self.fixture.identity.read_bytes(), b"partial")

    def test_all_guards_released_still_requires_a_valid_sqlite_pair(self):
        with self._held_pair() as pair:
            self.release.record(self.operation, *pair)
            for slot in SidecarSlot:
                slot.installed(self.fixture.root).rename(slot.released(self.directory))
            self.assertTrue(
                all(
                    state is SidecarPlacement.GUARD_RELEASED
                    for state in self.release.observe(
                        self.operation, *pair
                    ).placements.values()
                )
            )
            with self.assertRaises(MaintenanceError):
                self.fixture.journal.verify_released(self.fixture.record, *pair)
        self.assertEqual(self.fixture.journal.read(self.operation), self.fixture.record)

    def test_modified_signing_key_and_reencoded_manifest_each_refuse(self):
        with self._held_pair() as pair:
            self.release.record(self.operation, *pair)
        original_key = self.test.key.read_bytes()
        self.test.key.write_bytes(b"synthetic changed")
        with self._held_pair() as pair, self.assertRaises(MaintenanceError):
            self.release.observe(self.operation, *pair)
        self.test.key.write_bytes(original_key)
        manifest = self.directory / SIDECAR_MANIFEST_NAME
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        with self._held_pair() as pair, self.assertRaises(MaintenanceError):
            self.release.observe(self.operation, *pair)

    @unittest.skipUnless(os.name == "nt", "Windows held guard release")
    def test_release_checks_all_held_ids_before_intent_and_refuses_replay(self):
        first, second = SidecarSlot.OPERATIONS_WAL, SidecarSlot.OPERATIONS_SHM
        intent = self.directory / GUARD_RELEASE_INTENT_NAME
        with ExitStack() as held:
            identity = held.enter_context(WindowsFileAccess.open(self.fixture.identity))
            operations = held.enter_context(
                WindowsFileAccess.open(self.fixture.destination)
            )
            guards = {
                slot: held.enter_context(
                    WindowsFileAccess.open(
                        slot.installed(self.fixture.root), allow_rename=True
                    )
                )
                for slot in SidecarSlot
            }
            with self.assertRaises(MaintenanceError):
                self.release.release_all(
                    self.fixture.record,
                    identity,
                    operations,
                    {**guards, first: guards[second]},
                )
            self.assertFalse(intent.exists())
            self.release.release_all(self.fixture.record, identity, operations, guards)
            observation = self.release.observe(self.operation, identity, operations)
            self.assertEqual(
                set(observation.placements.values()), {SidecarPlacement.GUARD_RELEASED}
            )
            previous = intent.read_bytes()
            with self.assertRaises(MaintenanceError):
                self.release.release_all(
                    self.fixture.record, identity, operations, guards
                )
            self.assertEqual(intent.read_bytes(), previous)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)
