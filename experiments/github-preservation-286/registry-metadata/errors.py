"""Fixed, safe R0 refusals. Messages carry only a closed reason, never transport data."""


class RegistryMetadataError(Exception):
    """Base R0 refusal: the metadata chain was not established.

    ``args`` is exactly ``(reason,)`` where ``reason`` belongs to the subclass's
    closed ``reasons`` set. No URL, header, body, token or signed query is ever
    an argument. Callers raise these ``from None``.
    """

    code = "registry_metadata_refused"
    reasons: frozenset[str] = frozenset()

    def __init__(self, reason: str) -> None:
        if reason not in self.reasons:
            raise ValueError("unregistered refusal reason")
        super().__init__(reason)
        self.reason = reason

    @classmethod
    def verifier_refusals(cls) -> tuple[type["RegistryMetadataError"], ...]:
        """The five verifier refusal classes a child may report; ``ProbeRefused`` excluded."""
        return (
            TransportRefused,
            AuthRefused,
            DigestMismatch,
            DocumentRefused,
            PlatformRefused,
        )

    @classmethod
    def registered(cls, code: object, reason: object) -> bool:
        """True only if one verifier refusal class owns exactly this code and reason."""
        if not isinstance(code, str) or not isinstance(reason, str):
            return False
        return any(
            kind.code == code and reason in kind.reasons
            for kind in cls.verifier_refusals()
        )


class TransportRefused(RegistryMetadataError):
    """The HTTPS exchange broke the fixed transport contract; no document is trusted."""

    code = "registry_transport_refused"
    reasons = frozenset(
        {
            "connection_failed",
            "unexpected_status",
            "redirect_refused",
            "content_encoding",
            "content_type",
            "content_length",
            "body_too_large",
            "deadline_exceeded",
            "request_limit",
        }
    )


class AuthRefused(RegistryMetadataError):
    """The anonymous token response was missing or malformed; no retry follows."""

    code = "registry_auth_refused"
    reasons = frozenset({"token_missing", "token_malformed"})


class DigestMismatch(RegistryMetadataError):
    """Raw bytes did not match the expected length or SHA-256; nothing was parsed."""

    code = "registry_digest_mismatch"
    reasons = frozenset(
        {
            "root_digest",
            "manifest_digest",
            "manifest_size",
            "config_digest",
            "config_size",
        }
    )


class DocumentRefused(RegistryMetadataError):
    """A verified document was malformed or outside the accepted closed shapes."""

    code = "registry_document_refused"
    reasons = frozenset(
        {
            "malformed_json",
            "duplicate_key",
            "non_finite_number",
            "invalid_integer",
            "invalid_digest",
            "invalid_shape",
            "media_type",
            "foreign_layer",
            "layer_count",
            "rootfs",
        }
    )


class PlatformRefused(RegistryMetadataError):
    """The linux/amd64 platform could not be uniquely and consistently proven."""

    code = "registry_platform_refused"
    reasons = frozenset(
        {"platform_missing", "platform_ambiguous", "platform_mismatch", "nested_index"}
    )


class ProbeRefused(RegistryMetadataError):
    """The outer probe stopped after source binding; nothing unverified was persisted.

    Raised only by the parent ``RegistryProbe``. Public bytes are persisted only
    after verification passes. A persistence failure may leave partial verified
    public files; no completion marker is guaranteed. Other post-binding refusals
    may write a fixed-code record. No child output, stderr or path is an argument.
    """

    code = "registry_probe_refused"
    reasons = frozenset(
        {
            "environment_invalid",
            "launch_failed",
            "deadline_exceeded",
            "kill_unconfirmed",
            "child_stderr",
            "output_too_large",
            "output_malformed",
            "digest_mismatch",
            "persist_failed",
            "unexpected_failure",
        }
    )
