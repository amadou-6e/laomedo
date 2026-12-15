"""Compare exact native schema rows, with evidence-bound order allowances."""

import hashlib

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogObject,
    CatalogObjectType,
)

from catalog.settings import REORDERABLE_CONSTRAINT_HASHES


def constraint_prefix(sql: str, terms: int, expected_hash: str) -> str | None:
    """Return the unchanged prefix only for a complete pinned constraint suffix."""
    if not sql.endswith("\n)"):
        return None
    separator = ", \n\t"
    parts = sql[:-2].rsplit(separator, terms)
    if len(parts) != terms + 1:
        return None
    block = separator.join(sorted(parts[1:]))
    actual = hashlib.sha256(block.encode()).hexdigest()
    return parts[0] if actual == expected_hash else None


def schema_objects_match(
    expected: tuple[CatalogObject, ...], observed: tuple[CatalogObject, ...]
) -> bool:
    """Keep row order and all metadata exact and allow only pinned clause reorderings."""
    if len(expected) != len(observed):
        return False
    for left, right in zip(expected, observed, strict=True):
        if left == right:
            continue
        binding = REORDERABLE_CONSTRAINT_HASHES.get(left.name)
        if (
            binding is None
            or left.type is not CatalogObjectType.TABLE
            or left.model_dump(exclude={"sql"}) != right.model_dump(exclude={"sql"})
            or left.sql is None
            or right.sql is None
        ):
            return False
        prefix = constraint_prefix(left.sql, *binding)
        if prefix is None or prefix != constraint_prefix(right.sql, *binding):
            return False
    return True
