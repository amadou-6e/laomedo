"""Host coordinator: owned hardened containers, exact candidate comparison, sealing.

Never builds, pulls, downloads or fetches anything, never imports native code
and never touches containers it did not create. Each command runs a fixed
number of containers once; nothing is retried or replayed.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
import uuid

from pydantic import ValidationError

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import (
    BuildManifest,
    CandidateEnvelope,
    CatalogCandidate,
    SealedCatalog,
    VariantOutcome,
)
from catalog.settings import (
    BOOT_CODE,
    CONTAINER_TIMEOUT_SECONDS,
    CONTAINER_USER,
    DOCKER_COMMAND_TIMEOUT_SECONDS,
    MAX_ENVELOPE_BYTES,
    MAX_STDIN_BYTES,
    ROOT,
    TMPFS_OPTIONS,
    VARIANT_EXPECTED,
    VARIANTS,
)

IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
CONTAINER_ID = re.compile(r"^[0-9a-f]{64}$")


class FixedArgumentParser(argparse.ArgumentParser):
    """Standard-library parser whose errors become one fixed failure, never text."""

    def error(self, message: str):
        """Replace usage/message printing with a fixed code."""
        raise CatalogFailure(CatalogPhase.ENVIRONMENT, "arguments_invalid")

    def exit(self, status: int = 0, message: str | None = None):
        """No parser-initiated exit or output."""
        raise CatalogFailure(CatalogPhase.ENVIRONMENT, "arguments_invalid")


class DockerCommand:
    """One owned docker CLI process with a streamed output bound and a deadline.

    A reader thread stores at most `limit` bytes and stops at the first byte
    beyond it; a feeder thread writes stdin. The caller waits on events with
    finite timeouts only, never joins a thread. On timeout, overflow or a read
    failure only this CLI process is killed (with a bounded wait); the owned
    container is removed afterwards by `OwnedContainer`. Nothing is retried.
    """

    CHUNK_BYTES = 65536
    KILL_WAIT_SECONDS = 5

    def __init__(
        self, argv: list[str], stdin: bytes, timeout: float, limit: int, popen
    ) -> None:
        """Bind the fixed argv, stdin bytes, wall-clock budget and output bound."""
        self.argv = argv
        self.stdin = stdin
        self.timeout = timeout
        self.limit = limit
        self.popen = popen
        self.process = None
        self.buffer = bytearray()
        self.overflow = False
        self.read_failed = False
        self.stdin_failed = False
        self.finished = threading.Event()
        self.fed = threading.Event()

    def run(self) -> tuple[int, bytes]:
        """Start, stream, wait within the deadline; fixed codes on every failure."""
        deadline = time.monotonic() + self.timeout
        try:
            self.process = self.popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
        except OSError:
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_unavailable") from None
        threading.Thread(target=self.feed, daemon=True).start()
        threading.Thread(target=self.read, daemon=True).start()
        if not self.finished.wait(max(0.0, deadline - time.monotonic())):
            self.terminate()
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_timeout")
        if self.overflow:
            self.terminate()
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_output_too_large")
        if self.read_failed:
            self.terminate()
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_output_failed")
        try:
            code = self.process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            self.terminate()
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_timeout") from None
        if (
            not self.fed.wait(max(0.0, deadline - time.monotonic()))
            or self.stdin_failed
        ):
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_stdin_failed")
        return code, bytes(self.buffer)

    def feed(self) -> None:
        """Write all stdin then close; a short write or broken pipe is recorded."""
        try:
            remaining = memoryview(self.stdin)
            while remaining:
                written = self.process.stdin.write(remaining)
                if type(written) is not int or not 0 < written <= len(remaining):
                    raise OSError()
                remaining = remaining[written:]
        except (OSError, ValueError):
            self.stdin_failed = True
        finally:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                self.stdin_failed = True
            self.fed.set()

    def read(self) -> None:
        """Read stdout in chunks, keeping at most `limit` bytes."""
        try:
            while True:
                chunk = self.process.stdout.read1(self.CHUNK_BYTES)
                if not chunk:
                    break
                if len(self.buffer) + len(chunk) > self.limit:
                    self.overflow = True
                    break
                self.buffer += chunk
        except (OSError, ValueError):
            self.read_failed = True
        finally:
            self.finished.set()

    def terminate(self) -> None:
        """Kill only this owned CLI process; bounded wait, outcome stays a failure."""
        try:
            self.process.kill()
            self.process.wait(timeout=self.KILL_WAIT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            pass


class DockerCli:
    """Run one fixed docker argv without a shell, with timeout and output bound."""

    def __init__(
        self, executable: str = "docker", runner=None, popen=subprocess.Popen
    ) -> None:
        """Bind the client; `runner` is an optional completed-result fake for tests.

        Without a runner every command is a streamed, bounded `DockerCommand`.
        """
        self.executable = executable
        self.runner = runner
        self.popen = popen

    def run(
        self,
        arguments: list[str],
        stdin: bytes = b"",
        timeout: int = DOCKER_COMMAND_TIMEOUT_SECONDS,
    ) -> tuple[int, bytes]:
        """Return the exit code and bounded stdout; stderr is discarded."""
        argv = [self.executable, *arguments]
        if self.runner is None:
            return DockerCommand(
                argv, stdin, timeout, MAX_ENVELOPE_BYTES, self.popen
            ).run()
        try:
            result = self.runner(
                argv,
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_timeout") from None
        except OSError:
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_unavailable") from None
        if len(result.stdout) > MAX_ENVELOPE_BYTES:
            raise CatalogFailure(CatalogPhase.CONTAINER, "docker_output_too_large")
        return result.returncode, result.stdout


class OwnedContainer:
    """One uniquely named container: create, inspect hardening, start, remove by ID."""

    LABEL = "laomedo.native-catalog"
    ENTRYPOINT = ["python"]

    def __init__(
        self, docker: DockerCli, image_id: str, arguments: tuple[str, ...]
    ) -> None:
        """Bind the exact image ID and fixed module arguments; no docker call."""
        if not IMAGE_ID.fullmatch(image_id):
            raise CatalogFailure(CatalogPhase.CONTAINER, "image_id_invalid")
        self.docker = docker
        self.image_id = image_id
        self.command = ["-E", "-s", "-c", BOOT_CODE, *arguments]
        self.name = f"native-catalog-{uuid.uuid4().hex}"
        self.container_id: str | None = None
        self.owned = False

    def create_arguments(self) -> list[str]:
        """Fixed hardened `docker create` argv."""
        return [
            "create",
            "--name",
            self.name,
            "--label",
            f"{self.LABEL}={self.name}",
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--pids-limit",
            "64",
            "--memory",
            "2147483648",
            "--memory-swap",
            "2147483648",
            "--cpus",
            "2",
            "--user",
            CONTAINER_USER,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--tmpfs",
            f"{ROOT}:{TMPFS_OPTIONS}",
            "--interactive",
            "--entrypoint",
            self.ENTRYPOINT[0],
            self.image_id,
            *self.command,
        ]

    def run(self, stdin: bytes = b"") -> tuple[int, bytes]:
        """Create, verify before start, start attached, always remove the owned ID.

        Returns the attached exit status with the bounded output; the caller
        decides, and never treats a nonzero status as success. A failure during
        verify/start is kept even when removal also fails (then reported as
        `cleanup_failed_after_failure`, never as success or plain cleanup).
        """
        code, output = self.docker.run(self.create_arguments())
        identifier = output.decode("ascii", errors="replace").strip()
        if code != 0 or not CONTAINER_ID.fullmatch(identifier):
            # Ambiguous: no retry and no removal of anything not proven owned.
            raise CatalogFailure(CatalogPhase.CONTAINER, "create_failed")
        self.container_id = identifier
        try:
            self.verify_hardening()
            code, output = self.docker.run(
                ["start", "--attach", "--interactive", identifier],
                stdin=stdin,
                timeout=CONTAINER_TIMEOUT_SECONDS,
            )
        except BaseException:
            if not self.owned:
                raise
            try:
                self.remove()
            except CatalogFailure:
                raise CatalogFailure(
                    CatalogPhase.CONTAINER, "cleanup_failed_after_failure"
                ) from None
            raise
        self.remove()
        return code, output

    def verify_hardening(self) -> None:
        """Inspect the created, unstarted container; any deviation refuses."""
        code, output = self.docker.run(["container", "inspect", self.container_id])
        try:
            if code != 0:
                raise ValueError
            (details,) = json.loads(output)
            config, host = details["Config"], details["HostConfig"]
            self.owned = (
                details["Id"] == self.container_id
                and details["Name"] == "/" + self.name
                and config["Labels"].get(self.LABEL) == self.name
            )
            hardened = (
                self.owned
                and details["Id"] == self.container_id
                and details["Name"] == "/" + self.name
                and details["Image"] == self.image_id
                and details["State"]["Status"] == "created"
                and details["State"]["Running"] is False
                and details["State"]["StartedAt"] == "0001-01-01T00:00:00Z"
                and not details["Mounts"]
                and config["User"] == CONTAINER_USER
                and config["Labels"].get(self.LABEL) == self.name
                and config["Entrypoint"] == self.ENTRYPOINT
                and config["Cmd"] == self.command
                and not config.get("ExposedPorts")
                and not config.get("Volumes")
                and host["NetworkMode"] == "none"
                and host["ReadonlyRootfs"] is True
                and host["Privileged"] is False
                and host["Memory"] == 2147483648
                and host["MemorySwap"] == 2147483648
                and host["NanoCpus"] == 2000000000
                and host["PidsLimit"] == 64
                and host["CapDrop"] == ["ALL"]
                and not host.get("CapAdd")
                and host["SecurityOpt"] == ["no-new-privileges"]
                and host["Tmpfs"] == {ROOT: TMPFS_OPTIONS}
                and not host.get("PortBindings")
                and not host.get("Binds")
                and not host.get("Mounts")
                and not host.get("VolumesFrom")
                and not host.get("Devices")
                and host.get("PidMode", "") == ""
                # NC-4: the harness parent must be PID 1, so no injected init.
                and (host.get("Init") is None or host.get("Init") is False)
                and host.get("UsernsMode", "") == ""
                and host.get("IpcMode") in ("private", "shareable")
            )
        except (ValueError, TypeError, KeyError, AttributeError):
            hardened = False
        if not hardened:
            raise CatalogFailure(CatalogPhase.CONTAINER, "hardening_mismatch")

    def remove(self) -> None:
        """Remove only the owned container ID; failure is reported, not retried."""
        if not self.owned:
            raise CatalogFailure(CatalogPhase.CONTAINER, "container_unowned")
        code, _ = self.docker.run(["rm", "--force", self.container_id])
        if code != 0:
            raise CatalogFailure(CatalogPhase.CONTAINER, "cleanup_failed")


class CatalogCoordinator:
    """Seal two equal candidates against the trusted manifest; drive variants."""

    def __init__(self, docker: DockerCli, image_id: str, manifest_bytes: bytes) -> None:
        """Parse the independently supplied manifest; the image ID is exact."""
        if not IMAGE_ID.fullmatch(image_id):
            raise CatalogFailure(CatalogPhase.CONTAINER, "image_id_invalid")
        try:
            self.manifest = BuildManifest.model_validate_json(manifest_bytes)
        except ValidationError:
            raise CatalogFailure(CatalogPhase.BINDING, "manifest_invalid") from None
        self.docker = docker
        self.image_id = image_id
        self.manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()

    def container(
        self, arguments: tuple[str, ...], stdin: bytes = b""
    ) -> tuple[int, bytes]:
        """One fresh owned container run: exit status and bounded output."""
        return OwnedContainer(self.docker, self.image_id, arguments).run(stdin)

    @staticmethod
    def unparsed(code: int) -> CatalogFailure:
        """Failure for output that is neither a success nor a failure document."""
        if code not in (0, 1):
            return CatalogFailure(CatalogPhase.CONTAINER, "container_exit_invalid")
        return CatalogFailure(CatalogPhase.OUTPUT, "envelope_invalid")

    @staticmethod
    def reported(envelope: CandidateEnvelope, code: int) -> CatalogFailure:
        """A failure envelope keeps its fixed phase/code only with exit status 1."""
        if code != 1:
            return CatalogFailure(CatalogPhase.CONTAINER, "exit_status_mismatch")
        return CatalogFailure(envelope.phase, envelope.code)

    def candidate(self) -> CatalogCandidate:
        """One fresh bootstrap container; success requires a candidate AND exit 0."""
        code, output = self.container(("catalog.bootstrap",))
        try:
            envelope = CandidateEnvelope.model_validate_json(output)
        except ValidationError:
            raise self.unparsed(code) from None
        if envelope.status == "failure":
            raise self.reported(envelope, code)
        if code != 0:
            raise CatalogFailure(CatalogPhase.CONTAINER, "exit_status_mismatch")
        return envelope.candidate

    def seal(self) -> SealedCatalog:
        """Two independent fresh candidates must match each other and the manifest."""
        first = self.candidate()
        second = self.candidate()
        if not first.matches(second):
            raise CatalogFailure(CatalogPhase.SEAL, "candidates_differ")
        self.manifest.verify(first)
        self.manifest.verify(second)
        return SealedCatalog(
            version=1,
            complete=True,
            image_id=self.image_id,
            manifest_sha256=self.manifest_sha256,
            candidate=first,
        )

    def variant(self, sealed_bytes: bytes, variant: str) -> VariantOutcome:
        """One variant container fed the previously sealed artifact."""
        if variant not in VARIANTS:
            raise CatalogFailure(CatalogPhase.VARIANT, "variant_unknown")
        if len(sealed_bytes) > MAX_STDIN_BYTES:
            raise CatalogFailure(CatalogPhase.VARIANT, "sealed_too_large")
        try:
            sealed = SealedCatalog.model_validate_json(sealed_bytes)
        except ValidationError:
            raise CatalogFailure(CatalogPhase.VARIANT, "sealed_invalid") from None
        if (
            sealed.image_id != self.image_id
            or sealed.manifest_sha256 != self.manifest_sha256
        ):
            raise CatalogFailure(CatalogPhase.VARIANT, "sealed_binding_mismatch")
        self.manifest.verify(sealed.candidate)
        code, output = self.container(("catalog.variants", variant), stdin=sealed_bytes)
        try:
            outcome = VariantOutcome.model_validate_json(output)
        except ValidationError:
            try:
                envelope = CandidateEnvelope.model_validate_json(output)
            except ValidationError:
                raise self.unparsed(code) from None
            if envelope.status != "failure":
                raise CatalogFailure(CatalogPhase.OUTPUT, "envelope_invalid") from None
            raise self.reported(envelope, code) from None
        if code != 0:
            raise CatalogFailure(CatalogPhase.CONTAINER, "exit_status_mismatch")
        if outcome.variant != variant:
            raise CatalogFailure(CatalogPhase.VARIANT, "outcome_variant_mismatch")
        expected = {VARIANT_EXPECTED[variant]}
        if variant == "baseline" and sealed.candidate.seeded_tables:
            expected = {
                "secret_configuration_unclassified",
                "unsupported_populated_table",
            }
        if outcome.outcome not in expected:
            raise CatalogFailure(CatalogPhase.VARIANT, "outcome_unexpected")
        return outcome

    @classmethod
    def main(cls, argv: list[str], docker: DockerCli | None = None) -> int:
        """Fixed CLI; prints one JSON document; failures print only phase and code.

        Argument errors are parsed inside the same boundary and print only
        `environment/arguments_invalid`, never argv text or paths.
        """
        parser = FixedArgumentParser(prog="catalog.coordinator", add_help=False)
        commands = parser.add_subparsers(dest="command", required=True)
        seal = commands.add_parser("seal", add_help=False)
        variant = commands.add_parser("variant", add_help=False)
        for command in (seal, variant):
            command.add_argument("--image", required=True)
            command.add_argument("--manifest", required=True)
        seal.add_argument("--output", required=True)
        variant.add_argument("--sealed", required=True)
        variant.add_argument("--variant", required=True, choices=VARIANTS)
        try:
            arguments = parser.parse_args(argv)
            coordinator = cls(
                docker or DockerCli(), arguments.image, cls.read(arguments.manifest)
            )
            if arguments.command == "seal":
                document = coordinator.seal().model_dump_json()
                try:
                    with open(arguments.output, "x", encoding="ascii") as output:
                        output.write(document)
                except OSError:
                    raise CatalogFailure(
                        CatalogPhase.SEAL, "output_unwritable"
                    ) from None
                print(json.dumps({"status": "sealed"}))
            else:
                print(
                    coordinator.variant(
                        cls.read(arguments.sealed), arguments.variant
                    ).model_dump_json()
                )
        except CatalogFailure as error:
            print(json.dumps({"phase": error.phase.value, "code": error.code}))
            return 1
        return 0

    @staticmethod
    def read(path: str) -> bytes:
        """Bounded read of one explicitly named input file."""
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_STDIN_BYTES + 1)
        except OSError:
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "input_unreadable") from None
        if len(data) > MAX_STDIN_BYTES:
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "input_too_large")
        return data


if __name__ == "__main__":
    raise SystemExit(CatalogCoordinator.main(sys.argv[1:]))
