"""Safe fixture facts and report records; standard-library dataclasses only."""

from dataclasses import asdict, dataclass, field
import json

from relative_io.settings import (
    CASES,
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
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
