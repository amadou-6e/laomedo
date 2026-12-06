"""Outer-probe checks with fake processes and disposable data, never a real child.

Feature imports deliberately use the fixture's already-imported trusted modules.
That seam tests the parent protocol, not real verified-copy import acceptance.
"""

import base64
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
import uuid

import pydantic

import errors
import metadata
import models
import probe
import settings
from tests.test_metadata import RegistryFixture


class FakeProcess:
    """Owned process collaborator with deterministic completion and timeout states."""

    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.timeouts = 0
        self.kill_calls = 0
        self.waits = []

    def communicate(self, timeout):
        self.waits.append(timeout)
        if self.timeouts:
            self.timeouts -= 1
            raise subprocess.TimeoutExpired("synthetic-child", timeout)
        return self.stdout, self.stderr

    def kill(self):
        self.kill_calls += 1
        self.returncode = -9


class FixtureProbe(probe.RegistryProbe):
    """Test seam: reuse trusted modules, with no copied-source or runtime qualification claim."""

    def __init__(self, root, source, pin):
        super().__init__(root, source)
        self._fixture_pin = pin

    def _prepare_imports(self):
        """Avoid global import-cache/path mutation in protocol-only unit checks."""

    def _import(self, name):
        return {
            "settings": settings,
            "errors": errors,
            "models": models,
            "metadata": metadata,
        }[name]

    def _root_pin(self):
        return self._fixture_pin


