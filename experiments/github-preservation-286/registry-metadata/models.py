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

    media_type: str = Field(min_length=1, max_length=255)
    digest: str = Field(pattern=SHA256_DIGEST_PATTERN)
    size: int = Field(gt=0, le=LAYER_SIZE_MAX)


class RegistryReceipt(BaseModel):
    """Canonical R0 receipt: verified chain digests and the two separate layer chains.

    ``layers`` are the stored registry blob descriptors (often compressed; an
    OCI ``tar`` layer is not); ``diff_ids`` are the config's uncompressed rootfs
    digests. The chains are separate and no relation between them is inferred.
    Neither was downloaded or verified.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    repository: Literal["library/python"] = REPOSITORY
    reference_label: Literal[REFERENCE_LABEL] = REFERENCE_LABEL
    root_digest: str = Field(pattern=SHA256_DIGEST_PATTERN)
    root_media_type: str = Field(min_length=1, max_length=255)
    manifest: Descriptor
    config: Descriptor
    os: Literal["linux"]
    architecture: Literal["amd64"]
    layers: tuple[Descriptor, ...] = Field(min_length=1, max_length=LAYER_COUNT_MAX)
    diff_ids: tuple[Annotated[str, Field(pattern=SHA256_DIGEST_PATTERN)], ...] = Field(
        min_length=1, max_length=LAYER_COUNT_MAX
    )

    @model_validator(mode="after")
    def _chains_agree(self) -> "RegistryReceipt":
        if len(self.layers) != len(self.diff_ids):
            raise ValueError("layer and diff_id counts differ")
        return self


class PublicDocuments(BaseModel):
    """Raw verified public bytes for independent hashing; never the auth response."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    root: bytes = Field(repr=False, max_length=METADATA_BODY_MAX)
    manifest: bytes | None = Field(repr=False, max_length=METADATA_BODY_MAX)
    config: bytes = Field(repr=False, max_length=METADATA_BODY_MAX)


class MetadataVerification(BaseModel):
    """Result of one R0 run: the receipt plus separately held raw documents."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    receipt: RegistryReceipt
    documents: PublicDocuments = Field(repr=False)
