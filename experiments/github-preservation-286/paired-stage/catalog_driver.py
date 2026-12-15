"""Disposable native checks for the production backup and paired stage helpers."""

from contextlib import closing
from copy import deepcopy
import hashlib
import importlib
import json
import os
from pathlib import Path
import sqlite3
import sys

from catalog.bootstrap import NativeCatalogBootstrap, StdoutGuard
from catalog.settings import (
    CHILD_ENVIRONMENT,
    COPY_DIRECTORY,
    DATABASE_PATH,
    NATIVE_MIGRATION_HEAD,
)
from catalog.variants import CatalogVariantDriver
from laomedo.integrations.langflow.operational_storage.maintenance.inspection import (
    InstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    InspectionRefusal,
    InstallationCatalog,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)


class PairedStageFixture:
    """Create one fresh SQLite fixture in tmpfs and report only safe case outcomes."""

    ROOT = Path(COPY_DIRECTORY)
    ORIGINAL = Path(DATABASE_PATH)
    USER = "1" * 32
    FOLDER = "2" * 32
    FLOW = "3" * 32
    MESSAGE = "4" * 32
    TRACE = "5" * 32
    VERSION = "6" * 32
    STAMP = "2026-01-01 00:00:00"
    CREDENTIALS = ("fixture-password", "fixture-key")
    FLOW_DATA = '{"fixture":true}'
    CLASSIFIED_FLOW_DATA = '{"nodes":[],"edges":[]}'
    GRAPH_CASES = {
        "github-graph",
        "github-graph-url",
        "github-graph-config",
        "github-graph-raw-nul",
        "github-graph-json5",
        "mixed-graph",
        "mixed-connection-literal",
        "mixed-bridge-override",
    }
    HISTORY_CASES = {"rich-history", "unclassified-tool-history"}
    NATIVE_CASES = (
        {
            "classified",
            "unclassified-flow",
            "unclassified-profile",
        }
        | GRAPH_CASES
        | HISTORY_CASES
    )
    MESSAGE_TEXT = "fixture\x00response"
    MODULE_ROOT = "laomedo.integrations.langflow.operational_storage.maintenance"
    OVERLAY = Path("/opt/native-catalog/catalog/paired_stage_overlay.json")
    INSTALLED = Path("/usr/local/lib/python3.12/site-packages")

    @classmethod
    def main(cls) -> int:
        """One guarded success/refusal record, with no row values or diagnostics."""
        guard = StdoutGuard()
        phase = "environment"
        case = "invalid"
        try:
            guard.install()
            if len(sys.argv) != 2 or sys.argv[1] not in cls.NATIVE_CASES | {
                "paired",
                "incoming",
                "share-flow",
                "share-project",
            }:
                raise ValueError()
            case = sys.argv[1]
            phase = "bootstrap"
            expected = CatalogVariantDriver.read_sealed().candidate
            observed = NativeCatalogBootstrap(guard).native_fields()
            if not expected.matches_fields(observed):
                raise ValueError()
            phase = "overlay"
            overlay = cls.overlay()
            backup = overlay["backup"]
            stage = overlay["stage"]
            phase = "seed"
            flow_data = (
                cls.CLASSIFIED_FLOW_DATA
                if case in {"classified", "unclassified-profile"} | cls.HISTORY_CASES
                else cls.FLOW_DATA
            )
            if case.startswith("mixed-"):
                flow_data = cls.saved_mixed_graph(case, overlay["native"])
            elif case in cls.GRAPH_CASES:
                flow_data = cls.saved_github_graph(case, overlay["native"])
            cls.seed(case, flow_data)
            if case in cls.HISTORY_CASES:
                from catalog.message_history import MessageHistory

                os.environ.update(CHILD_ENVIRONMENT)
                MessageHistory.persist(include_tool=case == "unclassified-tool-history")
            phase = "admission"
            supported = frozenset(expected.seeded_tables) | {
                "user",
                "folder",
                "flow",
                "message",
                "trace",
            }
            if not supported <= OPERATIONAL_TABLES | IDENTITY_TABLES:
                raise ValueError()
            catalog = InstallationCatalog(
                native_revision=NATIVE_MIGRATION_HEAD,
                objects=expected.objects,
                foreign_keys=tuple(dict.fromkeys(expected.foreign_keys)),
                operational_tables=OPERATIONAL_TABLES,
                identity_tables=IDENTITY_TABLES,
                classified_tables=supported,
                autoincrement_tables=frozenset(expected.autoincrement_tables),
            )
            inspector = (
                overlay["native"].NativeInstallationInspection()
                if case in cls.NATIVE_CASES
                else InstallationInspection(catalog)
            )
            initial_digest = cls.digest(cls.ORIGINAL)
            with closing(cls.connect(cls.ORIGINAL, "ro")) as original:
                admission = inspector.inspect(original)
            if cls.digest(cls.ORIGINAL) != initial_digest:
                raise ValueError()
            if case not in {
                "paired",
                "classified",
                "github-graph",
                "mixed-graph",
                "rich-history",
            }:
                refusal = (
                    InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED
                    if case in cls.NATIVE_CASES
                    else InspectionRefusal.INCOMING_OPERATIONAL_REFERENCE
                )
                if admission.refusal is not refusal:
                    raise ValueError()
                outcome = {
                    "case": case,
                    "outcome": "passed",
                    "refusal": admission.refusal.value,
                }
                if case in cls.GRAPH_CASES | cls.HISTORY_CASES:
                    outcome["verified_original"] = True
            else:
                if admission.status != "admitted":
                    raise ValueError()
                phase = "backup"
                saved = cls.ROOT / "backup.db"
                identity = cls.ROOT / "identity.db"
                operations = cls.ROOT / "operations.db"
                digest = cls.digest(cls.ORIGINAL)
                cls.copy(backup.ColdDatabaseBackup, cls.ORIGINAL, saved)
                cls.copy(backup.ColdDatabaseBackup, saved, identity)
                if cls.digest(saved) != digest:
                    raise ValueError()
                phase = "canonical_schema"
                cls.prepare_operations(operations)
                phase = "operations_stage"
                with closing(cls.connect(operations, "rw")) as conn:
                    conn.execute("PRAGMA foreign_keys=ON")
                    cls.attach(conn, saved)
                    stage.OperationalStage.populate(conn, admission)
                phase = "identity_stage"
                with closing(cls.connect(identity, "rw")) as conn:
                    conn.execute("PRAGMA foreign_keys=OFF")
                    cls.attach(conn, saved)
                    stage.IdentityStage.clear_operations(conn, admission)
                phase = "verify"
                cls.verify(operations, identity, flow_data)
                if case == "rich-history":
                    with closing(cls.connect(operations, "ro")) as conn:
                        if conn.execute(
                            "SELECT count(*) FROM message WHERE session_id='rich' "
                            "AND json_extract(properties,'$.usage.total_tokens')=19 "
                            "AND json_extract(content_blocks,'$[0].type')='group'"
                        ).fetchone() != (1,):
                            raise ValueError()
                if cls.digest(saved) != digest or cls.digest(cls.ORIGINAL) != digest:
                    raise ValueError()
                outcome = {
                    "case": case,
                    "outcome": "passed",
                    "verified_backup": True,
                    "verified_operations": True,
                    "verified_identity": True,
                }
        except Exception as error:
            outcome = {"case": case, "outcome": "failed", "phase": phase}
            if isinstance(error, sqlite3.Error):
                outcome["sqlite_error"] = error.sqlite_errorname
        guard.emit(json.dumps(outcome, sort_keys=True))
        return int(outcome["outcome"] != "passed")

    @classmethod
    def overlay(cls, additional: tuple[str, ...] = ()) -> dict:
        """Validate exact imported module locations and pinned source bytes."""
        expected = json.loads(cls.OVERLAY.read_bytes())
        if set(expected) != {
            "backup",
            "inspection",
            "native",
            "stage",
            "settings",
            "utils",
        } | set(additional):
            raise ValueError()
        result = {}
        for name, digest in expected.items():
            module = f"{cls.MODULE_ROOT}.{name}"
            path = cls.INSTALLED.joinpath(*cls.MODULE_ROOT.split("."), name + ".py")
            if cls.digest(path) != digest:
                raise ValueError()
            imported = importlib.import_module(module)
            if Path(imported.__file__) != path:
                raise ValueError()
            result[name] = imported
        return result

    @staticmethod
    def connect(path: Path, mode: str) -> sqlite3.Connection:
        """Open an already created, fixture-owned database."""
        return sqlite3.connect(
            path.as_uri() + f"?mode={mode}", uri=True, isolation_level=None
        )

    @staticmethod
    def attach(connection: sqlite3.Connection, saved: Path) -> None:
        """Bind the byte-verified snapshot without opening it for writing."""
        connection.execute(
            "ATTACH DATABASE ? AS source_snapshot", (saved.as_uri() + "?mode=ro",)
        )

    @staticmethod
    def digest(path: Path) -> str:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    @staticmethod
    def copy(backup, source: Path, target: Path) -> None:
        with source.open("rb") as original, target.open("x+b") as output:
            backup.copy(original, output)

    @classmethod
    def saved_github_graph(cls, case: str, native) -> str:
        """Construct saved selectors and native routing from the packaged defaults."""
        templates = json.loads(native.NativeInstallationInspection()._graph_templates)
        nodes = []
        for node_id, kind in (
            ("issue", "LaomedoGitHubIssue"),
            ("pr", "LaomedoGitHubPR"),
            ("destination", "LaomedoGitHubPR"),
        ):
            template = deepcopy(templates[kind])
            template["template"]["github_connection"][
                "value"
            ] = "12345678-9abc-4def-8012-3456789abcde"
            template["template"]["repository_url"][
                "value"
            ] = "https://github.com/owner/example"
            nodes.append(
                {
                    "id": node_id,
                    "type": "genericNode",
                    "position": {"x": len(nodes) * 400, "y": 0},
                    "data": {"id": node_id, "type": kind, "node": template},
                }
            )
        issue = nodes[0]["data"]["node"]["template"]
        if case == "github-graph-url":
            issue["repository_url"][
                "value"
            ] = "https://github.com/owner/example\x00fixture"
        if case == "github-graph-config":
            issue["operation"]["value"] = {"unclassified": "fixture"}
        outgoing = {
            "id": "pr",
            "name": "pr",
            "dataType": "LaomedoGitHubPR",
            "output_types": ["JSON"],
        }
        incoming = {
            "id": "destination",
            "fieldName": "pr_context",
            "inputTypes": ["Data", "Message"],
            "type": "other",
        }
        stored = json.dumps(
            {
                "nodes": nodes,
                "viewport": {"x": 0, "y": 0, "zoom": 1},
                "edges": [
                    {
                        "id": "pr-destination",
                        "source": "pr",
                        "target": "destination",
                        "sourceHandle": json.dumps(outgoing),
                        "targetHandle": json.dumps(incoming),
                        "data": {"sourceHandle": outgoing, "targetHandle": incoming},
                    }
                ],
            },
            indent=2,
        )
        if case == "github-graph-raw-nul":
            return stored + "\x00"
        if case == "github-graph-json5":
            return stored.replace("owner/example", r"owner/example\x00", 1)
        return stored

    @classmethod
    def saved_mixed_graph(cls, case: str, native) -> str:
        """Add provider and pinned Skill references to the shipped GitHub fixture."""
        graph = json.loads(cls.saved_github_graph("github-graph", native))
        templates = json.loads(native.NativeInstallationInspection()._graph_templates)
        account = "12345678-9abc-4def-8012-3456789abcde"
        revision = "sha256:" + "a" * 64
        for node_id, kind in (
            ("codex", "LaomedoCodexAgent"),
            ("claude", "LaomedoClaudeAgent"),
            ("opencode", "LaomedoOpenCodeAgent"),
            ("skill", "LaomedoLocalSkill"),
        ):
            component = templates[kind]
            fields = component["template"]
            if node_id == "skill":
                fields["skill_id"]["value"] = "fixture-review"
                fields["revision_id"]["value"] = revision
                binding = {
                    "resources": [
                        {"kind": "skill", "id": "fixture-review", "version": revision}
                    ]
                }
            else:
                fields["provider_connection"].update(
                    value=account,
                    show=True,
                    options=[account],
                    options_metadata=[
                        {
                            "id": account,
                            "display_name": "Fixture account",
                            "laomedo_connection": True,
                        }
                    ],
                )
                fields["model"].update(value="default", options=["default"])
                fields["effort"].update(value="low", options=["low"])
                fields["task"]["value"] = "Summarize the issue."
                binding = {"connection_id": account, "generation": 1}
            if node_id == "codex" and case == "mixed-connection-literal":
                fields["provider_connection"]["value"] = "fixture-opaque"
            if node_id == "claude" and case == "mixed-bridge-override":
                fields["bridge_url"]["value"] = "https://fixture.invalid"
            graph["nodes"].append(
                {
                    "id": node_id,
                    "type": "genericNode",
                    "position": {"x": len(graph["nodes"]) * 400, "y": 260},
                    "data": {
                        "id": node_id,
                        "type": kind,
                        "node": component,
                        "laomedo_authoring_bindings": binding,
                    },
                }
            )
        for source, kind, output, target, port, types in (
            ("issue", "LaomedoGitHubIssue", "task", "codex", "task", ["Message"]),
            (
                "skill",
                "LaomedoLocalSkill",
                "skill",
                "codex",
                "skill_reference",
                ["JSON"],
            ),
            (
                "codex",
                "LaomedoCodexAgent",
                "run",
                "claude",
                "verified_changes",
                ["JSON"],
            ),
        ):
            outgoing = {
                "id": source,
                "dataType": kind,
                "name": output,
                "output_types": types,
            }
            incoming = {
                "id": target,
                "fieldName": port,
                "type": "other",
                "inputTypes": types,
            }
            graph["edges"].append(
                {
                    "id": f"{source}-{target}-{port}",
                    "source": source,
                    "target": target,
                    "sourceHandle": json.dumps(outgoing),
                    "targetHandle": json.dumps(incoming),
                    "data": {"sourceHandle": outgoing, "targetHandle": incoming},
                }
            )
        return json.dumps(graph, indent=2)

    @classmethod
    def seed(cls, case: str, flow_data: str) -> None:
        """Seed exactly the public test records and cold-close before the backup."""
        with closing(cls.connect(cls.ORIGINAL, "rw")) as conn:
            if conn.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise ValueError()
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN")
            conn.execute(
                "INSERT INTO user(id,username,password,store_api_key,is_active,"
                "is_superuser,create_at,updated_at) VALUES (?,?,?,?,1,0,?,?)",
                (cls.USER, "fixture-owner", *cls.CREDENTIALS, cls.STAMP, cls.STAMP),
            )
            conn.execute(
                "INSERT INTO folder(id,name,auth_settings,user_id) VALUES (?,?,'{}',?)",
                (cls.FOLDER, "fixture-folder", cls.USER),
            )
            conn.execute(
                "INSERT INTO flow(id,name,data,user_id,folder_id) VALUES (?,?,?,?,?)",
                (cls.FLOW, "fixture-flow", flow_data, cls.USER, cls.FOLDER),
            )
            if case == "unclassified-profile":
                conn.execute(
                    "UPDATE user SET optins = ? WHERE id = ?",
                    ('{"new_configuration":{}}', cls.USER),
                )
            conn.execute(
                "INSERT INTO message(id,timestamp,sender,sender_name,session_id,text,"
                "flow_id,user_id) VALUES (?,?,?,?,?,?,?,?)",
                (
                    cls.MESSAGE,
                    cls.STAMP,
                    "Machine",
                    "Fixture",
                    "fixture-session",
                    cls.MESSAGE_TEXT,
                    cls.FLOW,
                    cls.USER,
                ),
            )
            conn.execute(
                "INSERT INTO trace(id,name,status,start_time,total_latency_ms,total_tokens,"
                "flow_id) VALUES (?,?, 'OK', ?,42,3,?)",
                (cls.TRACE, "fixture-run", cls.STAMP, cls.FLOW),
            )
            if case == "incoming":
                conn.execute(
                    "INSERT INTO flow_version(id,flow_id,user_id,data,version_number) "
                    "VALUES (?,?,?,?,1)",
                    (cls.VERSION, cls.FLOW, cls.USER, cls.FLOW_DATA),
                )
            if case.startswith("share-"):
                resource = case.removeprefix("share-")
                resource_id = cls.FLOW if resource == "flow" else cls.FOLDER
                conn.execute(
                    "INSERT INTO authz_share(id,resource_type,resource_id,scope,"
                    "permission_level,created_by,created_at) VALUES (?,?,?,'private',"
                    "'read',?,?)",
                    (cls.VERSION, resource, resource_id, cls.USER, cls.STAMP),
                )
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError()
            conn.execute("COMMIT")
        if any(item.present for item in NativeCatalogBootstrap.sidecars(DATABASE_PATH)):
            raise ValueError()

    @staticmethod
    def prepare_operations(path: Path) -> None:
        """Create the stage through the installed production schema owner."""
        os.environ.update(CHILD_ENVIRONMENT)
        from sqlalchemy import create_engine
        from laomedo.integrations.langflow.operational_storage.schema import (
            OperationalSchema,
        )

        with path.open("xb"):
            pass
        engine = create_engine(f"sqlite:///{path}")
        try:
            with engine.begin() as connection:
                OperationalSchema.prepare(connection)
        finally:
            engine.dispose()

    @classmethod
    def verify(cls, operations: Path, identity: Path, flow_data: str) -> None:
        """Check paired outcomes without printing fixture credentials or row contents."""
        with closing(cls.connect(operations, "ro")) as conn:
            if conn.execute(
                "SELECT data,user_id,folder_id FROM flow WHERE id=?", (cls.FLOW,)
            ).fetchone() != (flow_data, cls.USER, cls.FOLDER):
                raise ValueError()
            if conn.execute(
                "SELECT text,flow_id FROM message WHERE id=?", (cls.MESSAGE,)
            ).fetchone() != (cls.MESSAGE_TEXT, cls.FLOW):
                raise ValueError()
            if conn.execute(
                "SELECT total_latency_ms,total_tokens,flow_id FROM trace WHERE id=?",
                (cls.TRACE,),
            ).fetchone() != (42, 3, cls.FLOW):
                raise ValueError()
        with closing(cls.connect(identity, "ro")) as conn:
            if (
                conn.execute(
                    "SELECT password,store_api_key FROM user WHERE id=?", (cls.USER,)
                ).fetchone()
                != cls.CREDENTIALS
            ):
                raise ValueError()
            if conn.execute("SELECT count(*) FROM flow").fetchone() != (0,):
                raise ValueError()


if __name__ == "__main__":
    raise SystemExit(PairedStageFixture.main())
