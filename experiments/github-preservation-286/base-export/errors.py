"""Fixed R1B export failures; arguments are only a closed reason, never transport data."""


class BaseExportFailure(Exception):
    """The export did not complete; ``args`` is exactly ``(reason,)``.

    Raised ``from None`` with a reason from the closed ``reasons`` set. No
    path, daemon output, stderr, label or environment value is ever carried.
    """

    code = "base_export_failed"
    reasons = frozenset(
        {
            "workspace_unsafe",
            "workspace_exists",
            "client_unbound",
            "environment_invalid",
            "docker_unavailable",
            "docker_timeout",
            "docker_output_too_large",
            "docker_output_failed",
            "engine_unqualified",
            "image_unbound",
            "create_unresolved",
            "container_unowned",
            "container_unhardened",
            "export_failed",
            "stream_unconfirmed",
            "cleanup_failed",
            "receipt_invalid",
            "receipt_write_failed",
            "unexpected_failure",
        }
    )

    def __init__(self, reason: str) -> None:
        """Accept only a registered reason."""
        if reason not in self.reasons:
            raise ValueError("unregistered failure reason")
        super().__init__(reason)
        self.reason = reason
