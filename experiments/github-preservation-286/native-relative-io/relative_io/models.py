"""Safe fixture facts and report records; standard-library dataclasses only."""

from dataclasses import asdict, dataclass, field
import json
import re

from relative_io.settings import (
    ARCHIVE_CASES,
    ARCHIVE_FACT_PATTERN,
    CASES,
    ACCOUNT_ROWS,
    BACKUP_MAX_CALLBACKS,
    EMPTY_CASES,
    EMPTY_FACT_PATTERN,
    EMPTY_MIN_MAIN_BYTES,
    ROLLBACK_FORMAT_VERSION,
    ERROR_SHARING_VIOLATION,
    FILE_ATTRIBUTE_DIRECTORY,
    FLOW_ROWS,
    FROZEN_CASES,
    FROZEN_FACT_PATTERN,
    MAX_FIXTURE_BYTES,
    SQLITE_CANTOPEN,
    SQLITE_VERSION_PATTERN,
    GROW_STAGE_PAYLOAD,
    INPLACE_CASES,
    INPLACE_FACT_PATTERN,
    SHRINK_STAGE_PAYLOAD,
    FILE_ATTRIBUTE_REPARSE_POINT,
    REPLACEMENT_CASES,
    STATUS_ACCESS_DENIED,
    STATUS_OBJECT_NAME_COLLISION,
    STATUS_OBJECT_NAME_NOT_FOUND,
    STATUS_SHARING_VIOLATION,
    STATUS_SUCCESS,
)


@dataclass(frozen=True)
class FileId:
    """Exact object identity from FILE_ID_INFO; never printed in reports."""

    volume: int
    identifier: bytes

    def __post_init__(self) -> None:
        """Refuse truncated or null identifiers."""
        if len(self.identifier) != 16 or not any(self.identifier):
            raise ValueError("file_id_unknown")


@dataclass(frozen=True)
class AttributeFacts:
    """FILE_ATTRIBUTE_TAG_INFO projection."""

    attributes: int
    reparse_tag: int

    @property
    def is_reparse(self) -> bool:
        """Reparse attribute or a nonzero tag."""
        return bool(self.attributes & FILE_ATTRIBUTE_REPARSE_POINT or self.reparse_tag)

    @property
    def is_directory(self) -> bool:
        """Directory attribute."""
        return bool(self.attributes & FILE_ATTRIBUTE_DIRECTORY)


@dataclass(frozen=True)
class StandardFacts:
    """FILE_STANDARD_INFO projection."""

    links: int
    directory: bool
    end_of_file: int


@dataclass(frozen=True)
class Observation:
    """One case outcome with raw machine codes only."""

    case: str
    outcome: str
    nt_status: str | None = None
    winerror: int | None = None
    error_type: str | None = None

    def __post_init__(self) -> None:
        """Fixed case names and outcomes; unreached cases carry no codes."""
        if self.case not in CASES:
            raise ValueError("observation_case_unknown")
        if self.outcome not in ("passed", "failed", "not_reached"):
            raise ValueError("observation_outcome_unknown")
        if self.outcome == "not_reached" and (
            self.nt_status or self.winerror is not None or self.error_type
        ):
            raise ValueError("observation_not_reached_with_codes")


@dataclass(frozen=True)
class ProtocolReport:
    """Complete run report; every fixed case appears exactly once, in order."""

    protocol: str
    source_sha256: dict
    python: str
    windows_build: int
    fixture_name: str | None
    observations: tuple[Observation, ...] = field(default_factory=tuple)
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    def __post_init__(self) -> None:
        """Require the fixed case sequence."""
        if tuple(o.case for o in self.observations) != CASES:
            raise ValueError("report_cases_incomplete")

    @property
    def status(self) -> str:
        """Completed only when every case passed."""
        if self.lifecycle_error_type is None and all(
            o.outcome == "passed" for o in self.observations
        ):
            return "completed"
        return "failed"

    def to_json(self) -> str:
        """Serialize safe fields only; identities and contents never appear."""
        payload = asdict(self)
        payload["status"] = self.status
        return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class ReplacementCase:
    """One replace-target-v1 case: fixed fact keys with safe values only.

    Values are booleans, safe labels (M/S/X/other/absent), raw status codes
    ("0x...", "winerror:N", "error:Type"), or None when not reached.
    """

    FACTS = {
        "target_held_denying_delete": (
            "independent_delete_open",
            "replace",
            "target_name",
            "source_identity_unchanged",
            "source_bytes_unchanged",
            "target_holder_identity_unchanged",
            "target_holder_bytes_unchanged",
        ),
        "target_held_sharing_delete": (
            "replace",
            "target_name",
            "source_identity_unchanged",
            "target_holder_identity_unchanged",
            "target_holder_bytes_unchanged",
        ),
        "interleaved_target_substitution": (
            "independent_delete_open",
            "archive_move",
            "replace",
            "target_name",
            "archive_name",
            "archived_bytes_unchanged",
            "target_holder_identity_unchanged",
            "x_still_named",
        ),
    }

    case: str
    fixture_name: str | None
    facts: dict
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    def __post_init__(self) -> None:
        """Fixed case, exactly its fact keys, and only safe value types."""
        if self.case not in REPLACEMENT_CASES:
            raise ValueError("replacement_case_unknown")
        if tuple(self.facts) != self.FACTS[self.case]:
            raise ValueError("replacement_facts_unknown")
        if any(not isinstance(v, (bool, str, type(None))) for v in self.facts.values()):
            raise ValueError("replacement_fact_unsafe")
        for value in self.facts.values():
            if (
                isinstance(value, str)
                and re.fullmatch(
                    r"(?:M|S|X|other|absent|succeeded|0x[0-9A-F]{8}|winerror:[0-9]+|error:[A-Za-z_][A-Za-z0-9_]*)",
                    value,
                )
                is None
            ):
                raise ValueError("replacement_fact_unsafe")


