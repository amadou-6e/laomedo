"""Fixed wheel-builder failures; only closed reasons, never transport data.

Stdlib only: this module is copied into the read-only derived image and is
imported by the in-container child (`ChildStop`) as well as by the host
(`BuilderFailure`). The two classes are the two sides of the wire boundary.
"""


class BuilderFailure(Exception):
    """The build did not complete; ``args`` is exactly ``(reason,)``.

    Raised ``from None`` with a registered reason. No path, daemon output,
    stderr, environment or package log text is ever carried.
    """

    code = "native_builder_failed"
    reasons = frozenset(
        {
            "workspace_unsafe",
            "workspace_exists",
            "input_unbound",
            "source_unbound",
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
            "child_failed",
            "output_invalid",
            "wheel_invalid",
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


class ChildStop(Exception):
    """A fixed in-container child refusal; ``args`` is exactly ``(reason,)``.

    A stop ends the child run with outcome ``failed``. Work already done on the
    tmpfs (venv, copies, earlier wheels) is NOT rolled back; it is discarded with
    the container and only reported wheels are re-verified by the host.
    """

    code = "native_builder_child_failed"
    reasons = frozenset(
        {
            "plan_invalid",
            "input_mismatch",
            "step_timeout",
            "step_failed",
            "backend_closure",
            "wheel_unexpected",
            "unexpected_failure",
        }
    )

    def __init__(self, reason: str) -> None:
        """Accept only a registered reason."""
        if reason not in self.reasons:
            raise ValueError("unregistered child reason")
        super().__init__(reason)
        self.reason = reason
