"""Host-side wheel-builder checks with a fake ``Popen`` and temporary workspaces only.

No Docker, network, real client, real inputs or package code. Input/source
verification and base-export qualification are replaced by fakes in the run
tests; these are synthetic protocol checks, not real-workflow acceptance.
Run from `build-inputs/` with `../base-export` and `../native-catalog` on
`PYTHONPATH`.
"""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock
import uuid
import zipfile
from settings import R0_DIFF_IDS, REFERENCE
from builder.controller import InputFeeder, NativeWheelBuilder, OutputArchive
from builder.errors import BuilderFailure, ChildStop
from builder.models import (
    ArtifactPin,
    BuilderBinding,
    BuildReceipt,
    BuildTarget,
    SourceFile,
)
from builder.sources import SourceTree, TransferArchive
from builder.settings import (
    BUILD_STEPS,
    COMMAND,
    CONTAINER_USER,
    DOCKERFILE,
    ENTRYPOINT,
    MEMORY_BYTES,
    NANO_CPUS,
    PIDS_LIMIT,
    RECEIPT_BYTES_MAX,
    TMPFS_OPTIONS,
)

CONTAINER_ID = "ab" * 32
IMAGE = "sha256:" + "cd" * 32
NAME = "native-builder-" + uuid.UUID(int=1).hex
ENVIRONMENT = {"SYSTEMROOT": "C:\\Windows", "WINDIR": "C:\\Windows"}


class Response:
    """Scripted outcome of one fake docker CLI call."""

    def __init__(self, code=0, stdout=b"", block=False, effect=None):
        """Exit code and stdout; or block until killed; `effect(argv)` runs at spawn."""
        self.code = code
        self.stdout = stdout
        self.block = block
        self.effect = effect


class FakeStdin:
    """Fake stdin pipe; `limit` caps bytes per write (0 means no progress)."""

    def __init__(self, limit=None):
        """Record writes; no I/O."""
        self.limit = limit
        self.data = bytearray()
        self.closed = False

    def write(self, view):
        """Accept up to `limit` bytes of `view`."""
        count = len(view) if self.limit is None else min(self.limit, len(view))
        self.data.extend(bytes(view[:count]))
        return count

    def flush(self):
        """No-op."""

    def close(self):
        """Mark closed."""
        self.closed = True


class FakeProcess:
    """Owned fake CLI process; never runs anything."""

    def __init__(self, response):
        """Bind the scripted response."""
        self.response = response
        self.killed = threading.Event()
        self.stdin = FakeStdin()
        self.offset = 0
        self.stdout = self

    def read(self, amount):
        """Scripted stdout; a blocking response ends only when killed."""
        if self.response.block:
            self.killed.wait(5)
            return b""
        chunk = self.response.stdout[self.offset : self.offset + amount]
        self.offset += len(chunk)
        return chunk

    def wait(self, timeout=None):
        """Return the scripted code."""
        return self.response.code

    def kill(self):
        """Record the kill."""
        self.killed.set()


class Clock:
    """Settable monotonic clock."""

    def __init__(self):
        """Start at zero."""
        self.now = 0.0

    def __call__(self):
        """Current fake time."""
        return self.now


class FakeDocker:
    """Fake `Popen` dispatching on the docker subcommand after the fixed prefix."""

    def __init__(self, responses):
        """Map subcommand to a Response; record every call."""
        self.responses = responses
        self.calls = []
        self.processes = []

    def __call__(self, argv, **kwargs):
        """Spawn one fake process; refuse any shell use."""
        assert kwargs["shell"] is False
        self.calls.append(argv[5:])
        response = self.responses[argv[5]]
        if response.effect is not None:
            response.effect(argv)
        process = FakeProcess(response)
        self.processes.append((argv[5], process))
        return process

    def commands(self):
        """Ordered subcommands."""
        return [call[0] for call in self.calls]