@dataclass(frozen=True)
class ReplacementReport:
    """replace-target-v1 report: observed facts and derived open answers.

    Never a pass/fail verdict; migration_ready is always False.
    """

    protocol: str
    source_sha256: dict
    python: str
    windows_build: int
    cases: tuple[ReplacementCase, ...]

    def __post_init__(self) -> None:
        """Require every fixed case once, in order."""
        if tuple(c.case for c in self.cases) != REPLACEMENT_CASES:
            raise ValueError("report_cases_incomplete")

    def fact(self, case: str, key: str):
        """One recorded fact value."""
        return next(c.facts[key] for c in self.cases if c.case == case)

    @property
    def status(self) -> str:
        """Collected only if every case ran to its end; never 'passed'."""
        if any(
            c.lifecycle_error_type is not None
            or any(value is None for value in c.facts.values())
            for c in self.cases
        ):
            return "incomplete"
        return "collected"

    @property
    def delete_denied_replace(self) -> str:
        """Case A: refused / replaced / unclassified, from predefined codes."""
        case = "target_held_denying_delete"
        status = self.fact(case, "replace")
        refusal = {
            f"0x{STATUS_SHARING_VIOLATION:08X}",
            f"0x{STATUS_ACCESS_DENIED:08X}",
        }
        intact = all(
            self.fact(case, key) is True
            for key in (
                "source_identity_unchanged",
                "source_bytes_unchanged",
                "target_holder_identity_unchanged",
                "target_holder_bytes_unchanged",
            )
        )
        if (
            status in refusal
            and self.fact(case, "independent_delete_open")
            == f"0x{STATUS_SHARING_VIOLATION:08X}"
            and intact
            and self.fact(case, "target_name") == "M"
        ):
            return "refused"
        if status == f"0x{STATUS_SUCCESS:08X}":
            return "replaced"
        return "unclassified"

    @property
    def direct_replace_supported(self) -> str:
        """Case B: yes / no / unknown; feasibility only."""
        status = self.fact("target_held_sharing_delete", "replace")
        if (
            status == f"0x{STATUS_SUCCESS:08X}"
            and self.fact("target_held_sharing_delete", "target_name") == "S"
        ):
            return "yes"
        if isinstance(status, str) and status.startswith("0xC"):
            return "no"
        return "unknown"

    @property
    def target_binding(self) -> str:
        """Case C: disproved only by the exact interleaved observation."""
        case = "interleaved_target_substitution"
        if (
            self.fact(case, "replace") == f"0x{STATUS_SUCCESS:08X}"
            and self.fact(case, "target_name") == "S"
            and self.fact(case, "archive_name") == "M"
            and self.fact(case, "archived_bytes_unchanged") is True
            and self.fact(case, "x_still_named") is False
        ):
            return "disproved"
        return "unknown"

    @property
    def migration_ready(self) -> bool:
        """This fixture can never establish migration readiness."""
        return False

    def to_json(self) -> str:
        """Serialize safe fields and derived answers; no paths, IDs or contents."""
        payload = asdict(self)
        payload.update(
            status=self.status,
            delete_denied_replace=self.delete_denied_replace,
            direct_replace_supported=self.direct_replace_supported,
            target_binding=self.target_binding,
            migration_ready=self.migration_ready,
        )
        return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class ArchiveCase:
    """One archive-publish-v1 case: fixed fact keys with safe values only.

    Values are booleans, labels (M/Si/X/Y/other/absent), "succeeded", raw
    codes ("0x...", "winerror:N", "error:Type"), or None when not reached.
    """

    FACTS = {
        "archive_then_publish": (
            "m_open",
            "archive_move",
            "vacancy_open",
            "store_main_after_archive",
            "archive_name_after_archive",
            "stage_open",
            "publish",
            "store_main_after_publish",
            "stage_name_after_publish",
            "archive_name_after_publish",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "si_identity_unchanged",
            "si_bytes_unchanged",
        ),
        "publish_collision": (
            "m_open",
            "archive_move",
            "vacancy_open",
            "store_main_after_archive",
            "x_create",
            "stage_open",
            "publish",
            "store_main_after_publish",
            "stage_name_after_publish",
            "archive_name_after_publish",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "si_identity_unchanged",
            "si_bytes_unchanged",
            "x_identity_and_bytes_unchanged",
        ),
        "archive_collision": (
            "y_create",
            "m_open",
            "archive_move",
            "store_main_after_archive",
            "archive_name_after_archive",
            "stage_name_after_archive",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "si_identity_and_bytes_unchanged",
            "y_identity_and_bytes_unchanged",
        ),
    }

    case: str
    fixture_name: str | None
    facts: dict
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    def __post_init__(self) -> None:
        """Fixed case, exactly its fact keys, and only structured safe values."""
        if self.case not in ARCHIVE_CASES:
            raise ValueError("archive_case_unknown")
        if tuple(self.facts) != self.FACTS[self.case]:
            raise ValueError("archive_facts_unknown")
        for value in self.facts.values():
            if value is None or isinstance(value, bool):
                continue
            if not isinstance(value, str) or not re.fullmatch(
                ARCHIVE_FACT_PATTERN, value
            ):
                raise ValueError("archive_fact_unsafe")


