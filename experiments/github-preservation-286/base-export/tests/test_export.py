"""R1B export checks with a fake ``Popen`` and a temporary workspace only.

No Docker, network, real client executable or real environment is used. These
are synthetic protocol checks, not real-workflow acceptance.
"""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import traceback
import unittest
from unittest import mock
import uuid

from pydantic import ValidationError

import export
from errors import BaseExportFailure
from export import ArchiveSink, BaseExport, DockerClient
from models import ExportBinding, ExportReceipt
from settings import (
    DOCKER_HOST,
    ENGINE_TEMPLATE,
    IMAGE_ID,
    IMAGE_TEMPLATE,
    R0_DIFF_IDS,
    REFERENCE,
)

CONTAINER_ID = "ab" * 32
NAME = "base-export-" + uuid.UUID(int=1).hex
ARCHIVE = b"synthetic-export-bytes-" * 512


class Response:
    """Scripted outcome for one fake docker CLI invocation."""

    def __init__(
        self,
        code=0,
        stdout=b"",
        block=False,
        fail=None,
        stuck=False,
        wait_timeout=False,
    ):
        """Exit code and stdout; or block until kill, raise ``fail``, or stay stuck.

        ``stuck`` ignores the kill and stays blocked until ``release`` is set by
        the test's cleanup, modelling a pump that cannot be confirmed stopped.
        """
        self.code = code
        self.stdout = stdout
        self.block = block
        self.fail = fail
        self.stuck = stuck
        self.wait_timeout = wait_timeout
        self.release = threading.Event()


class FakeStream:
    """Fake stdout: scripted chunks, a synthetic read error, or a block until killed."""

    def __init__(self, process, response):
        """Bind the owning fake process and its scripted response."""
        self.process = process
        self.response = response
        self.offset = 0

    def read(self, amount):
        """Return the next chunk, ``b""`` at end, or raise/block as scripted."""
        if self.response.fail is not None:
            raise self.response.fail
        if self.response.stuck:
            self.response.release.wait(10)
            return b""
        if self.response.block:
            self.process.killed.wait(5)
            return b""
        chunk = self.response.stdout[self.offset : self.offset + amount]
        self.offset += len(chunk)
        return chunk


class FakeProcess:
    """Owned fake CLI process; records kills, never runs anything."""

    def __init__(self, response):
        """Expose a fake stdout stream for the scripted response."""
        self.response = response
        self.killed = threading.Event()
        self.kill_calls = 0
        self.stdout = FakeStream(self, response)

    def wait(self, timeout=None):
        """Return the scripted code, or -9 once killed."""
        if self.response.wait_timeout and not self.killed.is_set():
            raise subprocess.TimeoutExpired(["SYNTHETIC-WAIT-ARGV"], timeout)
        return -9 if self.killed.is_set() else self.response.code

    def kill(self):
        """Record the kill and release any blocked read."""
        self.kill_calls += 1
        self.killed.set()


class ShortWriter:
    """File stand-in whose ``write`` accepts at most ``step`` bytes per call.

    ``step`` of 0 or ``None`` models invalid results. ``overreport`` explicitly
    models a writer claiming more bytes than supplied; normal short writes
    accept the smaller of the remaining bytes and the configured step.
    """

    def __init__(self, step, overreport=False):
        """Start with no written data."""
        self.step = step
        self.overreport = overreport
        self.data = bytearray()

    def write(self, view):
        """Append up to ``step`` bytes and return the scripted count."""
        if self.step is None or self.step == 0:
            return self.step
        if self.overreport:
            return self.step
        accepted = min(self.step, len(view))
        self.data += view[:accepted]
        return accepted


class FakeDocker:
    """``Popen`` stand-in routing by docker subcommand; unknown commands fail the test."""

    def __init__(self, responses):
        """Bind subcommand responses; record every call and process."""
        self.responses = responses
        self.calls = []
        self.processes = {}

    def __call__(self, argv, **kwargs):
        """Record argv/kwargs and return a fake process for a scripted subcommand."""
        self.calls.append((list(argv), kwargs))
        command = self.command(argv)
        if command not in self.responses:
            raise AssertionError("unscripted docker command")
        process = FakeProcess(self.responses[command])
        self.processes[command] = process
        return process

    @classmethod
    def command(cls, argv):
        """Subcommand after the fixed five-element client/config/host prefix."""
        first = argv[5]
        return f"{first} {argv[6]}" if first in ("image", "container") else first

    def commands(self):
        """Ordered subcommands invoked."""
        return [self.command(argv) for argv, _ in self.calls]


