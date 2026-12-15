from mmap import ACCESS_READ, mmap
import os
from pathlib import Path
import tempfile
import unittest

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.windows import (
    WindowsFileAccess,
    WindowsFileRename,
)


@unittest.skipUnless(os.name == "nt", "Windows native file custody")
class WindowsFileAccessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "maintenance"
        self.directory.mkdir()
        self.source = self.directory / "fixture.db"
        self.source.write_bytes(b"fixture database")

    def test_share_exclusion_and_single_file_identity_across_rewrite(self):
        identity = self.source.stat()
        with self.source.open("r+b"):
            with self.assertRaises(MaintenanceError):
                with WindowsFileAccess.open(self.source, writable=True):
                    self.fail("Opened a file with a live writer")
        with WindowsFileAccess.open(self.source, writable=True) as source:
            with self.assertRaises(OSError):
                self.source.read_bytes()
            with WindowsFileAccess.readonly_view(source) as reader:
                self.assertFalse(reader.writable())
                self.assertEqual(reader.read(), b"fixture database")
            WindowsFileAccess.truncate(source)
            self.assertEqual(os.fstat(source.fileno()).st_size, 0)
            source.write(b"replacement")
            os.fsync(source.fileno())
        self.assertTrue(os.path.samestat(identity, self.source.stat()))
        self.assertEqual(self.source.read_bytes(), b"replacement")

    def test_readonly_view_of_rename_handle_preserves_file_identity(self):
        destination = self.directory / "installed.db"
        identity = self.source.stat()
        with WindowsFileAccess.open(self.source, allow_rename=True) as source:
            with WindowsFileAccess.readonly_view(source) as reader:
                self.assertEqual(reader.read(), b"fixture database")
            WindowsFileRename.move_without_replacement(source, destination)
        self.assertFalse(self.source.exists())
        self.assertTrue(os.path.samestat(identity, destination.stat()))
        self.assertEqual(destination.read_bytes(), b"fixture database")

    def test_truncate_refuses_a_mapped_file_without_changing_original(self):
        identity = self.source.stat()
        with WindowsFileAccess.open(self.source, writable=True) as source:
            with mmap(source.fileno(), 0, access=ACCESS_READ) as mapped:
                with self.assertRaises(MaintenanceError):
                    WindowsFileAccess.truncate(source)
                self.assertEqual(mapped[:], b"fixture database")
            source.seek(0)
            self.assertEqual(source.read(), b"fixture database")
        self.assertTrue(os.path.samestat(identity, self.source.stat()))

    def test_held_directory_refuses_rename(self):
        destination = self.directory.with_name("moved")
        with WindowsFileAccess.hold_directory(self.directory):
            with self.assertRaises(OSError):
                self.directory.rename(destination)
        self.assertEqual(self.source.read_bytes(), b"fixture database")

    def test_exclusive_create_does_not_replace_an_existing_file(self):
        with self.assertRaises(MaintenanceError):
            with WindowsFileAccess.open(self.source, writable=True, create=True):
                self.fail("Opened an existing file for exclusive creation")
        self.assertEqual(self.source.read_bytes(), b"fixture database")
        guard = self.directory / "guard"
        with WindowsFileAccess.open(guard, writable=True, create=True) as source:
            self.assertEqual(os.fstat(source.fileno()).st_size, 0)
            os.fsync(source.fileno())
        self.assertEqual(guard.read_bytes(), b"")
