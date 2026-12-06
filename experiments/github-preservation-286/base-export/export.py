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
    CONTAINER_USER,
    CREATE_TIMEOUT_SECONDS,
    ENTRYPOINT,
    EXPORT_BYTES_MAX,
    EXPORT_TIMEOUT_SECONDS,
    KILL_WAIT_SECONDS,
    LABEL_KEY,
    NAME_PREFIX,
    PINNED_DIGEST,
    PLATFORM,
    QUERY_OUTPUT_MAX,
    QUERY_TIMEOUT_SECONDS,
    REMOVE_TIMEOUT_SECONDS,
    WINDOWS_DIRECTORY_PATTERN,
    WINDOWS_VARIABLES,
)


class OutputPump:
    """Reads one owned process's stdout in chunks into a consumer, within a byte bound.

    Runs on a daemon thread; ``finished`` is set on end of stream, overflow or a
    read/consumer failure. The caller only waits on ``finished`` with a deadline.
    """

    def __init__(self, stream, limit: int, consume: Callable[[bytes], None]) -> None:
        """Bind the stream, byte bound and chunk consumer; no read yet."""
        self.stream = stream
        self.limit = limit
        self.consume = consume
        self.total = 0
        self.overflow = False
        self.failed = False
        self.finished = threading.Event()

    def pump(self) -> None:
        """Read until end of stream; stop at the first byte beyond ``limit``."""
        try:
            while True:
                chunk = self.stream.read(CHUNK_BYTES)
                if not chunk:
                    break
                if self.total + len(chunk) > self.limit:
                    self.overflow = True
                    break
                self.consume(chunk)
                self.total += len(chunk)
        except (OSError, ValueError):
            self.failed = True
        finally:
            self.finished.set()


class ArchiveSink:
    """Chunk consumer writing to the owned partial file while hashing the same bytes."""

    def __init__(self, handle) -> None:
        """Bind the exclusive output handle; start an empty SHA-256."""
        self.handle = handle
        self.digest = hashlib.sha256()

    def __call__(self, chunk: bytes) -> None:
        """Write the chunk fully, then hash it; write errors surface as ``OSError``."""
        self.handle.write(chunk)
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
        """Start one owned CLI; bounded stream and deadline; kill only it on failure."""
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
            self._terminate(process)
            raise BaseExportFailure("docker_timeout")
        if pump.overflow:
            self._terminate(process)
            raise BaseExportFailure("docker_output_too_large")
        if pump.failed:
            self._terminate(process)
            raise BaseExportFailure("docker_output_failed")
        try:
            code = process.wait(timeout=max(0.0, deadline - self.clock()))
        except subprocess.TimeoutExpired:
            self._terminate(process)
            raise BaseExportFailure("docker_timeout") from None
        return code, pump.total

    @classmethod
    def _terminate(cls, process) -> None:
        """Kill only this owned CLI process; bounded wait; the outcome stays a failure."""
        try:
            process.kill()
            process.wait(timeout=KILL_WAIT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            pass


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
        self.workspace = workspace
        self.name = NAME_PREFIX + identifier().hex
        self.docker = DockerClient(
            binding, workspace / "docker-config", workspace / "tmp", popen, clock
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
        """Run once and persist the receipt last; returns it, or raises if unpersisted."""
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
            archive_complete=reason is None,
            archive_sha256=self.archive_sha256 if reason is None else None,
            archive_bytes=self.archive_bytes if reason is None else None,
            cleanup=cleanup,
        )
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
        """Create the fresh workspace and exclusive scope marker before any Docker call."""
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
            (self.workspace / "docker-config").mkdir()
            (self.workspace / "tmp").mkdir()
            with open(self.workspace / "scope.json", "xb") as handle:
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
        """Fixed ``docker info`` template; exact engine, default proxy, no mirrors."""
        binding = self.binding
        template = (
            '{"server_version":{{json .ServerVersion}},"os_type":{{json .OSType}},'
            '"architecture":{{json .Architecture}},"driver":{{json .Driver}},'
            '"driver_status":{{json .DriverStatus}},'
            f'"http_proxy_expected":{{{{eq .HTTPProxy "{binding.http_proxy}"}}}},'
            f'"https_proxy_expected":{{{{eq .HTTPSProxy "{binding.https_proxy}"}}}},'
            f'"no_proxy_expected":{{{{eq .NoProxy "{binding.no_proxy}"}}}},'
            '"mirrors":{{len .RegistryConfig.Mirrors}}}'
        )
        facts = self._query(
            ["info", "--format", template], EngineFacts, "engine_unqualified"
        )
        if not facts.qualified(binding):
            raise BaseExportFailure("engine_unqualified")
        self.engine_qualified = True

    def _verify_image(self) -> None:
        """Fixed ``image inspect`` template; exact Id, platform, diff IDs, membership."""
        template = (
            '{"id":{{json .Id}},"os":{{json .Os}},'
            '"architecture":{{json .Architecture}},"layers":{{json .RootFS.Layers}},'
            '"volumes":{{len .Config.Volumes}},"pinned":{{$p := false}}'
            "{{range .RepoDigests}}"
            f'{{{{if eq (index (split . "@") 1) "{PINNED_DIGEST}"}}}}{{{{$p = true}}}}{{{{end}}}}'
            "{{end}}{{$p}}}"
        )
        facts = self._query(
            ["image", "inspect", "--format", template, self.binding.reference],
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
        template = (
            '{"id":{{json .Id}},"name":{{json .Name}},"image":{{json .Image}},'
            '"status":{{json .State.Status}},"running":{{json .State.Running}},'
            '"started_at":{{json .State.StartedAt}},'
            '"network":{{json .HostConfig.NetworkMode}},"mounts":{{len .Mounts}},'
            '"binds":{{len .HostConfig.Binds}},"tmpfs":{{len .HostConfig.Tmpfs}},'
            '"ports":{{len .HostConfig.PortBindings}},'
            '"devices":{{len .HostConfig.Devices}},"cap_add":{{len .HostConfig.CapAdd}},'
            '"privileged":{{json .HostConfig.Privileged}},'
            '"read_only":{{json .HostConfig.ReadonlyRootfs}},"user":{{json .Config.User}},'
            '"cap_drop":{{json .HostConfig.CapDrop}},'
            '"security_opt":{{json .HostConfig.SecurityOpt}},'
            '"entrypoint":{{json .Config.Entrypoint}},'
            f'"own_label":{{{{eq (index .Config.Labels "{LABEL_KEY}") "{self.name}"}}}}}}'
        )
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
        partial = self.workspace / "rootfs.tar.partial"
        final = self.workspace / "rootfs.tar"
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
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            try:
                handle.close()
            except OSError:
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
        except BaseExportFailure:
            return "remove_failed"
        if code == 0 and self._single_line(output) == self.container_id:
            return "removed"
        return "remove_failed"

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
            with open(self.workspace / "receipt.json", "xb") as handle:
                handle.write(receipt.model_dump_json().encode("utf-8"))
        except OSError:
            raise BaseExportFailure("receipt_write_failed") from None
