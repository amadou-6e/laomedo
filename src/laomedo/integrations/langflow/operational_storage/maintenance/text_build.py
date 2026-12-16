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
            actual_data = json.loads(data, object_pairs_hook=self._unique)
            actual_artifacts = json.loads(artifacts, object_pairs_hook=self._unique)
            text = actual_data["outputs"]["text"]["message"]
            stamp = actual_data["results"]["text"]["data"]["timestamp"]
            if not isinstance(text, str) or "\0" in text or not isinstance(stamp, str):
                return False
            if (
                re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{6} UTC", stamp)
                is None
            ):
                return False
            expected_data, expected_artifacts = self._expected(
                kind, vertex_id, str(UUID(flow_id)), stamp, text
            )
            if "message" in actual_data:
                elapsed = actual_data["timedelta"]
                if type(elapsed) not in (int, float) or elapsed < 0:
                    return False
                expected_data = self._wrapped(expected_data, elapsed)
            if self._json(actual_data, sort_keys=True) != self._json(
                expected_data, sort_keys=True
            ) or self._json(actual_artifacts, sort_keys=True) != self._json(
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
    def _expected(kind, vertex_id, flow_id, stamp, text):
        """Reproduce the two native components' closed plain-text record shape."""
        fields = {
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
