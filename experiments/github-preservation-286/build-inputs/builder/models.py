"""Strict, frozen wheel-builder records: caller binding, pins, projections, receipts."""

import os
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from builder.errors import BuilderFailure, ChildStop
from builder.settings import (
    BUILD_TARGETS,
    BUILD_STEPS,
    CONTAINER_NAME_PATTERN,
    CONTAINER_USER,
    COMMAND,
    DERIVED_LAYER_COUNT,
    IMAGE_ID_PATTERN,
    ENTRYPOINT,
    INPUT_PINS,
    MEMORY_BYTES,
    LOG_DRIVER,
    NANO_CPUS,
    PIDS_LIMIT,
    RECEIPT_SCHEMA_VERSION,
    TMPFS_OPTIONS,
    TMPFS_TARGET,
    WHEEL_TAGS,
)

CLOSED = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
WheelName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z0-9_.]{1,200}-[0-9A-Za-z.+!]{1,64}-[a-z0-9.]{1,40}-none-any\.whl$"
    ),
]


class BuilderBinding(BaseModel):
    """Caller input: absolute local paths only; all identities are fixed in settings."""

    model_config = CLOSED

    client_path: str = Field(description="Absolute path of the qualified docker.exe.")
    input_directory: str = Field(
        description="Absolute R2 hash-verified input directory."
    )
    native_source: str = Field(description="Absolute native Git export `source` root.")
    native_manifest: str = Field(description="Absolute native `source-manifest.json`.")
    core_source: str = Field(description="Absolute core Git export `source` root.")
    core_manifest: str = Field(description="Absolute core `source-manifest.json`.")

    @field_validator("*")
    @classmethod
    def _absolute(cls, value: str) -> str:
        """Every path is absolute and NUL-free; no search or relative resolution."""
        if "\x00" in value or not os.path.isabs(value):
            raise ValueError("path must be absolute")
        return value


class ArtifactPin(BaseModel):
    """One fixed public input file with its hash root."""

    model_config = CLOSED

    role: Literal["sdist", "backend"] = Field(description="Build input role.")
    filename: str = Field(
        pattern=r"^[A-Za-z0-9_.+-]{1,200}$", description="Exact file name."
    )
    name: str = Field(min_length=1, max_length=100, description="Distribution name.")
    version: str = Field(min_length=1, max_length=64, description="Exact version.")
    sha256: Sha256 = Field(description="Exact whole-file SHA-256.")
    size: int = Field(gt=0, description="Exact byte size.")
    hash_root: Literal["native_lock", "pypi_https_metadata"] = Field(
        description="Where the pinned hash came from; PyPI roots are not lock roots."
    )

    @classmethod
    def fixed(cls) -> tuple["ArtifactPin", ...]:
        """The eleven fixed R2 inputs."""
        keys = ("role", "filename", "name", "version", "sha256", "size", "hash_root")
        return tuple(cls(**dict(zip(keys, pin))) for pin in INPUT_PINS)


class BuildTarget(BaseModel):
    """One of the eight wheels to build, with its expected identity."""

    model_config = CLOSED

    key: str = Field(pattern=r"^[a-z0-9-]{1,64}$", description="Stable target key.")
    kind: Literal["sdist", "source"] = Field(
        description="Sdist file or Git source dir."
    )
    input: str = Field(
        min_length=1, max_length=200, description="Transfer-relative input."
    )
    dist: str = Field(min_length=1, max_length=100, description="Distribution name.")
    version: str = Field(min_length=1, max_length=64, description="Exact version.")

    @property
    def wheel_prefix(self) -> str:
        """Wheel filename prefix `<normalized_name>-<version>-` (PEP 491 escaping)."""
        return re.sub(r"[-_.]+", "_", self.dist).lower() + "-" + self.version + "-"

    def matches(self, filename: str) -> bool:
        """Exact name/version prefix and an allowed pure tag."""
        return any(filename == f"{self.wheel_prefix}{tag}.whl" for tag in WHEEL_TAGS)

    @classmethod
    def fixed(cls) -> tuple["BuildTarget", ...]:
        """The eight fixed targets."""
        keys = ("key", "kind", "input", "dist", "version")
        return tuple(cls(**dict(zip(keys, target))) for target in BUILD_TARGETS)


class SourceFile(BaseModel):
    """One Git-export file as declared by its manifest."""

    model_config = CLOSED

    path: str = Field(min_length=1, max_length=1024, description="Relative POSIX path.")
    mode: Literal["100644", "100755"] = Field(description="Git file mode; no links.")
    sha256: Sha256 = Field(description="Exact SHA-256.")
    size: int = Field(ge=0, description="Exact byte size.")

    @field_validator("path")
    @classmethod
    def _safe(cls, value: str) -> str:
        """Relative, no empty/./.. segment, no backslash, NUL or control characters."""
        if (
            value.startswith("/")
            or ":" in value
            or any(part in ("", ".", "..") for part in value.split("/"))
            or any(char == "\\" or ord(char) < 0x20 or char == "\x7f" for char in value)
        ):
            raise ValueError("unsafe path")
        return value


