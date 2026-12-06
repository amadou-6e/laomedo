"""Strict, frozen native-install records: binding, lineage, projections, receipts."""

import os
from typing import Annotated, Literal

from builder.models import BuilderContainerFacts, DerivedImageFacts
from builder.settings import LOG_DRIVER
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from native_install.errors import InstallChildStop, InstallFailure
from native_install.settings import (
    CLOSURE_COUNT,
    COMMAND,
    CONTAINER_NAME_PATTERN,
    CONTAINER_USER,
    DERIVED_LAYER_COUNT,
    ENTRYPOINT,
    IMAGE_ID_PATTERN,
    MEMORY_BYTES,
    NANO_CPUS,
    PIDS_LIMIT,
    RECEIPT_SCHEMA_VERSION,
    TMPFS_OPTIONS,
    TMPFS_TARGET,
)

CLOSED = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
WheelFile = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.+!-]{1,250}\.whl$")]


class InstallBinding(BaseModel):
    """Caller input: absolute paths plus the independently retained SHA roots."""

    model_config = CLOSED

    client_path: str = Field(description="Absolute path of the qualified docker.exe.")
    acquisition_directory: str = Field(
        description="Absolute native acquisition directory holding result.json and 327 wheels."
    )
    state_sha256: Sha256 = Field(description="Caller-retained SHA-256 of result.json.")
    plan_sha256: Sha256 = Field(description="Caller-retained acquisition plan SHA-256.")
    builder_receipt: str = Field(
        description="Absolute path of the builder receipt.json."
    )
    builder_receipt_sha256: Sha256 = Field(
        description="Caller-retained receipt SHA-256."
    )
    built_wheels_directory: str = Field(
        description="Absolute builder `wheels/` directory."
    )
    native_manifest_sha256: Sha256 = Field(
        description="Pinned native source manifest SHA."
    )
    core_manifest_sha256: Sha256 = Field(description="Pinned core source manifest SHA.")

    @field_validator(
        "client_path",
        "acquisition_directory",
        "builder_receipt",
        "built_wheels_directory",
    )
    @classmethod
    def _absolute(cls, value: str) -> str:
        """Absolute and NUL-free; no search or relative resolution."""
        if "\x00" in value or not os.path.isabs(value):
            raise ValueError("path must be absolute")
        return value


class LockedArtifact(BaseModel):
    """One acquisition `result.json` artifact (lineage, not authentication)."""

    model_config = CLOSED

    name: str = Field(
        min_length=1, max_length=100, description="Locked distribution name."
    )
    version: str = Field(min_length=1, max_length=64, description="Locked version.")
    filename: WheelFile = Field(description="Wheel file name.")
    url: str = Field(max_length=2048, description="Recorded public URL (data only).")
    sha256: Sha256 = Field(description="Locked whole-file SHA-256.")
    size: int = Field(gt=0, description="Byte size.")
    hash_root: Literal["native_lock", "pypi_https_metadata"] = Field(
        description="Hash root: the native lock, or official PyPI HTTPS metadata."
    )


class MetadataRecord(BaseModel):
    """One PyPI JSON metadata response recorded by `acquire.ps1` (lineage only)."""

    model_config = CLOSED

    name: str = Field(min_length=1, max_length=100, description="Requested name.")
    version: str = Field(min_length=1, max_length=64, description="Exact version.")
    source: str = Field(max_length=200, description="Exact metadata URL fetched.")
    response_sha256: Sha256 = Field(description="SHA-256 of the raw response bytes.")
    requires_python: str | None = Field(max_length=200, description="Declared data.")
    requires_dist: tuple[str, ...] | None = Field(
        max_length=500, description="Declared data, including an explicit null."
    )


class AcquisitionState(BaseModel):
    """The integrated descriptor `result.json`: native lock header plus core pins."""

    model_config = CLOSED

    status: str = Field(max_length=64, description="Terminal status.")
    mode: str = Field(max_length=32, description="Descriptor mode.")
    source_revision: str = Field(max_length=64, description="Native source revision.")
    lock_sha256: Sha256 = Field(description="Native uv.lock SHA-256.")
    plan_sha256: Sha256 = Field(description="Native acquisition plan SHA-256.")
    core_revision: str = Field(max_length=64, description="Core source revision.")
    core_requirements_sha256: Sha256 = Field(
        description="SHA-256 of the core pyproject.toml declaring the pins."
    )
    artifacts: tuple[LockedArtifact, ...] = Field(
        max_length=500, description="Third-party wheels."
    )
    metadata: tuple[MetadataRecord, ...] = Field(
        max_length=8, description="Core-pin PyPI metadata records."
    )
    package_execution: bool = Field(description="Whether any package code ran.")
    review_deferred_by_human: bool = Field(description="Recorded review deferral.")


