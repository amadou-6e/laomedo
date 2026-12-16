"""Verify that Windows maintenance rejects a different boot identity before data access."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from win32security import (
    ConvertSecurityDescriptorToStringSecurityDescriptor,
    DACL_SECURITY_INFORMATION,
    GetNamedSecurityInfo,
    OWNER_SECURITY_INFORMATION,
    SDDL_REVISION_1,
    SE_FILE_OBJECT,
)

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.models import DirectoryPermissionPolicy
from laomedo.host.private_state.utils import (
    prepare_private_directory,
    verify_private_directory,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)


def directory_descriptor(path):
    """Observe the native owner and DACL without changing either."""
    flags = OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    descriptor = GetNamedSecurityInfo(str(path), SE_FILE_OBJECT, flags)
    return ConvertSecurityDescriptorToStringSecurityDescriptor(
        descriptor, SDDL_REVISION_1, flags
    )


def run():
    """Check native descriptor enforcement with only the caller SID substituted."""
    policy = DirectoryPermissionPolicy.from_host(deadline=monotonic() + 60)
    results = {}
    with tempfile.TemporaryDirectory(prefix="laomedo-offline-owner-") as directory:
        root = Path(directory).resolve() / "profile"
        prepare_private_directory(root, policy=policy)
        verify_private_directory(root, policy=policy)
        results["original_owner_admitted"] = True
        store = root / "langflow" / "flow.db"
        store.parent.mkdir()
        with closing(sqlite3.connect(store)) as connection, connection:
            connection.execute("CREATE TABLE fixture (value TEXT NOT NULL)")
            connection.execute("INSERT INTO fixture VALUES (?)", ("synthetic",))
        descriptor = directory_descriptor(root)
        database = sha256(store.read_bytes()).digest()
        identity = store.stat()
        maintenance = MaintenanceInspection(root)

        with (
            patch(
                "laomedo.host.private_state.utils._owner_sid",
                return_value="S-1-5-18",
            ),
            patch.object(maintenance, "_read_store") as open_store,
            patch.object(maintenance, "_broker_lock") as lock_broker,
        ):
            for operation, method in (
                ("inspect", maintenance.inspect_legacy),
                ("cutover", lambda: maintenance.run_cutover(uuid4())),
            ):
                try:
                    method()
                except PrivateStateError as error:
                    if error.code != "private_state_permissions_unverified":
                        raise
                    results[f"{operation}_refused_other_identity"] = True
                else:
                    raise RuntimeError(f"{operation} admitted a different identity")
            open_store.assert_not_called()
            lock_broker.assert_not_called()
        if (
            directory_descriptor(root) != descriptor
            or sha256(store.read_bytes()).digest() != database
            or (store.stat().st_dev, store.stat().st_ino)
            != (identity.st_dev, identity.st_ino)
            or (root / "maintenance").exists()
            or (root / "operations").exists()
        ):
            raise RuntimeError("The refused maintenance operation changed the fixture")
        verify_private_directory(root, policy=policy)
        results["descriptor_and_database_preserved"] = True
    print(json.dumps(results, sort_keys=True))


if __name__ == "__main__":
    run()