@dataclass(frozen=True)
class ArchiveReport:
    """archive-publish-v1 report: observed facts and derived labels.

    "collected" means every fact was recorded, never a safety pass;
    migration_ready is always False.
    """

    protocol: str
    source_sha256: dict
    python: str
    windows_build: int
    cases: tuple[ArchiveCase, ...]

    def __post_init__(self) -> None:
        """Require every fixed case once, in order."""
        if tuple(c.case for c in self.cases) != ARCHIVE_CASES:
            raise ValueError("report_cases_incomplete")

    def facts(self, case: str) -> dict:
        """The recorded facts of one case."""
        return next(c.facts for c in self.cases if c.case == case)

    @property
    def status(self) -> str:
        """Collected only if every case recorded every fact without lifecycle error."""
        if any(
            c.lifecycle_error_type is not None
            or any(value is None for value in c.facts.values())
            for c in self.cases
        ):
            return "incomplete"
        return "collected"

    @staticmethod
    def all_true(facts: dict, keys: tuple[str, ...]) -> bool:
        """Every listed identity/byte fact is exactly True."""
        return all(facts[key] is True for key in keys)

    @property
    def archive_publish_feasible(self) -> str:
        """Case 1: yes only with every exact code, label and identity/byte fact."""
        facts = self.facts("archive_then_publish")
        success = f"0x{STATUS_SUCCESS:08X}"
        if (
            facts["m_open"] == "succeeded"
            and facts["archive_move"] == success
            and facts["vacancy_open"] == f"0x{STATUS_OBJECT_NAME_NOT_FOUND:08X}"
            and facts["store_main_after_archive"] == "absent"
            and facts["archive_name_after_archive"] == "M"
            and facts["stage_open"] == "succeeded"
            and facts["publish"] == success
            and facts["store_main_after_publish"] == "Si"
            and facts["stage_name_after_publish"] == "absent"
            and facts["archive_name_after_publish"] == "M"
            and self.all_true(
                facts,
                (
                    "m_identity_unchanged",
                    "m_bytes_unchanged",
                    "si_identity_unchanged",
                    "si_bytes_unchanged",
                ),
            )
        ):
            return "yes"
        return "unclassified"

    @property
    def publish_collision(self) -> str:
        """Case 2: refused / unexpected_success / unclassified."""
        facts = self.facts("publish_collision")
        if facts["publish"] == f"0x{STATUS_SUCCESS:08X}":
            return "unexpected_success"
        if (
            facts["publish"] == f"0x{STATUS_OBJECT_NAME_COLLISION:08X}"
            and facts["m_open"] == "succeeded"
            and facts["archive_move"] == f"0x{STATUS_SUCCESS:08X}"
            and facts["vacancy_open"] == f"0x{STATUS_OBJECT_NAME_NOT_FOUND:08X}"
            and facts["store_main_after_archive"] == "absent"
            and facts["x_create"] == "succeeded"
            and facts["stage_open"] == "succeeded"
            and facts["store_main_after_publish"] == "X"
            and facts["stage_name_after_publish"] == "Si"
            and facts["archive_name_after_publish"] == "M"
            and self.all_true(
                facts,
                (
                    "m_identity_unchanged",
                    "m_bytes_unchanged",
                    "si_identity_unchanged",
                    "si_bytes_unchanged",
                    "x_identity_and_bytes_unchanged",
                ),
            )
        ):
            return "refused"
        return "unclassified"

    @property
    def archive_collision(self) -> str:
        """Case 3: refused / unexpected_success / unclassified."""
        facts = self.facts("archive_collision")
        if facts["archive_move"] == f"0x{STATUS_SUCCESS:08X}":
            return "unexpected_success"
        if (
            facts["archive_move"] == f"0x{STATUS_OBJECT_NAME_COLLISION:08X}"
            and facts["y_create"] == "succeeded"
            and facts["m_open"] == "succeeded"
            and facts["store_main_after_archive"] == "M"
            and facts["archive_name_after_archive"] == "Y"
            and facts["stage_name_after_archive"] == "Si"
            and self.all_true(
                facts,
                (
                    "m_identity_unchanged",
                    "m_bytes_unchanged",
                    "si_identity_and_bytes_unchanged",
                    "y_identity_and_bytes_unchanged",
                ),
            )
        ):
            return "refused"
        return "unclassified"

    @property
    def migration_ready(self) -> bool:
        """This fixture can never establish migration readiness."""
        return False

    def to_json(self) -> str:
        """Serialize safe fields and derived labels; no paths, IDs or contents."""
        payload = asdict(self)
        payload.update(
            status=self.status,
            archive_publish_feasible=self.archive_publish_feasible,
            publish_collision=self.publish_collision,
            archive_collision=self.archive_collision,
            migration_ready=self.migration_ready,
        )
        return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class InplaceCase:
    """One inplace-copy-v1 case: fixed ordered fact keys with safe values only.

    Booleans, labels (M/Si/G/other/absent), "succeeded", raw codes, None when
    not reached; non-negative int64 values ONLY at the named length facts.
    """

    COPY_FACTS = (
        "m_open",
        "stage_open",
        "stage_read_matches",
        "m_rewind",
        "m_write",
        "m_set_length",
        "m_flush",
        "m_reread_rewind",
        "m_bytes_equal_stage",
        "m_readback_length",
        "m_held_end_of_file",
        "m_fresh_end_of_file",
        "m_identity_unchanged",
        "main_name_label",
        "si_rewind",
        "si_identity_unchanged",
        "si_bytes_unchanged",
    )
    FACTS = {
        "shrink": COPY_FACTS,
        "grow": COPY_FACTS,
        "competing_opens": (
            "m_open",
            "ordinary_read_open",
            "ordinary_write_open",
            "relative_delete_open",
            "attributes_open",
            "attributes_identity_matches",
            "m_rewind",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "main_name_label",
        ),
        "existing_reader": (
            "reader_open",
            "exclusive_open",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "main_name_label",
        ),
        "existing_writer": (
            "writer_open",
            "exclusive_open",
            "fresh_reader_open",
            "m_identity_unchanged",
            "m_bytes_unchanged",
            "main_name_label",
        ),
        "reserved_sidecar": (
            "guard_create",
            "second_create",
            "ordinary_write_open",
            "relative_delete_open",
            "guard_identity_unchanged",
            "guard_held_end_of_file",
            "guard_fresh_end_of_file",
            "guard_name_label",
            "guard_close",
            "released_delete_open",
            "released_identity_matches",
            "released_name_label",
        ),
    }
    LENGTH_FACTS = frozenset(
        {
            "m_readback_length",
            "m_held_end_of_file",
            "m_fresh_end_of_file",
            "guard_held_end_of_file",
            "guard_fresh_end_of_file",
        }
    )

    case: str
    fixture_name: str | None
    facts: dict
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    def __post_init__(self) -> None:
        """Fixed case and keys; integers only at length keys; structured strings."""
        if self.case not in INPLACE_CASES:
            raise ValueError("inplace_case_unknown")
        if tuple(self.facts) != self.FACTS[self.case]:
            raise ValueError("inplace_facts_unknown")
        for key, value in self.facts.items():
            if value is None:
                continue
            if key in self.LENGTH_FACTS:
                if type(value) is not int or not 0 <= value < 1 << 63:
                    raise ValueError("inplace_fact_unsafe")
            elif type(value) is bool:
                continue
            elif type(value) is not str or not re.fullmatch(
                INPLACE_FACT_PATTERN, value
            ):
                raise ValueError("inplace_fact_unsafe")