class ExportFixture:
    """Temporary root with a synthetic client file, binding, fake Docker and environment."""

    ENVIRONMENT = {
        "SYSTEMROOT": r"C:\Windows",
        "WINDIR": r"C:\Windows",
        "DOCKER_HOST": "tcp://synthetic.invalid:2375",
        "DOCKER_CONFIG": r"C:\synthetic-docker-config",
        "HTTPS_PROXY": "http://synthetic.invalid",
        "USERPROFILE": r"C:\Users\synthetic",
        "PATH": r"C:\synthetic-path",
    }

    def __init__(self):
        """Prepare good scripted responses; nothing is patched until entered."""
        self._temporary = TemporaryDirectory(prefix="base-export-test-")
        # Resolved so platform temp-dir symlinks (e.g. macOS /var) don't trip the
        # workspace link check; the check itself is exercised unchanged.
        self.root = Path(self._temporary.name).resolve()
        self.client = Path(self.root, "docker.exe")
        self.client.write_bytes(b"synthetic-nonexecutable-client")
        # Test seam: the production Literal client hash cannot match a synthetic
        # file, so this copy substitutes the computed hash without other changes.
        self.binding = ExportBinding(client_path=str(self.client)).model_copy(
            update={
                "client_sha256": hashlib.sha256(self.client.read_bytes()).hexdigest()
            }
        )
        self.workspace = Path(self.root, "run")
        self.engine = {
            "server_version": "29.10.1",
            "os": "linux",
            "architecture": "x86_64",
            "storage_driver": "overlayfs",
            "docker_desktop": True,
            "containerd_snapshotter": True,
            "http_proxy_known": True,
            "https_proxy_known": True,
            "no_proxy_known": True,
            "mirror_present": False,
        }
        self.image = {
            "id": IMAGE_ID,
            "os": "linux",
            "architecture": "amd64",
            "diff_ids": list(R0_DIFF_IDS),
            "volumes_present": False,
            "pinned_digest_present": True,
        }
        self.container = {
            "id": CONTAINER_ID,
            "name": "/" + NAME,
            "image": IMAGE_ID,
            "status": "created",
            "running": False,
            "started_at": "0001-01-01T00:00:00Z",
            "network": "none",
            "mounts_present": False,
            "binds_present": False,
            "tmpfs_present": False,
            "ports_present": False,
            "devices_present": False,
            "cap_add_present": False,
            "privileged": False,
            "read_only": True,
            "user": "65532:65532",
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges"],
            "entrypoint": ["/nonexistent"],
            "own_label": True,
        }
        self.overrides = {}
        self.stack = ExitStack()

    def responses(self):
        """Current scripted responses, with per-test overrides applied."""
        responses = {
            "info": Response(stdout=json.dumps(self.engine).encode()),
            "image inspect": Response(stdout=json.dumps(self.image).encode()),
            "create": Response(stdout=CONTAINER_ID.encode() + b"\n"),
            "container inspect": Response(stdout=json.dumps(self.container).encode()),
            "export": Response(stdout=ARCHIVE),
            "rm": Response(stdout=CONTAINER_ID.encode() + b"\n"),
        }
        responses.update(self.overrides)
        return responses

    def __enter__(self):
        """Replace the environment object (never copied from the real one)."""
        self.stack.enter_context(
            mock.patch.object(export.os, "environ", dict(self.ENVIRONMENT))
        )
        return self

    def __exit__(self, *details):
        """Restore patches and remove the temporary root."""
        self.stack.close()
        self._temporary.cleanup()

    def run(self):
        """Run one export against fresh fakes; return (receipt, fake docker)."""
        docker = FakeDocker(self.responses())
        exporter = BaseExport(
            self.binding,
            self.workspace,
            popen=docker,
            identifier=mock.Mock(return_value=uuid.UUID(int=1)),
        )
        return exporter.run(), docker


