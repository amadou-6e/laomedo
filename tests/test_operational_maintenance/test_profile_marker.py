"""Verify durable legacy-launch marker transitions using disposable state."""

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from laomedo.integrations.langflow.local_profiles.models import (
    CatalogProfileMarker,
    ProfileRuntimeMarker,
)
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenancePhase,
    ProfileMarkerState,
)
from laomedo.integrations.langflow.operational_storage.maintenance.profile_marker import (
    ProfileMarkerTransition,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    ORIGINAL_PROFILE_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)
from test_operational_maintenance import test_recovery


class ProfileMarkerTransitionTests(unittest.TestCase):
    """Run the production transition against a fresh staged operation."""

    def setUp(self):
        fixture = test_recovery.DatabaseRecoveryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.transition = ProfileMarkerTransition(fixture.journal)
        self.marker = fixture.root / PROFILE_RUNTIME_MARKER_NAME
        self.original = b'\xef\xbb\xbf{ "purpose":"laomedo-local-profiles", "version":1, "port":17867 }\n'
        self.marker.write_bytes(self.original)
        self.archive = fixture.manifest.with_name(ORIGINAL_PROFILE_MARKER_NAME)
        self.key = fixture.identity.with_name("secret_key")
        self.key.write_bytes(b"synthetic fixture")
        fixture._write_manifest()

    def test_refuses_a_key_replaced_after_preparation_before_archiving(self):
        saved = self.key.with_suffix(".fixture-original")
        self.key.rename(saved)
        self.key.write_bytes(saved.read_bytes())
        with self.assertRaises(MaintenanceError):
            self.transition.publish(self.fixture.operation_id)
        self.assertFalse(self.archive.exists())
        self.assertEqual(self.marker.read_bytes(), self.original)

    def test_refuses_a_preparation_from_a_different_profile_origin(self):
        self.marker.write_bytes(self.original.replace(b"17867", b"17868"))
        with self.assertRaises(MaintenanceError):
            self.transition.publish(self.fixture.operation_id)
        self.assertFalse(self.archive.exists())

    def test_publishes_marker_and_keeps_origin_and_archive(self):
        operation = self.fixture.operation_id
        before = self.fixture.identity.read_bytes()
        self.assertEqual(
            self.transition.observe(operation), ProfileMarkerState.ORIGINAL
        )
        self.assertEqual(
            self.transition.publish(operation),
            ProfileMarkerState.CATALOG_MARKER_PUBLISHED,
        )
        self.assertEqual(self.archive.read_bytes(), self.original)
        self.assertEqual(
            CatalogProfileMarker.model_validate_json(self.marker.read_bytes()).port,
            17867,
        )
        with self.assertRaises(ValidationError):
            ProfileRuntimeMarker.model_validate_json(self.marker.read_bytes())
        self.assertEqual(self.fixture.identity.read_bytes(), before)
        self.assertEqual(self.key.read_bytes(), b"synthetic fixture")
        self.assertEqual(
            self.transition.observe(operation),
            ProfileMarkerState.CATALOG_MARKER_PUBLISHED,
        )
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_interrupted_publication_keeps_archive_and_refuses_automatic_replay(self):
        operation = self.fixture.operation_id
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.profile_marker.publish_record",
            side_effect=OSError,
        ):
            with self.assertRaises(MaintenanceError):
                self.transition.publish(operation)
        self.assertEqual(self.marker.read_bytes(), self.original)
        self.assertEqual(self.archive.read_bytes(), self.original)
        self.assertEqual(
            self.transition.observe(operation), ProfileMarkerState.ORIGINAL_ARCHIVED
        )
        with self.assertRaises(MaintenanceError):
            self.transition.publish(operation)
        with self.assertRaises(MaintenanceError):
            assert_startable(self.fixture.root)

    def test_refuses_unbound_or_late_marker_publication(self):
        operation = self.fixture.operation_id
        manifest = self.fixture.manifest.read_bytes()
        self.fixture.manifest.write_bytes(b"unbound")
        with self.assertRaises(MaintenanceError):
            self.transition.publish(operation)
        self.fixture.manifest.write_bytes(manifest)
        self.transition.publish(operation)
        published = self.marker.read_bytes()
        self.fixture._advance(MaintenancePhase.OPERATIONS_WAL_ARCHIVED)
        with self.assertRaises(MaintenanceError):
            self.transition.publish(operation)
        self.assertEqual(self.archive.read_bytes(), self.original)
        self.assertEqual(self.marker.read_bytes(), published)

    def test_journal_requires_the_fence_to_publish_and_to_remain_in_place(self):
        fixture = self.fixture
        before = fixture.identity.read_bytes()
        with self.assertRaises(MaintenanceError):
            fixture.journal.advance(
                fixture.record, MaintenancePhase.OPERATIONS_WAL_ARCHIVED
            )
        self.assertEqual(fixture.journal.read(fixture.operation_id), fixture.record)
        self.transition.publish(fixture.operation_id)
        fixture._advance(MaintenancePhase.OPERATIONS_WAL_ARCHIVED)
        self.marker.write_bytes(self.original)
        with self.assertRaises(MaintenanceError):
            fixture.journal.advance(
                fixture.record, MaintenancePhase.OPERATIONS_SHM_ARCHIVED
            )
        self.assertEqual(fixture.journal.read(fixture.operation_id), fixture.record)
        self.assertEqual(fixture.identity.read_bytes(), before)

    def test_refuses_changed_marker_or_incomplete_archive(self):
        operation = self.fixture.operation_id
        self.archive.write_bytes(b"incomplete")
        with self.assertRaises(MaintenanceError):
            self.transition.observe(operation)
        self.archive.unlink()
        self.transition.publish(operation)
        self.marker.write_bytes(self.marker.read_bytes().replace(b"17867", b"17868"))
        with self.assertRaises(MaintenanceError):
            self.transition.observe(operation)
