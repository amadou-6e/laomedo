"""Canonical custody observations, admission manifest and publication plan.

Observations are facts a native transport REPORTS from held handles. These
models refuse inconsistent or incomplete reports and derive the ordered,
handle-relative publication plan. They perform no IO, cannot prove a report is
true or fresh, and grant no authority to publish.
"""

from enum import Enum
import json
import math
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from custody.errors import CustodyRefused
from custody.settings import (
    ANCHOR_NAME,
    ARCHIVE_SUFFIX,
    IDENTITY_DIRECTORY,
    MAIN_NAME,
    MAX_PUBLICATION_RECORD_BYTES,
    OPERATIONS_DIRECTORY,
    PUBLICATION_NAME,
    PUBLICATION_PENDING_NAME,
    SHM_SUFFIX,
    STAGE_SUFFIX,
    WAL_SUFFIX,
)


class CustodyModel(BaseModel):
    """Frozen strict base; validation errors never echo observed input."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )


class FileIdentity(CustodyModel):
    """Exact NTFS object identity from FILE_ID_INFO, never a path."""

    volume: int = Field(ge=0, lt=1 << 64, description="Volume serial number.")
    file_id: str = Field(
        pattern=r"^[0-9a-f]{32}$", description="Full 128-bit file ID, lowercase hex."
    )

    @model_validator(mode="after")
    def check_known(self) -> "FileIdentity":
        """Refuse the null identifier some filesystems report as unknown."""
        if int(self.file_id, 16) == 0:
            raise ValueError("custody_identity_unknown")
        return self


class ArtifactRole(str, Enum):
    """Distinct owned SQLite artifacts; sidecars are never implied by the main."""

    MAIN = "main"
    WAL = "wal"
    SHM = "shm"

    def file_name(self) -> str:
        """Exact single-component name inside the held store directory."""
        suffix = {ArtifactRole.WAL: WAL_SUFFIX, ArtifactRole.SHM: SHM_SUFFIX}
        return MAIN_NAME + suffix.get(self, "")


class StoreRole(str, Enum):
    """The two stores of the split; neither is a credential store."""

    IDENTITY = "identity"
    OPERATIONS = "operations"

    def directory_name(self) -> str:
        """Exact single-component directory name below the admitted state root."""
        if self is StoreRole.IDENTITY:
            return IDENTITY_DIRECTORY
        return OPERATIONS_DIRECTORY

    def stage_name(self) -> str:
        """Fixed stage name inside the held maintenance directory."""
        return f"{self.value}-{MAIN_NAME}{STAGE_SUFFIX}"

    def archive_name(self, role: ArtifactRole) -> str:
        """Fixed archive name in the held maintenance directory.

        Sidecars of either store; the main only for IDENTITY (v2 main archive).
        """
        if role is ArtifactRole.MAIN and self is not StoreRole.IDENTITY:
            raise CustodyRefused()
        return f"{self.value}-{role.file_name()}{ARCHIVE_SUFFIX}"


class PublicationAction(str, Enum):
    """One handle-relative non-replacing effect; none deletes, copies or falls back."""

    ARCHIVE_SIDECAR = "archive_sidecar"
    CONFIRM_SIDECAR_ABSENT = "confirm_sidecar_absent"
    ARCHIVE_MAIN = "archive_main"
    PUBLISH_MAIN = "publish_main"


class JournalPhase(str, Enum):
    """Exp-only mirror of the PROPOSED v2 MaintenancePhase (main-archive design).

    Production MaintenancePhase at 7b4bebb5 is unchanged and has no
    identity_main_archived. Extraction must use the reviewed production enum.
    """

    INTENT = "intent"
    BACKED_UP = "backed_up"
    STAGED = "staged"
    OPERATIONS_WAL_ARCHIVED = "operations_wal_archived"
    OPERATIONS_SHM_ARCHIVED = "operations_shm_archived"
    OPERATIONS_PUBLISHED = "operations_published"
    IDENTITY_WAL_ARCHIVED = "identity_wal_archived"
    IDENTITY_SHM_ARCHIVED = "identity_shm_archived"
    IDENTITY_MAIN_ARCHIVED = "identity_main_archived"
    IDENTITY_PUBLISHED = "identity_published"
    VERIFIED = "verified"
    COMPLETED = "completed"

    def publication_binding(
        self,
    ) -> tuple[StoreRole, ArtifactRole, frozenset[PublicationAction]] | None:
        """Exact store, role and allowed actions of a publication phase, else None."""
        operations, identity = StoreRole.OPERATIONS, StoreRole.IDENTITY
        main, wal, shm = ArtifactRole.MAIN, ArtifactRole.WAL, ArtifactRole.SHM
        confirm = frozenset({PublicationAction.CONFIRM_SIDECAR_ABSENT})
        sidecar = confirm | {PublicationAction.ARCHIVE_SIDECAR}
        archive_main = frozenset({PublicationAction.ARCHIVE_MAIN})
        publish = frozenset({PublicationAction.PUBLISH_MAIN})
        return {
            JournalPhase.OPERATIONS_WAL_ARCHIVED: (operations, wal, confirm),
            JournalPhase.OPERATIONS_SHM_ARCHIVED: (operations, shm, confirm),
            JournalPhase.OPERATIONS_PUBLISHED: (operations, main, publish),
            JournalPhase.IDENTITY_WAL_ARCHIVED: (identity, wal, sidecar),
            JournalPhase.IDENTITY_SHM_ARCHIVED: (identity, shm, sidecar),
            JournalPhase.IDENTITY_MAIN_ARCHIVED: (identity, main, archive_main),
            JournalPhase.IDENTITY_PUBLISHED: (identity, main, publish),
        }.get(self)


class ArtifactObservation(CustodyModel):
    """One artifact name as reported through its held store directory handle."""

    role: ArtifactRole
    identity: FileIdentity | None = Field(description="None means absent.")
    regular: bool = False
    reparse: bool = False
    links: int = Field(default=0, ge=0)
    exclusive: bool = Field(
        default=False, description="Reported held denying read and write sharing."
    )

    @model_validator(mode="after")
    def check_admitted(self) -> "ArtifactObservation":
        """Absent is explicit; present must be one held, unaliased regular file."""
        if self.identity is None:
            if self.regular or self.reparse or self.links or self.exclusive:
                raise ValueError("custody_absent_artifact_inconsistent")
        elif not self.regular or self.reparse or self.links != 1:
            raise ValueError("custody_artifact_unadmitted")
        elif not self.exclusive:
            raise ValueError("custody_artifact_not_excluded")
        return self


class DirectoryObservation(CustodyModel):
    """One held, anchored directory as reported through its own handle."""

    identity: FileIdentity
    name: str = Field(pattern=r"^[^\\/:*?\"<>|]+$", description="Final component.")
    reparse: bool
    local_fixed_ntfs: bool
    final_path_matches: bool = Field(
        description="Reported: handle's final path equals the expected path."
    )
    delete_sharing_denied: bool
    anchor: FileIdentity | None
    anchor_parent: FileIdentity | None
    anchor_name: str | None
    anchor_exclusive: bool = Field(
        description="Reported: anchor held without delete sharing."
    )

    @model_validator(mode="after")
    def check_admitted(self) -> "DirectoryObservation":
        """Sharing alone is insufficient (v1.8); require an in-place held anchor."""
        if self.name in (".", ".."):
            raise ValueError("custody_directory_name")
        if self.reparse:
            raise ValueError("custody_directory_reparse")
        if not self.local_fixed_ntfs:
            raise ValueError("custody_volume_unsupported")
        if not self.final_path_matches:
            raise ValueError("custody_directory_moved")
        if not self.delete_sharing_denied:
            raise ValueError("custody_directory_not_held")
        if self.anchor is None or not self.anchor_exclusive:
            raise ValueError("custody_directory_unanchored")
        # v1.9 protects only the directory the anchor keeps nonempty.
        if self.anchor_parent != self.identity or self.anchor_name != ANCHOR_NAME:
            raise ValueError("custody_anchor_misplaced")
        if self.anchor == self.identity:
            raise ValueError("custody_identity_collision")
        if self.anchor.volume != self.identity.volume:
            raise ValueError("custody_volume_mismatch")
        return self


class StoreObservation(CustodyModel):
    """One store directory with exactly its main, WAL and SHM observations."""

    store: StoreRole
    directory: DirectoryObservation
    artifacts: tuple[ArtifactObservation, ArtifactObservation, ArtifactObservation]

    @model_validator(mode="after")
    def check_admitted(self) -> "StoreObservation":
        """Fixed name, ordered roles, one volume, distinct objects, no orphan."""
        if self.directory.name != self.store.directory_name():
            raise ValueError("custody_directory_name")
        if tuple(a.role for a in self.artifacts) != tuple(ArtifactRole):
            raise ValueError("custody_artifact_roles")
        identities = self.identities()
        if len(set(identities)) != len(identities):
            raise ValueError("custody_identity_collision")
        if len({i.volume for i in identities}) != 1:
            raise ValueError("custody_volume_mismatch")
        if self.artifacts[0].identity is None and any(
            a.identity is not None for a in self.artifacts[1:]
        ):
            raise ValueError("custody_orphan_sidecar")
        return self

    def artifact(self, role: ArtifactRole) -> ArtifactObservation:
        """Return the observation for one exact role."""
        return self.artifacts[tuple(ArtifactRole).index(role)]

    def identities(self) -> tuple[FileIdentity, ...]:
        """Directory, anchor and present artifact identities in fixed order."""
        present = tuple(a.identity for a in self.artifacts if a.identity is not None)
        return (self.directory.identity, self.directory.anchor, *present)


class StageObservation(CustodyModel):
    """One prepared stage as reported through the held maintenance directory."""

    store: StoreRole
    identity: FileIdentity
    parent: FileIdentity
    name: str
    regular: bool
    reparse: bool
    links: int = Field(ge=0)
    exclusive: bool = Field(description="Reported held denying read/write sharing.")

    @model_validator(mode="after")
    def check_admitted(self) -> "StageObservation":
        """Fixed name; one held, unaliased regular file beside its parent."""
        if self.name != self.store.stage_name():
            raise ValueError("custody_stage_name")
        if not self.regular or self.reparse or self.links != 1:
            raise ValueError("custody_stage_unadmitted")
        if not self.exclusive:
            raise ValueError("custody_stage_not_excluded")
        if self.parent == self.identity:
            raise ValueError("custody_identity_collision")
        if self.parent.volume != self.identity.volume:
            raise ValueError("custody_volume_mismatch")
        return self


class PublicationStep(CustodyModel):
    """One journaled effect bound to exact held-directory and object identities.

    ARCHIVE renames `moved` from `name` in the store directory to
    `maintenance_name` in the maintenance directory. CONFIRM records an
    absent-sidecar transition. PUBLISH renames the stage from
    `maintenance_name` to `name`, requiring absence. Every effect has
    `replaced = None`. A step describes; it never authorizes.
    """

    phase: JournalPhase
    store: StoreRole
    role: ArtifactRole
    action: PublicationAction
    name: str
    maintenance_name: str | None
    store_directory: FileIdentity
    maintenance_directory: FileIdentity
    moved: FileIdentity | None
    replaced: FileIdentity | None

    @model_validator(mode="after")
    def check_consistent(self) -> "PublicationStep":
        """Phase table, fixed names, action shape and distinct objects."""
        binding = self.phase.publication_binding()
        if (
            binding is None
            or binding[:2] != (self.store, self.role)
            or self.action not in binding[2]
        ):
            raise ValueError("custody_step_phase")
        if self.name != self.role.file_name():
            raise ValueError("custody_step_name")
        sidecar = self.role is not ArtifactRole.MAIN
        if self.action is PublicationAction.ARCHIVE_SIDECAR:
            valid = sidecar and self.moved is not None and self.replaced is None
            expected_name = self.store.archive_name(self.role) if sidecar else None
        elif self.action is PublicationAction.CONFIRM_SIDECAR_ABSENT:
            valid = sidecar and self.moved is None and self.replaced is None
            expected_name = None
        elif self.action is PublicationAction.ARCHIVE_MAIN:
            valid = not sidecar and self.moved is not None and self.replaced is None
            expected_name = self.store.archive_name(self.role)
        else:
            valid = not sidecar and self.moved is not None and self.replaced is None
            expected_name = self.store.stage_name()
        if not valid:
            raise ValueError("custody_step_inconsistent")
        if self.maintenance_name != expected_name:
            raise ValueError("custody_step_name")
        directories = (self.store_directory, self.maintenance_directory)
        if directories[0] == directories[1]:
            raise ValueError("custody_step_directories")
        objects = tuple(i for i in (self.moved, self.replaced) if i is not None)
        if len(set(objects)) != len(objects) or set(objects) & set(directories):
            raise ValueError("custody_identity_collision")
        if len({i.volume for i in (*directories, *objects)}) != 1:
            raise ValueError("custody_volume_mismatch")
        return self


class CustodyManifest(CustodyModel):
    """Admitted pre-publication custody of both stores and the maintenance dir."""

    operation_id: UUID
    identity: StoreObservation
    operations: StoreObservation
    maintenance: DirectoryObservation

    @model_validator(mode="after")
    def check_admitted(self) -> "CustodyManifest":
        """Bound operation, source present, destination absent, distinct, one volume."""
        if (
            self.identity.store is not StoreRole.IDENTITY
            or self.operations.store is not StoreRole.OPERATIONS
        ):
            raise ValueError("custody_store_roles")
        if self.maintenance.name != str(self.operation_id):
            raise ValueError("custody_operation_unbound")
        if self.identity.artifact(ArtifactRole.MAIN).identity is None:
            raise ValueError("custody_source_missing")
        if any(a.identity is not None for a in self.operations.artifacts):
            raise ValueError("custody_destination_occupied")
        identities = self.identities()
        if len(set(identities)) != len(identities):
            raise ValueError("custody_identity_collision")
        if len({i.volume for i in identities}) != 1:
            raise ValueError("custody_volume_mismatch")
        return self

    def identities(self) -> tuple[FileIdentity, ...]:
        """Every admitted object identity, including anchors."""
        return (
            *self.identity.identities(),
            *self.operations.identities(),
            self.maintenance.identity,
            self.maintenance.anchor,
        )

    def confirm(self, observed: "CustodyManifest") -> None:
        """Require an exactly equal re-observation; equality is not freshness."""
        if observed != self:
            raise CustodyRefused()

    def publication_plan(
        self,
        identity_stage: StageObservation,
        operations_stage: StageObservation,
        journal_phase: JournalPhase,
    ) -> tuple[PublicationStep, ...]:
        """Derive the journal-ordered plan from STAGED: sidecars before each main.

        Stages must be reported inside the held maintenance directory, distinct
        from every admitted object and on its volume. A description only.
        """
        if journal_phase is not JournalPhase.STAGED:
            raise CustodyRefused()
        stages = (identity_stage, operations_stage)
        known = set(self.identities())
        maintenance = self.maintenance.identity
        if (
            identity_stage.store is not StoreRole.IDENTITY
            or operations_stage.store is not StoreRole.OPERATIONS
            or identity_stage.identity == operations_stage.identity
            or any(s.parent != maintenance for s in stages)
            or any(s.identity in known for s in stages)
            or any(s.identity.volume != maintenance.volume for s in stages)
        ):
            raise CustodyRefused()
        ordered = (
            (
                self.operations,
                operations_stage,
                (
                    JournalPhase.OPERATIONS_WAL_ARCHIVED,
                    JournalPhase.OPERATIONS_SHM_ARCHIVED,
                    JournalPhase.OPERATIONS_PUBLISHED,
                ),
            ),
            (
                self.identity,
                identity_stage,
                (
                    JournalPhase.IDENTITY_WAL_ARCHIVED,
                    JournalPhase.IDENTITY_SHM_ARCHIVED,
                    JournalPhase.IDENTITY_PUBLISHED,
                ),
            ),
        )
        steps = []
        for store, stage, (wal_phase, shm_phase, publish_phase) in ordered:
            for phase, role in (
                (wal_phase, ArtifactRole.WAL),
                (shm_phase, ArtifactRole.SHM),
            ):
                present = store.artifact(role).identity
                steps.append(
                    PublicationStep(
                        phase=phase,
                        store=store.store,
                        role=role,
                        action=(
                            PublicationAction.ARCHIVE_SIDECAR
                            if present is not None
                            else PublicationAction.CONFIRM_SIDECAR_ABSENT
                        ),
                        name=role.file_name(),
                        maintenance_name=(
                            store.store.archive_name(role) if present else None
                        ),
                        store_directory=store.directory.identity,
                        maintenance_directory=maintenance,
                        moved=present,
                        replaced=None,
                    )
                )
            if store.store is StoreRole.IDENTITY:
                steps.append(
                    PublicationStep(
                        phase=JournalPhase.IDENTITY_MAIN_ARCHIVED,
                        store=store.store,
                        role=ArtifactRole.MAIN,
                        action=PublicationAction.ARCHIVE_MAIN,
                        name=ArtifactRole.MAIN.file_name(),
                        maintenance_name=store.store.archive_name(ArtifactRole.MAIN),
                        store_directory=store.directory.identity,
                        maintenance_directory=maintenance,
                        moved=store.artifact(ArtifactRole.MAIN).identity,
                        replaced=None,
                    )
                )
            steps.append(
                PublicationStep(
                    phase=publish_phase,
                    store=store.store,
                    role=ArtifactRole.MAIN,
                    action=PublicationAction.PUBLISH_MAIN,
                    name=ArtifactRole.MAIN.file_name(),
                    maintenance_name=store.store.stage_name(),
                    store_directory=store.directory.identity,
                    maintenance_directory=maintenance,
                    moved=stage.identity,
                    replaced=None,
                )
            )
        return tuple(steps)


class ContentState(str, Enum):
    """Safe content label of the held main; never authorizes any effect."""

    ORIGINAL = "original"
    NEW = "new"
    UNKNOWN = "unknown"
    SUBSTITUTED = "substituted"


class ContentFingerprint(CustodyModel):
    """Exact length and SHA-256 of file content; private, never a report field.

    An integrity check against our own expectation, not authentication.
    """

    length: int = Field(ge=0, lt=1 << 63)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)


class ObservedMainContent(CustodyModel):
    """Raw observation of the held main; fingerprint None means unavailable."""

    identity: FileIdentity
    fingerprint: ContentFingerprint | None


class ExpectedMainContent(CustodyModel):
    """Trusted expected identity and original/new content of the main."""

    identity: FileIdentity
    original: ContentFingerprint
    new: ContentFingerprint

    @model_validator(mode="after")
    def check_distinct(self) -> "ExpectedMainContent":
        """Equal original/new fingerprints would make the labels ambiguous."""
        if self.original == self.new:
            raise ValueError("custody_content_ambiguous")
        return self

    def classify(self, observed: ObservedMainContent) -> ContentState:
        """Wrong identity dominates; missing or unmatched content is unknown."""
        if observed.identity != self.identity:
            return ContentState.SUBSTITUTED
        if observed.fingerprint is None:
            return ContentState.UNKNOWN
        if observed.fingerprint == self.original:
            return ContentState.ORIGINAL
        if observed.fingerprint == self.new:
            return ContentState.NEW
        return ContentState.UNKNOWN


class RecoveryClass(str, Enum):
    """Stopped recovery facts; none authorizes retry, advance, verify or clear.

    UNOBSERVABLE belongs to the future invocation boundary (missing record,
    transport or parsing failure); classify never returns it.
    """

    UNOBSERVABLE = "unobservable"
    UNBOUND = "unbound"
    RECORD_BEFORE_STAGED = "record_before_staged"
    CUSTODY_CHANGED = "custody_changed"
    AT_RECORDED_PHASE = "at_recorded_phase"
    EFFECT_AHEAD_OF_RECORD = "effect_ahead_of_record"
    RECORD_AHEAD_OF_EFFECT = "record_ahead_of_effect"
    DIVERGENT = "divergent"


class JournalRecord(CustodyModel):
    """Exp mirror of proposed v2 record; production is unchanged at 7b4bebb5."""

    version: Literal[2] = 2
    operation_id: UUID
    phase: JournalPhase


class ReportedDirectory(CustodyModel):
    """Untrusted directory facts as reported; shape only, never admission."""

    identity: FileIdentity
    name: str
    reparse: bool
    local_fixed_ntfs: bool
    final_path_matches: bool
    delete_sharing_denied: bool
    anchor: FileIdentity | None
    anchor_parent: FileIdentity | None
    anchor_name: str | None
    anchor_exclusive: bool


class ReportedLocation(CustodyModel):
    """Untrusted facts at one name as reported; may carry divergent attributes."""

    directory: FileIdentity
    name: str
    identity: FileIdentity | None
    regular: bool
    reparse: bool
    links: int = Field(ge=0)
    exclusive_held: bool


class ReportedState(CustodyModel):
    """Untrusted report of three directories and the fixed L1-L15 names, in order.

    Shape only: directories and identities per location are not checked here.
    """

    version: Literal[2] = 2
    operation_id: UUID
    identity_directory: ReportedDirectory
    operations_directory: ReportedDirectory
    maintenance_directory: ReportedDirectory
    locations: tuple[ReportedLocation, ...] = Field(min_length=15, max_length=15)

    @model_validator(mode="after")
    def check_shape(self) -> "ReportedState":
        """Require the fixed location names in L1-L15 order."""
        sidecars = (ArtifactRole.WAL, ArtifactRole.SHM)
        identity, operations = StoreRole.IDENTITY, StoreRole.OPERATIONS
        names = (
            *(role.file_name() for role in ArtifactRole),
            *(role.file_name() for role in ArtifactRole),
            identity.stage_name(),
            operations.stage_name(),
            *(identity.archive_name(role) for role in sidecars),
            *(operations.archive_name(role) for role in sidecars),
            PUBLICATION_NAME,
            PUBLICATION_PENDING_NAME,
            identity.archive_name(ArtifactRole.MAIN),
        )
        if tuple(location.name for location in self.locations) != names:
            raise ValueError("custody_report_location_names")
        return self


class ExpectedLocation(CustodyModel):
    """Expected content of one fixed name in one held directory; None is absent."""

    directory: FileIdentity
    name: str = Field(pattern=r"^[^\\/:*?\"<>|]+$")
    identity: FileIdentity | None

    @model_validator(mode="after")
    def check_location(self) -> "ExpectedLocation":
        """Only owned fixed names and distinct same-volume objects are expected."""
        names = {role.file_name() for role in ArtifactRole}
        names.update(
            (
                PUBLICATION_NAME,
                PUBLICATION_PENDING_NAME,
                StoreRole.IDENTITY.archive_name(ArtifactRole.MAIN),
            )
        )
        for store in StoreRole:
            names.add(store.stage_name())
            names.update(
                store.archive_name(role)
                for role in (ArtifactRole.WAL, ArtifactRole.SHM)
            )
        if self.name not in names:
            raise ValueError("custody_location_name")
        if self.identity == self.directory:
            raise ValueError("custody_identity_collision")
        if self.identity is not None and self.identity.volume != self.directory.volume:
            raise ValueError("custody_volume_mismatch")
        return self


class PublicationRecord(CustodyModel):
    """Admitted facts as recorded at STAGED; describes, never proves or authorizes.

    `record_identity` (R) is the self-reported identity of the record file;
    substitution is not detectable by this model; it provides no integrity proof.
    """

    version: Literal[2] = 2
    operation_id: UUID
    manifest: CustodyManifest
    identity_stage: StageObservation
    operations_stage: StageObservation
    record_identity: FileIdentity

    @model_validator(mode="after")
    def check_recorded(self) -> "PublicationRecord":
        """Bound UUID, plan derivable at STAGED, R distinct and on one volume."""
        if self.manifest.operation_id != self.operation_id:
            raise ValueError("custody_operation_unbound")
        try:
            self.manifest.publication_plan(
                self.identity_stage, self.operations_stage, JournalPhase.STAGED
            )
        except CustodyRefused:
            raise ValueError("custody_record_plan_refused") from None
        known = (
            *self.manifest.identities(),
            self.identity_stage.identity,
            self.operations_stage.identity,
        )
        if self.record_identity in known:
            raise ValueError("custody_identity_collision")
        if self.record_identity.volume != self.manifest.maintenance.identity.volume:
            raise ValueError("custody_volume_mismatch")
        return self

    def to_record_bytes(self) -> bytes:
        """Canonical UTF-8 JSON of this record, bounded by the protocol ceiling.

        Not a self-hash or signature; it proves nothing about the file it lands in.
        """
        data = self.model_dump_json().encode("utf-8")
        if len(data) > MAX_PUBLICATION_RECORD_BYTES:
            raise CustodyRefused()
        return data

    @classmethod
    def parse_record(
        cls, raw: bytes, expected_operation_id: UUID, held_identity: FileIdentity
    ) -> "PublicationRecord":
        """Strictly parse record bytes bound to the journal UUID and held R.

        Refuses (CustodyRefused, no input echoed): non-bytes, oversize before
        parsing, invalid UTF-8, non-object JSON, duplicate keys at any depth,
        NaN/Infinity, trailing data, any model validation failure, and a UUID or
        R that differs from the expected binding. Proves no freshness, custody
        or authenticity; same-object rewrites are not detectable.
        """
        if type(raw) is not bytes or len(raw) > MAX_PUBLICATION_RECORD_BYTES:
            raise CustodyRefused()
        try:
            document = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=cls.unique_object,
                parse_constant=cls.refuse_constant,
                parse_float=cls.finite_float,
                parse_int=cls.json_integer,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise CustodyRefused() from None
        if not isinstance(document, dict) or type(document.get("version")) is not int:
            raise CustodyRefused()
        try:
            record = cls.model_validate_json(raw)
        except ValidationError:
            raise CustodyRefused() from None
        if (
            record.operation_id != expected_operation_id
            or record.record_identity != held_identity
        ):
            raise CustodyRefused()
        return record

    @staticmethod
    def unique_object(pairs: list) -> dict:
        """JSON object hook: refuse any repeated key, at any nesting depth."""
        keys = [key for key, _ in pairs]
        if len(set(keys)) != len(keys):
            raise CustodyRefused()
        return dict(pairs)

    @staticmethod
    def refuse_constant(_constant: str):
        """JSON constant hook: refuse NaN, Infinity and -Infinity."""
        raise CustodyRefused()

    @staticmethod
    def json_integer(text: str) -> int:
        """JSON integer hook: translate the runtime's decimal-digit limit refusal."""
        try:
            return int(text)
        except ValueError:
            raise CustodyRefused() from None

    @staticmethod
    def finite_float(text: str) -> float:
        """JSON float hook: refuse numbers that overflow to infinity (e.g. 1e999)."""
        value = float(text)
        if not math.isfinite(value):
            raise CustodyRefused()
        return value

    def expected(self, phase: JournalPhase) -> tuple[ExpectedLocation, ...]:
        """L1-L15 expected contents for STAGED..COMPLETED; refuse earlier phases.

        Invariants: directories, names, R at L13, L14 absent. Deltas: each
        reached effect moves one object; M remains at L15 after its archival.
        """
        phases = tuple(JournalPhase)
        reached = phases.index(phase)
        if reached < phases.index(JournalPhase.STAGED):
            raise CustodyRefused()
        operations_published = reached >= phases.index(
            JournalPhase.OPERATIONS_PUBLISHED
        )
        wal_archived = reached >= phases.index(JournalPhase.IDENTITY_WAL_ARCHIVED)
        shm_archived = reached >= phases.index(JournalPhase.IDENTITY_SHM_ARCHIVED)
        main_archived = reached >= phases.index(JournalPhase.IDENTITY_MAIN_ARCHIVED)
        identity_published = reached >= phases.index(JournalPhase.IDENTITY_PUBLISHED)
        source = self.manifest.identity
        main = source.artifact(ArtifactRole.MAIN).identity
        wal = source.artifact(ArtifactRole.WAL).identity
        shm = source.artifact(ArtifactRole.SHM).identity
        identity_stage = self.identity_stage.identity
        operations_stage = self.operations_stage.identity
        identity, operations = StoreRole.IDENTITY, StoreRole.OPERATIONS
        source_directory = source.directory.identity
        destination_directory = self.manifest.operations.directory.identity
        maintenance = self.manifest.maintenance.identity
        contents = (
            (
                source_directory,
                ArtifactRole.MAIN.file_name(),
                (
                    identity_stage
                    if identity_published
                    else (None if main_archived else main)
                ),
            ),
            (
                source_directory,
                ArtifactRole.WAL.file_name(),
                None if wal_archived else wal,
            ),
            (
                source_directory,
                ArtifactRole.SHM.file_name(),
                None if shm_archived else shm,
            ),
            (
                destination_directory,
                ArtifactRole.MAIN.file_name(),
                operations_stage if operations_published else None,
            ),
            (destination_directory, ArtifactRole.WAL.file_name(), None),
            (destination_directory, ArtifactRole.SHM.file_name(), None),
            (
                maintenance,
                identity.stage_name(),
                None if identity_published else identity_stage,
            ),
            (
                maintenance,
                operations.stage_name(),
                None if operations_published else operations_stage,
            ),
            (
                maintenance,
                identity.archive_name(ArtifactRole.WAL),
                wal if wal_archived else None,
            ),
            (
                maintenance,
                identity.archive_name(ArtifactRole.SHM),
                shm if shm_archived else None,
            ),
            (maintenance, operations.archive_name(ArtifactRole.WAL), None),
            (maintenance, operations.archive_name(ArtifactRole.SHM), None),
            (maintenance, PUBLICATION_NAME, self.record_identity),
            (maintenance, PUBLICATION_PENDING_NAME, None),
            (
                maintenance,
                identity.archive_name(ArtifactRole.MAIN),
                main if main_archived else None,
            ),
        )
        return tuple(
            ExpectedLocation(directory=directory, name=name, identity=content)
            for directory, name, content in contents
        )

    def classify(
        self, journal: JournalRecord, observed: ReportedState
    ) -> RecoveryClass:
        """Classify untrusted reports against this record; a stopped fact only.

        Rules (first match): unbound, record_before_staged, custody_changed,
        at_recorded_phase, effect_ahead_of_record, record_ahead_of_effect,
        divergent. Expectations come only from self.expected(phase).
        """
        name = str(self.operation_id)
        if not (
            journal.operation_id == self.operation_id == observed.operation_id
            and self.manifest.maintenance.name == name
            and observed.maintenance_directory.name == name
        ):
            return RecoveryClass.UNBOUND
        phases = tuple(JournalPhase)
        index = phases.index(journal.phase)
        if index < phases.index(JournalPhase.STAGED):
            return RecoveryClass.RECORD_BEFORE_STAGED
        if self.custody_changed(observed):
            return RecoveryClass.CUSTODY_CHANGED
        current = self.expected(journal.phase)
        if self.matches(observed, current):
            return RecoveryClass.AT_RECORDED_PHASE
        if index <= phases.index(JournalPhase.IDENTITY_MAIN_ARCHIVED):
            successor = self.expected(phases[index + 1])
            if successor != current and self.matches(observed, successor):
                return RecoveryClass.EFFECT_AHEAD_OF_RECORD
        if (
            phases.index(JournalPhase.OPERATIONS_WAL_ARCHIVED)
            <= index
            <= phases.index(JournalPhase.IDENTITY_PUBLISHED)
        ):
            predecessor = self.expected(phases[index - 1])
            if predecessor != current and self.matches(observed, predecessor):
                return RecoveryClass.RECORD_AHEAD_OF_EFFECT
        return RecoveryClass.DIVERGENT

    def custody_changed(self, observed: ReportedState) -> bool:
        """Any reported directory or anchor drift from the recorded custody."""
        pairs = (
            (observed.identity_directory, self.manifest.identity.directory),
            (observed.operations_directory, self.manifest.operations.directory),
            (observed.maintenance_directory, self.manifest.maintenance),
        )
        return any(
            reported.identity != admitted.identity
            or reported.name != admitted.name
            or reported.anchor != admitted.anchor
            or reported.anchor_parent != admitted.identity
            or reported.anchor_name != ANCHOR_NAME
            or reported.reparse
            or not reported.local_fixed_ntfs
            or not reported.final_path_matches
            or not reported.delete_sharing_denied
            or not reported.anchor_exclusive
            for reported, admitted in pairs
        )

    def matches(
        self, observed: ReportedState, expected: tuple[ExpectedLocation, ...]
    ) -> bool:
        """Exact directory, name and identity, plus admission of present objects.

        An expected-absent location reported with any non-default attribute
        does not match (RC-8); it is never normalized.
        """
        for reported, location in zip(observed.locations, expected, strict=True):
            if (
                reported.directory != location.directory
                or reported.name != location.name
                or reported.identity != location.identity
            ):
                return False
            if location.identity is None:
                if (
                    reported.regular
                    or reported.reparse
                    or reported.links
                    or reported.exclusive_held
                ):
                    return False
            elif (
                not reported.regular
                or reported.reparse
                or reported.links != 1
                or not reported.exclusive_held
            ):
                return False
        return True
