"""Harness unit tests: fakes and owned in-memory SQLite; no native or Docker calls.

Run from `native-catalog/` with the reviewed production core package importable.
"""

import contextlib
import hashlib
import io
import json
import os
import posixpath
import sqlite3
import stat
import subprocess
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogForeignKey,
    CatalogObject,
    CatalogObjectType,
    TableCount,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)

from catalog.bootstrap import (
    FileSetCollector,
    NativeCatalogBootstrap,
    ProcessQuiescence,
    SchemaExporter,
    StdoutGuard,
)
from catalog.coordinator import (
    CatalogCoordinator,
    DockerCli,
    DockerCommand,
    OwnedContainer,
)
from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import (
    BuildManifest,
    CandidateEnvelope,
    CatalogCandidate,
    ColdState,
    FileDigest,
    FileSet,
    NativeReceipt,
    SealedCatalog,
    SidecarObservation,
)
from catalog.settings import (
    BOOT_CODE,
    CONTAINER_USER,
    NATIVE_MIGRATION_HEAD,
    NATIVE_SOURCE_REVISION,
    ROOT,
    TMPFS_OPTIONS,
)
from catalog.variants import CatalogVariantDriver

IMAGE = "sha256:" + "1" * 64
SITE = "/usr/local/lib/python3.12/site-packages"


class Fixtures:
    """Class-owned builders of strict test records."""

    @staticmethod
    def sidecars(wal=None, journal=None) -> tuple[SidecarObservation, ...]:
        """Observation tuple; a size means present."""
        return tuple(
            SidecarObservation(suffix=suffix, present=size is not None, size=size)
            for suffix, size in (("-wal", wal), ("-shm", None), ("-journal", journal))
        )

    @staticmethod
    def file_sets(sha: str = "a" * 64) -> tuple[FileSet, ...]:
        """One harness set."""
        return (
            FileSet(
                name="harness",
                files=(FileDigest(path="catalog/models.py", sha256=sha),),
            ),
        )

    @classmethod
    def candidate(
        cls, seeded: bool = False, entry_points: tuple = ()
    ) -> CatalogCandidate:
        """Minimal valid candidate; `seeded` adds a populated table."""
        objects = [
            CatalogObject(
                type=CatalogObjectType.TABLE,
                name="alembic_version",
                table_name="alembic_version",
                sql="CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)",
            ),
            CatalogObject(
                type=CatalogObjectType.TABLE,
                name="flow",
                table_name="flow",
                sql="CREATE TABLE flow (id INTEGER)",
            ),
        ]
        return CatalogCandidate(
            version=1,
            native_revision="386662af02e9",
            objects=tuple(objects),
            foreign_keys=(),
            autoincrement_tables=(),
            counts=(
                TableCount(name="alembic_version", rows=1),
                TableCount(name="flow", rows=1 if seeded else 0),
            ),
            seeded_tables=("flow",) if seeded else (),
            cold_state=ColdState(
                header_write=2,
                header_read=2,
                before=cls.sidecars(),
                after=cls.sidecars(),
            ),
            file_sets=cls.file_sets(),
            runtime_files=(
                FileDigest(path="usr/local/bin/python3.12", sha256="a" * 64),
            ),
            entry_points=entry_points,
            python_version="3.12.12",
            sqlite_version="3.46.1",
        )

    @classmethod
    def manifest_bytes(cls, sha: str = "a" * 64) -> bytes:
        """Serialized trusted manifest matching `candidate()` when sha is default."""
        return (
            BuildManifest(
                version=1,
                native_revision=NATIVE_SOURCE_REVISION,
                python_version="3.12.12",
                sqlite_version="3.46.1",
                file_sets=cls.file_sets(sha),
                runtime_files=(
                    FileDigest(path="usr/local/bin/python3.12", sha256="a" * 64),
                ),
                entry_points=(),
            )
            .model_dump_json()
            .encode()
        )

    @classmethod
    def envelope(cls, candidate: CatalogCandidate) -> bytes:
        """Candidate envelope bytes."""
        return (
            CandidateEnvelope(
                status="candidate", candidate=candidate, phase=None, code=None
            )
            .model_dump_json()
            .encode()
        )

    @classmethod
    def sealed_bytes(cls, seeded: bool = False, image: str = IMAGE) -> bytes:
        """Sealed artifact bound to the default manifest."""
        return (
            SealedCatalog(
                version=1,
                complete=True,
                image_id=image,
                manifest_sha256=hashlib.sha256(cls.manifest_bytes()).hexdigest(),
                candidate=cls.candidate(seeded),
            )
            .model_dump_json()
            .encode()
        )


class FakeDocker:
    """Scripted docker runner; records argv; inspect mirrors the create argv."""

    def __init__(self, outputs=(), create_code=0, rm_code=0, harden=None) -> None:
        """Queue start outputs; `harden` may mutate the inspect document."""
        self.outputs = list(outputs)
        self.create_code = create_code
        self.rm_code = rm_code
        self.harden = harden
        self.calls: list[list[str]] = []
        self.created: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        """Answer one fixed docker command."""
        assert kwargs["shell"] is False and argv[0] == "docker"
        self.calls.append(argv)
        verb = argv[1]
        if verb == "create":
            self.created.append(argv)
            return SimpleNamespace(
                returncode=self.create_code,
                stdout=f"{len(self.created):064x}\n".encode(),
            )
        if verb == "container":
            return SimpleNamespace(returncode=0, stdout=self.inspect(argv[3]))
        if verb == "start":
            # Each queued output is bytes (exit 0) or an (exit status, bytes) pair.
            output = self.outputs.pop(0)
            code, stdout = output if isinstance(output, tuple) else (0, output)
            return SimpleNamespace(returncode=code, stdout=stdout)
        return SimpleNamespace(returncode=self.rm_code, stdout=b"")

    def inspect(self, identifier: str) -> bytes:
        """Hardened inspect document for the last created container."""
        argv = self.created[-1]
        name = argv[argv.index("--name") + 1]
        image_index = argv.index("--entrypoint") + 2
        details = {
            "Id": identifier,
            "Name": "/" + name,
            "Image": argv[image_index],
            "State": {
                "Status": "created",
                "Running": False,
                "StartedAt": "0001-01-01T00:00:00Z",
            },
            "Mounts": [],
            "Config": {
                "User": CONTAINER_USER,
                "Labels": {OwnedContainer.LABEL: name},
                "Entrypoint": ["python"],
                "Cmd": argv[image_index + 1 :],
            },
            "HostConfig": {
                "NetworkMode": "none",
                "ReadonlyRootfs": True,
                "Privileged": False,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges"],
                "Tmpfs": {ROOT: TMPFS_OPTIONS},
                "IpcMode": "private",
                "Memory": 2147483648,
                "MemorySwap": 2147483648,
                "NanoCpus": 2000000000,
                "PidsLimit": 64,
            },
        }
        if self.harden:
            self.harden(details)
        return json.dumps([details]).encode()

    def verbs(self) -> list[str]:
        """Docker subcommands in call order."""
        return [argv[1] for argv in self.calls]


class FakeFs:
    """lstat/realpath fakes over a fixed POSIX tree."""

    def __init__(self, directories=(), files=(), links=(), real=None) -> None:
        """Declare entries; `real` overrides realpath results."""
        self.modes = {path: stat.S_IFDIR | 0o755 for path in directories}
        self.modes.update({path: stat.S_IFREG | 0o644 for path in files})
        self.modes.update({path: stat.S_IFLNK | 0o777 for path in links})
        self.real = real or {}

    def lstat(self, path):
        """Mode-only stat result."""
        if path not in self.modes:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_mode=self.modes[path])

    def realpath(self, path):
        """Identity unless overridden."""
        return self.real.get(path, path)

    def patch(self):
        """Patch os.lstat and os.path.realpath together."""
        lstat = mock.patch.object(os, "lstat", side_effect=self.lstat)
        realpath = mock.patch.object(os.path, "realpath", side_effect=self.realpath)
        return lstat, realpath


