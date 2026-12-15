"""Verify the bounded native constraint order allowance."""

import unittest

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObject,
    CatalogObjectType,
)

from catalog.schema_comparison import schema_objects_match


class TestSchemaComparison(unittest.TestCase):
    CLAUSES = (
        "CONSTRAINT unique_flow_endpoint_name UNIQUE (user_id, endpoint_name)",
        "CONSTRAINT unique_flow_name UNIQUE (user_id, name)",
        "CONSTRAINT fk_flow_user_id_user FOREIGN KEY(user_id) REFERENCES user (id)",
        "FOREIGN KEY(folder_id) REFERENCES folder (id)",
        "UNIQUE (id)",
    )

    @staticmethod
    def row(clauses, *, table="flow", prefix="id CHAR(32) NOT NULL"):
        sql = ", \n\t".join((f'CREATE TABLE "{table}" (\n\t{prefix}', *clauses))
        return CatalogObject(
            type=CatalogObjectType.TABLE,
            name=table,
            table_name=table,
            sql=sql + "\n)",
        )

    def test_pinned_order_can_differ(self):
        baseline = self.row(self.CLAUSES)
        observed = self.row((self.CLAUSES[2], *self.CLAUSES[:2], *self.CLAUSES[3:]))
        self.assertTrue(schema_objects_match((baseline,), (observed,)))

    def test_changes_beyond_order_fail(self):
        baseline = self.row(self.CLAUSES)
        for observed in (
            self.row((*self.CLAUSES[1:], self.CLAUSES[1])),
            self.row(self.CLAUSES[:-1]),
            self.row((*self.CLAUSES, "CHECK (1)")),
            self.row((*self.CLAUSES[:-1], "UNIQUE (name)")),
            self.row(tuple(reversed(self.CLAUSES)), prefix="id INTEGER NOT NULL"),
        ):
            with self.subTest(sql=observed.sql):
                self.assertFalse(schema_objects_match((baseline,), (observed,)))
        self.assertFalse(
            schema_objects_match(
                (self.row(self.CLAUSES, table="other"),),
                (self.row(tuple(reversed(self.CLAUSES)), table="other"),),
            )
        )
