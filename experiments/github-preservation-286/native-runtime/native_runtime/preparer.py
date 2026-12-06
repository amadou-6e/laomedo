"""Prepare the expected manifest, then assemble the runtime context and image.

Classes only. `RuntimePreparer.run` is the only effectful entry point. The
image step composes a `NativeInstall` (never `.run()`) and binds to its
PRIVATE `_qualify`, `_build_image` and `_query`; any change there requires
rechecking. The image build runs only the pinned base's pip uninstaller in
an intermediate build container. Native application code does not run here.
"""

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from builder.sources import PathGuard
from catalog.errors import CatalogFailure
from catalog.manifest import InventoryAttribution
from catalog.models import BuildManifest, FileDigest, ManifestReceipt
from native_install.controller import NativeInstall
from native_install.errors import InstallFailure
from pydantic import ValidationError
from settings import R0_DIFF_IDS, REFERENCE

from native_runtime.context import RuntimeContext
from native_runtime.errors import RuntimeFailure
from native_runtime.evidence import BaseSets, HarnessSource, InstallEvidence
from native_runtime.models import RuntimeBinding, RuntimeImageFacts, RuntimeReceipt
from native_runtime.settings import (
    DOCKERFILE,
    DOCKERFILE_NAME,
    HARNESS_MODE,
    INSTALL_MODE,
    NATIVE_REVISION,
    PYTHON_VERSION,
    SQLITE_VERSION,
)
from native_install.settings import IMAGE_TEMPLATE