class HashingCollector(FileSetCollector):
    """Collector with fake hashing and a fixed walk; no real file reads."""

    def __init__(self, walks: dict) -> None:
        """Fixed roots."""
        super().__init__(prefix="/usr/local", harness="/opt/native-catalog")
        self.walks = walks

    def site_roots(self):
        """One fixed site root."""
        return [SITE]

    def walk(self, root):
        """Fixed listing."""
        return self.walks[root]

    @staticmethod
    def sha256(path):
        """Digest of the path text, not of any file."""
        return hashlib.sha256(path.encode()).hexdigest()


class TestModels(unittest.TestCase):
    """Strict record shapes."""

    def test_foreign_key_enumeration_does_not_change_constraint_identity(self):
        baseline = Fixtures.candidate()
        composite = CatalogForeignKey(
            child_table="flow",
            child_columns=("id", "user_id"),
            parent_table="folder",
            parent_columns=("id", "user_id"),
        )
        single = CatalogForeignKey(
            child_table="flow",
            child_columns=("user_id",),
            parent_table="user",
            parent_columns=("id",),
        )
        expected = baseline.model_copy(update={"foreign_keys": (composite, single)})
        self.assertTrue(expected.matches_fields({"foreign_keys": (single, composite)}))
        changed = composite.model_copy(update={"child_columns": ("user_id", "id")})
        self.assertFalse(expected.matches_fields({"foreign_keys": (single, changed)}))
        self.assertFalse(expected.matches_fields({"foreign_keys": (single, single)}))

    def test_envelope_candidate_with_failure_field_refused(self):
        candidate = Fixtures.candidate()
        for phase, code in (
            (CatalogPhase.NATIVE, None),
            (None, "x"),
            (CatalogPhase.NATIVE, "x"),
        ):
            with self.assertRaises(ValidationError):
                CandidateEnvelope(
                    status="candidate", candidate=candidate, phase=phase, code=code
                )

    def test_envelope_failure_requires_both_fields_and_no_candidate(self):
        for phase, code in ((CatalogPhase.NATIVE, None), (None, "x"), (None, None)):
            with self.assertRaises(ValidationError):
                CandidateEnvelope(
                    status="failure", candidate=None, phase=phase, code=code
                )
        with self.assertRaises(ValidationError):
            CandidateEnvelope(
                status="failure",
                candidate=Fixtures.candidate(),
                phase=CatalogPhase.NATIVE,
                code="x",
            )
        CandidateEnvelope(
            status="failure", candidate=None, phase=CatalogPhase.NATIVE, code="x"
        )

    def test_envelope_code_bounded(self):
        with self.assertRaises(ValidationError):
            CandidateEnvelope(
                status="failure",
                candidate=None,
                phase=CatalogPhase.NATIVE,
                code="x" * 65,
            )

    def test_receipt_codes_fixed(self):
        NativeReceipt(status="failed", code="initialize_failed")
        for status, code in (
            ("failed", "anything_else"),
            ("ok", "initialize_failed"),
            ("failed", None),
        ):
            with self.assertRaises(ValidationError):
                NativeReceipt(status=status, code=code)

    def test_counts_and_sizes_refuse_bool(self):
        with self.assertRaises(ValidationError):
            TableCount(name="flow", rows=True)
        with self.assertRaises(ValidationError):
            SidecarObservation(suffix="-wal", present=True, size=True)

    def test_file_digest_paths(self):
        for path in ("/abs", "a/../b", "a//b", "./a", "a/b\tc", "a\\b", ""):
            with self.assertRaises(ValidationError):
                FileDigest(path=path, sha256="a" * 64)
        FileDigest(path="bin/lfx", sha256="a" * 64)
        FileDigest(path="docx/[Content_Types].xml", sha256="a" * 64)
        FileDigest(path="assets/People Avatar (1)&more!.svg", sha256="a" * 64)

    def test_file_set_sorted_unique(self):
        first = FileDigest(path="b", sha256="a" * 64)
        second = FileDigest(path="a", sha256="a" * 64)
        with self.assertRaises(ValidationError):
            FileSet(name="x", files=(first, second))
        with self.assertRaises(ValidationError):
            FileSet(name="x", files=(second, second))

    def test_cold_before_rule(self):
        self.assertTrue(ColdState.admits_before(Fixtures.sidecars()))
        self.assertTrue(ColdState.admits_before(Fixtures.sidecars(wal=0)))
        self.assertFalse(ColdState.admits_before(Fixtures.sidecars(wal=5)))
        self.assertFalse(ColdState.admits_before(Fixtures.sidecars(journal=0)))
        self.assertFalse(ColdState.admits_before(tuple(reversed(Fixtures.sidecars()))))

    def test_candidate_seeded_must_match_counts(self):
        data = Fixtures.candidate(seeded=True).model_dump()
        data["seeded_tables"] = ()
        with self.assertRaises(ValidationError):
            CatalogCandidate.model_validate(data, strict=False)


class TestManifest(unittest.TestCase):
    """Binding comparison against an independently supplied manifest."""

    def manifest(self, **changes) -> BuildManifest:
        data = BuildManifest.model_validate_json(Fixtures.manifest_bytes()).model_dump()
        data.update(changes)
        return BuildManifest.model_validate(data, strict=False)

    def assert_code(self, manifest, code):
        with self.assertRaises(CatalogFailure) as caught:
            manifest.verify(Fixtures.candidate())
        self.assertEqual(caught.exception.code, code)

    def test_match(self):
        self.manifest().verify(Fixtures.candidate())

    def test_unbound_runtime_mapping_refuses(self):
        candidate = Fixtures.candidate().model_copy(
            update={
                "runtime_files": (
                    FileDigest(path="usr/local/bin/python3.12", sha256="b" * 64),
                )
            }
        )
        with self.assertRaises(CatalogFailure) as caught:
            self.manifest().verify(candidate)
        self.assertEqual(caught.exception.code, "runtime_mapping_unproven")

    def test_hash_mismatch(self):
        manifest = BuildManifest.model_validate_json(Fixtures.manifest_bytes("b" * 64))
        self.assert_code(manifest, "file_set_content_mismatch")

    def test_extra_and_missing_sets(self):
        extra = FileSet(name="unowned", files=())
        self.assert_code(
            self.manifest(file_sets=[*Fixtures.file_sets(), extra]),
            "file_set_names_mismatch",
        )
        self.assert_code(self.manifest(file_sets=[extra]), "file_set_names_mismatch")

    def test_extra_file_in_set(self):
        files = [
            FileDigest(path="catalog/models.py", sha256="a" * 64),
            FileDigest(path="catalog/zz.py", sha256="a" * 64),
        ]
        self.assert_code(
            self.manifest(file_sets=[FileSet(name="harness", files=tuple(files))]),
            "file_set_content_mismatch",
        )

    def test_runtime_mismatch(self):
        self.assert_code(self.manifest(python_version="3.12.11"), "runtime_mismatch")
        self.assert_code(self.manifest(entry_points=("plugin",)), "runtime_mismatch")


