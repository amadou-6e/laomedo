"""Runtime-preparation checks with synthetic data and temp dirs only.

No Docker, network, real archives or package code. Synthetic protocol checks,
not real-workflow acceptance. Run from `native-runtime/` with
`../native-install`, `../build-inputs`, `../base-export` and
`../native-catalog` on `PYTHONPATH`.
"""

import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from catalog.models import RuntimeEntry
from catalog.records import BaseCacheRecord
from native_install.models import InstallBinding
from settings import R0_DIFF_IDS, REFERENCE

from native_runtime.context import RuntimeContext
from native_runtime.errors import RuntimeFailure
from native_runtime.evidence import BaseSets, HarnessSource
from native_runtime.models import RuntimeBinding, RuntimeImageFacts, RuntimeReceipt
from native_runtime.preparer import RuntimePreparer
from native_runtime.settings import DOCKERFILE, PIP_DIST_INFO, SITE

PIP = f"{SITE}/{PIP_DIST_INFO}"
HARNESS = {f"m{n}.py": b"# %d\n" % n for n in range(9)}


GOOD = {
    f"{PIP}/METADATA": b"Name: pip\n",
    f"{SITE}/pip/__init__.py": b"",
    f"{SITE}/stray.pth": b"x",
}


class Fixtures:
    """Synthetic runtime input builders; no native execution."""

    @staticmethod
    def sha(data: bytes) -> str:
        """Hex SHA-256."""
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def base(files: dict[str, bytes], links=(), record_rows=None):
        """Synthetic (tar bytes, BaseView-like entries) with a pip RECORD."""
        rows = (
            record_rows
            if record_rows is not None
            else [
                *(
                    f"{p[len(SITE) + 1:]},sha256=x,1"
                    for p in files
                    if p.startswith(SITE + "/pip")
                ),
                "../../../bin/pip,sha256=x,1",
                f"{PIP_DIST_INFO}/RECORD,,",
            ]
        )
        record = ("\n".join(rows) + "\n").encode()
        files = dict(
            files, **{f"{PIP}/RECORD": record, "usr/local/bin/pip": b"#!pip\n"}
        )
        buffer = io.BytesIO()
        with tarfile.open(
            fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT
        ) as archive:
            for path, data in files.items():
                info = tarfile.TarInfo(path)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        entries = {
            p: RuntimeEntry(
                path=p, kind="regular", sha256=Fixtures.sha(d), link_target=None
            )
            for p, d in files.items()
        }
        for path in links:
            entries[path] = RuntimeEntry(
                path=path, kind="symlink", sha256=None, link_target="x"
            )
        return buffer.getvalue(), entries

    @staticmethod
    def binding(root: Path) -> RuntimeBinding:
        """A binding over unused temp paths."""
        install = InstallBinding(
            client_path=str(Path(root, "docker.exe")),
            acquisition_directory=str(root),
            state_sha256="00" * 32,
            plan_sha256="00" * 32,
            builder_receipt=str(Path(root, "r.json")),
            builder_receipt_sha256="00" * 32,
            built_wheels_directory=str(root),
            native_manifest_sha256="00" * 32,
            core_manifest_sha256="00" * 32,
        )
        return RuntimeBinding(
            client_path=install.client_path,
            install=install,
            install_workspace=str(root),
            install_receipt_sha256="00" * 32,
            base_archive=str(Path(root, "rootfs.tar")),
            harness_directory=str(root),
            harness_files={name: Fixtures.sha(data) for name, data in HARNESS.items()},
        )


