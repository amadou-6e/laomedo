"""Host controller: verify the closure, qualify, build the input image, install once.

Classes only. `NativeInstall.run` is the only effectful entry point.

Import binding: run from `native-install/` with `../build-inputs`,
`../base-export` and `../native-catalog` on `sys.path`. Binds to the PRIVATE
base-export `BaseExport._verify_client`, `_verify_engine`, `_verify_image`
and `_single_line` (never `run`, `_create` or `_export`), and to
`builder.controller.StreamingCommand`. Any change there requires rechecking.
"""

import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from builder.controller import StreamingCommand
from builder.errors import BuilderFailure
from builder.settings import LOG_DRIVER
from builder.sources import PathGuard
from errors import BaseExportFailure
from export import BaseExport
from models import ExportBinding
from pydantic import ValidationError
from settings import PLATFORM, R0_DIFF_IDS, REFERENCE

from native_install.errors import InstallFailure
from native_install.inputs import ClosureInputs, InstallContext
from native_install.models import (
    ClosureWheel,
    InstallBinding,
    InstallContainerFacts,
    InstallImageFacts,
    InstallReceipt,
)
from native_install.output import InstallFrame, ReportCheck, SchemeCheck
from native_install.settings import (
    BUILD_LOG_BYTES_MAX,
    BUILD_TIMEOUT_SECONDS,
    CHILD_FILE_BYTES_MAX,
    CHILD_FILES,
    COMMAND,
    CONTAINER_TEMPLATE,
    CONTAINER_USER,
    CREATE_TIMEOUT_SECONDS,
    DOCKERFILE,
    DOCKERFILE_NAME,
    ENTRYPOINT,
    IMAGE_ID_PATTERN,
    IMAGE_TEMPLATE,
    LABEL_KEY,
    MEMORY_BYTES,
    NAME_PREFIX,
    NAME_TOKEN,
    OUTPUT_BYTES_MAX,
    PIDS_LIMIT,
    QUERY_TIMEOUT_SECONDS,
    REMOVE_TIMEOUT_SECONDS,
    RUN_TIMEOUT_SECONDS,
    STEP_TIMEOUT_SECONDS,
    TMPFS_OPTIONS,
    TMPFS_TARGET,
)

# StreamingCommand reasons that keep their meaning here.
STREAM_REASONS = frozenset(
    {"run_timeout", "output_too_large", "output_failed", "stream_unconfirmed"}
)


