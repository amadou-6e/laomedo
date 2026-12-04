"""PublicationRecord validation and expected(phase) against literal L1-L14 tables.

Expectations are written out by hand from the reconciliation design section 2;
they are never derived from expected() or a re-implementation of its deltas.
"""

import unittest
from uuid import UUID

from pydantic import ValidationError

from custody.errors import CustodyRefused
from custody.models import ExpectedLocation, JournalPhase, StoreRole
from tests.custody_support.observations import (
    identity,
    optional_identity,
    publication_record,
    stage,
)

N = None
PUBLICATION_PHASES = (
    "staged",
    "operations_wal_archived",
    "operations_shm_archived",
    "operations_published",
    "identity_wal_archived",
    "identity_shm_archived",
    "identity_published",
    "verified",
    "completed",
)
# Directories: identity store 10, operations store 20, maintenance 30.
LOCATIONS = (
    (10, "flow.db"),
    (10, "flow.db-wal"),
    (10, "flow.db-shm"),
    (20, "flow.db"),
    (20, "flow.db-wal"),
    (20, "flow.db-shm"),
    (30, "identity-flow.db.stage"),
    (30, "operations-flow.db.stage"),
    (30, "identity-flow.db-wal.archived"),
    (30, "identity-flow.db-shm.archived"),
    (30, "operations-flow.db-wal.archived"),
    (30, "operations-flow.db-shm.archived"),
    (30, "publication.json"),
    (30, "publication.json.pending"),
)
# Objects: M 11, W 12, S 13, identity stage 40, operations stage 41, R 50.
# Columns L1..L14, one row per phase in PUBLICATION_PHASES order.
SCENARIOS = {
    (True, True): (
        (11, 12, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, 13, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, 13, 41, N, N, 40, N, 12, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, 12, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, 13, N, N, 50, N),
    ),
    (True, False): (
        (11, 12, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, 12, N, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, 12, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, 12, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, 12, N, N, N, 50, N),
    ),
    (False, False): (
        (11, N, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, N, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, N, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, N, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, N, N, N, 50, N),
    ),
    (False, True): (
        (11, N, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, 13, N, N, N, 40, 41, N, N, N, N, 50, N),
        (11, N, 13, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, 13, 41, N, N, 40, N, N, N, N, N, 50, N),
        (11, N, N, 41, N, N, 40, N, N, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, 13, N, N, 50, N),
        (40, N, N, 41, N, N, N, N, N, 13, N, N, 50, N),
    ),
}
# Changed locations between consecutive phases, per scenario.
DELTAS = {
    (True, True): (0, 0, 2, 2, 2, 2, 0, 0),
    (True, False): (0, 0, 2, 2, 0, 2, 0, 0),
    (False, False): (0, 0, 2, 0, 0, 2, 0, 0),
    (False, True): (0, 0, 2, 0, 2, 2, 0, 0),
}


class ExpectedProjectionTest(unittest.TestCase):
    def observed(self, record, phase):
        return [
            (location.directory, location.name, location.identity)
            for location in record.expected(JournalPhase(phase))
        ]

    def test_literal_contents_for_every_phase_and_scenario(self):
        for (wal, shm), rows in SCENARIOS.items():
            record = publication_record(wal, shm)
            for phase, row in zip(PUBLICATION_PHASES, rows, strict=True):
                with self.subTest(wal=wal, shm=shm, phase=phase):
                    expected = [
                        (identity(directory), name, optional_identity(content))
                        for (directory, name), content in zip(
                            LOCATIONS, row, strict=True
                        )
                    ]
                    self.assertEqual(self.observed(record, phase), expected)

    def test_refuses_phases_before_staged(self):
        record = publication_record()
        for phase in (JournalPhase.INTENT, JournalPhase.BACKED_UP):
            with self.subTest(phase=phase):
                with self.assertRaises(CustodyRefused):
                    record.expected(phase)

    def test_consecutive_phases_change_only_literal_delta_counts(self):
        for scenario, deltas in DELTAS.items():
            record = publication_record(*scenario)
            states = [self.observed(record, phase) for phase in PUBLICATION_PHASES]
            for index, delta in enumerate(deltas):
                with self.subTest(scenario=scenario, after=PUBLICATION_PHASES[index]):
                    changed = sum(
                        a != b for a, b in zip(states[index], states[index + 1])
                    )
                    self.assertEqual(changed, delta)

    def test_conservation_and_record_invariants(self):
        main = identity(11)
        published = PUBLICATION_PHASES.index("identity_published")
        for scenario in SCENARIOS:
            record = publication_record(*scenario)
            for index, phase in enumerate(PUBLICATION_PHASES):
                with self.subTest(scenario=scenario, phase=phase):
                    state = self.observed(record, phase)
                    present = [c for _, _, c in state if c is not None]
                    self.assertEqual(len(present), len(set(present)))
                    self.assertEqual(main in present, index < published)
                    self.assertEqual(state[12][2], identity(50))
                    self.assertIsNone(state[13][2])


class ExpectedLocationValidationTest(unittest.TestCase):
    def test_refuses_unowned_names(self):
        for name in (".", "..", "unknown.json", "dir/file"):
            with self.subTest(name=name):
                with self.assertRaises(ValidationError):
                    ExpectedLocation(directory=identity(30), name=name, identity=None)

    def test_refuses_directory_collision_and_other_volume(self):
        for content in (identity(30), identity(50, volume=8)):
            with self.subTest(content=content):
                with self.assertRaises(ValidationError):
                    ExpectedLocation(
                        directory=identity(30),
                        name="publication.json",
                        identity=content,
                    )


class PublicationRecordValidationTest(unittest.TestCase):
    def assertRefused(self, code, **changes):
        with self.assertRaisesRegex(ValidationError, code):
            publication_record(**changes)

    def test_admits_all_four_sidecar_scenarios(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                publication_record(*scenario)

    def test_refuses_unbound_operation(self):
        self.assertRefused("custody_operation_unbound", operation_id=UUID(int=1))

    def test_refuses_unsupported_version(self):
        self.assertRefused("version", version=2)

    def test_refuses_record_identity_colliding_with_any_known_object(self):
        # Directories, anchors, source artifacts and both stages.
        for number in (10, 1010, 20, 1020, 30, 1030, 11, 12, 13, 40, 41):
            with self.subTest(number=number):
                self.assertRefused(
                    "custody_identity_collision", record_identity=identity(number)
                )

    def test_refuses_record_identity_on_another_volume(self):
        self.assertRefused(
            "custody_volume_mismatch", record_identity=identity(50, volume=8)
        )

    def test_invalid_plan_surfaces_as_validation_error(self):
        cases = (
            dict(identity_stage=stage(StoreRole.OPERATIONS, 40)),
            dict(identity_stage=stage(StoreRole.IDENTITY, 40, parent=identity(10))),
            dict(operations_stage=stage(StoreRole.OPERATIONS, 40)),
            dict(identity_stage=stage(StoreRole.IDENTITY, 11)),
        )
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertRefused("custody_record_plan_refused", **changes)


if __name__ == "__main__":
    unittest.main()
