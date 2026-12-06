"""Strict, frozen runtime-preparation records: binding, image projection, receipt."""

import os
from typing import Annotated, Literal

from builder.models import DerivedImageFacts
from native_install.models import InstallBinding
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from native_runtime.errors import RuntimeFailure
from native_runtime.settings import DERIVED_LAYER_COUNT, RECEIPT_SCHEMA_VERSION

CLOSED = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class RuntimeBinding(BaseModel):
    """Caller input: absolute paths plus the independently retained SHA roots."""

    model_config = CLOSED

    client_path: str = Field(description="Absolute path of the qualified docker.exe.")
    install: InstallBinding = Field(description="The binding the native install used.")
    install_workspace: str = Field(
        description="Absolute successful native-install workspace."
    )
    install_receipt_sha256: Sha256 = Field(
        description="Pinned SHA of its receipt.json."
    )
    base_archive: str = Field(description="Absolute public base rootfs.tar.")
    harness_directory: str = Field(
        description="Absolute native-catalog/catalog directory."
    )
    harness_files: dict[str, Sha256] = Field(
        description="Exactly the tracked `*.py` file names and their SHA-256."
    )

    @field_validator(
        "client_path", "install_workspace", "base_archive", "harness_directory"
    )
    @classmethod
    def _absolute(cls, value: str) -> str:
        """Absolute and NUL-free; no search or relative resolution."""
        if "\x00" in value or not os.path.isabs(value):
            raise ValueError("path must be absolute")
        return value

    @field_validator("harness_files")
    @classmethod
    def _harness(cls, value: dict[str, str]) -> dict[str, str]:
        """Bounded caller-pinned plain source names; evidence checks the exact file set."""
        if not 1 <= len(value) <= 32 or not all(
            name.endswith(".py") and name.replace("_", "a")[:-3].isalnum()
            for name in value
        ):
            raise ValueError("harness names invalid")
        return value


class RuntimeImageFacts(DerivedImageFacts):
    """The builder image projection, judged with this stage's two COPY layers."""

    def bound(self, image_id: str, base_diff_ids: tuple[str, ...]) -> bool:
        """The iidfile ID; linux/amd64; exact R0 prefix plus two layers; no volumes."""
        return (
            self.id == image_id
            and self.os == "linux"
            and self.architecture == "amd64"
            and self.diff_ids[: len(base_diff_ids)] == base_diff_ids
            and len(self.diff_ids) == len(base_diff_ids) + DERIVED_LAYER_COUNT
            and not self.volumes_present
        )


class RuntimeReceipt(BaseModel):
    """Terminal preparation receipt: hashes, counts, booleans and fixed codes only."""

    model_config = CLOSED

    schema_version: Literal[1] = Field(
        default=RECEIPT_SCHEMA_VERSION, description="Schema."
    )
    outcome: Literal["prepared", "built", "failed"] = Field(
        description="Terminal outcome."
    )
    reason: Code | None = Field(default=None, description="Registered failure reason.")
    install_receipt_sha256: Sha256 = Field(
        description="Pinned install receipt SHA (root)."
    )
    install_verified: bool = Field(
        description="Install evidence and closure re-verified."
    )
    base_verified: bool = Field(
        description="Base archive pinned and parsed by BaseView."
    )
    harness_verified: bool = Field(description="Harness files equal the caller map.")
    manifest_sha256: Sha256 | None = Field(
        default=None, description="expected-manifest.json SHA."
    )
    manifest_receipt_sha256: Sha256 | None = Field(
        default=None, description="manifest-receipt.json SHA."
    )
    attributed_files: int = Field(ge=0, description="Attributed expected files.")
    context_sha256: Sha256 | None = Field(
        default=None, description="Runtime context tar SHA."
    )
    context_bytes: int | None = Field(
        default=None, description="Runtime context tar size."
    )
    engine_qualified: bool = Field(
        default=False, description="Docker client/engine/base qualified."
    )
    image_id: str | None = Field(
        default=None, pattern=r"^sha256:[0-9a-f]{64}$", description="Retained image."
    )
    image_bound: bool = Field(
        default=False, description="Image: R0 prefix plus two layers."
    )

    @field_validator("reason")
    @classmethod
    def _registered(cls, value: str | None) -> str | None:
        """Only a registered reason."""
        if value is not None and value not in RuntimeFailure.reasons:
            raise ValueError("unregistered reason")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "RuntimeReceipt":
        """Prepared needs every input proof, manifest and context; built adds the image."""
        prepared = (
            self.reason is None
            and self.install_verified
            and self.base_verified
            and self.harness_verified
            and self.manifest_sha256 is not None
            and self.manifest_receipt_sha256 is not None
            and self.attributed_files > 0
            and self.context_sha256 is not None
            and self.context_bytes is not None
            and self.context_bytes > 0
        )
        if self.outcome == "prepared":
            valid = prepared and self.image_id is None
        elif self.outcome == "built":
            valid = (
                prepared
                and self.engine_qualified
                and self.image_id is not None
                and self.image_bound
            )
        else:
            valid = self.reason is not None
        if not valid:
            raise ValueError("inconsistent receipt")
        return self
