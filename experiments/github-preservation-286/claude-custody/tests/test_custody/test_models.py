"""Current admission and plan contract of the candidate custody models."""

import pickle
import unittest
from uuid import UUID

from pydantic import ValidationError

from custody.errors import CustodyRefused, CustodyTransportError
from custody.models import (
    ArtifactObservation,
    ArtifactRole,
    CustodyManifest,
    FileIdentity,
    JournalPhase,
    PublicationAction,
    PublicationStep,
    StoreObservation,
    StoreRole,
)
from tests.custody_support.fixtures import plan
from tests.custody_support.observations import (
    OPERATION_ID,
    absent,
    destination_store,
    directory,
    identity,
    maintenance,
    manifest,
    present,
    source_store,
    stage,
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
            # v1.9 protects only the directory its anchor keeps nonempty.
            (dict(anchor_parent=identity(99)), "anchor_misplaced"),
            (dict(anchor_parent=None), "anchor_misplaced"),
            (dict(anchor_name="other"), "anchor_misplaced"),
            (dict(anchor=identity(5), anchor_parent=identity(5)), "collision"),
            (dict(anchor=identity(1005, volume=8)), "volume_mismatch"),
        )
        for changes, code in cases:
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValidationError, code):
                    directory(5, "langflow", **changes)

    def test_refuses_relative_or_multi_component_names(self):
        for name in ("..", ".", "a\\b", "a/b", "C:x", ""):
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    directory(5, name)


class StoreObservationTest(unittest.TestCase):
    def store(self, artifacts, name="langflow"):
        return StoreObservation(
            store=StoreRole.IDENTITY,
            directory=directory(10, name),
            artifacts=artifacts,
        )

    def test_requires_fixed_directory_name(self):
        with self.assertRaisesRegex(ValidationError, "directory_name"):
            self.store(tuple(absent(role) for role in ArtifactRole), name="operations")

    def test_requires_exact_role_order(self):
        with self.assertRaisesRegex(ValidationError, "artifact_roles"):
            self.store(
                (
                    present(ArtifactRole.MAIN, 11),
                    absent(ArtifactRole.SHM),
                    absent(ArtifactRole.WAL),
                )
            )

    def test_refuses_sidecar_without_main(self):
        with self.assertRaisesRegex(ValidationError, "orphan_sidecar"):
            self.store(
                (
                    absent(ArtifactRole.MAIN),
                    present(ArtifactRole.WAL, 12),
                    absent(ArtifactRole.SHM),
                )
            )

    def test_refuses_artifact_on_another_volume(self):
        with self.assertRaisesRegex(ValidationError, "volume_mismatch"):
            self.store(
                (
                    present(ArtifactRole.MAIN, 11, volume=8),
                    absent(ArtifactRole.WAL),
                    absent(ArtifactRole.SHM),
                )
            )

    def test_refuses_aliased_objects_within_one_store(self):
        for aliased in (11, 10, 1010):
            with self.subTest(aliased=aliased):
                with self.assertRaisesRegex(ValidationError, "identity_collision"):
                    self.store(
                        (
                            present(ArtifactRole.MAIN, 11),
                            present(ArtifactRole.WAL, aliased),
                            absent(ArtifactRole.SHM),
                        )
                    )


class StageObservationTest(unittest.TestCase):
    def test_admits_held_stage_at_fixed_name(self):
        self.assertEqual(stage(StoreRole.IDENTITY, 40).name, "identity-flow.db.stage")

    def test_refuses_unadmitted_stage_reports(self):
        cases = (
            (dict(name="flow.db"), "stage_name"),
            (dict(name="operations-flow.db.stage"), "stage_name"),
            (dict(links=2), "stage_unadmitted"),
            (dict(reparse=True), "stage_unadmitted"),
            (dict(regular=False), "stage_unadmitted"),
            (dict(exclusive=False), "stage_not_excluded"),
            (dict(parent=identity(40)), "identity_collision"),
            (dict(parent=identity(30, volume=8)), "volume_mismatch"),
        )
        for changes, code in cases:
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValidationError, code):
                    stage(StoreRole.IDENTITY, 40, **changes)