class TestStdoutGuard(unittest.TestCase):
    """Platform/uid checked before any filesystem or descriptor effect."""

    def assert_no_effects(self, platform, uid):
        effects = {
            name: mock.MagicMock() for name in ("listdir", "mkdir", "open", "dup2")
        }
        with (
            mock.patch.object(sys, "platform", platform),
            mock.patch.object(os, "getuid", create=True, return_value=uid),
            mock.patch.multiple(os, **effects),
        ):
            with self.assertRaises(CatalogFailure) as caught:
                StdoutGuard().install()
        self.assertEqual(caught.exception.code, "not_container")
        for effect in effects.values():
            effect.assert_not_called()

    def test_windows_refused_before_fs(self):
        self.assert_no_effects("win32", 65532)

    def test_wrong_uid_refused_before_fs(self):
        self.assert_no_effects("linux", 0)

    def test_emit_handles_partial_writes_on_saved_fd(self):
        guard = StdoutGuard()
        guard.saved_fd = 42
        written = []

        def write(fd, view):
            written.append((fd, bytes(view[:3])))
            return min(3, len(view))

        with (
            mock.patch.object(os, "write", side_effect=write),
            mock.patch.object(os, "close") as close,
        ):
            guard.emit('{"a":1}')
        self.assertEqual(b"".join(chunk for _, chunk in written), b'{"a":1}')
        self.assertEqual({fd for fd, _ in written}, {42})
        close.assert_called_once_with(42)


class TestNativeReceipt(unittest.TestCase):
    """Child receipt write; native.py has no module-level native import."""

    def test_partial_writes_and_close(self):
        from catalog.native import NativeBootstrapChild

        child = NativeBootstrapChild()
        written = []

        def write(fd, view):
            written.append(bytes(view[:1]))
            return 1

        with (
            mock.patch.object(os, "write", side_effect=write),
            mock.patch.object(os, "close") as close,
        ):
            child.write_receipt(NativeReceipt(status="ok", code=None))
        self.assertEqual(
            b"".join(written),
            NativeReceipt(status="ok", code=None).model_dump_json().encode(),
        )
        close.assert_called_once_with(3)


class TestColdOrder(unittest.TestCase):
    """No SQLite export when the before state is not cold."""

    def bootstrap(self, before):
        instance = NativeCatalogBootstrap(StdoutGuard())
        instance.check_container = mock.MagicMock()
        instance.prepare_directories = mock.MagicMock()
        instance.run_child = mock.MagicMock()
        instance.header = mock.MagicMock(return_value=(2, 2))
        instance.sidecars = mock.MagicMock(return_value=before)
        return instance

    def test_bad_before_never_exports(self):
        for before in (Fixtures.sidecars(wal=10), Fixtures.sidecars(journal=0)):
            with mock.patch("catalog.bootstrap.SchemaExporter") as exporter:
                with self.assertRaises(CatalogFailure) as caught:
                    self.bootstrap(before).native_fields()
            self.assertEqual(caught.exception.code, "cold_state_refused")
            exporter.assert_not_called()

    def test_cold_before_exports_then_observes_after(self):
        instance = self.bootstrap(Fixtures.sidecars(wal=0))
        with mock.patch("catalog.bootstrap.SchemaExporter") as exporter:
            exporter.return_value.export.return_value = {}
            fields = instance.native_fields()
        exporter.return_value.export.assert_called_once()
        self.assertEqual(instance.sidecars.call_count, 2)
        self.assertEqual(fields["cold_state"].before, Fixtures.sidecars(wal=0))


class TestCollector(unittest.TestCase):
    """RECORD path closure, symlink components and identity (fake filesystem)."""

    DIRECTORIES = (
        "/usr/local/lib",
        "/usr/local/lib/python3.12",
        SITE,
        SITE + "/lfx",
        "/usr/local/bin",
        "/opt/native-catalog/catalog",
    )
    FILES = (
        SITE + "/lfx/a.py",
        SITE + "/stray.pth",
        "/usr/local/bin/lfx",
        "/opt/native-catalog/catalog/models.py",
    )

    def run_with(self, fs, action):
        lstat, realpath = fs.patch()
        with lstat, realpath:
            return action()

    def resolve(self, path, fs=None):
        fs = fs or FakeFs(self.DIRECTORIES, self.FILES)
        collector = FileSetCollector(prefix="/usr/local", harness="/opt/native-catalog")
        return self.run_with(fs, lambda: collector.resolve(path))

    def assert_code(self, path, code, fs=None):
        with self.assertRaises(CatalogFailure) as caught:
            self.resolve(path, fs)
        self.assertEqual(caught.exception.code, code)

    def test_console_entry_canonicalized_into_prefix(self):
        self.assertEqual(self.resolve(SITE + "/../../../bin/lfx"), "/usr/local/bin/lfx")

    def test_outside_closure(self):
        for path in (
            "/run/fc/config/secret_key",
            "/proc/self/environ",
            SITE + "/../../../../../etc/passwd",
            "relative",
        ):
            self.assert_code(path, "path_outside_closure")

    def test_symlink_component_refused_before_read(self):
        fs = FakeFs(
            [d for d in self.DIRECTORIES if d != "/usr/local/bin"],
            self.FILES,
            links=["/usr/local/bin"],
        )
        self.assert_code("/usr/local/bin/lfx", "symlink_unexpected", fs)
        fs = FakeFs(
            self.DIRECTORIES,
            [f for f in self.FILES if f != "/usr/local/bin/lfx"],
            links=["/usr/local/bin/lfx"],
        )
        self.assert_code("/usr/local/bin/lfx", "symlink_unexpected", fs)

    def test_missing_and_identity(self):
        self.assert_code(SITE + "/lfx/missing.py", "record_file_missing")
        fs = FakeFs(self.DIRECTORIES, self.FILES, real={"/usr/local/bin/lfx": "/etc/x"})
        self.assert_code("/usr/local/bin/lfx", "path_identity_mismatch", fs)

    def test_collect_full_record_unowned_and_harness(self):
        distribution = SimpleNamespace(
            metadata={"Name": "lfx"},
            version="1.0",
            files=["lfx/a.py", "../../../bin/lfx"],
            locate_file=lambda entry: posixpath.join(SITE, entry),
        )
        collector = HashingCollector(
            {
                SITE: [SITE + "/lfx/a.py", SITE + "/stray.pth"],
                "/opt/native-catalog": ["/opt/native-catalog/catalog/models.py"],
            }
        )
        fs = FakeFs(self.DIRECTORIES + ("/opt/native-catalog",), self.FILES)
        with (
            mock.patch(
                "catalog.bootstrap.importlib.metadata.distributions",
                return_value=[distribution],
            ),
            mock.patch(
                "catalog.bootstrap.importlib.metadata.entry_points", return_value=[]
            ),
        ):
            sets, entry_points = self.run_with(fs, collector.collect)
        paths = {item.name: [f.path for f in item.files] for item in sets}
        self.assertEqual(
            paths,
            {
                "harness": ["catalog/models.py"],
                "lfx==1.0": ["bin/lfx", "lib/python3.12/site-packages/lfx/a.py"],
                "unowned": ["lib/python3.12/site-packages/stray.pth"],
            },
        )
        self.assertEqual(entry_points, ())

    def test_record_missing_refused(self):
        distribution = SimpleNamespace(metadata={"Name": "x"}, version="1", files=None)
        with mock.patch(
            "catalog.bootstrap.importlib.metadata.distributions",
            return_value=[distribution],
        ):
            with self.assertRaises(CatalogFailure) as caught:
                HashingCollector({}).collect()
        self.assertEqual(caught.exception.code, "record_missing")


