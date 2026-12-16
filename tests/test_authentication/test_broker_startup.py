"""Real native identity/lease startup, isolated from the test process's services."""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(
    sys.platform == "win32" and find_spec("langflow") is not None,
    "Broker custody uses the optional native Windows runtime",
)
class PrivateBrokerStartupTests(unittest.TestCase):
    """Native login still works when the graph application is absent."""

    def test_native_identity_and_private_lease_without_graph_application(self):
        self.check_startup()

    def test_curated_app_native_identity_and_data_only_flow_controls(self):
        self.check_startup("providers")

    def check_startup(self, mode=None):
        workspace = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="laomedo-broker-test-") as directory:
            root = Path(directory).resolve() / "profiles"
            root.mkdir()
            (root / "local-profiles.json").write_text(
                json.dumps(
                    {
                        "purpose": "laomedo-local-profiles",
                        "version": 1,
                        "port": 27889,
                    }
                ),
                encoding="utf-8",
            )
            (root / "langflow").mkdir()
            (root / "registry").mkdir()
            allowed = {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
            }
            environment = {
                key: value
                for key, value in os.environ.items()
                if key.upper() in allowed
            }
            environment.update(
                {
                    "PYTHONPATH": os.pathsep.join(
                        (str(workspace.parent / "src"), str(workspace))
                    ),
                    "LAOMEDO_LOCAL_PROFILE_RUNTIME": str(root),
                    "LANGFLOW_CONFIG_DIR": str(root / "langflow"),
                    "LFX_CONFIG_DIR": str(root / "langflow"),
                    "LANGFLOW_DATABASE_URL": "sqlite:///"
                    + (root / "langflow" / "flow.db").as_posix(),
                    "LANGFLOW_AUTO_LOGIN": "false",
                    "LANGFLOW_SKIP_AUTH_AUTO_LOGIN": "false",
                    "LANGFLOW_ENABLE_SIGNUP": "false",
                    "LANGFLOW_NEW_USER_IS_ACTIVE": "true",
                    "LANGFLOW_EXTERNAL_AUTH_ENABLED": "false",
                    "LANGFLOW_API_KEY_SOURCE": "db",
                    "LANGFLOW_DO_NOT_TRACK": "true",
                }
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "support.broker_startup",
                    *([mode] if mode else []),
                ],
                cwd=root,
                env=environment,
                capture_output=True,
                timeout=120,
            )
            # Captured native output can contain auth diagnostics; never include
            # it in assertion output or upload the child runtime as evidence.
            message = "native broker startup check failed"
            if result.returncode:
                try:
                    summary = json.loads(result.stdout.strip().splitlines()[-1])
                    phase = summary.get("broker_startup_phase", "")
                    error_type = summary.get("error_type", "")
                    if (
                        phase.replace("_", "").isalpha()
                        and len(phase) <= 64
                        and error_type.isidentifier()
                        and len(error_type) <= 64
                    ):
                        message += f" during {phase} ({error_type})"
                except (ValueError, IndexError, AttributeError, TypeError):
                    pass
            self.assertEqual(result.returncode, 0, message)
