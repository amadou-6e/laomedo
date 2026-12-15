"""Early refusal, bounded journal IO, and pinned native schema comparison."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import stat
from uuid import uuid4

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.utils import validate_private_path
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    MAX_RECORD_BYTES,
    PENDING_NAME,
    REORDERABLE_CONSTRAINT_HASHES,
)


def matches_native_constraint_order(table: str, expected: str, observed: str) -> bool:
    """Accept only permutations of a complete pinned trailing constraint block."""
    binding = REORDERABLE_CONSTRAINT_HASHES.get(table)
    if binding is None:
        return False
    expected_prefix = _constraint_prefix(expected, *binding)
    return expected_prefix is not None and expected_prefix == _constraint_prefix(
        observed, *binding
    )


def _constraint_prefix(sql: str, count: int, digest: str) -> str | None:
    """Return the prefix after verifying the exact clause count and contents."""
    if not sql.endswith("\n)"):
        return None
    separator = ", \n\t"
    parts = sql[:-2].rsplit(separator, count)
    if len(parts) != count + 1:
        return None
    block = separator.join(sorted(parts[1:]))
    return parts[0] if sha256(block.encode()).hexdigest() == digest else None


def assert_startable(root: Path) -> None:
    """Refuse any pending entry or uncertain path without reading or writing it."""
    try:
        root = root.absolute()
        validate_private_path(root)
        try:
            (root / PENDING_NAME).lstat()
        except FileNotFoundError:
            return
    except (OSError, PrivateStateError):
        raise MaintenanceError() from None
    raise MaintenanceError()


def checked_metadata(path: Path):
    """Refuse nonregular, redirected or aliased records before opening them."""
    observed = path.lstat()
    if (
        not stat.S_ISREG(observed.st_mode)
        or getattr(observed, "st_file_attributes", 0) & 0x400
        or observed.st_nlink != 1
    ):
        raise MaintenanceError()
    return observed


def checked_file(path: Path, handle) -> None:
    """Require the same admitted file at its handle and current name."""
    if not os.path.samestat(checked_metadata(path), os.fstat(handle.fileno())):
        raise MaintenanceError()


@contextmanager
def intent_lock(path: Path):
    """Nonblocking cooperative OS lock; never create or repair a missing intent."""
    checked_metadata(path)
    with path.open("r+b") as handle:
        checked_file(path, handle)
        if os.name == "nt":
            from msvcrt import LK_NBLCK, LK_UNLCK, locking

            locking(handle.fileno(), LK_NBLCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock

            flock(handle.fileno(), LOCK_EX | LOCK_NB)
        try:
            checked_file(path, handle)
            yield handle
        finally:
            handle.seek(0)
            if os.name == "nt":
                locking(handle.fileno(), LK_UNLCK, 1)
            else:
                flock(handle.fileno(), LOCK_UN)


def read_record(path: Path) -> bytes:
    """Read a bounded admitted record; refuse links, aliases and oversized input."""
    checked_metadata(path)
    with path.open("rb") as handle:
        checked_file(path, handle)
        data = handle.read(MAX_RECORD_BYTES + 1)
        checked_file(path, handle)
    if len(data) > MAX_RECORD_BYTES:
        raise MaintenanceError()
    return data


def flush_directory(path: Path) -> None:
    """Persist POSIX directory metadata; Windows uses write-through rename."""
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def publish_record(path: Path, payload: str, *, replace: bool = True) -> None:
    """Flush a new same-directory record before publishing its name."""
    data = payload.encode("utf-8")
    if len(data) > MAX_RECORD_BYTES:
        raise MaintenanceError()
    temporary = path.with_name(str(uuid4()) + ".tmp")
    with temporary.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if os.name == "nt":
        try:
            from pywintypes import error as WindowsError
            from win32file import (
                MOVEFILE_REPLACE_EXISTING,
                MOVEFILE_WRITE_THROUGH,
                MoveFileEx,
            )
        except ImportError:
            raise MaintenanceError() from None
        try:
            flags = MOVEFILE_WRITE_THROUGH
            if replace:
                flags |= MOVEFILE_REPLACE_EXISTING
            MoveFileEx(str(temporary), str(path), flags)
        except WindowsError:
            raise MaintenanceError() from None
    else:
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
            temporary.unlink()
        flush_directory(path.parent)
