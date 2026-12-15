"""BaseView tests: synthetic in-memory stdlib tars only; no real image or path.

Archives are built with `Synthetic.tar` from the manifest tests. Content is
constructed bytes, not base image data.
"""

import hashlib
import io
import tarfile
import traceback
import unittest
from unittest import mock

from pydantic import ValidationError

from catalog.errors import CatalogFailure
from catalog.manifest import BaseView, RootfsTarInfo, StrictPaxMap
from catalog.models import EngineEffect, FileDigest, RuntimeEntry
from catalog.settings import BASE_ENGINE_PROFILE
from tests.test_manifest import Synthetic

UNICODE_CERT = (
    "usr/share/ca-certificates/mozilla/" "NetLock_Arany_=Class_Gold=_Főtanúsítvány.crt"
)
UNICODE_LINK = "etc/ssl/certs/NetLock_Arany_=Class_Gold=_Főtanúsítvány.pem"


class BaseArchive:
    """Class-owned builders of link, raw-extension and engine entries."""

    @staticmethod
    def link(name: str, target: str, kind=tarfile.SYMTYPE) -> tuple:
        """A symlink or hardlink entry for `Synthetic.tar`."""
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = target
        return (name, info)

    @staticmethod
    def special(name: str, kind) -> tuple:
        """A zero-size entry of an arbitrary type for `Synthetic.tar`."""
        info = tarfile.TarInfo(name)
        info.type = kind
        return (name, info)

    @staticmethod
    def record(key: str, value: bytes | str) -> bytes:
        """One PAX record `<len> key=value\\n`; `value` may be raw (invalid) bytes."""
        raw = value if isinstance(value, bytes) else value.encode("utf-8")
        body = b" " + key.encode("utf-8") + b"=" + raw + b"\n"
        length = len(body) + len(str(len(body)))
        if len(str(length)) != len(str(len(body))):
            length = len(body) + len(str(length))
        return str(length).encode("ascii") + body

    @staticmethod
    def extension(payload: bytes, kind=tarfile.XHDTYPE) -> tuple:
        """A hand-built extended header member and its raw payload."""
        info = tarfile.TarInfo("PaxHeader")
        info.type = kind
        info.size = len(payload)
        return (info, payload)

    @staticmethod
    def member(name: str, data: bytes = b"1", kind=tarfile.REGTYPE, target="") -> tuple:
        """A plain member and payload for `raw`."""
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = target
        info.size = len(data) if kind == tarfile.REGTYPE else 0
        return (info, data if kind == tarfile.REGTYPE else b"")

    @staticmethod
    def raw(members) -> bytes:
        """USTAR writer of (TarInfo, payload) pairs, keeping hand-built headers."""
        buffer = io.BytesIO()
        with tarfile.open(
            fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT
        ) as archive:
            for info, payload in members:
                archive.addfile(info, io.BytesIO(payload) if payload else None)
        return buffer.getvalue()

    @staticmethod
    def engine_entries(skip: str = "", **override) -> list:
        """Structural dirs plus the six profile leaves; `override` edits one leaf."""
        entries = [("dev", None), ("etc", None), ("bin", None), ("bin/f", b"1")]
        for path, kind, size, target, mode, uid, gid in BASE_ENGINE_PROFILE:
            if path == skip:
                continue
            info = tarfile.TarInfo(path)
            info.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.REGTYPE
            info.linkname = target or ""
            info.mode, info.uid, info.gid = mode, uid, gid
            if path == override.get("path"):
                for key, value in override.items():
                    setattr(info, key, value)
            entries.append((path, info))
        return entries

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


class UstarOpener:
    """Stand-in for `tarfile.open` forcing USTAR, so CPython drops the strict map."""

    def __init__(self) -> None:
        """Capture the real `tarfile.open` before it is patched."""
        self.open = tarfile.open

    def __call__(self, **kwargs):
        """Delegate with `format` replaced."""
        return self.open(**{**kwargs, "format": tarfile.USTAR_FORMAT})


class ForeignMapOpener(UstarOpener):
    """Stand-in for `tarfile.open` passing a different strict map instance."""

    def __call__(self, **kwargs):
        """Delegate with `pax_headers` replaced by another `StrictPaxMap`."""
        return self.open(**{**kwargs, "pax_headers": StrictPaxMap()})


