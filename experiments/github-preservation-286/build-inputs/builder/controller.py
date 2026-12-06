"""Host controller: verify inputs, qualify, build the read-only input image, run once.

Classes only. `NativeWheelBuilder.run` is the only effectful entry point.

Import binding: run from `build-inputs/` with `../base-export` and
`../native-catalog` appended to `sys.path`. The flat base-export modules
(`export`, `models`, `settings`, `errors`) keep their names. This module binds
to the PRIVATE `BaseExport._verify_client`, `_verify_engine`, `_verify_image`
and `_single_line`, to `DockerClient`, `OutputPump`, `ArchiveSink`, and to
`catalog.manifest.BuildTransfer.complete_end`. It never calls `BaseExport.run`,
`_prepare_workspace`, `_create` or `_export`. Any change to those members
requires rechecking here.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from catalog.errors import CatalogFailure
from catalog.manifest import BuildTransfer, WheelArchive
from catalog.models import WheelInput
from errors import BaseExportFailure
from export import ArchiveSink, BaseExport, OutputPump
from models import ExportBinding
from settings import PLATFORM, R0_DIFF_IDS, REFERENCE

from builder.errors import BuilderFailure
from builder.models import (
    ArtifactPin,
    BuilderBinding,
    BuilderContainerFacts,
    BuildReceipt,
    BuildTarget,
    BuiltWheel,
    ChildReceipt,
    DerivedImageFacts,
)
from builder.settings import (
    BUILD_LOG_BYTES_MAX,
    BUILD_TIMEOUT_SECONDS,
    CHUNK_BYTES,
    COMMAND,
    CONTAINER_TEMPLATE,
    CONTAINER_USER,
    CORE_FILE_COUNT,
    CORE_REVISION,
    CORE_TOTAL_BYTES,
    DERIVED_IMAGE_TEMPLATE,
    DOCKERFILE,
    DOCKERFILE_NAME,
    ENTRYPOINT,
    FEED_WAIT_SECONDS,
    IMAGE_ID_PATTERN,
    LABEL_KEY,
    LOG_TAIL_BYTES,
    LOG_DRIVER,
    MEMORY_BYTES,
    NAME_PREFIX,
    NAME_TOKEN,
    NATIVE_FILE_COUNT,
    NATIVE_LOCK_PATH,
    NATIVE_LOCK_SHA256,
    NATIVE_REVISION,
    NATIVE_SELECTED_PREFIXES,
    NATIVE_TOTAL_BYTES,
    OUTPUT_BYTES_MAX,
    OUTPUT_MEMBERS_MAX,
    PIDS_LIMIT,
    RECEIPT_BYTES_MAX,
    RUN_TIMEOUT_SECONDS,
    TMPFS_OPTIONS,
    TMPFS_TARGET,
    WHEEL_BYTES_MAX,
)
from builder.sources import PathGuard, PublicInputs, SourceTree, TransferArchive

QUERY_TIMEOUT_SECONDS = 30.0
CREATE_TIMEOUT_SECONDS = 60.0
REMOVE_TIMEOUT_SECONDS = 30.0
KILL_WAIT_SECONDS = 5.0
# Host-verified builder files copied into the image (all stdlib for the child).
BUILDER_FILES = ("__init__.py", "child.py", "errors.py")
BUILDER_FILE_BYTES_MAX = 1024 * 1024


class InputFeeder:
    """Feeds one owned file (or nothing) to a CLI's stdin, then always closes it."""

    def __init__(self, stream, source: Path | None) -> None:
        """Bind the stdin pipe and the file, or `None` for an immediate close; no I/O."""
        self.stream = stream
        self.source = source
        self.failed = False
        self.complete = False
        self.done = threading.Event()

    def feed(self) -> None:
        """Write every byte (handling partial writes), close; any shortfall fails."""
        try:
            if self.source is not None:
                with open(self.source, "rb") as handle:
                    while chunk := handle.read(CHUNK_BYTES):
                        view = memoryview(chunk)
                        while view:
                            written = self.stream.write(view)
                            if type(written) is not int or not 0 < written <= len(view):
                                raise OSError("short or no-progress write")
                            view = view[written:]
                self.stream.flush()
            self.complete = True
        except Exception:
            self.failed = True
        finally:
            try:
                self.stream.close()
            except Exception:
                self.failed = True
            if self.failed:
                self.complete = False
            self.done.set()