class TestDocker(unittest.TestCase):
    """Exact hardening, owned cleanup, no retry."""

    def coordinator(self, docker, manifest=None):
        return CatalogCoordinator(
            DockerCli(runner=docker), IMAGE, manifest or Fixtures.manifest_bytes()
        )

    def test_create_argv_hardened(self):
        argv = OwnedContainer(
            DockerCli(runner=None), IMAGE, ("catalog.bootstrap",)
        ).create_arguments()
        for flag, value in (
            ("--network", "none"),
            ("--user", CONTAINER_USER),
            ("--cap-drop", "ALL"),
            ("--security-opt", "no-new-privileges"),
            ("--tmpfs", f"{ROOT}:{TMPFS_OPTIONS}"),
            ("--pull", "never"),
        ):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertIn("--read-only", argv)
        self.assertEqual(
            argv[-6:], [IMAGE, "-E", "-s", "-c", BOOT_CODE, "catalog.bootstrap"]
        )
        for forbidden in (
            "-v",
            "--volume",
            "--mount",
            "-p",
            "--publish",
            "--privileged",
            "--env",
            "-e",
        ):
            self.assertNotIn(forbidden, argv)

    def test_seal_two_equal_candidates(self):
        envelope = Fixtures.envelope(Fixtures.candidate())
        docker = FakeDocker([envelope, envelope])
        sealed = self.coordinator(docker).seal()
        self.assertTrue(sealed.complete)
        self.assertEqual(docker.verbs(), ["create", "container", "start", "rm"] * 2)
        self.assertEqual(docker.calls[3][2:], ["--force", f"{1:064x}"])

    def test_different_candidates_not_sealed(self):
        docker = FakeDocker(
            [
                Fixtures.envelope(Fixtures.candidate()),
                Fixtures.envelope(Fixtures.candidate(entry_points=("x",))),
            ]
        )
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker).seal()
        self.assertEqual(caught.exception.code, "candidates_differ")

    def test_manifest_mismatch_not_sealed(self):
        envelope = Fixtures.envelope(Fixtures.candidate())
        docker = FakeDocker([envelope, envelope])
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker, Fixtures.manifest_bytes("c" * 64)).seal()
        self.assertEqual(caught.exception.code, "file_set_content_mismatch")

    def test_failure_envelope_no_replay(self):
        failure = CandidateEnvelope.failure(
            CatalogFailure(CatalogPhase.NATIVE, "initialize_failed")
        )
        docker = FakeDocker([(1, failure.model_dump_json().encode())])
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker).seal()
        self.assertEqual(
            (caught.exception.phase, caught.exception.code),
            (CatalogPhase.NATIVE, "initialize_failed"),
        )
        self.assertEqual(docker.verbs().count("create"), 1)

    def test_start_exit_status_matrix_never_seals(self):
        candidate = Fixtures.envelope(Fixtures.candidate())
        failure = (
            CandidateEnvelope.failure(
                CatalogFailure(CatalogPhase.NATIVE, "initialize_failed")
            )
            .model_dump_json()
            .encode()
        )
        for output, code in (
            ((1, candidate), "exit_status_mismatch"),
            ((2, candidate), "exit_status_mismatch"),
            ((137, candidate), "exit_status_mismatch"),
            ((0, failure), "exit_status_mismatch"),
            ((2, failure), "exit_status_mismatch"),
            ((137, b"partial"), "container_exit_invalid"),
            ((1, b""), "envelope_invalid"),
        ):
            docker = FakeDocker([output, candidate])
            with self.assertRaises(CatalogFailure) as caught:
                self.coordinator(docker).seal()
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(docker.verbs(), ["create", "container", "start", "rm"])

    def test_start_failure_kept_when_cleanup_also_fails(self):
        cli = DockerCli(runner=FakeDocker())
        container = OwnedContainer(cli, IMAGE, ("catalog.bootstrap",))
        with (
            mock.patch.object(
                cli,
                "run",
                side_effect=[
                    (0, f"{1:064x}".encode()),
                    CatalogFailure(CatalogPhase.CONTAINER, "docker_timeout"),
                    (1, b""),
                ],
            ) as run,
            mock.patch.object(
                container,
                "verify_hardening",
                side_effect=lambda: setattr(container, "owned", True),
            ),
        ):
            with self.assertRaises(CatalogFailure) as caught:
                container.run()
        self.assertEqual(caught.exception.code, "cleanup_failed_after_failure")
        self.assertEqual(run.call_args_list[-1].args[0][:2], ["rm", "--force"])

    def test_start_failure_propagates_after_owned_removal(self):
        cli = DockerCli(runner=FakeDocker())
        container = OwnedContainer(cli, IMAGE, ("catalog.bootstrap",))
        with (
            mock.patch.object(
                cli,
                "run",
                side_effect=[
                    (0, f"{1:064x}".encode()),
                    CatalogFailure(CatalogPhase.CONTAINER, "docker_timeout"),
                    (0, b""),
                ],
            ) as run,
            mock.patch.object(
                container,
                "verify_hardening",
                side_effect=lambda: setattr(container, "owned", True),
            ),
        ):
            with self.assertRaises(CatalogFailure) as caught:
                container.run()
        self.assertEqual(caught.exception.code, "docker_timeout")
        self.assertEqual(run.call_args_list[-1].args[0], ["rm", "--force", f"{1:064x}"])

    def test_garbage_output_refused(self):
        docker = FakeDocker([b"log line\n"])
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker).seal()
        self.assertEqual(caught.exception.code, "envelope_invalid")

    def test_hardening_mismatch_removes_without_start(self):
        for change in (
            lambda d: d["HostConfig"].update(NetworkMode="bridge"),
            lambda d: d["HostConfig"].update(Binds=["/:/host"]),
            lambda d: d.update(Mounts=[{"Type": "volume"}]),
            lambda d: d["HostConfig"].update(CapAdd=["SYS_ADMIN"]),
            lambda d: d.update(Image="sha256:" + "2" * 64),
            lambda d: d["HostConfig"].update(Init=True),
            lambda d: d["HostConfig"].update(Init=1),
        ):
            docker = FakeDocker(harden=change)
            with self.assertRaises(CatalogFailure) as caught:
                self.coordinator(docker).seal()
            self.assertEqual(caught.exception.code, "hardening_mismatch")
            self.assertEqual(docker.verbs(), ["create", "container", "rm"])

    def test_unproven_ownership_never_starts_or_removes(self):
        for change in (
            lambda d: d.update(Id="f" * 64),
            lambda d: d.update(Name="/other"),
            lambda d: d["Config"].update(Labels={}),
        ):
            docker = FakeDocker(harden=change)
            with self.assertRaises(CatalogFailure):
                self.coordinator(docker).seal()
            self.assertEqual(docker.verbs(), ["create", "container"])

    def test_init_absent_none_or_false_accepted(self):
        envelope = Fixtures.envelope(Fixtures.candidate())
        for init in (None, False):
            docker = FakeDocker(
                [envelope, envelope],
                harden=lambda d, value=init: d["HostConfig"].update(Init=value),
            )
            self.assertTrue(self.coordinator(docker).seal().complete)

    def test_create_failure_no_cleanup_no_retry(self):
        docker = FakeDocker(create_code=1)
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker).seal()
        self.assertEqual(caught.exception.code, "create_failed")
        self.assertEqual(docker.verbs(), ["create"])

    def test_cleanup_failure_reported(self):
        docker = FakeDocker([Fixtures.envelope(Fixtures.candidate())], rm_code=1)
        with self.assertRaises(CatalogFailure) as caught:
            self.coordinator(docker).seal()
        self.assertEqual(caught.exception.code, "cleanup_failed")


class FakeStream:
    """Stdin/stdout fake: queued chunks, optional block until kill, write errors."""

    def __init__(self, process, chunks=(), block=False, write_error=None) -> None:
        """Bind the owning fake process."""
        self.process = process
        self.chunks = list(chunks)
        self.block = block
        self.write_error = write_error
        self.write_limit = None
        self.written = b""
        self.closed = False

    def read1(self, size):
        """Next chunk; EOF, or block until the process is killed."""
        if self.chunks:
            return self.chunks.pop(0)
        if self.block:
            self.process.killed.wait(5)
        return b""

    def write(self, data):
        """Record stdin or fail like a broken pipe."""
        if self.write_error:
            raise self.write_error
        size = (
            len(data) if self.write_limit is None else min(len(data), self.write_limit)
        )
        self.written += bytes(data[:size])
        return size

    def close(self):
        """Record close."""
        self.closed = True


