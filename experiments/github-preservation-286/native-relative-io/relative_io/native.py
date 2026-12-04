"""Owned Windows handles and handle-relative fixture IO; DLLs load on demand only."""

import ctypes
import os
from pathlib import Path

from relative_io.abi import (
    FileAttributeTagInfo,
    FileIdInfo,
    FileRenameInformation,
    FileRenameInformationEx,
    FileStandardInfo,
    IoStatusBlock,
    ObjectAttributes,
    UnicodeString,
)
from relative_io.errors import NativeStatusError, UnsupportedRuntime
from relative_io.models import AttributeFacts, FileId, StandardFacts
from relative_io.settings import (
    DELETE,
    FILE_ADD_SUBDIRECTORY,
    FILE_ATTRIBUTE_NORMAL,
    FILE_ATTRIBUTE_TAG_INFO_CLASS,
    FILE_CREATE,
    FILE_DIRECTORY_FILE,
    FILE_FLAG_BACKUP_SEMANTICS,
    FILE_FLAG_OPEN_REPARSE_POINT,
    FILE_ID_INFO_CLASS,
    FILE_NON_DIRECTORY_FILE,
    FILE_OPEN,
    FILE_OPEN_REPARSE_POINT,
    FILE_READ_ATTRIBUTES,
    FILE_READ_DATA,
    FILE_RENAME_INFORMATION_CLASS,
    FILE_RENAME_INFORMATION_EX_CLASS,
    FILE_RENAME_POSIX_SEMANTICS,
    FILE_RENAME_REPLACE_IF_EXISTS,
    FILE_SHARE_DELETE,
    FILE_SHARE_READ,
    FILE_SHARE_WRITE,
    FILE_STANDARD_INFO_CLASS,
    FILE_SYNCHRONOUS_IO_NONALERT,
    FILE_TRAVERSE,
    FILE_WRITE_DATA,
    FILE_BEGIN,
    GENERIC_READ,
    GENERIC_WRITE,
    MAX_FIXTURE_BYTES,
    OBJ_CASE_INSENSITIVE,
    OPEN_EXISTING,
    SYNCHRONIZE,
)
from relative_io.utils import admit_component, nt_status, nt_success


