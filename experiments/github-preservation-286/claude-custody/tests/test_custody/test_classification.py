"""PublicationRecord.classify over untrusted reports, against literal oracles.

Expected classes come from literal tables (state groups, the WAL+SHM matrix)
and fixed mutations; never from expected() or a re-implementation of it.
"""

import unittest
from unittest.mock import patch
from uuid import UUID

from pydantic import ValidationError

from custody.models import (
    JournalPhase,
    JournalRecord,
    PublicationRecord,
    RecoveryClass,
    ReportedLocation,
    ReportedState,
)
from tests.custody_support.observations import (
    OPERATION_ID,
    identity,
    publication_record,
)
from tests.custody_support.projection_tables import (
    PUBLICATION_PHASES,
    SCENARIOS,
    STATE_GROUPS,
    WAL_SHM_CLASSES,
)
from tests.custody_support.reports import (
    journal,
    reported_state,
    with_directory,
    with_location,
)

LETTERS = {
    "A": RecoveryClass.AT_RECORDED_PHASE,
    "E": RecoveryClass.EFFECT_AHEAD_OF_RECORD,
    "R": RecoveryClass.RECORD_AHEAD_OF_EFFECT,
    "D": RecoveryClass.DIVERGENT,
}
SUCCESSOR_DOMAIN = range(0, 6)  # staged .. identity_shm_archived
PREDECESSOR_DOMAIN = range(1, 7)  # operations_wal_archived .. identity_published
WAL_SHM = (True, True)
STAGED_ROW = SCENARIOS[WAL_SHM][0]
PUBLISHED_ROW = SCENARIOS[WAL_SHM][6]


class PhaseMatrixTest(unittest.TestCase):
    def test_wal_shm_literal_class_matrix(self):
        record = publication_record(*WAL_SHM)
        for row, phase in zip(WAL_SHM_CLASSES, PUBLICATION_PHASES, strict=True):
            for letter, observed_row in zip(row, SCENARIOS[WAL_SHM], strict=True):
                with self.subTest(journal=phase, observed=observed_row):
                    self.assertEqual(
                        record.classify(journal(phase), reported_state(observed_row)),
                        LETTERS[letter],
                    )

    def test_every_scenario_against_literal_state_groups(self):
        for scenario, rows in SCENARIOS.items():
            groups = STATE_GROUPS[scenario]
            record = publication_record(*scenario)
            for j, phase in enumerate(PUBLICATION_PHASES):
                for k, observed_row in enumerate(rows):
                    if groups[k] == groups[j]:
                        expected = RecoveryClass.AT_RECORDED_PHASE
                    elif j in SUCCESSOR_DOMAIN and groups[k] == groups[j + 1]:
                        expected = RecoveryClass.EFFECT_AHEAD_OF_RECORD
                    elif j in PREDECESSOR_DOMAIN and groups[k] == groups[j - 1]:
                        expected = RecoveryClass.RECORD_AHEAD_OF_EFFECT
                    else:
                        expected = RecoveryClass.DIVERGENT
                    with self.subTest(scenario=scenario, journal=phase, observed=k):
                        self.assertEqual(
                            record.classify(
                                journal(phase), reported_state(observed_row)
                            ),
                            expected,
                        )


class PreStagedTest(unittest.TestCase):
    def test_record_before_staged_without_any_projection(self):
        record = publication_record()
        with patch.object(
            PublicationRecord, "expected", side_effect=AssertionError("called")
        ):
            for phase in ("intent", "backed_up"):
                with self.subTest(phase=phase):
                    self.assertEqual(
                        record.classify(journal(phase), reported_state(STAGED_ROW)),
                        RecoveryClass.RECORD_BEFORE_STAGED,
                    )


