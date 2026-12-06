"""Run the isolated catalog tests through the qualified, credential-free client.

No package code is imported on the host. Native code runs only in the inspected
containers owned by CatalogCoordinator. Results are experimental evidence, not
permission to inspect or migrate a personal installation.
"""

import hashlib
import json
import os
from pathlib import Path
import time

from builder.controller import StreamingCommand
from builder.errors import BuilderFailure
from builder.sources import PathGuard
from catalog.coordinator import CatalogCoordinator, OwnedContainer
from catalog.errors import CatalogFailure, CatalogPhase
from catalog.settings import MAX_ENVELOPE_BYTES, MAX_STDIN_BYTES, VARIANTS
from errors import BaseExportFailure
from export import BaseExport
from models import ExportBinding
from settings import R0_DIFF_IDS

from native_install.settings import IMAGE_TEMPLATE
from native_runtime.models import RuntimeImageFacts, RuntimeReceipt


class QualifiedCatalogDocker:
    """Bridge the existing catalog driver to the explicit client/config/pipe/env."""

    def __init__(self, client, workspace: Path) -> None:
        """Retain the already-qualified transport and owned output directory."""
        self.client = client
        self.workspace = workspace
        self.sequence = 0

    def run(self, arguments: list[str], stdin: bytes = b"", timeout: int = 60):
        """One bounded command, closed or file-fed stdin, retained bounded stdout."""
        if len(stdin) > MAX_STDIN_BYTES:
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "input_too_large")
        self.sequence += 1
        prefix = f"command-{self.sequence:03d}"
        source = None
        if stdin:
            source = self.workspace / (prefix + ".input")
            with source.open("xb") as output:
                output.write(stdin)
        destination = self.workspace / (prefix + ".output")
        try:
            with destination.open("xb") as output:
                code, size, digest = StreamingCommand(
                    self.client.popen,
                    self.client.argv(arguments),
                    self.client.environment(),
                    str(self.workspace / "tmp"),
                    source,
                    output,
                    time.monotonic,
                    timeout,
                    MAX_ENVELOPE_BYTES,
                ).run()
                output.flush()
                os.fsync(output.fileno())
            data = destination.read_bytes()
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise CatalogFailure(
                    CatalogPhase.CONTAINER, "docker_output_unconfirmed"
                )
            return code, data
        except (BuilderFailure, BaseExportFailure, OSError):
            raise CatalogFailure(
                CatalogPhase.CONTAINER, "docker_command_failed"
            ) from None


class CatalogValidation:
    """Dependency check, two fresh native catalogs, then every fixed variant."""

    def __init__(
        self, client_path: str, runtime: Path, receipt_sha256: str, workspace: Path
    ):
        """Bind caller-pinned public inputs and a new owned output directory; no I/O."""
        self.client_path = client_path
        self.runtime = Path(runtime)
        self.receipt_sha256 = receipt_sha256
        self.workspace = Path(workspace)

    def write(self, name: str, data: bytes) -> None:
        """Create one evidence file exclusively."""
        with (self.workspace / name).open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())

    def run(self) -> dict:
        """Run all stages, retaining fixed failures and every completed result."""
        parent = self.workspace.parent
        if (
            not self.workspace.is_absolute()
            or not parent.is_dir()
            or any(PathGuard.linked(path) for path in (parent, *parent.parents))
            or os.path.lexists(self.workspace)
        ):
            raise ValueError("unsafe validation workspace")
        self.workspace.mkdir()
        for name in ("docker-config", "tmp"):
            (self.workspace / name).mkdir()
        report = {
            "outcome": "failed",
            "personal_data": False,
            "network": "none",
            "host_mounts": False,
            "review_deferred": True,
            "pip_check": False,
            "catalog_sealed": False,
            "variants": [],
        }
        try:
            raw = PathGuard.read_regular(
                self.runtime / "receipt.json", 256 * 1024, "input_unbound"
            )
            if hashlib.sha256(raw).hexdigest() != self.receipt_sha256:
                raise CatalogFailure(CatalogPhase.BINDING, "runtime_receipt_unbound")
            receipt = RuntimeReceipt.model_validate_json(raw)
            if receipt.outcome != "built":
                raise CatalogFailure(CatalogPhase.BINDING, "runtime_receipt_unbound")
            manifest = PathGuard.read_regular(
                self.runtime / "expected-manifest.json",
                MAX_STDIN_BYTES,
                "input_unbound",
            )
            if hashlib.sha256(manifest).hexdigest() != receipt.manifest_sha256:
                raise CatalogFailure(CatalogPhase.BINDING, "manifest_unbound")
            qualification = BaseExport(
                ExportBinding(client_path=self.client_path), self.workspace
            )
            qualification._verify_client()
            qualification._verify_engine()
            qualification._verify_image()
            client = QualifiedCatalogDocker(qualification.docker, self.workspace)
            code, output = client.run(
                ["image", "inspect", "--format", IMAGE_TEMPLATE, receipt.image_id]
            )
            if code or not RuntimeImageFacts.model_validate_json(output).bound(
                receipt.image_id, R0_DIFF_IDS
            ):
                raise CatalogFailure(CatalogPhase.BINDING, "runtime_image_unbound")
            report["image_id"] = receipt.image_id
            code, output = OwnedContainer(
                client, receipt.image_id, ("pip", "check")
            ).run()
            self.write("pip-check.log", output)
            if code:
                raise CatalogFailure(CatalogPhase.BINDING, "pip_check_failed")
            report["pip_check"] = True
            coordinator = CatalogCoordinator(client, receipt.image_id, manifest)
            sealed = coordinator.seal()
            encoded = sealed.model_dump_json().encode()
            self.write("sealed-catalog.json", encoded)
            report["catalog_sealed"] = True
            report["seeded_tables"] = list(sealed.candidate.seeded_tables)
            report["runtime_mapped_files"] = len(sealed.candidate.runtime_files)
            for variant in VARIANTS:
                result = coordinator.variant(encoded, variant)
                self.write(f"variant-{variant}.json", result.model_dump_json().encode())
                report["variants"].append(result.model_dump())
            report["outcome"] = "passed"
        except CatalogFailure as failure:
            report.update(phase=failure.phase.value, reason=failure.code)
        except (BaseExportFailure, BuilderFailure, ValueError, OSError):
            report.update(phase="host", reason="validation_input_or_transport_failed")
        self.write("result.json", json.dumps(report, sort_keys=True).encode())
        return report