class LifecycleTests(unittest.TestCase):
    def test_normal_lifecycle_exports_hashes_and_removes_owned_container(self):
        with ExportFixture() as fixture:
            receipt, docker = fixture.run()
            self.assertEqual(receipt.outcome, "exported")
            self.assertEqual(
                docker.commands(),
                [
                    "info",
                    "image inspect",
                    "create",
                    "container inspect",
                    "export",
                    "rm",
                ],
            )
            for argv, kwargs in docker.calls:
                self.assertEqual(
                    argv[:5],
                    [
                        str(fixture.client),
                        "--config",
                        str(Path(fixture.workspace, "docker-config")),
                        "--host",
                        DOCKER_HOST,
                    ],
                )
                self.assertNotIn(argv[5], ("start", "run", "exec", "pull", "build"))
                self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
                self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
                self.assertFalse(kwargs["shell"])
                environment = kwargs["env"]
                if export.os.name == "nt":
                    self.assertEqual(
                        set(environment), {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
                    )
                self.assertNotIn("synthetic.invalid", json.dumps(environment))
            create = docker.calls[2][0][5:]
            self.assertEqual(
                create,
                [
                    "create",
                    "--platform",
                    "linux/amd64",
                    "--pull",
                    "never",
                    "--network",
                    "none",
                    "--read-only",
                    "--user",
                    "65532:65532",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges",
                    "--entrypoint",
                    "/nonexistent",
                    "--name",
                    NAME,
                    "--label",
                    f"laomedo.base-export={NAME}",
                    REFERENCE,
                ],
            )
            self.assertEqual(
                docker.calls[0][0][5:], ["info", "--format", ENGINE_TEMPLATE]
            )
            self.assertEqual(
                docker.calls[1][0][5:],
                ["image", "inspect", "--format", IMAGE_TEMPLATE, REFERENCE],
            )
            self.assertIn(f'"{NAME}"', docker.calls[3][0][-2])
            self.assertEqual(docker.calls[3][0][-1], CONTAINER_ID)
            self.assertEqual(docker.calls[4][0][5:], ["export", CONTAINER_ID])
            self.assertEqual(docker.calls[5][0][5:], ["rm", CONTAINER_ID])
            archive = (Path(fixture.workspace, "rootfs.tar")).read_bytes()
            self.assertEqual(archive, ARCHIVE)
            self.assertEqual(
                receipt.archive_sha256, hashlib.sha256(ARCHIVE).hexdigest()
            )
            self.assertEqual(receipt.archive_bytes, len(ARCHIVE))
            self.assertFalse((Path(fixture.workspace, "rootfs.tar.partial")).exists())
            self.assertEqual(receipt.cleanup, "removed")
            stored = ExportReceipt.model_validate_json(
                (Path(fixture.workspace, "receipt.json")).read_bytes()
            )
            self.assertEqual(stored, receipt)
            self.assertNotIn(
                str(fixture.root), (Path(fixture.workspace, "receipt.json")).read_text()
            )

    def test_trust_fact_mismatch_refuses_before_create(self):
        cases = (
            ("engine", "server_version", "27.3.2", "engine_unqualified"),
            ("engine", "storage_driver", "overlay2", "engine_unqualified"),
            ("engine", "docker_desktop", False, "engine_unqualified"),
            ("engine", "containerd_snapshotter", False, "engine_unqualified"),
            ("engine", "http_proxy_known", False, "engine_unqualified"),
            ("engine", "no_proxy_known", False, "engine_unqualified"),
            ("engine", "mirror_present", True, "engine_unqualified"),
            ("image", "id", "sha256:" + "0" * 64, "image_unbound"),
            ("image", "diff_ids", list(reversed(R0_DIFF_IDS)), "image_unbound"),
            ("image", "pinned_digest_present", False, "image_unbound"),
            ("image", "volumes_present", True, "image_unbound"),
        )
        for target, key, value, reason in cases:
            with self.subTest(key=key), ExportFixture() as fixture:
                getattr(fixture, target)[key] = value
                receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, reason)
                self.assertNotIn("create", docker.commands())
                self.assertEqual(receipt.cleanup, "not_created")
                self.assertFalse(
                    (Path(fixture.workspace, "rootfs.tar.partial")).exists()
                )

    def test_duplicate_key_template_output_refuses(self):
        with ExportFixture() as fixture:
            fixture.overrides["info"] = Response(
                stdout=json.dumps(fixture.engine).encode()[:-1]
                + b',"mirror_present":false}'
            )
            receipt, _ = fixture.run()
            self.assertEqual(receipt.reason, "engine_unqualified")

    def test_unhardened_owned_container_is_removed_without_export(self):
        cases = (
            ("status", "running"),
            ("running", True),
            ("started_at", "2026-12-06T00:00:00Z"),
            ("network", "bridge"),
            ("mounts_present", True),
            ("cap_add_present", True),
            ("read_only", False),
            ("entrypoint", ["/bin/sh"]),
        )
        for key, value in cases:
            with self.subTest(key=key), ExportFixture() as fixture:
                fixture.container[key] = value
                receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, "container_unhardened")
                self.assertNotIn("export", docker.commands())
                self.assertEqual(docker.commands()[-1], "rm")
                self.assertEqual(receipt.cleanup, "removed")

    def test_unproven_ownership_is_left_as_unresolved_candidate(self):
        for key, value in (
            ("own_label", False),
            ("name", "/someone-else"),
            ("id", "cd" * 32),
        ):
            with self.subTest(key=key), ExportFixture() as fixture:
                fixture.container[key] = value
                receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, "container_unowned")
                self.assertNotIn("rm", docker.commands())
                self.assertNotIn("export", docker.commands())
                self.assertEqual(receipt.cleanup, "unresolved_candidate")
                self.assertEqual(receipt.container_name, NAME)

    def test_ambiguous_create_never_inspects_or_removes(self):
        cases = (
            Response(code=1, stdout=CONTAINER_ID.encode() + b"\n"),
            Response(stdout=b"not-an-id\n"),
            Response(stdout=CONTAINER_ID.encode()),
            Response(block=True),
        )
        for response in cases:
            with (
                self.subTest(code=response.code, block=response.block),
                ExportFixture() as fixture,
            ):
                fixture.overrides["create"] = response
                with mock.patch("export.CREATE_TIMEOUT_SECONDS", 0.2):
                    receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, "create_unresolved")
                self.assertEqual(docker.commands()[-1], "create")
                self.assertIsNone(receipt.container_id)
                self.assertEqual(receipt.cleanup, "unresolved_candidate")


