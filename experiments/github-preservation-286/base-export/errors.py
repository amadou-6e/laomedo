"""Fixed R1B export failures; arguments are only a closed reason, never transport data."""


class BaseExportFailure(Exception):
    """An acquisition failed or its outcome is unconfirmed; no rollback is promised.

    ``args`` is exactly ``(reason,)`` from the closed set below. No transport
    text is added to the exception's own fields. Transport boundaries suppress
    implicit context in standard tracebacks, but Python may retain an internal
    ``__context__``; callers must publish the fixed reason, not raw exceptions.

    ``workspace_*`` from ``BaseExport.run`` precedes all Docker calls, although
    owned workspace files may exist. A receipt construction/write failure can
    follow completed acquisition and cleanup. Transport failures may leave
    daemon effects unconfirmed even after the CLI is killed. Consult the owned
    scope and terminal/recovery receipts before any further action; never infer
    no effects or permission to replay from this exception alone. Ordinary run
    failures return an explicit receipt; preparation/receipt failures can raise.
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
