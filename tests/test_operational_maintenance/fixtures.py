"""Synthetic native text-build rows and their pinned saved graph."""

from importlib.resources import files
import json
from pathlib import Path
from uuid import UUID


def insert_native_text_builds(connection, owner, *, filename="native_text_builds.json"):
    """Keep the original native display YAML while associating the fixture with its graph."""
    catalog = json.loads(
        files("laomedo.integrations.langflow.operational_storage.maintenance")
        .joinpath("native_graph_templates.json")
        .read_bytes()
    )
    rows = json.loads(Path(__file__).with_name("data").joinpath(filename).read_bytes())
    source, target = (row["id"] for row in rows)
    flow_id = UUID(rows[0]["data"]["results"]["text"]["flow_id"]).hex
    outgoing = {
        "id": source,
        "dataType": "TextInput",
        "name": "text",
        "output_types": ["Message"],
    }
    incoming = {
        "id": target,
        "fieldName": "input_value",
        "inputTypes": ["Message"],
        "type": "str",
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
                ((source, "TextInput"), (target, "TextOutput"))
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
    graph["nodes"][0]["data"]["node"]["template"]["input_value"]["value"] = rows[0][
        "data"
    ]["outputs"]["text"]["message"]
    connection.execute(
        "INSERT INTO flow(id,name,data,user_id) VALUES (?, 'Text history', ?, ?)",
        (flow_id, json.dumps(graph), owner),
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
