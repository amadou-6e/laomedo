"""Synthetic mapped-file protocol checks; no native imports or process inspection."""

import unittest
import sys
from unittest import mock

from catalog.errors import CatalogFailure
from catalog.models import FileDigest
from catalog.runtime import RuntimeMappings
from catalog.records import BaseCacheRecord
from catalog.settings import BOOT_CODE


class TestRuntimeMappings(unittest.TestCase):
    """File-origin observations are bounded and checked against independent hashes."""

    def test_module_bootstrap_consumes_only_module_argument(self):
        with (
            mock.patch.object(sys, "argv", ["-c", "catalog.variants", "baseline"]),
            mock.patch.object(sys, "path", list(sys.path)),
            mock.patch("runpy.run_module") as run,
        ):
            exec(BOOT_CODE, {})
            run.assert_called_once_with(
                "catalog.variants", run_name="__main__", alter_sys=True
            )
            self.assertEqual(sys.argv, ["-c", "baseline"])

    def test_base_cache_name_recognition_is_narrow(self):
        prefix = BaseCacheRecord.SITE
        self.assertEqual(
            BaseCacheRecord.source(prefix + "pip/__pycache__/__init__.cpython-312.pyc"),
            prefix + "pip/__init__.py",
        )
        for path in (
            prefix + "other/__pycache__/__init__.cpython-312.pyc",
            prefix + "pip/a.py",
            prefix + "pip/../other/__pycache__/a.cpython-312.pyc",
        ):
            with self.subTest(path=path):
                self.assertIsNone(BaseCacheRecord.source(path))

    def test_only_unique_paths_leave_mapping_parser(self):
        text = (
            "1000-2000 r-xp 0 00:01 1 /usr/local/bin/python3.12\n"
            "2000-3000 r--p 0 00:01 1 /usr/local/bin/python3.12\n"
            "3000-4000 r-xp 0 00:00 0 [vdso]\n"
        )
        with mock.patch(
            "catalog.runtime.os.path.realpath", side_effect=lambda path: path
        ):
            self.assertEqual(
                RuntimeMappings.paths(text), ("/usr/local/bin/python3.12",)
            )
            for bad in (
                text.rstrip(),
                text.replace("python3.12", "python3.12 (deleted)"),
                text.replace("/usr/local/bin/python3.12", "/tmp/a\tb"),
            ):
                with self.subTest(bad=bad), self.assertRaises(CatalogFailure):
                    RuntimeMappings.paths(bad)

    def test_mapping_count_and_size_bounds(self):
        with mock.patch(
            "catalog.runtime.os.path.realpath", side_effect=lambda path: path
        ):
            with mock.patch.object(RuntimeMappings, "MAX_FILES", 1):
                with self.assertRaises(CatalogFailure):
                    RuntimeMappings.paths("0-1 r-xp 0 0:0 1 /a\n1-2 r-xp 0 0:0 2 /b\n")
            with mock.patch.object(RuntimeMappings, "MAX_MAP_BYTES", 4):
                with self.assertRaises(CatalogFailure):
                    RuntimeMappings.paths("0-1 r-xp 0 0:0 1 /a\n")

    def test_unbound_or_changed_file_refuses(self):
        observed = (FileDigest(path="usr/lib/library.so", sha256="a" * 64),)
        RuntimeMappings.verify(observed, {"usr/lib/library.so": "a" * 64})
        for expected in ({}, {"usr/lib/library.so": "b" * 64}):
            with self.subTest(expected=expected), self.assertRaises(CatalogFailure):
                RuntimeMappings.verify(observed, expected)
        with self.assertRaises(CatalogFailure):
            RuntimeMappings.verify((), {})

    def test_duplicate_control_keys_refuse(self):
        with self.assertRaises(ValueError):
            RuntimeMappings.unique_pairs([("path", "a"), ("path", "b")])
