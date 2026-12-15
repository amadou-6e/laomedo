"""Verify packaged native schema admission with synthetic SQLite rows."""

import sqlite3
import unittest
from unittest.mock import patch

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObjectType,
    InspectionRefusal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.native import (
    NativeInstallationInspection,
)


class NativeInstallationInspectionTests(unittest.TestCase):
    """Test the production resource and policies without user data."""

    def setUp(self):
        self.inspector = NativeInstallationInspection()
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        objects = self.inspector.catalog.objects
        for item in objects:
            if item.type is CatalogObjectType.TABLE and item.name != "sqlite_sequence":
                self.connection.execute(item.sql)
        for item in objects:
            if item.type is not CatalogObjectType.TABLE and item.sql is not None:
                self.connection.execute(item.sql)
        self.connection.execute(
            "INSERT INTO alembic_version VALUES (?)",
            (self.inspector.catalog.native_revision,),
        )
        self.connection.execute(
            "INSERT INTO user(id,username,password,store_api_key,is_active,"
            "is_superuser,create_at,updated_at,optins) "
            "VALUES ('owner','fixture-user','fixture-password','fixture-key',"
            "1,0,'2026-01-01','2026-01-01','{\"github_starred\":false}')"
        )
        self.connection.execute(
            "INSERT INTO apikey(id,api_key,api_key_hash,user_id,total_uses,is_active) "
            "VALUES ('key','fixture-api-value','fixture-api-hash','owner',0,1)"
        )
        self.connection.execute(
            "INSERT INTO variable(id,name,value,type,default_fields,user_id) "
            "VALUES ('var','placeholder','fixture-value','Credential','[]','owner')"
        )
        self.connection.execute(
            "INSERT INTO deployment_provider_account "
            "(id,user_id,name,provider_url,api_key,provider_key) "
            "VALUES ('provider','owner','fixture-provider','https://fixture.invalid',"
            "'fixture-provider-key','watsonx-orchestrate')"
        )
        self.connection.execute(
            "INSERT INTO folder(id,name,auth_settings,user_id) "
            "VALUES ('p','example','{}','owner')"
        )
        self.connection.execute(
            "INSERT INTO flow(id,name,data,folder_id,user_id) "
            "VALUES ('flow','example','{\"nodes\":[],\"edges\":[]}','p','owner')"
        )
        self.connection.execute(
            "INSERT INTO message(id,timestamp,sender,sender_name,session_id,text,flow_id) "
            "VALUES ('message','2026-01-01','User','Fixture','session',?,'flow')",
            ("fixture-message: ordinary history mentions an API token",),
        )

    def test_classifies_known_identity_and_empty_configuration(self):
        reads = []
        self.connection.set_trace_callback(reads.append)
        self.connection.execute("PRAGMA query_only=ON")
        report = self.inspector.inspect(self.connection)
        self.assertEqual(report.status, "admitted")
        counts = {table.name: table.rows for table in report.tables}
        self.assertEqual(
            {
                name: counts[name]
                for name in (
                    "user",
                    "apikey",
                    "variable",
                    "deployment_provider_account",
                    "flow",
                    "message",
                )
            },
            {
                "user": 1,
                "apikey": 1,
                "variable": 1,
                "deployment_provider_account": 1,
                "flow": 1,
                "message": 1,
            },
        )
        self.assertFalse(any("fixture-" in statement for statement in reads))
        self.assertNotIn("fixture-", report.model_dump_json())

    def test_refuses_unclassified_configuration(self):
        cases = (
            ("flow", "data", '{"nodes":[{"type":"unknown"}],"edges":[]}'),
            ("flow", "data", '{"nodes":[],"edges":[],"nodes":[{}]}'),
            ("flow", "data", '{"nodes":[],"edges":[],"provider":{"opaque":1}}'),
            ("flow", "a2a_card_overrides", '{"extensions":[{}]}'),
            ("flow", "fs_path", "unclassified-path"),
            ("user", "optins", '{"github_starred":false,"github_starred":true}'),
            ("user", "optins", '{"unknown":false}'),
            ("variable", "default_fields", b'["field"]'),
            ("variable", "type", "unclassified"),
            ("message", "session_metadata", '{"unclassified":{}}'),
        )
        for table, field, value in cases:
            with self.subTest(table=table, field=field):
                self.connection.execute("SAVEPOINT candidate")
                try:
                    self.connection.execute(f"UPDATE {table} SET {field} = ?", (value,))
                    report = self.inspector.inspect(self.connection)
                    self.assertEqual(
                        report.refusal,
                        InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED,
                    )
                finally:
                    self.connection.execute("ROLLBACK TO candidate")
                    self.connection.execute("RELEASE candidate")

    def test_refuses_modified_packaged_catalog(self):
        with patch(
            "laomedo.integrations.langflow.operational_storage.maintenance.native.NATIVE_CATALOG_SHA256",
            "0" * 64,
        ):
            with self.assertRaises(MaintenanceError):
                NativeInstallationInspection()

    def test_refuses_populated_table_outside_both_stores(self):
        self.connection.execute(
            "INSERT INTO file(id,user_id,name,path,size,created_at,updated_at) "
            "VALUES ('file','owner','fixture-file','fixture-path',0,'2026-01-01','2026-01-01')"
        )
        self.assertEqual(
            self.inspector.inspect(self.connection).refusal,
            InspectionRefusal.UNSUPPORTED_POPULATED_TABLE,
        )