class BuilderContainerFacts(BaseModel):
    """Fixed-template `container inspect` projection of the builder container."""

    model_config = CLOSED

    id: str = Field(max_length=80, description="Container Id.")
    name: str = Field(max_length=128, description="Name with leading slash.")
    image: str = Field(max_length=80, description="Image Id.")
    status: str = Field(max_length=32, description="State.Status.")
    running: bool = Field(description="State.Running.")
    started_at: str = Field(max_length=64, description="State.StartedAt.")
    network: str = Field(max_length=64, description="HostConfig.NetworkMode.")
    log_driver: str = Field(max_length=64, description="HostConfig.LogConfig.Type.")
    mounts_present: bool = Field(description="Any mount exists.")
    binds_present: bool = Field(description="Any bind exists.")
    ports_present: bool = Field(description="Any port binding exists.")
    devices_present: bool = Field(description="Any device mapping exists.")
    cap_add_present: bool = Field(description="Any capability added.")
    privileged: bool = Field(description="HostConfig.Privileged.")
    read_only: bool = Field(description="HostConfig.ReadonlyRootfs.")
    user: str = Field(max_length=64, description="Config.User.")
    cap_drop: tuple[str, ...] | None = Field(max_length=16, description="CapDrop.")
    security_opt: tuple[str, ...] | None = Field(
        max_length=16, description="SecurityOpt."
    )
    pids_limit: int | None = Field(description="HostConfig.PidsLimit.")
    memory: int = Field(description="HostConfig.Memory bytes.")
    memory_swap: int = Field(description="HostConfig.MemorySwap bytes.")
    nano_cpus: int = Field(description="HostConfig.NanoCpus.")
    tmpfs: dict[str, str] | None = Field(description="HostConfig.Tmpfs map.")
    working_dir: str = Field(max_length=256, description="Config.WorkingDir.")
    entrypoint: tuple[str, ...] | None = Field(max_length=8, description="Entrypoint.")
    cmd: tuple[str, ...] | None = Field(max_length=8, description="Config.Cmd.")
    open_stdin: bool = Field(description="Config.OpenStdin.")
    tty: bool = Field(description="Config.Tty.")
    own_label: bool = Field(description="Own label equals the generated name.")

    def owned(self, container_id: str, name: str) -> bool:
        """Returned Id, generated name and own label all match."""
        return self.id == container_id and self.name == "/" + name and self.own_label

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


class DerivedImageFacts(BaseModel):
    """Fixed-template `image inspect` projection of the derived input image."""

    model_config = CLOSED

    id: str = Field(max_length=80, description="Image Id.")
    os: str = Field(max_length=32, description="Image OS.")
    architecture: str = Field(max_length=32, description="Image architecture.")
    diff_ids: tuple[str, ...] = Field(
        max_length=64, description="RootFS layer diff IDs."
    )
    volumes_present: bool = Field(description="Any Config.Volumes declared.")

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

    step: str = Field(pattern=r"^[a-z0-9_-]{1,64}$", description="Fixed step name.")
    exit_code: int | None = Field(description="Exit code, or None if timed out.")
    timed_out: bool = Field(description="The step hit its timeout.")


class ChildWheel(BaseModel):
    """One wheel as reported by the child."""

    model_config = CLOSED

    key: str = Field(pattern=r"^[a-z0-9-]{1,64}$", description="Target key.")
    filename: WheelName = Field(description="Built wheel file name.")
    sha256: Sha256 = Field(description="Child-computed SHA-256.")
    size: int = Field(gt=0, description="Byte size.")


class ChildReceipt(BaseModel):
    """The child's `receipt.json`; the host re-verifies everything it claims."""

    model_config = CLOSED

    schema_version: Literal[1] = Field(description="Child receipt schema.")
    outcome: Literal["built", "failed"] = Field(description="Child outcome.")
    reason: Code | None = Field(description="Fixed child failure reason.")
    backends: tuple[str, ...] = Field(
        max_length=32, description="Installed backend dists."
    )
    steps: tuple[ChildStep, ...] = Field(
        max_length=32, description="Subprocess outcomes."
    )
    wheels: tuple[ChildWheel, ...] = Field(max_length=16, description="Built wheels.")

    @field_validator("reason")
    @classmethod
    def _closed_reason(cls, value: str | None) -> str | None:
        """Only a fixed in-container outcome code may cross the boundary."""
        if value is not None and value not in ChildStop.reasons:
            raise ValueError("unregistered child reason")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "ChildReceipt":
        """Built iff no reason, eight wheels and all steps exit 0."""
        built = self.outcome == "built"
        clean = all(step.exit_code == 0 and not step.timed_out for step in self.steps)
        if built != (self.reason is None) or (
            built
            and (
                len(self.wheels) != len(BUILD_TARGETS)
                or not clean
                or {wheel.key for wheel in self.wheels}
                != {target[0] for target in BUILD_TARGETS}
                or tuple(step.step for step in self.steps) != BUILD_STEPS
                or sorted(self.backends)
                != sorted(pin[2] for pin in INPUT_PINS if pin[0] == "backend")
            )
        ):
            raise ValueError("inconsistent child receipt")
        return self


