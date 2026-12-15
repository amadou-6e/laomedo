"""Native-compatible session routing with whole-statement and transaction guards."""

from sqlalchemy import Table, event
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import Select
from sqlmodel import Session, SQLModel

from laomedo.integrations.langflow.operational_storage.errors import (
    MixedStorageTransaction,
    OperationalStorageError,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    FLOW_MOVE_GUARD_TABLES,
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)


class RoutedSession(Session):
    """Keep canonical ORM models while refusing cross-store SQL and dual writes."""

    def __init__(self, *, identity_engine, operational_engine, **kwargs):
        from langflow.services.database.models.flow.model import Flow

        if (
            kwargs.pop("bind", None) is not None
            or kwargs.pop("binds", None) is not None
        ):
            raise OperationalStorageError()
        self.identity_engine = identity_engine
        self.operational_engine = operational_engine
        self._write_role = None
        super().__init__(
            bind=identity_engine,
            binds={
                Flow.metadata.tables[name]: operational_engine
                for name in OPERATIONAL_TABLES
            },
            **kwargs,
        )

    @staticmethod
    def role(table):
        """Classify only fixed native tables; arbitrary tables are not identity defaults."""
        if not isinstance(table, Table) or table.metadata is not SQLModel.metadata:
            raise OperationalStorageError()
        if table.name in OPERATIONAL_TABLES:
            return "operational"
        if table.name in IDENTITY_TABLES:
            return "identity"
        raise OperationalStorageError()

    def _record_write(self, roles):
        if (
            len(roles) > 1
            or self._write_role is not None
            and roles - {self._write_role}
        ):
            raise MixedStorageTransaction()
        if roles:
            self._write_role = next(iter(roles))

    def get_bind(self, mapper=None, *, clause=None, bind=None, **kwargs):
        """Inspect every table before selecting an engine, including eager-load joins."""
        tables = {mapper.local_table} if mapper is not None else set()
        if clause is not None:
            elements = list(visitors.iterate(clause))
            # Eager relationship joins appear only in the ORM's final FROMs.
            for statement in tuple(elements):
                if isinstance(statement, Select):
                    for source in statement.get_final_froms():
                        elements.extend(visitors.iterate(source))
            for element in elements:
                if isinstance(element, TextClause):
                    raise OperationalStorageError()
                if isinstance(element, Table):
                    tables.add(element)
            if (
                isinstance(clause, Select)
                and {table.name for table in tables} == FLOW_MOVE_GUARD_TABLES
                and all(
                    t.metadata is SQLModel.metadata and t.key == t.name for t in tables
                )
                and not any(getattr(element, "is_dml", False) for element in elements)
            ):
                if bind is not None and bind is not self.identity_engine:
                    raise OperationalStorageError()
                return self.identity_engine
        roles = {self.role(table) for table in tables}
        if len(roles) > 1:
            raise MixedStorageTransaction()
        if not roles:
            raise OperationalStorageError()
        role = next(iter(roles))
        expected = (
            self.operational_engine if role == "operational" else self.identity_engine
        )
        if bind is not None and bind is not expected:
            raise OperationalStorageError()
        if clause is not None and getattr(clause, "is_dml", False):
            self._record_write(roles)
        return expected

    def flush(self, objects=None):
        """Refuse both simultaneous and separately flushed writes across the stores."""
        pending = (
            list(self.new)
            + list(self.deleted)
            + [value for value in self.dirty if self.is_modified(value)]
        )
        self._record_write({self.role(value.__table__) for value in pending})
        return super().flush(objects)

    @staticmethod
    def end_transaction(session, transaction):
        """Reset only at a root transaction boundary, including context-manager exits."""
        if transaction.parent is None:
            session._write_role = None


event.listen(RoutedSession, "after_transaction_end", RoutedSession.end_transaction)
