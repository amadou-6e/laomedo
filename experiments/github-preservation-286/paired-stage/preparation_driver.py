"""Verify the assembled offline preparation API in a disposable native fixture."""

from contextlib import closing
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from catalog.bootstrap import NativeCatalogBootstrap, StdoutGuard
from catalog.paired_stage import PairedStageFixture
from catalog.settings import CHILD_ENVIRONMENT, DATABASE_PATH
from catalog.variants import CatalogVariantDriver


class PreparationFixture:
    """Run the actual coordinator under the cold fixture's exclusive ownership."""

    @classmethod
    def main(cls) -> int:
        guard = StdoutGuard()
        phase = "environment"
        case = "invalid"
        try:
            guard.install()
            if len(sys.argv) != 2 or sys.argv[1] not in {"prepare", "refuse"}:
                raise ValueError()
            case = sys.argv[1]
            phase = "bootstrap"
            expected = CatalogVariantDriver.read_sealed().candidate
            observed = NativeCatalogBootstrap(guard).native_fields()
            if not expected.matches_fields(observed):
                raise ValueError()
            phase = "overlay"
            overlay = PairedStageFixture.overlay(("journal", "models", "preparation"))
            phase = "seed"
            flow = PairedStageFixture.saved_mixed_graph(
                "mixed-graph", overlay["native"]
            )
            PairedStageFixture.seed(
                "mixed-graph" if case == "prepare" else "unclassified-profile", flow
            )
            os.environ.update(CHILD_ENVIRONMENT)
            phase = "prepare"
            outcome = cls.prepare(case, flow, overlay)
        except Exception as error:
            outcome = {
                "outcome": "failed",
                "phase": phase,
                "case": case,
                "error_type": type(error).__name__,
            }
        guard.emit(json.dumps(outcome, sort_keys=True))
        return int(outcome["outcome"] != "passed")

    @classmethod
    def prepare(cls, case: str, flow: str, overlay: dict) -> dict:
        driver = PairedStageFixture
        models = overlay["models"]
        settings = overlay["settings"]
        root = driver.ROOT / "preparation"
        root.mkdir(mode=0o700)
        operation_id = uuid4()
        journal = overlay["journal"].MaintenanceJournal(root)
        importer = overlay["preparation"].DatabasePreparation(journal)
        source_path = Path(DATABASE_PATH)
        initial = driver.digest(source_path)
        if any(item.present for item in NativeCatalogBootstrap.sidecars(DATABASE_PATH)):
            raise ValueError()
        with source_path.open("rb") as source:
            report = importer.prepare(operation_id, source)
        record = journal.read(operation_id)
        operation = root / settings.DIRECTORY_NAME / str(operation_id)
        backup = operation / settings.BACKUP_NAME
        if (
            driver.digest(source_path) != initial
            or driver.digest(backup) != initial
            or not (root / settings.PENDING_NAME).is_file()
        ):
            raise ValueError()
        manifest_path = operation / settings.PREPARATION_MANIFEST_NAME
        if case == "refuse":
            if (
                report.refusal
                is not models.InspectionRefusal.SECRET_CONFIGURATION_UNCLASSIFIED
                or record.phase is not models.MaintenancePhase.BACKED_UP
                or manifest_path.exists()
                or (operation / settings.IDENTITY_STAGE_NAME).exists()
                or (operation / settings.OPERATIONS_STAGE_NAME).exists()
            ):
                raise ValueError()
            return {
                "outcome": "passed",
                "case": case,
                "checkpoint": record.phase.value,
                "original_unchanged": True,
            }
        if (
            report.status != "admitted"
            or record.phase is not models.MaintenancePhase.STAGED
        ):
            raise ValueError()
        manifest = models.PreparedDatabases.model_validate_json(
            manifest_path.read_bytes()
        )
        operations = operation / settings.OPERATIONS_STAGE_NAME
        identity = operation / settings.IDENTITY_STAGE_NAME
        if (
            manifest.operation_id != operation_id
            or manifest.source.sha256 != initial
            or manifest.backup.sha256 != driver.digest(backup)
            or manifest.operations.sha256 != driver.digest(operations)
            or manifest.identity.sha256 != driver.digest(identity)
        ):
            raise ValueError()
        with closing(driver.connect(operations, "ro")) as conn:
            if conn.execute("SELECT count(*) FROM flow").fetchone() != (1,):
                raise ValueError()
        driver.verify(operations, identity, flow)
        return {
            "outcome": "passed",
            "case": case,
            "checkpoint": record.phase.value,
            "original_unchanged": True,
            "paired_artifacts_verified": True,
        }


if __name__ == "__main__":
    raise SystemExit(PreparationFixture.main())
