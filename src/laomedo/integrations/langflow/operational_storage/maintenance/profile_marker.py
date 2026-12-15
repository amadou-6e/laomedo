"""Publish a persistent legacy-profile fence without touching database data."""

import os
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from laomedo.host.private_state.errors import PrivateStateError
from laomedo.host.private_state.utils import validate_private_path
from laomedo.integrations.langflow.local_profiles.models import (
    CatalogProfileMarker,
    ProfileRuntimeMarker,
)
from laomedo.integrations.langflow.local_profiles.settings import (
    PROFILE_RUNTIME_MARKER_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.backup import (
    ColdDatabaseBackup,
)
from laomedo.integrations.langflow.operational_storage.maintenance.errors import (
    MaintenanceError,
)
from laomedo.integrations.langflow.operational_storage.maintenance.journal import (
    MaintenanceJournal,
)
from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    MaintenancePhase,
    MaintenanceRecord,
    PreparationOrigin,
    PreparedDatabases,
    ProfileMarkerState,
)
from laomedo.integrations.langflow.operational_storage.maintenance.settings import (
    DIRECTORY_NAME,
    ORIGINAL_PROFILE_MARKER_NAME,
    PREPARATION_MANIFEST_NAME,
    PREPARATION_ORIGIN_NAME,
)
from laomedo.integrations.langflow.operational_storage.maintenance.utils import (
    flush_directory,
    publish_record,
    read_record,
)


class ProfileMarkerTransition:
    """Keep the original profile marker and fence the exact previous launcher."""

    def __init__(self, journal: MaintenanceJournal) -> None:
        self.journal = journal
        self.marker = journal.root / PROFILE_RUNTIME_MARKER_NAME

    def publish(self, operation_id: UUID) -> ProfileMarkerState:
        """Publish the new marker only at STAGED under caller-held offline custody.

        A retained archive means an earlier attempt may have taken effect.
        No automatic replay, rollback, database writes, or startup release occurs.
        """
        try:
            record, directory, origin = self._staged_operation(operation_id)
            if record.phase is not MaintenancePhase.STAGED:
                raise MaintenanceError()
            original = read_record(self.marker)
            replacement = self._replacement(original, operation_id)
            key = self.journal.root / "langflow" / "secret_key"
            validate_private_path(key.parent)
            if (
                not origin.matches_marker_bytes(original)
                or ColdDatabaseBackup.measure_named(self.marker)
                != origin.profile_marker
                or ColdDatabaseBackup.measure_named(key) != origin.signing_key
            ):
                raise MaintenanceError()
            archive = directory / ORIGINAL_PROFILE_MARKER_NAME
            with archive.open("xb") as handle:
                if handle.write(original) != len(original):
                    raise MaintenanceError()
                handle.flush()
                os.fsync(handle.fileno())
            flush_directory(directory)
            if (
                read_record(archive) != original
                or ColdDatabaseBackup.measure_named(self.marker)
                != origin.profile_marker
                or ColdDatabaseBackup.measure_named(key) != origin.signing_key
                or self._staged_operation(operation_id) != (record, directory, origin)
            ):
                raise MaintenanceError()
            publish_record(self.marker, replacement)
            if (
                read_record(self.marker) != replacement.encode()
                or self.journal.read(operation_id) != record
            ):
                raise MaintenanceError()
        except (OSError, PrivateStateError, ValidationError, UnicodeError):
            raise MaintenanceError() from None
        return ProfileMarkerState.CATALOG_MARKER_PUBLISHED

    def observe(self, operation_id: UUID) -> ProfileMarkerState:
        """Read a stopped operation's marker under the same custody assumptions."""
        try:
            record, directory, origin = self._staged_operation(operation_id)
            current = read_record(self.marker)
            archive = directory / ORIGINAL_PROFILE_MARKER_NAME
            try:
                original = read_record(archive)
            except FileNotFoundError:
                if not origin.matches_marker_bytes(current):
                    raise MaintenanceError() from None
                self._replacement(current, operation_id)
                state = ProfileMarkerState.ORIGINAL
            else:
                if not origin.matches_marker_bytes(original):
                    raise MaintenanceError()
                replacement = self._replacement(original, operation_id)
                if current == original:
                    state = ProfileMarkerState.ORIGINAL_ARCHIVED
                elif current == replacement.encode():
                    state = ProfileMarkerState.CATALOG_MARKER_PUBLISHED
                else:
                    raise MaintenanceError()
            if self._staged_operation(operation_id) != (record, directory, origin):
                raise MaintenanceError()
            return state
        except (OSError, ValidationError, UnicodeError):
            raise MaintenanceError() from None

    def require_published(self, operation_id: UUID) -> None:
        """Require the operation's archived origin and its installed projection."""
        if (
            self.observe(operation_id)
            is not ProfileMarkerState.CATALOG_MARKER_PUBLISHED
        ):
            raise MaintenanceError()

    def _staged_operation(
        self, operation_id: UUID
    ) -> tuple[MaintenanceRecord, Path, PreparationOrigin]:
        record = self.journal.read(operation_id)
        if record.phase in (MaintenancePhase.INTENT, MaintenancePhase.BACKED_UP):
            raise MaintenanceError()
        directory = self.journal.root / DIRECTORY_NAME / str(operation_id)
        prepared = PreparedDatabases.model_validate_json(
            read_record(directory / PREPARATION_MANIFEST_NAME)
        )
        origin = PreparationOrigin.model_validate_json(
            read_record(directory / PREPARATION_ORIGIN_NAME)
        )
        if (
            prepared.operation_id != record.operation_id
            or prepared.version != record.version
            or not origin.matches_preparation(prepared)
        ):
            raise MaintenanceError()
        return record, directory, origin

    @staticmethod
    def _replacement(original: bytes, operation_id: UUID) -> str:
        """Accept only a known legacy marker and retain its exact loopback origin."""
        marker = ProfileRuntimeMarker.model_validate_json(
            original.decode("utf-8-sig"), strict=True
        )
        return CatalogProfileMarker.from_previous(
            marker, operation_id
        ).model_dump_json()
