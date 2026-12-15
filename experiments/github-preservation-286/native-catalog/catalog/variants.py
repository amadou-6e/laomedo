"""Container variant driver: sealed baseline, one controlled mutation, core inspection.

Runs as `python -E -s -c <BOOT_CODE> catalog.variants <variant>` with the sealed
artifact on stdin. Writes one `VariantOutcome` or failure envelope.
"""

import os
import shutil
import sqlite3
import sys

from pydantic import ValidationError

from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.inspection import (
    InstallationInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    InstallationCatalog,
)
from laomedo.integrations.langflow.operational_storage.settings import (
    IDENTITY_TABLES,
    OPERATIONAL_TABLES,
)

from catalog.bootstrap import FileSetCollector, NativeCatalogBootstrap, StdoutGuard
from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import (
    CandidateEnvelope,
    CatalogCandidate,
    SealedCatalog,
    VariantOutcome,
)
from catalog.settings import (
    ALTERED_DDL_SQL,
    COPY_DIRECTORY,
    CORRUPT_PAGE_BYTES,
    CORRUPT_PAGE_EXPECTED,
    CORRUPT_PAGE_OFFSET,
    DATABASE_PATH,
    MAX_STDIN_BYTES,
    NATIVE_MIGRATION_HEAD,
    VARIANT_SQL,
    VARIANTS,
)


