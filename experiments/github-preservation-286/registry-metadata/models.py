"""Closed public R0 descriptors and receipt; no token, header, URL or raw config."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from settings import (
    LAYER_COUNT_MAX,
    LAYER_SIZE_MAX,
    METADATA_BODY_MAX,
    REFERENCE_LABEL,
    REPOSITORY,
    SHA256_DIGEST_PATTERN,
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