class CustodyManifestTest(unittest.TestCase):
    def build(self, **changes):
        values = dict(
            operation_id=OPERATION_ID,
            identity=source_store(),
            operations=destination_store(),
            maintenance=maintenance(),
        )
        values.update(changes)
        return CustodyManifest(**values)

    def test_admits_present_source_and_empty_destination(self):
        for wal, shm in ((True, True), (True, False), (False, False)):
            with self.subTest(wal=wal, shm=shm):
                manifest(wal, shm)

    def test_binds_maintenance_directory_to_operation(self):
        other = maintenance(name=str(UUID(int=1)))
        with self.assertRaisesRegex(ValidationError, "operation_unbound"):
            self.build(maintenance=other)

    def test_refuses_missing_source_main(self):
        empty = StoreObservation(
            store=StoreRole.IDENTITY,
            directory=directory(10, "langflow"),
            artifacts=tuple(absent(role) for role in ArtifactRole),
        )
        with self.assertRaisesRegex(ValidationError, "source_missing"):
            self.build(identity=empty)

    def test_never_adopts_an_occupied_destination(self):
        occupied = StoreObservation(
            store=StoreRole.OPERATIONS,
            directory=directory(20, "operations"),
            artifacts=(
                present(ArtifactRole.MAIN, 21),
                absent(ArtifactRole.WAL),
                absent(ArtifactRole.SHM),
            ),
        )
        with self.assertRaisesRegex(ValidationError, "destination_occupied"):
            self.build(operations=occupied)

    def test_refuses_swapped_store_roles(self):
        with self.assertRaisesRegex(ValidationError, "store_roles"):
            self.build(identity=destination_store(), operations=source_store())

    def test_refuses_objects_aliased_across_stores(self):
        # The maintenance directory reported as the same object as the source dir.
        with self.assertRaisesRegex(ValidationError, "identity_collision"):
            self.build(maintenance=maintenance(10))

    def test_refuses_cross_volume_maintenance(self):
        other = maintenance(
            identity=identity(30, volume=8),
            anchor=identity(1030, volume=8),
            anchor_parent=identity(30, volume=8),
        )
        with self.assertRaisesRegex(ValidationError, "volume_mismatch"):
            self.build(maintenance=other)

    def test_confirm_requires_exact_reobservation(self):
        admitted = manifest()
        admitted.confirm(manifest())
        with self.assertRaises(CustodyRefused):
            admitted.confirm(manifest(wal=False))


