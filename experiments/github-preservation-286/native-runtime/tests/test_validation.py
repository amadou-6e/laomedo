"""Transport isolation and input admission checks; no Docker or native imports."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from native_runtime.validation import CatalogValidation, QualifiedCatalogDocker


class TestValidation(unittest.TestCase):
    """Unbound input cannot dispatch, and commands retain the qualified transport."""

    def test_bad_runtime_receipt_never_contacts_docker(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            runtime.mkdir()
            (runtime / "receipt.json").write_bytes(b"{}")
            with mock.patch("native_runtime.validation.BaseExport") as docker:
                result = CatalogValidation(
                    "unused.exe", runtime, "0" * 64, root / "check"
                ).run()
            docker.assert_not_called()
            self.assertEqual(result["reason"], "runtime_receipt_unbound")
            self.assertFalse(result["pip_check"])

    def test_command_uses_only_explicit_transport_environment_and_argv(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tmp").mkdir()
            client = SimpleNamespace(
                popen=object(),
                argv=lambda arguments: [
                    "qualified.exe",
                    "--config",
                    "owned",
                    *arguments,
                ],
                environment=lambda: {"OWNED_TEST_ENV": "only-this"},
            )
            payload = b"public result"
            calls = []

            def command(*arguments, **keywords):
                calls.append(arguments)
                arguments[5].write(payload)
                return SimpleNamespace(
                    run=lambda: (0, len(payload), hashlib.sha256(payload).hexdigest())
                )

            with mock.patch(
                "native_runtime.validation.StreamingCommand", side_effect=command
            ):
                code, output = QualifiedCatalogDocker(client, root).run(
                    ["start", "--attach", "owned-id"]
                )
            self.assertEqual((code, output), (0, payload))
            self.assertEqual(
                calls[0][1],
                ["qualified.exe", "--config", "owned", "start", "--attach", "owned-id"],
            )
            self.assertEqual(calls[0][2], {"OWNED_TEST_ENV": "only-this"})
            self.assertIsNone(calls[0][4])
