"""Shared fixture steps for the replacement and archive runners; functions only."""

from contextlib import ExitStack
from pathlib import Path

from relative_io.errors import NativeStatusError
from relative_io.native import HeldDirectory, NativeApi
from relative_io.settings import STATUS_OBJECT_NAME_NOT_FOUND
from relative_io.utils import format_status


def open_admitted_fixture(
    stack: ExitStack, api: NativeApi, path: Path, names: tuple[str, ...]
) -> tuple[HeldDirectory, ...]:
    """Hold the root, admit it as non-reparse NTFS, then create held children.

    No child is created before the root is admitted. Root and children must
    be distinct non-reparse directories on one volume.
    """
    root = stack.enter_context(HeldDirectory.open_root(api, path))
    root_tag = root.attribute_tag()
    if (
        not root_tag.is_directory
        or root_tag.is_reparse
        or api.filesystem_name(root) != "NTFS"
    ):
        raise ValueError("fixture_root_unadmitted")
    children = tuple(stack.enter_context(root.create_directory(n)) for n in names)
    handles = (root, *children)
    identities = tuple(handle.file_id() for handle in handles)
    if (
        len(set(identities)) != len(handles)
        or len({value.volume for value in identities}) != 1
    ):
        raise ValueError("fixture_directories_unadmitted")
    if any(
        not handle.attribute_tag().is_directory or handle.attribute_tag().is_reparse
        for handle in handles
    ):
        raise ValueError("fixture_directories_unadmitted")
    return children


def step_code(error: Exception) -> str:
    """Safe machine code for an attempted step's failure."""
    if isinstance(error, NativeStatusError):
        return format_status(error.status)
    if isinstance(error, OSError) and getattr(error, "winerror", None) is not None:
        return f"winerror:{error.winerror}"
    sqlite_code = getattr(error, "sqlite_errorcode", None)
    if type(sqlite_code) is int and sqlite_code >= 0:
        return f"sqlite:{sqlite_code}"
    return "error:" + type(error).__name__


def attempt(facts: dict, key: str, call):
    """Run one native step; record its code; return (succeeded, result).

    A returned handle is recorded as "succeeded", never an invented status;
    an integer return is the raw NTSTATUS.
    """
    try:
        result = call()
    except Exception as error:
        facts[key] = step_code(error)
        return False, None
    facts[key] = format_status(result) if isinstance(result, int) else "succeeded"
    return True, result


def create_synthetic(directory: HeldDirectory, name: str, payload: bytes):
    """FILE_CREATE a synthetic file, write it, close; return its identity."""
    with directory.create_file(name) as handle:
        handle.write_all(payload)
        return handle.file_id()


def locate(directory: HeldDirectory, name: str, known: dict) -> str:
    """Safe label of the object at `name`: a known key, other, absent or a code."""
    try:
        with directory.open_attributes(name) as handle:
            observed = handle.file_id()
    except NativeStatusError as error:
        if error.status == STATUS_OBJECT_NAME_NOT_FOUND:
            return "absent"
        return format_status(error.status)
    return next((k for k, v in known.items() if v == observed), "other")