class ClosureWheel(BaseModel):
    """One verified closure wheel: identity from WheelArchive, bytes hashed on host."""

    model_config = CLOSED

    name: str = Field(max_length=100, description="Canonical distribution name.")
    version: str = Field(max_length=64, description="Verified METADATA version.")
    filename: WheelFile = Field(description="Wheel file name.")
    sha256: Sha256 = Field(description="Host-computed whole-file SHA-256.")
    size: int = Field(gt=0, description="Byte size.")
    origin: Literal["lock", "built"] = Field(
        description="Lock wheel or reviewed build."
    )
    lineage: str = Field(
        max_length=200,
        description=(
            "`lock`: native lock SHA, or `<core requirements SHA>:<metadata "
            "response SHA>` for core pins; `built`: builder source identity."
        ),
    )

    def requirement(self) -> str:
        """`name==version --hash=sha256:<wheel SHA>` (built hash replaces sdist hash)."""
        return f"{self.name}=={self.version} --hash=sha256:{self.sha256}"


class InstallContainerFacts(BuilderContainerFacts):
    """The builder inspect projection, judged against this stage's limits."""

    def hardened(self, image_id: str) -> bool:
        """Created never-started, isolated, unprivileged, bounded, exact command."""
        return (
            self.image == image_id
            and self.status == "created"
            and not self.running
            and self.started_at == "0001-01-01T00:00:00Z"
            and self.network == "none"
            and self.log_driver == LOG_DRIVER
            and not self.mounts_present
            and not self.binds_present
            and not self.ports_present
            and not self.devices_present
            and not self.cap_add_present
            and not self.privileged
            and self.read_only
            and self.user == CONTAINER_USER
            and self.cap_drop == ("ALL",)
            and self.security_opt == ("no-new-privileges",)
            and self.pids_limit == PIDS_LIMIT
            and self.memory == MEMORY_BYTES
            and self.memory_swap == MEMORY_BYTES
            and self.nano_cpus == NANO_CPUS
            and self.tmpfs == {TMPFS_TARGET: TMPFS_OPTIONS}
            and self.working_dir == "/"
            and self.entrypoint == (ENTRYPOINT,)
            and self.cmd == COMMAND
            and not self.open_stdin
            and not self.tty
        )


class InstallImageFacts(DerivedImageFacts):
    """The builder image projection, with this stage's COPY layer count."""

    def bound(self, image_id: str, base_diff_ids: tuple[str, ...]) -> bool:
        """The iidfile ID; linux/amd64; exact R0 prefix plus one layer per COPY."""
        return (
            self.id == image_id
            and self.os == "linux"
            and self.architecture == "amd64"
            and self.diff_ids[: len(base_diff_ids)] == base_diff_ids
            and len(self.diff_ids) == len(base_diff_ids) + DERIVED_LAYER_COUNT
            and not self.volumes_present
        )


class ChildStep(BaseModel):
    """One bounded child subprocess outcome."""

    model_config = CLOSED

    step: Literal["select", "install", "schemes"] = Field(
        description="Fixed step name."
    )
    exit_code: int | None = Field(description="Exit code, or None if timed out.")
    timed_out: bool = Field(description="The step hit its timeout.")


class ChildReceipt(BaseModel):
    """The child's `receipt.json`; the host re-verifies what it claims."""

    model_config = CLOSED

    schema_version: Literal[1] = Field(description="Child receipt schema.")
    outcome: Literal["installed", "failed"] = Field(description="Child outcome.")
    reason: Code | None = Field(description="Registered child reason.")
    steps: tuple[ChildStep, ...] = Field(
        max_length=3, description="Subprocess outcomes."
    )
    file_count: int = Field(
        ge=0, description="Regular files placed in the install tar."
    )

    @model_validator(mode="after")
    def _consistent(self) -> "ChildReceipt":
        """Installed iff no reason, all three steps exit 0, files present."""
        installed = self.outcome == "installed"
        clean = [step.step for step in self.steps] == [
            "select",
            "install",
            "schemes",
        ] and all(step.exit_code == 0 and not step.timed_out for step in self.steps)
        if installed != (self.reason is None) or (
            installed and (not clean or self.file_count < 1)
        ):
            raise ValueError("inconsistent child receipt")
        if self.reason is not None and self.reason not in InstallChildStop.reasons:
            raise ValueError("unregistered child reason")
        return self


