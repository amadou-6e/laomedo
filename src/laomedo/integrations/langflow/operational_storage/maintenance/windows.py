"""Windows rename of a held maintenance file without replacing a destination."""

import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import BinaryIO

from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    WINDOWS_FILE_RENAME_INFO_CLASS,
)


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
