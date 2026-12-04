"""Exact x64 SDK/WDK structure layouts; defining them performs no IO."""

import ctypes


class UnicodeString(ctypes.Structure):
    """UNICODE_STRING (ntdef.h): byte lengths, buffer not required NUL-terminated."""

    _fields_ = [
        ("length", ctypes.c_ushort),
        ("maximum_length", ctypes.c_ushort),
        ("buffer", ctypes.c_void_p),
    ]


class ObjectAttributes(ctypes.Structure):
    """OBJECT_ATTRIBUTES (ntdef.h); RootDirectory makes ObjectName relative."""

    _fields_ = [
        ("length", ctypes.c_ulong),
        ("root_directory", ctypes.c_void_p),
        ("object_name", ctypes.POINTER(UnicodeString)),
        ("attributes", ctypes.c_ulong),
        ("security_descriptor", ctypes.c_void_p),
        ("security_quality_of_service", ctypes.c_void_p),
    ]


class IoStatusBlock(ctypes.Structure):
    """IO_STATUS_BLOCK (wdm.h); the Status/Pointer union is pointer-sized."""

    _fields_ = [
        ("status_or_pointer", ctypes.c_void_p),
        ("information", ctypes.c_size_t),
    ]


class FileIdInfo(ctypes.Structure):
    """FILE_ID_INFO (winbase.h): volume serial and full 128-bit FILE_ID_128."""

    _fields_ = [
        ("volume_serial_number", ctypes.c_ulonglong),
        ("file_id", ctypes.c_ubyte * 16),
    ]


class FileAttributeTagInfo(ctypes.Structure):
    """FILE_ATTRIBUTE_TAG_INFO (winbase.h)."""

    _fields_ = [
        ("file_attributes", ctypes.c_ulong),
        ("reparse_tag", ctypes.c_ulong),
    ]


class FileStandardInfo(ctypes.Structure):
    """FILE_STANDARD_INFO (winbase.h)."""

    _fields_ = [
        ("allocation_size", ctypes.c_longlong),
        ("end_of_file", ctypes.c_longlong),
        ("number_of_links", ctypes.c_ulong),
        ("delete_pending", ctypes.c_ubyte),
        ("directory", ctypes.c_ubyte),
    ]


class FileRenameInformation(ctypes.Structure):
    """FILE_RENAME_INFORMATION (ntifs.h) for class 10, not the Ex variant.

    The leading BOOLEAN ReplaceIfExists shares storage with the Ex ULONG Flags;
    this protocol always writes zero, so the move never replaces.
    """

    _fields_ = [
        ("replace_if_exists", ctypes.c_ubyte),
        ("root_directory", ctypes.c_void_p),
        ("file_name_length", ctypes.c_ulong),
        ("file_name", ctypes.c_wchar * 1),
    ]

    @classmethod
    def build(cls, root_directory: int, name: str):
        """Variable-length non-replacing buffer naming `name` under the root."""
        encoded = name.encode("utf-16-le")
        size = max(ctypes.sizeof(cls), cls.file_name.offset + len(encoded))
        buffer = ctypes.create_string_buffer(size)
        header = cls.from_buffer(buffer)
        header.replace_if_exists = 0
        header.root_directory = root_directory
        header.file_name_length = len(encoded)
        ctypes.memmove(
            ctypes.addressof(buffer) + cls.file_name.offset, encoded, len(encoded)
        )
        return buffer


class FileRenameInformationEx(ctypes.Structure):
    """FILE_RENAME_INFORMATION for class 65 (FileRenameInformationEx), ntifs.h.

    Same layout as class 10 but the leading member is the ULONG Flags. Used
    only by replace-target-v1; build() requires flags explicitly.
    """

    _fields_ = [
        ("flags", ctypes.c_ulong),
        ("root_directory", ctypes.c_void_p),
        ("file_name_length", ctypes.c_ulong),
        ("file_name", ctypes.c_wchar * 1),
    ]

    @classmethod
    def build(cls, root_directory: int, name: str, flags: int):
        """Variable-length buffer naming `name` under the root with exact flags."""
        encoded = name.encode("utf-16-le")
        size = max(ctypes.sizeof(cls), cls.file_name.offset + len(encoded))
        buffer = ctypes.create_string_buffer(size)
        header = cls.from_buffer(buffer)
        header.flags = flags
        header.root_directory = root_directory
        header.file_name_length = len(encoded)
        ctypes.memmove(
            ctypes.addressof(buffer) + cls.file_name.offset, encoded, len(encoded)
        )
        return buffer