class InstallReceipt(BaseModel):
    """Terminal host receipt: hashes, sizes, booleans and fixed codes only."""

    model_config = CLOSED

    schema_version: Literal[1] = Field(
        default=RECEIPT_SCHEMA_VERSION, description="Schema."
    )
    outcome: Literal["installed", "failed"] = Field(description="Terminal outcome.")
    reason: Code | None = Field(default=None, description="Registered failure reason.")
    state_sha256: Sha256 = Field(description="Pinned acquisition state SHA (root).")
    builder_receipt_sha256: Sha256 = Field(
        description="Pinned builder receipt SHA (root)."
    )
    lineage_verified: bool = Field(description="Both documents matched pins and rules.")
    wheels_verified: int = Field(
        ge=0, description="Closure wheels verified on the host."
    )
    requirements_sha256: Sha256 | None = Field(
        default=None, description="requirements.txt SHA."
    )
    context_sha256: Sha256 | None = Field(
        default=None, description="Build context SHA."
    )
    context_bytes: int | None = Field(default=None, description="Build context size.")
    engine_qualified: bool = Field(
        description="Client, engine and base image qualified."
    )
    image_id: str | None = Field(
        default=None,
        pattern=IMAGE_ID_PATTERN,
        description="Derived image Id; retained.",
    )
    image_bound: bool = Field(
        description="Derived image: R0 prefix plus COPY layers only."
    )
    container_name: str = Field(
        pattern=CONTAINER_NAME_PATTERN, description="Generated name."
    )
    container_id: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$", description="Returned ID."
    )
    container_owned: bool = Field(description="Inspect proved ownership.")
    container_hardened: bool = Field(description="Inspect proved isolation.")
    exit_code: int | None = Field(default=None, description="Container exit code.")
    output_sha256: Sha256 | None = Field(default=None, description="Output frame SHA.")
    output_bytes: int | None = Field(default=None, description="Output frame size.")
    child_outcome: Literal["installed", "failed"] | None = Field(
        default=None, description="Child outcome."
    )
    child_reason: Code | None = Field(default=None, description="Child reason.")
    report_verified: bool = Field(
        description="pip report selected exactly the closure."
    )
    schemes_verified: bool = Field(description="Per-wheel pip schemes as expected.")
    inventory_files: int = Field(ge=0, description="Regular installed files returned.")
    inventory_sha256: Sha256 | None = Field(
        default=None, description="inventory.json SHA."
    )
    cleanup: Literal[
        "not_created", "unresolved_candidate", "removed", "remove_failed"
    ] = Field(description="Owned-container cleanup outcome.")

    @field_validator("reason")
    @classmethod
    def _registered(cls, value: str | None) -> str | None:
        """Only a registered host reason."""
        if value is not None and value not in InstallFailure.reasons:
            raise ValueError("unregistered reason")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "InstallReceipt":
        """Installed requires every proof and removal; failed requires a reason."""
        if self.outcome == "installed":
            valid = (
                self.reason is None
                and self.lineage_verified
                and self.wheels_verified == CLOSURE_COUNT
                and None
                not in (
                    self.requirements_sha256,
                    self.context_sha256,
                    self.image_id,
                    self.container_id,
                    self.output_sha256,
                    self.inventory_sha256,
                )
                and self.engine_qualified
                and self.image_bound
                and self.container_owned
                and self.container_hardened
                and self.exit_code == 0
                and self.child_outcome == "installed"
                and self.child_reason is None
                and self.context_bytes is not None
                and self.context_bytes > 0
                and self.output_bytes is not None
                and self.output_bytes > 0
                and self.report_verified
                and self.schemes_verified
                and self.inventory_files > 0
                and self.cleanup == "removed"
            )
        else:
            valid = self.reason is not None
        if not valid or (self.container_hardened and not self.container_owned):
            raise ValueError("inconsistent receipt")
        return self
