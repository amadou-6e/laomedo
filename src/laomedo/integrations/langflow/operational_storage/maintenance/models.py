"""Canonical nonsecret intent, preservation checkpoints and inspection contracts."""

from enum import Enum
from hashlib import sha256
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    AUTOINDEX_PREFIX,
    IDENTIFIER_PATTERN,
    MAX_ROW_COUNT,
    NATIVE_MIGRATION_HEAD,
    PROJECT_TABLE,
    RESERVED_PREFIX,
    SEQUENCE_TABLE,
    VERSION_TABLE,
)

Identifier = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN)]


class MaintenancePhase(str, Enum):
    """Ordered observed checkpoints; none independently authorizes database effects."""

    INTENT = "intent"
    BACKED_UP = "backed_up"
    STAGED = "staged"
    OPERATIONS_WAL_ARCHIVED = "operations_wal_archived"
    OPERATIONS_SHM_ARCHIVED = "operations_shm_archived"
    OPERATIONS_ROLLBACK_JOURNAL_ARCHIVED = "operations_rollback_journal_archived"
    OPERATIONS_PUBLICATION_PENDING = "operations_publication_pending"
    OPERATIONS_PUBLISHED = "operations_published"
    IDENTITY_WAL_ARCHIVED = "identity_wal_archived"
    IDENTITY_SHM_ARCHIVED = "identity_shm_archived"
    IDENTITY_ROLLBACK_JOURNAL_ARCHIVED = "identity_rollback_journal_archived"
    IDENTITY_REWRITE_PENDING = "identity_rewrite_pending"
    IDENTITY_REWRITTEN = "identity_rewritten"
    VERIFIED = "verified"
    COMPLETED = "completed"


class MaintenanceStatus(BaseModel):
    """Observable checkpoint for a pending or archived operation."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    status: Literal["observed", "abandoned"]
    phase: MaintenancePhase


class MaintenanceIntent(BaseModel):
    """Identify one operation without paths, row data or credential authority."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    version: Literal[2] = Field(description="Explicit in-place preservation protocol.")
    operation_id: UUID = Field(
        description="Exact offline operation UUID, never a user ID."
    )

    @field_validator("version", mode="before")
    @classmethod
    def require_integer_version(cls, value: object) -> int:
        """Validate the JSON type before the literal check compares values."""
        if type(value) is not int:
            raise ValueError("maintenance_protocol_invalid")
        return value


class MaintenanceRecord(MaintenanceIntent):
    """One reported checkpoint; completion does not clear the startup marker."""

    phase: MaintenancePhase = Field(
        description="Last explicitly recorded ordered checkpoint."
    )

    def advance(self, phase: MaintenancePhase) -> "MaintenanceRecord":
        """Produce only the immediate successor; reject repeats, jumps and completion."""
        phases = tuple(MaintenancePhase)
        index = phases.index(self.phase) + 1
        if index == len(phases) or phases[index] != phase:
            raise MaintenanceError()
        return MaintenanceRecord(
            version=self.version, operation_id=self.operation_id, phase=phase
        )


