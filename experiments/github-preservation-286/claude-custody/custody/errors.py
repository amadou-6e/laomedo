"""Safe custody refusals; mirror the production maintenance refusal contract."""


class CustodyRefused(ValueError):
    """Filesystem custody cannot be established or no longer matches its manifest.

    Carries only the production maintenance code, never paths, identities or
    native diagnostics. A refusal never implies rollback, retry permission or
    an idle root: the pending journal keeps startup blocked. On extraction this
    becomes a documented subclass of the production MaintenanceError.
    """

    code = "operational_maintenance_refused"

    def __init__(self) -> None:
        """Expose only the fixed domain code."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip the fixed refusal without admitting arbitrary diagnostics."""
        return type(self), ()


class CustodyTransportError(OSError):
    """A transport cannot report a supported, certain observation.

    Transport-domain failures are OSError: native call failures, or this
    error for unsupported/uncertain results that have no native error. It
    carries no arguments and is always translated to CustodyRefused by
    admission. Any other exception from a transport is a defect, not domain.
    """

    code = "operational_maintenance_refused"

    def __init__(self) -> None:
        """Carry no native diagnostics."""
        super().__init__()

    def __reduce__(self):
        """Round-trip without arguments."""
        return type(self), ()