class RuntimePreparer:
    """One run: install evidence, base sets, harness, manifest, context, optional image."""

    def __init__(
        self,
        binding: RuntimeBinding,
        workspace: Path,
        build_image: bool = False,
        popen=subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Bind inputs; no I/O."""
        self.binding = binding
        self.workspace = Path(workspace)
        self.build_image = build_image
        self.popen = popen
        self.clock = clock
        self.install = InstallEvidence(binding)
        self.base = BaseSets(Path(binding.base_archive))
        self.harness = HarnessSource(
            Path(binding.harness_directory), binding.harness_files
        )
        self.state = {
            "install_verified": False,
            "base_verified": False,
            "harness_verified": False,
            "manifest_sha256": None,
            "manifest_receipt_sha256": None,
            "attributed_files": 0,
            "context_sha256": None,
            "context_bytes": None,
            "engine_qualified": False,
            "image_id": None,
            "image_bound": False,
        }

    def run(self) -> RuntimeReceipt:
        """Run once; persist the receipt last; return it, or raise if unpersisted."""
        self._prepare_workspace()
        reason = None
        try:
            self.install.verify()
            self.state["install_verified"] = True
            self.base.verify()
            self.state["base_verified"] = True
            self.harness.verify()
            self.state["harness_verified"] = True
            self._manifest()
            self._context()
            if self.build_image:
                self._image()
        except RuntimeFailure as failure:
            reason = failure.reason
        except Exception:
            reason = "unexpected_failure"
        if reason is not None:
            outcome = "failed"
        else:
            outcome = "built" if self.build_image else "prepared"
        try:
            receipt = RuntimeReceipt(
                outcome=outcome,
                reason=reason,
                install_receipt_sha256=self.binding.install_receipt_sha256,
                **self.state,
            )
        except ValueError:
            raise RuntimeFailure("receipt_invalid") from None
        self._write(
            "receipt.json", receipt.model_dump_json().encode(), "receipt_write_failed"
        )
        return receipt

    def _prepare_workspace(self) -> None:
        """Absolute, new, unlinked parents; the layout the composed CLI helpers expect."""
        if not self.workspace.is_absolute():
            raise RuntimeFailure("workspace_unsafe")
        parent = self.workspace.parent
        try:
            if (
                any(PathGuard.linked(path) for path in (parent, *parent.parents))
                or not parent.is_dir()
            ):
                raise RuntimeFailure("workspace_unsafe")
            if os.path.lexists(self.workspace):
                raise RuntimeFailure("workspace_exists")
            self.workspace.mkdir()
            for name in ("docker-config", "tmp", "logs"):
                Path(self.workspace, name).mkdir()
        except FileExistsError:
            raise RuntimeFailure("workspace_exists") from None
        except OSError:
            raise RuntimeFailure("workspace_unsafe") from None

    def _manifest(self) -> None:
        """Canonical attribution, then manifest and receipt written before any image."""
        if not any(
            wheel.name == "pip" and wheel.version == "26.2.1"
            for wheel in self.install.closure
        ):
            raise RuntimeFailure("attribution_failed")
        try:
            sets, attributions = InventoryAttribution(
                self.install.schemes,
                (self.base.unowned,),
                self.harness.file_set,
            ).attribute(self.install.wheels, self.install.files)
        except CatalogFailure:
            raise RuntimeFailure("attribution_failed") from None
        try:
            manifest = BuildManifest(
                version=1,
                native_revision=NATIVE_REVISION,
                python_version=PYTHON_VERSION,
                sqlite_version=SQLITE_VERSION,
                file_sets=sets,
                entry_points=(),
                runtime_files=self._runtime_files(),
            )
            encoded = manifest.model_dump_json().encode("utf-8")
            digest = hashlib.sha256(encoded).hexdigest()
            receipt = ManifestReceipt(
                wheels=tuple(
                    sorted(
                        (wheel.wheel for wheel in self.install.wheels),
                        key=lambda w: w.filename,
                    )
                ),
                attributions=attributions,
                manifest_sha256=digest,
            )
        except (ValidationError, ValueError):
            raise RuntimeFailure("manifest_invalid") from None
        receipt_bytes = receipt.model_dump_json().encode("utf-8")
        self._write("expected-manifest.json", encoded, "persist_failed")
        self._write("manifest-receipt.json", receipt_bytes, "persist_failed")
        self.state["manifest_sha256"] = digest
        self.state["manifest_receipt_sha256"] = hashlib.sha256(
            receipt_bytes
        ).hexdigest()
        self.state["attributed_files"] = len(attributions)

    def _runtime_files(self) -> tuple[FileDigest, ...]:
        """Independent root-relative base/install mapping candidates, never a run's maps.

        Observations admit only canonical FileDigest paths. Noncanonical base
        documentation/resource names cannot appear in an admitted observation;
        their bytes remain bound by the verified complete public base archive.
        """
        expected = {
            item.path: item.sha256
            for item in self.base.entries
            if item.kind in ("regular", "hardlink") and FileDigest.canonical(item.path)
        }
        # The fixed runtime recipe uninstalls only the old base pip before COPY.
        for item in self.base.pip.files:
            expected.pop("usr/local/" + item.path, None)
        for path, data in self.install.files.items():
            absolute = "usr/local/" + path
            if absolute in expected:
                raise RuntimeFailure("attribution_failed")
            expected[absolute] = hashlib.sha256(data).hexdigest()
        return tuple(
            FileDigest(path=path, sha256=sha) for path, sha in sorted(expected.items())
        )

    def _context(self) -> None:
        """Dockerfile, verified install bytes under prefix/, harness under catalog/."""
        if (
            not DOCKERFILE.startswith(f"FROM {REFERENCE}\n")
            or DOCKERFILE.count("RUN ") != 1
            or "#" in DOCKERFILE
        ):
            raise RuntimeFailure("context_failed")
        if not any(
            wheel.name == "pip" and wheel.version == "26.2.1"
            for wheel in self.install.closure
        ):
            raise RuntimeFailure("context_failed")
        context = RuntimeContext(Path(self.workspace, "context.tar"))
        with context:
            context.add(DOCKERFILE_NAME, DOCKERFILE.encode("ascii"), HARNESS_MODE)
            for path, data in sorted(self.install.files.items()):
                context.add("prefix/" + path, data, INSTALL_MODE)
            for path, data in sorted(self.harness.files.items()):
                context.add(path, data, HARNESS_MODE)
        self.state["context_sha256"], self.state["context_bytes"] = context.digest()

    def _image(self) -> None:
        """Qualify, remove base pip and copy verified files; inspect the retained image."""
        if self.binding.client_path != self.binding.install.client_path:
            raise RuntimeFailure("engine_unqualified")
        builder = NativeInstall(
            self.binding.install, self.workspace, popen=self.popen, clock=self.clock
        )
        try:
            builder._qualify()
        except InstallFailure:
            raise RuntimeFailure("engine_unqualified") from None
        self.state["engine_qualified"] = True
        try:
            builder._build_image()
        except InstallFailure:
            raise RuntimeFailure("image_build_failed") from None
        self.state["image_id"] = builder.image_id
        try:
            facts = builder._query(
                ["image", "inspect", "--format", IMAGE_TEMPLATE, builder.image_id],
                RuntimeImageFacts,
                "image_unbound",
            )
        except InstallFailure:
            raise RuntimeFailure("image_unbound") from None
        if not facts.bound(builder.image_id, R0_DIFF_IDS):
            raise RuntimeFailure("image_unbound")
        self.state["image_bound"] = True

    def _write(self, relative: str, data: bytes, reason: str) -> None:
        """Create one new workspace file exclusively; never overwrite."""
        try:
            with open(Path(self.workspace, relative), "xb") as handle:
                handle.write(data)
        except OSError:
            raise RuntimeFailure(reason) from None
