"""R1B: bounded rootfs export from one owned, never-started container.

Classes only. No CLI, ``__main__``, retry, archive parsing or extraction.
Constructors do no I/O; ``BaseExport.run`` is the only effectful entry point.
"""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from errors import BaseExportFailure
from models import ContainerFacts, EngineFacts, ExportBinding, ExportReceipt, ImageFacts
from settings import (
    CHUNK_BYTES,
    CONTAINER_ID_PATTERN,
    CONTAINER_NAME_PATTERN,
    CONTAINER_TEMPLATE,
    CONTAINER_USER,
    CREATE_TIMEOUT_SECONDS,
    ENGINE_TEMPLATE,
    ENTRYPOINT,
    EXPORT_BYTES_MAX,
    EXPORT_TIMEOUT_SECONDS,
    IMAGE_TEMPLATE,
    KILL_WAIT_SECONDS,
    LABEL_KEY,
    NAME_PREFIX,
    NAME_TOKEN,
    PLATFORM,
    QUERY_OUTPUT_MAX,
    QUERY_TIMEOUT_SECONDS,
    REMOVE_TIMEOUT_SECONDS,
    WINDOWS_DIRECTORY_PATTERN,
    WINDOWS_VARIABLES,
)


class OutputPump:
    """Reads one owned process's stdout in chunks into a consumer, within a byte bound.

    Runs on a daemon thread. ``finished`` is set on end of stream, overflow or
    any failure; only ``eof`` marks a complete stream. The caller waits on
    ``finished`` with finite deadlines and never joins the thread.
    """

    def __init__(self, stream, limit: int, consume: Callable[[bytes], None]) -> None:
        """Bind the stream, byte bound and chunk consumer; no read yet."""
        self.stream = stream
        self.limit = limit
        self.consume = consume
        self.total = 0
        self.eof = False
        self.overflow = False
        self.failed = False
        self.finished = threading.Event()

    def pump(self) -> None:
        """Read until explicit EOF; any exception or non-bytes read is a failure."""
        try:
            while True:
                chunk = self.stream.read(CHUNK_BYTES)
                if type(chunk) is not bytes:
                    raise TypeError("non-bytes read")
                if not chunk:
                    self.eof = True
                    break
                if self.total + len(chunk) > self.limit:
                    self.overflow = True
                    break
                self.consume(chunk)
                self.total += len(chunk)
        except Exception:
            self.failed = True
        finally:
            self.finished.set()


class ArchiveSink:
    """Chunk consumer that writes every byte to the partial file, then hashes it."""

    def __init__(self, handle) -> None:
        """Bind the exclusive output handle; start an empty SHA-256."""
        self.handle = handle
        self.digest = hashlib.sha256()

    def __call__(self, chunk: bytes) -> None:
        """Write all of ``chunk`` or raise ``OSError``; hash only after a full write."""
        view = memoryview(chunk)
        while view:
            written = self.handle.write(view)
            if type(written) is not int or not 0 < written <= len(view):
                raise OSError("short or invalid write")
            view = view[written:]
        self.digest.update(chunk)