class BuilderFixtures:
    """Synthetic builder-protocol records, archives and fake effects."""

    @staticmethod
    def container_facts(**changes):
        """Fully hardened, owned inspect projection, with overrides."""
        facts = {
            "id": CONTAINER_ID,
            "name": "/" + NAME,
            "image": IMAGE,
            "status": "created",
            "running": False,
            "started_at": "0001-01-01T00:00:00Z",
            "network": "none",
            "log_driver": "none",
            "mounts_present": False,
            "binds_present": False,
            "ports_present": False,
            "devices_present": False,
            "cap_add_present": False,
            "privileged": False,
            "read_only": True,
            "user": CONTAINER_USER,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges"],
            "pids_limit": PIDS_LIMIT,
            "memory": MEMORY_BYTES,
            "memory_swap": MEMORY_BYTES,
            "nano_cpus": NANO_CPUS,
            "tmpfs": {"/out": TMPFS_OPTIONS},
            "working_dir": "/",
            "entrypoint": [ENTRYPOINT],
            "cmd": list(COMMAND),
            "open_stdin": False,
            "tty": False,
            "own_label": True,
        }
        facts.update(changes)
        return json.dumps(facts).encode()

    @staticmethod
    def image_facts(**changes):
        """Derived image projection: R0 prefix plus five COPY layers."""
        facts = {
            "id": IMAGE,
            "os": "linux",
            "architecture": "amd64",
            "diff_ids": list(R0_DIFF_IDS) + ["sha256:" + f"{n:064x}" for n in range(5)],
            "volumes_present": False,
        }
        facts.update(changes)
        return json.dumps(facts).encode()

    @staticmethod
    def wheel_bytes(target: BuildTarget, version=None) -> bytes:
        """A minimal pure wheel for one target."""
        info = target.wheel_prefix[:-1] + ".dist-info"
        buffer = io.BytesIO()
        files = {
            "module.py": b"",
            f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {target.dist}\nVersion: {version or target.version}\n\n".encode(),
            f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        rows = [
            f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}"
            for name, data in files.items()
        ]
        files[f"{info}/RECORD"] = ("\n".join(rows) + f"\n{info}/RECORD,,\n").encode()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        return buffer.getvalue()

    @staticmethod
    def tar_bytes(members):
        """USTAR tar of (name, bytes) members."""
        buffer = io.BytesIO()
        with tarfile.open(
            fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT
        ) as archive:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    @staticmethod
    def child_output(wheels=None, outcome="built", tamper=None):
        """Child result tar: receipt plus the eight synthetic wheels (or a variant)."""
        targets = BuildTarget.fixed()
        if wheels is None:
            wheels = {
                t.key: (
                    t.wheel_prefix + "py3-none-any.whl",
                    BuilderFixtures.wheel_bytes(t),
                )
                for t in targets
            }
        reported = [
            {
                "key": key,
                "filename": name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
            for key, (name, data) in wheels.items()
        ]
        receipt = {
            "schema_version": 1,
            "outcome": outcome,
            "reason": None if outcome == "built" else "step_failed",
            "backends": (
                sorted(pin.name for pin in ArtifactPin.fixed() if pin.role == "backend")
                if outcome == "built"
                else []
            ),
            "steps": (
                [
                    {"step": step, "exit_code": 0, "timed_out": False}
                    for step in BUILD_STEPS
                ]
                if outcome == "built"
                else [{"step": "venv", "exit_code": 1, "timed_out": False}]
            ),
            "wheels": reported if outcome == "built" else [],
        }
        members = [("receipt.json", json.dumps(receipt).encode())]
        for key, (name, data) in wheels.items():
            members.append((f"wheels/{name}", tamper(key, data) if tamper else data))
        members.append(("logs/venv.log", b"ok\n"))
        return BuilderFixtures.tar_bytes(members)

    @staticmethod
    def write_iid(argv):
        """Fake build effect: write the iidfile named in argv."""
        Path(argv[argv.index("--iidfile") + 1]).write_bytes(
            (IMAGE + "\n").encode("ascii")
        )

    @staticmethod
    def fake_transfer(self):
        """Stand-in for real input/source verification: a small owned context file."""
        data = b"context" * 200
        Path(self.workspace, "transfer.tar").write_bytes(data)
        self.inputs_verified = self.sources_verified = True
        self.manifests = ("a" * 64, "b" * 64)
        self.transfer = (hashlib.sha256(data).hexdigest(), len(data))

    @staticmethod
    def fake_qualify(self):
        """Stand-in for the base-export qualification (tested in base-export)."""
        self.engine_qualified = True


class HostCase(unittest.TestCase):
    """Shared temp workspace and fake docker."""

    def setUp(self):
        """Temp dir, binding, default fully successful responses."""
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.binding = BuilderBinding(
            client_path=str(Path(root, "docker.exe")),
            input_directory=str(Path(root, "in")),
            native_source=str(Path(root, "n")),
            native_manifest=str(Path(root, "n.json")),
            core_source=str(Path(root, "c")),
            core_manifest=str(Path(root, "c.json")),
        )
        self.workspace = Path(root, "work")
        self.clock = Clock()
        self.responses = {
            "build": Response(stdout=b"#1 DONE\n", effect=BuilderFixtures.write_iid),
            "image": Response(stdout=BuilderFixtures.image_facts()),
            "create": Response(stdout=(CONTAINER_ID + "\n").encode()),
            "container": Response(stdout=BuilderFixtures.container_facts()),
            "start": Response(stdout=BuilderFixtures.child_output()),
            "rm": Response(stdout=(CONTAINER_ID + "\n").encode()),
        }
        self.docker = FakeDocker(self.responses)
        for patcher in (
            mock.patch.object(
                NativeWheelBuilder, "_prepare_transfer", BuilderFixtures.fake_transfer
            ),
            mock.patch.object(
                NativeWheelBuilder, "_qualify", BuilderFixtures.fake_qualify
            ),
            mock.patch.dict(os.environ, ENVIRONMENT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def builder(self):
        """A builder bound to the fakes."""
        return NativeWheelBuilder(
            self.binding,
            self.workspace,
            popen=self.docker,
            clock=self.clock,
            identifier=lambda: uuid.UUID(int=1),
        )


class ConstructionAndContextTests(HostCase):
    """Effect-free construction and the COPY-only context."""

    def test_constructor_performs_no_io(self):
        """Constructing spawns nothing and creates no workspace."""
        self.builder()
        self.assertEqual(self.docker.calls, [])
        self.assertFalse(self.workspace.exists())

    def test_dockerfile_is_copy_only_from_pinned_base(self):
        """FROM the exact reference, then only COPY into /in; no RUN, syntax or secrets."""
        lines = DOCKERFILE.splitlines()
        self.assertEqual(lines[0], f"FROM {REFERENCE}")
        self.assertTrue(
            all((line.startswith("COPY ") and " /in/" in line for line in lines[1:]))
        )
        self.assertNotIn("RUN", DOCKERFILE)
        self.assertNotIn("#", DOCKERFILE)
        arguments = self.builder().build_arguments()
        self.assertIn("--pull=false", arguments)
        self.assertEqual(arguments[arguments.index("--network") + 1], "none")
        self.assertEqual(arguments[-1], "-")
        self.assertFalse(
            {"--secret", "--build-arg", "--ssh", "--push"} & set(arguments)
        )

    def test_child_stop_reasons_are_closed(self):
        """ChildStop accepts only registered reasons; no host reason leaks in."""
        self.assertEqual(ChildStop("step_failed").args, ("step_failed",))
        with self.assertRaises(ValueError):
            ChildStop("cleanup_failed")


class RunTests(HostCase):
    """Whole host runs against scripted docker responses."""

    def test_success_builds_eight_verified_wheels(self):
        """Exact context fed to build; derived image created; eight wheels; removed."""
        receipt = self.builder().run()
        self.assertEqual(
            (receipt.outcome, receipt.reason, receipt.cleanup),
            ("built", None, "removed"),
        )
        self.assertEqual(receipt.builder_image_id, IMAGE)
        self.assertEqual(len(receipt.wheels), 8)
        self.assertEqual(
            self.docker.commands(),
            ["build", "image", "create", "container", "start", "rm"],
        )
        build = dict(self.docker.processes)["build"]
        self.assertEqual(
            bytes(build.stdin.data), Path(self.workspace, "transfer.tar").read_bytes()
        )
        create = self.docker.calls[2]
        self.assertEqual(create[create.index("--log-driver") + 1], "none")
        self.assertIn(IMAGE, create)
        self.assertNotIn("--interactive", create)
        self.assertNotIn("--interactive", self.docker.calls[4])
        self.assertTrue(dict(self.docker.processes)["start"].stdin.closed)
        self.assertEqual(len(list(Path(self.workspace, "wheels").iterdir())), 8)

    def test_success_receipt_requires_retained_input_and_output_proofs(self):
        receipt = self.builder().run()
        for field in (
            "transfer_sha256",
            "native_manifest_sha256",
            "core_manifest_sha256",
            "output_sha256",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                BuildReceipt.model_validate({**receipt.model_dump(), field: None})

    def test_wrong_base_prefix_refuses_before_create(self):
        """A derived image not layered on R0 never becomes a container."""
        changed = (
            ["sha256:" + "00" * 32]
            + list(R0_DIFF_IDS[1:])
            + ["sha256:" + "11" * 32] * 5
        )
        self.responses["image"] = Response(
            stdout=BuilderFixtures.image_facts(diff_ids=changed)
        )
        receipt = self.builder().run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup), ("image_unbound", "not_created")
        )
        self.assertNotIn("create", self.docker.commands())

    def test_inspected_id_must_equal_iidfile(self):
        """An inspect Id differing from the iidfile ID refuses."""
        self.responses["image"] = Response(
            stdout=BuilderFixtures.image_facts(id="sha256:" + "ef" * 32)
        )
        receipt = self.builder().run()
        self.assertEqual(receipt.reason, "image_unbound")
        self.assertFalse(receipt.image_bound)

    def test_unowned_container_is_never_removed(self):
        """Foreign label: no start, no rm, cleanup is an unresolved candidate."""
        self.responses["container"] = Response(
            stdout=BuilderFixtures.container_facts(own_label=False)
        )
        receipt = self.builder().run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup),
            ("container_unowned", "unresolved_candidate"),
        )
        self.assertNotIn("start", self.docker.commands())
        self.assertNotIn("rm", self.docker.commands())

    def test_unhardened_container_refused_before_start(self):
        """Open stdin or wrong image: refused before start, owned ID removed."""
        for change in (
            {"open_stdin": True},
            {"image": "sha256:" + "ee" * 32},
            {"log_driver": "json-file"},
        ):
            with self.subTest(change=change):
                self.docker.calls.clear()
                self.workspace = Path(self.temp.name, "work-" + next(iter(change)))
                self.responses["container"] = Response(
                    stdout=BuilderFixtures.container_facts(**change)
                )
                receipt = self.builder().run()
                self.assertEqual(
                    (receipt.reason, receipt.cleanup),
                    ("container_unhardened", "removed"),
                )
                self.assertNotIn("start", self.docker.commands())
                self.assertEqual(self.docker.calls[-1], ["rm", "--force", CONTAINER_ID])

    def test_nonzero_child_exit_fails_without_wheels(self):
        """A failed child receipt with exit 2 is child_failed and persists no wheel."""
        self.responses["start"] = Response(
            code=2, stdout=BuilderFixtures.child_output(wheels={}, outcome="failed")
        )
        receipt = self.builder().run()
        self.assertEqual(
            (receipt.reason, receipt.child_outcome, receipt.wheels),
            ("child_failed", "failed", ()),
        )
        self.assertEqual(list(Path(self.workspace, "wheels").iterdir()), [])

    def test_start_timeout_kills_and_removes(self):
        """A run past its deadline is killed, reported run_timeout and still removed."""

        def expire(_argv):
            self.clock.now = 1000000000.0

        self.responses["start"] = Response(block=True, effect=expire)
        receipt = self.builder().run()
        self.assertEqual((receipt.reason, receipt.cleanup), ("run_timeout", "removed"))
        self.assertTrue(dict(self.docker.processes)["start"].killed.is_set())

    def test_missing_or_tampered_wheel_refuses(self):
        """Seven wheels, or bytes differing from the child report, are wheel_invalid."""
        targets = BuildTarget.fixed()
        seven = {
            t.key: (t.wheel_prefix + "py3-none-any.whl", BuilderFixtures.wheel_bytes(t))
            for t in targets[:7]
        }
        cases = {
            "missing": BuilderFixtures.child_output(wheels=seven),
            "tampered": BuilderFixtures.child_output(
                tamper=lambda key, data: data + b"x" if key == "lfx" else data
            ),
        }
        for label, output in cases.items():
            with self.subTest(label=label):
                self.workspace = Path(self.temp.name, "work-" + label)
                self.responses["start"] = Response(stdout=output)
                receipt = self.builder().run()
                self.assertEqual(receipt.outcome, "failed")
                self.assertIn(receipt.reason, ("wheel_invalid", "output_invalid"))
                self.assertEqual(receipt.wheels, ())

    def test_cleanup_failure_cannot_be_built(self):
        """Everything verified but rm fails: failed/cleanup_failed."""
        self.responses["rm"] = Response(code=1)
        receipt = self.builder().run()
        self.assertEqual(
            (receipt.outcome, receipt.reason, receipt.cleanup),
            ("failed", "cleanup_failed", "remove_failed"),
        )