@dataclass(frozen=True)
class InplaceReport:
    """inplace-copy-v1 report: observed facts and narrow derived labels.

    "collected" means every fact was recorded, never a safety pass;
    migration_ready is always False.
    """

    protocol: str
    source_sha256: dict
    python: str
    windows_build: int
    cases: tuple[InplaceCase, ...]

    def __post_init__(self) -> None:
        """Require every fixed case once, in order."""
        if tuple(c.case for c in self.cases) != INPLACE_CASES:
            raise ValueError("report_cases_incomplete")

    def facts(self, case: str) -> dict:
        """The recorded facts of one case."""
        return next(c.facts for c in self.cases if c.case == case)

    @property
    def status(self) -> str:
        """Collected only if every fact is present and no lifecycle error occurred."""
        if any(
            c.lifecycle_error_type is not None
            or any(value is None for value in c.facts.values())
            for c in self.cases
        ):
            return "incomplete"
        return "collected"

    def copy_feasible(self, case: str, length: int) -> str:
        """yes only with every exact step, identity, name, byte and length fact."""
        facts = self.facts(case)
        steps = (
            "m_open",
            "stage_open",
            "m_rewind",
            "m_write",
            "m_set_length",
            "m_flush",
            "m_reread_rewind",
            "si_rewind",
        )
        checks = (
            "stage_read_matches",
            "m_bytes_equal_stage",
            "m_identity_unchanged",
            "si_identity_unchanged",
            "si_bytes_unchanged",
        )
        lengths = ("m_readback_length", "m_held_end_of_file", "m_fresh_end_of_file")
        if (
            all(facts[key] == "succeeded" for key in steps)
            and all(facts[key] is True for key in checks)
            and all(type(facts[key]) is int and facts[key] == length for key in lengths)
            and facts["main_name_label"] == "M"
        ):
            return "yes"
        return "unclassified"

    @property
    def shrink_copy_feasible(self) -> str:
        """Case shrink: M rewritten to the 64-byte stage through its own handle."""
        return self.copy_feasible("shrink", len(SHRINK_STAGE_PAYLOAD))

    @property
    def grow_copy_feasible(self) -> str:
        """Case grow: M rewritten to the 128-byte stage through its own handle."""
        return self.copy_feasible("grow", len(GROW_STAGE_PAYLOAD))

    @property
    def competing_opens_refused(self) -> str:
        """Ordinary read/write and relative DELETE refused while M is held.

        The attributes-only observation is deliberately excluded.
        """
        facts = self.facts("competing_opens")
        if (
            facts["m_open"] == "succeeded"
            and facts["ordinary_read_open"] == f"winerror:{ERROR_SHARING_VIOLATION}"
            and facts["ordinary_write_open"] == f"winerror:{ERROR_SHARING_VIOLATION}"
            and facts["relative_delete_open"] == f"0x{STATUS_SHARING_VIOLATION:08X}"
            and facts["m_rewind"] == "succeeded"
            and facts["m_identity_unchanged"] is True
            and facts["m_bytes_unchanged"] is True
            and facts["main_name_label"] == "M"
        ):
            return "refused"
        return "unclassified"

    def existing_holder_blocks(self, case: str, holder_key: str) -> str:
        """Exclusive open refused because of an earlier shared holder."""
        facts = self.facts(case)
        if facts["exclusive_open"] == "succeeded":
            return "unexpected_success"
        unchanged = (
            facts["m_identity_unchanged"] is True
            and facts["m_bytes_unchanged"] is True
            and facts["main_name_label"] == "M"
        )
        if (
            facts[holder_key] == "succeeded"
            and facts["exclusive_open"] == f"0x{STATUS_SHARING_VIOLATION:08X}"
            and unchanged
            and facts.get("fresh_reader_open", "succeeded") == "succeeded"
        ):
            return "refused"
        return "unclassified"

    @property
    def existing_reader_blocks(self) -> str:
        """Case existing_reader: refused / unexpected_success / unclassified."""
        return self.existing_holder_blocks("existing_reader", "reader_open")

    @property
    def existing_writer_blocks(self) -> str:
        """Case existing_writer: refused / unexpected_success / unclassified."""
        return self.existing_holder_blocks("existing_writer", "writer_open")

    @property
    def sidecar_name_reserved(self) -> str:
        """Held guard reserves its name; DELETE succeeds only after release."""
        facts = self.facts("reserved_sidecar")
        if (
            facts["guard_create"] == "succeeded"
            and facts["second_create"] == f"0x{STATUS_OBJECT_NAME_COLLISION:08X}"
            and facts["ordinary_write_open"] == f"winerror:{ERROR_SHARING_VIOLATION}"
            and facts["relative_delete_open"] == f"0x{STATUS_SHARING_VIOLATION:08X}"
            and facts["guard_identity_unchanged"] is True
            and type(facts["guard_held_end_of_file"]) is int
            and facts["guard_held_end_of_file"] == 0
            and type(facts["guard_fresh_end_of_file"]) is int
            and facts["guard_fresh_end_of_file"] == 0
            and facts["guard_name_label"] == "G"
            and facts["guard_close"] == "succeeded"
            and facts["released_delete_open"] == "succeeded"
            and facts["released_identity_matches"] is True
            and facts["released_name_label"] == "G"
        ):
            return "reserved_while_held"
        return "unclassified"

    @property
    def migration_ready(self) -> bool:
        """This fixture can never establish migration readiness."""
        return False

    def to_json(self) -> str:
        """Serialize safe fields and derived labels; no paths, IDs or contents."""
        payload = asdict(self)
        payload.update(
            status=self.status,
            shrink_copy_feasible=self.shrink_copy_feasible,
            grow_copy_feasible=self.grow_copy_feasible,
            competing_opens_refused=self.competing_opens_refused,
            existing_reader_blocks=self.existing_reader_blocks,
            existing_writer_blocks=self.existing_writer_blocks,
            sidecar_name_reserved=self.sidecar_name_reserved,
            migration_ready=self.migration_ready,
        )
        return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class FrozenCopyCase:
    """One frozen-copy-v1 case: fixed ordered fact keys with safe values only.

    Booleans, labels (M/S/B/other/absent), "succeeded", raw codes (including
    sqlite:N extended codes), None when not reached; non-negative int64 values
    ONLY at the named length/count facts. Never paths, IDs, digests or rows.
    """

    SOURCE_FACTS = (
        "m_created",
        "source_initialized",
        "source_journal_name",
        "source_wal_name",
        "source_shm_name",
        "m_open",
        "m_identity_matches_created",
        "m_held_end_of_file",
        "m_size_within_limit",
        "m_read",
        "m_read_length",
    )
    BEFORE_COPY_SIDECARS = (
        "snapshot_journal_before",
        "snapshot_wal_before",
        "snapshot_shm_before",
        "backup_journal_before",
        "backup_wal_before",
        "backup_shm_before",
    )
    AFTER_BACKUP_SIDECARS = (
        "snapshot_journal_after_backup",
        "snapshot_wal_after_backup",
        "snapshot_shm_after_backup",
        "backup_journal_after_backup",
        "backup_wal_after_backup",
        "backup_shm_after_backup",
    )
    AFTER_VERIFY_SIDECARS = (
        "snapshot_journal_after_verify",
        "snapshot_wal_after_verify",
        "snapshot_shm_after_verify",
        "backup_journal_after_verify",
        "backup_wal_after_verify",
        "backup_shm_after_verify",
    )
    FACTS = {
        "held_copy_backup": (
            *SOURCE_FACTS,
            "snapshot_create",
            "snapshot_write",
            "snapshot_identity_distinct",
            "snapshot_same_volume",
            "snapshot_close",
            "snapshot_bytes_equal",
            "backup_create",
            "backup_identity_distinct",
            "backup_same_volume",
            *BEFORE_COPY_SIDECARS,
            "backup",
            "backup_callbacks",
            *AFTER_BACKUP_SIDECARS,
            "snapshot_identity_after_backup",
            "backup_identity_after_backup",
            "snapshot_verify",
            "snapshot_integrity_ok",
            "snapshot_foreign_keys_ok",
            "snapshot_schema_matches",
            "snapshot_account_rows_match",
            "snapshot_flow_rows_match",
            "snapshot_account_count",
            "snapshot_flow_count",
            "backup_verify",
            "backup_integrity_ok",
            "backup_foreign_keys_ok",
            "backup_schema_matches",
            "backup_account_rows_match",
            "backup_flow_rows_match",
            "backup_account_count",
            "backup_flow_count",
            *AFTER_VERIFY_SIDECARS,
            "snapshot_name_label",
            "backup_name_label",
            "snapshot_identity_final",
            "backup_identity_final",
            "snapshot_end_of_file_final",
            "backup_end_of_file_final",
            "m_rewind",
            "m_bytes_unchanged",
            "m_identity_unchanged",
            "m_end_of_file_unchanged",
            "main_name_label",
        ),
        "held_original_sqlite_refused": (
            *SOURCE_FACTS,
            "native_reader_open",
            "sqlite_connect",
            "sqlite_query",
            "m_rewind",
            "m_bytes_unchanged",
            "m_identity_unchanged",
            "main_name_label",
            "source_journal_after",
            "source_wal_after",
            "source_shm_after",
        ),
    }
    INTEGER_FACTS = frozenset(
        {
            "m_held_end_of_file",
            "m_read_length",
            "backup_callbacks",
            "snapshot_account_count",
            "snapshot_flow_count",
            "backup_account_count",
            "backup_flow_count",
            "snapshot_end_of_file_final",
            "backup_end_of_file_final",
        }
    )

    case: str
    fixture_name: str | None
    facts: dict
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    def __post_init__(self) -> None:
        """Fixed case and keys; integers only at named keys; structured strings."""
        if self.case not in FROZEN_CASES:
            raise ValueError("frozen_case_unknown")
        if tuple(self.facts) != self.FACTS[self.case]:
            raise ValueError("frozen_facts_unknown")
        for key, value in self.facts.items():
            if value is None:
                continue
            if key in self.INTEGER_FACTS:
                if type(value) is not int or not 0 <= value < 1 << 63:
                    raise ValueError("frozen_fact_unsafe")
            elif type(value) is bool:
                continue
            elif type(value) is not str or not re.fullmatch(FROZEN_FACT_PATTERN, value):
                raise ValueError("frozen_fact_unsafe")


