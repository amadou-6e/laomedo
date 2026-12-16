"""Observe pinned native TextInput and TextOutput build serialization."""

import asyncio
from copy import deepcopy
import json
from uuid import uuid4

from langflow.services.database.models.vertex_builds.model import (
    VertexBuildBase,
    VertexBuildTable,
)
from lfx.components.input_output import TextInputComponent, TextOutputComponent
from lfx.graph import Graph
from lfx.graph.graph.schema import VertexBuildResult
from test_operational_maintenance.test_native_admission import (
    NativeInstallationInspectionTests,
)
from yaml import safe_dump


async def text_builds(value):
    source = TextInputComponent().set(input_value=value)
    target = TextOutputComponent().set(input_value=source.text_response)
    graph = Graph(start=source, end=target, flow_id=str(uuid4()))
    snapshots = []

    async for result in graph.async_start():
        if not isinstance(result, VertexBuildResult):
            continue
        row = VertexBuildBase(
            id=result.vertex.id,
            flow_id=graph.flow_id,
            params=str(result.params) if result.params else None,
            valid=result.valid,
            data=result.result_dict.model_dump(),
            artifacts=result.artifacts,
        )
        stored = VertexBuildTable(**row.model_dump())
        snapshots.append(
            stored.model_dump(
                mode="json", include={"id", "data", "artifacts", "params", "valid"}
            )
        )

    if len(snapshots) != 2 or not all(item["valid"] for item in snapshots):
        raise RuntimeError("The synthetic native text graph did not build twice")
    return snapshots


def has_same_display(row):
    """Recreate native display YAML without parsing any supplied YAML."""
    data = row["data"]
    artifacts = row["artifacts"]
    if set(artifacts) != {"text"} or artifacts != data["artifacts"]:
        return False
    artifact = artifacts["text"]
    if set(artifact) != {"type", "raw", "repr"} or artifact["type"] != "text":
        return False
    if not isinstance(artifact["raw"], str) or not isinstance(artifact["repr"], str):
        return False
    message = data["results"]["text"]
    text = message["text"]
    if (
        not isinstance(text, str)
        or text != message["data"]["text"]
        or artifact["raw"] != text
        or data["outputs"] != {"text": {"message": text, "type": "text"}}
    ):
        return False
    if row["id"].startswith("TextInputComponent-"):
        expected_repr = json.dumps(message["data"], indent=4)
    elif row["id"].startswith("TextOutputComponent-"):
        expected_repr = text
    else:
        return False
    return artifact["repr"] == expected_repr and row["params"] == safe_dump(
        [{"Text": artifact}], default_flow_style=False, allow_unicode=True
    )


def currently_refused(row):
    """Observe the schema policy against one real writer shape."""
    fixture = NativeInstallationInspectionTests()
    fixture.setUp()
    try:
        fixture.connection.execute(
            "INSERT INTO vertex_build (build_id,id,flow_id,timestamp,valid,data,artifacts,params) "
            "VALUES ('build',?,'flow','2026-01-01',?,?,?,?)",
            (
                row["id"],
                row["valid"],
                json.dumps(row["data"]),
                json.dumps(row["artifacts"]),
                row["params"],
            ),
        )
        fixture.connection.execute("PRAGMA query_only=ON")
        report = fixture.inspector.inspect(fixture.connection)
        return (
            report.status == "refused"
            and report.refusal.value == "secret_configuration_unclassified"
        )
    finally:
        fixture.doCleanups()


async def run():
    cases = (
        "Synthetic build history",
        "First line\nsecond line\n",
        "München \u2603",
        'yaml: {label: "literal"} # text',
    )
    read = 0
    for text in cases:
        for row in await text_builds(text):
            if not currently_refused(row):
                raise RuntimeError("The admission baseline changed")
            if not has_same_display(row):
                raise RuntimeError(
                    f"Native display reconstruction drifted for {row['id'].split('-')[0]}"
                )
            changed = deepcopy(row)
            changed["params"] += "\nadditional_configuration: synthetic\n"
            if has_same_display(changed):
                raise RuntimeError("Extra YAML was admitted")
            changed = deepcopy(row)
            changed["artifacts"]["text"]["repr"] = "Unrelated artifact"
            changed["data"]["artifacts"] = changed["artifacts"]
            changed["params"] = safe_dump(
                [{"Text": changed["artifacts"]["text"]}],
                default_flow_style=False,
                allow_unicode=True,
            )
            if has_same_display(changed):
                raise RuntimeError(
                    "A matching YAML string with unrelated artifact text was admitted"
                )
            read += 1
    print(
        json.dumps(
            {
                "native_rows": read,
                "currently_refused": read,
                "matched_display": read,
                "rejected_mutations": 2 * read,
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(run())
