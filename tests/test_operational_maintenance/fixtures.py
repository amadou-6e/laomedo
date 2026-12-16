"""Synthetic native text and chat rows and their pinned saved graphs."""

from importlib.resources import files
import json
from pathlib import Path
from uuid import UUID


def _insert_native_flow(connection, owner, rows, *, chat=False):
    """Associate the native record identities with their pinned graph."""
    catalog = json.loads(
        files("laomedo.integrations.langflow.operational_storage.maintenance")
        .joinpath("native_graph_templates.json")
        .read_bytes()
    )
    source, target = (row["id"] for row in rows)
    source_kind, sink_kind, result = (
        ("ChatInput", "ChatOutput", "message")
        if chat
        else ("TextInput", "TextOutput", "text")
    )
    flow_id = UUID(rows[0]["data"]["results"][result]["flow_id"]).hex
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
    input_text = (
        "Saved chat template text"
        if chat
        else rows[0]["data"]["outputs"][result]["message"]
    )
    graph["nodes"][0]["data"]["node"]["template"]["input_value"]["value"] = input_text
    connection.execute(
        "INSERT INTO flow(id,name,data,user_id) VALUES (?, ?, ?, ?)",
        (flow_id, "Chat history" if chat else "Text history", json.dumps(graph), owner),
    )
    return flow_id, graph


def _native_background_history(*, chat=False):
    return json.loads(
        Path(__file__)
        .with_name("data")
        .joinpath(
            "native_chat_history.json" if chat else "native_background_history.json"
        )
        .read_bytes()
    )


def insert_native_text_builds(connection, owner, *, api_response=False):
    """Keep the original native display YAML while associating the fixture with its graph."""
    if api_response:
        rows = [
            {
                **row,
                "data": json.loads(row["data"]),
                "artifacts": json.loads(row["artifacts"]),
            }
            for row in _native_background_history()["vertex_build"]
        ]
    else:
        rows = json.loads(
            Path(__file__)
            .with_name("data")
            .joinpath("native_text_builds.json")
            .read_bytes()
        )
    flow_id, graph = _insert_native_flow(connection, owner, rows)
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


def insert_native_background_history(connection, owner, *, chat=False):
    """Insert verbatim SQLite history from one synthetic completed native run."""
    history = _native_background_history(chat=chat)
    build_nodes = [
        {**row, "data": json.loads(row["data"])} for row in history["vertex_build"]
    ]
    _insert_native_flow(connection, owner, build_nodes, chat=chat)
    history["job"][0]["user_id"] = owner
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
