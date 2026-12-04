"""Synthetic untrusted reports and journal records built from literal rows."""

from custody.models import (
    JournalPhase,
    JournalRecord,
    ReportedDirectory,
    ReportedLocation,
    ReportedState,
)
from custody.settings import ANCHOR_NAME
from tests.custody_support.observations import (
    OPERATION_ID,
    identity,
    optional_identity,
)
from tests.custody_support.projection_tables import LOCATIONS


def journal(phase: str, **changes) -> JournalRecord:
    """Journal record at a literal phase value."""
    values = dict(version=1, operation_id=OPERATION_ID, phase=JournalPhase(phase))
    values.update(changes)
    return JournalRecord(**values)


def reported_directory(number: int, name: str, **changes) -> ReportedDirectory:
    """Directory reported exactly as recorded; anchor uses number + 1000."""
    values = dict(
        identity=identity(number),
        name=name,
        reparse=False,
        local_fixed_ntfs=True,
        final_path_matches=True,
        delete_sharing_denied=True,
        anchor=identity(number + 1000),
        anchor_parent=identity(number),
        anchor_name=ANCHOR_NAME,
        anchor_exclusive=True,
    )
    values.update(changes)
    return ReportedDirectory(**values)


def reported_location(directory: int, name: str, content) -> ReportedLocation:
    """Admissible report of one literal cell: held object or clean absence."""
    present = content is not None
    return ReportedLocation(
        directory=identity(directory),
        name=name,
        identity=optional_identity(content),
        regular=present,
        reparse=False,
        links=1 if present else 0,
        exclusive_held=present,
    )


def reported_state(row, **changes) -> ReportedState:
    """Report whose L1-L14 contents are one literal table row."""
    values = dict(
        version=1,
        operation_id=OPERATION_ID,
        identity_directory=reported_directory(10, "langflow"),
        operations_directory=reported_directory(20, "operations"),
        maintenance_directory=reported_directory(30, str(OPERATION_ID)),
        locations=tuple(
            reported_location(directory, name, content)
            for (directory, name), content in zip(LOCATIONS, row, strict=True)
        ),
    )
    values.update(changes)
    return ReportedState(**values)


def with_location(state: ReportedState, index: int, **changes) -> ReportedState:
    """Copy of a report with one location's facts replaced, revalidated."""
    locations = list(state.locations)
    locations[index] = ReportedLocation(**{**dict(locations[index]), **changes})
    return ReportedState(**{**dict(state), "locations": tuple(locations)})


def with_directory(state: ReportedState, field: str, **changes) -> ReportedState:
    """Copy of a report with one directory's facts replaced, revalidated."""
    directory = ReportedDirectory(**{**dict(getattr(state, field)), **changes})
    return ReportedState(**{**dict(state), field: directory})
