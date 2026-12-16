"""Verify pinned, data-only TextInput and TextOutput build history."""

from datetime import timedelta
import json
from importlib.metadata import PackageNotFoundError, version
import re
from uuid import UUID

from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    MAX_NATIVE_TEXT_BUILD_CHARS,
    NATIVE_TEXT_RENDERER_VERSION,
)


class NativeTextBuild:
    """Compare bounded native records without parsing stored YAML or reporting values."""

    def __init__(self):
        self.dump = None
        try:
            if version("PyYAML") == NATIVE_TEXT_RENDERER_VERSION:
                from yaml import safe_dump

                self.dump = safe_dump
        except (ImportError, PackageNotFoundError):
            pass

    @staticmethod
    def _unique(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("duplicate_json_member")
        return values

    @staticmethod
    def _json(value, *, sort_keys=False):
        """A typed comparison distinguishes booleans from numeric values."""
        return json.dumps(
            value, sort_keys=sort_keys, ensure_ascii=True, allow_nan=False
        )

    def accepts_chat(
        self, kind, flow_id, job_id, session_id, source_id, data, artifacts, params
    ):
        """Verify the native API build of a stored, attachment-free chat message."""
        if (
            self.dump is None
            or kind not in ("ChatInput", "ChatOutput")
            or any(
                not isinstance(value, str)
                or len(value) > MAX_NATIVE_TEXT_BUILD_CHARS
                or "\0" in value
                for value in (flow_id, job_id, session_id, data, artifacts, params)
            )
        ):
            return False
        try:
            artifact = self._chat_build_artifact(
                kind, flow_id, job_id, session_id, source_id, data
            )
            actual_artifacts = json.loads(artifacts, object_pairs_hook=self._unique)
            display = {
                "Message": artifact["message"],
                "Sender": artifact["sender"],
                "Sender Name": artifact["sender_name"],
                "Files": [],
                "Type": "object",
            }
            return self._json(actual_artifacts, sort_keys=True) == self._json(
                artifact, sort_keys=True
            ) and params == self.dump(
                [display], default_flow_style=False, allow_unicode=True
            )
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
        ):
            return False

    def accepts_chat_event_build(
        self, kind, flow_id, job_id, session_id, source_id, data
    ):
        """Verify the complete build data stored in a native AG-UI state delta."""
        if (
            kind not in ("ChatInput", "ChatOutput")
            or not isinstance(data, str)
            or len(data) > MAX_NATIVE_TEXT_BUILD_CHARS
            or "\0" in data
        ):
            return False
        try:
            self._chat_build_artifact(
                kind, flow_id, job_id, session_id, source_id, data
            )
            return True
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
        ):
            return False

    def _chat_build_artifact(self, kind, flow_id, job_id, session_id, source_id, data):
        """Validate the common complete build data before trusting its artifact."""
        actual = json.loads(data, object_pairs_hook=self._unique)
        elapsed = actual["timedelta"]
        if type(elapsed) not in (int, float) or elapsed < 0:
            raise ValueError("unrecognized_native_chat_build_duration")
        expected = self._chat_from_record(
            kind, flow_id, job_id, session_id, source_id, actual["results"]["message"]
        )
        if self._json(actual, sort_keys=True) != self._json(
            self._wrapped(expected, elapsed), sort_keys=True
        ):
            raise ValueError("unrecognized_native_chat_build_data")
        return expected["artifacts"]

    def accepts_chat_message(self, kind, flow_id, job_id, session_id, source_id, data):
        """Verify a structured chat Message when no vertex build was persisted."""
        if (
            kind not in ("ChatInput", "ChatOutput")
            or not isinstance(data, str)
            or len(data) > MAX_NATIVE_TEXT_BUILD_CHARS
            or "\0" in data
        ):
            return False
        try:
            actual = json.loads(data, object_pairs_hook=self._unique)
            expected = self._chat_from_record(
                kind, flow_id, job_id, session_id, source_id, actual
            )
            return self._json(actual, sort_keys=True) == self._json(
                expected["results"]["message"], sort_keys=True
            )
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
            OverflowError,
        ):
            return False

    @classmethod
    def _chat_from_record(cls, kind, flow_id, job_id, session_id, source_id, result):
        stored = result["data"]
        stamp = stored["timestamp"]
        text = stored["text"]
        if (
            not isinstance(text, str)
            or "\0" in text
            or not isinstance(stamp, str)
            or re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6} UTC", stamp) is None
            or (kind == "ChatOutput" and not isinstance(source_id, str))
        ):
            raise ValueError("unrecognized_native_chat_shape")
        return cls._expected_chat(
            kind,
            str(UUID(flow_id)),
            str(UUID(job_id)),
            session_id,
            str(UUID(stored["id"])),
            source_id,
            stamp,
            text,
        )

    def accepts(self, vertex_id, flow_id, kind, data, artifacts, params):
        """Return one SQLite boolean even when submitted history is malformed."""
        if (
            self.dump is None
            or kind not in ("TextInput", "TextOutput")
            or any(
                not isinstance(value, str)
                or len(value) > MAX_NATIVE_TEXT_BUILD_CHARS
                or "\0" in value
                for value in (vertex_id, flow_id, data, artifacts, params)
            )
        ):
            return False
        try:
            expected_artifacts = self._text_build_artifact(
                vertex_id, flow_id, kind, data
            )
            actual_artifacts = json.loads(artifacts, object_pairs_hook=self._unique)
            if self._json(actual_artifacts, sort_keys=True) != self._json(
                expected_artifacts, sort_keys=True
            ):
                return False
            return params == self.dump(
                [{"Text": expected_artifacts["text"]}],
                default_flow_style=False,
                allow_unicode=True,
            )
        except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
            return False

    def accepts_text_event_build(self, vertex_id, flow_id, kind, data):
        """Verify the complete text build output carried in an AG-UI state delta."""
        if (
            kind not in ("TextInput", "TextOutput")
            or not isinstance(data, str)
            or len(data) > MAX_NATIVE_TEXT_BUILD_CHARS
            or "\0" in data
        ):
            return False
        try:
            self._text_build_artifact(vertex_id, flow_id, kind, data, wrapped=True)
            return True
        except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
            return False

    def _text_build_artifact(self, vertex_id, flow_id, kind, data, *, wrapped=False):
        """Validate text result data before accepting its display artifact."""
        actual = json.loads(data, object_pairs_hook=self._unique)
        text = actual["outputs"]["text"]["message"]
        stamp = actual["results"]["text"]["data"]["timestamp"]
        if (
            not isinstance(text, str)
            or "\0" in text
            or not isinstance(stamp, str)
            or re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6} UTC", stamp) is None
        ):
            raise ValueError("unrecognized_native_text_result")
        expected, artifacts = self._expected(
            kind, vertex_id, str(UUID(flow_id)), stamp, text
        )
        if wrapped or "message" in actual:
            elapsed = actual["timedelta"]
            if type(elapsed) not in (int, float) or elapsed < 0:
                raise ValueError("unrecognized_native_text_build_duration")
            expected = self._wrapped(expected, elapsed)
        if self._json(actual, sort_keys=True) != self._json(expected, sort_keys=True):
            raise ValueError("unrecognized_native_text_build_data")
        return artifacts

    @staticmethod
    def _wrapped(data, elapsed):
        """Reproduce the pinned API result's artifact and duration fields."""
        delta = timedelta(seconds=elapsed)
        if delta < timedelta(seconds=1):
            formatted = f"{round(delta / timedelta(milliseconds=1))} ms"
        else:
            minutes = delta // timedelta(minutes=1)
            seconds = (
                round((delta - timedelta(minutes=minutes)).total_seconds(), 1)
                if minutes
                else round(elapsed, 1)
            )
            second_unit = "second" if seconds == 1 else "seconds"
            formatted = f"{seconds} {second_unit}"
            if minutes:
                minute_unit = "minute" if minutes == 1 else "minutes"
                formatted = f"{minutes} {minute_unit}, {formatted}"
        return {
            "results": data["results"],
            "outputs": data["outputs"],
            "logs": data["logs"],
            "message": data["artifacts"],
            "artifacts": data["artifacts"],
            "timedelta": elapsed,
            "duration": formatted,
            "used_frozen_result": data["used_frozen_result"],
            "token_usage": data["token_usage"],
        }

    @staticmethod
    def _message_fields(flow_id, stamp):
        """Reproduce the shared plain native Message defaults."""
        return {
            "files": [],
            "sender": None,
            "sender_name": None,
            "session_id": "",
            "context_id": "",
            "run_id": None,
            "timestamp": stamp,
            "flow_id": flow_id,
            "error": False,
            "edit": False,
            "properties": {
                "text_color": None,
                "background_color": None,
                "edited": False,
                "source": {"id": None, "display_name": None, "source": None},
                "icon": None,
                "allow_markdown": False,
                "positive_feedback": None,
                "state": "complete",
                "targets": [],
                "usage": None,
                "build_duration": None,
            },
            "category": "message",
            "content_blocks": [],
            "duration": None,
            "session_metadata": None,
        }

    @classmethod
    def _expected_chat(
        cls, kind, flow_id, job_id, session_id, message_id, source_id, stamp, text
    ):
        fields = cls._message_fields(flow_id, stamp)
        sender, name = ("User", "User") if kind == "ChatInput" else ("Machine", "AI")
        fields.update(
            sender=sender,
            sender_name=name,
            session_id=session_id,
            run_id=job_id,
            session_metadata={"graph_run_id": job_id},
        )
        if kind == "ChatOutput":
            fields["properties"]["source"] = {
                "id": source_id,
                "display_name": "Chat Input",
                "source": "Chat Input",
            }
        artifact = {
            "type": "object",
            "files": [],
            "message": text,
            "sender": sender,
            "sender_name": name,
        }
        return {
            "results": {
                "message": {
                    "text_key": "text",
                    "data": {"text": text, "id": message_id, **fields},
                    "default_value": "",
                    **fields,
                    "text": text,
                }
            },
            "artifacts": artifact,
            "outputs": {"message": {"message": text, "type": "text"}},
            "logs": {"message": []},
            "used_frozen_result": False,
            "token_usage": None,
        }

    @classmethod
    def _expected(cls, kind, vertex_id, flow_id, stamp, text):
        """Reproduce the two native components' closed plain-text record shape."""
        fields = cls._message_fields(flow_id, stamp)
        message = {"text": text, **fields}
        artifact = {
            "repr": json.dumps(message, indent=4) if kind == "TextInput" else text,
            "raw": text,
            "type": "text",
        }
        artifacts = {"text": artifact}
        return (
            {
                "results": {
                    "text": {
                        "text_key": "text",
                        "data": message,
                        "default_value": "",
                        **fields,
                        "text": text,
                    }
                },
                "artifacts": artifacts,
                "outputs": {"text": {"message": text, "type": "text"}},
                "logs": {"text": []},
                "messages": [
                    {
                        "message": text,
                        "sender": "Machine",
                        "sender_name": "AI",
                        "session_id": "",
                        "stream_url": None,
                        "component_id": vertex_id,
                        "files": [],
                        "type": "text",
                    }
                ],
                "timedelta": None,
                "duration": None,
                "component_display_name": (
                    "Text Input" if kind == "TextInput" else "Text Output"
                ),
                "component_id": vertex_id,
                "used_frozen_result": False,
                "token_usage": None,
            },
            artifacts,
        )
