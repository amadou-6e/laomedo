"""Start the catalog broker from the maintained launcher's bounded stdin record."""

import os
import sys

from pydantic import ValidationError

from laomedo.integrations.langflow.launch.settings import Settings
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    assert_startable,
)


def main() -> None:
    """Admit nonsecret configuration before importing native credential services."""
    try:
        payload = sys.stdin.buffer.read(65537)
        if len(payload) > 65536:
            raise ValueError("launch_record_too_large")
        settings = Settings.model_validate_json(payload)
        if not settings.private_connections:
            raise ValueError("private_mode_required")
        assert_startable(settings.state)
        from laomedo.integrations.langflow.launch.service import AppLauncher

        environment = AppLauncher(settings).private_environment()
        os.environ.clear()
        os.environ.update(environment)
        from laomedo.integrations.langflow.launch.broker import CatalogAppLauncher

        CatalogAppLauncher(settings).run()
    except (ValidationError, ValueError, RuntimeError, OSError):
        print(
            "Cannot start the private application. Check the state, worker image and independent lease service.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
