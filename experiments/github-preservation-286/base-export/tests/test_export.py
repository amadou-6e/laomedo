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
import unittest
from unittest import mock
import uuid

from pydantic import ValidationError

import export
from errors import BaseExportFailure
from export import BaseExport
from models import ExportBinding, ExportReceipt
from settings import DOCKER_HOST, IMAGE_ID, R0_DIFF_IDS, REFERENCE

CONTAINER_ID = "ab" * 32
NAME = "base-export-" + uuid.UUID(int=1).hex
ARCHIVE = b"synthetic-export-bytes-" * 512


class Response:
    """Scripted outcome for one fake docker CLI invocation."""

    def __init__(self, code=0, stdout=b"", block=False, fail=False):
        """Exit code, stdout bytes, whether stdout blocks until kill, or read fails."""
        self.code = code
        self.stdout = stdout
        self.block = block
        self.fail = fail


class FakeStream:
    """Fake stdout: scripted chunks, a synthetic read error, or a block until killed."""

    def __init__(self, process, response):
        """Bind the owning fake process and its scripted response."""
        self.process = process
        self.response = response
        self.offset = 0

    def read(self, amount):
        """Return the next chunk, ``b""`` at end, or raise/block as scripted."""
        if self.response.fail:
            raise OSError("SYNTHETIC-READ-DETAIL")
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
        return -9 if self.killed.is_set() else self.response.code

    def kill(self):
        """Record the kill and release any blocked read."""
        self.kill_calls += 1
        self.killed.set()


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
        self.client = self.root / "docker.exe"
        self.client.write_bytes(b"synthetic-nonexecutable-client")
        # Test seam: the production Literal client hash cannot match a synthetic
        # file, so this copy substitutes the computed hash without other changes.
        self.binding = ExportBinding(
            client_path=str(self.client),
            http_proxy="http.docker.internal:3128",
            https_proxy="http.docker.internal:3128",
            no_proxy="hubproxy.docker.internal",
        ).model_copy(
            update={
                "client_sha256": hashlib.sha256(self.client.read_bytes()).hexdigest()
            }
        )
        self.workspace = self.root / "run"
        self.engine = {
            "server_version": "27.3.1",
            "os_type": "linux",
            "architecture": "x86_64",
            "driver": "overlayfs",
            "driver_status": [["driver-type", "io.containerd.snapshotter.v1"]],
            "http_proxy_expected": True,
            "https_proxy_expected": True,
            "no_proxy_expected": True,
            "mirrors": 0,
        }
        self.image = {
            "id": IMAGE_ID,
            "os": "linux",
            "architecture": "amd64",
            "layers": list(R0_DIFF_IDS),
            "volumes": 0,
            "pinned": True,
        }
        self.container = {
            "id": CONTAINER_ID,
            "name": "/" + NAME,
            "image": IMAGE_ID,
            "status": "created",
            "running": False,
            "started_at": "0001-01-01T00:00:00Z",
            "network": "none",
            "mounts": 0,
            "binds": 0,
            "tmpfs": 0,
            "ports": 0,
            "devices": 0,
            "cap_add": 0,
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
                        str(fixture.workspace / "docker-config"),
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
            self.assertEqual(docker.calls[3][0][-1], CONTAINER_ID)
            self.assertEqual(docker.calls[4][0][5:], ["export", CONTAINER_ID])
            self.assertEqual(docker.calls[5][0][5:], ["rm", CONTAINER_ID])
            archive = (fixture.workspace / "rootfs.tar").read_bytes()
            self.assertEqual(archive, ARCHIVE)
            self.assertEqual(
                receipt.archive_sha256, hashlib.sha256(ARCHIVE).hexdigest()
            )
            self.assertEqual(receipt.archive_bytes, len(ARCHIVE))
            self.assertFalse((fixture.workspace / "rootfs.tar.partial").exists())
            self.assertEqual(receipt.cleanup, "removed")
            stored = ExportReceipt.model_validate_json(
                (fixture.workspace / "receipt.json").read_bytes()
            )
            self.assertEqual(stored, receipt)
            self.assertNotIn(
                str(fixture.root), (fixture.workspace / "receipt.json").read_text()
            )

    def test_trust_fact_mismatch_refuses_before_create(self):
        cases = (
            ("engine", "http_proxy_expected", False, "engine_unqualified"),
            ("engine", "mirrors", 1, "engine_unqualified"),
            ("engine", "driver_status", [], "engine_unqualified"),
            ("image", "id", "sha256:" + "0" * 64, "image_unbound"),
            ("image", "layers", list(reversed(R0_DIFF_IDS)), "image_unbound"),
            ("image", "pinned", False, "image_unbound"),
            ("image", "volumes", 1, "image_unbound"),
        )
        for target, key, value, reason in cases:
            with self.subTest(key=key), ExportFixture() as fixture:
                getattr(fixture, target)[key] = value
                receipt, docker = fixture.run()
                self.assertEqual(receipt.reason, reason)
                self.assertNotIn("create", docker.commands())
                self.assertEqual(receipt.cleanup, "not_created")
                self.assertFalse((fixture.workspace / "rootfs.tar.partial").exists())

    def test_duplicate_key_template_output_refuses(self):
        with ExportFixture() as fixture:
            fixture.overrides["info"] = Response(
                stdout=json.dumps(fixture.engine).encode()[:-1] + b',"mirrors":0}'
            )
            receipt, _ = fixture.run()
            self.assertEqual(receipt.reason, "engine_unqualified")

    def test_unhardened_owned_container_is_removed_without_export(self):
        cases = (
            ("status", "running"),
            ("running", True),
            ("started_at", "2026-12-06T00:00:00Z"),
            ("network", "bridge"),
            ("mounts", 1),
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
            ("read_error", Response(fail=True), "docker_output_failed", True),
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
                self.assertFalse((fixture.workspace / "rootfs.tar").exists())
                self.assertTrue((fixture.workspace / "rootfs.tar.partial").exists())
                self.assertEqual(docker.processes["export"].kill_calls, int(killed))
                self.assertNotIn(
                    "SYNTHETIC", (fixture.workspace / "receipt.json").read_text()
                )

    def test_cleanup_failure_never_replaces_original_failure(self):
        with ExportFixture() as fixture:
            fixture.overrides["export"] = Response(code=1)
            fixture.overrides["rm"] = Response(code=1)
            receipt, _ = fixture.run()
            self.assertEqual(receipt.reason, "export_failed")
            self.assertEqual(receipt.cleanup, "remove_failed")


class BoundaryTests(unittest.TestCase):
    def test_existing_workspace_refuses_without_any_effect(self):
        with ExportFixture() as fixture:
            fixture.workspace.mkdir()
            marker = fixture.workspace / "scope.json"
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

    def test_binding_rejects_relative_client_reordered_layers_and_template_injection(
        self,
    ):
        with ExportFixture() as fixture:
            good = {
                "client_path": str(fixture.client),
                "http_proxy": "http.docker.internal:3128",
                "https_proxy": "http.docker.internal:3128",
                "no_proxy": "hubproxy.docker.internal",
            }
            for change in (
                {"client_path": "docker.exe"},
                {"diff_ids": tuple(reversed(R0_DIFF_IDS))},
                {"http_proxy": 'x" }}{{.ServerVersion'},
                {"client_sha256": "0" * 64},
                {"image_id": "sha256:" + "0" * 64},
            ):
                with self.subTest(change=sorted(change)):
                    with self.assertRaises(ValidationError):
                        ExportBinding(**{**good, **change})


if __name__ == "__main__":
    unittest.main()
