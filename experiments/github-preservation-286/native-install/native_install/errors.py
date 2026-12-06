"""Fixed native-install failures; closed reasons only, never transport data.

Stdlib only: copied into the read-only image and imported by the child
(`InstallChildStop`) as well as by the host (`InstallFailure`). The two
classes are the two sides of the container wire boundary.
"""


class InstallFailure(Exception):
    """The host run did not produce a verified install; ``args == (reason,)``.

    Raised ``from None``. No path, daemon output, stderr, environment or
    package text is carried. A failure never implies any partial artifact is
    valid; the receipt records exactly which proofs were reached.
    """

    code = "native_install_failed"
    reasons = frozenset(
        {
            "workspace_unsafe",
            "workspace_exists",
            "receipt_unbound",
            "input_unbound",
            "wheel_invalid",
            "closure_invalid",
            "transfer_failed",
            "engine_unqualified",
            "image_build_failed",
            "image_unbound",
            "create_unresolved",
            "container_unowned",
            "container_unhardened",
            "run_timeout",
            "output_too_large",
            "output_failed",
            "stream_unconfirmed",
            "output_invalid",
            "child_failed",
            "report_invalid",
            "scheme_invalid",
            "persist_failed",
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


class InstallChildStop(Exception):
    """A fixed in-container refusal; ``args == (reason,)``.

    Ends the child with outcome ``failed`` and no install tar. Work already
    done on the tmpfs is not rolled back; it is discarded with the container.
    """

    code = "native_install_child_failed"
    reasons = frozenset(
        {
            "plan_invalid",
            "input_mismatch",
            "step_timeout",
            "step_failed",
            "scheme_invalid",
            "tree_unexpected",
            "unexpected_failure",
        }
    )

    def __init__(self, reason: str) -> None:
        """Accept only a registered reason."""
        if reason not in self.reasons:
            raise ValueError("unregistered child reason")
        super().__init__(reason)
        self.reason = reason