@dataclass(frozen=True)
class FrozenCopyReport:
    """frozen-copy-v1 report: observed facts and narrow derived labels.

    "collected" means every required fact was recorded, never a safety pass;
    migration_ready is always False.
    """

    # Exact expected values of every non-length fact for the positive label.
    SOURCE_EXPECTED = {
        "m_created": "succeeded",
        "source_initialized": "succeeded",
        "source_journal_name": "absent",
        "source_wal_name": "absent",
        "source_shm_name": "absent",
        "m_open": "succeeded",
        "m_identity_matches_created": True,
        "m_size_within_limit": True,
        "m_read": "succeeded",
    }
    COPY_EXPECTED = {
        **SOURCE_EXPECTED,
        "snapshot_create": "succeeded",
        "snapshot_write": "succeeded",
        "snapshot_identity_distinct": True,
        "snapshot_same_volume": True,
        "snapshot_close": "succeeded",
        "snapshot_bytes_equal": True,
        "backup_create": "succeeded",
        "backup_identity_distinct": True,
        "backup_same_volume": True,
        **dict.fromkeys(FrozenCopyCase.BEFORE_COPY_SIDECARS, "absent"),
        "backup": "succeeded",
        **dict.fromkeys(FrozenCopyCase.AFTER_BACKUP_SIDECARS, "absent"),
        "snapshot_identity_after_backup": True,
        "backup_identity_after_backup": True,
        "snapshot_verify": "succeeded",
        "snapshot_integrity_ok": True,
        "snapshot_foreign_keys_ok": True,
        "snapshot_schema_matches": True,
        "snapshot_account_rows_match": True,
        "snapshot_flow_rows_match": True,
        "snapshot_account_count": len(ACCOUNT_ROWS),
        "snapshot_flow_count": len(FLOW_ROWS),
        "backup_verify": "succeeded",
        "backup_integrity_ok": True,
        "backup_foreign_keys_ok": True,
        "backup_schema_matches": True,
        "backup_account_rows_match": True,
        "backup_flow_rows_match": True,
        "backup_account_count": len(ACCOUNT_ROWS),
        "backup_flow_count": len(FLOW_ROWS),
        **dict.fromkeys(FrozenCopyCase.AFTER_VERIFY_SIDECARS, "absent"),
        "snapshot_name_label": "S",
        "backup_name_label": "B",
        "snapshot_identity_final": True,
        "backup_identity_final": True,
        "m_rewind": "succeeded",
        "m_bytes_unchanged": True,
        "m_identity_unchanged": True,
        "m_end_of_file_unchanged": True,
        "main_name_label": "M",
    }
    CONTROL_EXPECTED = {
        **SOURCE_EXPECTED,
        "native_reader_open": f"winerror:{ERROR_SHARING_VIOLATION}",
        "m_rewind": "succeeded",
        "m_bytes_unchanged": True,
        "m_identity_unchanged": True,
        "main_name_label": "M",
        "source_journal_after": "absent",
        "source_wal_after": "absent",
        "source_shm_after": "absent",
    }

    protocol: str
    source_sha256: dict
    python: str
    sqlite_version: str | None
    windows_build: int
    cases: tuple[FrozenCopyCase, ...]

    def __post_init__(self) -> None:
        """Require every fixed case once, in order, and a safe SQLite version."""
        if tuple(c.case for c in self.cases) != FROZEN_CASES:
            raise ValueError("report_cases_incomplete")
        if self.sqlite_version is not None and (
            type(self.sqlite_version) is not str
            or not re.fullmatch(SQLITE_VERSION_PATTERN, self.sqlite_version)
        ):
            raise ValueError("report_sqlite_version_unsafe")

    def facts(self, case: str) -> dict:
        """The recorded facts of one case."""
        return next(c.facts for c in self.cases if c.case == case)

    @staticmethod
    def primary_sqlite_code(value) -> int | None:
        """Primary result code (low byte) of a recorded sqlite:N fact, else None."""
        if type(value) is not str:
            return None
        match = re.fullmatch(r"sqlite:([0-9]+)", value)
        return int(match.group(1)) & 0xFF if match else None

    def query_exempt(self) -> bool:
        """The control query is known not-attempted after a primary CANTOPEN connect."""
        facts = self.facts("held_original_sqlite_refused")
        return (
            self.primary_sqlite_code(facts["sqlite_connect"]) == SQLITE_CANTOPEN
            and facts["sqlite_query"] is None
        )

    @property
    def status(self) -> str:
        """Collected only if every required fact is present without lifecycle error."""
        for case in self.cases:
            if case.lifecycle_error_type is not None:
                return "incomplete"
            for key, value in case.facts.items():
                if value is None and not (
                    key == "sqlite_query"
                    and case.case == "held_original_sqlite_refused"
                    and self.query_exempt()
                ):
                    return "incomplete"
        return "collected"

    @staticmethod
    def matches(facts: dict, expected: dict) -> bool:
        """Every expected fact equal with the exact type; lengths bounded and equal."""
        exact = all(
            type(facts[key]) is type(value) and facts[key] == value
            for key, value in expected.items()
        )
        lengths = (facts["m_held_end_of_file"], facts["m_read_length"])
        return (
            exact
            and all(type(length) is int for length in lengths)
            and 0 < lengths[0] == lengths[1] <= MAX_FIXTURE_BYTES
        )

    @property
    def backup_access_feasible(self) -> str:
        """yes only with every copy step, absence, rebinding, schema and row fact."""
        case = next(c for c in self.cases if c.case == "held_copy_backup")
        facts = case.facts
        callbacks = facts["backup_callbacks"]
        copy_lengths = (
            facts["snapshot_end_of_file_final"],
            facts["backup_end_of_file_final"],
        )
        if (
            case.lifecycle_error_type is None
            and self.matches(facts, self.COPY_EXPECTED)
            and type(callbacks) is int
            and 1 <= callbacks <= BACKUP_MAX_CALLBACKS
            and all(
                type(length) is int and length == facts["m_read_length"]
                for length in copy_lengths
            )
        ):
            return "yes"
        return "unclassified"

    @property
    def sqlite_open_refused(self) -> str:
        """refused_unattributed only with primary CANTOPEN, native 32, M unchanged.

        Never attributes the SQLite failure to sharing; other codes, missing
        codes and unexpected successes are unclassified.
        """
        case = next(c for c in self.cases if c.case == "held_original_sqlite_refused")
        facts = case.facts
        if case.lifecycle_error_type is not None or not self.matches(
            facts, self.CONTROL_EXPECTED
        ):
            return "unclassified"
        connect, query = facts["sqlite_connect"], facts["sqlite_query"]
        connect_refused = (
            self.primary_sqlite_code(connect) == SQLITE_CANTOPEN and query is None
        )
        query_refused = (
            connect == "succeeded"
            and self.primary_sqlite_code(query) == SQLITE_CANTOPEN
        )
        return (
            "refused_unattributed"
            if connect_refused or query_refused
            else ("unclassified")
        )

    @property
    def migration_ready(self) -> bool:
        """This fixture can never establish migration readiness."""
        return False

    def to_json(self) -> str:
        """Serialize safe fields and derived labels; no paths, IDs or contents."""
        payload = asdict(self)
        payload.update(
            status=self.status,
            backup_access_feasible=self.backup_access_feasible,
            sqlite_open_refused=self.sqlite_open_refused,
            migration_ready=self.migration_ready,
        )
        return json.dumps(payload, indent=2)


