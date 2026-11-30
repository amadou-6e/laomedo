"""Bounded shared framing; semantic calls belong to the provider channel suite."""

from io import BytesIO
import json
import unittest

from laomedo.integrations.langflow.execution.worker.channel import GraphWorkerChannel
from laomedo.integrations.langflow.execution.worker.errors import GraphWorkerError
from laomedo.integrations.langflow.execution.worker.settings import (
    GRAPH_WORKER_PREFIX,
    GRAPH_WORKER_MESSAGE_BYTES,
)


class GraphWorkerFrameTests(unittest.TestCase):
    """Malformed, oversized or closed frames never echo private source bytes."""

    def test_malformed_and_duplicate_json_is_refused_without_echoing_private_text(self):
        for data in (
            b"not a private frame\n",
            GRAPH_WORKER_PREFIX + b"[]\n",
            GRAPH_WORKER_PREFIX + b'{"payload":"private text","payload":{}}\n',
            GRAPH_WORKER_PREFIX + json.dumps({"payload": "private text"}).encode(),
        ):
            with self.assertRaises(GraphWorkerError) as caught:
                GraphWorkerChannel.read_message(BytesIO(data))
            self.assertNotIn("private text", str(caught.exception))

    def test_closed_or_oversized_frames_are_fixed_failures(self):
        closed = BytesIO()
        closed.close()
        for stream in (
            closed,
            BytesIO(),
            BytesIO(GRAPH_WORKER_PREFIX + b"x" * GRAPH_WORKER_MESSAGE_BYTES),
        ):
            with (
                self.subTest(stream=type(stream).__name__),
                self.assertRaises(GraphWorkerError),
            ):
                GraphWorkerChannel.read_message(stream)
        for stream, value in (
            (closed, {}),
            (BytesIO(), {"private": "x" * GRAPH_WORKER_MESSAGE_BYTES}),
        ):
            with self.subTest(write=True), self.assertRaises(GraphWorkerError):
                GraphWorkerChannel.write_message(stream, value)