class ShiftedTarInfo(RootfsTarInfo):
    """Misreports the consumed extension size, to exercise the offset relation."""

    def _proc_pax(self, tarfile_):
        """Delegate, then record one extra block."""
        member = super()._proc_pax(tarfile_)
        member.extension_bytes += tarfile.BLOCKSIZE
        return member


class BaseViewAssertions(unittest.TestCase):
    """Shared fixed-code refusal assertion."""

    def assert_code(self, code, data, effects=()):
        """`BaseView(data, effects)` refuses with exactly `code`."""
        with self.assertRaises(CatalogFailure) as caught:
            BaseView(data, effects)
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
        for target in ("../../etc/passwd", "/proc/self", "missing", "a\tb"):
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
            ("a\tb", "regular", sha, None),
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
            [("a\tb", b"1")],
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

    def test_unsupported_types_and_gnu_headers_refused(self):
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

    def test_invalid_utf8_ustar_name_refuses(self):
        self.assert_code("base_entry_unsafe", Synthetic.tar([("bad\udcff", b"1")]))

    def test_unqualified_interpreter_refuses_before_parse(self):
        with mock.patch(
            "catalog.manifest.BASE_TARFILE_PYTHON", ("cpython", (3, 12, 9))
        ):
            self.assert_code("base_parser_unqualified", Synthetic.tar([("f", b"1")]))


