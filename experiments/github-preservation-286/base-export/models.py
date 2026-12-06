"""Strict, frozen R1B records: trusted binding, fixed-template projections, receipt."""

import os
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from errors import BaseExportFailure
from settings import (
    CLIENT_SHA256,
    CONTAINER_ID_PATTERN,
    CONTAINER_NAME_PATTERN,
    CONTAINER_USER,
    DOCKER_HOST,
    ENGINE_ARCHITECTURE,
    ENGINE_OS_TYPE,
    ENTRYPOINT,
    IMAGE_ARCHITECTURE,
    IMAGE_ID,
    IMAGE_OS,
    NEVER_STARTED,
    R0_DIFF_IDS,
    RECEIPT_SCHEMA_VERSION,
    REFERENCE,
    SERVER_VERSION,
    SHA256_DIGEST_PATTERN,
    SHA256_HEX_PATTERN,
    STORAGE_DRIVER,
)

_CLOSED = ConfigDict(frozen=True, strict=True, extra="forbid")
Digest = Annotated[str, Field(pattern=SHA256_DIGEST_PATTERN)]


class ExportBinding(BaseModel):
    """Trusted R0/Phase-A facts; only the client path is caller-supplied."""

    model_config = _CLOSED

    client_path: str = Field(
        min_length=1, description="Absolute path of the qualified docker.exe client."
    )
    client_sha256: Literal[CLIENT_SHA256] = Field(
        default=CLIENT_SHA256, description="Phase A SHA-256 of the client executable."
    )
    host: Literal[DOCKER_HOST] = Field(
        default=DOCKER_HOST, description="Explicit local Docker named-pipe endpoint."
    )
    reference: Literal[REFERENCE] = Field(
        default=REFERENCE, description="Exact public digest reference to create from."
    )
    image_id: Literal[IMAGE_ID] = Field(
        default=IMAGE_ID,
        description="Expected containerd-store image Id (root digest).",
    )
    diff_ids: tuple[Digest, ...] = Field(
        default=R0_DIFF_IDS, description="Ordered R0 uncompressed layer digests."
    )
    server_version: Literal[SERVER_VERSION] = Field(
        default=SERVER_VERSION, description="Qualified Docker server version."
    )

    @field_validator("client_path")
    @classmethod
    def _absolute(cls, value: str) -> str:
        """Require an absolute path without NUL; no search-path lookup."""
        if "\x00" in value or not os.path.isabs(value):
            raise ValueError("client path must be absolute")
        return value

    @field_validator("diff_ids")
    @classmethod
    def _r0_order(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Require exactly the R0 ordered diff IDs."""
        if value != R0_DIFF_IDS:
            raise ValueError("diff IDs differ from R0")
        return value


class EngineFacts(BaseModel):
    """Exact Phase A ``docker info`` projection; proxies and driver status as booleans."""

    model_config = _CLOSED

    server_version: str = Field(max_length=64, description="Engine server version.")
    os: str = Field(max_length=64, description="Engine OS type.")
    architecture: str = Field(max_length=64, description="Engine kernel architecture.")
    storage_driver: str = Field(max_length=64, description="Storage driver name.")
    docker_desktop: bool = Field(description="OperatingSystem is Docker Desktop.")
    containerd_snapshotter: bool = Field(
        description="DriverStatus has the containerd snapshotter driver-type."
    )
    http_proxy_known: bool = Field(
        description="HTTP proxy is a known default or empty."
    )
    https_proxy_known: bool = Field(
        description="HTTPS proxy is a known default or empty."
    )
    no_proxy_known: bool = Field(description="No-proxy is a known default or empty.")
    mirror_present: bool = Field(description="Any registry mirror is configured.")

    def qualified(self, binding: ExportBinding) -> bool:
        """True only for the exact Phase A engine facts."""
        return (
            self.server_version == binding.server_version
            and self.os == ENGINE_OS_TYPE
            and self.architecture == ENGINE_ARCHITECTURE
            and self.storage_driver == STORAGE_DRIVER
            and self.docker_desktop
            and self.containerd_snapshotter
            and self.http_proxy_known
            and self.https_proxy_known
            and self.no_proxy_known
            and not self.mirror_present
        )


class ImageFacts(BaseModel):
    """Exact Phase A ``image inspect`` projection; pinned membership is a boolean."""

    model_config = _CLOSED

    id: str = Field(max_length=80, description="Store-specific image Id.")
    os: str = Field(max_length=32, description="Image OS.")
    architecture: str = Field(max_length=32, description="Image architecture.")
    diff_ids: tuple[str, ...] = Field(
        max_length=256, description="Ordered RootFS.Layers."
    )
    volumes_present: bool = Field(description="Config.Volumes is non-empty.")
    pinned_digest_present: bool = Field(
        description="RepoDigests holds one of the three fixed public spellings."
    )

    def bound(self, binding: ExportBinding) -> bool:
        """True only for the exact Id, linux/amd64, ordered diff IDs, no volumes, pinned."""
        return (
            self.id == binding.image_id
            and self.os == IMAGE_OS
            and self.architecture == IMAGE_ARCHITECTURE
            and self.diff_ids == binding.diff_ids
            and not self.volumes_present
            and self.pinned_digest_present
        )


class ContainerFacts(BaseModel):
    """Fixed ``container inspect`` projection; no env, labels or command values."""

    model_config = _CLOSED

    id: str = Field(max_length=80, description="Container Id.")
    name: str = Field(max_length=128, description="Container name with leading slash.")
    image: str = Field(max_length=80, description="Image Id the container uses.")
    status: str = Field(max_length=32, description="State.Status.")
    running: bool = Field(description="State.Running.")
    started_at: str = Field(max_length=64, description="State.StartedAt.")
    network: str = Field(max_length=64, description="HostConfig.NetworkMode.")
    mounts_present: bool = Field(description="Any mount exists.")
    binds_present: bool = Field(description="Any bind specification exists.")
    tmpfs_present: bool = Field(description="Any tmpfs mount exists.")
    ports_present: bool = Field(description="Any port binding exists.")
    devices_present: bool = Field(description="Any device mapping exists.")
    cap_add_present: bool = Field(description="Any capability is added.")
    privileged: bool = Field(description="HostConfig.Privileged.")
    read_only: bool = Field(description="HostConfig.ReadonlyRootfs.")
    user: str = Field(max_length=64, description="Config.User.")
    cap_drop: tuple[str, ...] | None = Field(
        max_length=16, description="HostConfig.CapDrop."
    )
    security_opt: tuple[str, ...] | None = Field(
        max_length=16, description="HostConfig.SecurityOpt."
    )
    entrypoint: tuple[str, ...] | None = Field(
        max_length=16, description="Config.Entrypoint."
    )
    own_label: bool = Field(description="Own label equals the generated name.")

    def owned(self, container_id: str, name: str) -> bool:
        """Ownership: returned Id, generated name and own label all match."""
        return self.id == container_id and self.name == "/" + name and self.own_label

    def hardened(self, binding: ExportBinding) -> bool:
        """Created, never started, isolated, read-only, unprivileged, fixed entrypoint."""
        return (
            self.image == binding.image_id
            and self.status == "created"
            and not self.running
            and self.started_at == NEVER_STARTED
            and self.network == "none"
            and not self.mounts_present
            and not self.binds_present
            and not self.tmpfs_present
            and not self.ports_present
            and not self.devices_present
            and not self.cap_add_present
            and not self.privileged
            and self.read_only
            and self.user == CONTAINER_USER
            and self.cap_drop == ("ALL",)
            and self.security_opt == ("no-new-privileges",)
            and self.entrypoint == (ENTRYPOINT,)
        )


class ExportReceipt(BaseModel):
    """Terminal R1B receipt: hashes, sizes, booleans and fixed codes only."""

    model_config = _CLOSED

    schema_version: Literal[1] = Field(
        default=RECEIPT_SCHEMA_VERSION, description="Receipt schema version."
    )
    outcome: Literal["exported", "failed"] = Field(description="Terminal outcome.")
    reason: str | None = Field(
        default=None, description="Registered fixed failure reason, or None."
    )
    reference: Literal[REFERENCE] = Field(
        default=REFERENCE, description="Public reference used for create."
    )
    image_id: Literal[IMAGE_ID] = Field(default=IMAGE_ID, description="Bound image Id.")
    client_sha256: str = Field(
        pattern=SHA256_HEX_PATTERN, description="Rehashed bound client SHA-256."
    )
    engine_qualified: bool = Field(description="Engine facts matched the binding.")
    image_bound: bool = Field(description="Image facts matched the binding.")
    container_name: str = Field(
        pattern=CONTAINER_NAME_PATTERN, description="Generated owned container name."
    )
    container_id: str | None = Field(
        default=None,
        pattern=CONTAINER_ID_PATTERN,
        description="Well-formed ID returned by create, if any.",
    )
    container_owned: bool = Field(description="Inspect proved Id, name and label.")
    container_hardened: bool = Field(description="Inspect proved the hardened state.")
    archive_complete: bool = Field(
        description="Exit 0, explicit EOF, all bytes written, renamed final."
    )
    archive_sha256: str | None = Field(
        default=None, pattern=SHA256_HEX_PATTERN, description="SHA-256 of rootfs.tar."
    )
    archive_bytes: int | None = Field(
        default=None, ge=1, description="Exact byte size of rootfs.tar."
    )
    cleanup: Literal[
        "not_created", "unresolved_candidate", "removed", "remove_failed"
    ] = Field(description="Owned-container cleanup outcome.")

    @field_validator("reason")
    @classmethod
    def _registered(cls, value: str | None) -> str | None:
        """Only a registered fixed failure reason is accepted."""
        if value is not None and value not in BaseExportFailure.reasons:
            raise ValueError("unregistered reason")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "ExportReceipt":
        """Refuse impossible receipt shapes; success requires every proof and removal."""
        has_archive = self.archive_sha256 is not None and self.archive_bytes is not None
        either_archive = (
            self.archive_sha256 is not None or self.archive_bytes is not None
        )
        rules = (
            self.archive_complete == has_archive,
            has_archive or not either_archive,
            not self.image_bound or self.engine_qualified,
            not self.container_owned or self.container_id is not None,
            not self.container_hardened or self.container_owned,
            not self.archive_complete or self.container_hardened,
            self.cleanup not in ("removed", "remove_failed") or self.container_owned,
            self.cleanup != "unresolved_candidate" or not self.container_owned,
            self.cleanup != "not_created" or self.container_id is None,
            self.reason != "cleanup_failed"
            or (self.cleanup == "remove_failed" and self.archive_complete),
        )
        if self.outcome == "exported":
            rules += (
                self.reason is None,
                self.engine_qualified,
                self.image_bound,
                self.container_hardened,
                self.archive_complete,
                self.cleanup == "removed",
            )
        else:
            rules += (self.reason is not None,)
        if not all(rules):
            raise ValueError("inconsistent receipt")
        return self
