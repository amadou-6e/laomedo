"""Project retained provider observations through the shared diagnostic redactor."""

from anvil_safe_errors.redaction import redact_payload
from pydantic import JsonValue


def sanitized(value: object) -> JsonValue:
    """Copy retained data with the activity marker and native object shapes.

    The provider must first apply any launch-specific exact-value redactor.
    OpenCode session metadata and tool-state objects retain their structure;
    nested fields still pass through shared redaction.
    """
    return redact_payload(
        value,
        marker="[redacted]",
        preserve_public_urls=True,
        preserve_object_fields={"session", "state"},
    )