class BuiltWheel(BaseModel):
    """One host-verified, persisted wheel and the source it was built from."""

    model_config = CLOSED

    key: str = Field(pattern=r"^[a-z0-9-]{1,64}$", description="Target key.")
    dist: str = Field(max_length=100, description="Verified METADATA Name.")
    version: str = Field(max_length=64, description="Verified METADATA Version.")
    filename: WheelName = Field(description="Wheel file name.")
    sha256: Sha256 = Field(description="Host-computed whole-file SHA-256.")
    size: int = Field(gt=0, description="Byte size.")
    source_kind: Literal["sdist", "source"] = Field(description="Input kind.")
    source_identity: str = Field(
        max_length=200,
        description="Sdist SHA-256, or `<revision>:<project dir>` for Git sources.",
    )


class BuildReceipt(BaseModel):
    """Terminal builder receipt: hashes, sizes, booleans and fixed codes only."""

    model_config = CLOSED

    schema_version: Literal[1] = Field(
        default=RECEIPT_SCHEMA_VERSION, description="Receipt schema version."
    )
    outcome: Literal["built", "failed"] = Field(description="Terminal outcome.")
    reason: Code | None = Field(default=None, description="Registered failure reason.")
    inputs_verified: bool = Field(description="Eleven public inputs verified.")
    sources_verified: bool = Field(description="Both Git exports fully verified.")
    transfer_sha256: Sha256 | None = Field(
        default=None, description="Transfer tar SHA."
    )
    transfer_bytes: int | None = Field(default=None, description="Transfer tar size.")
    native_manifest_sha256: Sha256 | None = Field(
        default=None, description="SHA-256 of the native source manifest read."
    )
    core_manifest_sha256: Sha256 | None = Field(
        default=None, description="SHA-256 of the core source manifest read."
    )
    engine_qualified: bool = Field(
        description="Client, engine and base image qualified."
    )
    builder_image_id: str | None = Field(
        default=None,
        pattern=IMAGE_ID_PATTERN,
        description="Derived read-only input image Id (iidfile == inspect Id); retained.",
    )
    image_bound: bool = Field(
        default=False,
        description="Derived image inspected: R0 prefix, COPY layers only.",
    )
    container_name: str = Field(
        pattern=CONTAINER_NAME_PATTERN, description="Generated name."
    )
    container_id: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$", description="Returned container ID."
    )
    container_owned: bool = Field(description="Inspect proved ownership.")
    container_hardened: bool = Field(description="Inspect proved hardening.")
    exit_code: int | None = Field(default=None, description="Container exit code.")
    output_sha256: Sha256 | None = Field(default=None, description="Output tar SHA.")
    output_bytes: int | None = Field(default=None, description="Output tar size.")
    child_outcome: Literal["built", "failed"] | None = Field(
        default=None, description="Child receipt outcome, if a valid one arrived."
    )
    child_reason: Code | None = Field(default=None, description="Child failure reason.")
    wheels: tuple[BuiltWheel, ...] = Field(default=(), description="Persisted wheels.")
    cleanup: Literal[
        "not_created", "unresolved_candidate", "removed", "remove_failed"
    ] = Field(description="Owned-container cleanup outcome.")

    @field_validator("reason")
    @classmethod
    def _registered(cls, value: str | None) -> str | None:
        """Only a registered builder reason."""
        if value is not None and value not in BuilderFailure.reasons:
            raise ValueError("unregistered reason")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "BuildReceipt":
        """Built requires every proof, eight wheels and removal; failed requires a reason."""
        if self.outcome == "built":
            valid = (
                self.reason is None
                and self.inputs_verified
                and self.sources_verified
                and self.native_manifest_sha256 is not None
                and self.core_manifest_sha256 is not None
                and self.transfer_sha256 is not None
                and self.transfer_bytes is not None
                and self.transfer_bytes > 0
                and self.engine_qualified
                and self.builder_image_id is not None
                and self.image_bound
                and self.container_owned
                and self.container_id is not None
                and self.container_hardened
                and self.exit_code == 0
                and self.child_outcome == "built"
                and self.child_reason is None
                and self.output_sha256 is not None
                and self.output_bytes is not None
                and self.output_bytes > 0
                and len(self.wheels) == len(BUILD_TARGETS)
                and {wheel.key for wheel in self.wheels}
                == {target[0] for target in BUILD_TARGETS}
                and self.cleanup == "removed"
            )
        else:
            valid = self.reason is not None
        if not valid or (self.container_hardened and not self.container_owned):
            raise ValueError("inconsistent receipt")
        return self