class StreamingCommand:
    """One owned CLI process: stdin fed from a file or closed, stdout bounded to a file."""

    def __init__(
        self,
        popen,
        argv,
        environment,
        cwd,
        source,
        handle,
        clock,
        timeout: float,
        limit: int,
        merge_stderr: bool = False,
    ) -> None:
        """Bind the fixed argv, clean env, input, output handle and bounds; no I/O."""
        self.popen = popen
        self.argv = argv
        self.environment = environment
        self.cwd = cwd
        self.source = source
        self.handle = handle
        self.clock = clock
        self.timeout = timeout
        self.limit = limit
        self.merge_stderr = merge_stderr

    def run(self) -> tuple[int, int, str]:
        """Return (exit code, output bytes, SHA-256) after EOF and a complete feed."""
        deadline = self.clock() + self.timeout
        try:
            process = self.popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if self.merge_stderr else subprocess.DEVNULL,
                shell=False,
                close_fds=True,
                cwd=self.cwd,
                env=self.environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, ValueError):
            raise BuilderFailure("output_failed") from None
        feeder = InputFeeder(process.stdin, self.source)
        sink = ArchiveSink(self.handle)
        pump = OutputPump(process.stdout, self.limit, sink)
        threading.Thread(target=feeder.feed, daemon=True).start()
        threading.Thread(target=pump.pump, daemon=True).start()
        if not pump.finished.wait(max(0.0, deadline - self.clock())):
            self.stop(process, pump, "run_timeout")
        if pump.overflow:
            self.stop(process, pump, "output_too_large")
        if pump.failed or not pump.eof:
            self.stop(process, pump, "output_failed")
        try:
            code = process.wait(timeout=max(0.0, deadline - self.clock()))
        except subprocess.TimeoutExpired:
            self.stop(process, pump, "run_timeout")
        except Exception:
            self.stop(process, pump, "output_failed")
        if type(code) is not int:
            raise BuilderFailure("output_failed")
        if not feeder.done.wait(FEED_WAIT_SECONDS) or not feeder.complete:
            raise BuilderFailure("output_failed")
        return code, pump.total, sink.digest.hexdigest()

    @staticmethod
    def stop(process, pump: OutputPump, reason: str) -> None:
        """Kill only this CLI; bounded waits for it and the pump; always raise fixed."""
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=KILL_WAIT_SECONDS)
        except Exception:
            pass
        if not pump.finished.wait(KILL_WAIT_SECONDS):
            raise BuilderFailure("stream_unconfirmed")
        raise BuilderFailure(reason)


