"""Closed public R0 descriptors and receipt; no token, header, URL or raw config."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from settings import (
    GIT_COMMIT_PATTERN,
    LAYER_COUNT_MAX,
    LAYER_SIZE_MAX,
    METADATA_BODY_MAX,
    PROBE_RECORD_SCHEMA_VERSION,
    REFERENCE_LABEL,
    REPOSITORY,
    SHA256_DIGEST_PATTERN,
    SHA256_HEX_PATTERN,
    UTC_SECONDS_PATTERN,
)


class Descriptor(BaseModel):
    """One content-addressed descriptor whose digest and size are public facts."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    media_type: str = Field(
        min_length=1, max_length=255, description="Registry descriptor media type."
    )
    digest: str = Field(
        pattern=SHA256_DIGEST_PATTERN,
        description="SHA-256 of the descriptor's stored content bytes.",
    )
    size: int = Field(
        gt=0, le=LAYER_SIZE_MAX, description="Expected stored content length in bytes."
    )


class RegistryReceipt(BaseModel):
    """Canonical R0 receipt: verified chain digests and the two separate layer chains.

    ``layers`` are the stored registry blob descriptors (often compressed; an
    OCI ``tar`` layer is not); ``diff_ids`` are the config's uncompressed rootfs
    digests. The chains are separate and no relation between them is inferred.
    Neither was downloaded or verified.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    repository: Literal["library/python"] = Field(
        default=REPOSITORY, description="The single public repository permitted by R0."
    )
    reference_label: Literal[REFERENCE_LABEL] = Field(
        default=REFERENCE_LABEL,
        description="Fixed reference label; only its digest, not its tag, is verified.",
    )
    root_digest: str = Field(
        pattern=SHA256_DIGEST_PATTERN,
        description="Verified SHA-256 of the raw pinned root index or manifest.",
    )
    root_media_type: str = Field(
        min_length=1,
        max_length=255,
        description="Verified root document type, index/list or platform manifest.",
    )
    manifest: Descriptor = Field(
        description="Size and digest of the verified selected platform manifest."
    )
    config: Descriptor = Field(
        description="Size and digest of the verified Linux/amd64 image config."
    )
    os: Literal["linux"] = Field(description="Operating system proved by the config.")
    architecture: Literal["amd64"] = Field(
        description="Architecture proved by the config and any selected platform descriptor."
    )
    layers: tuple[Descriptor, ...] = Field(
        min_length=1,
        max_length=LAYER_COUNT_MAX,
        description="Ordered stored-layer descriptors; layer bytes were not fetched.",
    )
    diff_ids: tuple[Annotated[str, Field(pattern=SHA256_DIGEST_PATTERN)], ...] = Field(
        min_length=1,
        max_length=LAYER_COUNT_MAX,
        description="Ordered uncompressed layer digests claimed by the verified config.",
    )

    @model_validator(mode="after")
    def _chains_agree(self) -> "RegistryReceipt":
        if len(self.layers) != len(self.diff_ids):
            raise ValueError("layer and diff_id counts differ")
        return self


class PublicDocuments(BaseModel):
    """Raw verified public bytes for independent hashing; never the auth response."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    root: bytes = Field(
        repr=False,
        max_length=METADATA_BODY_MAX,
        description="Verified raw public root document bytes, hidden from repr.",
    )
    manifest: bytes | None = Field(
        repr=False,
        max_length=METADATA_BODY_MAX,
        description="Verified platform manifest bytes, or None when already the root.",
    )
    config: bytes = Field(
        repr=False,
        max_length=METADATA_BODY_MAX,
        description="Verified raw public config bytes; never the token response.",
    )


class MetadataVerification(BaseModel):
    """Result of one R0 run: the receipt plus separately held raw documents."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    receipt: RegistryReceipt = Field(
        description="Canonical credential-free R0 receipt."
    )
    documents: PublicDocuments = Field(
        repr=False,
        description="Separately retained verified public bytes for independent hashing.",
    )


class ProbeRecord(BaseModel):
    """Persisted outer-probe run record, written last as the completion marker.

    Holds only public hashes, fixed outcome codes and the public receipt. It
    never holds a path, username, environment name or value, token, header,
    query string, stderr content or interpreter version.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    schema_version: Literal[1] = Field(
        default=PROBE_RECORD_SCHEMA_VERSION, description="Probe record schema version."
    )
    reference_label: Literal[REFERENCE_LABEL] = Field(
        default=REFERENCE_LABEL, description="Fixed public reference the run targeted."
    )
    source_commit: str = Field(
        pattern=GIT_COMMIT_PATTERN,
        description="Reviewed source commit named by the operator scope.",
    )
    source_sha256: dict[str, Annotated[str, Field(pattern=SHA256_HEX_PATTERN)]] = Field(
        min_length=5,
        max_length=5,
        description="SHA-256 of each of the five verified source files, by basename.",
    )
    interpreter_sha256: str = Field(
        pattern=SHA256_HEX_PATTERN,
        description="SHA-256 of the bound base python.exe only; not its DLLs or libraries.",
    )
    outcome: Literal["verified", "refused", "failed", "probe_refused"] = Field(
        description="Child verified/refused/failed, or a parent refusal after binding."
    )
    code: str | None = Field(
        default=None,
        pattern=r"^[a-z_]{1,64}$",
        description="Fixed refusal or failure code; None when verified.",
    )
    reason: str | None = Field(
        default=None,
        pattern=r"^[a-z_]{1,64}$",
        description="Fixed refusal reason; None when verified or failed.",
    )
    receipt: RegistryReceipt | None = Field(
        default=None, description="Rehashed public receipt; present only when verified."
    )
    stdout_bytes: int = Field(
        ge=0, description="Child stdout length; zero when discarded on timeout."
    )
    stderr_bytes: int = Field(
        ge=0, description="Child stderr length only; its content is never kept."
    )
    completed_utc: str = Field(
        pattern=UTC_SECONDS_PATTERN, description="Record completion time, UTC seconds."
    )

    @model_validator(mode="after")
    def _outcome_shape(self) -> "ProbeRecord":
        """Require a receipt only for verified runs and fixed codes for refusals."""
        verified = self.outcome == "verified"
        if verified != (self.receipt is not None):
            raise ValueError("receipt must accompany exactly the verified outcome")
        if verified and (self.code is not None or self.reason is not None):
            raise ValueError("verified records carry no code")
        if not verified and self.code is None:
            raise ValueError("unverified records carry a fixed code")
        if (self.outcome == "failed") != (self.reason is None) and not verified:
            raise ValueError("only failed records omit the reason")
        return self
