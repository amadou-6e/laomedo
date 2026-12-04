"""Supporting: x64 structure sizes/offsets against SDK/WDK layouts; no DLL."""

import ctypes
import unittest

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


@unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "x64 layouts only")
class ReplacingRenameLayoutTest(unittest.TestCase):
    def test_ex_layout_matches_class_10_offsets(self):
        self.assertEqual(ctypes.sizeof(FileRenameInformationEx), 24)
        self.assertEqual(FileRenameInformationEx.flags.offset, 0)
        self.assertEqual(FileRenameInformationEx.flags.size, 4)
        self.assertEqual(FileRenameInformationEx.root_directory.offset, 8)
        self.assertEqual(FileRenameInformationEx.file_name_length.offset, 16)
        self.assertEqual(FileRenameInformationEx.file_name.offset, 20)

    def test_ex_buffer_carries_exact_flags_root_and_name(self):
        name = "fixture-occupied.txt"
        encoded = name.encode("utf-16-le")
        raw = FileRenameInformationEx.build(0x1234, name, 0x3).raw
        self.assertEqual(int.from_bytes(raw[0:4], "little"), 0x3)
        self.assertEqual(raw[4:8], b"\x00" * 4)
        self.assertEqual(int.from_bytes(raw[8:16], "little"), 0x1234)
        self.assertEqual(int.from_bytes(raw[16:20], "little"), len(encoded))
        self.assertEqual(raw[20:], encoded)

    def test_original_rename_buffer_still_never_replaces(self):
        raw = FileRenameInformation.build(0x1234, "fixture-moved.txt").raw
        self.assertEqual(raw[0:8], b"\x00" * 8)


@unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "x64 layouts only")
class LayoutTest(unittest.TestCase):
    def test_sizes(self):
        expected = {
            UnicodeString: 16,
            ObjectAttributes: 48,
            IoStatusBlock: 16,
            FileIdInfo: 24,
            FileAttributeTagInfo: 8,
            FileStandardInfo: 24,
            FileRenameInformation: 24,
        }
        for structure, size in expected.items():
            with self.subTest(structure=structure.__name__):
                self.assertEqual(ctypes.sizeof(structure), size)

    def test_offsets(self):
        expected = (
            (UnicodeString.buffer, 8),
            (ObjectAttributes.root_directory, 8),
            (ObjectAttributes.object_name, 16),
            (ObjectAttributes.attributes, 24),
            (ObjectAttributes.security_quality_of_service, 40),
            (IoStatusBlock.information, 8),
            (FileIdInfo.file_id, 8),
            (FileAttributeTagInfo.reparse_tag, 4),
            (FileStandardInfo.number_of_links, 16),
            (FileStandardInfo.delete_pending, 20),
            (FileStandardInfo.directory, 21),
            (FileRenameInformation.root_directory, 8),
            (FileRenameInformation.file_name_length, 16),
            (FileRenameInformation.file_name, 20),
        )
        for field, offset in expected:
            with self.subTest(field=field):
                self.assertEqual(field.offset, offset)

    def test_rename_buffer_never_replaces_and_names_relative_component(self):
        name = "fixture-moved.txt"
        encoded = name.encode("utf-16-le")
        buffer = FileRenameInformation.build(0x1234, name)
        raw = buffer.raw
        self.assertEqual(len(raw), 20 + len(encoded))
        self.assertEqual(raw[0:8], b"\x00" * 8)
        self.assertEqual(int.from_bytes(raw[8:16], "little"), 0x1234)
        self.assertEqual(int.from_bytes(raw[16:20], "little"), len(encoded))
        self.assertEqual(raw[20:], encoded)

    def test_short_rename_buffer_keeps_structure_size(self):
        self.assertEqual(len(FileRenameInformation.build(1, "a").raw), 24)


if __name__ == "__main__":
    unittest.main()