class FakeProcess:
    """Popen fake; `wait_blocks` keeps the process alive until killed."""

    def __init__(
        self, chunks=(), code=0, block=False, wait_blocks=False, write_error=None
    ):
        """Build streams; nothing runs."""
        self.killed = threading.Event()
        self.stdin = FakeStream(self, write_error=write_error)
        self.stdout = FakeStream(self, chunks, block)
        self.code = code
        self.wait_blocks = wait_blocks
        self.calls = []

    def __call__(self, argv, **kwargs):
        """Act as the popen factory."""
        self.calls.append((argv, kwargs))
        return self

    def wait(self, timeout=None):
        """Exit status, or a timeout while blocked and not killed."""
        if self.wait_blocks and not self.killed.wait(timeout):
            raise subprocess.TimeoutExpired("docker", timeout)
        return self.code

    def kill(self):
        """Owned CLI kill."""
        self.killed.set()


class TestDockerCommand(unittest.TestCase):
    """Streamed bound, deadline, stdin and kill behaviour with fake processes."""

    def run_command(self, process, stdin=b"in", timeout=2, limit=5):
        command = DockerCommand(["docker", "start"], stdin, timeout, limit, process)
        return command, command.run

    def assert_code(self, process, code, **keywords):
        command, run = self.run_command(process, **keywords)
        with self.assertRaises(CatalogFailure) as caught:
            run()
        self.assertEqual(caught.exception.code, code)
        return command

    def test_output_and_stdin_within_bounds(self):
        process = FakeProcess([b"ab", b"cd"], code=1)
        _, run = self.run_command(process)
        self.assertEqual(run(), (1, b"abcd"))
        self.assertEqual(process.stdin.written, b"in")
        self.assertTrue(process.stdin.closed)
        argv, kwargs = process.calls[0]
        self.assertEqual(argv, ["docker", "start"])
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertFalse(process.killed.is_set())

    def test_overflow_stops_reading_and_kills(self):
        process = FakeProcess([b"abc", b"def", b"ghi"], block=True)
        command = self.assert_code(process, "docker_output_too_large")
        self.assertEqual(bytes(command.buffer), b"abc")
        self.assertEqual(process.stdout.chunks, [b"ghi"])
        self.assertTrue(process.killed.is_set())

    def test_silent_process_times_out_and_is_killed(self):
        process = FakeProcess(block=True)
        self.assert_code(process, "docker_timeout", timeout=0.05)
        self.assertTrue(process.killed.is_set())

    def test_exit_not_reached_after_eof_times_out(self):
        process = FakeProcess([b"ok"], wait_blocks=True)
        self.assert_code(process, "docker_timeout", timeout=0.05)
        self.assertTrue(process.killed.is_set())

    def test_broken_stdin_refused_despite_exit_zero(self):
        process = FakeProcess([b"{}"], write_error=BrokenPipeError())
        self.assert_code(process, "docker_stdin_failed")

    def test_partial_stdin_writes_deliver_the_complete_document(self):
        process = FakeProcess([b"ok"])
        process.stdin.write_limit = 1
        _, run = self.run_command(process, stdin=b"document")
        self.assertEqual(run(), (0, b"ok"))
        self.assertEqual(process.stdin.written, b"document")
        self.assertTrue(process.stdin.closed)

    def test_stalled_stdin_cannot_accept_a_successful_exit(self):
        process = FakeProcess([b"ok"])
        process.stdin.write_limit = 0
        self.assert_code(process, "docker_stdin_failed")
        self.assertTrue(process.stdin.closed)

    def test_missing_client_refused(self):
        def popen(argv, **kwargs):
            raise FileNotFoundError("docker")

        self.assert_code(popen, "docker_unavailable")

    def test_cli_uses_streamed_command_without_runner(self):
        process = FakeProcess([b"x"])
        self.assertEqual(DockerCli(popen=process).run(["rm", "id"]), (0, b"x"))
        self.assertEqual(process.calls[0][0], ["docker", "rm", "id"])


class TestCli(unittest.TestCase):
    """Fixed machine output for invalid arguments; no argv text echoed."""

    def main(self, argv):
        docker = FakeDocker()
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = CatalogCoordinator.main(argv, DockerCli(runner=docker))
        return status, stdout.getvalue(), stderr.getvalue(), docker

    def test_invalid_arguments_fixed_code(self):
        for argv in (
            [],
            ["seal"],
            ["unknown", "/secret/path"],
            ["variant", "--image", IMAGE, "--manifest", "/secret/m"]
            + ["--sealed", "s", "--variant", "nope"],
            ["seal", "--image", IMAGE, "--manifest", "/secret/m"]
            + ["--output", "o", "--extra"],
            ["-h"],
        ):
            status, stdout, stderr, docker = self.main(argv)
            self.assertEqual(status, 1)
            self.assertEqual(
                json.loads(stdout),
                {"phase": "environment", "code": "arguments_invalid"},
            )
            self.assertEqual(stderr, "")
            self.assertNotIn("secret", stdout)
            self.assertEqual(docker.calls, [])


class TestVariantHost(unittest.TestCase):
    """Host enforcement of fixed expected outcomes."""

    def run_variant(self, variant, outcome, seeded=False, image=IMAGE, code=0):
        document = f'{{"variant":"{variant}","outcome":"{outcome}"}}'.encode()
        docker = FakeDocker([(code, document)])
        coordinator = CatalogCoordinator(
            DockerCli(runner=docker), IMAGE, Fixtures.manifest_bytes()
        )
        return (
            coordinator.variant(Fixtures.sealed_bytes(seeded, image), variant),
            docker,
        )

    def assert_code(self, expected_code, *arguments, **keywords):
        with self.assertRaises(CatalogFailure) as caught:
            self.run_variant(*arguments, **keywords)
        self.assertEqual(caught.exception.code, expected_code)

    def test_expected_outcomes_accepted(self):
        for variant, outcome in (
            ("baseline", "admitted"),
            ("extra_view", "extra_objects"),
            ("altered_ddl", "unrecognized_schema"),
            ("version_missing", "unrecognized_version"),
            ("corrupt_page", "driver_refused"),
        ):
            result, docker = self.run_variant(variant, outcome)
            self.assertEqual(result.outcome, outcome)
            self.assertEqual(docker.verbs(), ["create", "container", "start", "rm"])

    def test_unexpected_outcomes_refused(self):
        self.assert_code("outcome_unexpected", "corrupt_page", "corrupt")
        self.assert_code("outcome_unexpected", "extra_view", "admitted")
        self.assert_code(
            "outcome_unexpected", "extra_view", "unsupported_populated_table"
        )

    def test_nonzero_exit_never_passes(self):
        for code in (1, 2, 137):
            self.assert_code("exit_status_mismatch", "baseline", "admitted", code=code)

    def test_seeded_baseline_must_block(self):
        for refusal in (
            "secret_configuration_unclassified",
            "unsupported_populated_table",
        ):
            result, _ = self.run_variant("baseline", refusal, seeded=True)
            self.assertEqual(result.outcome, refusal)
            self.assert_code("outcome_unexpected", "baseline", refusal)
        self.assert_code("outcome_unexpected", "baseline", "admitted", seeded=True)
        self.assert_code(
            "outcome_unexpected", "baseline", "unrecognized_schema", seeded=True
        )

    def test_sealed_binding_checked_before_docker(self):
        docker = FakeDocker()
        coordinator = CatalogCoordinator(
            DockerCli(runner=docker), IMAGE, Fixtures.manifest_bytes()
        )
        with self.assertRaises(CatalogFailure) as caught:
            coordinator.variant(
                Fixtures.sealed_bytes(image="sha256:" + "3" * 64), "baseline"
            )
        self.assertEqual(caught.exception.code, "sealed_binding_mismatch")
        self.assertEqual(docker.calls, [])


