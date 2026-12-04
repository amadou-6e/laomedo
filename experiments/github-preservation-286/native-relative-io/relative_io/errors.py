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


class FixtureBudgetExceeded(RuntimeError):
    """frozen-copy-v1 backup progress exceeded its experimental budget.

    Raised from the backup progress callback between page batches; Python
    finishes the backup and propagates it. The partial destination is retained
    and nothing is verified. It cannot interrupt a batch or SQLite's own open
    retries, so it is not a hard wall-clock timeout.
    """

    code = "fixture_budget_exceeded"

    def __init__(self) -> None:
        """Expose only the fixed code."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip without arguments."""
        return type(self), ()


class FixtureUriRefused(ValueError):
    """A fixture path cannot be expressed as an exact local-drive SQLite URI.

    Raised before SQLite is called; the path is never echoed.
    """

    code = "fixture_uri_refused"

    def __init__(self) -> None:
        """Expose only the fixed code."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip without arguments."""
        return type(self), ()


class FixtureSqliteRefused(ValueError):
    """An opened SQLite connection refused the fixed fixture configuration.

    Memory temp store (readback 2, compile TEMP_STORE 1/2/3), page size,
    DELETE journal mode or foreign keys did not read back exactly. Raised
    before any data statement that depends on it; the connection is still
    closed by its owner. Nothing is retried.
    """

    code = "fixture_sqlite_refused"

    def __init__(self) -> None:
        """Expose only the fixed code."""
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
