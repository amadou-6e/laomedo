"""Current admission and plan contract of the candidate custody models."""

import pickle
import unittest

from pydantic import ValidationError

from custody.errors import CustodyRefused
from custody.models import (
    ArtifactObservation,
    ArtifactRole,
    CustodyManifest,
    FileIdentity,
    PublicationAction,
    StoreObservation,
    StoreRole,
)
from tests.custody_support.observations import (
    OPERATION_ID,
    absent,
    destination_store,
    directory,
    identity,
    manifest,
    present,
    source_store,
)


class FileIdentityTest(unittest.TestCase):
    def test_refuses_unknown_and_malformed_identifiers(self):
        for file_id in ("0" * 32, "A" * 32, "1" * 31, "-" + "1" * 31):
            with self.assertRaises(ValidationError):
                FileIdentity(volume=1, file_id=file_id)


class ArtifactObservationTest(unittest.TestCase):
    def test_absent_is_explicit_and_admitted(self):
        self.assertIsNone(absent(ArtifactRole.WAL).identity)

    def test_absent_with_attributes_is_inconsistent(self):
        with self.assertRaisesRegex(ValidationError, "absent_artifact_inconsistent"):
            ArtifactObservation(role=ArtifactRole.WAL, identity=None, exclusive=True)

    def test_present_refuses_reparse_alias_nonregular_and_shared(self):
        base = dict(role=ArtifactRole.MAIN, identity=identity(1), regular=True)
        cases = (
            (dict(links=1, exclusive=True, reparse=True), "artifact_unadmitted"),
            (dict(links=2, exclusive=True), "artifact_unadmitted"),
            (dict(links=1, exclusive=True, regular=False), "artifact_unadmitted"),
            (dict(links=1, exclusive=False), "artifact_not_excluded"),
        )
        for changes, code in cases:
            with self.subTest(code=code, changes=changes):
                with self.assertRaisesRegex(ValidationError, code):
                    ArtifactObservation(**{**base, **changes})


class DirectoryObservationTest(unittest.TestCase):
    def test_each_unproved_custody_condition_refuses(self):
        cases = (
            (dict(reparse=True), "directory_reparse"),
            (dict(local_fixed_ntfs=False), "volume_unsupported"),
            (dict(final_path_matches=False), "directory_moved"),
            # v1.8: sharing alone is not protection, but it is still required.
            (dict(delete_sharing_denied=False), "directory_not_held"),
            (dict(anchor=None, anchor_exclusive=False), "directory_unanchored"),
            (dict(anchor_exclusive=False), "directory_unanchored"),
            (dict(anchor=identity(5)), "identity_collision"),
            (dict(anchor=identity(1005, volume=8)), "volume_mismatch"),
        )
        for changes, code in cases:
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValidationError, code):
                    directory(5, **changes)


class StoreObservationTest(unittest.TestCase):
    def test_requires_exact_role_order(self):
        with self.assertRaisesRegex(ValidationError, "artifact_roles"):
            StoreObservation(
                store=StoreRole.IDENTITY,
                directory=directory(10),
                artifacts=(
                    present(ArtifactRole.MAIN, 11),
                    absent(ArtifactRole.SHM),
                    absent(ArtifactRole.WAL),
                ),
            )

    def test_refuses_sidecar_without_main(self):
        with self.assertRaisesRegex(ValidationError, "orphan_sidecar"):
            StoreObservation(
                store=StoreRole.OPERATIONS,
                directory=directory(20),
                artifacts=(
                    absent(ArtifactRole.MAIN),
                    present(ArtifactRole.WAL, 22),
                    absent(ArtifactRole.SHM),
                ),
            )

    def test_refuses_artifact_on_another_volume(self):
        with self.assertRaisesRegex(ValidationError, "volume_mismatch"):
            StoreObservation(
                store=StoreRole.IDENTITY,
                directory=directory(10),
                artifacts=(
                    present(ArtifactRole.MAIN, 11, volume=8),
                    absent(ArtifactRole.WAL),
                    absent(ArtifactRole.SHM),
                ),
            )