class ProbeFixture:
    """Own one temporary workspace, synthetic scope, environment and fake process."""

    STDERR_SECRET = b"SYNTHETIC-STDERR-4dd1"

    def __init__(self):
        self._temporary = TemporaryDirectory(prefix="registry-probe-test-")
        self.root = Path(self._temporary.name)
        self._owned_root = self.root.resolve()
        self.source = Path(probe.__file__).resolve().parent
        self.binary = self.root / "bound-python.exe"
        self.binary.write_bytes(b"synthetic-nonexecutable-file")
        (self.root / ".local").mkdir()
        self.scope = {
            "schema_version": 1,
            "source_commit": "1" * 40,
            "interpreter_path": str(self.binary),
            "interpreter_sha256": hashlib.sha256(self.binary.read_bytes()).hexdigest(),
            "dependency_directory": str(
                Path(pydantic.__file__).resolve().parent.parent
            ),
            "pydantic_version": pydantic.__version__,
            "files": {
                name: hashlib.sha256((self.source / name).read_bytes()).hexdigest()
                for name in probe.RegistryProbe.SOURCE_FILES
            },
        }
        self.verification = RegistryFixture().run()
        documents = self.verification.documents
        self.payload = {
            "outcome": "verified",
            "receipt": self.verification.receipt.model_dump(mode="json"),
            "documents": {
                "root": base64.b64encode(documents.root).decode("ascii"),
                "manifest": base64.b64encode(documents.manifest).decode("ascii"),
                "config": base64.b64encode(documents.config).decode("ascii"),
            },
        }
        self.process = FakeProcess(self.encode(self.payload))
        self.parent = FixtureProbe(
            self.root, self.source, self.verification.receipt.root_digest
        )
        self.environment = {
            "SYSTEMROOT": r"C:\Windows",
            "WINDIR": r"C:\Windows",
            "GH_TOKEN": "SYNTHETIC-DO-NOT-INHERIT",
            "HTTPS_PROXY": "https://synthetic.invalid",
            "HOME": "SYNTHETIC-HOME",
            "PYDANTIC_DISABLE_PLUGINS": "SYNTHETIC-NOT-A-CONTROL",
        }
        self.stack = ExitStack()

    @classmethod
    def encode(cls, payload):
        return json.dumps(payload, separators=(",", ":")).encode("ascii") + b"\n"

    def __enter__(self):
        self.stack.enter_context(
            mock.patch.object(probe.sys, "executable", str(self.binary))
        )
        # Replace the environment object, never copy or snapshot real credentials.
        self.stack.enter_context(
            mock.patch.object(probe.os, "environ", self.environment)
        )
        self.popen = self.stack.enter_context(
            mock.patch("probe.subprocess.Popen", return_value=self.process)
        )
        self.write_scope()
        return self

    def __exit__(self, *details):
        self.stack.close()
        if self.root.resolve() != self._owned_root:
            raise AssertionError("Owned temporary root changed; cleanup refused")
        self._temporary.cleanup()

    def write_scope(self):
        self.root.joinpath(*probe.RegistryProbe.SCOPE_PATH).write_text(
            json.dumps(self.scope), encoding="utf-8"
        )

    def run(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = self.parent.run()
        return code, json.loads(output.getvalue())

    def record(self):
        return json.loads((self.parent._run / "record.json").read_bytes())


class BootstrapTests(unittest.TestCase):
    def test_bad_source_hash_refuses_before_launch(self):
        with ProbeFixture() as fixture:
            fixture.scope["files"]["models.py"] = "0" * 64
            fixture.write_scope()
            code, result = fixture.run()
            self.assertNotEqual(code, 0)
            self.assertEqual(result["reason"], "source_unbound")
            fixture.popen.assert_not_called()

    def test_interpreter_hash_mismatch_refuses_before_launch(self):
        with ProbeFixture() as fixture:
            fixture.scope["interpreter_sha256"] = "0" * 64
            fixture.write_scope()
            _, result = fixture.run()
            self.assertEqual(result["reason"], "interpreter_unbound")
            fixture.popen.assert_not_called()

    def test_closed_scope_rejects_bool_version_and_unknown_keys(self):
        with ProbeFixture() as fixture:
            for change in ({"schema_version": True}, {"unknown": "synthetic"}):
                with self.subTest(change=change):
                    candidate = dict(fixture.scope)
                    candidate.update(change)
                    self.assertFalse(probe.RegistryProbe._scope_shape(candidate))

    def test_deep_scope_json_has_fixed_bootstrap_refusal(self):
        with ProbeFixture() as fixture:
            path = fixture.root.joinpath(*probe.RegistryProbe.SCOPE_PATH)
            path.write_bytes(b"[" * 2000 + b"0" + b"]" * 2000)
            _, result = fixture.run()
            self.assertEqual(result["reason"], "scope_invalid")
            fixture.popen.assert_not_called()

    def test_invalid_commit_identity_refuses_before_launch(self):
        with ProbeFixture() as fixture:
            fixture.scope["source_commit"] = "not-a-commit"
            fixture.write_scope()
            code, result = fixture.run()
            self.assertNotEqual(code, 0)
            self.assertEqual(result["outcome"], "bootstrap_refused")
            fixture.popen.assert_not_called()

    def test_dependency_version_mismatch_refuses_before_launch(self):
        with ProbeFixture() as fixture:
            fixture.scope["pydantic_version"] = "0.0-synthetic-mismatch"
            fixture.write_scope()
            _, result = fixture.run()
            self.assertEqual(result["outcome"], "bootstrap_refused")
            fixture.popen.assert_not_called()

    def test_real_import_bootstrap_refuses_cached_feature_modules(self):
        with ProbeFixture() as fixture:
            parent = probe.RegistryProbe(fixture.root, fixture.source)
            parent._scope = fixture.scope
            parent._run = fixture.root
            with self.assertRaises(ImportError):
                parent._prepare_imports()
            fixture.popen.assert_not_called()

    def test_links_junctions_and_paths_outside_root_are_not_contained(self):
        with ProbeFixture() as fixture:
            for symbolic, junction in ((True, False), (False, True)):
                with self.subTest(symbolic=symbolic, junction=junction):
                    path = mock.Mock(spec=Path)
                    path.is_symlink.return_value = symbolic
                    path.is_junction.return_value = junction
                    self.assertFalse(fixture.parent._contained(path))
            self.assertFalse(
                fixture.parent._contained(
                    fixture.root.parent / "synthetic-outside-root"
                )
            )
            self.assertTrue(fixture.parent._contained(fixture.root / "owned-child"))


class LifecycleTests(unittest.TestCase):
    def test_pipe_failures_stop_and_collect_only_the_owned_child(self):
        for error in (
            OSError("SYNTHETIC-PIPE-DETAIL"),
            ValueError("SYNTHETIC-PIPE-DETAIL"),
        ):
            with self.subTest(kind=type(error).__name__), ProbeFixture() as fixture:
                stderr = io.StringIO()
                with (
                    mock.patch.object(
                        fixture.process, "communicate", side_effect=[error, (b"", b"")]
                    ) as communicate,
                    redirect_stderr(stderr),
                ):
                    code, result = fixture.run()
                self.assertNotEqual(code, 0)
                self.assertEqual(result["reason"], "launch_failed")
                self.assertEqual(fixture.process.kill_calls, 1)
                self.assertEqual(
                    communicate.call_args_list,
                    [mock.call(timeout=120.0), mock.call(timeout=10.0)],
                )
                self.assertEqual(stderr.getvalue(), "")
                self.assertNotIn("SYNTHETIC-PIPE-DETAIL", json.dumps(fixture.record()))

    def test_pipe_cleanup_errors_report_unconfirmed_without_diagnostics(self):
        with ProbeFixture() as fixture:
            stderr = io.StringIO()
            with (
                mock.patch.object(
                    fixture.process,
                    "communicate",
                    side_effect=OSError("SYNTHETIC-PIPE"),
                ),
                mock.patch.object(
                    fixture.process, "kill", side_effect=ValueError("SYNTHETIC-KILL")
                ) as kill,
                redirect_stderr(stderr),
            ):
                _, result = fixture.run()
            self.assertEqual(result["reason"], "kill_unconfirmed")
            kill.assert_called_once_with()
            self.assertEqual(stderr.getvalue(), "")
            self.assertNotIn("SYNTHETIC", json.dumps(fixture.record()))

    def test_unexpected_post_binding_failure_has_only_fixed_output_and_record(self):
        with ProbeFixture() as fixture:
            stderr = io.StringIO()
            with (
                mock.patch.object(
                    fixture.parent,
                    "_payload",
                    side_effect=TypeError("SYNTHETIC-DIAGNOSTIC"),
                ),
                redirect_stderr(stderr),
            ):
                code, result = fixture.run()
            self.assertNotEqual(code, 0)
            self.assertEqual(result["reason"], "unexpected_failure")
            self.assertEqual(fixture.record()["reason"], "unexpected_failure")
            self.assertEqual(stderr.getvalue(), "")
            self.assertNotIn("SYNTHETIC-DIAGNOSTIC", json.dumps(result))
            self.assertNotIn("SYNTHETIC-DIAGNOSTIC", json.dumps(fixture.record()))

    def test_broken_record_construction_still_emits_fixed_failure(self):
        with ProbeFixture() as fixture:
            stderr = io.StringIO()
            with (
                mock.patch.object(
                    fixture.parent,
                    "_record",
                    side_effect=ValueError("SYNTHETIC-RECORD"),
                ),
                redirect_stderr(stderr),
            ):
                code, result = fixture.run()
            self.assertNotEqual(code, 0)
            self.assertEqual(result["reason"], "unexpected_failure")
            self.assertEqual(stderr.getvalue(), "")
            self.assertFalse((fixture.parent._run / "record.json").exists())
            self.assertNotIn("SYNTHETIC-RECORD", json.dumps(result))

    def test_positive_parent_verifies_and_persists_only_public_data(self):
        with ProbeFixture() as fixture:
            code, result = fixture.run()
            self.assertEqual(code, 0)
            self.assertEqual(result["outcome"], "verified")
            record = fixture.record()
            self.assertEqual(record["receipt"], fixture.payload["receipt"])
            self.assertEqual(
                (fixture.parent._run / "root.bin").read_bytes(),
                fixture.verification.documents.root,
            )
            self.assertEqual(
                (fixture.parent._run / "config.bin").read_bytes(),
                fixture.verification.documents.config,
            )
            for name in probe.RegistryProbe.SOURCE_FILES:
                self.assertEqual(
                    (fixture.parent._run / "src" / name).read_bytes(),
                    (fixture.source / name).read_bytes(),
                )
            self.assertNotIn(str(fixture.binary), json.dumps(record))

    def test_exact_child_argv_and_fresh_environment(self):
        with ProbeFixture() as fixture:
            fixture.run()
            call = fixture.popen.call_args
            argv = call.args[0]
            self.assertEqual(
                argv[:7], [str(fixture.binary), "-I", "-S", "-X", "utf8", "-B", "-c"]
            )
            self.assertEqual(argv[7], settings.PROBE_CHILD_SOURCE)
            self.assertFalse(call.kwargs["shell"])
            self.assertTrue(call.kwargs["close_fds"])
            environment = call.kwargs["env"]
            self.assertEqual(environment["PYDANTIC_DISABLE_PLUGINS"], "__all__")
            self.assertNotIn("GH_TOKEN", environment)
            self.assertNotIn("HTTPS_PROXY", environment)
            self.assertNotIn("HOME", environment)
            self.assertNotIn("SYNTHETIC-DO-NOT-INHERIT", repr(environment))
            if probe.os.name == "nt":
                self.assertEqual(
                    set(environment),
                    {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYDANTIC_DISABLE_PLUGINS"},
                )
                self.assertEqual(
                    call.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW
                )

    def test_timeouts_kill_only_owned_child_and_report_reap_state(self):
        for timeouts, reason in ((1, "deadline_exceeded"), (2, "kill_unconfirmed")):
            with self.subTest(reason=reason), ProbeFixture() as fixture:
                fixture.process.timeouts = timeouts
                _, result = fixture.run()
                self.assertEqual(result["reason"], reason)
                self.assertEqual(fixture.process.kill_calls, 1)
                self.assertEqual(fixture.process.waits, [120.0, 10.0])
                self.assertEqual(fixture.record()["stdout_bytes"], 0)

    def test_raw_stderr_is_never_decoded_or_persisted(self):
        with ProbeFixture() as fixture:
            fixture.process.stderr = ProbeFixture.STDERR_SECRET + b"\xff"
            _, result = fixture.run()
            self.assertEqual(result["reason"], "child_stderr")
            self.assertEqual(
                fixture.record()["stderr_bytes"], len(fixture.process.stderr)
            )
            self.assertNotIn(
                ProbeFixture.STDERR_SECRET,
                (fixture.parent._run / "record.json").read_bytes(),
            )
            self.assertFalse((fixture.parent._run / "root.bin").exists())

    def test_invalid_payloads_and_wrong_exit_pair_refuse(self):
        for stdout, exit_code in (
            (b"not json\n", 0),
            (b'{"outcome":"failed","code":"unregistered"}\n', 4),
            (b'{"outcome":"failed","code":"probe_child_unexpected"}\n', 0),
        ):
            with self.subTest(stdout=stdout), ProbeFixture() as fixture:
                fixture.process.stdout = stdout
                fixture.process.returncode = exit_code
                _, result = fixture.run()
                self.assertEqual(result["reason"], "output_malformed")

    def test_oversized_stdout_refuses_before_parsing(self):
        with ProbeFixture() as fixture:
            fixture.process.stdout = b"x" * (settings.PROBE_STDOUT_MAX + 1)
            _, result = fixture.run()
            self.assertEqual(result["reason"], "output_too_large")

    def test_tampered_public_document_refuses_before_any_document_write(self):
        with ProbeFixture() as fixture:
            fixture.payload["documents"]["root"] = base64.b64encode(b"tampered").decode(
                "ascii"
            )
            fixture.process.stdout = fixture.encode(fixture.payload)
            _, result = fixture.run()
            self.assertEqual(result["reason"], "digest_mismatch")
            self.assertFalse((fixture.parent._run / "root.bin").exists())

    def test_existing_uuid_directory_is_never_reused(self):
        with ProbeFixture() as fixture:
            identifier = uuid.UUID(int=0)
            destination = fixture.root.joinpath(
                *probe.RegistryProbe.RUN_PARENT, identifier.hex
            )
            destination.mkdir(parents=True)
            marker = destination / "preserved.txt"
            marker.write_bytes(b"synthetic-owned-marker")
            with mock.patch("probe.uuid.uuid4", return_value=identifier):
                _, result = fixture.run()
            self.assertEqual(result["reason"], "path_unsafe")
            self.assertEqual(marker.read_bytes(), b"synthetic-owned-marker")
            fixture.popen.assert_not_called()

    def test_existing_file_is_not_overwritten(self):
        with ProbeFixture() as fixture:
            fixture.run()
            path = fixture.parent._run / "root.bin"
            original = path.read_bytes()
            with self.assertRaises(errors.ProbeRefused) as refused:
                fixture.parent._write("root.bin", b"replacement")
            self.assertEqual(refused.exception.reason, "persist_failed")
            self.assertEqual(path.read_bytes(), original)


class FakeVerifier:
    """No default verification path: a test must patch this resource collaborator."""

    def verify(self):
        raise AssertionError("Synthetic verifier must be explicitly configured")


class ChildTests(unittest.TestCase):
    def test_child_projection_contains_only_receipt_and_public_documents(self):
        with ProbeFixture() as fixture:
            with mock.patch.object(
                FakeVerifier, "verify", return_value=fixture.verification
            ):
                payload, code = probe.ProbeChild.outcome(FakeVerifier, errors, settings)
            self.assertEqual(code, 0)
            self.assertEqual(payload, fixture.payload)

    def test_child_errors_keep_only_fixed_code_and_reason(self):
        cases = (
            (errors.AuthRefused("token_missing"), 3),
            (RuntimeError("SYNTHETIC-DO-NOT-EMIT"), 4),
        )
        for error, expected in cases:
            with self.subTest(kind=type(error).__name__):
                with mock.patch.object(FakeVerifier, "verify", side_effect=error):
                    payload, code = probe.ProbeChild.outcome(
                        FakeVerifier, errors, settings
                    )
                self.assertEqual(code, expected)
                self.assertNotIn("SYNTHETIC-DO-NOT-EMIT", json.dumps(payload))

    def test_child_projection_failure_is_also_a_fixed_unexpected_outcome(self):
        with mock.patch.object(FakeVerifier, "verify", return_value=None):
            payload, code = probe.ProbeChild.outcome(FakeVerifier, errors, settings)
        self.assertEqual(code, settings.PROBE_CHILD_EXIT_FAILED)
        self.assertEqual(
            payload, {"outcome": "failed", "code": settings.PROBE_CHILD_FAILURE_CODE}
        )


if __name__ == "__main__":
    unittest.main()
