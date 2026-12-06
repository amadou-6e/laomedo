"""Native bootstrap child: the only harness module that imports pinned native code.

Runs only as a child of `NativeCatalogBootstrap` inside the fresh hardened
container. Every native import is inside a method and happens only after the
platform, user, directory and exact-environment checks pass.
"""

import asyncio
import importlib.metadata
import os
import sys
from pathlib import Path

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.models import NativeReceipt
from catalog.runtime import RuntimeMappings
from catalog.settings import (
    CAPTURE_DIRECTORY,
    CHILD_ENVIRONMENT,
    CONFIG_DIRECTORY,
    CONTAINER_UID,
    DATABASE_PATH,
    DATABASE_SERVICE_URL,
    EXPECTED_ENTRY_POINTS,
    MAX_CAPTURE_SCAN_BYTES,
    MAX_RECEIPT_BYTES,
    NATIVE_MIGRATION_HEAD,
    RECEIPT_FD,
    SWALLOW_MARKERS,
    WORK_DIRECTORY,
)


class NativeBootstrapChild:
    """Bootstrap one fresh native database, verify it natively, then exit.

    Exit is the cold-handle mechanism: the parent inspects the database only
    after this process has ended. Native best-effort teardown is called but not
    relied on. The receipt carries `ok` or one fixed code; never logs or keys.
    """

    CAPTURE_NAME = "native.log"

    def __init__(self) -> None:
        """Bind the inherited receipt descriptor; no native import."""
        self.receipt_fd = RECEIPT_FD

    @classmethod
    def main(cls) -> int:
        """Run once and write exactly one bounded receipt."""
        child = cls()
        try:
            child.run()
        except CatalogFailure as error:
            child.write_receipt(NativeReceipt(status="failed", code=error.code))
            return 1
        except BaseException:  # noqa: BLE001 - fixed code, no diagnostics exported
            child.write_receipt(
                NativeReceipt(status="failed", code="native_unexpected")
            )
            return 1
        child.write_receipt(NativeReceipt(status="ok", code=None))
        return 0

    def run(self) -> None:
        """Preconditions, logging capture, services, bootstrap, checks, capture scan."""
        self.check_preconditions()
        self.configure_logging()
        self.check_entry_points()
        database = self.database_service()
        asyncio.run(self.bootstrap(database))
        RuntimeMappings.capture()
        self.scan_capture()

    def check_preconditions(self) -> None:
        """Refuse before any native import unless inside the fresh container."""
        if (
            sys.platform != "linux"
            or not hasattr(os, "getuid")
            or os.getuid() != CONTAINER_UID
            or os.getcwd() != WORK_DIRECTORY
            or dict(os.environ) != CHILD_ENVIRONMENT
            or Path(DATABASE_PATH).exists()
            or any(Path(CONFIG_DIRECTORY).iterdir())
        ):
            raise CatalogFailure(CatalogPhase.ENVIRONMENT, "child_preconditions")

    def configure_logging(self) -> None:
        """Route native structlog output into the capture file before any service.

        `lfx.log.logger` configures itself at CRITICAL on import; the explicit
        public `configure` replaces that with DEBUG JSON written to the capture
        (fd 1 is already the capture file), so swallow paths are recorded.
        """
        from lfx.log.logger import configure

        configure(
            log_level="DEBUG",
            log_env="container_json",
            output_file=sys.stdout,
            cache=False,
        )

    def check_entry_points(self) -> None:
        """The installed `lfx.services` entry points equal the reviewed set."""
        names = tuple(
            sorted(
                item.name
                for item in importlib.metadata.entry_points(group="lfx.services")
            )
        )
        if names != EXPECTED_ENTRY_POINTS:
            raise CatalogFailure(CatalogPhase.NATIVE, "entry_points_unexpected")

    def database_service(self):
        """Native getters; exact type, shared identity, URL and config directory."""
        from langflow.services.database.service import DatabaseService
        from langflow.services.deps import get_db_service, get_settings_service
        from lfx.services.deps import get_db_service as get_lfx_db_service

        settings_service = get_settings_service()
        if str(settings_service.settings.config_dir) != CONFIG_DIRECTORY:
            raise CatalogFailure(CatalogPhase.NATIVE, "config_dir_mismatch")
        database = get_db_service()
        if (
            type(database) is not DatabaseService
            or get_lfx_db_service() is not database
        ):
            raise CatalogFailure(CatalogPhase.NATIVE, "database_service_identity")
        if database.database_url != DATABASE_SERVICE_URL:
            raise CatalogFailure(CatalogPhase.NATIVE, "database_url_mismatch")
        return database

    async def bootstrap(self, database) -> None:
        """Native initialization, then native head, alembic check and table checks."""
        import sqlalchemy
        from alembic import command
        from alembic.config import Config
        from langflow.services.database.migration import get_current_alembic_heads
        from langflow.services.database.utils import initialize_database
        from langflow.services.deps import session_scope
        from sqlmodel import SQLModel

        try:
            await initialize_database()
        except Exception:  # noqa: BLE001 - mapped to a fixed code
            raise CatalogFailure(CatalogPhase.NATIVE, "initialize_failed") from None
        async with session_scope() as session:
            heads = tuple(await get_current_alembic_heads(session))
        if heads != (NATIVE_MIGRATION_HEAD,):
            raise CatalogFailure(CatalogPhase.NATIVE, "head_mismatch")
        config = Config()
        config.set_main_option("script_location", str(database.script_location))
        config.set_main_option(
            "sqlalchemy.url", database.database_url.replace("%", "%%")
        )
        try:
            # env.py runs its own asyncio loop, so the check runs in a worker thread
            # exactly as native `run_migrations` does.
            await asyncio.to_thread(command.check, config)
        except Exception:  # noqa: BLE001 - mapped to a fixed code
            raise CatalogFailure(CatalogPhase.NATIVE, "alembic_check_failed") from None
        async with database.engine.connect() as connection:
            present = await connection.run_sync(
                lambda sync: frozenset(sqlalchemy.inspect(sync).get_table_names())
            )
        if not frozenset(SQLModel.metadata.tables) <= present:
            raise CatalogFailure(CatalogPhase.NATIVE, "metadata_tables_missing")
        await database.teardown()

    def scan_capture(self) -> None:
        """Refuse when the bounded capture contains a native swallow-path marker."""
        sys.stdout.flush()
        sys.stderr.flush()
        path = Path(CAPTURE_DIRECTORY) / self.CAPTURE_NAME
        if not path.is_file() or path.is_symlink():
            raise CatalogFailure(CatalogPhase.NATIVE, "capture_missing")
        with path.open("rb") as capture:
            data = capture.read(MAX_CAPTURE_SCAN_BYTES + 1)
        if len(data) > MAX_CAPTURE_SCAN_BYTES:
            raise CatalogFailure(CatalogPhase.NATIVE, "capture_too_large")
        text = data.decode("utf-8", errors="replace")
        if any(marker in text for marker in SWALLOW_MARKERS):
            raise CatalogFailure(CatalogPhase.NATIVE, "swallow_marker_present")

    def write_receipt(self, receipt: NativeReceipt) -> None:
        """Write one bounded JSON receipt to the inherited pipe and close it.

        Partial writes continue; any write error leaves a short receipt that the
        parent refuses as invalid.
        """
        view = memoryview(receipt.model_dump_json().encode("ascii")[:MAX_RECEIPT_BYTES])
        try:
            while view:
                view = view[os.write(self.receipt_fd, view) :]
        except OSError:
            pass
        finally:
            os.close(self.receipt_fd)


if __name__ == "__main__":
    raise SystemExit(NativeBootstrapChild.main())
