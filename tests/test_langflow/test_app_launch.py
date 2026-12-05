"""App configuration controls; these do not establish real runner acceptance."""

import json
import importlib.util
import tempfile
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock
from pydantic import ValidationError

from laomedo.integrations.langflow.launch.service import AppLauncher
from laomedo.integrations.langflow.launch.settings import Settings


class AppLaunchTests(unittest.TestCase):
    """Protect the same-config recovery, token and new-node endpoint binding."""

    def setUp(self):
        """Create a credential-free installation description outside Git."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        frontend = self.root / "frontend"
        frontend.mkdir()
        (frontend / "index.html").write_text("frontend")
        components = self.root / "components"
        (components / "laomedo").mkdir(parents=True)
        (components / "laomedo/codex_agent.py").write_text("component")
        self.config = {
            "provider": "codex",
            "state": str(self.root / "runner"),
            "skill_store": str(self.root / "registry"),
            "source": str(self.root / "source"),
            "port": 19876,
            "lease_service": str(self.root / "lease"),
        }
        (self.root / "source").mkdir()
        self.path = self.root / "runner.json"
        self.path.write_text(json.dumps(self.config))
        self.settings = Settings(
            runner_config=self.path,
            frontend=frontend,
            components=components,
            state=self.root / "app",
        )

    def test_one_config_binds_recovery_token_registry_and_new_node_endpoint(self):
        """Environment is derived without reading a token or starting any process."""
        with patch("subprocess.Popen") as spawn:
            environment = AppLauncher(self.settings).environment()
        spawn.assert_not_called()
        self.assertEqual(environment["LAOMEDO_RUNNER_SERVICE_FILE"], str(self.path))
        self.assertEqual(
            Path(environment["LAOMEDO_RUNNER_TOKEN_FILE"]),
            self.root / "runner/api-token",
        )
        self.assertFalse((self.root / "runner/api-token").exists())
        self.assertEqual(
            environment["LAOMEDO_CODEX_RUNNER_URL"], "http://127.0.0.1:19876"
        )
        self.assertEqual(environment["LAOMEDO_SKILL_STORE"], self.config["skill_store"])
        self.assertIn("/app/flow.db", environment["LANGFLOW_DATABASE_URL"])

    def test_missing_host_config_or_frontend_refuses_launch(self):
        """An incomplete installation never reaches uvicorn or exposes auto-login."""
        for field, value in (
            ("runner_config", self.root / "missing.json"),
            ("frontend", self.root / "unbuilt"),
            ("components", self.root / "missing-components"),
        ):
            with self.subTest(field=field):
                settings = self.settings.model_copy(update={field: value})
                with self.assertRaises(ValueError):
                    AppLauncher(settings).environment()

    def test_git_runtime_state_is_rejected_without_writing_files(self):
        """Saved graphs and signing keys must remain outside any Git checkout."""
        (self.root / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "outside Git"):
            AppLauncher(self.settings).environment()
        self.assertFalse(self.settings.state.exists())

    def test_malformed_runner_config_is_reported_without_its_contents(self):
        """Invalid JSON is a safe setup error, not a raw credential-bearing dump."""
        self.path.write_text("private malformed content")
        with self.assertRaisesRegex(
            ValueError, "^The local runner configuration is invalid.$"
        ):
            AppLauncher(self.settings).environment()

    def test_unrelated_environment_cannot_override_explicit_launch_arguments(self):
        """Paths and ports come from the trusted command, not ambient overrides."""
        with patch.dict("os.environ", {"LAOMEDO_APP_PORT": "1234"}):
            settings = Settings(**self.settings.model_dump())
        self.assertEqual(settings.port, 7860)

    def test_default_supervisor_binding_uses_the_same_runner_configuration(self):
        """The app honors the runner's supervised default without another config rule."""
        del self.config["lease_service"]
        self.path.write_text(json.dumps(self.config))
        environment = AppLauncher(self.settings).environment()
        self.assertEqual(
            environment["LAOMEDO_RUNNER_SERVICE_FILE"], str(self.path.resolve())
        )

    def test_port_collision_refuses_app_startup(self):
        """An app cannot occupy the managed runner endpoint even while it is offline."""
        settings = self.settings.model_copy(update={"port": self.config["port"]})
        with self.assertRaisesRegex(ValueError, "different ports"):
            AppLauncher(settings).environment()

    def test_activity_defaults_are_installation_scoped_and_existing_path_is_explicit(
        self,
    ):
        """Sibling app directories never silently share a new activity database."""
        first = AppLauncher(self.settings).environment()
        second = AppLauncher(
            self.settings.model_copy(update={"state": self.root / "second-app"})
        ).environment()
        self.assertEqual(
            Path(first["LAOMEDO_AGENT_ACTIVITY_DB"]), self.root / "app/activity.db"
        )
        self.assertNotEqual(
            first["LAOMEDO_AGENT_ACTIVITY_DB"], second["LAOMEDO_AGENT_ACTIVITY_DB"]
        )
        existing = self.root / "existing-activity.db"
        retained = AppLauncher(
            self.settings.model_copy(update={"activity_db": existing})
        ).environment()
        self.assertEqual(Path(retained["LAOMEDO_AGENT_ACTIVITY_DB"]), existing)

    def test_new_component_reads_the_launch_endpoint_before_langflow_loads_it(self):
        """Actual component definition uses the derived host URL at import time."""
        path = Path(__file__).resolve().parents[2] / "components/laomedo/codex_agent.py"
        spec = importlib.util.spec_from_file_location("launch_codex_component", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict("os.environ", AppLauncher(self.settings).environment()):
            spec.loader.exec_module(module)
        fields = {field.name: field for field in module.LaomedoCodexAgent.inputs}
        self.assertEqual(fields["runner_url"].value, "http://127.0.0.1:19876")

    def private_settings(self, **changes):
        lease = self.root / "worker-lease"
        lease.mkdir(exist_ok=True)
        values = self.settings.model_dump()
        values.update(
            runner_config=None,
            private_connections=True,
            worker_image="sha256:" + "a" * 64,
            worker_lease_state=lease,
        )
        values.update(changes)
        return Settings(**values)

    def test_ambient_private_options_cannot_configure_the_cli_launcher(self):
        with patch.dict(
            os.environ,
            {
                "private_connections": "true",
                "worker_image": "sha256:" + "a" * 64,
                "worker_lease_state": str(self.root / "unselected-lease"),
                "provider_source": str(self.root / "unselected-source"),
            },
        ):
            settings = Settings(
                runner_config=self.settings.runner_config,
                frontend=self.settings.frontend,
                components=self.settings.components,
                state=self.settings.state,
            )
        self.assertFalse(settings.private_connections)
        self.assertIsNone(settings.worker_image)
        self.assertIsNone(settings.worker_lease_state)
        self.assertIsNone(settings.provider_source)

    def test_explicit_modes_refuse_conflicts_and_missing_private_prerequisites(self):
        for changes in (
            {"runner_config": self.path},
            {"worker_image": None},
            {"worker_lease_state": None},
            {"port": 80},
            {"worker_image": "mutable:tag"},
            {"private_connections": "False"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.private_settings(**changes)
        values = self.settings.model_dump()
        for changes in (
            {"runner_config": None},
            {"worker_image": "sha256:" + "a" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Settings(**{**values, **changes})

    def test_private_environment_filters_credentials_and_derives_history_binding(self):
        selected = self.root / "retained-activity.db"
        settings = self.private_settings(activity_db=selected)
        hostile = {
            "GH_TOKEN": "synthetic-private",
            "GH_LAOMEDO": "synthetic-private",
            "OPENAI_API_KEY": "synthetic-private",
            "LANGFLOW_SECRET_KEY": "synthetic-private",
            "LANGFLOW_AUTO_LOGIN": "true",
            "LANGFLOW_DATABASE_URL": "sqlite:///wrong.db",
            "PYTHONPATH": "untrusted-source",
            "HTTP_PROXY": "http://proxy.invalid",
            "LAOMEDO_AGENT_ACTIVITY_DB": str(self.root / "wrong.db"),
            "LAOMEDO_GITHUB_ISSUE_URL": "http://127.0.0.1:19877",
            "LAOMEDO_GITHUB_ISSUE_TOKEN_FILE": str(self.root / "unread-token"),
            "LAOMEDO_GITHUB_PR_URL": "",
            "LAOMEDO_GITHUB_PR_TOKEN_FILE": "",
        }
        with patch.dict(os.environ, hostile):
            environment = AppLauncher(settings).private_environment()
        for name in (
            "GH_TOKEN",
            "GH_LAOMEDO",
            "OPENAI_API_KEY",
            "LANGFLOW_SECRET_KEY",
            "PYTHONPATH",
            "HTTP_PROXY",
        ):
            self.assertNotIn(name, environment)
        self.assertEqual(environment["LANGFLOW_AUTO_LOGIN"], "false")
        self.assertEqual(environment["LANGFLOW_ENABLE_SIGNUP"], "false")
        self.assertEqual(environment["PYTHON_DOTENV_DISABLED"], "1")
        self.assertEqual(environment["LAOMEDO_AGENT_ACTIVITY_DB"], str(selected))
        self.assertEqual(
            environment["LANGFLOW_DATABASE_URL"],
            "sqlite:///" + (settings.state / "langflow/flow.db").as_posix(),
        )
        for name in (
            "LAOMEDO_GITHUB_ISSUE_URL",
            "LAOMEDO_GITHUB_ISSUE_TOKEN_FILE",
            "LAOMEDO_GITHUB_PR_URL",
            "LAOMEDO_GITHUB_PR_TOKEN_FILE",
        ):
            self.assertEqual(environment[name], hostile[name])
        self.assertNotIn("synthetic-private", settings.model_dump_json())
        self.assertFalse((self.root / "unread-token").exists())

    def test_projection_preserves_one_explicit_canonical_launch_record(self):
        settings = self.private_settings()
        self.assertEqual(Settings(**settings.to_config()), settings)
        self.assertEqual(
            AppLauncher(settings).private_environment()["LAOMEDO_AGENT_ACTIVITY_DB"],
            str(settings.state / "activity.db"),
        )
        with self.assertRaises(ValueError):
            AppLauncher(settings).environment()
        with self.assertRaises(ValueError):
            AppLauncher(self.settings).private_environment()

    @unittest.skipUnless(
        sys.platform == "win32" and sys.version_info >= (3, 11),
        "Private foreground lifetime requires supported Windows Python",
    )
    def test_private_parent_sends_only_typed_config_to_isolated_matching_child(self):
        process = Mock(returncode=0, stdin=Mock())
        settings = self.private_settings()
        with patch(
            "laomedo.integrations.langflow.launch.service.subprocess.Popen",
            return_value=process,
        ) as spawn:
            AppLauncher(settings).run()
        self.assertEqual(
            spawn.call_args.args[0],
            [
                sys.executable,
                "-I",
                "-m",
                "laomedo.integrations.langflow.launch.broker_cli",
            ],
        )
        self.assertFalse(spawn.call_args.kwargs.get("shell", False))
        self.assertEqual(spawn.call_args.kwargs["cwd"], tempfile.gettempdir())
        projected = Settings.model_validate_json(
            process.communicate.call_args.kwargs["input"]
        )
        self.assertEqual(projected, settings)
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    @unittest.skipUnless(
        sys.platform == "win32" and sys.version_info >= (3, 11),
        "Private foreground lifetime requires supported Windows Python",
    )
    def test_unconfirmed_interrupt_never_kills_or_resignals_the_child(self):
        process = Mock(returncode=None, stdin=Mock())
        process.communicate.side_effect = KeyboardInterrupt()
        process.wait.side_effect = subprocess.TimeoutExpired("synthetic-broker", 30)
        with patch(
            "laomedo.integrations.langflow.launch.service.subprocess.Popen",
            return_value=process,
        ):
            with self.assertRaisesRegex(ValueError, "shutdown is unconfirmed"):
                AppLauncher(self.private_settings()).run()
        process.wait.assert_called_once_with(timeout=30)
        process.send_signal.assert_not_called()
        process.terminate.assert_not_called()
        process.kill.assert_not_called()
