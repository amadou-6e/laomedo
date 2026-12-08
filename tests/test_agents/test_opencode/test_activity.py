import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from laomedo.agents.agents.opencode.activity.projection import project
from laomedo.agents.agents.opencode.activity.projection import estimate_native
from laomedo.agents.activity.acp.capture import AcpCapture
from laomedo.agents.agents.opencode.history.models import (
    HistorySource,
    NativeExport,
    NativeHistory,
)
from laomedo.agents.agents.opencode.history.reader import HistoryReader


def message(identity, role, text, **changes):
    return {
        "info": {
            "id": identity,
            "role": role,
            "sessionID": "ses_root",
            "time": {"created": 1000, "completed": 2000},
            **changes,
        },
        "parts": [{"type": "text", "text": text}],
    }


def event(messages):
    return {
        "received_at": "2026-10-19T10:00:00+00:00",
        "raw": {
            "method": "opencode/messageSnapshot",
            "params": {"sessionID": "ses_root", "messages": messages},
        },
    }


class OpenCodeActivityTests(unittest.TestCase):
    def test_retained_export_keeps_safe_session_and_tool_projection(self):
        """Use the actual native-export and ACP writers without opening a native client."""
        answer = message("answer", "assistant", "Done", parentID="user")
        answer["parts"].insert(
            0,
            {
                "id": "tool",
                "type": "tool",
                "tool": "laomedo_exec",
                "callID": "call",
                "state": {
                    "status": "completed",
                    "input": {
                        "command": "head -n 6 README.md",
                        "api_key": "tool-sentinel",
                    },
                    "output": "Use https://example.invalid/callback?code=output-sentinel",
                    "metadata": {"exit": 0},
                },
            },
        )
        with TemporaryDirectory() as private:
            root = Path(private)
            capture = AcpCapture(root, "attempt")
            capture.begin("ses_root", "Inspect the repository")
            capture.finish("ses_root", "completed")
            source = HistorySource(
                store=root,
                image_id="sha256:" + "a" * 64,
                endpoint="npipe://unused",
                receipts=root,
            )
            history = NativeHistory(
                root_id="ses_root",
                sessions={
                    "ses_root": NativeExport(
                        info={
                            "id": "ses_root",
                            "title": "Observed title",
                            "device_code": "metadata-sentinel",
                        },
                        messages=[answer],
                    )
                },
            )
            HistoryReader(source, root).retain(history, None, capture, [])
            run_fields = history.record_fields(None)
            journal = (root / "activity-events.jsonl").read_text(encoding="utf-8")
            exported = next((root / "native-exports").glob("*.json")).read_text(
                encoding="utf-8"
            )
        self.assertNotIn("sentinel", journal)
        self.assertNotIn("sentinel", exported)
        self.assertNotIn("sentinel", json.dumps(run_fields))
        self.assertEqual(
            run_fields["tools"][0]["input"]["command"], "head -n 6 README.md"
        )
        records = [
            {"raw": row["event"], "received_at": row["received_at"]}
            for row in map(json.loads, journal.splitlines())
        ]
        projected = project(records, root_thread="ses_root")
        self.assertEqual(projected["threads"][0]["title"], "Observed title")
        command = next(
            row["item"]
            for row in projected["items"]
            if row["item"]["type"] == "commandExecution"
        )
        self.assertEqual(command["command"], "head -n 6 README.md")
        self.assertEqual(command["exitCode"], 0)

    def test_native_abort_is_cancelled_and_default_zero_usage_is_unknown(self):
        aborted = message(
            "aborted",
            "assistant",
            "",
            parentID="user",
            error={"name": "MessageAbortedError"},
            tokens={
                "input": 0,
                "output": 0,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
        )
        value = project([event([aborted])], root_thread="ses_root")
        self.assertEqual(value["turns"][0]["status"], "cancelled")
        self.assertIsNone(value["usage"])
        self.assertIsNone(value["cost"]["amount"])

    def test_thread_cost_stays_unknown_when_a_priced_message_has_incomplete_peers(self):
        """A priced completed request cannot conceal missing usage in the same thread."""
        tokens = {
            "input": 4,
            "output": 3,
            "reasoning": 0,
            "cache": {"read": 0, "write": 0},
        }
        completed = message(
            "completed",
            "assistant",
            "Done",
            parentID="u1",
            providerID="test",
            modelID="model",
            tokens=tokens,
        )
        catalog = {
            "received_at": "2026-10-23T10:00:00+00:00",
            "raw": {
                "method": "opencode/modelCatalog",
                "params": {
                    "model": "test/model",
                    "rates": {
                        "input": 1,
                        "output": 5,
                        "cache": {"read": 0.1, "write": 1.25},
                    },
                },
            },
        }
        baseline = project([catalog, event([completed])], root_thread="ses_root")
        self.assertIsNotNone(baseline["cost"]["per_thread"]["ses_root"]["amount"])
        for changes in (
            {"error": {"name": "MessageAbortedError"}},
            {"time": {"created": 1000}},
            {"tokens": {"input": "invalid"}},
        ):
            with self.subTest(changes=changes):
                incomplete = message(
                    "incomplete", "assistant", "", parentID="u2", tokens=tokens
                )
                incomplete["info"].update(changes)
                value = project(
                    [catalog, event([completed, incomplete])], root_thread="ses_root"
                )
                self.assertIsNone(value["usage_by_thread"]["ses_root"])
                self.assertIsNone(value["cost"]["per_thread"]["ses_root"]["amount"])
                self.assertEqual(
                    value["cost"]["per_thread"]["ses_root"]["reason"],
                    "Thread token usage is incomplete.",
                )
                self.assertIsNone(value["cost"]["amount"])

    def test_cli_catalog_provenance_does_not_claim_an_http_request(self):
        rates = {"input": 1, "output": 5, "cache": {"read": 0.1, "write": 1.25}}
        usage = {
            "inputTokens": 5,
            "cachedInputTokens": 0,
            "cacheWriteInputTokens": 0,
            "outputTokens": 2,
        }
        result = estimate_native(
            "test/model", usage, rates, "native CLI models --verbose"
        )
        self.assertNotIn("endpoint", result["source_record"])
        self.assertEqual(
            result["source_record"]["provenance"], "native CLI models --verbose"
        )

    def test_thread_titles_and_turn_totals_are_observed_not_cumulative(self):
        first = message(
            "a",
            "assistant",
            "First",
            parentID="u1",
            tokens={
                "input": 4,
                "output": 2,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
        )
        second = message(
            "b",
            "assistant",
            "Second",
            parentID="u2",
            tokens={
                "input": 6,
                "output": 3,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
        )
        metadata = {
            "received_at": "2026-10-23T10:00:00+00:00",
            "raw": {
                "method": "opencode/sessionSnapshot",
                "params": {"session": {"id": "ses_root", "title": "Observed title"}},
            },
        }
        value = project([metadata, event([first, second])], root_thread="ses_root")
        self.assertEqual(value["threads"][0]["title"], "Observed title")
        self.assertEqual(
            [turn["usage"]["inputTokens"] for turn in value["turns"]], [4, 6]
        )
        self.assertEqual(
            [point["turn"] for point in value["usage_points"]], ["u1", "u2"]
        )
        self.assertEqual(
            [point["turn_usage"]["inputTokens"] for point in value["usage_points"]],
            [4, 6],
        )
        self.assertEqual(
            [point["usage"]["inputTokens"] for point in value["usage_points"]], [4, 10]
        )

    def test_live_parts_deltas_and_checkpoint_reconcile_without_double_charging(self):
        user = message("user", "user", "Read README")
        answer = message(
            "answer",
            "assistant",
            "Hello",
            parentID="user",
            providerID="test",
            modelID="model",
            tokens={
                "input": 4,
                "output": 3,
                "reasoning": 2,
                "cache": {"read": 10, "write": 1},
            },
        )

        def native(kind, **properties):
            return {
                "received_at": "2026-10-23T10:00:00+00:00",
                "raw": {
                    "method": "opencode/event",
                    "params": {
                        "sessionID": "ses_root",
                        "event": {"type": kind, "properties": properties},
                    },
                },
            }

        events = [
            native("message.updated", info=user["info"]),
            native("message.updated", info=answer["info"]),
            native(
                "message.part.updated",
                part={
                    "id": "p",
                    "messageID": "answer",
                    "sessionID": "ses_root",
                    "type": "text",
                    "text": "Hel",
                },
            ),
            native(
                "message.part.delta",
                messageID="answer",
                partID="p",
                field="text",
                delta="lo",
            ),
        ]
        live = project(events, root_thread="ses_root", model="test/model")
        self.assertEqual(live["items"][-1]["item"]["text"], "Hello")
        final = project(
            events + [event([user, answer])], root_thread="ses_root", model="test/model"
        )
        self.assertEqual(final["usage"], live["usage"])
        self.assertEqual(final["usage"]["inputTokens"], 15)
        self.assertEqual(len(final["usage_points"]), 1)
        late = native(
            "message.part.updated",
            part={
                "id": "p",
                "messageID": "answer",
                "sessionID": "ses_root",
                "type": "text",
                "text": "Old partial",
            },
        )
        reconciled = project(
            events + [event([user, answer]), late],
            root_thread="ses_root",
            model="test/model",
        )
        self.assertEqual(reconciled["items"][-1]["item"]["text"], "Hello")

    def test_native_child_link_inclusive_usage_and_unpriced_child_unknown(self):
        root = message(
            "root",
            "assistant",
            "Parent",
            parentID="u",
            tokens={
                "input": 4,
                "output": 3,
                "reasoning": 2,
                "cache": {"read": 10, "write": 1},
            },
        )
        child = message(
            "child",
            "assistant",
            "Child",
            sessionID="ses_child",
            parentID="c",
            tokens={
                "input": 2,
                "output": 1,
                "reasoning": 0,
                "cache": {"read": 0, "write": 0},
            },
        )
        link = {
            "received_at": "2026-10-23T10:00:00+00:00",
            "raw": {
                "method": "opencode/sessionSnapshot",
                "params": {"session": {"id": "ses_child", "parentID": "ses_root"}},
            },
        }
        snapshot = event([child])
        snapshot["raw"]["params"]["sessionID"] = "ses_child"
        value = project(
            [event([root]), link, snapshot], root_thread="ses_root", model="test/model"
        )
        self.assertEqual(value["usage"]["inputTokens"], 17)
        self.assertIn({"id": "ses_child", "parent": "ses_root"}, value["threads"])
        self.assertEqual(value["usage_by_thread"]["ses_child"]["outputTokens"], 1)
        self.assertIsNone(value["cost"]["amount"])

    def test_native_catalog_prices_cache_writes_and_request_context_tiers(self):
        rates = {
            "input": 1,
            "output": 5,
            "cache": {"read": 0.1, "write": 1.25},
            "tiers": [
                {
                    "tier": {"type": "context", "size": 100},
                    "input": 2,
                    "output": 10,
                    "cache": {"read": 0.2, "write": 2.5},
                }
            ],
        }
        usage = {
            "inputTokens": 50,
            "cachedInputTokens": 10,
            "cacheWriteInputTokens": 10,
            "outputTokens": 5,
        }
        result = estimate_native("test/model", usage, rates)
        self.assertAlmostEqual(result["amount"], (30 + 1 + 12.5 + 25) / 1_000_000)
        high = estimate_native("test/model", {**usage, "inputTokens": 150}, rates)
        self.assertAlmostEqual(high["amount"], (260 + 2 + 25 + 50) / 1_000_000)
        self.assertIn("not a Go subscription charge", result["basis"])
        self.assertIsNone(
            estimate_native("test/model", {**usage, "inputTokens": 1}, rates)["amount"]
        )

    def test_native_messages_keep_roles_sources_and_latest_usage_once(self):
        user = message("user", "user", "Read README")
        answer = message(
            "answer",
            "assistant",
            "Done",
            parentID="user",
            tokens={
                "input": 4,
                "output": 3,
                "reasoning": 2,
                "cache": {"read": 10, "write": 1},
            },
            cost=0,
        )
        value = project(
            [event([user, answer]), event([user, answer])],
            root_thread="ses_root",
            model="opencode-go/gpt-6-luna",
        )
        self.assertEqual(
            [item["item"]["type"] for item in value["items"]],
            ["userMessage", "agentMessage"],
        )
        self.assertEqual(value["items"][1]["item"]["native"], answer)
        self.assertEqual(value["usage"]["inputTokens"], 15)
        self.assertEqual(value["usage"]["outputTokens"], 5)
        self.assertEqual(len(value["usage_points"]), 1)
        self.assertIsNone(value["cost"]["amount"])
        self.assertIn("snapshot", value["telemetry_coverage"])

    def test_missing_usage_remains_unknown_and_foreign_session_messages_are_excluded(
        self,
    ):
        foreign = message("foreign", "assistant", "Unrelated", sessionID="ses_other")
        value = project(
            [event([foreign, message("answer", "assistant", "Done", parentID="user")])],
            root_thread="ses_root",
        )
        self.assertIsNone(value["usage"])
        self.assertEqual(len(value["items"]), 1)
        self.assertNotIn("Unrelated", str(value))
        self.assertEqual(value["uncorrelated_thread_count"], 1)

    def test_unknown_native_and_telemetry_sessions_are_counted_once(self):
        records = [
            {
                "received_at": "2026-10-19T10:00:00+00:00",
                "raw": {"method": method, "params": params},
            }
            for method, params in (
                ("opencode/event", {"sessionID": "ses_other", "event": {}}),
                ("otel/record", {"attributes": {"conversation.id": "ses_other"}}),
                ("otel/record", {"attributes": {"conversation.id": "ses_third"}}),
            )
        ]
        value = project(records, root_thread="ses_root")
        self.assertEqual(value["uncorrelated_thread_count"], 2)
        self.assertEqual(value["items"], [])
        self.assertEqual(value["telemetry"], [])

    def test_command_tool_is_readable_and_preserves_native_metadata(self):
        answer = message("answer", "assistant", "Done", parentID="user")
        tool = {
            "id": "tool",
            "type": "tool",
            "tool": "laomedo_exec",
            "callID": "call",
            "state": {
                "status": "completed",
                "input": {"command": "head -n 6 README.md"},
                "output": "Real read result",
                "metadata": {"exit": 0},
                "time": {"start": 1100, "end": 1800},
            },
        }
        answer["parts"].insert(0, tool)
        value = project([event([answer])], root_thread="ses_root")
        command = next(
            item["item"]
            for item in value["items"]
            if item["item"]["type"] == "commandExecution"
        )
        self.assertEqual(command["command"], "head -n 6 README.md")
        self.assertEqual(command["native"], tool)
        self.assertEqual(command["exitCode"], 0)

    def test_worker_result_envelope_is_readable_without_changing_source(self):
        answer = message("answer", "assistant", "Done", parentID="user")
        tool = {
            "id": "tool",
            "type": "tool",
            "tool": "laomedo_exec",
            "state": {
                "input": {"command": "head -n 6 README.md"},
                "output": '{"exit_code":0,"stdout":"README\\n","stderr":""}',
            },
        }
        answer["parts"] = [tool]
        value = project([event([answer])], root_thread="ses_root")
        command = value["items"][0]["item"]
        self.assertEqual(command["aggregatedOutput"], "README\n")
        self.assertEqual(command["exitCode"], 0)
        self.assertEqual(command["native"], tool)