class CatalogVariantDriver:
    """Re-bootstrap, require equality with the sealed baseline, mutate a copy, inspect.

    The expected catalog comes only from the sealed artifact, never from this
    run. Classification stays empty: a seeded baseline still reaches inspection
    and reports its actual refusal instead of being waived. Mutations touch only
    the tmpfs copy.
    """

    COPY_NAME = "variant.db"

    def __init__(self, guard: StdoutGuard, variant: str, sealed: SealedCatalog) -> None:
        """Bind the guard, a fixed variant name and the sealed artifact."""
        if variant not in VARIANTS:
            raise CatalogFailure(CatalogPhase.VARIANT, "variant_unknown")
        self.guard = guard
        self.variant = variant
        self.sealed = sealed
        self.copy_path = os.path.join(COPY_DIRECTORY, self.COPY_NAME)

    @classmethod
    def main(cls, argv: list[str]) -> int:
        """Emit one outcome, or one failure envelope."""
        guard = StdoutGuard()
        try:
            guard.install()
            if len(argv) != 1:
                raise CatalogFailure(CatalogPhase.VARIANT, "arguments_invalid")
            document = cls(guard, argv[0], cls.read_sealed()).run()
        except CatalogFailure as error:
            document = CandidateEnvelope.failure(error)
        except Exception:  # noqa: BLE001 - fixed code, no diagnostics exported
            document = CandidateEnvelope.failure(
                CatalogFailure(CatalogPhase.VARIANT, "unexpected")
            )
        guard.emit(document.model_dump_json())
        return 0 if isinstance(document, VariantOutcome) else 1

    @staticmethod
    def read_sealed() -> SealedCatalog:
        """Bounded strict parse of the sealed artifact from stdin."""
        data = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if len(data) > MAX_STDIN_BYTES:
            raise CatalogFailure(CatalogPhase.VARIANT, "sealed_too_large")
        try:
            return SealedCatalog.model_validate_json(data)
        except ValidationError:
            raise CatalogFailure(CatalogPhase.VARIANT, "sealed_invalid") from None

    def run(self) -> VariantOutcome:
        """Baseline equality, mutation, inspection, then the final binding check."""
        bootstrap = NativeCatalogBootstrap(self.guard)
        fields = bootstrap.native_fields()
        expected = self.sealed.candidate
        if not expected.matches_fields(fields):
            raise CatalogFailure(CatalogPhase.VARIANT, "baseline_mismatch")
        observed = expected.model_copy(
            update={
                "objects": fields["objects"],
                "foreign_keys": fields["foreign_keys"],
            }
        )
        self.copy()
        self.convert()
        self.mutate()
        outcome = self.inspect(observed)
        candidate = bootstrap.candidate(fields, FileSetCollector().collect())
        if candidate != observed:
            raise CatalogFailure(CatalogPhase.BINDING, "baseline_binding_mismatch")
        return VariantOutcome(variant=self.variant, outcome=outcome)

    def copy(self) -> None:
        """Copy the cold main file only; the source sidecars were verified cold."""
        if os.listdir(COPY_DIRECTORY):
            raise CatalogFailure(CatalogPhase.VARIANT, "copy_not_fresh")
        shutil.copyfile(DATABASE_PATH, self.copy_path, follow_symlinks=False)

    def convert(self) -> None:
        """Every variant: switch the copy (only) to rollback-journal DELETE mode.

        A later read-only open then needs no WAL or shared-memory file.
        """
        self.execute(("PRAGMA journal_mode=DELETE",), expect=("delete",))

    def mutate(self) -> None:
        """Fixed SQL on the copy, or the single bounded byte write for corrupt_page."""
        if self.variant == "baseline":
            return
        if self.variant == "corrupt_page":
            self.corrupt()
            return
        statements = (
            ALTERED_DDL_SQL
            if self.variant == "altered_ddl"
            else VARIANT_SQL[self.variant]
        )
        self.execute(statements, expect=None)

    def corrupt(self) -> None:
        """Overwrite the page-1 b-tree type byte after checking its expected value."""
        descriptor = os.open(self.copy_path, os.O_RDWR | os.O_NOFOLLOW)
        try:
            current = os.pread(descriptor, len(CORRUPT_PAGE_BYTES), CORRUPT_PAGE_OFFSET)
            if len(current) != 1 or current[0] not in CORRUPT_PAGE_EXPECTED:
                raise CatalogFailure(CatalogPhase.VARIANT, "corrupt_target_unexpected")
            if os.pwrite(descriptor, CORRUPT_PAGE_BYTES, CORRUPT_PAGE_OFFSET) != len(
                CORRUPT_PAGE_BYTES
            ):
                raise CatalogFailure(CatalogPhase.VARIANT, "corrupt_write_short")
        finally:
            os.close(descriptor)

    def execute(self, statements: tuple[str, ...], expect: tuple | None) -> None:
        """Run fixed statements on the copy; no sidecar may remain afterwards."""
        try:
            connection = sqlite3.connect(self.copy_path, isolation_level=None)
            try:
                for statement in statements:
                    row = connection.execute(statement).fetchone()
                    if expect is not None and row != expect:
                        raise CatalogFailure(
                            CatalogPhase.VARIANT, "journal_mode_refused"
                        )
            finally:
                connection.close()
        except sqlite3.Error:
            raise CatalogFailure(CatalogPhase.VARIANT, "mutation_failed") from None
        if any(
            item.present for item in NativeCatalogBootstrap.sidecars(self.copy_path)
        ):
            raise CatalogFailure(CatalogPhase.VARIANT, "copy_sidecar_present")

    def inspect(self, expected: CatalogCandidate) -> str:
        """Inspect the copy against the exact SQL of the verified fresh baseline."""
        try:
            catalog = InstallationCatalog(
                native_revision=NATIVE_MIGRATION_HEAD,
                objects=expected.objects,
                foreign_keys=tuple(dict.fromkeys(expected.foreign_keys)),
                operational_tables=OPERATIONAL_TABLES,
                identity_tables=IDENTITY_TABLES,
                classified_tables=frozenset(),
                autoincrement_tables=frozenset(expected.autoincrement_tables),
            )
        except ValidationError:
            raise CatalogFailure(CatalogPhase.VARIANT, "catalog_invalid") from None
        try:
            connection = sqlite3.connect(
                f"file:{self.copy_path}?mode=ro", uri=True, isolation_level=None
            )
        except sqlite3.Error:
            raise CatalogFailure(CatalogPhase.VARIANT, "copy_open_failed") from None
        try:
            report = InstallationInspection(catalog).inspect(connection)
        except MaintenanceError:
            return "driver_refused"
        finally:
            connection.close()
        return report.status if report.refusal is None else report.refusal.value


if __name__ == "__main__":
    raise SystemExit(CatalogVariantDriver.main(sys.argv[1:]))