class FeederAndArchiveTests(unittest.TestCase):
    """InputFeeder writes and OutputArchive refusals in isolation."""

    def test_feeder_handles_partial_and_no_progress_writes(self):
        """Partial writes complete the exact bytes; zero-progress fails; both close."""
        with TemporaryDirectory() as temp:
            source = Path(temp, "context.tar")
            source.write_bytes(bytes(range(256)) * 40)
            partial = FakeStdin(limit=7)
            feeder = InputFeeder(partial, source)
            feeder.feed()
            self.assertTrue(feeder.complete and partial.closed)
            self.assertEqual(bytes(partial.data), source.read_bytes())
            stalled = FakeStdin(limit=0)
            feeder = InputFeeder(stalled, source)
            feeder.feed()
            self.assertFalse(feeder.complete)
            self.assertTrue(feeder.failed and stalled.closed)
        empty = FakeStdin()
        feeder = InputFeeder(empty, None)
        feeder.feed()
        self.assertTrue(feeder.complete and empty.closed and (not empty.data))

    def test_output_archive_refusals(self):
        """Links, duplicates, truncation, oversize receipt and stray names refuse."""
        good = BuilderFixtures.tar_bytes([("receipt.json", b"{}")])
        link = io.BytesIO()
        with tarfile.open(
            fileobj=link, mode="w", format=tarfile.USTAR_FORMAT
        ) as archive:
            info = tarfile.TarInfo("receipt.json")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
        cases = {
            "link": link.getvalue(),
            "duplicate": BuilderFixtures.tar_bytes(
                [("receipt.json", b"{}"), ("receipt.json", b"{}")]
            ),
            "truncated": good[:1024],
            "oversize": BuilderFixtures.tar_bytes(
                [("receipt.json", b" " * (RECEIPT_BYTES_MAX + 1))]
            ),
            "stray": BuilderFixtures.tar_bytes([("../receipt.json", b"{}")]),
            "tail": good + b"\x01" * 512,
        }
        self.assertIn("receipt.json", OutputArchive(good).members())
        for label, data in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(BuilderFailure) as raised:
                    OutputArchive(data).members()
                self.assertEqual(raised.exception.reason, "output_invalid")


