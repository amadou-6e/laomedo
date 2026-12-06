"""Native-install checks with synthetic wheels, a fake ``Popen`` and temp dirs only.

No Docker, network, real client, real inputs or package code. Counts are
patched down so a small synthetic closure exercises the same rules. These are
synthetic protocol checks, not real-workflow acceptance. Run from
`native-install/` with `../build-inputs`, `../base-export` and
`../native-catalog` on `PYTHONPATH`.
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

from builder.models import BuildReceipt
from builder.settings import BUILD_TARGETS, INPUT_PINS
from settings import R0_DIFF_IDS, REFERENCE

from native_install.controller import NativeInstall
from native_install.errors import InstallFailure
from native_install.inputs import ClosureInputs
from native_install.models import ClosureWheel, InstallBinding
from native_install.output import InstallFrame, ReportCheck, SchemeCheck
from native_install.settings import (
    COMMAND,
    CONTAINER_USER,
    CORE_METADATA_PINS,
    CORE_REQUIREMENTS_SHA256,
    CORE_REVISION,
    DOCKERFILE,
    ENTRYPOINT,
    FRAME_MAGIC,
    LOCK_SHA256,
    MEMORY_BYTES,
    NANO_CPUS,
    NATIVE_REVISION,
    PIDS_LIMIT,
    TMPFS_OPTIONS,
)

PLAN_SHA = "ab" * 32
NATIVE_MANIFEST = "11" * 32
CORE_MANIFEST = "22" * 32
CONTAINER_ID = "ab" * 32
IMAGE = "sha256:" + "cd" * 32
NAME = "native-install-" + uuid.UUID(int=1).hex
ENVIRONMENT = {"SYSTEMROOT": r"C:\Windows", "WINDIR": r"C:\Windows"}


class Fixtures:
    """Synthetic wire and collaborator fixtures; no real integrations."""

    @staticmethod
    def wheel_file(name: str, version: str) -> tuple[str, bytes]:
        """A minimal valid pure wheel with a complete RECORD."""
        stem = f"{name.replace('-', '_')}-{version}"
        info = f"{stem}.dist-info"
        members = {
            f"{name.replace('-', '_')}/__init__.py": b"",
            f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\n".encode(),
            f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        rows = []
        for path, data in members.items():
            digest = (
                base64.urlsafe_b64encode(hashlib.sha256(data).digest())
                .rstrip(b"=")
                .decode()
            )
            rows.append(f"{path},sha256={digest},{len(data)}")
        rows.append(f"{info}/RECORD,,")
        members[f"{info}/RECORD"] = ("\n".join(rows) + "\n").encode()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for path, data in members.items():
                archive.writestr(path, data)
        return f"{stem}-py3-none-any.whl", buffer.getvalue()

    @staticmethod
    def closure():
        """Two verified closure wheels as data."""
        return tuple(
            ClosureWheel(
                name=name,
                version="1.0",
                filename=f"{name}-1.0-py3-none-any.whl",
                sha256=digest * 32,
                size=10,
                origin="lock",
                lineage=LOCK_SHA256,
            )
            for name, digest in (("alpha", "a1"), ("beta", "b2"))
        )

    @staticmethod
    def report(wheels, **item_changes):
        """A pip 25.0.1 report selecting exactly `wheels`."""
        items = [
            dict(
                {
                    "download_info": {
                        "url": "file:///in/wheels/" + wheel.filename,
                        "archive_info": {"hashes": {"sha256": wheel.sha256}},
                    },
                    "is_direct": False,
                    "requested": True,
                    "metadata": {"name": wheel.name, "version": wheel.version},
                },
                **item_changes,
            )
            for wheel in wheels
        ]
        return json.dumps(
            {"version": "1", "pip_version": "25.0.1", "install": items}
        ).encode()

    @staticmethod
    def scheme(name):
        """The expected prefix-relative scheme for one name."""
        return {
            "purelib": "lib/python3.12/site-packages",
            "platlib": "lib/python3.12/site-packages",
            "headers": f"include/python3.12/{name}",
            "scripts": "bin",
            "data": "",
        }

    @staticmethod
    def install_tar(report_bytes, files):
        """USTAR install tar in the BuildTransfer `install` grammar."""
        buffer = io.BytesIO()
        with tarfile.open(
            fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT
        ) as archive:
            for name, data in [("report.json", report_bytes)] + [
                ("root/usr/local/" + p, d) for p, d in files
            ]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    @staticmethod
    def frame(receipt, schemes, tar=b""):
        """Child output frame."""
        sections = [json.dumps(receipt).encode(), json.dumps(schemes).encode(), b"{}"]
        return (
            FRAME_MAGIC
            + b"".join(len(s).to_bytes(8, "big") + s for s in sections)
            + tar
        )

    @staticmethod
    def container_facts(**changes):
        """Owned, fully isolated inspect projection."""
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
        """R0 prefix plus four COPY layers."""
        facts = {
            "id": IMAGE,
            "os": "linux",
            "architecture": "amd64",
            "diff_ids": list(R0_DIFF_IDS) + ["sha256:" + f"{n:064x}" for n in range(4)],
            "volumes_present": False,
        }
        facts.update(changes)
        return json.dumps(facts).encode()

    @staticmethod
    def fake_context(self):
        """Stand-in for lineage and context writing (tested above)."""
        Path(self.workspace, "context.tar").write_bytes(b"context" * 100)
        self.lineage_verified = True
        self.wheels = Fixtures.closure()
        self.requirements_sha256 = "77" * 32
        self.context = ("88" * 32, 700)

    @staticmethod
    def fake_qualify(self):
        """Stand-in for base-export qualification."""
        self.engine_qualified = True


class Lineage:
    """A synthetic integrated 3 third-party (1 native + 2 core pins) + 8 built closure."""

    LOCKED = (("alpha", "1.0"), ("pyjwt", "2.15.1"), ("truststore", "0.10.4"))

    def __init__(self, root: Path, locked=LOCKED, roots=None, metadata=None, **header):
        """Write wheels, the integrated result.json and a builder receipt; keep SHAs.

        `roots` overrides `hash_root` per name; `metadata` replaces the records;
        `header` overrides descriptor fields.
        """
        self.acquisition = Path(root, "acq")
        self.built = Path(root, "built")
        self.acquisition.mkdir()
        self.built.mkdir()
        roots = roots or {}
        artifacts = []
        for name, version in locked:
            filename, data = Fixtures.wheel_file(name, version)
            Path(self.acquisition, filename).write_bytes(data)
            core = name in CORE_METADATA_PINS
            artifacts.append(
                {
                    "name": name,
                    "version": version,
                    "filename": filename,
                    "url": "https://files.invalid/" + filename,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size": len(data),
                    "hash_root": roots.get(
                        name, "pypi_https_metadata" if core else "native_lock"
                    ),
                }
            )
        if metadata is None:
            metadata = [
                {
                    "name": name,
                    "version": version,
                    "source": f"https://pypi.org/pypi/{name}/{version}/json",
                    "response_sha256": hashlib.sha256(name.encode()).hexdigest(),
                    "requires_python": ">=3.9",
                    "requires_dist": [],
                }
                for name, version in CORE_METADATA_PINS.items()
            ]
        state = dict(
            {
                "status": "assembled_hash_verified",
                "mode": "IntegratedWheels",
                "source_revision": NATIVE_REVISION,
                "lock_sha256": LOCK_SHA256,
                "plan_sha256": PLAN_SHA,
                "core_revision": CORE_REVISION,
                "core_requirements_sha256": CORE_REQUIREMENTS_SHA256,
                "artifacts": artifacts,
                "metadata": metadata,
                "package_execution": False,
                "review_deferred_by_human": True,
            },
            **header,
        )
        self.state = json.dumps(state).encode()
        Path(self.acquisition, "result.json").write_bytes(self.state)
        sdists = {pin[1]: pin[4] for pin in INPUT_PINS if pin[0] == "sdist"}
        wheels = []
        for key, kind, source, dist, version in BUILD_TARGETS:
            filename, data = Fixtures.wheel_file(dist, version)
            Path(self.built, filename).write_bytes(data)
            revision = CORE_REVISION if source == "core" else NATIVE_REVISION
            wheels.append(
                {
                    "key": key,
                    "dist": dist,
                    "version": version,
                    "filename": filename,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size": len(data),
                    "source_kind": kind,
                    "source_identity": (
                        sdists[source] if kind == "sdist" else f"{revision}:{source}"
                    ),
                }
            )
        self.receipt_doc = {
            "outcome": "built",
            "reason": None,
            "inputs_verified": True,
            "sources_verified": True,
            "transfer_sha256": "33" * 32,
            "transfer_bytes": 10,
            "native_manifest_sha256": NATIVE_MANIFEST,
            "core_manifest_sha256": CORE_MANIFEST,
            "engine_qualified": True,
            "builder_image_id": "sha256:" + "44" * 32,
            "image_bound": True,
            "container_name": "native-builder-" + "0" * 32,
            "container_id": "55" * 32,
            "container_owned": True,
            "container_hardened": True,
            "exit_code": 0,
            "output_sha256": "66" * 32,
            "output_bytes": 10,
            "child_outcome": "built",
            "child_reason": None,
            "wheels": wheels,
            "cleanup": "removed",
        }
        self.write_receipt(self.receipt_doc)

    def write_receipt(self, document):
        """(Re)write the builder receipt through the real model."""
        self.receipt = (
            BuildReceipt.model_validate_json(json.dumps(document))
            .model_dump_json()
            .encode()
        )
        Path(self.built.parent, "builder-receipt.json").write_bytes(self.receipt)

    def binding(self, **changes):
        """Binding pinned to the documents as written."""
        values = dict(
            client_path=str(Path(self.built.parent, "docker.exe")),
            acquisition_directory=str(self.acquisition),
            state_sha256=hashlib.sha256(self.state).hexdigest(),
            plan_sha256=PLAN_SHA,
            builder_receipt=str(Path(self.built.parent, "builder-receipt.json")),
            builder_receipt_sha256=hashlib.sha256(self.receipt).hexdigest(),
            built_wheels_directory=str(self.built),
            native_manifest_sha256=NATIVE_MANIFEST,
            core_manifest_sha256=CORE_MANIFEST,
        )
        values.update(changes)
        return InstallBinding(**values)


class SmallClosure(unittest.TestCase):
    """Counts patched to the synthetic 3 + 8 integrated closure; pins and roots real."""

    def setUp(self):
        """Temp root and patched counts."""
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for target, value in (("LOCKED_WHEEL_COUNT", 3), ("CLOSURE_COUNT", 11)):
            patcher = mock.patch(f"native_install.inputs.{target}", value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def refusal(self, binding) -> str:
        """Run lineage and wheel verification; return the fixed reason."""
        with self.assertRaises(InstallFailure) as raised:
            inputs = ClosureInputs(binding)
            inputs.lineage()
            list(inputs.wheels())
        return raised.exception.reason


class LineageTests(SmallClosure):
    """Pinned documents, exact files and the frozen closure."""

    def test_closure_uses_built_wheel_hashes_and_lineage(self):
        """Eleven verified wheels; built sdist deps carry their wheel hash and sdist lineage."""
        lineage = Lineage(self.root)
        inputs = ClosureInputs(lineage.binding())
        inputs.lineage()
        wheels = [wheel for wheel, _ in inputs.wheels()]
        self.assertEqual(len(wheels), 11)
        cuid = next(wheel for wheel in wheels if wheel.name == "cuid")
        self.assertEqual(cuid.origin, "built")
        self.assertIn(cuid.lineage, {pin[4] for pin in INPUT_PINS})
        self.assertEqual(cuid.requirement(), f"cuid==0.4 --hash=sha256:{cuid.sha256}")

    def test_unpinned_documents_refuse(self):
        """A state or receipt whose SHA differs from the caller pin refuses."""
        lineage = Lineage(self.root)
        self.assertEqual(
            self.refusal(lineage.binding(state_sha256="00" * 32)), "receipt_unbound"
        )
        self.assertEqual(
            self.refusal(lineage.binding(builder_receipt_sha256="00" * 32)),
            "receipt_unbound",
        )
        self.assertEqual(
            self.refusal(lineage.binding(native_manifest_sha256="00" * 32)),
            "receipt_unbound",
        )

    def test_failed_builder_receipt_refuses(self):
        """A builder receipt that is not built with removed cleanup refuses."""
        lineage = Lineage(self.root)
        document = dict(
            lineage.receipt_doc,
            outcome="failed",
            reason="cleanup_failed",
            cleanup="remove_failed",
        )
        lineage.write_receipt(document)
        self.assertEqual(self.refusal(lineage.binding()), "receipt_unbound")

    def test_duplicate_name_across_lock_and_build_refuses(self):
        """A locked wheel sharing a built distribution name is not a frozen closure."""
        lineage = Lineage(
            self.root,
            locked=(("lfx", "9.9"), ("pyjwt", "2.15.1"), ("truststore", "0.10.4")),
        )
        self.assertEqual(self.refusal(lineage.binding()), "closure_invalid")

    def test_core_pins_carry_pypi_metadata_lineage(self):
        """Native wheels keep the lock root; core pins carry core-requirements:response."""
        lineage = Lineage(self.root)
        inputs = ClosureInputs(lineage.binding())
        inputs.lineage()
        wheels = {wheel.name: wheel for wheel, _ in inputs.wheels()}
        self.assertEqual(wheels["alpha"].lineage, LOCK_SHA256)
        self.assertEqual(
            wheels["pyjwt"].lineage,
            f"{CORE_REQUIREMENTS_SHA256}:{hashlib.sha256(b'pyjwt').hexdigest()}",
        )
        self.assertEqual(wheels["truststore"].origin, "lock")

    def test_core_root_and_header_refusals(self):
        """Masquerading roots, native PyJWT 2.13, bad metadata or core header refuse."""
        pins = list(CORE_METADATA_PINS.items())
        cases = {
            "pin under native root": dict(roots={"pyjwt": "native_lock"}),
            "native under pypi root": dict(roots={"alpha": "pypi_https_metadata"}),
            "native lock pyjwt": dict(
                locked=(
                    ("alpha", "1.0"),
                    ("pyjwt", "2.13.0"),
                    ("truststore", "0.10.4"),
                ),
            ),
            "missing record": dict(metadata=[]),
            "wrong source": dict(
                metadata=[
                    {
                        "name": n,
                        "version": v,
                        "source": f"https://evil.invalid/{n}/{v}/json",
                        "response_sha256": "00" * 32,
                        "requires_python": None,
                        "requires_dist": [],
                    }
                    for n, v in pins
                ]
            ),
            "core revision": dict(core_revision="00" * 20),
            "core requirements": dict(core_requirements_sha256="00" * 32),
            "partial assembly": dict(status="started", mode="IntegratedWheels"),
        }
        for label, changes in cases.items():
            with self.subTest(label=label):
                root = Path(self.root, label.replace(" ", "-"))
                root.mkdir()
                lineage = Lineage(root, **changes)
                self.assertEqual(self.refusal(lineage.binding()), "receipt_unbound")

    def test_tampered_or_extra_wheel_refuses(self):
        """Changed bytes, or an unlisted wheel in the directory, refuse."""
        lineage = Lineage(self.root)
        path = next(lineage.acquisition.glob("alpha-*.whl"))
        path.write_bytes(path.read_bytes() + b"\0")
        self.assertEqual(self.refusal(lineage.binding()), "input_unbound")
        path.write_bytes(path.read_bytes()[:-1])
        Path(lineage.acquisition, "extra-1.0-py3-none-any.whl").write_bytes(b"x")
        self.assertEqual(self.refusal(lineage.binding()), "input_unbound")


INSTALLED = {
    "schema_version": 1,
    "outcome": "installed",
    "reason": None,
    "file_count": 1,
    "steps": [
        {"step": s, "exit_code": 0, "timed_out": False}
        for s in ("select", "install", "schemes")
    ],
}


class OutputTests(unittest.TestCase):
    """Report, scheme and frame judgement."""

    def test_report_must_select_exact_closure(self):
        """Missing item, wrong hash, direct URL or foreign location refuse."""
        wheels = Fixtures.closure()
        ReportCheck(wheels).verify(Fixtures.report(wheels))
        bad = {
            "missing": Fixtures.report(wheels[:1]),
            "hash": Fixtures.report(wheels).replace(b"a1a1a1a1", b"00000000", 1),
            "direct": Fixtures.report(wheels, is_direct=True),
            "url": Fixtures.report(wheels).replace(
                b"file:///in/wheels/", b"https://x/", 1
            ),
        }
        for label, raw in bad.items():
            with self.subTest(label=label):
                with self.assertRaises(InstallFailure) as raised:
                    ReportCheck(wheels).verify(raw)
                self.assertEqual(raised.exception.reason, "report_invalid")

    def test_schemes_exact_and_rekeyed(self):
        """Expected schemes re-key by filename; a different purelib refuses."""
        wheels = Fixtures.closure()
        result = SchemeCheck(wheels).verify(
            {w.name: Fixtures.scheme(w.name) for w in wheels}
        )
        self.assertEqual(set(result), {w.filename for w in wheels})
        bad = {w.name: Fixtures.scheme(w.name) for w in wheels}
        bad["alpha"]["purelib"] = "../escape"
        with self.assertRaises(InstallFailure) as raised:
            SchemeCheck(wheels).verify(bad)
        self.assertEqual(raised.exception.reason, "scheme_invalid")

    def test_frame_refusals(self):
        """Bad magic, truncated section, pyc or direct_url in the tree refuse."""
        good = Fixtures.install_tar(b"{}", [("lib/a.py", b"x")])
        self.assertEqual(
            InstallFrame(Fixtures.frame(INSTALLED, {}, good)).install().files,
            {"lib/a.py": b"x"},
        )
        cases = [
            b"WRONG" + Fixtures.frame(INSTALLED, {})[5:],
            Fixtures.frame(INSTALLED, {})[: len(FRAME_MAGIC) + 4],
        ]
        for data in cases:
            with self.assertRaises(InstallFailure):
                InstallFrame(data)
        for path in (
            "lib/__pycache__/a.cpython-312.pyc",
            "lib/x-1.dist-info/direct_url.json",
        ):
            with self.assertRaises(InstallFailure) as raised:
                InstallFrame(
                    Fixtures.frame(
                        INSTALLED, {}, Fixtures.install_tar(b"{}", [(path, b"x")])
                    )
                ).install()
            self.assertEqual(raised.exception.reason, "output_invalid")


class Response:
    """Scripted fake docker call."""

    def __init__(self, code=0, stdout=b"", effect=None):
        """Exit code, stdout and an optional spawn effect."""
        self.code, self.stdout, self.effect = code, stdout, effect


class FakeProcess:
    """Never runs anything."""

    def __init__(self, response):
        """Bind the response."""
        self.response = response
        self.offset = 0
        self.stdout = self
        self.stdin = self
        self.closed = False
        self.killed = threading.Event()

    def read(self, amount):
        """Scripted stdout."""
        chunk = self.response.stdout[self.offset : self.offset + amount]
        self.offset += len(chunk)
        return chunk

    def write(self, view):
        """Accept everything."""
        return len(view)

    def flush(self):
        """No-op."""

    def close(self):
        """Record close."""
        self.closed = True

    def wait(self, timeout=None):
        """Scripted code."""
        return self.response.code

    def kill(self):
        """Record kill."""
        self.killed.set()


class FakeDocker:
    """Fake `Popen` dispatching on the subcommand after the fixed CLI prefix."""

    def __init__(self, responses):
        """Map subcommand to Response."""
        self.responses = responses
        self.calls = []

    def __call__(self, argv, **kwargs):
        """One fake process; no shell."""
        assert kwargs["shell"] is False
        self.calls.append(argv[5:])
        response = self.responses[argv[5]]
        if response.effect:
            response.effect(argv)
        return FakeProcess(response)

    def commands(self):
        """Ordered subcommands."""
        return [call[0] for call in self.calls]


class RunTests(unittest.TestCase):
    """Whole host runs against scripted docker responses."""

    def setUp(self):
        """Temp workspace, default successful responses, patched collaborators."""
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        wheels = Fixtures.closure()
        output = Fixtures.frame(
            INSTALLED,
            {w.name: Fixtures.scheme(w.name) for w in wheels},
            Fixtures.install_tar(
                Fixtures.report(wheels),
                [("lib/python3.12/site-packages/alpha/__init__.py", b"")],
            ),
        )
        self.responses = {
            "build": Response(
                effect=lambda argv: Path(argv[argv.index("--iidfile") + 1]).write_bytes(
                    (IMAGE + "\n").encode()
                )
            ),
            "image": Response(stdout=Fixtures.image_facts()),
            "create": Response(stdout=(CONTAINER_ID + "\n").encode()),
            "container": Response(stdout=Fixtures.container_facts()),
            "start": Response(stdout=output),
            "rm": Response(stdout=(CONTAINER_ID + "\n").encode()),
        }
        self.docker = FakeDocker(self.responses)
        for patcher in (
            mock.patch.object(NativeInstall, "_prepare_context", Fixtures.fake_context),
            mock.patch.object(NativeInstall, "_qualify", Fixtures.fake_qualify),
            mock.patch("native_install.models.CLOSURE_COUNT", 2),
            mock.patch.dict(os.environ, ENVIRONMENT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def install(self, label="work"):
        """A NativeInstall bound to the fakes."""
        values = dict(
            client_path=str(Path(self.root, "docker.exe")),
            acquisition_directory=str(self.root),
            state_sha256="00" * 32,
            plan_sha256=PLAN_SHA,
            builder_receipt=str(Path(self.root, "r.json")),
            builder_receipt_sha256="00" * 32,
            built_wheels_directory=str(self.root),
            native_manifest_sha256=NATIVE_MANIFEST,
            core_manifest_sha256=CORE_MANIFEST,
        )
        return NativeInstall(
            InstallBinding(**values),
            Path(self.root, label),
            popen=self.docker,
            identifier=lambda: uuid.UUID(int=1),
        )

    def test_constructor_and_context_rules(self):
        """No effects on construction; COPY-only Dockerfile; no --progress or secrets."""
        install = self.install()
        self.assertEqual(self.docker.calls, [])
        self.assertFalse(Path(self.root, "work").exists())
        lines = DOCKERFILE.splitlines()
        self.assertEqual(lines[0], f"FROM {REFERENCE}")
        self.assertTrue(
            all(line.startswith("COPY ") and " /in/" in line for line in lines[1:])
        )
        arguments = install.build_arguments()
        self.assertFalse(
            {"--progress", "--secret", "--build-arg", "--ssh"} & set(arguments)
        )
        self.assertEqual(arguments[-1], "-")

    def test_success_returns_inventory(self):
        """Full proof chain: installed, inventory persisted, container removed."""
        receipt = self.install().run()
        self.assertEqual(
            (receipt.outcome, receipt.reason, receipt.cleanup),
            ("installed", None, "removed"),
        )
        self.assertEqual(receipt.inventory_files, 1)
        self.assertEqual(
            self.docker.commands(),
            ["build", "image", "create", "container", "start", "rm"],
        )
        self.assertNotIn("--interactive", self.docker.calls[2])
        create = self.docker.calls[2]
        self.assertEqual(create[create.index("--log-driver") + 1], "none")
        inventory = json.loads(Path(self.root, "work", "inventory.json").read_text())
        self.assertEqual(
            list(inventory), ["lib/python3.12/site-packages/alpha/__init__.py"]
        )

    def test_wrong_base_prefix_refuses_before_create(self):
        """Derived image not on R0: no container."""
        self.responses["image"] = Response(
            stdout=Fixtures.image_facts(diff_ids=["sha256:" + "00" * 32] * 8)
        )
        receipt = self.install().run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup), ("image_unbound", "not_created")
        )
        self.assertNotIn("create", self.docker.commands())

    def test_unowned_never_removed_and_unhardened_never_started(self):
        """Foreign label: no rm; open stdin: refused before start, owned ID removed."""
        self.responses["container"] = Response(
            stdout=Fixtures.container_facts(own_label=False)
        )
        receipt = self.install("a").run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup),
            ("container_unowned", "unresolved_candidate"),
        )
        self.assertNotIn("rm", self.docker.commands())
        self.docker.calls.clear()
        self.responses["container"] = Response(
            stdout=Fixtures.container_facts(open_stdin=True)
        )
        receipt = self.install("b").run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup), ("container_unhardened", "removed")
        )
        self.assertNotIn("start", self.docker.commands())

    def test_daemon_archive_logging_refused_before_start(self):
        """An owned container with daemon logging enabled is removed unstarted."""
        self.responses["container"] = Response(
            stdout=Fixtures.container_facts(log_driver="json-file")
        )
        receipt = self.install().run()
        self.assertEqual(
            (receipt.reason, receipt.cleanup), ("container_unhardened", "removed")
        )
        self.assertNotIn("start", self.docker.commands())

    def test_child_failure_never_installed(self):
        """Failed child is child_failed; a failed rm turns success into cleanup_failed."""
        failed = dict(
            INSTALLED,
            outcome="failed",
            reason="step_failed",
            file_count=0,
            steps=[{"step": "select", "exit_code": 1, "timed_out": False}],
        )
        self.responses["start"] = Response(code=2, stdout=Fixtures.frame(failed, {}))
        receipt = self.install("a").run()
        self.assertEqual((receipt.outcome, receipt.reason), ("failed", "child_failed"))

    def test_cleanup_failure_never_installed(self):
        """A failed removal prevents a successful installation receipt."""
        self.responses["rm"] = Response(code=1)
        receipt = self.install("b").run()
        self.assertEqual(
            (receipt.outcome, receipt.reason), ("failed", "cleanup_failed")
        )


if __name__ == "__main__":
    unittest.main()