class TestRestrictedPax(BaseViewAssertions):
    """Local PAX `path`/`linkpath` through the real stdlib hooks."""

    def test_unicode_ca_file_and_links_accepted_first_member_pax(self):
        data = Synthetic.tar(
            [
                (UNICODE_CERT, b"public-cert"),
                BaseArchive.link(UNICODE_LINK, "/" + UNICODE_CERT),
                BaseArchive.link("etc/ssl/certs/hash.0", UNICODE_LINK.split("/")[-1]),
                BaseArchive.link("etc/ssl/certs/hard", UNICODE_CERT, tarfile.LNKTYPE),
            ],
            fmt=tarfile.PAX_FORMAT,
        )
        entries = {entry.path: entry for entry in BaseView(data).entries}
        sha = hashlib.sha256(b"public-cert").hexdigest()
        self.assertEqual(entries[UNICODE_CERT].sha256, sha)
        self.assertEqual(entries[UNICODE_LINK].link_target, "/" + UNICODE_CERT)
        self.assertEqual(entries["etc/ssl/certs/hard"].sha256, sha)
        self.assertEqual(
            entries["etc/ssl/certs/hash.0"].link_target, UNICODE_LINK.split("/")[-1]
        )

    def test_long_ascii_path_via_pax_accepted(self):
        long_name = "usr/" + "a" * 130
        data = Synthetic.tar([(long_name, b"1")], fmt=tarfile.PAX_FORMAT)
        self.assertEqual(BaseView(data).entries[0].path, long_name)

    def test_strict_map_rejects_repeats_unknown_and_routes_updates(self):
        strict = StrictPaxMap()
        strict["path"] = "a"
        copied = strict.copy()
        self.assertIs(type(copied), StrictPaxMap)
        self.assertEqual(copied, {"path": "a"})
        for call in (
            lambda: strict.__setitem__("path", "a"),
            lambda: strict.update([("linkpath", "x"), ("linkpath", "x")]),
            lambda: strict.setdefault("path", "a"),
            lambda: strict.__setitem__("size", "1"),
            lambda: strict.__setitem__("", "1"),
        ):
            with self.assertRaises(CatalogFailure):
                call()

    def test_refused_local_extension_records(self):
        record = BaseArchive.record
        link = BaseArchive.member("l", kind=tarfile.SYMTYPE, target="t")
        hard = BaseArchive.member("h", kind=tarfile.LNKTYPE, target="f")
        regular = BaseArchive.member("x")
        directory = BaseArchive.member("d", kind=tarfile.DIRTYPE)
        cases = {
            "duplicate_equal_path": (record("path", "x") * 2, regular),
            "duplicate_equal_linkpath": (record("linkpath", "t") * 2, link),
            "size_key": (record("size", "1"), regular),
            "hdrcharset_key": (record("hdrcharset", "BINARY"), regular),
            "uid_key": (record("uid", "0"), regular),
            "empty_key": (record("", "v"), regular),
            "linkpath_on_regular": (record("linkpath", "t"), regular),
            "slash_regular_path": (record("path", "x/"), regular),
            "slash_dir_path": (record("path", "d/"), directory),
            "traversal_path": (record("path", "../x"), regular),
            "backslash_path": (record("path", "a\\x"), regular),
            "unicode_symbol_path": (record("path", "a\u2028x"), regular),
            "invalid_utf8_path": (record("path", b"\xff"), regular),
            "absolute_hardlink": (record("linkpath", "/f"), hard),
        }
        for name, (payload, follower) in cases.items():
            for first in (True, False):
                with self.subTest(case=name, first=first):
                    members = [BaseArchive.extension(payload), follower]
                    if not first:
                        members.insert(0, BaseArchive.member("f"))
                    else:
                        members.append(BaseArchive.member("f"))
                    self.assert_code("base_entry_unsafe", BaseArchive.raw(members))

    def test_refused_extension_types_nesting_and_bounds(self):
        record = BaseArchive.record("path", "x")
        regular = BaseArchive.member("x")
        cases = {
            "nested": [
                BaseArchive.extension(record),
                BaseArchive.extension(record),
                regular,
            ],
            "global": [BaseArchive.extension(record, tarfile.XGLTYPE), regular],
            "empty_global": [BaseArchive.extension(b"", tarfile.XGLTYPE), regular],
            "empty_local": [BaseArchive.extension(b""), regular],
            "solaris": [
                BaseArchive.extension(record, tarfile.SOLARIS_XHDTYPE),
                regular,
            ],
            "gnu_long": [
                BaseArchive.extension(b"x\x00", tarfile.GNUTYPE_LONGNAME),
                regular,
            ],
            "sparse": [BaseArchive.member("s", kind=tarfile.GNUTYPE_SPARSE)],
            "unknown_type": [BaseArchive.member("u", kind=b"Z")],
            "oversized": [BaseArchive.extension(b"0" * (64 * 1024 + 1)), regular],
            "records_decode_empty": [BaseArchive.extension(b"\x00" * 8), regular],
        }
        for name, members in cases.items():
            with self.subTest(case=name):
                data = BaseArchive.raw([BaseArchive.member("f"), *members])
                self.assert_code("base_entry_unsafe", data)

    def test_malformed_framing_first_and_mid_archive(self):
        garbage = BaseArchive.extension(b"garbage-not-a-record\n")
        for members in (
            [garbage, BaseArchive.member("x")],
            [BaseArchive.member("f"), garbage, BaseArchive.member("x")],
        ):
            with self.subTest(first=members[0] is garbage):
                self.assert_code("base_entry_unsafe", BaseArchive.raw(members))

    def test_replaced_or_foreign_map_refuses(self):
        data = Synthetic.tar([("f", b"1")])
        for opener in (UstarOpener(), ForeignMapOpener()):
            with self.subTest(opener=type(opener).__name__):
                with mock.patch("catalog.manifest.tarfile.open", opener):
                    self.assert_code("base_entry_unsafe", data)

    def test_extension_offset_relation_is_exact(self):
        data = Synthetic.tar([("usr/" + "a" * 130, b"1")], fmt=tarfile.PAX_FORMAT)
        with mock.patch("catalog.manifest.RootfsTarInfo", ShiftedTarInfo):
            self.assert_code("base_entry_unsafe", data)

    def test_rootfs_path_rule_is_separate_from_file_digest(self):
        sha = "a" * 64
        RuntimeEntry(path=UNICODE_CERT, kind="regular", sha256=sha, link_target=None)
        with self.assertRaises(ValidationError):
            FileDigest(path=UNICODE_CERT, sha256=sha)
        for path in (
            "a\u200bb",
            "a\u2028b",
            "a\U0001f600",
            "a\udcffb",
            "é" * 600,
        ):
            with self.subTest(path=repr(path)[:20]), self.assertRaises(ValidationError):
                RuntimeEntry(path=path, kind="regular", sha256=sha, link_target=None)
        with self.assertRaises(ValidationError):
            RuntimeEntry(path="l", kind="symlink", sha256=None, link_target="é" * 2049)

    def test_rootfs_names_allow_more_punctuation_than_package_paths(self):
        names = ("usr/bin/[", "usr/share/doc/example (1): notes.txt")
        view = BaseView(Synthetic.tar([(name, b"public bytes") for name in names]))
        self.assertEqual([entry.path for entry in view.entries], sorted(names))
        FileDigest(path=names[0], sha256="a" * 64)
        with self.assertRaises(ValidationError):
            FileDigest(path=names[1], sha256="a" * 64)

    def test_digest_paths_accept_package_punctuation_without_edge_spaces(self):
        for path in (
            "docx/[Content_Types].xml",
            "langflow/Document Q&A.json",
            "setuptools/script (dev).tmpl",
            "litellm/__next.!example.json",
        ):
            with self.subTest(path=path):
                FileDigest(path=path, sha256="a" * 64)
        for path in (
            " file.txt",
            "file.txt ",
            "pkg/ file.txt",
            "pkg /file.txt",
            "pkg/ /file.txt",
        ):
            with self.subTest(path=path), self.assertRaises(ValidationError):
                FileDigest(path=path, sha256="a" * 64)