class CustodyManifestTest(unittest.TestCase):
    def test_admits_present_source_and_empty_destination(self):
        for wal, shm in ((True, True), (True, False), (False, False)):
            with self.subTest(wal=wal, shm=shm):
                manifest(wal, shm)

    def test_refuses_missing_source_main(self):
        empty = StoreObservation(
            store=StoreRole.IDENTITY,
            directory=directory(10),
            artifacts=tuple(absent(role) for role in ArtifactRole),
        )
        with self.assertRaisesRegex(ValidationError, "source_missing"):
            CustodyManifest(
                operation_id=OPERATION_ID,
                identity=empty,
                operations=destination_store(),
                maintenance=directory(30),
            )

    def test_never_adopts_an_occupied_destination(self):
        occupied = StoreObservation(
            store=StoreRole.OPERATIONS,
            directory=directory(20),
            artifacts=(
                present(ArtifactRole.MAIN, 21),
                absent(ArtifactRole.WAL),
                absent(ArtifactRole.SHM),
            ),
        )
        with self.assertRaisesRegex(ValidationError, "destination_occupied"):
            CustodyManifest(
                operation_id=OPERATION_ID,
                identity=source_store(),
                operations=occupied,
                maintenance=directory(30),
            )

    def test_refuses_swapped_store_roles(self):
        with self.assertRaisesRegex(ValidationError, "store_roles"):
            CustodyManifest(
                operation_id=OPERATION_ID,
                identity=destination_store(),
                operations=source_store(),
                maintenance=directory(30),
            )

    def test_refuses_aliased_objects(self):
        # The maintenance directory reported as the same object as the source dir.
        with self.assertRaisesRegex(ValidationError, "identity_collision"):
            CustodyManifest(
                operation_id=OPERATION_ID,
                identity=source_store(),
                operations=destination_store(),
                maintenance=directory(10),
            )

    def test_refuses_cross_volume_maintenance(self):
        other = directory(
            30, identity=identity(30, volume=8), anchor=identity(1030, volume=8)
        )
        with self.assertRaisesRegex(ValidationError, "volume_mismatch"):
            CustodyManifest(
                operation_id=OPERATION_ID,
                identity=source_store(),
                operations=destination_store(),
                maintenance=other,
            )

    def test_confirm_requires_exact_reobservation(self):
        admitted = manifest()
        admitted.confirm(manifest())
        changed = admitted.model_copy(update={"maintenance": directory(31)})
        with self.assertRaises(CustodyRefused):
            admitted.confirm(changed)


class PublicationPlanTest(unittest.TestCase):
    def test_phase_order_matches_production_journal_successors(self):
        # Values of MaintenancePhase at 7b4bebb5, between STAGED and VERIFIED.
        expected = [
            "operations_wal_archived",
            "operations_shm_archived",
            "operations_published",
            "identity_wal_archived",
            "identity_shm_archived",
            "identity_published",
        ]
        plan = manifest().publication_plan(identity(40), identity(41))
        self.assertEqual([step.phase.value for step in plan], expected)

    def test_destination_records_absent_sidecars_and_requires_absent_main(self):
        plan = manifest().publication_plan(identity(40), identity(41))
        self.assertEqual(
            [step.action for step in plan[:3]],
            [
                PublicationAction.CONFIRM_SIDECAR_ABSENT,
                PublicationAction.CONFIRM_SIDECAR_ABSENT,
                PublicationAction.PUBLISH_MAIN,
            ],
        )
        self.assertEqual(plan[2].moved, identity(41))
        self.assertIsNone(plan[2].replaced)
        self.assertEqual(plan[2].store_directory, identity(20))

    def test_source_archives_each_present_sidecar_before_its_main(self):
        plan = manifest(wal=True, shm=False).publication_plan(
            identity(40), identity(41)
        )
        archive, confirm, publish = plan[3:]
        self.assertEqual(archive.action, PublicationAction.ARCHIVE_SIDECAR)
        self.assertEqual(archive.moved, identity(12))
        self.assertEqual(archive.name, "flow.db-wal")
        self.assertEqual(archive.maintenance_directory, identity(30))
        self.assertEqual(confirm.action, PublicationAction.CONFIRM_SIDECAR_ABSENT)
        self.assertEqual(confirm.name, "flow.db-shm")
        self.assertEqual(publish.replaced, identity(11))
        self.assertEqual(publish.moved, identity(40))
        self.assertEqual(publish.store_directory, identity(10))

    def test_refuses_reused_or_cross_volume_stages(self):
        admitted = manifest()
        for stages in (
            (identity(40), identity(40)),
            (identity(11), identity(41)),
            (identity(40), identity(1030)),
            (identity(40), identity(41, volume=8)),
        ):
            with self.subTest(stages=stages):
                with self.assertRaises(CustodyRefused):
                    admitted.publication_plan(*stages)


class CustodyRefusedTest(unittest.TestCase):
    def test_exposes_only_fixed_code_and_round_trips(self):
        error = pickle.loads(pickle.dumps(CustodyRefused()))
        self.assertEqual(str(error), "operational_maintenance_refused")
        self.assertEqual(error.code, "operational_maintenance_refused")


if __name__ == "__main__":
    unittest.main()
