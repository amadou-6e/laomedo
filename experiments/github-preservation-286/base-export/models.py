"""Strict, frozen R1B records: trusted binding, fixed-template projections, receipt."""

import os
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from settings import (
    CLIENT_SHA256,
    CONTAINER_ID_PATTERN,
    CONTAINER_NAME_PATTERN,
    DOCKER_HOST,
    DRIVER_TYPE,
    ENGINE_ARCHITECTURE,
    ENGINE_OS_TYPE,
    IMAGE_ID,
    R0_DIFF_IDS,
    RECEIPT_SCHEMA_VERSION,
    REFERENCE,
    SERVER_VERSION,
    SHA256_DIGEST_PATTERN,
    SHA256_HEX_PATTERN,
    STORAGE_DRIVER,
    TEMPLATE_VALUE_PATTERN,
)

_CLOSED = ConfigDict(frozen=True, strict=True, extra="forbid")
Digest = Annotated[str, Field(pattern=SHA256_DIGEST_PATTERN)]


class ExportBinding(BaseModel):
    """Trusted R0/Phase-A facts injected by the operator; no run-time ID rule."""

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
    http_proxy: str = Field(
        pattern=TEMPLATE_VALUE_PATTERN,
        description="Qualified default engine HTTP proxy; compared in-template only.",
    )
    https_proxy: str = Field(
        pattern=TEMPLATE_VALUE_PATTERN,
        description="Qualified default engine HTTPS proxy; compared in-template only.",
    )
    no_proxy: str = Field(
        pattern=TEMPLATE_VALUE_PATTERN,
        description="Qualified default engine no-proxy list; compared in-template only.",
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
    """Fixed-template ``docker info`` projection; proxy values never leave the template."""

    model_config = _CLOSED

    server_version: str = Field(max_length=64, description="Engine server version.")
    os_type: str = Field(max_length=64, description="Engine OS type.")
    architecture: str = Field(max_length=64, description="Engine kernel architecture.")
    driver: str = Field(max_length=64, description="Storage driver name.")
    driver_status: tuple[tuple[str, str], ...] = Field(
        max_length=32, description="Storage driver status pairs."
    )
    http_proxy_expected: bool = Field(description="HTTP proxy equals the binding.")
    https_proxy_expected: bool = Field(description="HTTPS proxy equals the binding.")
    no_proxy_expected: bool = Field(description="No-proxy list equals the binding.")
    mirrors: int = Field(ge=0, description="Number of configured registry mirrors.")

    def qualified(self, binding: ExportBinding) -> bool:
        """True only for the exact Phase-A engine with default proxy and no mirrors."""
        return (
            self.server_version == binding.server_version
            and self.os_type == ENGINE_OS_TYPE
            and self.architecture == ENGINE_ARCHITECTURE
            and self.driver == STORAGE_DRIVER
            and DRIVER_TYPE in self.driver_status
            and self.http_proxy_expected
            and self.https_proxy_expected
            and self.no_proxy_expected
            and self.mirrors == 0
        )


class ImageFacts(BaseModel):
    """Fixed-template ``image inspect`` projection; digest membership is a boolean."""

    model_config = _CLOSED

    id: str = Field(max_length=80, description="Store-specific image Id.")
    os: str = Field(max_length=32, description="Image OS.")
    architecture: str = Field(max_length=32, description="Image architecture.")
    layers: tuple[str, ...] = Field(
        max_length=256, description="Ordered RootFS.Layers."
    )
    volumes: int = Field(ge=0, description="Number of Config.Volumes entries.")
    pinned: bool = Field(description="A RepoDigests entry carries the pinned digest.")

    def bound(self, binding: ExportBinding) -> bool:
        """True only for the exact Id, linux/amd64, ordered diff IDs, no volumes, pinned."""
        return (
            self.id == binding.image_id
            and self.os == "linux"
            and self.architecture == "amd64"
            and self.layers == binding.diff_ids
            and self.volumes == 0
            and self.pinned
        )


class ContainerFacts(BaseModel):
    """Fixed-template ``container inspect`` projection; no env, labels or command."""

    model_config = _CLOSED

    id: str = Field(max_length=80, description="Container Id.")
    name: str = Field(max_length=128, description="Container name with leading slash.")
    image: str = Field(max_length=80, description="Image Id the container uses.")
    status: str = Field(max_length=32, description="State.Status.")
    running: bool = Field(description="State.Running.")
    started_at: str = Field(max_length=64, description="State.StartedAt.")
    network: str = Field(max_length=64, description="HostConfig.NetworkMode.")
    mounts: int = Field(ge=0, description="Number of mounts.")
    binds: int = Field(ge=0, description="Number of bind specifications.")
    tmpfs: int = Field(ge=0, description="Number of tmpfs mounts.")
    ports: int = Field(ge=0, description="Number of port bindings.")
    devices: int = Field(ge=0, description="Number of device mappings.")
    cap_add: int = Field(ge=0, description="Number of added capabilities.")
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
            and self.started_at == "0001-01-01T00:00:00Z"
            and self.network == "none"
            and self.mounts == 0
            and self.binds == 0
            and self.tmpfs == 0
            and self.ports == 0
            and self.devices == 0
            and self.cap_add == 0
            and not self.privileged
            and self.read_only
            and self.user == "65532:65532"
            and self.cap_drop == ("ALL",)
            and self.security_opt == ("no-new-privileges",)
            and self.entrypoint == ("/nonexistent",)
        )


class ExportReceipt(BaseModel):
    """Terminal R1B receipt: hashes, sizes, booleans and fixed codes only."""

    model_config = _CLOSED

    schema_version: Literal[1] = Field(
        default=RECEIPT_SCHEMA_VERSION, description="Receipt schema version."
    )
    outcome: Literal["exported", "failed"] = Field(description="Terminal outcome.")
    reason: str | None = Field(
        default=None, pattern=r"^[a-z_]{1,64}$", description="Fixed failure reason."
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
    archive_complete: bool = Field(description="Exit 0, full stream, renamed final.")
    archive_sha256: str | None = Field(
        default=None, pattern=SHA256_HEX_PATTERN, description="SHA-256 of rootfs.tar."
    )
    archive_bytes: int | None = Field(
        default=None, ge=1, description="Exact byte size of rootfs.tar."
    )
    cleanup: Literal[
        "not_created", "unresolved_candidate", "removed", "remove_failed"
    ] = Field(description="Owned-container cleanup outcome.")

    @model_validator(mode="after")
    def _consistent(self) -> "ExportReceipt":
        """Exported iff no reason and a complete hashed archive."""
        exported = self.outcome == "exported"
        complete = (
            self.archive_complete
            and self.archive_sha256 is not None
            and self.archive_bytes is not None
        )
        if exported != (self.reason is None) or exported != complete:
            raise ValueError("inconsistent receipt")
        return self