class BaseSetTests(unittest.TestCase):
    """pip RECORD resolution and the unowned set, from data only."""

    def test_only_pinned_absent_hashless_cache_with_source_can_be_omitted(self):
        rows = [
            "pip/__init__.py,sha256=x,0",
            "pip/__pycache__/__init__.cpython-312.pyc,,",
            "../../../bin/pip,sha256=x,1",
            f"{PIP_DIST_INFO}/RECORD,,",
        ]
        data, entries = Fixtures.base(GOOD, record_rows=rows)
        record = BaseSets.member(data, f"{PIP}/RECORD", entries[f"{PIP}/RECORD"].sha256)
        source = BaseSets(Path("unused"))
        with self.assertRaises(RuntimeFailure):
            source.derive(data, entries)
        with mock.patch.object(BaseCacheRecord, "RECORD_SHA256", Fixtures.sha(record)):
            source.derive(data, entries)
            self.assertFalse(
                any(item.path.endswith(".pyc") for item in source.pip.files)
            )
            absent_source = dict(entries)
            del absent_source[f"{SITE}/pip/__init__.py"]
            with self.assertRaises(RuntimeFailure):
                source.derive(data, absent_source)

    def derive(self, files, **kwargs):
        """Run derive on a synthetic base."""
        sets = BaseSets(Path("/unused"))
        sets.derive(*Fixtures.base(files, **kwargs))
        return sets

    def test_record_resolves_bin_and_leaves_unowned(self):
        """`../../../bin/pip` resolves to bin/pip; unlisted site files are unowned."""
        sets = self.derive(GOOD)
        pip_paths = {item.path for item in sets.pip.files}
        self.assertIn("bin/pip", pip_paths)
        self.assertIn(f"lib/python3.12/site-packages/{PIP_DIST_INFO}/RECORD", pip_paths)
        self.assertEqual(
            [item.path for item in sets.unowned.files],
            ["lib/python3.12/site-packages/stray.pth"],
        )

    def test_refusals(self):
        """Another dist-info, a site link, an escaping or missing RECORD row refuse."""
        cases = [
            dict(files=dict(GOOD, **{f"{SITE}/other-1.0.dist-info/METADATA": b"x"})),
            dict(files=GOOD, links=(f"{SITE}/link.py",)),
            dict(
                files=GOOD,
                record_rows=[
                    "../../../../../etc/passwd,,",
                    f"{PIP_DIST_INFO}/RECORD,,",
                ],
            ),
            dict(
                files=GOOD,
                record_rows=["pip/missing.py,sha256=x,1", f"{PIP_DIST_INFO}/RECORD,,"],
            ),
            dict(
                files=GOOD,
                record_rows=[
                    "pip/__init__.py,,",
                    "pip/__init__.py,,",
                    f"{PIP_DIST_INFO}/RECORD,,",
                ],
            ),
        ]
        for case in cases:
            with self.subTest(case=str(case)[:80]):
                with self.assertRaises(RuntimeFailure) as raised:
                    self.derive(**case)
                self.assertEqual(raised.exception.reason, "base_unbound")


class HarnessTests(unittest.TestCase):
    """Exact caller-pinned harness files."""

    def test_exact_files_and_refusals(self):
        """Nine pinned files pass; a cache directory or changed bytes refuse."""
        with TemporaryDirectory() as temp:
            for name, data in HARNESS.items():
                Path(temp, name).write_bytes(data)
            pinned = {name: Fixtures.sha(data) for name, data in HARNESS.items()}
            source = HarnessSource(Path(temp), pinned)
            source.verify()
            self.assertEqual(source.file_set.files[0].path, "catalog/m0.py")
            Path(temp, "m0.py").write_bytes(b"changed")
            with self.assertRaises(RuntimeFailure):
                HarnessSource(Path(temp), pinned).verify()
            Path(temp, "m0.py").write_bytes(HARNESS["m0.py"])
            Path(temp, "__pycache__").mkdir()
            with self.assertRaises(RuntimeFailure):
                HarnessSource(Path(temp), pinned).verify()


