"""Pure fixture builders and inertness guard; no IO."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from relative_io.native import OwnedHandle
from relative_io.models import (
    ArchiveCase,
    ArchiveReport,
    EmptySidecarCase,
    EmptySidecarReport,
    FrozenCopyCase,
    FrozenCopyReport,
    InplaceCase,
    InplaceReport,
    Observation,
    ProtocolReport,
    ReplacementCase,
    ReplacementReport,
)
from relative_io.settings import (
    ARCHIVE_CASES,
    CASES,
    EMPTY_CASES,
    FROZEN_CASES,
    INPLACE_CASES,
    REPLACEMENT_CASES,
)


def report(outcomes):
    """Report with the fixed cases and the given outcomes."""
    return ProtocolReport(
        protocol="relative-io-v1",
        source_sha256={"runner.py": "0" * 64},
        python="3.12.13",
        windows_build=19045,
        fixture_name="laomedo-286-relative-io-abc",
        observations=tuple(Observation(c, o) for c, o in zip(CASES, outcomes)),
    )


def replacement_report(changes=None, lifecycle=None):
    """Synthetic replace-target-v1 report; `changes` maps case -> fact overrides.

    Defaults are hypothetical facts (A refused, B replaced, C disproved), not
    observations.
    """
    defaults = {
        "target_held_denying_delete": {
            "independent_delete_open": "0xC0000043",
            "replace": "0xC0000043",
            "target_name": "M",
            "source_identity_unchanged": True,
            "source_bytes_unchanged": True,
            "target_holder_identity_unchanged": True,
            "target_holder_bytes_unchanged": True,
        },
        "target_held_sharing_delete": {
            "replace": "0x00000000",
            "target_name": "S",
            "source_identity_unchanged": True,
            "target_holder_identity_unchanged": True,
            "target_holder_bytes_unchanged": True,
        },
        "interleaved_target_substitution": {
            "independent_delete_open": "succeeded",
            "archive_move": "0x00000000",
            "replace": "0x00000000",
            "target_name": "S",
            "archive_name": "M",
            "archived_bytes_unchanged": True,
            "target_holder_identity_unchanged": True,
            "x_still_named": False,
        },
    }
    for case, facts in (changes or {}).items():
        defaults[case].update(facts)
    lifecycle = lifecycle or {}
    return ReplacementReport(
        protocol="replace-target-v1",
        source_sha256={"replacement.py": "0" * 64},
        python="3.12.13",
        windows_build=19045,
        cases=tuple(
            ReplacementCase(
                case,
                "laomedo-286-replace-abc",
                defaults[case],
                lifecycle.get(case),
            )
            for case in REPLACEMENT_CASES
        ),
    )


def archive_report(changes=None, lifecycle=None):
    """Synthetic archive-publish-v1 report; `changes` maps case -> fact overrides.

    Defaults are hypothetical facts (feasible, both collisions refused), not
    observations.
    """
    success, collision = "0x00000000", "0xC0000035"
    defaults = {
        "archive_then_publish": {
            "m_open": "succeeded",
            "archive_move": success,
            "vacancy_open": "0xC0000034",
            "store_main_after_archive": "absent",
            "archive_name_after_archive": "M",
            "stage_open": "succeeded",
            "publish": success,
            "store_main_after_publish": "Si",
            "stage_name_after_publish": "absent",
            "archive_name_after_publish": "M",
            "m_identity_unchanged": True,
            "m_bytes_unchanged": True,
            "si_identity_unchanged": True,
            "si_bytes_unchanged": True,
        },
        "publish_collision": {
            "m_open": "succeeded",
            "archive_move": success,
            "vacancy_open": "0xC0000034",
            "store_main_after_archive": "absent",
            "x_create": "succeeded",
            "stage_open": "succeeded",
            "publish": collision,
            "store_main_after_publish": "X",
            "stage_name_after_publish": "Si",
            "archive_name_after_publish": "M",
            "m_identity_unchanged": True,
            "m_bytes_unchanged": True,
            "si_identity_unchanged": True,
            "si_bytes_unchanged": True,
            "x_identity_and_bytes_unchanged": True,
        },
        "archive_collision": {
            "y_create": "succeeded",
            "m_open": "succeeded",
            "archive_move": collision,
            "store_main_after_archive": "M",
            "archive_name_after_archive": "Y",
            "stage_name_after_archive": "Si",
            "m_identity_unchanged": True,
            "m_bytes_unchanged": True,
            "si_identity_and_bytes_unchanged": True,
            "y_identity_and_bytes_unchanged": True,
        },
    }
    for case, facts in (changes or {}).items():
        defaults[case].update(facts)
    lifecycle = lifecycle or {}
    return ArchiveReport(
        protocol="archive-publish-v1",
        source_sha256={"archive.py": "0" * 64},
        python="3.12.13",
        windows_build=19045,
        cases=tuple(
            ArchiveCase(
                case, "laomedo-286-archive-abc", defaults[case], lifecycle.get(case)
            )
            for case in ARCHIVE_CASES
        ),
    )


def inplace_report(changes=None, lifecycle=None):
    """Synthetic inplace-copy-v1 report; `changes` maps case -> fact overrides.

    Defaults are hypothetical facts (both copies feasible, opens refused,
    guard reserved), not observations.
    """
    ok, sharing, winerror = "succeeded", "0xC0000043", "winerror:32"

    def copy(length):
        return {
            **dict.fromkeys(InplaceCase.COPY_FACTS, ok),
            "stage_read_matches": True,
            "m_bytes_equal_stage": True,
            "m_readback_length": length,
            "m_held_end_of_file": length,
            "m_fresh_end_of_file": length,
            "m_identity_unchanged": True,
            "main_name_label": "M",
            "si_identity_unchanged": True,
            "si_bytes_unchanged": True,
        }

    unchanged = {
        "m_identity_unchanged": True,
        "m_bytes_unchanged": True,
        "main_name_label": "M",
    }
    defaults = {
        "shrink": copy(64),
        "grow": copy(128),
        "competing_opens": {
            "m_open": ok,
            "ordinary_read_open": winerror,
            "ordinary_write_open": winerror,
            "relative_delete_open": sharing,
            "attributes_open": ok,
            "attributes_identity_matches": True,
            "m_rewind": ok,
            **unchanged,
        },
        "existing_reader": {"reader_open": ok, "exclusive_open": sharing, **unchanged},
        "existing_writer": {
            "writer_open": ok,
            "exclusive_open": sharing,
            "fresh_reader_open": ok,
            **unchanged,
        },
        "reserved_sidecar": {
            "guard_create": ok,
            "second_create": "0xC0000035",
            "ordinary_write_open": winerror,
            "relative_delete_open": sharing,
            "guard_identity_unchanged": True,
            "guard_held_end_of_file": 0,
            "guard_fresh_end_of_file": 0,
            "guard_name_label": "G",
            "guard_close": ok,
            "released_delete_open": ok,
            "released_identity_matches": True,
            "released_name_label": "G",
        },
    }
    for case, facts in (changes or {}).items():
        defaults[case].update(facts)
    lifecycle = lifecycle or {}
    return InplaceReport(
        protocol="inplace-copy-v1",
        source_sha256={"inplace.py": "0" * 64},
        python="3.12.13",
        windows_build=19045,
        cases=tuple(
            InplaceCase(
                case,
                "laomedo-286-inplace-abc",
                {key: defaults[case][key] for key in InplaceCase.FACTS[case]},
                lifecycle.get(case),
            )
            for case in INPLACE_CASES
        ),
    )


def frozen_report(changes=None, lifecycle=None, sqlite_version="3.45.3"):
    """Synthetic frozen-copy-v1 report; `changes` maps case -> fact overrides.

    Defaults are hand-written hypothetical facts (copy feasible, SQLite open
    refused with CANTOPEN), not observations and not read from the model.
    """
    ok, absent = "succeeded", "absent"
    source = {
        "m_created": ok,
        "source_initialized": ok,
        "source_journal_name": absent,
        "source_wal_name": absent,
        "source_shm_name": absent,
        "m_open": ok,
        "m_identity_matches_created": True,
        "m_held_end_of_file": 2048,
        "m_size_within_limit": True,
        "m_read": ok,
        "m_read_length": 2048,
    }
    sidecars = {
        f"{copy}_{kind}_{phase}": absent
        for copy in ("snapshot", "backup")
        for kind in ("journal", "wal", "shm")
        for phase in ("before", "after_backup", "after_verify")
    }
    checks = {
        f"{copy}_{check}": True
        for copy in ("snapshot", "backup")
        for check in (
            "integrity_ok",
            "foreign_keys_ok",
            "schema_matches",
            "account_rows_match",
            "flow_rows_match",
        )
    }
    defaults = {
        "held_copy_backup": {
            **source,
            **sidecars,
            **checks,
            "snapshot_create": ok,
            "snapshot_write": ok,
            "snapshot_identity_distinct": True,
            "snapshot_same_volume": True,
            "snapshot_close": ok,
            "snapshot_bytes_equal": True,
            "backup_create": ok,
            "backup_identity_distinct": True,
            "backup_same_volume": True,
            "backup": ok,
            "backup_callbacks": 4,
            "snapshot_identity_after_backup": True,
            "backup_identity_after_backup": True,
            "snapshot_verify": ok,
            "snapshot_account_count": 2,
            "snapshot_flow_count": 3,
            "backup_verify": ok,
            "backup_account_count": 2,
            "backup_flow_count": 3,
            "snapshot_name_label": "S",
            "backup_name_label": "B",
            "snapshot_identity_final": True,
            "backup_identity_final": True,
            "snapshot_end_of_file_final": 2048,
            "backup_end_of_file_final": 2048,
            "m_rewind": ok,
            "m_bytes_unchanged": True,
            "m_identity_unchanged": True,
            "m_end_of_file_unchanged": True,
            "main_name_label": "M",
        },
        "held_original_sqlite_refused": {
            **source,
            "native_reader_open": "winerror:32",
            "sqlite_connect": "sqlite:14",
            "sqlite_query": None,
            "m_rewind": ok,
            "m_bytes_unchanged": True,
            "m_identity_unchanged": True,
            "main_name_label": "M",
            "source_journal_after": absent,
            "source_wal_after": absent,
            "source_shm_after": absent,
        },
    }
    for case, facts in (changes or {}).items():
        defaults[case].update(facts)
    lifecycle = lifecycle or {}
    return FrozenCopyReport(
        protocol="frozen-copy-v1",
        source_sha256={"frozen_copy.py": "0" * 64},
        python="3.12.13",
        sqlite_version=sqlite_version,
        windows_build=19045,
        cases=tuple(
            FrozenCopyCase(
                case,
                "laomedo-286-frozen-copy-abc",
                {key: defaults[case][key] for key in FrozenCopyCase.FACTS[case]},
                lifecycle.get(case),
            )
            for case in FROZEN_CASES
        ),
    )


def empty_point(prefix, wal, shm, lengths):
    """Hand-written facts of one safe observation point (literal, not from models)."""
    facts = {
        f"{prefix}_reached": True,
        f"{prefix}_main_label": "M",
        f"{prefix}_main_length": 2048,
        f"{prefix}_header_same_object": True,
        f"{prefix}_header_18": 1,
        f"{prefix}_header_19": 1,
        f"{prefix}_journal_label": "absent",
        f"{prefix}_wal_label": wal,
        f"{prefix}_shm_label": shm,
    }
    if lengths:
        facts.update({f"{prefix}_wal_length": 0, f"{prefix}_shm_length": 0})
    return facts


def empty_report(changes=None, lifecycle=None):
    """Synthetic empty-sidecar-v1 report; `changes` maps case -> fact overrides.

    Defaults are hypothetical facts (both cases complete and ignored), not
    observations.
    """
    ok = "succeeded"
    phases = {
        "c1": ok,
        "c1_journal_mode": "delete",
        "c1_account_rows_match": True,
        "c1_flow_rows_match": True,
        "c2": ok,
        "c2_mode_before": "delete",
        "c2_foreign_keys_on": True,
        "c2_inserted": True,
        "c2_mode_after": "delete",
        "c3": ok,
        "c3_journal_mode": "delete",
        "c3_account_rows_match": True,
        "c3_flow_rows_match": True,
        "c3_schema_matches": True,
        "c3_integrity_ok": True,
        "c3_foreign_keys_ok": True,
    }
    start = {"m_created": ok, "source_initialized": ok}
    defaults = {
        "fresh_empty_sidecars": {
            **start,
            **empty_point("clean", "absent", "absent", False),
            "w_create": ok,
            "h_create": ok,
            "sidecars_distinct_same_volume": True,
            **empty_point("created", "W", "H", True),
            **empty_point("after_read", "W", "H", True),
            **empty_point("after_write", "W", "H", True),
            **empty_point("final", "W", "H", True),
            **phases,
        },
        "no_sidecar_baseline": {
            **start,
            **empty_point("clean", "absent", "absent", False),
            **empty_point("after_read", "absent", "absent", False),
            **empty_point("after_write", "absent", "absent", False),
            **empty_point("final", "absent", "absent", False),
            **phases,
        },
    }
    for case, facts in (changes or {}).items():
        defaults[case].update(facts)
    lifecycle = lifecycle or {}
    return EmptySidecarReport(
        protocol="empty-sidecar-v1",
        source_sha256={"empty_sidecar.py": "0" * 64},
        python="3.12.13",
        sqlite_version="3.53.1",
        windows_build=19045,
        cases=tuple(
            EmptySidecarCase(
                case,
                "laomedo-286-empty-sidecar-abc",
                {key: defaults[case][key] for key in EmptySidecarCase.FACTS[case]},
                lifecycle.get(case),
            )
            for case in EMPTY_CASES
        ),
    )


def forbidden(*_args, **_kwargs):
    """Any call is a test failure."""
    raise AssertionError("io_forbidden")


def fake_kernel32(position=None, seek=1, end=1, flush=1):
    """Fake kernel32: SetFilePointerEx writes `position` (default: the request)."""
    k = MagicMock()

    def set_pointer(_handle, offset, pointer, _method):
        pointer._obj.value = offset if position is None else position
        return seek

    k.SetFilePointerEx.side_effect = set_pointer
    k.SetEndOfFile.return_value = end
    k.FlushFileBuffers.return_value = flush
    return k


def owned_test_handle(k):
    """OwnedHandle 7 over a fake API whose failures carry no message."""
    return OwnedHandle(SimpleNamespace(kernel32=k, last_error=OSError), 7)


def windows_error(code):
    """OSError carrying only a winerror code."""
    error = OSError()
    error.winerror = code
    return error
