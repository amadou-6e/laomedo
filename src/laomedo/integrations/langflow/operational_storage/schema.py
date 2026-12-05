"""Operational DDL copied from canonical native models without identity mirrors."""

from collections import Counter

from sqlalchemy import ForeignKeyConstraint, MetaData, inspect, select
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlmodel import SQLModel

from laomedo.integrations.langflow.operational_storage.errors import (
    OperationalDataPresent,
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)


class OperationalSchema:
    """Build and validate one allowlisted operational schema, without moving rows."""

    @classmethod
    def build(cls):
        """Clone current upstream tables; drop only declared cross-store constraints."""
        from langflow.services.database.models.flow.model import Flow
        from langflow.services.database.models.vertex_builds.model import (
            VertexBuildTable,
        )

        source = Flow.metadata
        if not OPERATIONAL_TABLES.issubset(source.tables):
            raise OperationalStorageError()
        metadata = MetaData()
        for name in sorted(OPERATIONAL_TABLES):
            source.tables[name].to_metadata(metadata)
        for table in metadata.tables.values():
            for constraint in tuple(table.constraints):
                if not isinstance(constraint, ForeignKeyConstraint):
                    continue
                targets = {
                    key.target_fullname.rsplit(".", 1)[0] for key in constraint.elements
                }
                if targets <= OPERATIONAL_TABLES:
                    continue
                if not targets <= IDENTITY_TABLES:
                    raise OperationalStorageError()
                table.constraints.remove(constraint)
                for key in constraint.elements:
                    table.foreign_keys.discard(key)
                    key.parent.foreign_keys.discard(key)
        return metadata

    @classmethod
    def detect_existing(cls, connection):
        """Refuse any operational rows in identity storage, without changing them."""
        present = set(inspect(connection).get_table_names())
        for name in sorted(OPERATIONAL_TABLES & present):
            table = SQLModel.metadata.tables.get(name)
            if table is None:
                raise OperationalStorageError()
            if (
                connection.execute(select(1).select_from(table).limit(1)).first()
                is not None
            ):
                raise OperationalDataPresent()

    @staticmethod
    def _matches_table(table, actual, dialect):
        """Allow only reordered exact canonical constraints, never rewritten SQL.

        SQLAlchemy copies constraints from a set, changing their rendered order
        across processes. Columns/header/suffix remain exact. Refuse ambiguous
        future compiler output instead of parsing arbitrary SQLite expressions.
        """
        compiler = CreateTable(table).compile(dialect=dialect)
        expected = str(compiler).strip()
        if actual == expected:
            return True
        block = compiler.create_table_constraints(table)
        separator = ", \n\t"
        fragments = [compiler.process(constraint) for constraint in table.constraints]
        fragments = [fragment for fragment in fragments if fragment]
        if (
            not block
            or expected.count(block) != 1
            or any(separator in fragment for fragment in fragments)
            or Counter(block.split(separator)) != Counter(fragments)
        ):
            return False
        prefix, _, suffix = expected.rpartition(block)
        if (
            not prefix
            or not suffix
            or not actual.startswith(prefix)
            or not actual.endswith(suffix)
        ):
            return False
        middle = actual[len(prefix) : -len(suffix)]
        return Counter(middle.split(separator)) == Counter(fragments)

    @classmethod
    def prepare(cls, connection):
        """Create a fresh schema, or refuse an incompatible existing operations file."""
        metadata = cls.build()
        inspector = inspect(connection)
        present = set(inspector.get_table_names())
        if present:
            if present != OPERATIONAL_TABLES:
                raise OperationalStorageError()
            for table in metadata.tables.values():
                actual = {
                    column["name"] for column in inspector.get_columns(table.name)
                }
                if actual != set(table.columns.keys()):
                    raise OperationalStorageError()
            # This owner creates the complete SQLite schema. Check its actual
            # DDL rather than trusting column names with missing replay/unique
            # constraints, extra triggers or a foreign authentication table.
            expected = {
                ("table", table.name): str(
                    CreateTable(table).compile(dialect=connection.dialect)
                ).strip()
                for table in metadata.tables.values()
            }
            expected.update(
                {
                    ("index", index.name): str(
                        CreateIndex(index).compile(dialect=connection.dialect)
                    ).strip()
                    for table in metadata.tables.values()
                    for index in table.indexes
                }
            )
            actual = {
                (kind, name): sql.strip()
                for kind, name, sql in connection.exec_driver_sql(
                    "SELECT type, name, sql FROM sqlite_schema "
                    "WHERE type IN ('table', 'index', 'view', 'trigger') AND sql IS NOT NULL"
                )
            }
            if actual.keys() != expected.keys() or any(
                (
                    not cls._matches_table(
                        metadata.tables[name], actual[kind, name], connection.dialect
                    )
                    if kind == "table"
                    else actual[kind, name] != sql
                )
                for (kind, name), sql in expected.items()
            ):
                raise OperationalStorageError()
        metadata.create_all(connection)
