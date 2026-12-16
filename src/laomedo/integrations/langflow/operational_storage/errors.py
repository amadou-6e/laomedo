"""Fixed separate-storage refusals without private SQL, paths or records."""


class OperationalStorageError(RuntimeError):
    """Storage admission or ownership could not be established; do not activate.

    This error never authorizes migration, deletion or identity reassignment.
    Existing files and any already committed records remain authoritative.
    """

    code = "operational_storage_unavailable"

    def __init__(self):
        super().__init__(self.code)

    def __reduce__(self):
        """Preserve the fixed refusal category across native process boundaries."""
        return type(self), ()


class OperationalDataPresent(OperationalStorageError):
    """Identity storage still contains operational rows; preserve them and refuse.

    No data has been moved, deleted or accepted as the new operational store.
    A separately specified maintenance operation is required before activation.
    """

    code = "operational_storage_existing_data"


class MixedStorageTransaction(OperationalStorageError):
    """A statement or transaction spans both stores and cannot safely proceed.

    Roll back the current session; no two-database atomicity is promised and
    no commit is performed by this refusal. Earlier committed work is unaffected.
    """

    code = "operational_storage_mixed_transaction"