@dataclass(frozen=True)
class EmptySidecarCase:
    """One empty-sidecar-v1 case: fixed ordered fact keys with safe values only.

    Labels (M/W/H/other/absent), journal-mode labels (delete/wal/other),
    "succeeded", raw codes, booleans, None when not reached; non-negative ints
    ONLY at main/sidecar length keys and 0..255 ONLY at header-byte keys.
    """

    POINT_KEYS = (
        "reached",
        "main_label",
        "main_length",
        "header_same_object",
        "header_18",
        "header_19",
        "journal_label",
        "wal_label",
        "shm_label",
    )
    SIDECAR_LENGTH_KEYS = ("wal_length", "shm_length")
    POINTS = ("clean", "created", "after_read", "after_write", "final")
    PHASE_FACTS = (
        "c1",
        "c1_journal_mode",
        "c1_account_rows_match",
        "c1_flow_rows_match",
        "c2",
        "c2_mode_before",
        "c2_foreign_keys_on",
        "c2_inserted",
        "c2_mode_after",
        "c3",
        "c3_journal_mode",
        "c3_account_rows_match",
        "c3_flow_rows_match",
        "c3_schema_matches",
        "c3_integrity_ok",
        "c3_foreign_keys_ok",
    )
    FACTS = {
        "fresh_empty_sidecars": (
            "m_created",
            "source_initialized",
            *(f"clean_{key}" for key in POINT_KEYS),
            "w_create",
            "h_create",
            "sidecars_distinct_same_volume",
            *(f"created_{key}" for key in POINT_KEYS + SIDECAR_LENGTH_KEYS),
            *PHASE_FACTS[:4],
            *(f"after_read_{key}" for key in POINT_KEYS + SIDECAR_LENGTH_KEYS),
            *PHASE_FACTS[4:9],
            *(f"after_write_{key}" for key in POINT_KEYS + SIDECAR_LENGTH_KEYS),
            *PHASE_FACTS[9:],
            *(f"final_{key}" for key in POINT_KEYS + SIDECAR_LENGTH_KEYS),
        ),
        "no_sidecar_baseline": (
            "m_created",
            "source_initialized",
            *(f"clean_{key}" for key in POINT_KEYS),
            *PHASE_FACTS[:4],
            *(f"after_read_{key}" for key in POINT_KEYS),
            *PHASE_FACTS[4:9],
            *(f"after_write_{key}" for key in POINT_KEYS),
            *PHASE_FACTS[9:],
            *(f"final_{key}" for key in POINT_KEYS),
        ),
    }
    LENGTH_SUFFIXES = ("_main_length", "_wal_length", "_shm_length")
    HEADER_SUFFIXES = ("_header_18", "_header_19")

    case: str
    fixture_name: str | None
    facts: dict
    lifecycle_error_type: str | None = None
    lifecycle_winerror: int | None = None

    @classmethod
    def new_facts(cls, case: str) -> dict:
        """Fresh facts: every point's `reached` False, every other fact None."""
        return {
            key: False if key.endswith("_reached") else None for key in cls.FACTS[case]
        }

    def __post_init__(self) -> None:
        """Fixed case and keys; integers only at named keys; structured strings."""
        if self.case not in EMPTY_CASES:
            raise ValueError("empty_case_unknown")
        if tuple(self.facts) != self.FACTS[self.case]:
            raise ValueError("empty_facts_unknown")
        for key, value in self.facts.items():
            if value is None:
                continue
            if key.endswith(self.LENGTH_SUFFIXES):
                if type(value) is not int or not 0 <= value < 1 << 63:
                    raise ValueError("empty_fact_unsafe")
            elif key.endswith(self.HEADER_SUFFIXES):
                if type(value) is not int or not 0 <= value <= 255:
                    raise ValueError("empty_fact_unsafe")
            elif type(value) is bool:
                continue
            elif type(value) is not str or not re.fullmatch(EMPTY_FACT_PATTERN, value):
                raise ValueError("empty_fact_unsafe")


