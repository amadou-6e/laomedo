"""Native file custody for stopped Windows maintenance."""

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import os
from pathlib import Path
from typing import BinaryIO, Iterator

from laomedo.host.private_state.utils import validate_private_path
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    WINDOWS_FILE_RENAME_INFO_CLASS,
    WINDOWS_OPEN_REPARSE_POINT,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    checked_file,
    checked_metadata,
)


class WindowsFileAccess:
    """Use explicit native file sharing and expose only owned Python handles."""

    @classmethod
    @contextmanager
    def open(
        cls,
        path: Path,
        *,
        writable: bool = False,
        allow_readers: bool = False,
        allow_rename: bool = False,
        create: bool = False,
    ) -> Iterator[BinaryIO]:
        import pywintypes
        import win32con
        import win32file

        validate_private_path(path.parent)
        access = win32con.GENERIC_READ
        if writable:
            access |= win32con.GENERIC_WRITE
        if allow_rename:
            access |= win32con.DELETE
        try:
            if not create:
                checked_metadata(path)
            native = win32file.CreateFile(
                str(path),
                access,
                win32con.FILE_SHARE_READ if allow_readers else 0,
                None,
                win32con.CREATE_NEW if create else win32con.OPEN_EXISTING,
                WINDOWS_OPEN_REPARSE_POINT,
                None,
            )
        except (FileNotFoundError, pywintypes.error):
            raise MaintenanceError() from None
        with cls._stream(native, writable=writable) as stream:
            checked_file(path, stream)
            yield stream

    @classmethod
    @contextmanager
    def readonly_view(cls, stream: BinaryIO) -> Iterator[BinaryIO]:
        """Duplicate a held object with read access, without reopening its name."""
        import msvcrt
        from ntsecuritycon import FILE_READ_ATTRIBUTES, FILE_READ_DATA, SYNCHRONIZE
        import pywintypes
        import win32api

        process = win32api.GetCurrentProcess()
        try:
            native = win32api.DuplicateHandle(
                process,
                msvcrt.get_osfhandle(stream.fileno()),
                process,
                FILE_READ_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
                False,
                0,
            )
        except pywintypes.error:
            raise MaintenanceError() from None
        with cls._stream(native, writable=False) as copy:
            yield copy

    @staticmethod
    @contextmanager
    def hold_directory(path: Path) -> Iterator[None]:
        """Prevent a validated local directory from being renamed while in use."""
        import pywintypes
        import win32con
        import win32file

        validate_private_path(path)
        before = path.lstat()
        try:
            native = win32file.CreateFile(
                str(path),
                win32con.GENERIC_READ,
                win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                None,
                win32con.OPEN_EXISTING,
                WINDOWS_OPEN_REPARSE_POINT | win32con.FILE_FLAG_BACKUP_SEMANTICS,
                None,
            )
            try:
                attributes, _, _, _, _, _, _, _, index_high, index_low = (
                    win32file.GetFileInformationByHandle(native)
                )
                if (
                    not attributes & win32con.FILE_ATTRIBUTE_DIRECTORY
                    or attributes & win32con.FILE_ATTRIBUTE_REPARSE_POINT
                    or (index_high << 32 | index_low) != before.st_ino
                    or not os.path.samestat(before, path.lstat())
                ):
                    raise MaintenanceError()
                yield
            finally:
                native.Close()
        except pywintypes.error:
            raise MaintenanceError() from None

    @staticmethod
    def truncate(stream: BinaryIO) -> None:
        """Make truncation the first identity-file effect on the held handle."""
        import msvcrt
        import pywintypes
        import win32file

        stream.seek(0)
        try:
            if not win32file.SetEndOfFile(msvcrt.get_osfhandle(stream.fileno())):
                raise MaintenanceError()
        except pywintypes.error:
            raise MaintenanceError() from None

    @staticmethod
    @contextmanager
    def _stream(native, *, writable: bool) -> Iterator[BinaryIO]:
        import msvcrt

        flags = os.O_BINARY | (os.O_RDWR if writable else os.O_RDONLY)
        try:
            descriptor = msvcrt.open_osfhandle(int(native), flags)
        except BaseException:
            native.Close()
            raise
        native.Detach()
        try:
            stream = os.fdopen(descriptor, "r+b" if writable else "rb", buffering=0)
        except BaseException:
            os.close(descriptor)
            raise
        with stream:
            yield stream


class WindowsFileRename(ctypes.Structure):
    """The Win32 FILE_RENAME_INFO prefix and its variable-length filename."""

    _fields_ = (
        ("flags", wintypes.DWORD),
        ("root_directory", wintypes.HANDLE),
        ("name_length", wintypes.DWORD),
        ("name", wintypes.WCHAR * 1),
    )

    @classmethod
    def move_without_replacement(cls, source: BinaryIO, destination: Path) -> None:
        """Move the held object, requesting no replacement and no cross-volume copy."""
        import msvcrt

        name = str(destination).encode("utf-16-le") + b"\x00\x00"
        buffer = ctypes.create_string_buffer(
            max(ctypes.sizeof(cls), cls.name.offset + len(name))
        )
        info = cls.from_buffer(buffer)
        info.name_length = len(name) - 2
        ctypes.memmove(ctypes.addressof(buffer) + cls.name.offset, name, len(name))
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        rename = kernel.SetFileInformationByHandle
        rename.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        rename.restype = wintypes.BOOL
        if not rename(
            msvcrt.get_osfhandle(source.fileno()),
            WINDOWS_FILE_RENAME_INFO_CLASS,
            buffer,
            ctypes.sizeof(buffer),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
