"""Safe fixture facts and report records; standard-library dataclasses only."""

from dataclasses import asdict, dataclass, field
import json
import re

from relative_io.settings import (
    ARCHIVE_CASES,
    ARCHIVE_FACT_PATTERN,
    CASES,
    FILE_ATTRIBUTE_DIRECTORY,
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