class ArtifactMeasurement(BaseModel):
    """Private measurement of one held, unaliased file."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    device: int = Field(ge=0, repr=False)
    inode: int = Field(gt=0, repr=False)
    size: int = Field(gt=0, le=MAX_ROW_COUNT)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)


class PreparationOrigin(MaintenanceIntent):
    """Bind the original installed objects before any preparation artifacts are written."""

    source: ArtifactMeasurement = Field(repr=False)
    profile_marker: ArtifactMeasurement = Field(repr=False)
    signing_key: ArtifactMeasurement = Field(repr=False)

    def matches_marker_bytes(self, marker: bytes) -> bool:
        """Check the marker contents even after a copy is archived at a new file ID."""
        return (len(marker), sha256(marker).hexdigest()) == (
            self.profile_marker.size,
            self.profile_marker.sha256,
        )

    def matches_preparation(self, prepared: "PreparedDatabases") -> bool:
        """Require both records to describe the same original database and operation."""
        return (self.version, self.operation_id, self.source) == (
            prepared.version,
            prepared.operation_id,
            prepared.source,
        )


class IdentityRewriteMethod(str, Enum):
    """A planned, same-file rewrite and its matching recovery interpretation."""

    OVERWRITE = "overwrite"
    TRUNCATE_AND_COPY = "truncate_and_copy"


class PreparedDatabases(MaintenanceIntent):
    """Bind the exact preparation artifacts before the staged checkpoint."""

    source: ArtifactMeasurement = Field(repr=False)
    backup: ArtifactMeasurement = Field(repr=False)
    identity: ArtifactMeasurement = Field(repr=False)
    operations: ArtifactMeasurement = Field(repr=False)
    identity_rewrite_method: IdentityRewriteMethod = IdentityRewriteMethod.OVERWRITE

    @model_validator(mode="after")
    def verify_distinct_artifacts(self) -> "PreparedDatabases":
        artifacts = (self.source, self.backup, self.identity, self.operations)
        if (
            len({(artifact.device, artifact.inode) for artifact in artifacts}) != 4
            or self.source.size != self.backup.size
            or self.source.sha256 != self.backup.sha256
        ):
            raise ValueError("maintenance_artifacts_invalid")
        return self


class IdentityRecoveryState(str, Enum):
    """Relationship between the held identity file and the verified artifacts."""

    ORIGINAL = "original"
    COMPLETE = "complete"
    ORIGINAL_AND_COMPLETE = "original_and_complete"
    POSSIBLE_PARTIAL_REWRITE = "possible_partial_rewrite"
    POSSIBLE_INTERRUPTED_TRUNCATION = "possible_interrupted_truncation"
    UNRECOGNIZED = "unrecognized"


class OperationsRecoveryState(str, Enum):
    """The one admitted location of the prepared operations database."""

    STAGED = "staged"
    PUBLISHED = "published"


class ProfileMarkerState(str, Enum):
    """Observed legacy-launch fence state under a pending operation."""

    ORIGINAL = "original"
    ORIGINAL_ARCHIVED = "original_archived"
    CATALOG_MARKER_PUBLISHED = "catalog_marker_published"


class RecoveryObservation(MaintenanceRecord):
    """Read-only facts for review while the installation remains stopped."""

    identity: IdentityRecoveryState
    operations: OperationsRecoveryState


class CatalogObjectType(str, Enum):
    """`sqlite_schema` object types a trusted catalog may list."""

    TABLE = "table"
    INDEX = "index"
    VIEW = "view"
    TRIGGER = "trigger"


class CatalogObject(BaseModel):
    """One exact expected `sqlite_schema` row of the pinned native installation.

    No generic `sqlite_*` exemption exists: only an exact autoindex of its table
    with SQL None, or the `sqlite_sequence` table, may use the reserved prefix.
    """

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    type: CatalogObjectType = Field(description="Exact sqlite_schema object type.")
    name: Identifier = Field(description="Exact object name.")
    table_name: Identifier = Field(
        description="Exact sqlite_schema tbl_name; equals name for tables and views."
    )
    sql: str | None = Field(
        description=(
            "Exact stored SQL without surrounding whitespace; internal whitespace "
            "and line endings are significant. None only for an autoindex."
        )
    )

    @model_validator(mode="after")
    def check_object(self) -> "CatalogObject":
        """Refuse reserved names, wrong parents and non-exact SQL."""
        internal = self.name.startswith(RESERVED_PREFIX)
        if self.type in (CatalogObjectType.TABLE, CatalogObjectType.VIEW) and (
            self.table_name != self.name
        ):
            raise ValueError("inspection_catalog_invalid")
        if internal:
            autoindex = (
                self.type is CatalogObjectType.INDEX
                and self.sql is None
                and re.fullmatch(
                    re.escape(AUTOINDEX_PREFIX + self.table_name) + r"_[1-9][0-9]*",
                    self.name,
                )
            )
            sequence = (
                self.type is CatalogObjectType.TABLE
                and self.name == SEQUENCE_TABLE
                and self.sql is not None
            )
            if not (autoindex or sequence):
                raise ValueError("inspection_catalog_invalid")
        elif self.sql is None:
            raise ValueError("inspection_catalog_invalid")
        if self.sql is not None and (not self.sql or self.sql != self.sql.strip()):
            raise ValueError("inspection_catalog_invalid")
        return self


class CatalogForeignKey(BaseModel):
    """One ordered, possibly composite foreign-key constraint tuple."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    child_table: Identifier = Field(description="Referencing table.")
    child_columns: tuple[Identifier, ...] = Field(
        min_length=1, description="Referencing columns in constraint order."
    )
    parent_table: Identifier = Field(description="Referenced table.")
    parent_columns: tuple[Identifier | None, ...] = Field(
        min_length=1,
        description=(
            "Referenced columns in constraint order, as PRAGMA foreign_key_list "
            "reports them; None where SQLite reports an implicit primary key."
        ),
    )

    @model_validator(mode="after")
    def check_arity(self) -> "CatalogForeignKey":
        """Require one parent position per child column."""
        if len(self.child_columns) != len(self.parent_columns):
            raise ValueError("inspection_catalog_invalid")
        return self