class ExportFailureTests(unittest.TestCase):
    def test_export_failures_keep_reason_and_remove_owned_container(self):
        cases = (
            ("nonzero", Response(code=1, stdout=ARCHIVE), "export_failed", False),
            ("empty", Response(stdout=b""), "export_failed", False),
            (
                "read_error",
                Response(fail=OSError("SYNTHETIC-READ-DETAIL")),
                "docker_output_failed",
                True,
            ),
            (
                "unexpected_read_exception",
                Response(fail=RuntimeError("SYNTHETIC-READ-DETAIL")),
                "docker_output_failed",
                True,
            ),
            (
                "non_bytes_read",
                Response(stdout="synthetic-text"),
                "docker_output_failed",
                True,
            ),
            ("timeout", Response(block=True), "docker_timeout", True),
            ("oversize", Response(stdout=ARCHIVE), "docker_output_too_large", True),
        )
        for name, response, reason, killed in cases:
            with (
                self.subTest(case=name),
                ExportFixture() as fixture,
                ExitStack() as patches,
            ):
                fixture.overrides["export"] = response
                patches.enter_context(mock.patch("export.EXPORT_TIMEOUT_SECONDS", 0.2))
                if name == "oversize":
                    patches.enter_context(mock.patch("export.EXPORT_BYTES_MAX", 100))
                receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, reason)
                self.assertFalse(receipt.archive_complete)
                self.assertIsNone(receipt.archive_sha256)
                self.assertEqual(docker.commands()[-1], "rm")
                self.assertEqual(receipt.cleanup, "removed")
                self.assertFalse((Path(fixture.workspace, "rootfs.tar")).exists())
                self.assertTrue(
                    (Path(fixture.workspace, "rootfs.tar.partial")).exists()
                )
                self.assertEqual(docker.processes["export"].kill_calls, int(killed))
                self.assertNotIn(
                    "SYNTHETIC", (Path(fixture.workspace, "receipt.json")).read_text()
                )

    def test_unconfirmed_pump_after_kill_never_yields_an_archive(self):
        with ExportFixture() as fixture, ExitStack() as patches:
            response = Response(stuck=True)
            self.addCleanup(response.release.set)
            fixture.overrides["export"] = response
            patches.enter_context(mock.patch("export.EXPORT_TIMEOUT_SECONDS", 0.2))
            patches.enter_context(mock.patch("export.KILL_WAIT_SECONDS", 0.2))
            receipt, docker = fixture.run()
            self.assertEqual(receipt.reason, "stream_unconfirmed")
            self.assertEqual(docker.processes["export"].kill_calls, 1)
            self.assertFalse(receipt.archive_complete)
            self.assertFalse((Path(fixture.workspace, "rootfs.tar")).exists())
            self.assertEqual(receipt.cleanup, "removed")

    def test_cleanup_failure_never_replaces_original_failure(self):
        with ExportFixture() as fixture:
            fixture.overrides["export"] = Response(code=1)
            fixture.overrides["rm"] = Response(code=1)
            receipt, _ = fixture.run()
            self.assertEqual(receipt.reason, "export_failed")
            self.assertEqual(receipt.cleanup, "remove_failed")

    def test_cleanup_failure_after_complete_export_fails_but_keeps_archive_facts(self):
        for rm in (Response(code=1), Response(fail=RuntimeError("SYNTHETIC-RM"))):
            with self.subTest(code=rm.code), ExportFixture() as fixture:
                fixture.overrides["rm"] = rm
                receipt, _ = fixture.run()
                self.assertEqual(receipt.outcome, "failed")
                self.assertEqual(receipt.reason, "cleanup_failed")
                self.assertEqual(receipt.cleanup, "remove_failed")
                self.assertTrue(receipt.archive_complete)
                self.assertEqual(
                    receipt.archive_sha256, hashlib.sha256(ARCHIVE).hexdigest()
                )
                self.assertEqual(receipt.archive_bytes, len(ARCHIVE))
                self.assertEqual(
                    Path(fixture.workspace, "rootfs.tar").read_bytes(), ARCHIVE
                )