class PublicationPlanTest(unittest.TestCase):
    def test_phase_order_matches_proposed_v2_journal_successors(self):
        # Proposed v2 phases between STAGED and VERIFIED (main-archive design).
        expected = [
            "operations_wal_archived",
            "operations_shm_archived",
            "operations_published",
            "identity_wal_archived",
            "identity_shm_archived",
            "identity_main_archived",
            "identity_published",
        ]
        self.assertEqual([step.phase.value for step in plan()], expected)
        phases = [phase.value for phase in JournalPhase]
        self.assertEqual(
            phases[phases.index("identity_shm_archived") :][:3],
            ["identity_shm_archived", "identity_main_archived", "identity_published"],
        )

    def test_requires_staged_journal_phase(self):
        admitted = manifest()
        for phase in JournalPhase:
            if phase is JournalPhase.STAGED:
                continue
            with self.subTest(phase=phase):
                with self.assertRaises(CustodyRefused):
                    admitted.publication_plan(
                        stage(StoreRole.IDENTITY, 40),
                        stage(StoreRole.OPERATIONS, 41),
                        phase,
                    )

    def test_destination_records_absent_sidecars_and_requires_absent_main(self):
        steps = plan()[:3]
        self.assertEqual(
            [step.action for step in steps],
            [
                PublicationAction.CONFIRM_SIDECAR_ABSENT,
                PublicationAction.CONFIRM_SIDECAR_ABSENT,
                PublicationAction.PUBLISH_MAIN,
            ],
        )
        self.assertEqual([s.maintenance_name for s in steps[:2]], [None, None])
        publish = steps[2]
        self.assertEqual(publish.moved, identity(41))
        self.assertIsNone(publish.replaced)
        self.assertEqual(publish.store_directory, identity(20))
        self.assertEqual(publish.maintenance_name, "operations-flow.db.stage")

    def test_source_archives_sidecars_then_main_then_publishes_without_replace(self):
        archive, confirm, archive_main, publish = plan(wal=True, shm=False)[3:]
        self.assertEqual(archive.action, PublicationAction.ARCHIVE_SIDECAR)
        self.assertEqual(archive.moved, identity(12))
        self.assertEqual(archive.name, "flow.db-wal")
        self.assertEqual(archive.maintenance_name, "identity-flow.db-wal.archived")
        self.assertEqual(archive.maintenance_directory, identity(30))
        self.assertEqual(confirm.action, PublicationAction.CONFIRM_SIDECAR_ABSENT)
        self.assertEqual(confirm.name, "flow.db-shm")
        self.assertEqual(archive_main.action, PublicationAction.ARCHIVE_MAIN)
        self.assertEqual(archive_main.moved, identity(11))
        self.assertEqual(archive_main.name, "flow.db")
        self.assertEqual(archive_main.maintenance_name, "identity-flow.db.archived")
        self.assertEqual(archive_main.store_directory, identity(10))
        self.assertIsNone(archive_main.replaced)
        self.assertEqual(publish.action, PublicationAction.PUBLISH_MAIN)
        self.assertIsNone(publish.replaced)
        self.assertEqual(publish.moved, identity(40))
        self.assertEqual(publish.maintenance_name, "identity-flow.db.stage")
        self.assertEqual(publish.store_directory, identity(10))

    def test_main_archive_name_is_identity_only(self):
        self.assertEqual(
            StoreRole.IDENTITY.archive_name(ArtifactRole.MAIN),
            "identity-flow.db.archived",
        )
        with self.assertRaises(CustodyRefused):
            StoreRole.OPERATIONS.archive_name(ArtifactRole.MAIN)

    def test_refuses_misplaced_reused_or_cross_volume_stages(self):
        admitted = manifest()
        cases = (
            (stage(StoreRole.IDENTITY, 40), stage(StoreRole.OPERATIONS, 40)),
            (stage(StoreRole.IDENTITY, 11), stage(StoreRole.OPERATIONS, 41)),
            (stage(StoreRole.IDENTITY, 40), stage(StoreRole.OPERATIONS, 1030)),
            (stage(StoreRole.OPERATIONS, 40), stage(StoreRole.OPERATIONS, 41)),
            (
                stage(StoreRole.IDENTITY, 40, parent=identity(10)),
                stage(StoreRole.OPERATIONS, 41),
            ),
            (
                stage(StoreRole.IDENTITY, 40),
                stage(
                    StoreRole.OPERATIONS,
                    41,
                    identity=identity(41, volume=8),
                    parent=identity(30, volume=8),
                ),
            ),
        )
        for stages in cases:
            with self.subTest(stages=stages):
                with self.assertRaises(CustodyRefused):
                    admitted.publication_plan(*stages, JournalPhase.STAGED)