@dataclass(frozen=True)
class EmptySidecarReport:
    """empty-sidecar-v1 report: observed facts and one narrow derived answer.

    "collected" means every fact was recorded, never a safety pass;
    migration_ready is always False.
    """

    STEP_FACTS = frozenset(
        {"m_created", "source_initialized", "w_create", "h_create", "c1", "c2", "c3"}
    )
    MODE_FACTS = frozenset(
        {"c1_journal_mode", "c2_mode_before", "c2_mode_after", "c3_journal_mode"}
    )
    TRUE_FACTS = frozenset(
        {
            "sidecars_distinct_same_volume",
            "c1_account_rows_match",
            "c1_flow_rows_match",
            "c2_foreign_keys_on",
            "c2_inserted",
            "c3_account_rows_match",
            "c3_flow_rows_match",
            "c3_schema_matches",
            "c3_integrity_ok",
            "c3_foreign_keys_ok",
        }
    )

    protocol: str
    source_sha256: dict
    python: str
    sqlite_version: str | None
    windows_build: int
    cases: tuple[EmptySidecarCase, ...]

    def __post_init__(self) -> None:
        """Require every fixed case once, in order, and a safe SQLite version."""
        if tuple(c.case for c in self.cases) != EMPTY_CASES:
            raise ValueError("report_cases_incomplete")
        if self.sqlite_version is not None and (
            type(self.sqlite_version) is not str
            or not re.fullmatch(SQLITE_VERSION_PATTERN, self.sqlite_version)
        ):
            raise ValueError("report_sqlite_version_unsafe")

    @property
    def status(self) -> str:
        """Collected only if every point was reached, every fact is present and
        no lifecycle error occurred."""
        if any(
            c.lifecycle_error_type is not None
            or any(
                value is not True if key.endswith("_reached") else value is None
                for key, value in c.facts.items()
            )
            for c in self.cases
        ):
            return "incomplete"
        return "collected"

    def expected(self, case: str, key: str):
        """The literal expected value of one non-length fact."""
        if key in self.STEP_FACTS:
            return "succeeded"
        if key in self.MODE_FACTS:
            return "delete"
        if key in self.TRUE_FACTS:
            return True
        point = next(p for p in EmptySidecarCase.POINTS if key.startswith(p + "_"))
        field = key[len(point) + 1 :]
        created = case == "fresh_empty_sidecars" and point != "clean"
        return {
            "reached": True,
            "main_label": "M",
            "header_same_object": True,
            "header_18": ROLLBACK_FORMAT_VERSION,
            "header_19": ROLLBACK_FORMAT_VERSION,
            "journal_label": "absent",
            "wal_label": "W" if created else "absent",
            "shm_label": "H" if created else "absent",
            "wal_length": 0,
            "shm_length": 0,
        }[field]

    def case_matches(self, case: EmptySidecarCase) -> bool:
        """Every fact equals its literal expectation; main length in 100..4096."""
        if case.lifecycle_error_type is not None:
            return False
        for key, value in case.facts.items():
            if key.endswith("_main_length"):
                if type(value) is not int or not (
                    EMPTY_MIN_MAIN_BYTES <= value <= MAX_FIXTURE_BYTES
                ):
                    return False
                continue
            expected = self.expected(case.case, key)
            if type(value) is not type(expected) or value != expected:
                return False
        return True

    @property
    def rollback_ignores_empty_sidecars(self) -> str:
        """ignored only if BOTH complete cases match every literal fact."""
        if self.status == "collected" and all(
            self.case_matches(case) for case in self.cases
        ):
            return "ignored"
        return "unclassified"

    @property
    def migration_ready(self) -> bool:
        """This fixture can never establish migration readiness."""
        return False

    def to_json(self) -> str:
        """Serialize safe fields and the derived answer; no paths, IDs or contents."""
        payload = asdict(self)
        payload.update(
            status=self.status,
            rollback_ignores_empty_sidecars=self.rollback_ignores_empty_sidecars,
            migration_ready=self.migration_ready,
        )
        return json.dumps(payload, indent=2)