class OutputArchive:
    """Strict stdlib read of the child's result tar plus per-wheel zip checks."""

    MEMBER = re.compile(
        r"receipt\.json|wheels/[A-Za-z0-9_.+!-]{1,200}\.whl|logs/[a-z0-9_-]{1,64}\.log"
    )

    def __init__(self, data: bytes) -> None:
        """Bind the bounded output bytes; no parsing yet."""
        self.data = data

    @staticmethod
    def member_limit(name: str) -> int:
        """Per-member byte bound, checked before any member read."""
        if name == "receipt.json":
            return RECEIPT_BYTES_MAX
        if name.startswith("wheels/"):
            return WHEEL_BYTES_MAX
        return LOG_TAIL_BYTES

    def members(self) -> dict[str, bytes]:
        """Plain regular members by name; extensions, links, duplicates or tails refuse."""
        if len(self.data) > OUTPUT_BYTES_MAX:
            raise BuilderFailure("output_invalid")
        members: dict[str, bytes] = {}
        try:
            with tarfile.open(
                fileobj=io.BytesIO(self.data),
                mode="r:",
                encoding="utf-8",
                errors="strict",
            ) as archive:
                if archive.pax_headers:
                    raise BuilderFailure("output_invalid")
                for member in archive:
                    if (
                        len(members) >= OUTPUT_MEMBERS_MAX
                        or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
                        or member.pax_headers
                        or member.offset_data != member.offset + tarfile.BLOCKSIZE
                        or not self.MEMBER.fullmatch(member.name)
                        or member.name in members
                        or not 0 <= member.size <= self.member_limit(member.name)
                    ):
                        raise BuilderFailure("output_invalid")
                    stream = archive.extractfile(member)
                    content = stream.read(member.size + 1) if stream else b""
                    if len(content) != member.size:
                        raise BuilderFailure("output_invalid")
                    members[member.name] = content
                if not BuildTransfer.complete_end(self.data, archive.offset):
                    raise BuilderFailure("output_invalid")
        except (tarfile.TarError, EOFError, OSError, UnicodeError):
            raise BuilderFailure("output_invalid") from None
        return members

    @staticmethod
    def receipt(raw: bytes) -> ChildReceipt:
        """Strict child receipt: bounded, no duplicate keys, closed model."""
        if len(raw) > RECEIPT_BYTES_MAX:
            raise BuilderFailure("output_invalid")
        try:
            json.loads(raw.decode("utf-8"), object_pairs_hook=SourceTree.unique_pairs)
            return ChildReceipt.model_validate_json(raw)
        except (UnicodeError, ValueError, RecursionError):
            raise BuilderFailure("output_invalid") from None

    @staticmethod
    def wheel(target: BuildTarget, data: bytes, filename: str) -> tuple[str, str]:
        """Reuse the canonical wheel/RECORD validator; require the target identity."""
        if len(data) > WHEEL_BYTES_MAX or not target.matches(filename):
            raise BuilderFailure("wheel_invalid")
        try:
            verified = WheelArchive(
                data,
                WheelInput(
                    filename=filename,
                    sha256=hashlib.sha256(data).hexdigest(),
                    origin="built",
                ),
            )
        except (CatalogFailure, ValueError):
            raise BuilderFailure("wheel_invalid") from None
        if (
            re.sub(r"[-_.]+", "-", verified.name).lower()
            != re.sub(r"[-_.]+", "-", target.dist).lower()
            or verified.version != target.version
            or not verified.root_is_purelib
        ):
            raise BuilderFailure("wheel_invalid")
        return verified.name, verified.version