class ContextAndRecordTests(unittest.TestCase):
    """Context grammar, image facts and receipt consistency."""

    def test_dockerfile_only_uninstalls_fixed_base_pip_before_copy(self):
        """The sole exec-form RUN uses the pinned base's own pip, with fixed argv."""
        lines = DOCKERFILE.splitlines()
        self.assertEqual(lines[0], f"FROM {REFERENCE}")
        self.assertEqual(
            lines[2:],
            ["COPY prefix /usr/local", "COPY catalog /opt/native-catalog/catalog"],
        )
        self.assertEqual(
            json.loads(lines[1].removeprefix("RUN ")),
            [
                "/usr/local/bin/python",
                "-I",
                "-B",
                "-m",
                "pip",
                "--disable-pip-version-check",
                "uninstall",
                "--yes",
                "pip",
            ],
        )

    def test_context_refuses_foreign_names(self):
        """Only unambiguous canonical files under the two owned roots are written."""
        with TemporaryDirectory() as temp:
            for index, name in enumerate(
                (".env", "prefix/../../outside", "catalog/../outside", "prefix/bin/x")
            ):
                with self.subTest(name=name), self.assertRaises(RuntimeFailure):
                    with RuntimeContext(Path(temp, f"c{index}.tar")) as context:
                        context.add("prefix/bin/x", b"x", 0o755)
                        context.add(name, b"unexpected", 0o644)

    def test_image_needs_removal_and_two_copy_layers_on_r0(self):
        """R0 plus removal and two COPY layers binds; extra or missing layers refuse."""

        def facts(extra):
            return RuntimeImageFacts.model_validate_json(
                json.dumps(
                    {
                        "id": "sha256:" + "aa" * 32,
                        "os": "linux",
                        "architecture": "amd64",
                        "diff_ids": list(R0_DIFF_IDS) + ["sha256:" + "bb" * 32] * extra,
                        "volumes_present": False,
                    }
                )
            )

        self.assertTrue(facts(3).bound("sha256:" + "aa" * 32, R0_DIFF_IDS))
        self.assertFalse(facts(2).bound("sha256:" + "aa" * 32, R0_DIFF_IDS))
        self.assertFalse(facts(4).bound("sha256:" + "aa" * 32, R0_DIFF_IDS))

    def test_receipt_requires_proofs(self):
        """Prepared without a manifest, or built without a bound image, is invalid."""
        common = dict(
            install_receipt_sha256="00" * 32,
            install_verified=True,
            base_verified=True,
            harness_verified=True,
            attributed_files=3,
            context_sha256="11" * 32,
            context_bytes=100,
        )
        with self.assertRaises(ValueError):
            RuntimeReceipt(outcome="prepared", **common)
        full = dict(
            common, manifest_sha256="22" * 32, manifest_receipt_sha256="33" * 32
        )
        RuntimeReceipt(outcome="prepared", **full)
        with self.assertRaises(ValueError):
            RuntimeReceipt(
                outcome="built",
                image_id="sha256:" + "44" * 32,
                engine_qualified=True,
                **full,
            )


class PreparerTests(unittest.TestCase):
    """Ordering and outcome truthfulness with the evidence steps faked."""

    def test_constructor_no_io_and_manifest_before_image(self):
        """No effects at construction; manifest and context precede the image; failure kept."""
        with TemporaryDirectory() as temp:
            root = Path(temp)
            order = []
            preparer = RuntimePreparer(
                Fixtures.binding(root), Path(root, "work"), build_image=True
            )
            self.assertFalse(Path(root, "work").exists())

            def manifest(self):
                order.append("manifest")
                self.state.update(
                    manifest_sha256="22" * 32,
                    manifest_receipt_sha256="33" * 32,
                    attributed_files=1,
                )

            def context(self):
                order.append("context")
                self.state.update(context_sha256="44" * 32, context_bytes=10)

            def image(self):
                order.append("image")
                raise RuntimeFailure("image_unbound")

            with (
                mock.patch.object(type(preparer.install), "verify", lambda self: None),
                mock.patch.object(type(preparer.base), "verify", lambda self: None),
                mock.patch.object(type(preparer.harness), "verify", lambda self: None),
                mock.patch.object(RuntimePreparer, "_manifest", manifest),
                mock.patch.object(RuntimePreparer, "_context", context),
                mock.patch.object(RuntimePreparer, "_image", image),
            ):
                receipt = preparer.run()
            self.assertEqual(order, ["manifest", "context", "image"])
            self.assertEqual(
                (receipt.outcome, receipt.reason), ("failed", "image_unbound")
            )
            self.assertEqual(receipt.manifest_sha256, "22" * 32)

    def test_harness_names_cannot_escape_source_directory(self):
        """The caller's source map cannot introduce traversal paths."""
        with TemporaryDirectory() as temp:
            values = Fixtures.binding(Path(temp)).model_dump()
            values["harness_files"]["../escape.py"] = "00" * 32
            values["install"] = InstallBinding(**values["install"])
            with self.assertRaises(ValueError):
                RuntimeBinding(**values)


if __name__ == "__main__":
    unittest.main()