class PublicationStepTest(unittest.TestCase):
    def rebuild(self, step, **changes):
        return PublicationStep(**{**dict(step), **changes})

    def test_every_planned_step_revalidates_standalone(self):
        for step in plan(wal=True, shm=False):
            with self.subTest(phase=step.phase):
                self.assertEqual(self.rebuild(step), step)

    def test_phase_table_binds_store_and_role(self):
        wal = plan()[0]  # operations WAL, absent.
        cases = (
            dict(phase=JournalPhase.IDENTITY_PUBLISHED),
            dict(phase=JournalPhase.STAGED),
            dict(phase=JournalPhase.OPERATIONS_SHM_ARCHIVED),
            dict(store=StoreRole.IDENTITY),
        )
        for changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValidationError, "step_phase"):
                    self.rebuild(wal, **changes)

    def test_phase_action_loopholes_are_refused(self):
        steps = plan(wal=True, shm=False)
        operations_wal, operations_shm, operations_publish = steps[:3]
        archive_main, identity_publish = steps[5:]
        sidecar_archive = dict(action=PublicationAction.ARCHIVE_SIDECAR)
        cases = {
            "publish_at_main_archive_phase": (
                archive_main,
                dict(action=PublicationAction.PUBLISH_MAIN),
            ),
            "main_archive_at_publish_phase": (
                identity_publish,
                dict(action=PublicationAction.ARCHIVE_MAIN),
            ),
            "main_archive_step_moved_to_publish_phase": (
                archive_main,
                dict(phase=JournalPhase.IDENTITY_PUBLISHED),
            ),
            "publish_step_moved_to_main_archive_phase": (
                identity_publish,
                dict(phase=JournalPhase.IDENTITY_MAIN_ARCHIVED),
            ),
            "main_archive_for_operations": (
                operations_publish,
                dict(action=PublicationAction.ARCHIVE_MAIN),
            ),
            "operations_wal_archive_ma7": (
                operations_wal,
                dict(
                    sidecar_archive,
                    moved=identity(22),
                    maintenance_name="operations-flow.db-wal.archived",
                ),
            ),
            "operations_shm_archive_ma7": (
                operations_shm,
                dict(
                    sidecar_archive,
                    moved=identity(23),
                    maintenance_name="operations-flow.db-shm.archived",
                ),
            ),
        }
        for label, (step, changes) in cases.items():
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValidationError, "step_phase"):
                    self.rebuild(step, **changes)

    def test_refuses_wrong_action_shape_and_names(self):
        archive, confirm, archive_main, publish = plan(wal=True, shm=False)[3:]
        cases = (
            (archive, dict(action=PublicationAction.CONFIRM_SIDECAR_ABSENT)),
            (confirm, dict(moved=identity(13))),
            (archive_main, dict(moved=None)),
            (publish, dict(moved=None)),
        )
        for step, changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValidationError, "step_inconsistent"):
                    self.rebuild(step, **changes)
        named = (
            (archive, dict(maintenance_name="identity-flow.db.stage")),
            (archive, dict(maintenance_name=None)),
            (confirm, dict(maintenance_name="identity-flow.db-shm.archived")),
            (archive_main, dict(maintenance_name="identity-flow.db.stage")),
            (archive_main, dict(maintenance_name=None)),
            (publish, dict(maintenance_name="identity-flow.db.archived")),
            (publish, dict(maintenance_name="operations-flow.db.stage")),
            (publish, dict(name="flow.db-wal")),
        )
        for step, changes in named:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValidationError, "step_name"):
                    self.rebuild(step, **changes)

    def test_no_effect_may_replace(self):
        steps = plan(wal=True, shm=False)
        for step in steps:
            if step.action is PublicationAction.CONFIRM_SIDECAR_ABSENT:
                continue
            with self.subTest(phase=step.phase):
                with self.assertRaisesRegex(ValidationError, "step_inconsistent"):
                    self.rebuild(step, replaced=identity(99))

    def test_refuses_aliased_directories_and_objects(self):
        archive, _, archive_main, publish = plan(wal=True, shm=False)[3:]
        for step in (archive_main, publish):
            with self.subTest(phase=step.phase):
                with self.assertRaisesRegex(ValidationError, "step_directories"):
                    self.rebuild(step, maintenance_directory=identity(10))
        cases = (
            (publish, dict(moved=identity(10))),
            (archive_main, dict(moved=identity(30))),
            (archive_main, dict(moved=identity(10))),
            (archive, dict(moved=identity(10))),
            (archive, dict(moved=identity(30))),
        )
        for step, changes in cases:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValidationError, "identity_collision"):
                    self.rebuild(step, **changes)

    def test_refuses_cross_volume_effect(self):
        archive_main, publish = plan()[5:]
        for step, moved in ((archive_main, 11), (publish, 40)):
            with self.subTest(phase=step.phase):
                with self.assertRaisesRegex(ValidationError, "volume_mismatch"):
                    self.rebuild(step, moved=identity(moved, volume=8))


class ErrorContractTest(unittest.TestCase):
    def test_refusals_expose_only_fixed_code_and_round_trip(self):
        for error_type in (CustodyRefused, CustodyTransportError):
            with self.subTest(error_type=error_type):
                error = pickle.loads(pickle.dumps(error_type()))
                self.assertIsInstance(error, error_type)
                self.assertEqual(error.code, "operational_maintenance_refused")
        self.assertEqual(str(CustodyRefused()), "operational_maintenance_refused")
        self.assertEqual(CustodyTransportError().args, ())
        self.assertTrue(issubclass(CustodyTransportError, OSError))


if __name__ == "__main__":
    unittest.main()
