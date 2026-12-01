"""Disposable Windows/SQLite preservation investigation; never a production tool."""

from contextlib import ExitStack, closing
import ctypes
from ctypes import wintypes
import hashlib
import json
import mmap
import os
from pathlib import Path
import platform
import queue
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4


class FileInformation(ctypes.Structure):
    """SDK BY_HANDLE_FILE_INFORMATION boundary, including the stable file index."""

    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("created", wintypes.FILETIME),
        ("accessed", wintypes.FILETIME),
        ("written", wintypes.FILETIME),
        ("volume", wintypes.DWORD),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD),
        ("index_low", wintypes.DWORD),
    ]


class ExtendedFileInformation(ctypes.Structure):
    """SDK FILE_ID_INFO boundary, retaining the full 128-bit file identifier."""

    _fields_ = [("volume", ctypes.c_ulonglong), ("identifier", ctypes.c_ubyte * 16)]


class RenameInformation(ctypes.Structure):
    """SDK FILE_RENAME_INFO layout; Ex uses the DWORD flags union member."""

    _fields_ = [
        ("flags", wintypes.DWORD),
        ("directory", wintypes.HANDLE),
        ("length", wintypes.DWORD),
        ("name", wintypes.WCHAR * 1),
    ]


class NativeFile:
    """Own exactly one admitted fixture handle; no path reopen for locked reads."""

    def __init__(self, path, *, share=4, access=0x80000000, flags=0x80):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self.api.CreateFileW.restype = wintypes.HANDLE
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        self.api.GetFileInformationByHandle.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(FileInformation),
        ]
        self.api.GetFileInformationByHandle.restype = wintypes.BOOL
        self.api.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self.api.ReadFile.restype = wintypes.BOOL
        self.api.SetFilePointerEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_longlong,
            ctypes.POINTER(ctypes.c_longlong),
            wintypes.DWORD,
        ]
        self.api.SetFilePointerEx.restype = wintypes.BOOL
        self.api.MoveFileExW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
        ]
        self.api.MoveFileExW.restype = wintypes.BOOL
        self.handle = self.api.CreateFileW(
            str(path), access, share, None, 3, flags, None
        )
        if self.handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if not self.api.CloseHandle(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def identity(self):
        info = FileInformation()
        if not self.api.GetFileInformationByHandle(self.handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.volume, info.index_high, info.index_low

    def extended_identity(self):
        self.api.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        self.api.GetFileInformationByHandleEx.restype = wintypes.BOOL
        info = ExtendedFileInformation()
        if not self.api.GetFileInformationByHandleEx(
            self.handle, 18, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.volume, bytes(info.identifier).hex()

    def set_fixture_junction(self, target):
        """SDK mount-point buffer; caller supplies only an owned temporary target."""
        self.api.DeviceIoControl.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self.api.DeviceIoControl.restype = wintypes.BOOL
        substitute = ("\\??\\" + str(target)).encode("utf-16-le")
        printable = str(target).encode("utf-16-le")
        names = substitute + b"\0\0" + printable + b"\0\0"
        payload = (
            struct.pack(
                "<IHHHHHH",
                0xA0000003,
                8 + len(names),
                0,
                0,
                len(substitute),
                len(substitute) + 2,
                len(printable),
            )
            + names
        )
        buffer = ctypes.create_string_buffer(payload)
        returned = wintypes.DWORD()
        if not self.api.DeviceIoControl(
            self.handle,
            0x900A4,
            buffer,
            len(payload),
            None,
            0,
            ctypes.byref(returned),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())

    def read(self):
        if not self.api.SetFilePointerEx(self.handle, 0, None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        chunks = []
        while True:
            buffer = ctypes.create_string_buffer(65536)
            read = wintypes.DWORD()
            if not self.api.ReadFile(
                self.handle, buffer, len(buffer), ctypes.byref(read), None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if not read.value:
                return b"".join(chunks)
            chunks.append(buffer.raw[: read.value])
            if sum(map(len, chunks)) > 16 * 1024 * 1024:
                raise ValueError("fixture_size_limit")

    def replace(self, stage, target):
        # REPLACE_EXISTING | WRITE_THROUGH; never COPY_ALLOWED or delayed reboot.
        if not self.api.MoveFileExW(str(stage), str(target), 1 | 8):
            raise ctypes.WinError(ctypes.get_last_error())

    def replace_owned_handle(self, target):
        """Test same-volume handle rename; never reopen or relax exclusion."""
        self.api.SetFileInformationByHandle.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        self.api.SetFileInformationByHandle.restype = wintypes.BOOL
        encoded = str(target).encode("utf-16-le")
        size = max(
            ctypes.sizeof(RenameInformation),
            RenameInformation.name.offset + len(encoded) + 2,
        )
        buffer = ctypes.create_string_buffer(size)
        value = RenameInformation.from_buffer(buffer)
        value.flags = 1 | 2  # REPLACE_IF_EXISTS | POSIX_SEMANTICS only.
        value.directory = None
        value.length = len(encoded)
        ctypes.memmove(
            ctypes.addressof(buffer) + RenameInformation.name.offset,
            encoded,
            len(encoded),
        )
        if not self.api.SetFileInformationByHandle(self.handle, 22, buffer, size):
            raise ctypes.WinError(ctypes.get_last_error())


class PreservationProof:
    """One marked disposable root, explicit child lifetimes and independent assertions."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="laomedo-preservation-286-")).resolve()
        self.marker = str(uuid4())
        (self.root / "probe-owner").write_text(self.marker, encoding="ascii")
        self.children = []
        self.phase = "fixture"
        self.observations = []

    @staticmethod
    def paths(path):
        return [path, Path(str(path) + "-wal"), Path(str(path) + "-shm")]

    @staticmethod
    def digest(value):
        return hashlib.sha256(value).hexdigest()

    def fixture(self, name, mode="DELETE", label="original"):
        path = self.root / name
        with closing(sqlite3.connect(path)) as db:
            assert (
                db.execute("PRAGMA journal_mode=" + mode).fetchone()[0] == mode.lower()
            )
            db.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            db.executemany("INSERT INTO t VALUES(?, ?)", [(1, label), (2, "retained")])
            db.commit()
        return path

    def spawn(self, action, name):
        if name not in {
            "writer.db",
            "walwriter.db",
            "mapping.db",
            "heldreader.db",
            "absent.db",
            "reader.db",
            "wal.db",
            "replace.db",
            "replace-wal.db",
        }:
            raise ValueError("fixture_name_refused")
        env = {
            key: os.environ[key]
            for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
            if key in os.environ
        }
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                str(Path(__file__).resolve()),
                "--worker",
                str(self.root),
                self.marker,
                action,
                name,
            ],
            cwd=self.root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.children.append(child)
        return child

    @staticmethod
    def read_ready(stream, output):
        output.put(stream.readline())

    def held(self, action, name):
        child = self.spawn(action, name)
        result = queue.Queue()
        reader = threading.Thread(
            target=self.read_ready, args=(child.stdout, result), daemon=True
        )
        reader.start()
        value = result.get(timeout=10)
        reader.join(timeout=2)
        assert not reader.is_alive()
        assert json.loads(value) == {"ready": True}
        return child

    @staticmethod
    def release(child):
        child.communicate("release\n", timeout=10)
        assert child.returncode == 0

    def request(self, action, name):
        child = self.spawn(action, name)
        out, _ = child.communicate(timeout=10)
        assert child.returncode == 0
        return json.loads(out)

    def existing_handles(self):
        for name, mode, action in [
            ("writer.db", "DELETE", "hold-writer"),
            ("walwriter.db", "WAL", "hold-writer"),
            ("mapping.db", "DELETE", "hold-mapping"),
            ("heldreader.db", "WAL", "hold-reader"),
        ]:
            self.phase = action + ":" + mode
            path = self.fixture(name, mode)
            child = self.held(action, name)
            try:
                try:
                    with NativeFile(path):
                        raise AssertionError("existing_access_not_excluded")
                except OSError as error:
                    assert error.winerror == 32
                    self.observations.append(
                        {
                            "case": self.phase,
                            "exclusion_refused_winerror": error.winerror,
                        }
                    )
            finally:
                self.release(child)

    def read_sharing(self):
        self.phase = "read_sharing_wal_control"
        path = self.fixture("reader.db", "WAL")
        before = {p.name for p in self.paths(path) if p.exists()}
        with NativeFile(path, share=1 | 4):
            result = self.request("read", path.name)
        after = {p.name for p in self.paths(path) if p.exists()}
        self.observations.append(
            {
                "case": self.phase,
                "reader": result,
                "sidecars_created": sorted(after - before),
            }
        )

    def absent_sidecars(self):
        self.phase = "exclusive_clean_wal_absent_sidecars"
        path = self.fixture("absent.db", "WAL")
        assert {p.name for p in self.paths(path) if p.exists()} == {path.name}
        before = path.read_bytes()
        with NativeFile(path) as handle:
            for action in ("read", "write"):
                assert self.request(action, path.name) == {
                    "opened": False,
                    "sqlite_code": 14,
                }
            assert {p.name for p in self.paths(path) if p.exists()} == {path.name}
            assert handle.read() == before
        assert path.read_bytes() == before
        for action in ("read", "write"):
            assert self.request(action, path.name)["opened"] is True
        self.observations.append(
            {
                "case": self.phase,
                "later_read_and_write_refused": True,
                "new_sidecars_absent": True,
                "source_bytes_unchanged": True,
                "released_read_and_write_open": True,
            }
        )

    def wal_backup(self):
        self.phase = "exclusive_wal_backup"
        path = self.fixture("wal.db")
        assert self.request("crash-wal", path.name) == {"committed_wal": True}
        files = self.paths(path)
        assert all(p.is_file() for p in files)
        before = {p.name: self.digest(p.read_bytes()) for p in files}
        snapshot = self.root / "snapshot"
        snapshot.mkdir()
        with ExitStack() as stack:
            handles = {p.name: stack.enter_context(NativeFile(p)) for p in files}
            for action in ("read", "write"):
                result = self.request(action, path.name)
                assert result == {"opened": False, "sqlite_code": 14}, result
            for name, handle in handles.items():
                data = handle.read()
                assert self.digest(data) == before[name]
                (snapshot / name).write_bytes(data)
            main_only = self.root / "main-only.db"
            main_only.write_bytes(handles[path.name].read())
            with closing(sqlite3.connect(main_only)) as control:
                assert control.execute("SELECT id FROM t ORDER BY id").fetchall() == [
                    (1,),
                    (2,),
                ]
            with closing(
                sqlite3.connect((snapshot / path.name).as_uri() + "?mode=ro", uri=True)
            ) as source:
                with closing(sqlite3.connect(self.root / "backup.db")) as backup:
                    source.backup(backup)
                    assert backup.execute("PRAGMA integrity_check").fetchall() == [
                        ("ok",)
                    ]
                    assert backup.execute(
                        "SELECT id,value FROM t ORDER BY id"
                    ).fetchall() == [(1, "original"), (2, "retained"), (99, "wal-only")]
            for name, handle in handles.items():
                assert self.digest(handle.read()) == before[name]
        assert before == {p.name: self.digest(p.read_bytes()) for p in files}
        for action in ("read", "write"):
            assert self.request(action, path.name)["opened"] is True
        self.observations.append(
            {
                "case": self.phase,
                "later_read_and_write_refused": True,
                "wal_only_row_in_backup": True,
                "source_trio_bytes_unchanged": True,
                "main_only_copy_misses_wal_row": True,
                "released_read_and_write_open": True,
            }
        )

    def move_sharing_matrix(self):
        self.phase = "move_sharing_matrix"
        for i, (old_share, stage_share) in enumerate(
            [(7, 7), (5, 5), (4, 4), (7, 4), (4, 7)]
        ):
            original = self.fixture(f"move-{i}.db", label="original")
            prepared = self.fixture(f"move-stage-{i}.db", label="prepared")
            original_bytes, prepared_bytes = (
                original.read_bytes(),
                prepared.read_bytes(),
            )
            error_code = None
            with (
                NativeFile(original, share=old_share) as old,
                NativeFile(prepared, share=stage_share),
            ):
                try:
                    old.replace(prepared, original)
                except OSError as error:
                    error_code = error.winerror
            if error_code is None:
                assert original.read_bytes() == prepared_bytes and not prepared.exists()
            else:
                assert (
                    original.read_bytes() == original_bytes
                    and prepared.read_bytes() == prepared_bytes
                )
            self.observations.append(
                {
                    "case": self.phase,
                    "old_share": old_share,
                    "stage_share": stage_share,
                    "move_succeeded": error_code is None,
                    "winerror": error_code,
                }
            )

    def replacement(self):
        self.phase = "replacement_fixture"
        original = self.fixture("replace.db", label="original")
        prepared = self.fixture("prepared.db", label="prepared")
        original_bytes, prepared_bytes = original.read_bytes(), prepared.read_bytes()
        self.phase = "replacement_open_handles"
        with (
            NativeFile(original) as old,
            NativeFile(prepared, access=0x80000000 | 0x10000) as stage,
        ):
            old_id, stage_id = old.identity(), stage.identity()
            assert old_id != stage_id
            self.phase = "replacement_rename"
            stage.replace_owned_handle(original)
            self.phase = "replacement_held_identity"
            assert old.identity() == old_id and stage.identity() == stage_id
            self.phase = "replacement_held_bytes"
            assert old.read() == original_bytes and stage.read() == prepared_bytes
            self.phase = "replacement_live_identity"
            with NativeFile(original, share=7, access=0) as installed:
                assert installed.identity() == stage_id
            self.phase = "replacement_late_access"
            for action in ("read", "write"):
                assert self.request(action, original.name) == {
                    "opened": False,
                    "sqlite_code": 14,
                }
        assert original.read_bytes() == prepared_bytes and not prepared.exists()
        self.observations.append(
            {
                "case": "same_volume_handle_replacement",
                "replacement_identity_protected": True,
                "old_handle_bytes_retained": True,
                "later_read_and_write_refused": True,
            }
        )

    def wal_replacement(self):
        self.phase = "wal_destination_replacement"
        original = self.fixture("replace-wal.db")
        assert self.request("crash-wal", original.name) == {"committed_wal": True}
        prepared = self.fixture("prepared-wal.db", label="prepared")
        archived = self.root / "archived-sidecars"
        archived.mkdir()
        files = self.paths(original)
        assert all(p.is_file() for p in files)
        with ExitStack() as stack:
            old = stack.enter_context(NativeFile(original))
            sidecars = {
                p.name: stack.enter_context(NativeFile(p, access=0x80000000 | 0x10000))
                for p in files[1:]
            }
            stage = stack.enter_context(
                NativeFile(prepared, access=0x80000000 | 0x10000)
            )
            original_bytes = old.read()
            archived_bytes = {name: h.read() for name, h in sidecars.items()}
            for name, handle in sidecars.items():
                handle.replace_owned_handle(archived / name)
                assert handle.read() == archived_bytes[name]
            # At this interruption boundary startup MUST refuse: the old main
            # lacks its committed WAL rows. A journal/gate is not built here.
            assert all(not p.exists() for p in files[1:])
            assert old.read() == original_bytes
            stage.replace_owned_handle(original)
            for action in ("read", "write"):
                assert self.request(action, original.name) == {
                    "opened": False,
                    "sqlite_code": 14,
                }
        assert all(not p.exists() for p in files[1:])
        with closing(sqlite3.connect(original)) as installed:
            assert installed.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert installed.execute(
                "SELECT id,value FROM t ORDER BY id"
            ).fetchall() == [(1, "prepared"), (2, "retained")]
        assert {
            name: (archived / name).read_bytes() for name in sidecars
        } == archived_bytes
        self.observations.append(
            {
                "case": self.phase,
                "destination_sidecars_archived_before_main": True,
                "archived_sidecar_bytes_retained": True,
                "new_store_has_only_prepared_rows": True,
                "integrity_ok": True,
            }
        )

    def parent_directories(self):
        self.phase = "parent_directory_controls"
        parent = self.root / "held-parent"
        parent.mkdir()
        target = self.root / "junction-target"
        target.mkdir()
        (target / "sentinel").write_bytes(b"owned fixture target")
        moved = self.root / "moved-parent"
        # Negative control: READ_ATTRIBUTES is not data-read access and did not
        # enforce delete sharing on this NTFS runtime (v1.5/v1.6).
        with NativeFile(parent, access=0x80, share=1, flags=0x02000000):
            parent.rename(moved)
            moved.rename(parent)
        self.observations.append(
            {"case": "metadata_only_directory_control", "rename_not_excluded": True}
        )
        sharing_bypassed = False
        with NativeFile(
            parent, access=0x80000000, share=1, flags=0x02000000
        ) as directory:
            self.phase = "parent_extended_identity"
            identity = directory.extended_identity()
            assert identity[0] and int(identity[1], 16)
            try:
                self.phase = "parent_held_rename"
                parent.rename(moved)
                raise AssertionError("held_parent_rename_succeeded")
            except OSError as error:
                self.observations.append(
                    {"case": self.phase, "winerror": error.winerror}
                )
                assert error.winerror == 32
            # Creating the journal's own children must remain possible.
            child = parent / "created-while-held"
            self.phase = "parent_owned_child_creation"
            child.write_bytes(b"retained")
            assert child.read_bytes() == b"retained"
            child.unlink()
            try:
                self.phase = "parent_held_writer"
                with NativeFile(parent, access=0x40000000, share=7, flags=0x02200000):
                    raise AssertionError("held_parent_writer_opened")
            except OSError as error:
                self.observations.append(
                    {"case": self.phase, "winerror": error.winerror}
                )
                assert error.winerror == 32
            # FSCTL uses FILE_ANY_ACCESS. Check narrower metadata grants, not
            # only access0 or a broad GENERIC_WRITE open that sharing refuses.
            for access in (0, 0x100, 0x10, 0x110, 0x20000, 0x40000, 0x10000, 2, 4):
                self.phase = f"parent_reparse_access_{access:08x}"
                try:
                    with NativeFile(
                        parent, access=access, share=7, flags=0x02200000
                    ) as metadata:
                        try:
                            metadata.set_fixture_junction(target)
                            self.observations.append(
                                {"case": self.phase, "reparse_succeeded": True}
                            )
                            sharing_bypassed = True
                            break
                        except OSError as error:
                            self.observations.append(
                                {
                                    "case": self.phase,
                                    "open_refused": False,
                                    "winerror": error.winerror,
                                }
                            )
                            assert error.winerror == 5
                except OSError as error:
                    self.observations.append(
                        {
                            "case": self.phase,
                            "open_refused": True,
                            "winerror": error.winerror,
                        }
                    )
                    assert error.winerror == 32
            assert directory.extended_identity() == identity
        if sharing_bypassed:
            assert parent.is_junction()
            parent.rmdir()
            assert (target / "sentinel").read_bytes() == b"owned fixture target"
            self.observations.append(
                {
                    "case": "directory_sharing_rejected_candidate",
                    "write_attributes_bypassed_sharing": True,
                }
            )
            return
        self.phase = "parent_released_rename"
        parent.rename(moved)
        with NativeFile(moved, access=0, share=7, flags=0x02000000) as released:
            assert released.extended_identity() == identity
        moved.rename(parent)
        with NativeFile(parent, access=0x40000000, share=7, flags=0x02200000) as writer:
            self.phase = "parent_released_reparse"
            writer.set_fixture_junction(target)
        assert parent.is_junction()
        assert (parent / "sentinel").read_bytes() == b"owned fixture target"
        # Exact owned junction only; never recursively delete through it.
        parent.rmdir()
        assert (target / "sentinel").read_bytes() == b"owned fixture target"
        self.observations.append(
            {
                "case": self.phase,
                "held_parent_rename_and_write_refused": True,
                "metadata_only_reparse_refused": True,
                "owned_child_creation_works": True,
                "released_rename_and_reparse_controls_work": True,
                "extended_128bit_identity_retained": True,
            }
        )

    def anchored_directory(self):
        self.phase = "anchored_directory_fixture"
        parent = self.root / "anchored-parent"
        parent.mkdir()
        target = self.root / "anchored-target"
        target.mkdir()
        (target / "sentinel").write_bytes(b"owned anchor target")
        anchor = parent / "nonsecret-anchor"
        anchor.write_bytes(b"owned anchor")
        with (
            NativeFile(
                parent, access=0x80000000, share=1, flags=0x02000000
            ) as directory,
            NativeFile(anchor, share=0) as fence,
        ):
            identity = directory.extended_identity()
            self.phase = "anchor_delete_refused"
            try:
                anchor.unlink()
                raise AssertionError("held_anchor_deleted")
            except OSError as error:
                assert error.winerror == 32
            self.phase = "anchored_parent_reparse"
            with NativeFile(parent, access=0x100, share=7, flags=0x02200000) as writer:
                try:
                    writer.set_fixture_junction(target)
                    raise AssertionError("nonempty_parent_reparsed")
                except OSError as error:
                    self.observations.append(
                        {"case": self.phase, "winerror": error.winerror}
                    )
                    assert error.winerror == 145
            assert not parent.is_junction()
            assert directory.extended_identity() == identity
            assert fence.read() == b"owned anchor"
        self.phase = "anchor_released_positive_control"
        anchor.unlink()
        with NativeFile(parent, access=0x100, share=7, flags=0x02200000) as writer:
            writer.set_fixture_junction(target)
        assert parent.is_junction()
        assert (parent / "sentinel").read_bytes() == b"owned anchor target"
        parent.rmdir()
        assert (target / "sentinel").read_bytes() == b"owned anchor target"
        self.observations.append(
            {
                "case": "anchored_directory_control",
                "anchor_delete_refused": True,
                "nonempty_reparse_refused": True,
                "released_attributes_only_reparse_succeeds": True,
            }
        )

    def local_volume(self):
        self.phase = "local_volume_admission"
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.GetVolumePathNameW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        api.GetVolumePathNameW.restype = wintypes.BOOL
        api.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        api.GetDriveTypeW.restype = wintypes.UINT
        api.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        api.GetVolumeInformationW.restype = wintypes.BOOL
        root, filesystem = ctypes.create_unicode_buffer(
            32768
        ), ctypes.create_unicode_buffer(64)
        if not api.GetVolumePathNameW(str(self.root), root, len(root)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not api.GetVolumeInformationW(
            root.value, None, 0, None, None, None, filesystem, len(filesystem)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        assert api.GetDriveTypeW(root.value) == 3
        assert filesystem.value == "NTFS"
        version = sys.getwindowsversion()
        assert version.major >= 10 and version.build >= 16299
        self.observations.append(
            {
                "case": self.phase,
                "local_fixed_ntfs": True,
                "windows_rename_ex_version_supported": True,
                "fixture_capacity_available": shutil.disk_usage(self.root).free
                > 64 * 1024 * 1024,
            }
        )

    def cleanup(self):
        for child in self.children:
            if child.poll() is None:
                # Only this exact locally-created fixture child, never a process tree.
                child.kill()
                child.communicate(timeout=10)
            if child.poll() is None:
                raise RuntimeError("fixture_shutdown_unconfirmed")
        target = self.root.resolve(strict=True)
        assert target.parent == Path(tempfile.gettempdir()).resolve()
        assert target.name.startswith("laomedo-preservation-286-")
        assert (target / "probe-owner").read_text(encoding="ascii") == self.marker
        shutil.rmtree(target)

    @staticmethod
    def worker(root_text, marker, action, name):
        root = Path(root_text).resolve(strict=True)
        assert root.parent == Path(tempfile.gettempdir()).resolve()
        assert root.name.startswith("laomedo-preservation-286-")
        assert (root / "probe-owner").read_text(encoding="ascii") == marker
        assert name in {
            "writer.db",
            "walwriter.db",
            "mapping.db",
            "heldreader.db",
            "absent.db",
            "reader.db",
            "wal.db",
            "replace.db",
            "replace-wal.db",
        }
        path = root / name
        assert path.resolve(strict=True).parent == root and not path.is_symlink()
        if action == "hold-mapping":
            file = path.open("r+b")
            mapped = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_WRITE)
            file.close()
            try:
                print(json.dumps({"ready": True}), flush=True)
                assert sys.stdin.readline().strip() == "release"
            finally:
                mapped.close()
            return
        try:
            mode = "ro" if action in {"read", "hold-reader"} else "rw"
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=0)
            ) as db:
                if action in {"hold-writer", "hold-reader"}:
                    db.execute(
                        "BEGIN IMMEDIATE"
                        if action == "hold-writer"
                        else "SELECT count(*) FROM t"
                    ).fetchall()
                    print(json.dumps({"ready": True}), flush=True)
                    assert sys.stdin.readline().strip() == "release"
                elif action == "crash-wal":
                    assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
                    db.execute("PRAGMA wal_autocheckpoint=0")
                    db.execute("INSERT INTO t VALUES(99,'wal-only')")
                    db.commit()
                    print(json.dumps({"committed_wal": True}), flush=True)
                    os._exit(0)  # Deliberately retain test-owned committed WAL/SHM.
                elif action in {"read", "write"}:
                    if action == "write":
                        db.execute("INSERT INTO t VALUES(2000,'later-write')")
                        db.commit()
                    print(
                        json.dumps(
                            {
                                "opened": True,
                                "rows": db.execute("SELECT count(*) FROM t").fetchone()[
                                    0
                                ],
                            }
                        )
                    )
                else:
                    raise ValueError("worker_action_refused")
        except sqlite3.Error as error:
            print(
                json.dumps(
                    {"opened": False, "sqlite_code": error.sqlite_errorcode & 255}
                )
            )

    @classmethod
    def main(cls):
        if os.name != "nt":
            raise SystemExit("windows_only")
        if len(sys.argv) == 6 and sys.argv[1] == "--worker":
            cls.worker(*sys.argv[2:])
            return
        if len(sys.argv) != 1:
            raise SystemExit("no_source_paths_allowed")
        proof = cls()
        report = {
            "protocol": "v1.9",
            "source_sha256": cls.digest(Path(__file__).read_bytes()),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "windows": platform.version(),
        }
        try:
            proof.existing_handles()
            proof.read_sharing()
            proof.absent_sidecars()
            proof.wal_backup()
            proof.move_sharing_matrix()
            proof.replacement()
            proof.wal_replacement()
            proof.local_volume()
            proof.parent_directories()
            proof.anchored_directory()
            report.update(status="completed", observations=proof.observations)
        except Exception as error:
            report.update(
                status="failed",
                phase=proof.phase,
                error_type=type(error).__name__,
                winerror=getattr(error, "winerror", None),
                observations=proof.observations,
            )
        finally:
            proof.cleanup()
        print(json.dumps(report, indent=2))
        if report["status"] != "completed":
            raise SystemExit(1)


if __name__ == "__main__":
    PreservationProof.main()
