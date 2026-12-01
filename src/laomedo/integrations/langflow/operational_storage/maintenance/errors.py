"""Safe offline-maintenance refusal, including unconfirmed filesystem outcomes."""


class MaintenanceError(ValueError):
    """Maintenance cannot proceed or startup cannot establish an idle root.

    The stable code carries no paths, data or native diagnostics. Intent and
    temporary artifacts may remain after a write failure; this never guarantees
    rollback, authorizes a retry, or permits startup/reconciliation by itself.
    """

    code = "operational_maintenance_refused"

    def __init__(self) -> None:
        """Expose only the fixed domain code, preserving ValueError CLI handling."""
        super().__init__(self.code)

    def __reduce__(self):
        """Round-trip the fixed refusal without admitting arbitrary diagnostics."""
        return type(self), ()
