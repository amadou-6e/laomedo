"""Compare exact native schema rows, with two evidence-bound order allowances."""

import hashlib

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObject,
    CatalogObjectType,
)

from catalog.settings import REORDERABLE_CONSTRAINT_HASHES


def constraint_prefix(sql: str, expected_hashes: frozenset[str]) -> str | None:
    """Return the unchanged prefix only for a complete pinned constraint suffix."""
    if not sql.endswith("\n)"):
        return None
    separator = ", \n\t"
    parts = sql[:-2].rsplit(separator, len(expected_hashes))
    if len(parts) != len(expected_hashes) + 1:
        return None
    actual = frozenset(hashlib.sha256(part.encode()).hexdigest() for part in parts[1:])
    return parts[0] if actual == expected_hashes else None


def schema_objects_match(
    expected: tuple[CatalogObject, ...], observed: tuple[CatalogObject, ...]
) -> bool:
    """Keep row order and all metadata exact and allow only pinned clause reorderings."""
    if len(expected) != len(observed):
        return False
    for left, right in zip(expected, observed, strict=True):
        if left == right:
            continue
        hashes = REORDERABLE_CONSTRAINT_HASHES.get(left.name)
        if (
            hashes is None
            or left.type is not CatalogObjectType.TABLE
            or left.model_dump(exclude={"sql"}) != right.model_dump(exclude={"sql"})
            or left.sql is None
            or right.sql is None
        ):
            return False
        prefix = constraint_prefix(left.sql, hashes)
        if prefix is None or prefix != constraint_prefix(right.sql, hashes):
            return False
    return True