class SinkTests(unittest.TestCase):
    def test_short_writes_are_completed_before_hashing(self):
        handle = ShortWriter(step=7)
        sink = ArchiveSink(handle)
        sink(ARCHIVE)
        self.assertEqual(bytes(handle.data), ARCHIVE)
        self.assertEqual(sink.digest.hexdigest(), hashlib.sha256(ARCHIVE).hexdigest())

    def test_zero_or_invalid_write_refuses_without_hashing(self):
        for step in (0, None, 10**9):
            with self.subTest(step=step):
                sink = ArchiveSink(ShortWriter(step=step, overreport=step == 10**9))
                with self.assertRaises(OSError):
                    sink(ARCHIVE)
                self.assertEqual(
                    sink.digest.hexdigest(), hashlib.sha256(b"").hexdigest()
                )


class BoundaryTests(unittest.TestCase):
    def test_wait_timeout_suppresses_transport_context_in_traceback(self):
        """The stable failure remains visible without the original transport argv."""
        with ExportFixture() as fixture:
            docker = FakeDocker({"info": Response(wait_timeout=True)})
            client = DockerClient(
                fixture.binding,
                Path(fixture.root, "docker-config"),
                Path(fixture.root, "tmp"),
                popen=docker,
            )
            with self.assertRaises(BaseExportFailure) as caught:
                client.capture(["info"], 0.2)
            self.assertEqual(caught.exception.reason, "docker_timeout")
            self.assertTrue(caught.exception.__suppress_context__)
            self.assertNotIn(
                "SYNTHETIC-WAIT-ARGV",
                "".join(traceback.format_exception(caught.exception)),
            )
            self.assertEqual(docker.processes["info"].kill_calls, 1)

    def test_existing_workspace_refuses_without_any_effect(self):
        with ExportFixture() as fixture:
            fixture.workspace.mkdir()
            marker = Path(fixture.workspace, "scope.json")
            marker.write_bytes(b"synthetic-existing-marker")
            docker = FakeDocker({})
            exporter = BaseExport(fixture.binding, fixture.workspace, popen=docker)
            with self.assertRaises(BaseExportFailure) as caught:
                exporter.run()
            self.assertEqual(caught.exception.reason, "workspace_exists")
            self.assertEqual(docker.calls, [])
            self.assertEqual(marker.read_bytes(), b"synthetic-existing-marker")
            self.assertEqual(
                sorted(p.name for p in fixture.workspace.iterdir()), ["scope.json"]
            )

    def test_client_hash_mismatch_refuses_before_any_docker_call(self):
        with ExportFixture() as fixture:
            fixture.client.write_bytes(b"synthetic-replaced-client")
            receipt, docker = fixture.run()
            self.assertEqual(receipt.reason, "client_unbound")
            self.assertEqual(docker.calls, [])
            self.assertEqual(receipt.cleanup, "not_created")

    def test_constructor_performs_no_effects(self):
        with ExportFixture() as fixture:
            docker = FakeDocker({})
            BaseExport(fixture.binding, fixture.workspace, popen=docker)
            self.assertEqual(docker.calls, [])
            self.assertFalse(fixture.workspace.exists())

    def test_relative_workspace_refuses_before_any_filesystem_effect(self):
        with ExportFixture() as fixture:
            docker = FakeDocker({})
            exporter = BaseExport(
                fixture.binding, Path("synthetic-relative-run"), popen=docker
            )
            with mock.patch.object(Path, "mkdir") as mkdir:
                with self.assertRaises(BaseExportFailure) as caught:
                    exporter.run()
            self.assertEqual(caught.exception.reason, "workspace_unsafe")
            mkdir.assert_not_called()
            self.assertEqual(docker.calls, [])

    def test_binding_accepts_only_client_path_and_fixed_facts(self):
        with ExportFixture() as fixture:
            good = {"client_path": str(fixture.client)}
            ExportBinding(**good)
            for change in (
                {"client_path": "docker.exe"},
                {"diff_ids": tuple(reversed(R0_DIFF_IDS))},
                {"http_proxy": "http.docker.internal:3128"},
                {"client_sha256": "0" * 64},
                {"image_id": "sha256:" + "0" * 64},
            ):
                with self.subTest(change=sorted(change)):
                    with self.assertRaises(ValidationError):
                        ExportBinding(**{**good, **change})


