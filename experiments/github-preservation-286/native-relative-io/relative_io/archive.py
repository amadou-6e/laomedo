"""archive-publish-v1 fixture run (ARCHIVE-PROTOCOL.md); module entry only."""

from contextlib import ExitStack
import json
from pathlib import Path
import platform
import sys
import tempfile

from relative_io.errors import NativeStatusError, UnsupportedRuntime
from relative_io.fixture_steps import (
    attempt,
    create_synthetic,
    locate,
    open_admitted_fixture,
)
from relative_io.models import ArchiveCase, ArchiveReport
from relative_io.native import HeldDirectory, NativeApi
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import (
    ARCHIVE_CASES,
    ARCHIVE_MAIN_NAME,
    ARCHIVE_OCCUPANT_PAYLOAD,
    ARCHIVE_PREFIX,
    ARCHIVE_PROTOCOL,
    ARCHIVE_STAGE_NAME,
    ARCHIVED_MAIN_NAME,
    INTRUDER_PAYLOAD,
    MAIN_PAYLOAD,
    MAINTENANCE_DIRECTORY,
    STAGE_PAYLOAD,
    STORE_DIRECTORY,
    STATUS_OBJECT_NAME_NOT_FOUND,
)
from relative_io.utils import format_status


class ArchiveProtocol:
    """Three cases, each in a fresh root; non-replacing moves only.

    Nothing is deleted, overwritten, replaced, retried or cleaned up. Facts
    are recorded, never a safety verdict.
    """

    def __init__(self, api: NativeApi) -> None:
        """Retain the bound API; no fixture exists until run()."""
        self.api = api

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse arguments or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": ARCHIVE_PROTOCOL, "status": "refused"}
        if arguments:
            print(json.dumps({**refused, "code": "no_arguments_allowed"}))
            return 2
        try:
            api = NativeApi()
        except UnsupportedRuntime as error:
            print(json.dumps({**refused, "code": error.code}))
            return 2
        report = cls(api).run()
        print(report.to_json())
        return 0 if report.status == "collected" else 1

    def run(self) -> ArchiveReport:
        """Run every case in a new root; one case's failure never skips others."""
        return ArchiveReport(
            protocol=ARCHIVE_PROTOCOL,
            source_sha256=RelativeIoProtocol.source_digests(),
            python=platform.python_version(),
            windows_build=sys.getwindowsversion().build,
            cases=tuple(self.run_case(case) for case in ARCHIVE_CASES),
        )

    def run_case(self, case: str) -> ArchiveCase:
        """Fresh admitted root and held directories; facts kept on any failure."""
        facts = dict.fromkeys(ArchiveCase.FACTS[case])
        fixture_name, error_type, winerror = None, None, None
        try:
            path = Path(tempfile.mkdtemp(prefix=ARCHIVE_PREFIX))
            fixture_name = path.name
            with ExitStack() as stack:
                store, maintenance = open_admitted_fixture(
                    stack, self.api, path, (STORE_DIRECTORY, MAINTENANCE_DIRECTORY)
                )
                getattr(self, case)(stack, store, maintenance, facts)
        except NativeStatusError as error:
            error_type = "NativeStatusError:" + format_status(error.status)
        except Exception as error:
            error_type = type(error).__name__
            winerror = getattr(error, "winerror", None)
        return ArchiveCase(case, fixture_name, facts, error_type, winerror)

    @staticmethod
    def originals(store: HeldDirectory, maintenance: HeldDirectory) -> dict:
        """Create M at the main name and Si at the stage name; their identities."""
        return {
            "M": create_synthetic(store, ARCHIVE_MAIN_NAME, MAIN_PAYLOAD),
            "Si": create_synthetic(maintenance, ARCHIVE_STAGE_NAME, STAGE_PAYLOAD),
        }

    @staticmethod
    def bytes_if(
        directory: HeldDirectory, name: str, label: str, want: str, payload, expected
    ):
        """Check identity and bytes through one fresh reader only for the expected label."""
        if label != want:
            return False
        with directory.open_reader(name) as reader:
            return reader.file_id() == expected and reader.read_all() == payload

    def archive_main(self, stack, store, maintenance, facts):
        """Open M exclusively and move it without replacement; held M or None."""
        opened, held = attempt(
            facts, "m_open", lambda: store.open_exclusive(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return None, False
        stack.enter_context(held)
        moved, _ = attempt(
            facts,
            "archive_move",
            lambda: held.move_without_replace(maintenance, ARCHIVED_MAIN_NAME),
        )
        return held, moved

    @staticmethod
    def observe_vacancy(store, facts):
        """Record actual relative-open failure; close an unexpected successful open."""
        opened, handle = attempt(
            facts, "vacancy_open", lambda: store.open_attributes(ARCHIVE_MAIN_NAME)
        )
        if opened:
            handle.close()
        return facts["vacancy_open"] == format_status(STATUS_OBJECT_NAME_NOT_FOUND)

    def publish_stage(self, stack, store, maintenance, facts):
        """Open Si exclusively and move it without replacement; held Si or None."""
        opened, held = attempt(
            facts,
            "stage_open",
            lambda: maintenance.open_exclusive(ARCHIVE_STAGE_NAME),
        )
        if not opened:
            return None
        stack.enter_context(held)
        attempt(
            facts,
            "publish",
            lambda: held.move_without_replace(store, ARCHIVE_MAIN_NAME),
        )
        return held

    def archive_then_publish(self, stack, store, maintenance, facts):
        """Case 1: archive M, observe the vacancy, publish Si, observe all."""
        known = self.originals(store, maintenance)
        held_m, moved = self.archive_main(stack, store, maintenance, facts)
        if not moved:
            return
        if not self.observe_vacancy(store, facts):
            return
        facts["store_main_after_archive"] = locate(store, ARCHIVE_MAIN_NAME, known)
        facts["archive_name_after_archive"] = locate(
            maintenance, ARCHIVED_MAIN_NAME, known
        )
        held_si = self.publish_stage(stack, store, maintenance, facts)
        if held_si is None:
            return
        self.observe_after_publish(store, maintenance, known, facts)
        facts["m_identity_unchanged"] = held_m.file_id() == known["M"]
        facts["m_bytes_unchanged"] = held_m.read_all() == MAIN_PAYLOAD
        facts["si_identity_unchanged"] = held_si.file_id() == known["Si"]
        facts["si_bytes_unchanged"] = held_si.read_all() == STAGE_PAYLOAD

    def publish_collision(self, stack, store, maintenance, facts):
        """Case 2: archive M, create X at the vacant name, attempt publish."""
        known = self.originals(store, maintenance)
        held_m, moved = self.archive_main(stack, store, maintenance, facts)
        if not moved:
            return
        if not self.observe_vacancy(store, facts):
            return
        facts["store_main_after_archive"] = locate(store, ARCHIVE_MAIN_NAME, known)
        created, x_identity = attempt(
            facts,
            "x_create",
            lambda: create_synthetic(store, ARCHIVE_MAIN_NAME, INTRUDER_PAYLOAD),
        )
        if not created:
            return
        known["X"] = x_identity
        held_si = self.publish_stage(stack, store, maintenance, facts)
        if held_si is None:
            return
        self.observe_after_publish(store, maintenance, known, facts)
        facts["m_identity_unchanged"] = held_m.file_id() == known["M"]
        facts["m_bytes_unchanged"] = held_m.read_all() == MAIN_PAYLOAD
        facts["si_identity_unchanged"] = held_si.file_id() == known["Si"]
        facts["si_bytes_unchanged"] = held_si.read_all() == STAGE_PAYLOAD
        facts["x_identity_and_bytes_unchanged"] = self.bytes_if(
            store,
            ARCHIVE_MAIN_NAME,
            facts["store_main_after_publish"],
            "X",
            INTRUDER_PAYLOAD,
            known["X"],
        )

    def archive_collision(self, stack, store, maintenance, facts):
        """Case 3: Y occupies the archive name; attempt archive, never publish."""
        known = self.originals(store, maintenance)
        created, y_identity = attempt(
            facts,
            "y_create",
            lambda: create_synthetic(
                maintenance, ARCHIVED_MAIN_NAME, ARCHIVE_OCCUPANT_PAYLOAD
            ),
        )
        if not created:
            return
        known["Y"] = y_identity
        held_m, _ = self.archive_main(stack, store, maintenance, facts)
        if held_m is None:
            return
        # Stop before publish: Si is never opened for DELETE or moved.
        facts["store_main_after_archive"] = locate(store, ARCHIVE_MAIN_NAME, known)
        facts["archive_name_after_archive"] = locate(
            maintenance, ARCHIVED_MAIN_NAME, known
        )
        facts["stage_name_after_archive"] = locate(
            maintenance, ARCHIVE_STAGE_NAME, known
        )
        facts["m_identity_unchanged"] = held_m.file_id() == known["M"]
        facts["m_bytes_unchanged"] = held_m.read_all() == MAIN_PAYLOAD
        facts["si_identity_and_bytes_unchanged"] = self.bytes_if(
            maintenance,
            ARCHIVE_STAGE_NAME,
            facts["stage_name_after_archive"],
            "Si",
            STAGE_PAYLOAD,
            known["Si"],
        )
        facts["y_identity_and_bytes_unchanged"] = self.bytes_if(
            maintenance,
            ARCHIVED_MAIN_NAME,
            facts["archive_name_after_archive"],
            "Y",
            ARCHIVE_OCCUPANT_PAYLOAD,
            known["Y"],
        )

    @staticmethod
    def observe_after_publish(store, maintenance, known, facts):
        """Labels at the main, stage and archive names after the publish attempt."""
        facts["store_main_after_publish"] = locate(store, ARCHIVE_MAIN_NAME, known)
        facts["stage_name_after_publish"] = locate(
            maintenance, ARCHIVE_STAGE_NAME, known
        )
        facts["archive_name_after_publish"] = locate(
            maintenance, ARCHIVED_MAIN_NAME, known
        )


if __name__ == "__main__":
    raise SystemExit(ArchiveProtocol.main())
