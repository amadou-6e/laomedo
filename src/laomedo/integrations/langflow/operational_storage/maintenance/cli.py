"""Prepare or inspect a stopped Windows installation, or abandon its preparation."""

import argparse
import json
from pathlib import Path
import sqlite3
from subprocess import SubprocessError
import sys
from uuid import UUID

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.operator import (
    MaintenanceInspection,
)
from laomedo.integrations.langflow.operational_storage.maintenance.sidecar_models import (
    SidecarSlot,
)


def main() -> None:
    """Return one safe result using the selected root and operation."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "check",
        choices=(
            "inspect-legacy",
            "prepare",
            "abandon",
            "status",
            "check-release",
            "check-rewrite",
            "check-publication",
            "release-startup",
            "recover-release",
            "recover-rewrite",
            "recover-sidecar",
            "record-publication",
        ),
    )
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--operation")
    parser.add_argument("--slot", choices=[slot.value for slot in SidecarSlot])
    args = parser.parse_args()
    if args.check == "inspect-legacy" and args.operation is not None:
        parser.error("inspect-legacy does not take --operation")
    if args.check != "inspect-legacy" and args.operation is None:
        parser.error("--operation is required for the selected command")
    if (args.check == "recover-sidecar") != (args.slot is not None):
        parser.error(
            "--slot is required for recover-sidecar and reserved for that command"
        )
    inspection = MaintenanceInspection(args.state)
    try:
        if args.check in ("inspect-legacy", "prepare"):
            report = (
                inspection.prepare(UUID(args.operation))
                if args.check == "prepare"
                else inspection.inspect_legacy()
            )
            if report.refusal is not None:
                print(
                    json.dumps({"status": "refused", "code": report.refusal.value}),
                    file=sys.stderr,
                )
                raise SystemExit(2)
            output = report.model_dump(mode="json", exclude_none=True)
            if args.check == "prepare":
                output["phase"] = "staged"
        elif args.check == "status":
            phase = inspection.status(UUID(args.operation))
            output = {"status": "observed", "phase": phase.value}
        elif args.check == "abandon":
            phase = inspection.abandon_preparation(UUID(args.operation))
            output = {"status": "abandoned", "phase": phase.value}
        elif args.check == "release-startup":
            phase = inspection.release_startup(UUID(args.operation))
            output = {"status": "released", "phase": phase.value}
        elif args.check == "recover-release":
            phase = inspection.recover_release(UUID(args.operation))
            output = {"status": "recovered", "phase": phase.value}
        elif args.check == "recover-rewrite":
            phase = inspection.recover_rewrite(UUID(args.operation))
            output = {"status": "recovered", "phase": phase.value}
        elif args.check == "recover-sidecar":
            phase = inspection.recover_sidecar(
                UUID(args.operation), SidecarSlot(args.slot)
            )
            output = {"status": "recovered", "phase": phase.value}
        elif args.check == "record-publication":
            phase = inspection.record_publication(UUID(args.operation))
            output = {"status": "recorded", "phase": phase.value}
        elif args.check in ("check-rewrite", "check-publication"):
            observation = (
                inspection.check_rewrite(UUID(args.operation))
                if args.check == "check-rewrite"
                else inspection.check_publication(UUID(args.operation))
            )
            output = {
                "status": "observed",
                "phase": observation.phase.value,
                "identity": observation.identity.value,
                "operations": observation.operations.value,
            }
        else:
            release = inspection.check_release(UUID(args.operation))
            output = {
                "status": "observed",
                "phase": release.phase.value,
                "guards": {
                    slot.value: place.value
                    for slot, place in release.placements.items()
                },
            }
    except (
        ImportError,
        OSError,
        PrivateStateError,
        sqlite3.Error,
        SubprocessError,
        ValueError,
    ):
        print(
            json.dumps({"status": "refused", "code": MaintenanceError.code}),
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    print(json.dumps(output, sort_keys=True))


if __name__ == "__main__":
    main()
