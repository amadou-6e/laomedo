"""BaseView tests: synthetic in-memory stdlib tars only; no real image or path.

Archives are built with `Synthetic.tar` from the manifest tests. Content is
constructed bytes, not base image data.
"""

import hashlib
import tarfile
import traceback
import unittest
from unittest import mock

from pydantic import ValidationError

from catalog.errors import CatalogFailure
from catalog.manifest import BaseView
from catalog.models import RuntimeEntry
from tests.test_manifest import Synthetic


class BaseArchive:
    """Class-owned builders of link entries for synthetic base archives."""

    @staticmethod
    def link(name: str, target: str, kind=tarfile.SYMTYPE) -> tuple:
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = target
        return (name, info)

    @staticmethod
    def special(name: str, kind) -> tuple:
        info = tarfile.TarInfo(name)
        info.type = kind
        return (name, info)

    @classmethod
    def minimal(cls) -> list:
        """A small valid tree: directories, a file, a symlink and a hardlink."""
        return [
            ("usr", None),
            ("usr/local", None),
            ("usr/local/bin", None),
            ("usr/local/bin/python3.12", b"interpreter"),
            cls.link("usr/local/bin/python3", "python3.12"),
            cls.link("usr/local/bin/python", "/usr/local/bin/python3"),
            cls.link("usr/local/bin/hard", "usr/local/bin/python3.12", tarfile.LNKTYPE),
        ]


class BaseViewAssertions(unittest.TestCase):
    """Shared fixed-code refusal assertion."""

    def assert_code(self, code, data):
        with self.assertRaises(CatalogFailure) as caught:
            BaseView(data)
        self.assertEqual(caught.exception.code, code)


class TestBaseView(BaseViewAssertions):
    """Positive reads and model closure."""

    def test_minimal_tree_entries_sorted_and_hashed(self):
        entries = BaseView(Synthetic.tar(BaseArchive.minimal())).entries
        sha = hashlib.sha256(b"interpreter").hexdigest()
        self.assertEqual(
            entries,
            (
                RuntimeEntry(
                    path="usr/local/bin/hard",
                    kind="hardlink",
                    sha256=sha,
                    link_target="usr/local/bin/python3.12",
                ),
                RuntimeEntry(
                    path="usr/local/bin/python",
                    kind="symlink",
                    sha256=None,
                    link_target="/usr/local/bin/python3",
                ),
                RuntimeEntry(
                    path="usr/local/bin/python3",
                    kind="symlink",
                    sha256=None,
                    link_target="python3.12",
                ),
                RuntimeEntry(
                    path="usr/local/bin/python3.12",
                    kind="regular",
                    sha256=sha,
                    link_target=None,
                ),
            ),
        )

    def test_hardlink_before_target_and_padding_and_prefix_accepted(self):
        long_dir = "usr/" + "d" * 90
        data = Synthetic.tar(
            [
                BaseArchive.link("a", "b", tarfile.LNKTYPE),
                ("b", b"x"),
                (long_dir, None),
                (long_dir + "/" + "f" * 90, b"y"),
            ]
        )
        for archive in (data, data + bytes(1024)):
            entries = BaseView(archive).entries
            self.assertEqual([e.path for e in entries], sorted(e.path for e in entries))
            self.assertEqual(entries[0].sha256, hashlib.sha256(b"x").hexdigest())

    def test_symlink_targets_are_data_not_followed(self):
        for target in ("../../etc/passwd", "/proc/self", "missing", "a b"):
            with self.subTest(target=target):
                entries = BaseView(
                    Synthetic.tar([("f", b"1"), BaseArchive.link("l", target)])
                ).entries
                self.assertEqual(entries[1].link_target, target)

    def test_model_kind_closure(self):
        sha = "a" * 64
        RuntimeEntry(path="a", kind="regular", sha256=sha, link_target=None)
        for arguments in (
            ("a", "regular", sha, "b"),
            ("a", "regular", None, None),
            ("a", "symlink", sha, "b"),
            ("a", "symlink", None, None),
            ("a", "symlink", None, ""),
            ("a", "hardlink", None, "b"),
            ("a", "hardlink", sha, "../b"),
            ("a", "hardlink", sha, "a"),
            ("/a", "regular", sha, None),
            ("a/./b", "regular", sha, None),
            ("a b", "regular", sha, None),
        ):
            path, kind, digest, target = arguments
            with self.subTest(arguments=arguments), self.assertRaises(ValidationError):
                RuntimeEntry(path=path, kind=kind, sha256=digest, link_target=target)