class ReceiptModelTests(unittest.TestCase):
    """Impossible receipt shapes refuse in the canonical model."""

    GOOD = {
        "outcome": "exported",
        "client_sha256": "0" * 64,
        "engine_qualified": True,
        "image_bound": True,
        "container_name": NAME,
        "container_id": CONTAINER_ID,
        "container_owned": True,
        "container_hardened": True,
        "archive_complete": True,
        "archive_sha256": "1" * 64,
        "archive_bytes": 10,
        "cleanup": "removed",
    }

    def test_success_requires_every_proof_and_removal(self):
        ExportReceipt(**self.GOOD)
        for change in (
            {"cleanup": "remove_failed"},
            {"reason": "export_failed"},
            {"engine_qualified": False},
            {"archive_complete": False, "archive_sha256": None, "archive_bytes": None},
        ):
            with self.subTest(change=sorted(change)):
                with self.assertRaises(ValidationError):
                    ExportReceipt(**{**self.GOOD, **change})

    def test_failed_receipt_may_keep_archive_but_not_impossible_shapes(self):
        failed = {**self.GOOD, "outcome": "failed"}
        ExportReceipt(
            **{**failed, "reason": "cleanup_failed", "cleanup": "remove_failed"}
        )
        for change in (
            {},
            {"reason": "not_a_registered_reason"},
            {"reason": "cleanup_failed"},
            {"reason": "export_failed", "archive_bytes": None},
            {"reason": "export_failed", "container_owned": False},
            {
                "reason": "create_unresolved",
                "cleanup": "not_created",
                "container_owned": False,
                "container_hardened": False,
                "archive_complete": False,
                "archive_sha256": None,
                "archive_bytes": None,
            },
        ):
            with self.subTest(change=sorted(change)):
                with self.assertRaises(ValidationError):
                    ExportReceipt(**{**failed, **change})


if __name__ == "__main__":
    unittest.main()