class SourceAndArtifactTests(unittest.TestCase):
    """Real local source verification and canonical wheel checks, without Docker."""

    def test_source_path_cannot_reset_windows_drive(self):
        for path in ("C:secret", "C:/secret", "../secret", "/secret"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                SourceFile(path=path, mode="100644", size=1, sha256="a" * 64)

    def test_source_hash_and_exact_file_set_are_enforced(self):
        with TemporaryDirectory() as temporary:
            parent = Path(temporary)
            source = parent / "source"
            source.mkdir()
            (source / "one.py").write_bytes(b"one")
            manifest = parent / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {
                        "revision": "f" * 40,
                        "files": [
                            {
                                "path": "one.py",
                                "mode": "100644",
                                "size": 3,
                                "sha256": hashlib.sha256(b"one").hexdigest(),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            tree = SourceTree(source, manifest, "f" * 40, "revision", "size", 1, 3)
            self.assertEqual(list(tree.verify(None))[0][1], b"one")
            (source / "one.py").write_bytes(b"two")
            with self.assertRaises(BuilderFailure):
                list(tree.verify(None))
            (source / "one.py").write_bytes(b"one")
            (source / "extra.py").write_bytes(b"extra")
            with self.assertRaises(BuilderFailure):
                list(tree.verify(None))

    def test_git_executable_mode_survives_context_creation(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary, "context.tar")
            with TransferArchive(path) as archive:
                archive.add("native/script.sh", b"public source", mode=493)
            with tarfile.open(path) as archive:
                self.assertEqual(archive.getmember("native/script.sh").mode, 493)

    def test_self_consistent_outer_digest_cannot_hide_bad_record(self):
        target = BuildTarget.fixed()[0]
        original = BuilderFixtures.wheel_bytes(target)
        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(original)) as source,
            zipfile.ZipFile(buffer, "w") as output,
        ):
            for name in source.namelist():
                output.writestr(
                    name, b"changed" if name == "module.py" else source.read(name)
                )
        with self.assertRaises(BuilderFailure) as raised:
            OutputArchive.wheel(
                target, buffer.getvalue(), target.wheel_prefix + "py3-none-any.whl"
            )
        self.assertEqual(raised.exception.reason, "wheel_invalid")

    def test_child_cannot_claim_built_without_dependency_check(self):
        members = OutputArchive(BuilderFixtures.child_output()).members()
        receipt = json.loads(members["receipt.json"])
        for changed in (
            {
                **receipt,
                "steps": [
                    step for step in receipt["steps"] if step["step"] != "backend-check"
                ],
            },
            {**receipt, "backends": []},
        ):
            with self.subTest(fields=tuple(changed)), self.assertRaises(BuilderFailure):
                OutputArchive.receipt(json.dumps(changed).encode())


if __name__ == "__main__":
    unittest.main()