class NativeApi:
    """Bind exact kernel32/ntdll prototypes; construction is the first native IO."""

    INVALID_HANDLE = ctypes.c_void_p(-1).value
    HELD_DIRECTORY_ACCESS = (
        FILE_READ_DATA | FILE_WRITE_DATA | FILE_TRAVERSE | FILE_READ_ATTRIBUTES
    ) | SYNCHRONIZE
    # Deny DELETE sharing only; see README U3 for why WRITE sharing remains.
    HELD_DIRECTORY_SHARE = FILE_SHARE_READ | FILE_SHARE_WRITE
    ALL_SHARE = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE

    def __init__(self) -> None:
        """Refuse non-64-bit-Windows before loading any DLL."""
        if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise UnsupportedRuntime()
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        k, n = self.kernel32, self.ntdll
        dword, handle = ctypes.c_ulong, ctypes.c_void_p
        k.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            dword,
            dword,
            ctypes.c_void_p,
            dword,
            dword,
            handle,
        ]
        k.CreateFileW.restype = handle
        k.CloseHandle.argtypes = [handle]
        k.CloseHandle.restype = ctypes.c_int
        k.GetFileInformationByHandleEx.argtypes = [
            handle,
            ctypes.c_int,
            ctypes.c_void_p,
            dword,
        ]
        k.GetFileInformationByHandleEx.restype = ctypes.c_int
        k.ReadFile.argtypes = [
            handle,
            ctypes.c_void_p,
            dword,
            ctypes.POINTER(dword),
            ctypes.c_void_p,
        ]
        k.ReadFile.restype = ctypes.c_int
        k.WriteFile.argtypes = [
            handle,
            ctypes.c_void_p,
            dword,
            ctypes.POINTER(dword),
            ctypes.c_void_p,
        ]
        k.WriteFile.restype = ctypes.c_int
        k.GetVolumeInformationByHandleW.argtypes = [
            handle,
            ctypes.c_wchar_p,
            dword,
            ctypes.POINTER(dword),
            ctypes.POINTER(dword),
            ctypes.POINTER(dword),
            ctypes.c_wchar_p,
            dword,
        ]
        k.GetVolumeInformationByHandleW.restype = ctypes.c_int
        # inplace-copy-v1: signed 64-bit distance, 64-bit output pointer.
        k.SetFilePointerEx.argtypes = [
            handle,
            ctypes.c_longlong,
            ctypes.POINTER(ctypes.c_longlong),
            dword,
        ]
        k.SetFilePointerEx.restype = ctypes.c_int
        k.SetEndOfFile.argtypes = [handle]
        k.SetEndOfFile.restype = ctypes.c_int
        k.FlushFileBuffers.argtypes = [handle]
        k.FlushFileBuffers.restype = ctypes.c_int
        n.NtCreateFile.argtypes = [
            ctypes.POINTER(handle),
            dword,
            ctypes.POINTER(ObjectAttributes),
            ctypes.POINTER(IoStatusBlock),
            ctypes.c_void_p,
            dword,
            dword,
            dword,
            dword,
            ctypes.c_void_p,
            dword,
        ]
        n.NtCreateFile.restype = ctypes.c_long
        n.NtSetInformationFile.argtypes = [
            handle,
            ctypes.POINTER(IoStatusBlock),
            ctypes.c_void_p,
            dword,
            ctypes.c_int,
        ]
        n.NtSetInformationFile.restype = ctypes.c_long

    def last_error(self) -> OSError:
        """Win32 failure carrying only its winerror machine code."""
        return ctypes.WinError(ctypes.get_last_error())

    def open_path(self, path: Path, access: int, share: int, flags: int) -> int:
        """Ordinary CreateFileW(OPEN_EXISTING) for the fixture root and comparisons."""
        value = self.kernel32.CreateFileW(
            str(path), access, share, None, OPEN_EXISTING, flags, None
        )
        if value is None or value == self.INVALID_HANDLE:
            raise self.last_error()
        return value

    def open_ordinary_attributes(self, path: Path) -> "OwnedHandle":
        """Attributes-only ordinary open of a composed fixture file path."""
        return OwnedHandle(
            self,
            self.open_path(
                path,
                FILE_READ_ATTRIBUTES,
                self.ALL_SHARE,
                FILE_FLAG_OPEN_REPARSE_POINT,
            ),
        )

    def open_ordinary_reader(self, path: Path) -> "OwnedHandle":
        """Ordinary data-read open used only as the exclusion control."""
        return OwnedHandle(
            self,
            self.open_path(
                path,
                GENERIC_READ,
                self.ALL_SHARE,
                FILE_FLAG_OPEN_REPARSE_POINT,
            ),
        )

    def open_ordinary_writer(self, path: Path) -> "OwnedHandle":
        """Ordinary GENERIC_WRITE open, all sharing; control/holder only, never written."""
        return OwnedHandle(
            self,
            self.open_path(
                path,
                GENERIC_WRITE,
                self.ALL_SHARE,
                FILE_FLAG_OPEN_REPARSE_POINT,
            ),
        )

    def filesystem_name(self, handle: "OwnedHandle") -> str:
        """File system name of the volume holding `handle`."""
        name = ctypes.create_unicode_buffer(64)
        if not self.kernel32.GetVolumeInformationByHandleW(
            handle.value, None, 0, None, None, None, name, len(name)
        ):
            raise self.last_error()
        return name.value