class TestVariantDriver(unittest.TestCase):
    """Container driver ordering with fakes; imports the reviewed core inspection."""

    FIELDS = (
        "objects",
        "foreign_keys",
        "autoincrement_tables",
        "counts",
        "seeded_tables",
        "cold_state",
    )

    def driver(self, variant, seeded=False, fields_change=None):
        sealed = SealedCatalog.model_validate_json(Fixtures.sealed_bytes(seeded))
        fields = {name: getattr(sealed.candidate, name) for name in self.FIELDS}
        if fields_change:
            fields.update(fields_change)
        bootstrap = mock.MagicMock()
        bootstrap.native_fields.return_value = fields
        bootstrap.candidate.return_value = sealed.candidate
        driver = CatalogVariantDriver(StdoutGuard(), variant, sealed)
        order = []
        for name in ("copy", "convert", "mutate"):
            setattr(
                driver, name, mock.MagicMock(side_effect=lambda n=name: order.append(n))
            )
        driver.inspect = mock.MagicMock(
            side_effect=lambda expected: order.append("inspect") or "admitted"
        )
        patches = (
            mock.patch(
                "catalog.variants.NativeCatalogBootstrap", return_value=bootstrap
            ),
            mock.patch("catalog.variants.FileSetCollector"),
        )
        return driver, order, patches

    def test_convert_before_mutation_for_every_variant(self):
        for variant in ("baseline", "extra_view", "corrupt_page"):
            driver, order, (first, second) = self.driver(variant)
            with first, second:
                driver.run()
            self.assertEqual(order, ["copy", "convert", "mutate", "inspect"])

    def test_seeded_baseline_reaches_inspection(self):
        driver, order, (first, second) = self.driver("baseline", seeded=True)
        with first, second:
            driver.run()
        self.assertEqual(order, ["copy", "convert", "mutate", "inspect"])

    def test_baseline_mismatch_before_copy(self):
        driver, order, (first, second) = self.driver(
            "extra_view", fields_change={"seeded_tables": ("x",)}
        )
        with first, second:
            with self.assertRaises(CatalogFailure) as caught:
                driver.run()
        self.assertEqual(caught.exception.code, "baseline_mismatch")
        self.assertEqual(order, [])

    def corrupt(self, current):
        driver = CatalogVariantDriver(
            StdoutGuard(),
            "corrupt_page",
            SealedCatalog.model_validate_json(Fixtures.sealed_bytes()),
        )
        with (
            mock.patch.object(os, "open", create=True, return_value=7),
            mock.patch.object(os, "pread", create=True, return_value=current),
            mock.patch.object(os, "pwrite", create=True, return_value=1) as pwrite,
            mock.patch.object(os, "close"),
            mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
        ):
            driver.corrupt()
        return pwrite

    def test_corrupt_writes_one_fixed_byte_after_target_check(self):
        pwrite = self.corrupt(b"\x0d")
        pwrite.assert_called_once_with(7, b"\xff", 100)

    def test_corrupt_unexpected_target_not_written(self):
        driver = CatalogVariantDriver(
            StdoutGuard(),
            "corrupt_page",
            SealedCatalog.model_validate_json(Fixtures.sealed_bytes()),
        )
        with (
            mock.patch.object(os, "open", create=True, return_value=7),
            mock.patch.object(os, "pread", create=True, return_value=b"\x00"),
            mock.patch.object(os, "pwrite", create=True) as pwrite,
            mock.patch.object(os, "close"),
            mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
        ):
            with self.assertRaises(CatalogFailure) as caught:
                driver.corrupt()
        self.assertEqual(caught.exception.code, "corrupt_target_unexpected")
        pwrite.assert_not_called()


class TestSchemaExporter(unittest.TestCase):
    """Real stdlib in-memory SQL, no native installation or filesystem database."""

    def setUp(self):
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.connection.close)
        self.connection.execute("CREATE TABLE alembic_version(version_num TEXT)")
        self.connection.execute(
            "INSERT INTO alembic_version VALUES (?)", (NATIVE_MIGRATION_HEAD,)
        )

    def test_composite_keys_autoincrement_and_seeded_counts(self):
        self.connection.executescript(
            "CREATE TABLE parent(a INTEGER, b INTEGER, PRIMARY KEY(a,b));"
            "CREATE TABLE child(x INTEGER, y INTEGER, "
            "FOREIGN KEY(x,y) REFERENCES parent(a,b));"
            "CREATE TABLE item(id INTEGER PRIMARY KEY AUTOINCREMENT);"
            "INSERT INTO item DEFAULT VALUES;"
        )
        fields = SchemaExporter().read(self.connection)
        self.assertEqual(fields["autoincrement_tables"], ("item",))
        self.assertEqual(fields["seeded_tables"], ("item", "sqlite_sequence"))
        self.assertEqual(
            {item.name: item.rows for item in fields["counts"]},
            {
                "alembic_version": 1,
                "child": 0,
                "item": 1,
                "parent": 0,
                "sqlite_sequence": 1,
            },
        )
        (key,) = fields["foreign_keys"]
        self.assertEqual(key.child_table, "child")
        self.assertEqual(key.child_columns, ("x", "y"))
        self.assertEqual(key.parent_table, "parent")
        self.assertEqual(key.parent_columns, ("a", "b"))

    def test_foreign_key_violation_refused(self):
        self.connection.executescript(
            "CREATE TABLE parent(id INTEGER PRIMARY KEY);"
            "CREATE TABLE child(parent_id INTEGER REFERENCES parent(id));"
            "INSERT INTO child VALUES(1);"
        )
        with self.assertRaises(CatalogFailure) as caught:
            SchemaExporter().read(self.connection)
        self.assertEqual(caught.exception.code, "foreign_key_violation")

    def test_integrity_failure_stops_before_schema_export(self):
        connection = mock.MagicMock()
        connection.execute.return_value.fetchall.return_value = [("corrupt",)]
        with self.assertRaises(CatalogFailure) as caught:
            SchemaExporter().read(connection)
        self.assertEqual(caught.exception.code, "integrity_failed")
        connection.execute.assert_called_once_with("PRAGMA integrity_check")

    def test_wrong_extra_and_missing_versions_refused(self):
        for rows in ((), ("wrong",), (NATIVE_MIGRATION_HEAD, NATIVE_MIGRATION_HEAD)):
            with self.subTest(rows=rows):
                self.connection.execute("DELETE FROM alembic_version")
                self.connection.executemany(
                    "INSERT INTO alembic_version VALUES (?)", ((row,) for row in rows)
                )
                with self.assertRaises(CatalogFailure) as caught:
                    SchemaExporter().read(self.connection)
                self.assertEqual(caught.exception.code, "version_mismatch")

    def test_exported_seeded_schema_reaches_real_core_classification_refusal(self):
        # Supported membership names, deliberately tiny synthetic columns/rows.
        # This verifies export-to-core integration, not the native schema.
        for table in sorted(OPERATIONAL_TABLES | IDENTITY_TABLES):
            if table == "flow":
                continue
            columns = (
                "id INTEGER, auth_settings TEXT"
                if table == "folder"
                else "id INTEGER PRIMARY KEY"
            )
            self.connection.execute(f'CREATE TABLE "{table}" ({columns})')
        self.connection.execute(
            "CREATE TABLE flow(id INTEGER, user_id INTEGER, "
            'FOREIGN KEY(user_id) REFERENCES "user"(id), '
            'FOREIGN KEY(user_id) REFERENCES "user"(id))'
        )
        self.connection.execute("INSERT INTO flow VALUES(1, NULL)")
        fields = SchemaExporter().read(self.connection)
        first_key, second_key = fields["foreign_keys"]
        self.assertEqual(first_key, second_key)
        candidate = CatalogCandidate.model_validate(
            {**Fixtures.candidate().model_dump(), **fields}
        )
        sealed = SealedCatalog(
            version=1,
            complete=True,
            image_id=IMAGE,
            manifest_sha256="b" * 64,
            candidate=candidate,
        )
        driver = CatalogVariantDriver(StdoutGuard(), "baseline", sealed)
        with mock.patch(
            "catalog.variants.sqlite3.connect", return_value=self.connection
        ):
            self.assertEqual(
                driver.inspect(sealed.candidate), "secret_configuration_unclassified"
            )