class NativeWheelBuilder:
    """One run: verify, qualify, build the input image, one owned container, remove it."""

    def __init__(
        self,
        binding: BuilderBinding,
        workspace: Path,
        popen=subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
        identifier: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        """Bind inputs and derive the generated name; no I/O."""
        self.binding = binding
        self.workspace = Path(workspace)
        self.popen = popen
        self.clock = clock
        self.name = NAME_PREFIX + identifier().hex
        self.qualifier = BaseExport(
            ExportBinding(client_path=binding.client_path),
            self.workspace,
            popen=popen,
            clock=clock,
        )
        self.docker = self.qualifier.docker
        self.pins = ArtifactPin.fixed()
        self.targets = BuildTarget.fixed()
        self.inputs_verified = False
        self.sources_verified = False
        self.manifests: tuple[str | None, str | None] = (None, None)
        self.engine_qualified = False
        self.transfer: tuple[str, int] | None = None
        self.image_id: str | None = None
        self.image_bound = False
        self.create_attempted = False
        self.container_id: str | None = None
        self.owned = False
        self.hardened = False
        self.exit_code: int | None = None
        self.output: tuple[str, int] | None = None
        self.child: ChildReceipt | None = None
        self.wheels: tuple[BuiltWheel, ...] = ()

    def run(self) -> BuildReceipt:
        """Run once; persist the receipt last; return it, or raise if unpersisted."""
        self._prepare_workspace()
        reason: str | None = None
        try:
            try:
                self._prepare_transfer()
                self._qualify()
                self._build_image()
                self._inspect_image()
                self._create()
                self._inspect()
                self._run_container()
                self._verify_output()
            except BuilderFailure as failure:
                reason = failure.reason
            except Exception:
                reason = "unexpected_failure"
        finally:
            cleanup = self._cleanup()
        if reason is None and cleanup != "removed":
            reason = "cleanup_failed"
        try:
            receipt = BuildReceipt(
                outcome="built" if reason is None else "failed",
                reason=reason,
                inputs_verified=self.inputs_verified,
                sources_verified=self.sources_verified,
                transfer_sha256=self.transfer[0] if self.transfer else None,
                transfer_bytes=self.transfer[1] if self.transfer else None,
                native_manifest_sha256=self.manifests[0],
                core_manifest_sha256=self.manifests[1],
                engine_qualified=self.engine_qualified,
                builder_image_id=self.image_id,
                image_bound=self.image_bound,
                container_name=self.name,
                container_id=self.container_id,
                container_owned=self.owned,
                container_hardened=self.hardened,
                exit_code=self.exit_code,
                output_sha256=self.output[0] if self.output else None,
                output_bytes=self.output[1] if self.output else None,
                child_outcome=self.child.outcome if self.child else None,
                child_reason=self.child.reason if self.child else None,
                wheels=self.wheels,
                cleanup=cleanup,
            )
        except ValueError:
            raise BuilderFailure("receipt_invalid") from None
        self._write(
            Path(self.workspace, "receipt.json"),
            receipt.model_dump_json().encode(),
            "receipt_write_failed",
        )
        return receipt

    def build_arguments(self) -> list[str]:
        """The single fixed image build argv; the context tar arrives on stdin."""
        return [
            "build",
            "--platform",
            PLATFORM,
            "--network",
            "none",
            "--pull=false",
            "--iidfile",
            str(Path(self.workspace, "image.iid")),
            "-",
        ]

    def create_arguments(self) -> list[str]:
        """The single fixed hardened create argv, from the derived image ID only."""
        return [
            "create",
            "--platform",
            PLATFORM,
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--log-driver",
            LOG_DRIVER,
            "--user",
            CONTAINER_USER,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            str(PIDS_LIMIT),
            "--memory",
            str(MEMORY_BYTES),
            "--memory-swap",
            str(MEMORY_BYTES),
            "--cpus",
            "2",
            "--tmpfs",
            f"{TMPFS_TARGET}:{TMPFS_OPTIONS}",
            "--workdir",
            "/",
            "--entrypoint",
            ENTRYPOINT,
            "--name",
            self.name,
            "--label",
            f"{LABEL_KEY}={self.name}",
            self.image_id,
            *COMMAND,
        ]

    def _prepare_workspace(self) -> None:
        """Absolute, new, unlinked parents; owned subdirectories and scope marker."""
        if not self.workspace.is_absolute():
            raise BuilderFailure("workspace_unsafe")
        parent = self.workspace.parent
        try:
            if any(PathGuard.linked(path) for path in (parent, *parent.parents)):
                raise BuilderFailure("workspace_unsafe")
            if not parent.is_dir():
                raise BuilderFailure("workspace_unsafe")
            if os.path.lexists(self.workspace):
                raise BuilderFailure("workspace_exists")
            self.workspace.mkdir()
            for name in ("docker-config", "tmp", "wheels", "logs"):
                Path(self.workspace, name).mkdir()
        except FileExistsError:
            raise BuilderFailure("workspace_exists") from None
        except OSError:
            raise BuilderFailure("workspace_unsafe") from None
        scope = {"container_name": self.name, "purpose": "native_wheel_builder"}
        self._write(
            Path(self.workspace, "scope.json"),
            json.dumps(scope, sort_keys=True).encode(),
            "workspace_unsafe",
        )

    def _prepare_transfer(self) -> None:
        """Verify every input and source; write the build context from verified buffers.

        `plan.files` lists every file copied to `/in` except `plan.json` itself;
        the root `Dockerfile` is context only and is never copied.
        """
        if not DOCKERFILE.startswith(f"FROM {REFERENCE}\n") or "RUN" in DOCKERFILE:
            raise BuilderFailure("transfer_failed")
        inputs = PublicInputs(Path(self.binding.input_directory)).verify()
        self.inputs_verified = True
        native = SourceTree(
            Path(self.binding.native_source),
            Path(self.binding.native_manifest),
            NATIVE_REVISION,
            "native_revision",
            "bytes",
            NATIVE_FILE_COUNT,
            NATIVE_TOTAL_BYTES,
            ((NATIVE_LOCK_PATH, NATIVE_LOCK_SHA256),),
        )
        core = SourceTree(
            Path(self.binding.core_source),
            Path(self.binding.core_manifest),
            CORE_REVISION,
            "revision",
            "size",
            CORE_FILE_COUNT,
            CORE_TOTAL_BYTES,
        )
        here = Path(__file__).resolve().parent
        builder_files = {
            f"builder/{name}": PathGuard.read_regular(
                Path(here, name), BUILDER_FILE_BYTES_MAX, "transfer_failed"
            )
            for name in BUILDER_FILES
        }
        builder_files["builder/backend-requirements.txt"] = (
            TransferArchive.requirements(self.pins)
        )
        files: dict[str, str] = {}
        archive = TransferArchive(Path(self.workspace, "transfer.tar"))
        with archive:
            archive.add(DOCKERFILE_NAME, DOCKERFILE.encode("ascii"))
            for name, data in builder_files.items():
                archive.add(name, data)
                files[name] = hashlib.sha256(data).hexdigest()
            for pin in self.pins:
                name = f"{pin.role}/{pin.filename}"
                archive.add(name, inputs[pin.filename])
                files[name] = pin.sha256
            for prefix, tree, selected in (
                ("native", native, NATIVE_SELECTED_PREFIXES),
                ("core", core, None),
            ):
                for record, data in tree.verify(selected):
                    name = f"{prefix}/{record.path}"
                    archive.add(
                        name, data, mode=0o755 if record.mode == "100755" else 0o644
                    )
                    files[name] = record.sha256
            self.sources_verified = True
            self.manifests = (native.manifest_sha256, core.manifest_sha256)
            archive.add(
                "builder/plan.json",
                TransferArchive.plan(self.pins, self.targets, files),
            )
        self.transfer = archive.digest()

    def _qualify(self) -> None:
        """Base-export client, engine and base image qualification (private binding)."""
        try:
            self.qualifier._verify_client()
            self.qualifier._verify_engine()
            self.qualifier._verify_image()
        except BaseExportFailure:
            raise BuilderFailure("engine_unqualified") from None
        self.engine_qualified = True

    def _build_image(self) -> None:
        """One COPY-only build from the context on stdin; bounded log; exact iidfile."""
        iidfile = Path(self.workspace, "image.iid")
        if os.path.lexists(iidfile):
            raise BuilderFailure("image_build_failed")
        try:
            handle = open(Path(self.workspace, "logs", "image-build.log"), "xb")
        except OSError:
            raise BuilderFailure("image_build_failed") from None
        try:
            command = StreamingCommand(
                self.popen,
                self.docker.argv(self.build_arguments()),
                self.docker.environment(),
                str(Path(self.workspace, "tmp")),
                Path(self.workspace, "transfer.tar"),
                handle,
                self.clock,
                BUILD_TIMEOUT_SECONDS,
                BUILD_LOG_BYTES_MAX,
                merge_stderr=True,
            )
            code, _size, _digest = command.run()
        except BuilderFailure as failure:
            reason = (
                "stream_unconfirmed"
                if failure.reason == "stream_unconfirmed"
                else "image_build_failed"
            )
            raise BuilderFailure(reason) from None
        except BaseExportFailure:
            raise BuilderFailure("image_build_failed") from None
        finally:
            try:
                handle.close()
            except Exception:
                pass
        if code != 0:
            raise BuilderFailure("image_build_failed")
        raw = PathGuard.read_regular(iidfile, 128, "image_unbound")
        identifier = raw.decode("ascii", "replace").strip()
        if raw not in (
            identifier.encode(),
            identifier.encode() + b"\n",
        ) or not re.fullmatch(IMAGE_ID_PATTERN, identifier):
            raise BuilderFailure("image_unbound")
        self.image_id = identifier

    def _inspect_image(self) -> None:
        """Inspect the exact derived ID: same Id, R0 diff-ID prefix, COPY layers only."""
        try:
            code, output = self.docker.capture(
                ["image", "inspect", "--format", DERIVED_IMAGE_TEMPLATE, self.image_id],
                QUERY_TIMEOUT_SECONDS,
            )
            if code != 0:
                raise BuilderFailure("image_unbound")
            json.loads(
                output.decode("utf-8"), object_pairs_hook=SourceTree.unique_pairs
            )
            facts = DerivedImageFacts.model_validate_json(output)
        except (BaseExportFailure, UnicodeError, ValueError, RecursionError):
            raise BuilderFailure("image_unbound") from None
        if not facts.bound(self.image_id, R0_DIFF_IDS):
            raise BuilderFailure("image_unbound")
        self.image_bound = True

    def _create(self) -> None:
        """One create; anything but exit 0 and one exact ID line is unresolved."""
        self.create_attempted = True
        try:
            code, output = self.docker.capture(
                self.create_arguments(), CREATE_TIMEOUT_SECONDS
            )
        except BaseExportFailure:
            raise BuilderFailure("create_unresolved") from None
        identifier = BaseExport._single_line(output)
        if code != 0 or identifier is None:
            raise BuilderFailure("create_unresolved")
        self.container_id = identifier

    def _inspect(self) -> None:
        """Inspect only the returned ID: ownership first, then every hardening fact."""
        template = CONTAINER_TEMPLATE.replace(NAME_TOKEN, self.name)
        try:
            code, output = self.docker.capture(
                ["container", "inspect", "--format", template, self.container_id],
                QUERY_TIMEOUT_SECONDS,
            )
            if code != 0:
                raise BuilderFailure("container_unowned")
            json.loads(
                output.decode("utf-8"), object_pairs_hook=SourceTree.unique_pairs
            )
            facts = BuilderContainerFacts.model_validate_json(output)
        except (BaseExportFailure, UnicodeError, ValueError, RecursionError):
            raise BuilderFailure("container_unowned") from None
        if not facts.owned(self.container_id, self.name):
            raise BuilderFailure("container_unowned")
        self.owned = True
        if not facts.hardened(self.image_id):
            raise BuilderFailure("container_unhardened")
        self.hardened = True

    def _run_container(self) -> None:
        """Start attached (no stdin): stream the bounded result tar out."""
        partial = Path(self.workspace, "output.tar.partial")
        try:
            handle = open(partial, "xb")
        except OSError:
            raise BuilderFailure("output_failed") from None
        try:
            command = StreamingCommand(
                self.popen,
                self.docker.argv(["start", "--attach", self.container_id]),
                self.docker.environment(),
                str(Path(self.workspace, "tmp")),
                None,
                handle,
                self.clock,
                RUN_TIMEOUT_SECONDS,
                OUTPUT_BYTES_MAX,
            )
            code, size, digest = command.run()
            handle.flush()
            os.fsync(handle.fileno())
        except BaseExportFailure:
            raise BuilderFailure("output_failed") from None
        except OSError:
            raise BuilderFailure("output_failed") from None
        finally:
            try:
                handle.close()
            except Exception:
                pass
        self.exit_code = code
        try:
            os.rename(partial, Path(self.workspace, "output.tar"))
        except OSError:
            raise BuilderFailure("output_failed") from None
        self.output = (digest, size)

    def _verify_output(self) -> None:
        """Verify the result tar and child receipt; persist logs, then verified wheels."""
        data = PathGuard.read_regular(
            Path(self.workspace, "output.tar"), OUTPUT_BYTES_MAX, "output_invalid"
        )
        if (hashlib.sha256(data).hexdigest(), len(data)) != self.output:
            raise BuilderFailure("output_invalid")
        archive = OutputArchive(data)
        members = archive.members()
        if "receipt.json" not in members:
            raise BuilderFailure("output_invalid")
        self.child = archive.receipt(members["receipt.json"])
        self._write(
            Path(self.workspace, "child-receipt.json"),
            members["receipt.json"],
            "persist_failed",
        )
        for name, content in members.items():
            if name.startswith("logs/"):
                self._write(
                    Path(self.workspace, "logs", "child-" + name[5:]),
                    content,
                    "persist_failed",
                )
        if self.exit_code != 0 or self.child.outcome != "built":
            raise BuilderFailure("child_failed")
        wheel_members = {
            name[7:]: content
            for name, content in members.items()
            if name.startswith("wheels/")
        }
        reported = {wheel.key: wheel for wheel in self.child.wheels}
        if (
            len(reported) != len(self.child.wheels)
            or set(reported) != {target.key for target in self.targets}
            or set(wheel_members) != {wheel.filename for wheel in self.child.wheels}
        ):
            raise BuilderFailure("wheel_invalid")
        sources = {pin.filename: pin.sha256 for pin in self.pins}
        built = []
        for target in self.targets:
            report = reported[target.key]
            content = wheel_members[report.filename]
            digest = hashlib.sha256(content).hexdigest()
            if (
                not target.matches(report.filename)
                or digest != report.sha256
                or len(content) != report.size
            ):
                raise BuilderFailure("wheel_invalid")
            name, version = OutputArchive.wheel(target, content, report.filename)
            if target.kind == "sdist":
                identity = sources[target.input]
            else:
                revision = CORE_REVISION if target.input == "core" else NATIVE_REVISION
                identity = f"{revision}:{target.input}"
            built.append(
                BuiltWheel(
                    key=target.key,
                    dist=name,
                    version=version,
                    filename=report.filename,
                    sha256=digest,
                    size=len(content),
                    source_kind=target.kind,
                    source_identity=identity,
                )
            )
        for wheel in built:
            self._write(
                Path(self.workspace, "wheels", wheel.filename),
                wheel_members[wheel.filename],
                "persist_failed",
            )
        self.wheels = tuple(built)

    def _cleanup(self) -> str:
        """Remove only the proven owned container ID with --force; never raises.

        The derived image is a retained artifact and is never removed here.
        """
        if not self.create_attempted:
            return "not_created"
        if not self.owned:
            return "unresolved_candidate"
        try:
            code, output = self.docker.capture(
                ["rm", "--force", self.container_id], REMOVE_TIMEOUT_SECONDS
            )
            removed = code == 0 and BaseExport._single_line(output) == self.container_id
        except Exception:
            return "remove_failed"
        return "removed" if removed else "remove_failed"

    @staticmethod
    def _write(path: Path, data: bytes, reason: str) -> None:
        """Create one new file exclusively; never overwrite."""
        try:
            with open(path, "xb") as handle:
                handle.write(data)
        except OSError:
            raise BuilderFailure(reason) from None