class NativeInstall:
    """One run: closure, qualify, COPY-only image, one owned container, inventory."""

    def __init__(
        self,
        binding: InstallBinding,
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
        self.lineage_verified = False
        self.wheels: tuple[ClosureWheel, ...] = ()
        self.requirements_sha256: str | None = None
        self.context: tuple[str, int] | None = None
        self.engine_qualified = False
        self.image_id: str | None = None
        self.image_bound = False
        self.create_attempted = False
        self.container_id: str | None = None
        self.owned = False
        self.hardened = False
        self.exit_code: int | None = None
        self.output: tuple[str, int] | None = None
        self.child = None
        self.report_verified = False
        self.schemes_verified = False
        self.inventory: tuple[int, str] | None = None

    def run(self) -> InstallReceipt:
        """Run once; persist the receipt last; return it, or raise if unpersisted."""
        self._prepare_workspace()
        reason: str | None = None
        try:
            try:
                self._prepare_context()
                self._qualify()
                self._build_image()
                self._inspect_image()
                self._create()
                self._inspect()
                self._run_container()
                self._verify_output()
            except InstallFailure as failure:
                reason = failure.reason
            except Exception:
                reason = "unexpected_failure"
        finally:
            cleanup = self._cleanup()
        if reason is None and cleanup != "removed":
            reason = "cleanup_failed"
        try:
            receipt = InstallReceipt(
                outcome="installed" if reason is None else "failed",
                reason=reason,
                state_sha256=self.binding.state_sha256,
                builder_receipt_sha256=self.binding.builder_receipt_sha256,
                lineage_verified=self.lineage_verified,
                wheels_verified=len(self.wheels),
                requirements_sha256=self.requirements_sha256,
                context_sha256=self.context[0] if self.context else None,
                context_bytes=self.context[1] if self.context else None,
                engine_qualified=self.engine_qualified,
                image_id=self.image_id,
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
                report_verified=self.report_verified,
                schemes_verified=self.schemes_verified,
                inventory_files=self.inventory[0] if self.inventory else 0,
                inventory_sha256=self.inventory[1] if self.inventory else None,
                cleanup=cleanup,
            )
        except ValueError:
            raise InstallFailure("receipt_invalid") from None
        self._write(
            "receipt.json", receipt.model_dump_json().encode(), "receipt_write_failed"
        )
        return receipt

    def build_arguments(self) -> list[str]:
        """The single fixed build argv; context on stdin; no --progress (legacy builder)."""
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
            raise InstallFailure("workspace_unsafe")
        parent = self.workspace.parent
        try:
            if (
                any(PathGuard.linked(path) for path in (parent, *parent.parents))
                or not parent.is_dir()
            ):
                raise InstallFailure("workspace_unsafe")
            if os.path.lexists(self.workspace):
                raise InstallFailure("workspace_exists")
            self.workspace.mkdir()
            for name in ("docker-config", "tmp", "logs"):
                Path(self.workspace, name).mkdir()
        except FileExistsError:
            raise InstallFailure("workspace_exists") from None
        except OSError:
            raise InstallFailure("workspace_unsafe") from None
        scope = {"container_name": self.name, "purpose": "native_install"}
        self._write(
            "scope.json", json.dumps(scope, sort_keys=True).encode(), "workspace_unsafe"
        )

    def _prepare_context(self) -> None:
        """Lineage, then each wheel verified and written once; requirements and plan last."""
        if (
            not DOCKERFILE.startswith(f"FROM {REFERENCE}\n")
            or "RUN" in DOCKERFILE
            or "#" in DOCKERFILE
        ):
            raise InstallFailure("transfer_failed")
        inputs = ClosureInputs(self.binding)
        inputs.lineage()
        self.lineage_verified = True
        here = Path(__file__).resolve().parent
        files: dict[str, str] = {}
        wheels: list[ClosureWheel] = []
        context = InstallContext(Path(self.workspace, "context.tar"))
        with context:
            context.add(DOCKERFILE_NAME, DOCKERFILE.encode("ascii"))
            for name in CHILD_FILES:
                data = ClosureInputs.read(
                    Path(here, name), CHILD_FILE_BYTES_MAX, "transfer_failed"
                )
                context.add(f"native_install/{name}", data)
                files[f"native_install/{name}"] = hashlib.sha256(data).hexdigest()
            for wheel, data in inputs.wheels():
                context.add(f"wheels/{wheel.filename}", data)
                files[f"wheels/{wheel.filename}"] = wheel.sha256
                wheels.append(wheel)
            requirements = (
                "\n".join(wheel.requirement() for wheel in wheels) + "\n"
            ).encode("utf-8")
            context.add("requirements.txt", requirements)
            files["requirements.txt"] = hashlib.sha256(requirements).hexdigest()
            plan = {
                "schema_version": 1,
                "files": files,
                "names": [wheel.name for wheel in wheels],
                "step_timeout": STEP_TIMEOUT_SECONDS,
            }
            context.add("plan.json", json.dumps(plan, sort_keys=True).encode("utf-8"))
        self.wheels = tuple(wheels)
        self.requirements_sha256 = files["requirements.txt"]
        self.context = context.digest()
        closure = [wheel.model_dump() for wheel in self.wheels]
        self._write(
            "closure.json",
            json.dumps(closure, sort_keys=True).encode(),
            "persist_failed",
        )

    def _qualify(self) -> None:
        """Base-export client, engine and base image qualification (private binding)."""
        try:
            self.qualifier._verify_client()
            self.qualifier._verify_engine()
            self.qualifier._verify_image()
        except BaseExportFailure:
            raise InstallFailure("engine_unqualified") from None
        self.engine_qualified = True

    def _stream(
        self, argv: list[str], source, handle, timeout: float, limit: int, merge: bool
    ):
        """One StreamingCommand; builder reasons translated to fixed install reasons."""
        try:
            return StreamingCommand(
                self.popen,
                self.docker.argv(argv),
                self.docker.environment(),
                str(Path(self.workspace, "tmp")),
                source,
                handle,
                self.clock,
                timeout,
                limit,
                merge_stderr=merge,
            ).run()
        except BuilderFailure as failure:
            raise InstallFailure(
                failure.reason if failure.reason in STREAM_REASONS else "output_failed"
            ) from None
        except BaseExportFailure:
            raise InstallFailure("output_failed") from None

    def _build_image(self) -> None:
        """One COPY-only build from the context on stdin; bounded log; exact iidfile."""
        iidfile = Path(self.workspace, "image.iid")
        if os.path.lexists(iidfile):
            raise InstallFailure("image_build_failed")
        try:
            handle = open(Path(self.workspace, "logs", "image-build.log"), "xb")
        except OSError:
            raise InstallFailure("image_build_failed") from None
        try:
            code, _size, _digest = self._stream(
                self.build_arguments(),
                Path(self.workspace, "context.tar"),
                handle,
                BUILD_TIMEOUT_SECONDS,
                BUILD_LOG_BYTES_MAX,
                True,
            )
        except InstallFailure as failure:
            reason = (
                "stream_unconfirmed"
                if failure.reason == "stream_unconfirmed"
                else "image_build_failed"
            )
            raise InstallFailure(reason) from None
        finally:
            try:
                handle.close()
            except Exception:
                pass
        if code != 0:
            raise InstallFailure("image_build_failed")
        raw = ClosureInputs.read(iidfile, 128, "image_unbound")
        identifier = raw.decode("ascii", "replace").strip()
        if raw not in (
            identifier.encode(),
            identifier.encode() + b"\n",
        ) or not re.fullmatch(IMAGE_ID_PATTERN, identifier):
            raise InstallFailure("image_unbound")
        self.image_id = identifier

    def _query(self, arguments: list[str], model, reason: str):
        """One fixed-template inspect; strict JSON without duplicate keys, then model."""
        try:
            code, output = self.docker.capture(arguments, QUERY_TIMEOUT_SECONDS)
            if code != 0:
                raise InstallFailure(reason)
            json.loads(
                output.decode("utf-8"), object_pairs_hook=ClosureInputs.unique_pairs
            )
            return model.model_validate_json(output)
        except (BaseExportFailure, UnicodeError, ValueError, RecursionError):
            raise InstallFailure(reason) from None

    def _inspect_image(self) -> None:
        """Exact derived ID: same Id, linux/amd64, R0 diff-ID prefix, COPY layers only."""
        facts = self._query(
            ["image", "inspect", "--format", IMAGE_TEMPLATE, self.image_id],
            InstallImageFacts,
            "image_unbound",
        )
        if not facts.bound(self.image_id, R0_DIFF_IDS):
            raise InstallFailure("image_unbound")
        self.image_bound = True

    def _create(self) -> None:
        """One create; anything but exit 0 and one exact ID line is unresolved."""
        self.create_attempted = True
        try:
            code, output = self.docker.capture(
                self.create_arguments(), CREATE_TIMEOUT_SECONDS
            )
        except BaseExportFailure:
            raise InstallFailure("create_unresolved") from None
        identifier = BaseExport._single_line(output)
        if code != 0 or identifier is None:
            raise InstallFailure("create_unresolved")
        self.container_id = identifier

    def _inspect(self) -> None:
        """Inspect only the returned ID: ownership first, then every isolation fact."""
        template = CONTAINER_TEMPLATE.replace(NAME_TOKEN, self.name)
        facts = self._query(
            ["container", "inspect", "--format", template, self.container_id],
            InstallContainerFacts,
            "container_unowned",
        )
        if not facts.owned(self.container_id, self.name):
            raise InstallFailure("container_unowned")
        self.owned = True
        if not facts.hardened(self.image_id):
            raise InstallFailure("container_unhardened")
        self.hardened = True

    def _run_container(self) -> None:
        """Start attached with stdin closed; stream the bounded frame to a new file."""
        partial = Path(self.workspace, "output.frame.partial")
        try:
            handle = open(partial, "xb")
        except OSError:
            raise InstallFailure("output_failed") from None
        try:
            code, size, digest = self._stream(
                ["start", "--attach", self.container_id],
                None,
                handle,
                RUN_TIMEOUT_SECONDS,
                OUTPUT_BYTES_MAX,
                False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        except OSError:
            raise InstallFailure("output_failed") from None
        finally:
            try:
                handle.close()
            except Exception:
                pass
        self.exit_code = code
        try:
            os.rename(partial, Path(self.workspace, "output.frame"))
        except OSError:
            raise InstallFailure("output_failed") from None
        self.output = (digest, size)

    def _verify_output(self) -> None:
        """Frame, child receipt, pip report, schemes, then the inventory as data."""
        data = ClosureInputs.read(
            Path(self.workspace, "output.frame"), OUTPUT_BYTES_MAX, "output_invalid"
        )
        if (hashlib.sha256(data).hexdigest(), len(data)) != self.output:
            raise InstallFailure("output_invalid")
        frame = InstallFrame(data)
        self.child = frame.receipt()
        self._write(
            "child-receipt.json", frame.sections["receipt.json"], "persist_failed"
        )
        self._write(
            "logs/child-logs.json", frame.sections["logs.json"], "persist_failed"
        )
        frame.logs()
        if self.exit_code != 0 or self.child.outcome != "installed":
            raise InstallFailure("child_failed")
        transfer = frame.install()
        if len(transfer.files) != self.child.file_count:
            raise InstallFailure("output_invalid")
        ReportCheck(self.wheels).verify(transfer.report)
        self.report_verified = True
        schemes = SchemeCheck(self.wheels).verify(
            frame.json("schemes.json", "scheme_invalid")
        )
        self.schemes_verified = True
        inventory = {
            path: {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
            for path, content in sorted(transfer.files.items())
        }
        encoded = json.dumps(inventory, sort_keys=True).encode("utf-8")
        self._write("report.json", transfer.report, "persist_failed")
        self._write(
            "schemes.json",
            json.dumps(schemes, sort_keys=True).encode("utf-8"),
            "persist_failed",
        )
        self._write("inventory.json", encoded, "persist_failed")
        self.inventory = (len(inventory), hashlib.sha256(encoded).hexdigest())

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

    def _write(self, relative: str, data: bytes, reason: str) -> None:
        """Create one new workspace file exclusively; never overwrite."""
        try:
            with open(Path(self.workspace, relative), "xb") as handle:
                handle.write(data)
        except OSError:
            raise InstallFailure(reason) from None