class InstallationCatalog(BaseModel):
    """Trusted expected schema and memberships of the pinned native installation.

    Injected by a reviewed caller; never derived from a candidate database.
    Populated store tables outside `classified_tables` and populated tables
    outside both stores are refused; nothing is allowed by default.
    """

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    native_revision: str = Field(description="Pinned native migration head.")
    objects: tuple[CatalogObject, ...] = Field(
        min_length=1, description="Every expected sqlite_schema row."
    )
    foreign_keys: tuple[CatalogForeignKey, ...] = Field(
        description="Every expected foreign-key constraint tuple."
    )
    operational_tables: frozenset[Identifier] = Field(
        description="Tables owned by the separate operations store."
    )
    identity_tables: frozenset[Identifier] = Field(
        description="Tables that remain in the identity store."
    )
    classified_tables: frozenset[Identifier] = Field(
        description=(
            "Store tables whose populated rows have a reviewed secret and "
            "configuration classification. Empty means none are classified."
        )
    )
    autoincrement_tables: frozenset[Identifier] = Field(
        description="Canonical AUTOINCREMENT tables; requires sqlite_sequence."
    )

    @model_validator(mode="after")
    def check_catalog(self) -> "InstallationCatalog":
        """Refuse inconsistent names, memberships, internal objects and FKs."""
        names = [item.name for item in self.objects]
        tables = self.tables
        relations = tables | {
            item.name for item in self.objects if item.type is CatalogObjectType.VIEW
        }
        internal = {VERSION_TABLE, SEQUENCE_TABLE}
        stores = self.operational_tables | self.identity_tables
        if (
            self.native_revision != NATIVE_MIGRATION_HEAD
            or len(names) != len(set(names))
            or any(item.table_name not in relations for item in self.objects)
            or any(
                item.type is CatalogObjectType.INDEX and item.table_name not in tables
                for item in self.objects
            )
            or VERSION_TABLE not in tables
            or PROJECT_TABLE not in self.operational_tables
            or self.operational_tables & self.identity_tables
            or not stores <= tables - internal
            or not self.classified_tables <= stores
            or not self.autoincrement_tables <= tables - internal
            or (SEQUENCE_TABLE in tables) != bool(self.autoincrement_tables)
        ):
            raise ValueError("inspection_catalog_invalid")
        constraints = [
            (key.child_table, key.child_columns, key.parent_table, key.parent_columns)
            for key in self.foreign_keys
        ]
        if len(constraints) != len(set(constraints)) or any(
            key.child_table not in tables or key.parent_table not in tables
            for key in self.foreign_keys
        ):
            raise ValueError("inspection_catalog_invalid")
        return self

    @property
    def tables(self) -> frozenset[str]:
        """Names of every catalog table, including internal tables."""
        return frozenset(
            item.name for item in self.objects if item.type is CatalogObjectType.TABLE
        )


class InspectionRefusal(str, Enum):
    """Fixed safe refusal codes, one per ordered inspection check."""

    EXTRA_OBJECTS = "extra_objects"
    UNRECOGNIZED_SCHEMA = "unrecognized_schema"
    CORRUPT = "corrupt"
    UNRECOGNIZED_VERSION = "unrecognized_version"
    FOREIGN_KEY_VIOLATION = "foreign_key_violation"
    INCOMING_OPERATIONAL_REFERENCE = "incoming_operational_reference"
    PROJECT_AUTHENTICATION_PRESENT = "project_authentication_present"
    SECRET_CONFIGURATION_UNCLASSIFIED = "secret_configuration_unclassified"
    UNSUPPORTED_POPULATED_TABLE = "unsupported_populated_table"


class TableCount(BaseModel):
    """Aggregate row count of one catalog table; never row contents."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    name: Identifier = Field(description="Catalog table name.")
    rows: int = Field(
        ge=0, le=MAX_ROW_COUNT, description="Row count, a non-bool signed-64 value."
    )


class InspectionReport(BaseModel):
    """Safe inspection outcome: one refusal code, or admitted aggregate counts.

    Admitted means recognized against the injected catalog at inspection time;
    it grants no custody, exclusion, migration or apply authority.
    """

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )

    version: Literal[1] = Field(default=1, description="Fixed report version.")
    status: Literal["admitted", "refused"] = Field(description="Inspection outcome.")
    refusal: InspectionRefusal | None = Field(
        description="First failed check when refused; None when admitted."
    )
    native_revision: str | None = Field(
        description="Pinned migration head when admitted; None when refused."
    )
    tables: tuple[TableCount, ...] = Field(
        description="Counts of every catalog table by name when admitted; else empty."
    )

    @model_validator(mode="after")
    def check_outcome(self) -> "InspectionReport":
        """Admitted carries the head and sorted counts; refused carries only a code."""
        names = [item.name for item in self.tables]
        if self.status == "admitted":
            valid = (
                self.refusal is None
                and self.native_revision == NATIVE_MIGRATION_HEAD
                and names == sorted(set(names))
            )
        else:
            valid = (
                self.refusal is not None
                and self.native_revision is None
                and not self.tables
            )
        if not valid:
            raise ValueError("inspection_report_invalid")
        return self

    @classmethod
    def refused(cls, refusal: InspectionRefusal) -> "InspectionReport":
        """Report one fixed refusal and nothing else."""
        return cls(status="refused", refusal=refusal, native_revision=None, tables=())

    @classmethod
    def admitted(cls, counts: dict[str, int]) -> "InspectionReport":
        """Report every catalog table's count under the pinned head."""
        return cls(
            status="admitted",
            refusal=None,
            native_revision=NATIVE_MIGRATION_HEAD,
            tables=tuple(
                TableCount(name=name, rows=rows)
                for name, rows in sorted(counts.items())
            ),
        )