class OwnedHandle:
    """Exactly one native handle; closed once, never duplicated or leaked."""

    def __init__(self, api: NativeApi, value: int) -> None:
        """Take ownership of an already opened handle value."""
        self.api = api
        self.value = value
        self.closed = False

    def __enter__(self) -> "OwnedHandle":
        """Context-managed lifetime."""
        return self

    def __exit__(self, *_) -> None:
        """Close on exit."""
        self.close()

    def close(self) -> None:
        """Close once; a failed close is reported, not ignored."""
        if self.closed:
            return
        self.closed = True
        if not self.api.kernel32.CloseHandle(self.value):
            raise self.api.last_error()

    def _query(self, information_class: int, structure):
        """GetFileInformationByHandleEx into a fresh structure."""
        if self.closed:
            raise ValueError("handle_closed")
        info = structure()
        if not self.api.kernel32.GetFileInformationByHandleEx(
            self.value, information_class, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise self.api.last_error()
        return info

    def file_id(self) -> FileId:
        """Full 128-bit FileIdInfo identity."""
        info = self._query(FILE_ID_INFO_CLASS, FileIdInfo)
        return FileId(info.volume_serial_number, bytes(info.file_id))

    def attribute_tag(self) -> AttributeFacts:
        """Attributes and reparse tag of the opened object itself."""
        info = self._query(FILE_ATTRIBUTE_TAG_INFO_CLASS, FileAttributeTagInfo)
        return AttributeFacts(info.file_attributes, info.reparse_tag)

    def standard(self) -> StandardFacts:
        """Link count, directory flag and 64-bit end-of-file."""
        info = self._query(FILE_STANDARD_INFO_CLASS, FileStandardInfo)
        return StandardFacts(
            info.number_of_links, bool(info.directory), info.end_of_file
        )

    def _seek(self, offset: int) -> None:
        """SetFilePointerEx(FILE_BEGIN) on this synchronous handle."""
        if self.closed:
            raise ValueError("handle_closed")
        position = ctypes.c_longlong()
        if not self.api.kernel32.SetFilePointerEx(
            self.value, offset, ctypes.byref(position), FILE_BEGIN
        ):
            raise self.api.last_error()
        if position.value != offset:
            raise ValueError("fixture_seek_mismatch")

    def rewind(self) -> None:
        """Move this handle's file pointer to offset 0."""
        self._seek(0)

    def set_length(self, length: int) -> None:
        """Set exact end-of-file through this handle; length validated first."""
        if self.closed:
            raise ValueError("handle_closed")
        if type(length) is not int or not 0 <= length <= MAX_FIXTURE_BYTES:
            raise ValueError("fixture_length_refused")
        self._seek(length)
        if not self.api.kernel32.SetEndOfFile(self.value):
            raise self.api.last_error()

    def flush(self) -> None:
        """FlushFileBuffers through this handle; an observation, not durability."""
        if self.closed:
            raise ValueError("handle_closed")
        if not self.api.kernel32.FlushFileBuffers(self.value):
            raise self.api.last_error()

    def read_all(self) -> bytes:
        """Read a bounded synthetic fixture from the current position."""
        if self.closed:
            raise ValueError("handle_closed")
        chunks, total = [], 0
        while True:
            buffer = ctypes.create_string_buffer(1024)
            read = ctypes.c_ulong()
            if not self.api.kernel32.ReadFile(
                self.value, buffer, len(buffer), ctypes.byref(read), None
            ):
                raise self.api.last_error()
            if not read.value:
                return b"".join(chunks)
            total += read.value
            if total > MAX_FIXTURE_BYTES:
                raise ValueError("fixture_size_limit")
            chunks.append(buffer.raw[: read.value])

    def write_all(self, data: bytes) -> None:
        """Write a bounded synthetic payload completely."""
        if self.closed:
            raise ValueError("handle_closed")
        if len(data) > MAX_FIXTURE_BYTES:
            raise ValueError("fixture_size_limit")
        written = ctypes.c_ulong()
        if not self.api.kernel32.WriteFile(
            self.value, data, len(data), ctypes.byref(written), None
        ):
            raise self.api.last_error()
        if written.value != len(data):
            raise ValueError("fixture_write_incomplete")

    def move_without_replace(self, directory: "HeldDirectory", name: str) -> int:
        """Rename this handle's file to `name` under the held directory.

        FileRenameInformation with ReplaceIfExists FALSE: an existing target
        fails (expected STATUS_OBJECT_NAME_COLLISION). No fallback, no retry.
        The handle must hold DELETE access.
        """
        if self.closed or directory.closed:
            raise ValueError("handle_closed")
        buffer = FileRenameInformation.build(directory.value, admit_component(name))
        status = IoStatusBlock()
        result = self.api.ntdll.NtSetInformationFile(
            self.value,
            ctypes.byref(status),
            buffer,
            len(buffer),
            FILE_RENAME_INFORMATION_CLASS,
        )
        if not nt_success(result):
            raise NativeStatusError(nt_status(result))
        return nt_status(result)

    def replace_by_name(self, directory: "HeldDirectory", name: str) -> int:
        """replace-target-v1 only: POSIX replacing rename onto `name`.

        FileRenameInformationEx with REPLACE_IF_EXISTS | POSIX_SEMANTICS. It
        replaces whatever object holds the name at that instant; no expected
        target identity is checked by the native call. No fallback, no retry.
        """
        if self.closed or directory.closed:
            raise ValueError("handle_closed")
        buffer = FileRenameInformationEx.build(
            directory.value,
            admit_component(name),
            FILE_RENAME_REPLACE_IF_EXISTS | FILE_RENAME_POSIX_SEMANTICS,
        )
        status = IoStatusBlock()
        result = self.api.ntdll.NtSetInformationFile(
            self.value,
            ctypes.byref(status),
            buffer,
            len(buffer),
            FILE_RENAME_INFORMATION_EX_CLASS,
        )
        if not nt_success(result):
            raise NativeStatusError(nt_status(result))
        return nt_status(result)


class HeldDirectory(OwnedHandle):
    """A held directory whose children are opened only relative to its handle."""

    @classmethod
    def open_root(cls, api: NativeApi, path: Path) -> "HeldDirectory":
        """Open the runner-created fixture root without following a reparse point."""
        return cls(
            api,
            api.open_path(
                path,
                NativeApi.HELD_DIRECTORY_ACCESS | FILE_ADD_SUBDIRECTORY,
                NativeApi.HELD_DIRECTORY_SHARE,
                FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
            ),
        )

    def _child(
        self, name: str, access: int, share: int, disposition: int, options: int
    ) -> int:
        """NtCreateFile of one admitted component relative to this handle."""
        if self.closed:
            raise ValueError("handle_closed")
        encoded = admit_component(name).encode("utf-16-le")
        text = ctypes.create_unicode_buffer(name)
        unicode_name = UnicodeString(
            len(encoded), len(encoded) + 2, ctypes.cast(text, ctypes.c_void_p)
        )
        attributes = ObjectAttributes(
            ctypes.sizeof(ObjectAttributes),
            self.value,
            ctypes.pointer(unicode_name),
            OBJ_CASE_INSENSITIVE,
            None,
            None,
        )
        handle = ctypes.c_void_p()
        status = IoStatusBlock()
        result = self.api.ntdll.NtCreateFile(
            ctypes.byref(handle),
            access | SYNCHRONIZE,
            ctypes.byref(attributes),
            ctypes.byref(status),
            None,
            FILE_ATTRIBUTE_NORMAL,
            share,
            disposition,
            options | FILE_SYNCHRONOUS_IO_NONALERT | FILE_OPEN_REPARSE_POINT,
            None,
            0,
        )
        if not nt_success(result):
            raise NativeStatusError(nt_status(result))
        if not handle.value:
            raise NativeStatusError(nt_status(result))
        return handle.value

    def create_directory(self, name: str) -> "HeldDirectory":
        """FILE_CREATE a new child directory and hold it (deny DELETE sharing)."""
        return HeldDirectory(
            self.api,
            self._child(
                name,
                NativeApi.HELD_DIRECTORY_ACCESS,
                NativeApi.HELD_DIRECTORY_SHARE,
                FILE_CREATE,
                FILE_DIRECTORY_FILE,
            ),
        )

    def create_file(self, name: str) -> OwnedHandle:
        """FILE_CREATE a new exclusive child file for writing its payload."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                FILE_WRITE_DATA | FILE_READ_ATTRIBUTES,
                0,
                FILE_CREATE,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_exclusive(self, name: str) -> OwnedHandle:
        """Open an existing child file with DELETE and no sharing."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                DELETE | FILE_READ_DATA | FILE_READ_ATTRIBUTES,
                0,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_read_write_exclusive(self, name: str) -> OwnedHandle:
        """Existing child: GENERIC_READ | GENERIC_WRITE, share 0, no DELETE."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                GENERIC_READ | GENERIC_WRITE,
                0,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_attributes(self, name: str) -> OwnedHandle:
        """Attributes-only relative open of an existing child file."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                FILE_READ_ATTRIBUTES,
                NativeApi.ALL_SHARE,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_holder(self, name: str, allow_delete: bool) -> OwnedHandle:
        """Hold an existing child for reading, with or without DELETE sharing."""
        share = FILE_SHARE_READ | FILE_SHARE_WRITE
        if allow_delete:
            share |= FILE_SHARE_DELETE
        return OwnedHandle(
            self.api,
            self._child(
                name,
                FILE_READ_DATA | FILE_READ_ATTRIBUTES,
                share,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_delete_only(self, name: str) -> OwnedHandle:
        """Independent DELETE + attributes open of an existing child, share all."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                DELETE | FILE_READ_ATTRIBUTES,
                NativeApi.ALL_SHARE,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )

    def open_reader(self, name: str) -> OwnedHandle:
        """Shared data-read relative open of an existing child file."""
        return OwnedHandle(
            self.api,
            self._child(
                name,
                FILE_READ_DATA | FILE_READ_ATTRIBUTES,
                NativeApi.ALL_SHARE,
                FILE_OPEN,
                FILE_NON_DIRECTORY_FILE,
            ),
        )
