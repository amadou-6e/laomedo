"""Fixed runtime-preparation failure; closed reasons only, never transport data."""


class RuntimeFailure(Exception):
    """No expected manifest or image was prepared; ``args == (reason,)``.

    Raised ``from None``. No path, archive content, daemon output or package
    text is carried. Files already written stay as observed; the receipt
    records exactly which proofs were reached.
    """

    code = "native_runtime_failed"
    reasons = frozenset(
        {
            "workspace_unsafe",
            "workspace_exists",
            "install_unbound",
            "base_unbound",
            "harness_unbound",
            "attribution_failed",
            "manifest_invalid",
            "context_failed",
            "engine_unqualified",
            "image_build_failed",
            "image_unbound",
            "persist_failed",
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
