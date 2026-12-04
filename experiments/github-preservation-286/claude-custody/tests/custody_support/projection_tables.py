"""Literal oracle data written from the reconciliation design; data only."""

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
# Keys are (WAL present, SHM present); columns L1..L14, one row per phase.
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
# Phases sharing one physical state carry the same group number.
STATE_GROUPS = {
    (True, True): (0, 0, 0, 1, 2, 3, 4, 4, 4),
    (True, False): (0, 0, 0, 1, 2, 2, 3, 3, 3),
    (False, False): (0, 0, 0, 1, 1, 1, 2, 2, 2),
    (False, True): (0, 0, 0, 1, 1, 2, 3, 3, 3),
}
# WAL+SHM: rows are the journal phase, columns the observed phase's literal row.
# A at_recorded_phase, E effect_ahead_of_record, R record_ahead_of_effect,
# D divergent.
WAL_SHM_CLASSES = (
    "AAADDDDDD",
    "AAADDDDDD",
    "AAAEDDDDD",
    "RRRAEDDDD",
    "DDDRAEDDD",
    "DDDDRAEEE",
    "DDDDDRAAA",
    "DDDDDDAAA",
    "DDDDDDAAA",
)
