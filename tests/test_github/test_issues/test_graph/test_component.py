import unittest
from importlib.util import find_spec

if find_spec("lfx") is None:
    raise unittest.SkipTest("Optional lfx runtime is not installed")

from support.paths import repository_root
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from unittest.mock import Mock
from types import SimpleNamespace
from lfx.schema import Data
from laomedo.github.issues.gateway import GitHubIssueGateway
from laomedo.host.mediation.store import MediationStore
from laomedo.github.transport.rest.transport import GitHubRestTransport

ROOT = repository_root()
from test_github.test_issues.provider import FakeGitHub


class NativeGitHubIssueTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "native_github_issue", ROOT / "components/laomedo/github_issue.py"
        )
        self.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.module
        spec.loader.exec_module(self.module)
        self.component = self.module.LaomedoGitHubIssue()
        self.component.set(
            repository_url="https://github.com/owner/repo",
            labels=[],
            state="open",
            issue_choice="#1 Task 1",
        )
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = MediationStore(Path(self.temp.name) / "mediation.db")
        _, token = self.store.issue(
            run_id="run",
            invocation_id="invoke",
            repository="owner/repo",
            operations={"issue_update"},
            target_issues={1},
            ttl_seconds=60,
        )
        self.fake = FakeGitHub()
        transport = GitHubRestTransport(
            "owner/repo", lambda: "DUMMY-PROVIDER-TOKEN", opener=self.fake
        )
        self.gateway = GitHubIssueGateway(
            {"owner/repo": transport},
            self.store,
            lambda _: {"token": token, "run_id": "run", "repository": "owner/repo"},
        )

        def request(action, **body):
            return (
                self.gateway.discover(**body)
                if action == "discover"
                else self.gateway.execute(**body)
            )

        self.mock = patch.object(
            self.module, "issue_request", side_effect=request
        ).start()
        self.addCleanup(patch.stopall)

    def test_outputs_share_one_live_read(self):
        self.component._pre_run_setup()
        self.assertEqual(self.component.issue_output().data["number"], 1)
        self.assertIn("Current issue body", self.component.task_output().text)
        self.assertEqual(
            self.component.result_output().data["operation"]["status"], "not_requested"
        )
        self.assertEqual(self.mock.call_count, 1)

    def test_each_build_fetches_current_content(self):
        self.component._pre_run_setup()
        self.component.issue_output()
        self.fake.issues[1]["body"] = "Latest body"
        self.component._pre_run_setup()
        self.assertEqual(self.component.issue_output().data["body"], "Latest body")
        self.assertEqual(self.mock.call_count, 2)

    def test_selected_account_never_falls_back_outside_its_worker(self):
        self.component.set(github_connection="private")
        result = self.component.result_output().data
        self.assertEqual(result["operation"]["status"], "failed")
        self.assertEqual(
            result["operation"]["error_category"],
            "github_node_authorization_unavailable",
        )
        self.mock.assert_not_called()

    def test_private_provider_pipe_reads_without_host_service_fallback(self):
        self.component.set(github_connection="private", issue_choice="#1")
        self.component._vertex = SimpleNamespace(id="private", full_data={}, graph=None)
        channel = Mock()
        channel.inspect.return_value = {
            "issue": {"number": 1},
            "operation": {"status": "not_requested"},
        }
        with patch.object(
            self.module.ProviderWorkerChannel, "for_graph", return_value=channel
        ):
            result = self.component.result_output().data
        self.assertEqual(result["issue"]["number"], 1)
        channel.inspect.assert_called_once_with("private", [], "open", 1)
        self.mock.assert_not_called()

    def test_private_worker_modify_uses_its_bound_pipe_without_host_fallback(self):
        operation = {
            "action": "modify",
            "request_id": "intent",
            "changes": {"title": "Scoped"},
        }
        self.component.set(
            github_connection="", issue_choice="#1", operation=Data(data=operation)
        )
        self.component._vertex = SimpleNamespace(id="private", full_data={}, graph=None)
        channel = Mock()
        channel.operate.return_value = {
            "issue": None,
            "operation": {"status": "unknown", "error_category": "issue_write_unknown"},
        }
        with patch.object(
            self.module.ProviderWorkerChannel, "for_graph", return_value=channel
        ):
            result = self.component.result_output().data
        self.assertEqual(result["operation"]["status"], "unknown")
        channel.operate.assert_called_once_with("private", [], "open", 1, operation)
        self.mock.assert_not_called()

    def test_saved_account_refresh_preserves_browser_choices_without_host_discovery(
        self,
    ):
        config = {item.name: item.to_dict() for item in self.component.inputs}
        config["github_connection"]["value"] = "private"
        config["issue_choice"].update(value="#1", options=["#1 Private issue"])
        config["discovery_status"]["value"] = "1 matching issue."
        result = asyncio.run(
            self.component.update_build_config(config, "#1", "issue_choice")
        )
        self.assertEqual(result["issue_choice"]["value"], "#1")
        self.assertEqual(result["issue_choice"]["options"], ["#1 Private issue"])
        self.assertEqual(result["discovery_status"]["value"], "1 matching issue.")
        self.mock.assert_not_called()

    def test_close_from_incoming_data_has_one_effect(self):
        self.component.set(
            operation=Data(
                data={
                    "action": "close",
                    "request_id": "close-once",
                    "grant_ref": "grant",
                }
            )
        )
        self.component._pre_run_setup()
        self.assertEqual(self.component.issue_output().data["state"], "closed")
        self.assertEqual(
            self.component.result_output().data["operation"]["status"], "succeeded"
        )
        self.component.task_output()
        self.assertEqual(self.fake.patch_count, 1)

    def test_label_update_filters_all_labels(self):
        config = {item.name: item.to_dict() for item in self.component.inputs}
        config = asyncio.run(
            self.component.update_build_config(
                config, "https://github.com/owner/repo", "repository_url"
            )
        )
        self.assertEqual(len(config["issue_choice"]["options"]), 3)
        config = asyncio.run(
            self.component.update_build_config(
                config, ["research", "backend"], "labels"
            )
        )
        self.assertEqual(config["issue_choice"]["options"], ["#1 Task 1"])
        self.assertEqual(config["issue_choice"]["value"], "")
        self.assertFalse(config["labels"]["combobox"])

    def test_reference_cannot_override_explicit_selection(self):
        self.component.set(
            issue_reference=Data(data={"repository": "owner/repo", "number": 2})
        )
        self.component._pre_run_setup()
        result = self.component.result_output().data
        self.assertEqual(
            result["operation"]["error_category"], "issue_reference_mismatch"
        )
        self.assertEqual(self.mock.call_count, 0)

    def test_missing_selection_is_routable_without_agent_call(self):
        self.component.set(issue_choice="")
        self.component._pre_run_setup()
        self.assertEqual(
            self.component.result_output().data["operation"]["error_category"],
            "selected_issue_required",
        )
        self.assertEqual(self.mock.call_count, 0)

    def test_refresh_updates_title_without_losing_issue_identity(self):
        config = {item.name: item.to_dict() for item in self.component.inputs}
        config["repository_url"]["value"] = "https://github.com/owner/repo"
        config["issue_choice"]["value"] = "#1 Task 1"
        self.fake.issues[1]["title"] = "New title"
        config = asyncio.run(
            self.component.update_build_config(config, "#1 Task 1", "issue_choice")
        )
        self.assertEqual(config["issue_choice"]["value"], "#1 New title")

    def test_failed_read_does_not_emit_a_task_prompt(self):
        self.component.set(issue_choice="")
        self.component._pre_run_setup()
        self.assertEqual(self.component.task_output().text, "")
        self.assertEqual(
            self.component.result_output().data["operation"]["status"], "failed"
        )

    def test_write_transport_failures_are_unknown_and_stop_task(self):
        self.component.set(
            operation=Data(
                data={
                    "action": "close",
                    "request_id": "close-uncertain",
                    "grant_ref": "grant",
                }
            )
        )
        for failure in (
            TimeoutError("dummy-secret"),
            ConnectionResetError(),
            ValueError("github_issue_unavailable"),
        ):
            self.mock.side_effect = failure
            self.component._pre_run_setup()
            result = self.component.result_output().data
            self.assertEqual(
                result["operation"],
                {"status": "unknown", "error_category": "issue_write_unknown"},
            )
            self.assertEqual(self.component.task_output().text, "")
            self.assertNotIn("dummy-secret", json.dumps(result))
        self.mock.side_effect = ValueError("issue_grant_unavailable")
        self.component._pre_run_setup()
        self.assertEqual(
            self.component.result_output().data["operation"]["status"], "failed"
        )
