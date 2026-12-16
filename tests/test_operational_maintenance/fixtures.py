"""Synthetic native text and chat rows and their pinned saved graphs."""

from importlib.resources import files
import json
from pathlib import Path
from uuid import UUID

_TEXT_VARIANTS = {"text", "agui-text", "text-pruned", "agui-text-pruned"}


def _insert_native_flow(connection, owner, flow_id, vertices, input_text, *, variant):
    """Associate the native record identities with their pinned graph."""
    catalog = json.loads(
        files("laomedo.integrations.langflow.operational_storage.maintenance")
        .joinpath("native_graph_templates.json")
        .read_bytes()
    )
    source, target = vertices
    chat = variant not in _TEXT_VARIANTS
    source_kind, sink_kind, result = (
        ("ChatInput", "ChatOutput", "message")
        if chat
        else ("TextInput", "TextOutput", "text")
    )
    outgoing = {
        "id": source,
        "dataType": source_kind,
        "name": result,
        "output_types": ["Message"],
    }
    incoming = {
        "id": target,
        "fieldName": "input_value",
        "inputTypes": (
            catalog[sink_kind]["template"]["input_value"]["input_types"]
            if chat
            else ["Message"]
        ),
        "type": "other" if chat else "str",
    }
    graph = {
        "nodes": [
            {
                "id": node_id,
                "type": "genericNode",
                "position": {"x": index * 350, "y": 0},
                "data": {"id": node_id, "type": kind, "node": catalog[kind]},
            }
            for index, (node_id, kind) in enumerate(
                ((source, source_kind), (target, sink_kind))
            )
        ],
        "edges": [
            {
                "id": "text-output-edge",
                "source": source,
                "target": target,
                "sourceHandle": json.dumps(outgoing),
                "targetHandle": json.dumps(incoming),
                "data": {"sourceHandle": outgoing, "targetHandle": incoming},
            }
        ],
    }
    graph["nodes"][0]["data"]["node"]["template"]["input_value"]["value"] = input_text
    connection.execute(
        "INSERT INTO flow(id,name,data,user_id) VALUES (?, ?, ?, ?)",
        (flow_id, f"Synthetic {variant} history", json.dumps(graph), owner),
    )
    return graph


def _native_history(variant):
    filename = {
        "text": "native_background_history.json",
        "chat": "native_chat_history.json",
        "agui-chat": "native_agui_chat_history.json",
        "agui-chat-session": "native_agui_chat_session_history.json",
        "agui-chat-pruned": "native_agui_chat_pruned_history.json",
        "chat-pruned": "native_langflow_chat_pruned_history.json",
        "agui-text": "native_agui_text_history.json",
        "agui-text-pruned": "native_agui_text_pruned_history.json",
        "text-pruned": "native_langflow_text_pruned_history.json",
        "streamed-chat": "native_streamed_chat_history.json",
        "streamed-chat-session": "native_streamed_chat_session_history.json",
    }[variant]
    return json.loads(Path(__file__).with_name("data").joinpath(filename).read_bytes())


def insert_native_text_builds(connection, owner, *, api_response=False):
    """Keep the original native display YAML while associating the fixture with its graph."""
    if api_response:
        rows = [
            {
                **row,
                "data": json.loads(row["data"]),
                "artifacts": json.loads(row["artifacts"]),
            }
            for row in _native_history("text")["vertex_build"]
        ]
    else:
        rows = json.loads(
            Path(__file__)
            .with_name("data")
            .joinpath("native_text_builds.json")
            .read_bytes()
        )
    flow_id = UUID(rows[0]["data"]["results"]["text"]["flow_id"]).hex
    graph = _insert_native_flow(
        connection,
        owner,
        flow_id,
        [row["id"] for row in rows],
        rows[0]["data"]["outputs"]["text"]["message"],
        variant="text",
    )
    builds = [
        (
            row["id"],
            flow_id,
            json.dumps(row["data"]),
            json.dumps(row["artifacts"]),
            row["params"],
        )
        for row in rows
    ]
    for index, build in enumerate(builds):
        connection.execute(
            "INSERT INTO vertex_build(build_id,id,flow_id,data,artifacts,params,timestamp,valid) "
            "VALUES (?, ?, ?, ?, ?, ?, '2026-01-01', 1)",
            (f"native-{index}", *build),
        )
    return flow_id, graph, builds


def insert_native_history(connection, owner, *, variant="text"):
    """Insert verbatim SQLite history from one synthetic completed native run."""
    history = _native_history(variant)
    flow_id = history["job"][0]["flow_id"]
    vertices = list(dict.fromkeys(row["vertex_id"] for row in history["transaction"]))
    input_text = (
        json.loads(history["transaction"][0]["inputs"])["input_value"]
        if variant in _TEXT_VARIANTS
        else "Saved chat template text"
    )
    _insert_native_flow(
        connection, owner, flow_id, vertices, input_text, variant=variant
    )
    for row in history["job"]:
        row["user_id"] = owner
    for row in history.get("message", ()):
        row["user_id"] = owner
    for table, rows in history.items():
        columns = ",".join(rows[0])
        placeholders = ",".join("?" for _ in rows[0])
        connection.executemany(
            f'INSERT INTO "{table}" ({columns}) VALUES ({placeholders})',
            (tuple(row.values()) for row in rows),
        )
    return history