class TestBaseViewRefusals(BaseViewAssertions):
    """Unsafe entries, links, engine paths, formats and bounds."""

    def test_refusal_does_not_render_parser_or_model_diagnostics(self):
        for data in (
            b"not an archive",
            Synthetic.tar([("f", b"1"), BaseArchive.link("l", "")]),
        ):
            with self.subTest(data_size=len(data)):
                try:
                    BaseView(data)
                except CatalogFailure as error:
                    rendered = "".join(traceback.format_exception(error))
                    self.assertTrue(error.__suppress_context__)
                    self.assertEqual(error.code, "base_entry_unsafe")
                    self.assertNotIn("ValidationError", rendered)
                    self.assertNotIn("ReadError", rendered)
                    self.assertNotIn("During handling", rendered)
                else:
                    self.fail("Malformed input must refuse")

    def test_padding_is_checked_across_bounded_chunks(self):
        raw = Synthetic.tar([("f", b"1")])
        with mock.patch("catalog.manifest.HASH_CHUNK_BYTES", 512):
            self.assertEqual(BaseView(raw).entries[0].path, "f")
            self.assert_code("base_entry_unsafe", raw[:-512] + b"X" + bytes(511))

    def test_unsafe_names_duplicates_and_shadowing(self):
        for entries in (
            [("./a", b"1")],
            [("a/../b", b"1")],
            [("a b", b"1")],
            [("a\\b", b"1")],
            [("a", b"1"), ("a", b"2")],
            [("a", None), ("a", b"1")],
            [("a", b"1"), ("a/b/c", b"2")],
            [BaseArchive.link("a", "x"), ("a/b", b"2")],
            [("a", b"1"), ("a/b", None)],
            [("dir/.wh.file", b"")],
            [("dir/.wh..wh..opq", b"")],
            [("only", None)],
        ):
            with self.subTest(entries=entries):
                self.assert_code("base_entry_unsafe", Synthetic.tar(entries))

    def test_hardlink_rules(self):
        for entries in (
            [BaseArchive.link("a", "missing", tarfile.LNKTYPE)],
            [("d", None), ("f", b"1"), BaseArchive.link("a", "d", tarfile.LNKTYPE)],
            [
                ("f", b"1"),
                BaseArchive.link("s", "f"),
                BaseArchive.link("a", "s", tarfile.LNKTYPE),
            ],
            [
                ("f", b"1"),
                BaseArchive.link("a", "f", tarfile.LNKTYPE),
                BaseArchive.link("b", "a", tarfile.LNKTYPE),
            ],
            [
                ("f", b"1"),
                BaseArchive.link("a", "b", tarfile.LNKTYPE),
                BaseArchive.link("b", "a", tarfile.LNKTYPE),
            ],
            [("f", b"1"), BaseArchive.link("a", "/f", tarfile.LNKTYPE)],
            [("f", b"1"), BaseArchive.link("a", "a", tarfile.LNKTYPE)],
            [("f", b"1"), BaseArchive.link("l", "")],
            [("f", b"1"), BaseArchive.link("l", "bad\udcff")],
        ):
            with self.subTest(entries=[entry[0] for entry in entries]):
                self.assert_code("base_entry_unsafe", Synthetic.tar(entries))

    def test_engine_paths_refused_with_empty_allowlist(self):
        for name in (".dockerenv", "etc/hosts", "etc/hostname", "etc/resolv.conf"):
            with self.subTest(name=name):
                self.assert_code(
                    "base_injected_path_unexplained",
                    Synthetic.tar(
                        [("etc", None), ("bin", None), ("f", b"1"), (name, b"")]
                    ),
                )

    def test_specials_and_extended_headers_refused(self):
        long_name = "usr/" + "a" * 130
        for data in (
            Synthetic.tar(
                [("f", b"1"), BaseArchive.special("dev/null", tarfile.CHRTYPE)]
            ),
            Synthetic.tar(
                [("f", b"1"), BaseArchive.special("dev/sda", tarfile.BLKTYPE)]
            ),
            Synthetic.tar([("f", b"1"), BaseArchive.special("pipe", tarfile.FIFOTYPE)]),
            Synthetic.tar([("f", b"1"), BaseArchive.special("c", tarfile.CONTTYPE)]),
            Synthetic.tar(
                [("f", b"1"), BaseArchive.special("s", tarfile.GNUTYPE_SPARSE)]
            ),
            Synthetic.tar([(long_name, b"1")], fmt=tarfile.GNU_FORMAT),
            Synthetic.tar([(long_name, b"1")], fmt=tarfile.PAX_FORMAT),
            Synthetic.tar([("f", b"1")], mode="w:gz"),
        ):
            with self.subTest(size=len(data)):
                self.assert_code("base_entry_unsafe", data)

    def test_truncation_and_end_marker(self):
        raw = Synthetic.tar([("f", b"1")])
        for data in (
            b"",
            raw[:1024],
            raw[:1536],
            raw + b"X",
            raw + b"X" * 512,
            raw + raw,
        ):
            with self.subTest(size=len(data)):
                self.assert_code("base_entry_unsafe", data)

    def test_bounds(self):
        data = Synthetic.tar([("a", b"12345"), ("b", b"6")])
        with mock.patch("catalog.manifest.MAX_BASE_ENTRIES", 1):
            self.assert_code("base_read_too_large", data)
        with mock.patch("catalog.manifest.MAX_BASE_MEMBER_BYTES", 4):
            self.assert_code("base_read_too_large", data)
        with mock.patch("catalog.manifest.MAX_BASE_BYTES", 10):
            self.assert_code("base_read_too_large", data)


if __name__ == "__main__":
    unittest.main()