class LocationMutationTest(unittest.TestCase):
    def classify(self, state, phase="staged"):
        return publication_record(*WAL_SHM).classify(journal(phase), state)

    def test_baseline_is_at_recorded_phase(self):
        self.assertEqual(
            self.classify(reported_state(STAGED_ROW)),
            RecoveryClass.AT_RECORDED_PHASE,
        )

    def test_present_object_facts_and_unexpected_objects_are_divergent(self):
        base = reported_state(STAGED_ROW)
        cases = {
            "links_2": with_location(base, 0, links=2),
            "not_exclusive": with_location(base, 1, exclusive_held=False),
            "reparse": with_location(base, 0, reparse=True),
            "not_regular": with_location(base, 6, regular=False),
            "duplicate_identity": with_location(
                base,
                4,
                identity=identity(11),
                regular=True,
                links=1,
                exclusive_held=True,
            ),
            "unknown_object": with_location(
                base,
                3,
                identity=identity(77),
                regular=True,
                links=1,
                exclusive_held=True,
            ),
            "pending_record_leftover": with_location(
                base,
                13,
                identity=identity(51),
                regular=True,
                links=1,
                exclusive_held=True,
            ),
            "missing_object": with_location(
                base,
                1,
                identity=None,
                regular=False,
                links=0,
                exclusive_held=False,
            ),
            "other_store_directory": with_location(base, 0, directory=identity(20)),
        }
        for label, state in cases.items():
            with self.subTest(label=label):
                self.assertEqual(self.classify(state), RecoveryClass.DIVERGENT)

    def test_absent_with_non_default_attributes_is_divergent(self):
        base = reported_state(STAGED_ROW)
        for changes in (
            dict(links=1),
            dict(regular=True),
            dict(reparse=True),
            dict(exclusive_held=True),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(
                    self.classify(with_location(base, 4, **changes)),
                    RecoveryClass.DIVERGENT,
                )

    def test_old_main_after_identity_publish_is_divergent(self):
        state = with_location(reported_state(PUBLISHED_ROW), 0, identity=identity(11))
        self.assertEqual(
            self.classify(state, "identity_published"), RecoveryClass.DIVERGENT
        )


class CustodyAndBindingTest(unittest.TestCase):
    def classify(self, state, journal_record=None):
        return publication_record(*WAL_SHM).classify(
            journal_record or journal("staged"), state
        )

    def test_directory_and_anchor_drift_is_custody_changed(self):
        base = reported_state(STAGED_ROW)
        cases = (
            (
                "identity_directory",
                dict(identity=identity(15), anchor_parent=identity(15)),
            ),
            ("identity_directory", dict(name="operations")),
            ("operations_directory", dict(reparse=True)),
            ("operations_directory", dict(local_fixed_ntfs=False)),
            ("maintenance_directory", dict(final_path_matches=False)),
            ("maintenance_directory", dict(delete_sharing_denied=False)),
            ("identity_directory", dict(anchor=identity(1099))),
            ("identity_directory", dict(anchor=None)),
            ("operations_directory", dict(anchor_parent=identity(99))),
            ("operations_directory", dict(anchor_name="other")),
            ("maintenance_directory", dict(anchor_exclusive=False)),
        )
        for field, changes in cases:
            with self.subTest(field=field, changes=changes):
                self.assertEqual(
                    self.classify(with_directory(base, field, **changes)),
                    RecoveryClass.CUSTODY_CHANGED,
                )

    def test_each_uuid_binding_is_unbound(self):
        base = reported_state(STAGED_ROW)
        other = UUID(int=1)
        cases = (
            (base, journal("staged", operation_id=other)),
            (reported_state(STAGED_ROW, operation_id=other), None),
            (with_directory(base, "maintenance_directory", name=str(other)), None),
            (
                with_directory(
                    base, "maintenance_directory", name=str(OPERATION_ID).upper()
                ),
                None,
            ),
        )
        for state, journal_record in cases:
            with self.subTest(journal=journal_record):
                self.assertEqual(
                    self.classify(state, journal_record), RecoveryClass.UNBOUND
                )

    def test_rule_precedence(self):
        drifted = with_directory(
            reported_state(STAGED_ROW), "maintenance_directory", reparse=True
        )
        unbound = journal("backed_up", operation_id=UUID(int=1))
        self.assertEqual(self.classify(drifted, unbound), RecoveryClass.UNBOUND)
        self.assertEqual(
            self.classify(drifted, journal("backed_up")),
            RecoveryClass.RECORD_BEFORE_STAGED,
        )
        # Custody drift wins over an otherwise matching physical state.
        self.assertEqual(self.classify(drifted), RecoveryClass.CUSTODY_CHANGED)


class ShapeBoundaryTest(unittest.TestCase):
    def test_unsupported_versions_fail_at_parsing(self):
        with self.assertRaises(ValidationError):
            JournalRecord(
                version=2, operation_id=OPERATION_ID, phase=JournalPhase.STAGED
            )
        self.assertEqual(journal("staged").version, 1)
        with self.assertRaises(ValidationError):
            reported_state(STAGED_ROW, version=2)

    def test_location_count_and_order_are_shape(self):
        base = reported_state(STAGED_ROW)
        with self.assertRaises(ValidationError):
            ReportedState(**{**dict(base), "locations": base.locations[:13]})
        swapped = (base.locations[1], base.locations[0], *base.locations[2:])
        with self.assertRaisesRegex(ValidationError, "custody_report_location_names"):
            ReportedState(**{**dict(base), "locations": swapped})

    def test_divergent_facts_are_representable(self):
        # Shape admits facts that admission models would refuse.
        location = ReportedLocation(
            directory=identity(10),
            name="flow.db",
            identity=identity(11),
            regular=False,
            reparse=True,
            links=2,
            exclusive_held=False,
        )
        self.assertEqual(location.links, 2)
        with self.assertRaises(ValidationError):
            ReportedLocation(**{**dict(location), "links": -1})


if __name__ == "__main__":
    unittest.main()
