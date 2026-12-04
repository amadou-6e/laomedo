"""Pure fixture builders and inertness guard; no IO."""

from relative_io.models import (
    ArchiveCase,
    ArchiveReport,
    Observation,
    ProtocolReport,
    ReplacementCase,
    ReplacementReport,
)
from relative_io.settings import ARCHIVE_CASES, CASES, REPLACEMENT_CASES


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


def forbidden(*_args, **_kwargs):
    """Any call is a test failure."""
    raise AssertionError("io_forbidden")
