"""Observe pinned native history serialization using synthetic messages only."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from catalog.bootstrap import NativeCatalogBootstrap, StdoutGuard
from catalog.settings import CHILD_ENVIRONMENT, DATABASE_PATH
from catalog.variants import CatalogVariantDriver


class MessageHistory:
    """Write three synthetic rows using the native message persistence models."""

    @classmethod
    def main(cls) -> int:
        guard = StdoutGuard()
        phase = "environment"
        try:
            guard.install()
            phase = "bootstrap"
            expected = CatalogVariantDriver.read_sealed().candidate
            observed = NativeCatalogBootstrap(guard).native_fields()
            if not expected.matches_fields(observed):
                raise ValueError()
            phase = "persist"
            os.environ.update(CHILD_ENVIRONMENT)
            cls.persist()
            phase = "observe"
            records = cls.observe()
            outcome = {"outcome": "passed", "records": records}
        except Exception as error:
            outcome = {
                "outcome": "failed",
                "phase": phase,
                "error_type": type(error).__name__,
            }
        guard.emit(json.dumps(outcome, sort_keys=True))
        return int(outcome["outcome"] != "passed")

    @staticmethod
    def persist(include_tool: bool = True) -> None:
        """Use native conversion and persist the selected synthetic history cases."""
        from langflow.services.database.models.message.model import MessageTable
        from lfx.schema.content_types import (
            ContentBlock,
            ReasoningContent,
            TextContent,
            ToolContent,
            UsageContent,
        )
        from lfx.schema.message import Message
        from lfx.schema.properties import Properties, Source, Usage
        from sqlmodel import Session, create_engine

        payloads = (
            Message(
                text="Synthetic historical reply.",
                sender="Machine",
                sender_name="Fixture",
                session_id="plain",
            ),
            Message(
                text="Synthetic rich reply.",
                sender="Machine",
                sender_name="Fixture",
                session_id="rich",
                properties=Properties(
                    allow_markdown=True,
                    source=Source(
                        id="fixture-agent",
                        display_name="Fixture Agent",
                        source="fixture-model",
                    ),
                    usage=Usage(input_tokens=12, output_tokens=7, total_tokens=19),
                ),
                content_blocks=[
                    ContentBlock(
                        id="fixture-group",
                        title="Fixture steps",
                        header={"title": "Fixture steps", "icon": "MessageSquare"},
                        contents=[
                            TextContent(
                                text="A fixture answer mentions API tokens as prose."
                            ),
                            ReasoningContent(text="Synthetic reasoning."),
                            UsageContent(
                                input_tokens=12, output_tokens=7, model="fixture-model"
                            ),
                        ],
                    )
                ],
            ),
            Message(
                text="Synthetic tool output.",
                sender="Machine",
                sender_name="Fixture",
                session_id="tool",
                content_blocks=[
                    ToolContent(
                        id="fixture-tool",
                        name="fixture_tool",
                        input={"query": "example"},
                        output={"summary": "example"},
                    )
                ],
            ),
        )
        if not include_tool:
            payloads = payloads[:2]
        engine = create_engine(f"sqlite:///{DATABASE_PATH}")
        try:
            with Session(engine) as session:
                session.add_all(
                    MessageTable.from_message(message) for message in payloads
                )
                session.commit()
        finally:
            engine.dispose()

    @staticmethod
    def observe() -> dict:
        """Read only the three known synthetic records after closing the writer."""
        uri = Path(DATABASE_PATH).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            rows = connection.execute(
                "SELECT session_id, typeof(properties), properties, "
                "typeof(content_blocks), content_blocks, typeof(session_metadata), "
                "session_metadata FROM message ORDER BY session_id"
            ).fetchall()
        if [row[0] for row in rows] != ["plain", "rich", "tool"]:
            raise ValueError()
        return {
            case: {
                name: {"storage": storage, "json": json.loads(value) if value else None}
                for name, storage, value in (
                    ("properties", properties_type, properties),
                    ("content_blocks", content_type, content),
                    ("session_metadata", metadata_type, metadata),
                )
            }
            for case, properties_type, properties, content_type, content, metadata_type, metadata in rows
        }


if __name__ == "__main__":
    raise SystemExit(MessageHistory.main())
