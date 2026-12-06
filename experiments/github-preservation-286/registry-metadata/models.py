"""Closed public R0 descriptors and receipt; no token, header, URL or raw config."""

import base64
import binascii
from typing import Annotated, ClassVar, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    field_validator,
    model_validator,
)

from errors import RegistryMetadataError
from settings import (
    GIT_COMMIT_PATTERN,
    LAYER_COUNT_MAX,
    LAYER_SIZE_MAX,
    METADATA_BODY_MAX,
    PROBE_CHILD_EXIT_FAILED,
    PROBE_CHILD_EXIT_REFUSED,
    PROBE_CHILD_EXIT_VERIFIED,
    PROBE_CHILD_FAILURE_CODE,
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
        """Require equal stored-layer and uncompressed-digest counts."""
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


class EncodedDocuments(BaseModel):
    """Wire form of ``PublicDocuments``: strict base64 text, each bounded to 2 MiB decoded."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    root: str = Field(description="Base64 of the verified public root document.")
    manifest: str | None = Field(
        description="Base64 of the selected platform manifest; required, null for a direct root."
    )
    config: str = Field(description="Base64 of the verified public config document.")

    @field_validator("root", "manifest", "config")
    @classmethod
    def _bounded_base64(cls, value: str | None) -> str | None:
        """Require validated base64 decoding to at most ``METADATA_BODY_MAX`` bytes."""
        if value is not None:
            cls._decode(value)
        return value

    @classmethod
    def _decode(cls, value: str) -> bytes:
        """Strict base64 decode, bounded before and after; ``ValueError`` otherwise."""
        if len(value) > 4 * ((METADATA_BODY_MAX + 2) // 3):
            raise ValueError("encoded document too large")
        try:
            data = base64.b64decode(value, validate=True)
        except binascii.Error:
            raise ValueError("invalid base64") from None
        if len(data) > METADATA_BODY_MAX:
            raise ValueError("decoded document too large")
        return data

    @classmethod
    def from_public(cls, documents: PublicDocuments) -> "EncodedDocuments":
        """Encode verified public bytes for the child's stdout line."""
        return cls(
            root=base64.b64encode(documents.root).decode("ascii"),
            manifest=(
                None
                if documents.manifest is None
                else base64.b64encode(documents.manifest).decode("ascii")
            ),
            config=base64.b64encode(documents.config).decode("ascii"),
        )

    def public(self) -> PublicDocuments:
        """Decode back to bounded ``PublicDocuments``; the caller still rehashes them."""
        return PublicDocuments(
            root=self._decode(self.root),
            manifest=None if self.manifest is None else self._decode(self.manifest),
            config=self._decode(self.config),
        )


class VerifiedChildPayload(BaseModel):
    """Child verified the chain: the public receipt and encoded public documents."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    EXIT_CODE: ClassVar[int] = PROBE_CHILD_EXIT_VERIFIED

    outcome: Literal["verified"] = Field(
        description="Discriminator for a verified child."
    )
    receipt: RegistryReceipt = Field(description="Canonical credential-free receipt.")
    documents: EncodedDocuments = Field(
        description="Encoded public bytes the parent decodes and rehashes."
    )


class RefusedChildPayload(BaseModel):
    """Child stopped on a registered verifier refusal; only its fixed code and reason."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    EXIT_CODE: ClassVar[int] = PROBE_CHILD_EXIT_REFUSED

    outcome: Literal["refused"] = Field(
        description="Discriminator for a refused child."
    )
    code: str = Field(
        pattern=r"^[a-z_]{1,64}$",
        description="Stable code of a verifier refusal class.",
    )
    reason: str = Field(
        pattern=r"^[a-z_]{1,64}$", description="Fixed reason registered by that class."
    )

    @model_validator(mode="after")
    def _registered(self) -> "RefusedChildPayload":
        """Accept only a fixed code/reason pair owned by a verifier refusal."""
        if not RegistryMetadataError.registered(self.code, self.reason):
            raise ValueError("unregistered refusal")
        return self


class FailedChildPayload(BaseModel):
    """Child hit an unexpected failure; no exception text is carried."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    EXIT_CODE: ClassVar[int] = PROBE_CHILD_EXIT_FAILED

    outcome: Literal["failed"] = Field(description="Discriminator for a failed child.")
    code: Literal[PROBE_CHILD_FAILURE_CODE] = Field(
        description="The single fixed unexpected-failure code."
    )


class ProbeChildEnvelope(RootModel):
    """Canonical one-line child result, built by the child and parsed by the parent.

    The wire JSON is the selected variant's object, unchanged from the earlier
    hand-built dictionaries. Callers parse strict JSON with ``StrictJson`` first
    so duplicate keys and non-finite numbers are refused before validation.
    """

    model_config = ConfigDict(frozen=True, strict=True)

    root: Annotated[
        VerifiedChildPayload | RefusedChildPayload | FailedChildPayload,
        Field(discriminator="outcome", description="The selected outcome variant."),
    ]

    @classmethod
    def verified(cls, verification: MetadataVerification) -> "ProbeChildEnvelope":
        """Project a verifier result to the public verified envelope."""
        return cls(
            VerifiedChildPayload(
                outcome="verified",
                receipt=verification.receipt,
                documents=EncodedDocuments.from_public(verification.documents),
            )
        )

    @classmethod
    def refused(cls, error: RegistryMetadataError) -> "ProbeChildEnvelope":
        """Keep only the class code and reason; ``ValueError`` if not a verifier refusal."""
        if type(error) not in RegistryMetadataError.verifier_refusals():
            raise ValueError("unregistered refusal class")
        return cls(
            RefusedChildPayload(
                outcome="refused", code=type(error).code, reason=error.reason
            )
        )

    @classmethod
    def failed(cls) -> "ProbeChildEnvelope":
        """The fixed unexpected-failure envelope."""
        return cls(FailedChildPayload(outcome="failed", code=PROBE_CHILD_FAILURE_CODE))

    @property
    def exit_code(self) -> int:
        """The child exit code paired with this outcome."""
        return self.root.EXIT_CODE

    def matches_exit(self, returncode: object) -> bool:
        """Pure comparison of an observed exit code with the paired one; no process effect."""
        return type(returncode) is int and returncode == self.exit_code

    def line(self) -> bytes:
        """The single stdout line: compact JSON plus a newline."""
        return self.model_dump_json().encode("utf-8") + b"\n"

    def summary(self) -> tuple[str, str | None, str | None]:
        """``(outcome, code, reason)`` for the run record; code and reason None when verified."""
        payload = self.root
        if isinstance(payload, VerifiedChildPayload):
            return payload.outcome, None, None
        if isinstance(payload, RefusedChildPayload):
            return payload.outcome, payload.code, payload.reason
        return payload.outcome, payload.code, None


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
