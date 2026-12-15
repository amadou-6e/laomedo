"""Inspect a pending, stopped Windows maintenance operation."""

import argparse
import json
from pathlib import Path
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


def main() -> None:
    """Return one safe result using the selected root and operation."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("check", choices=("status", "check-release"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--operation", required=True)
    args = parser.parse_args()
    inspection = MaintenanceInspection(args.state)
    try:
        operation = UUID(args.operation)
        if args.check == "status":
            output = {"status": "observed", "phase": inspection.status(operation).value}
        else:
            report = inspection.check_release(operation)
            output = {
                "status": "observed",
                "phase": report.phase.value,
                "guards": {
                    slot.value: place.value for slot, place in report.placements.items()
                },
            }
    except (ImportError, OSError, PrivateStateError, SubprocessError, ValueError):
        print(
            json.dumps({"status": "refused", "code": MaintenanceError.code}),
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    print(json.dumps(output, sort_keys=True))


if __name__ == "__main__":
    main()