class TestColdFiles(unittest.TestCase):
    """Filesystem shape refusals without opening any real database or sidecar."""

    def test_unknown_database_directory_entry_refuses_before_open(self):
        with (
            mock.patch.object(os, "listdir", return_value=["langflow.db", "other"]),
            mock.patch.object(os, "open") as opened,
        ):
            with self.assertRaises(CatalogFailure) as caught:
                NativeCatalogBootstrap(StdoutGuard()).header()
        self.assertEqual(caught.exception.code, "database_files_unknown")
        opened.assert_not_called()

    def test_invalid_header_refused_and_descriptor_closed(self):
        with (
            mock.patch.object(os, "listdir", return_value=["langflow.db"]),
            mock.patch.object(os, "open", return_value=7),
            mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
            mock.patch.object(
                os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG)
            ),
            mock.patch.object(os, "read", return_value=b"invalid"),
            mock.patch.object(os, "close") as closed,
        ):
            with self.assertRaises(CatalogFailure) as caught:
                NativeCatalogBootstrap(StdoutGuard()).header()
        self.assertEqual(caught.exception.code, "header_invalid")
        closed.assert_called_once_with(7)

    def test_non_regular_sidecar_refused(self):
        with mock.patch.object(
            os, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR)
        ):
            with self.assertRaises(CatalogFailure) as caught:
                NativeCatalogBootstrap.sidecars()
        self.assertEqual(caught.exception.code, "sidecar_not_regular")


class TestNativeChildReceipt(unittest.TestCase):
    """Fake every pipe/file/process/poll/guard call; no native, /proc or real FD use.

    Descriptors: pipe (11, 12), receipt duplicate 20, capture 21, RECEIPT_FD 3.
    """

    RECEIPT = 20
    OK = b'{"status":"ok","code":null}'

    def setUp(self):
        self.events = []

    def child_receipt(
        self,
        reads,
        code=0,
        timeout=False,
        kill_wait_expires=False,
        guard_error=None,
        namespace_error=None,
        polls=None,
        clock=None,
    ):
        """Run `run_child` with fakes; record ordering in `self.events`."""
        child = mock.Mock()
        if timeout:
            child.wait.side_effect = [
                subprocess.TimeoutExpired("child", 1),
                subprocess.TimeoutExpired("child", 1) if kill_wait_expires else 0,
            ]
        else:
            child.wait.side_effect = lambda timeout: self.events.append("wait") or code
        quiescence = mock.Mock()
        quiescence.require_namespace.side_effect = namespace_error
        quiescence.return_value.require.side_effect = guard_error or (
            lambda: self.events.append("guard")
        )
        queue = list(reads)

        def read(descriptor, size):
            self.events.append(("read", descriptor, size))
            value = queue.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value

        poller = mock.Mock()
        poller.poll.side_effect = polls or (lambda ms: [(self.RECEIPT, 1)])
        select_module = SimpleNamespace(poll=mock.Mock(return_value=poller), POLLIN=1)
        fcntl = SimpleNamespace(
            F_DUPFD_CLOEXEC=1, fcntl=mock.Mock(return_value=self.RECEIPT)
        )
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(sys.modules, {"fcntl": fcntl}))
            pipe = stack.enter_context(
                mock.patch.object(os, "pipe", return_value=(11, 12))
            )
            stack.enter_context(mock.patch.object(os, "open", return_value=21))
            for name in ("dup2", "set_inheritable"):
                stack.enter_context(mock.patch.object(os, name))
            blocking = stack.enter_context(
                mock.patch.object(os, "set_blocking", create=True)
            )
            self.close = stack.enter_context(mock.patch.object(os, "close"))
            stack.enter_context(mock.patch.object(os, "O_NOFOLLOW", 0, create=True))
            self.read = stack.enter_context(
                mock.patch.object(os, "read", side_effect=read)
            )
            stack.enter_context(
                mock.patch("catalog.bootstrap.ProcessQuiescence", quiescence)
            )
            stack.enter_context(mock.patch("catalog.bootstrap.select", select_module))
            if clock is not None:
                stack.enter_context(
                    mock.patch("catalog.bootstrap.time.monotonic", side_effect=clock)
                )
            spawn = stack.enter_context(
                mock.patch("catalog.bootstrap.subprocess.Popen", return_value=child)
            )
            try:
                NativeCatalogBootstrap(StdoutGuard()).run_child()
            finally:
                if namespace_error is not None:
                    pipe.assert_not_called()
                    spawn.assert_not_called()
                else:
                    self.assertTrue(spawn.call_args.kwargs["close_fds"])
                    self.assertEqual(spawn.call_args.kwargs["pass_fds"], (3,))
                    closed = [call.args[0] for call in self.close.call_args_list]
                    for descriptor in (self.RECEIPT, 12, 21, 3):
                        self.assertIn(descriptor, closed)
                    if "guard" in self.events:
                        blocking.assert_called_once_with(self.RECEIPT, False)

    def reads(self):
        return [event for event in self.events if isinstance(event, tuple)]

    def assert_code(self, expected_code, *arguments, **keywords):
        with self.assertRaises(CatalogFailure) as caught:
            self.child_receipt(*arguments, **keywords)
        self.assertEqual(caught.exception.code, expected_code)

    def test_success_guard_before_partial_reads_until_eof(self):
        self.child_receipt([self.OK[:5], self.OK[5:], b""])
        self.assertEqual(self.events[:2], ["wait", "guard"])
        self.assertEqual([event[1] for event in self.reads()], [self.RECEIPT] * 3)
        self.assertEqual(self.reads()[1][2], 4097 - 5)

    def test_nonzero_exit_with_ok_receipt_refused(self):
        self.assert_code("child_exit_invalid", [self.OK, b""], code=1)

    def test_failed_receipt_never_counts_as_success(self):
        for code in (0, 1, 137):
            with self.subTest(code=code):
                self.assert_code(
                    "initialize_failed",
                    [b'{"status":"failed","code":"initialize_failed"}', b""],
                    code,
                )

    def test_empty_and_malformed_receipts_refused(self):
        for data in (b"", b"{}"):
            with self.subTest(data=data):
                self.assert_code("receipt_invalid", [data, b""])

    def test_oversized_receipt_refused_even_with_nonzero_exit(self):
        for code in (0, 1):
            with self.subTest(code=code):
                self.assert_code("receipt_too_large", [b"x" * 4097], code)

    def test_guard_refusals_never_read_receipt(self):
        for error in (
            "proc_namespace_mismatch",
            "proc_visibility_unproven",
            "proc_listing_too_large",
            "descendant_present",
        ):
            with self.subTest(error=error):
                self.events = []
                self.assert_code(
                    error,
                    [self.OK, b""],
                    guard_error=CatalogFailure(CatalogPhase.COLD_STATE, error),
                )
                self.read.assert_not_called()

    def test_namespace_refused_before_spawn(self):
        self.assert_code(
            "proc_namespace_mismatch",
            [self.OK],
            namespace_error=CatalogFailure(
                CatalogPhase.COLD_STATE, "proc_namespace_mismatch"
            ),
        )
        self.read.assert_not_called()

    def test_no_readiness_times_out_without_read(self):
        self.assert_code("receipt_timeout", [self.OK], polls=lambda ms: [])
        self.read.assert_not_called()

    def test_no_progress_stops_at_deadline(self):
        self.assert_code(
            "receipt_timeout",
            [BlockingIOError(), BlockingIOError(), BlockingIOError()],
            clock=iter([0.0, 1.0, 4.0, 8.0, 12.0]),
        )
        self.assertEqual(len(self.reads()), 3)

    def test_read_error_refused(self):
        self.assert_code("receipt_read_failed", [OSError()])

    def test_child_timeout_kills_with_bounded_wait_and_never_reads(self):
        for expires in (False, True):
            with self.subTest(expires=expires):
                self.events = []
                self.assert_code(
                    "child_timeout", [], timeout=True, kill_wait_expires=expires
                )
                self.read.assert_not_called()
                self.assertNotIn("guard", self.events)


