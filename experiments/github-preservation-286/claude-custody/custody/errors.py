"""Safe custody refusal; mirrors the production maintenance refusal contract."""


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
