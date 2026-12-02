"""Canonical custody observations, admission manifest and publication plan.

Observations are reported by a native transport from HELD handles. These models
decide admission and derive the ordered, handle-relative publication plan; they
perform no filesystem IO and grant no authority to publish.
"""

from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from custody.errors import CustodyRefused
from custody.settings import (
    IDENTITY_DIRECTORY,
    MAIN_NAME,
    OPERATIONS_DIRECTORY,
    SHM_SUFFIX,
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


class PublicationPhase(str, Enum):
    """Journal checkpoints this plan reaches, valued as production MaintenancePhase.

    Exp-only mirror of 7b4bebb5 values; extraction must use MaintenancePhase.
    """

    OPERATIONS_WAL_ARCHIVED = "operations_wal_archived"
    OPERATIONS_SHM_ARCHIVED = "operations_shm_archived"
    OPERATIONS_PUBLISHED = "operations_published"
    IDENTITY_WAL_ARCHIVED = "identity_wal_archived"
    IDENTITY_SHM_ARCHIVED = "identity_shm_archived"
    IDENTITY_PUBLISHED = "identity_published"


class PublicationAction(str, Enum):
    """One handle-relative effect; none deletes, copies or falls back."""

    ARCHIVE_SIDECAR = "archive_sidecar"
    CONFIRM_SIDECAR_ABSENT = "confirm_sidecar_absent"
    PUBLISH_MAIN = "publish_main"


class ArtifactObservation(CustodyModel):
    """One artifact name as seen through its held store directory handle."""

    role: ArtifactRole
    identity: FileIdentity | None = Field(description="None means absent.")
    regular: bool = False
    reparse: bool = False
    links: int = Field(default=0, ge=0)
    exclusive: bool = Field(
        default=False, description="Held denying read and write sharing."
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
    """One held, anchored directory; every check is through its own handle."""

    identity: FileIdentity
    reparse: bool
    local_fixed_ntfs: bool
    final_path_matches: bool = Field(
        description="Handle's final path equals the expected admitted path now."
    )
    delete_sharing_denied: bool
    anchor: FileIdentity | None
    anchor_exclusive: bool = Field(
        description="Owned nonsecret anchor held without delete sharing."
    )

    @model_validator(mode="after")
    def check_admitted(self) -> "DirectoryObservation":
        """Sharing alone is insufficient (v1.8); require a held nonempty anchor."""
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
        """Require ordered roles, one volume and no sidecar without its main."""
        if tuple(a.role for a in self.artifacts) != tuple(ArtifactRole):
            raise ValueError("custody_artifact_roles")
        for artifact in self.artifacts:
            if (
                artifact.identity is not None
                and artifact.identity.volume != self.directory.identity.volume
            ):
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


class PublicationStep(CustodyModel):
    """One journaled effect bound to exact held-directory and object identities.

    ARCHIVE moves `moved` from the store directory into the maintenance
    directory. CONFIRM records an absent-sidecar transition. PUBLISH moves the
    stage from the maintenance directory to the main name, replacing exactly
    `replaced` (or requiring absence when None).
    """

    phase: PublicationPhase
    store: StoreRole
    role: ArtifactRole
    action: PublicationAction
    name: str
    store_directory: FileIdentity
    maintenance_directory: FileIdentity
    moved: FileIdentity | None
    replaced: FileIdentity | None

    @model_validator(mode="after")
    def check_consistent(self) -> "PublicationStep":
        """Each action has exactly its own role and identity shape."""
        if self.name != self.role.file_name():
            raise ValueError("custody_step_name")
        sidecar = self.role is not ArtifactRole.MAIN
        if self.action is PublicationAction.ARCHIVE_SIDECAR:
            valid = sidecar and self.moved is not None and self.replaced is None
        elif self.action is PublicationAction.CONFIRM_SIDECAR_ABSENT:
            valid = sidecar and self.moved is None and self.replaced is None
        else:
            valid = not sidecar and self.moved is not None
        if not valid:
            raise ValueError("custody_step_inconsistent")
        return self


class CustodyManifest(CustodyModel):
    """Admitted pre-publication custody of both stores and the maintenance dir."""

    operation_id: UUID
    identity: StoreObservation
    operations: StoreObservation
    maintenance: DirectoryObservation

    @model_validator(mode="after")
    def check_admitted(self) -> "CustodyManifest":
        """Source present, destination wholly absent, distinct objects, one volume."""
        if (
            self.identity.store is not StoreRole.IDENTITY
            or self.operations.store is not StoreRole.OPERATIONS
        ):
            raise ValueError("custody_store_roles")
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
        """Require an exactly unchanged re-observation; never adopt a difference."""
        if observed != self:
            raise CustodyRefused()

    def publication_plan(
        self, identity_stage: FileIdentity, operations_stage: FileIdentity
    ) -> tuple[PublicationStep, ...]:
        """Derive the journal-ordered plan: each store's sidecars before its main.

        Stages must be distinct new objects on the same volume. The plan is a
        description, not permission: no publisher exists in this block.
        """
        stages = (identity_stage, operations_stage)
        known = set(self.identities())
        if (
            identity_stage == operations_stage
            or any(stage in known for stage in stages)
            or any(stage.volume != self.maintenance.identity.volume for stage in stages)
        ):
            raise CustodyRefused()
        ordered = (
            (
                self.operations,
                operations_stage,
                (
                    PublicationPhase.OPERATIONS_WAL_ARCHIVED,
                    PublicationPhase.OPERATIONS_SHM_ARCHIVED,
                    PublicationPhase.OPERATIONS_PUBLISHED,
                ),
            ),
            (
                self.identity,
                identity_stage,
                (
                    PublicationPhase.IDENTITY_WAL_ARCHIVED,
                    PublicationPhase.IDENTITY_SHM_ARCHIVED,
                    PublicationPhase.IDENTITY_PUBLISHED,
                ),
            ),
        )
        steps = []
        for store, stage, phases in ordered:
            for role, phase in zip((ArtifactRole.WAL, ArtifactRole.SHM), phases):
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
                        store_directory=store.directory.identity,
                        maintenance_directory=self.maintenance.identity,
                        moved=present,
                        replaced=None,
                    )
                )
            steps.append(
                PublicationStep(
                    phase=phases[2],
                    store=store.store,
                    role=ArtifactRole.MAIN,
                    action=PublicationAction.PUBLISH_MAIN,
                    name=ArtifactRole.MAIN.file_name(),
                    store_directory=store.directory.identity,
                    maintenance_directory=self.maintenance.identity,
                    moved=stage,
                    replaced=store.artifact(ArtifactRole.MAIN).identity,
                )
            )
        return tuple(steps)
