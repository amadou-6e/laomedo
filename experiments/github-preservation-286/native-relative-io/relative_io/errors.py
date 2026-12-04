"""Fixture protocol errors carrying only machine codes."""


class NativeStatusError(OSError):
    """An ntdll call returned a failure NTSTATUS.

    `status` is the raw unsigned 32-bit NTSTATUS; no path or name is kept.
    The protocol records it and stops; it never retries or falls back.
    """

    code = "native_status_failed"

    def __init__(self, status: int) -> None:
        """Retain the unsigned status as the only argument."""
        super().__init__(status)
        self.status = status

    def __reduce__(self):
        """Round-trip with only the status."""
        return type(self), (self.status,)


class FixtureNameRefused(ValueError):
    """A relative name is not one allowlisted single fixture component.

    Raised before any native call; no handle is opened or changed.
    """

    code = "fixture_name_refused"

    def __init__(self) -> None:
        """Expose only the fixed code, never the refused name."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip without arguments."""
        return type(self), ()


class UnsupportedRuntime(OSError):
    """The runtime is not 64-bit Windows; no DLL is loaded and no IO occurs."""

    code = "native_runtime_unsupported"

    def __init__(self) -> None:
        """Expose only the fixed code."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip without arguments."""
        return type(self), ()