class DockerClient:
    """Runs fixed docker argv against the bound local pipe with a clean environment."""

    def __init__(
        self,
        binding: ExportBinding,
        config_directory: Path,
        temporary_directory: Path,
        popen=subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Store collaborators only; no process, file or environment access."""
        self.binding = binding
        self.config_directory = config_directory
        self.temporary_directory = temporary_directory
        self.popen = popen
        self.clock = clock

    def argv(self, arguments: list[str]) -> list[str]:
        """Fixed client, owned empty config and explicit pipe host before arguments."""
        return [
            self.binding.client_path,
            "--config",
            str(self.config_directory),
            "--host",
            self.binding.host,
            *arguments,
        ]

    def environment(self) -> dict[str, str]:
        """New mapping: validated SYSTEMROOT/WINDIR on Windows and owned TEMP only."""
        temporary = str(self.temporary_directory)
        if os.name != "nt":
            return {"TMPDIR": temporary}
        pattern = re.compile(WINDOWS_DIRECTORY_PATTERN)
        environment: dict[str, str] = {}
        for name in WINDOWS_VARIABLES:
            value = os.environ.get(name)
            if value is None or pattern.fullmatch(value) is None:
                raise BaseExportFailure("environment_invalid")
            environment[name] = value
        environment["TEMP"] = temporary
        environment["TMP"] = temporary
        return environment

    def capture(
        self, arguments: list[str], timeout: float, limit: int = QUERY_OUTPUT_MAX
    ) -> tuple[int, bytes]:
        """Run once; return the exit code and at most ``limit`` stdout bytes."""
        buffer = bytearray()
        code, _ = self._execute(arguments, timeout, limit, buffer.extend)
        return code, bytes(buffer)

    def stream(
        self, arguments: list[str], timeout: float, limit: int, handle
    ) -> tuple[int, int, str]:
        """Run once, writing stdout to ``handle``; return (code, size, SHA-256 hex)."""
        sink = ArchiveSink(handle)
        code, size = self._execute(arguments, timeout, limit, sink)
        return code, size, sink.digest.hexdigest()

    def _execute(
        self,
        arguments: list[str],
        timeout: float,
        limit: int,
        consume: Callable[[bytes], None],
    ) -> tuple[int, int]:
        """Start one owned CLI; bounded stream and deadline; kill only it on failure.

        Returns ``(exit code, bytes consumed)`` only after explicit EOF. Every
        failure is a fixed ``BaseExportFailure``; if the pump cannot be shown to
        have stopped after the kill, the reason is ``stream_unconfirmed``.
        """
        environment = self.environment()
        deadline = self.clock() + timeout
        try:
            process = self.popen(
                self.argv(arguments),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
                close_fds=True,
                cwd=str(self.temporary_directory),
                env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, ValueError):
            raise BaseExportFailure("docker_unavailable") from None
        pump = OutputPump(process.stdout, limit, consume)
        threading.Thread(target=pump.pump, daemon=True).start()
        if not pump.finished.wait(max(0.0, deadline - self.clock())):
            self._stop(process, pump, "docker_timeout")
        if pump.overflow:
            self._stop(process, pump, "docker_output_too_large")
        if pump.failed or not pump.eof:
            self._stop(process, pump, "docker_output_failed")
        try:
            code = process.wait(timeout=max(0.0, deadline - self.clock()))
        except subprocess.TimeoutExpired:
            self._stop(process, pump, "docker_timeout")
        except Exception:
            self._stop(process, pump, "docker_output_failed")
        if type(code) is not int:
            self._stop(process, pump, "docker_output_failed")
        return code, pump.total

    @classmethod
    def _stop(cls, process, pump: OutputPump, reason: str) -> None:
        """Kill only this CLI, wait bounded for it and the pump; always raise fixed."""
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except Exception:
            pass
        if not pump.finished.wait(KILL_WAIT_SECONDS):
            raise BaseExportFailure("stream_unconfirmed") from None
        raise BaseExportFailure(reason) from None


class BaseExport:
    """One R1B run: requalify, create one owned never-started container, export, remove."""

    def __init__(
        self,
        binding: ExportBinding,
        workspace: Path,
        popen=subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
        identifier: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        """Bind inputs and derive the generated name; no I/O."""
        self.binding = binding
        self.workspace = Path(workspace)
        self.name = NAME_PREFIX + identifier().hex
        self.docker = DockerClient(
            binding,
            Path(self.workspace, "docker-config"),
            Path(self.workspace, "tmp"),
            popen,
            clock,
        )
        self.create_attempted = False
        self.container_id: str | None = None
        self.owned = False
        self.engine_qualified = False
        self.image_bound = False
        self.hardened = False
        self.archive_sha256: str | None = None
        self.archive_bytes: int | None = None

    def run(self) -> ExportReceipt:
        """Run once and persist the receipt last; returns it, or raises if unpersisted.

        Success requires every proof, a complete archive and ``removed``. A
        cleanup failure after an otherwise complete run is ``cleanup_failed``;
        an earlier reason is always retained. Archive facts are kept as observed.
        """
        self._prepare_workspace()
        reason: str | None = None
        try:
            try:
                self._verify_client()
                self._verify_engine()
                self._verify_image()
                self._create()
                self._inspect_owned()
                self._export()
            except BaseExportFailure as failure:
                reason = failure.reason
            except Exception:
                reason = "unexpected_failure"
        finally:
            cleanup = self._cleanup()
        if reason is None and cleanup != "removed":
            reason = "cleanup_failed"
        complete = self.archive_sha256 is not None
        try:
            receipt = ExportReceipt(
                outcome="exported" if reason is None else "failed",
                reason=reason,
                client_sha256=self.binding.client_sha256,
                engine_qualified=self.engine_qualified,
                image_bound=self.image_bound,
                container_name=self.name,
                container_id=self.container_id,
                container_owned=self.owned,
                container_hardened=self.hardened,
                archive_complete=complete,
                archive_sha256=self.archive_sha256,
                archive_bytes=self.archive_bytes,
                cleanup=cleanup,
            )
        except ValueError:
            raise BaseExportFailure("receipt_invalid") from None
        self._write_receipt(receipt)
        return receipt

    def create_arguments(self) -> list[str]:
        """The single fixed hardened create argv; no mounts, env, ports or start."""
        return [
            "create",
            "--platform",
            PLATFORM,
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--user",
            CONTAINER_USER,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--entrypoint",
            ENTRYPOINT,
            "--name",
            self.name,
            "--label",
            f"{LABEL_KEY}={self.name}",
            self.binding.reference,
        ]

    def _prepare_workspace(self) -> None:
        """Refuse relative/linked/existing paths; create workspace and marker first."""
        if not self.workspace.is_absolute():
            raise BaseExportFailure("workspace_unsafe")
        parent = self.workspace.parent
        try:
            for path in (parent, *parent.parents):
                if path.is_symlink() or (
                    hasattr(path, "is_junction") and path.is_junction()
                ):
                    raise BaseExportFailure("workspace_unsafe")
            if not parent.is_dir():
                raise BaseExportFailure("workspace_unsafe")
            if os.path.lexists(self.workspace):
                raise BaseExportFailure("workspace_exists")
            self.workspace.mkdir()
        except FileExistsError:
            raise BaseExportFailure("workspace_exists") from None
        except OSError:
            raise BaseExportFailure("workspace_unsafe") from None
        scope = {
            "reference": self.binding.reference,
            "image_id": self.binding.image_id,
            "client_sha256": self.binding.client_sha256,
            "container_name": self.name,
        }
        try:
            Path(self.workspace, "docker-config").mkdir()
            Path(self.workspace, "tmp").mkdir()
            with open(Path(self.workspace, "scope.json"), "xb") as handle:
                handle.write(json.dumps(scope, sort_keys=True).encode("ascii"))
        except OSError:
            raise BaseExportFailure("workspace_unsafe") from None

    def _verify_client(self) -> None:
        """Rehash the bound client executable in chunks; mismatch refuses."""
        digest = hashlib.sha256()
        try:
            with open(self.binding.client_path, "rb") as handle:
                while chunk := handle.read(CHUNK_BYTES):
                    digest.update(chunk)
        except OSError:
            raise BaseExportFailure("client_unbound") from None
        if digest.hexdigest() != self.binding.client_sha256:
            raise BaseExportFailure("client_unbound")

    def _verify_engine(self) -> None:
        """Exact Phase A ``docker info`` template; Desktop, snapshotter, known proxies."""
        facts = self._query(
            ["info", "--format", ENGINE_TEMPLATE], EngineFacts, "engine_unqualified"
        )
        if not facts.qualified(self.binding):
            raise BaseExportFailure("engine_unqualified")
        self.engine_qualified = True

    def _verify_image(self) -> None:
        """Exact Phase A ``image inspect`` template; Id, platform, diff IDs, membership."""
        facts = self._query(
            ["image", "inspect", "--format", IMAGE_TEMPLATE, self.binding.reference],
            ImageFacts,
            "image_unbound",
        )
        if not facts.bound(self.binding):
            raise BaseExportFailure("image_unbound")
        self.image_bound = True

    def _create(self) -> None:
        """One create; anything but exit 0 and one exact ID line is unresolved."""
        self.create_attempted = True
        try:
            code, output = self.docker.capture(
                self.create_arguments(), CREATE_TIMEOUT_SECONDS
            )
        except BaseExportFailure:
            raise BaseExportFailure("create_unresolved") from None
        identifier = self._single_line(output)
        if code != 0 or identifier is None:
            raise BaseExportFailure("create_unresolved")
        self.container_id = identifier

    def _inspect_owned(self) -> None:
        """Inspect only the returned ID; prove ownership, then the hardened state."""
        if re.fullmatch(CONTAINER_NAME_PATTERN, self.name) is None:
            raise BaseExportFailure("container_unowned")
        template = CONTAINER_TEMPLATE.replace(NAME_TOKEN, self.name)
        facts = self._query(
            ["container", "inspect", "--format", template, self.container_id],
            ContainerFacts,
            "container_unowned",
        )
        if not facts.owned(self.container_id, self.name):
            raise BaseExportFailure("container_unowned")
        self.owned = True
        if not facts.hardened(self.binding):
            raise BaseExportFailure("container_unhardened")
        self.hardened = True

    def _export(self) -> None:
        """Stream ``export <owned ID>`` into a new partial file; finalize only if complete."""
        partial = Path(self.workspace, "rootfs.tar.partial")
        final = Path(self.workspace, "rootfs.tar")
        try:
            handle = open(partial, "xb")
        except OSError:
            raise BaseExportFailure("export_failed") from None
        try:
            code, size, digest = self.docker.stream(
                ["export", self.container_id],
                EXPORT_TIMEOUT_SECONDS,
                EXPORT_BYTES_MAX,
                handle,
            )
            if code != 0 or size <= 0:
                raise BaseExportFailure("export_failed")
            try:
                handle.flush()
                os.fsync(handle.fileno())
            except (OSError, ValueError):
                raise BaseExportFailure("export_failed") from None
        finally:
            try:
                handle.close()
            except Exception:
                pass
        try:
            if os.path.lexists(final):
                raise BaseExportFailure("export_failed")
            os.rename(partial, final)
        except OSError:
            raise BaseExportFailure("export_failed") from None
        self.archive_sha256, self.archive_bytes = digest, size

    def _cleanup(self) -> str:
        """Remove only the proven owned ID; never raises or replaces the original failure."""
        if not self.create_attempted:
            return "not_created"
        if not self.owned:
            return "unresolved_candidate"
        try:
            code, output = self.docker.capture(
                ["rm", self.container_id], REMOVE_TIMEOUT_SECONDS
            )
            removed = code == 0 and self._single_line(output) == self.container_id
        except Exception:
            return "remove_failed"
        return "removed" if removed else "remove_failed"

    def _query(self, arguments: list[str], model: type, reason: str) -> object:
        """Run one fixed-template query; strict JSON with no duplicate keys, then model."""
        code, output = self.docker.capture(arguments, QUERY_TIMEOUT_SECONDS)
        if code != 0:
            raise BaseExportFailure(reason)
        try:
            json.loads(output.decode("utf-8"), object_pairs_hook=self._unique_pairs)
            return model.model_validate_json(output)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise BaseExportFailure(reason) from None

    @classmethod
    def _unique_pairs(cls, pairs: list[tuple[str, object]]) -> dict:
        """JSON object hook rejecting duplicate keys."""
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    @classmethod
    def _single_line(cls, output: bytes) -> str | None:
        """Return the 64-hex ID if ``output`` is exactly that plus a line ending."""
        for ending in (b"\r\n", b"\n"):
            if output.endswith(ending):
                text = output[: -len(ending)]
                if re.fullmatch(CONTAINER_ID_PATTERN.encode("ascii"), text):
                    return text.decode("ascii")
                return None
        return None

    def _write_receipt(self, receipt: ExportReceipt) -> None:
        """Write ``receipt.json`` exclusively; failure means success is never reported."""
        try:
            with open(Path(self.workspace, "receipt.json"), "xb") as handle:
                handle.write(receipt.model_dump_json().encode("utf-8"))
        except OSError:
            raise BaseExportFailure("receipt_write_failed") from None