class TestEngineEffects(BaseViewAssertions):
    """The six fixed engine leaves: default refusal and exact expectations."""

    def test_all_six_leaves_refuse_by_default(self):
        data = Synthetic.tar(BaseArchive.engine_entries())
        self.assert_code("base_injected_path_unexplained", data)
        for path, *_ in BASE_ENGINE_PROFILE:
            with self.subTest(path=path):
                entries = [("dev", None), ("etc", None), ("bin", None), ("bin/f", b"1")]
                entries.append(
                    BaseArchive.link(path, "/proc/mounts")
                    if path == "etc/mtab"
                    else (path, b"")
                )
                self.assert_code(
                    "base_injected_path_unexplained", Synthetic.tar(entries)
                )

    def test_exact_profile_separates_effects_from_entries(self):
        profile = EngineEffect.qualified_profile()
        view = BaseView(Synthetic.tar(BaseArchive.engine_entries()), profile)
        self.assertEqual([entry.path for entry in view.entries], ["bin/f"])
        self.assertEqual(
            view.engine_effects, tuple(sorted(profile, key=lambda e: e.path))
        )

    def test_profile_mismatch_refuses(self):
        profile = EngineEffect.qualified_profile()
        for override in (
            {"path": ".dockerenv", "mode": 0o644},
            {"path": "etc/hosts", "uid": 1},
            {"path": "etc/hosts", "size": 1},
            {"path": "etc/hosts", "linkname": "unreported-target"},
            {"path": "etc/hostname", "gid": 1},
            {"path": "etc/mtab", "linkname": "/proc/self/mounts"},
            {"path": "dev/console", "type": tarfile.DIRTYPE},
            {"path": "etc/resolv.conf", "type": tarfile.SYMTYPE, "linkname": "x"},
        ):
            with self.subTest(override=override):
                data = Synthetic.tar(BaseArchive.engine_entries(**override))
                self.assert_code("base_injected_path_unexplained", data, profile)

    def test_missing_duplicate_shadowed_and_hardlinked_effects_refuse(self):
        profile = EngineEffect.qualified_profile()
        self.assert_code(
            "base_engine_effect_missing",
            Synthetic.tar(BaseArchive.engine_entries(skip="etc/hosts")),
            profile,
        )
        full = BaseArchive.engine_entries()
        for extra in (
            [full[-1]],
            [("etc/hosts/inner", b"1")],
            [BaseArchive.link("bin/hard", ".dockerenv", tarfile.LNKTYPE)],
        ):
            with self.subTest(extra=extra[0][0]):
                self.assert_code(
                    "base_entry_unsafe", Synthetic.tar(full + extra), profile
                )

    def test_expectations_are_exact_six_or_empty(self):
        profile = EngineEffect.qualified_profile()
        changed = profile[0].model_copy(update={"mode": 0o644})
        data = Synthetic.tar([("f", b"1")])
        for effects in (
            profile[:5],
            profile + profile[:1],
            (changed,) + profile[1:],
            list(profile),
            ("not-an-effect",),
        ):
            with self.subTest(count=len(effects)):
                self.assert_code("base_engine_effects_invalid", data, effects)
        with self.assertRaises(ValidationError):
            EngineEffect(
                path="etc/passwd",
                kind="regular",
                size=0,
                link_target=None,
                mode=0o644,
                uid=0,
                gid=0,
            )


if __name__ == "__main__":
    unittest.main()