class TestProcessQuiescence(unittest.TestCase):
    """Guard parsing and ordering with fakes; no real /proc access."""

    PROC = b"40 35 0:5 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw\n"
    ROOT = b"35 0 0:30 / / ro,relatime master:1 - overlay overlay rw,lowerdir=a\n"
    KCORE = b"60 40 0:6 /null /proc/kcore rw,nosuid - tmpfs tmpfs rw,mode=755\n"

    def visibility(self, data):
        with mock.patch.object(ProcessQuiescence, "read_mountinfo", return_value=data):
            ProcessQuiescence().require_visibility()

    def assert_unproven(self, data):
        with self.assertRaises(CatalogFailure) as caught:
            self.visibility(data)
        self.assertEqual(caught.exception.code, "proc_visibility_unproven")

    def test_namespace_requires_pid_1_before_self_link(self):
        with (
            mock.patch.object(os, "getpid", return_value=7),
            mock.patch.object(os, "readlink") as readlink,
        ):
            with self.assertRaises(CatalogFailure) as caught:
                ProcessQuiescence.require_namespace()
        self.assertEqual(caught.exception.code, "proc_namespace_mismatch")
        readlink.assert_not_called()
        for link in ("7", OSError()):
            with (
                self.subTest(link=link),
                mock.patch.object(os, "getpid", return_value=1),
                mock.patch.object(os, "readlink", side_effect=[link]),
                self.assertRaises(CatalogFailure) as caught,
            ):
                ProcessQuiescence.require_namespace()
            self.assertEqual(caught.exception.code, "proc_namespace_mismatch")

    def test_unfiltered_proc_accepted(self):
        for proc in (
            self.PROC,
            self.PROC.replace(b"proc rw\n", b"proc rw,hidepid=0\n"),
            self.PROC.replace(b"proc rw\n", b"proc rw,hidepid=off\n"),
            self.PROC.replace(b"relatime -", b"relatime shared:3 -"),
        ):
            with self.subTest(proc=proc):
                self.visibility(self.ROOT + proc + self.KCORE)

    def test_complete_guard_accepts_only_parent_in_unfiltered_namespace(self):
        with (
            mock.patch.object(os, "getpid", return_value=1),
            mock.patch.object(os, "readlink", return_value="1"),
            mock.patch.object(
                ProcessQuiescence, "read_mountinfo", return_value=self.PROC
            ),
            mock.patch.object(
                os,
                "scandir",
                return_value=contextlib.nullcontext([SimpleNamespace(name="1")]),
            ),
        ):
            ProcessQuiescence().require()

    def test_filtered_or_unknown_superblock_options_refused(self):
        for option in (
            b"hidepid=2",
            b"hidepid=4",
            b"hidepid=invisible",
            b"hidepid=ptraceable",
            b"hidepid=1",
            b"subset=pid",
            b"gid=5",
            b"unknown",
        ):
            proc = self.PROC.replace(b"proc rw\n", b"proc rw," + option + b"\n")
            with self.subTest(option=option):
                self.assert_unproven(self.ROOT + proc)

    def test_wrong_missing_or_duplicate_proc_mount_refused(self):
        for data in (
            self.ROOT + self.KCORE,
            self.ROOT + self.PROC + self.PROC,
            self.ROOT + self.PROC.replace(b"- proc proc", b"- tmpfs tmpfs"),
            self.ROOT + self.PROC.replace(b"0:5 / /proc", b"0:5 /1 /proc"),
            self.ROOT + self.PROC.replace(b"relatime -", b"relatime,nosymfollow -"),
            self.ROOT + self.PROC.replace(b"relatime -", b"relatime weird:1 -"),
            self.ROOT + b"40 35 0:5 / /proc rw proc proc rw\n",
            self.ROOT + self.PROC.replace(b"proc proc rw", b"proc proc rw extra"),
            self.ROOT + b"\n" + self.PROC,
            b"40 35 0:5 / /pr\xffoc rw - proc proc rw\n",
        ):
            with self.subTest(data=data):
                self.assert_unproven(data)

    def mountinfo(self, chunks=None, error=None):
        with (
            mock.patch.object(os, "open", side_effect=error, return_value=9),
            mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
            mock.patch.object(os, "read", side_effect=chunks or [b""]),
            mock.patch.object(os, "close") as close,
        ):
            try:
                return ProcessQuiescence.read_mountinfo()
            finally:
                if error is None:
                    close.assert_called_once_with(9)

    def test_mountinfo_bounded_complete_and_readable(self):
        self.assertEqual(
            self.mountinfo([self.ROOT, self.PROC, b""]), self.ROOT + self.PROC
        )
        for keywords in (
            {"chunks": [b"x" * (64 * 1024) + b"\n"]},
            {"chunks": [self.PROC[:-1], b""]},
            {"chunks": [b""]},
            {"error": OSError()},
        ):
            with (
                self.subTest(keywords=keywords),
                self.assertRaises(CatalogFailure) as caught,
            ):
                self.mountinfo(**keywords)
            self.assertEqual(caught.exception.code, "proc_visibility_unproven")

    def alone(self, names=None, error=None):
        entries = [SimpleNamespace(name=name) for name in names or []]
        with mock.patch.object(
            os,
            "scandir",
            side_effect=error,
            return_value=contextlib.nullcontext(entries),
        ):
            ProcessQuiescence.require_alone()

    def test_only_pid_1_admitted(self):
        self.alone(["1", "self", "thread-self", "sys", "mounts"])
        for names, code in (
            (["1", "42"], "descendant_present"),
            (["self"], "descendant_present"),
            (["1"] + ["x"] * 4096, "proc_listing_too_large"),
        ):
            with self.subTest(code=code), self.assertRaises(CatalogFailure) as caught:
                self.alone(names)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(CatalogFailure) as caught:
            self.alone(error=OSError())
        self.assertEqual(caught.exception.code, "proc_visibility_unproven")

    def test_require_order_stops_before_listing(self):
        guard = ProcessQuiescence()
        refusal = CatalogFailure(CatalogPhase.COLD_STATE, "proc_visibility_unproven")
        for failing in ("require_namespace", "require_visibility"):
            namespace = refusal if failing == "require_namespace" else None
            with (
                self.subTest(failing=failing),
                mock.patch.object(
                    ProcessQuiescence, "require_namespace", side_effect=namespace
                ),
                mock.patch.object(
                    ProcessQuiescence, "require_visibility", side_effect=refusal
                ) as visibility,
                mock.patch.object(ProcessQuiescence, "require_alone") as alone,
                self.assertRaises(CatalogFailure),
            ):
                guard.require()
            alone.assert_not_called()
            if failing == "require_namespace":
                visibility.assert_not_called()


if __name__ == "__main__":
    unittest.main()
