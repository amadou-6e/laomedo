"""inplace-copy-v1 fixture run (INPLACE-PROTOCOL.md); module entry only."""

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
from relative_io.models import InplaceCase, InplaceReport
from relative_io.native import NativeApi
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import (
    ARCHIVE_MAIN_NAME,
    ARCHIVE_STAGE_NAME,
    GROW_MAIN_PAYLOAD,
    GROW_STAGE_PAYLOAD,
    INPLACE_CASES,
    INPLACE_PREFIX,
    INPLACE_PROTOCOL,
    MAINTENANCE_DIRECTORY,
    SHRINK_MAIN_PAYLOAD,
    SHRINK_STAGE_PAYLOAD,
    STORE_DIRECTORY,
    WAL_GUARD_NAME,
)
from relative_io.utils import format_status


class InplaceProtocol:
    """Six cases, each in a fresh root; M is rewritten only through its own handle.

    Nothing is deleted, renamed, replaced, retried or cleaned up. Facts are
    recorded, never a safety verdict.
    """

    def __init__(self, api: NativeApi) -> None:
        """Retain the bound API; no fixture exists until run()."""
        self.api = api

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse arguments or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": INPLACE_PROTOCOL, "status": "refused"}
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

    def run(self) -> InplaceReport:
        """Run every case in a new root; one case's failure never skips others."""
        return InplaceReport(
            protocol=INPLACE_PROTOCOL,
            source_sha256=RelativeIoProtocol.source_digests(),
            python=platform.python_version(),
            windows_build=sys.getwindowsversion().build,
            cases=tuple(self.run_case(case) for case in INPLACE_CASES),
        )

    def run_case(self, case: str) -> InplaceCase:
        """Fresh admitted root and held directories; facts kept on any failure."""
        facts = dict.fromkeys(InplaceCase.FACTS[case])
        fixture_name, error_type, winerror = None, None, None
        try:
            path = Path(tempfile.mkdtemp(prefix=INPLACE_PREFIX))
            fixture_name = path.name
            with ExitStack() as stack:
                store, maintenance = open_admitted_fixture(
                    stack, self.api, path, (STORE_DIRECTORY, MAINTENANCE_DIRECTORY)
                )
                getattr(self, case)(
                    stack, path / STORE_DIRECTORY, store, maintenance, facts
                )
        except NativeStatusError as error:
            error_type = "NativeStatusError:" + format_status(error.status)
        except Exception as error:
            error_type = type(error).__name__
            winerror = getattr(error, "winerror", None)
        return InplaceCase(case, fixture_name, facts, error_type, winerror)

    @staticmethod
    def control(facts: dict, key: str, call) -> None:
        """Record a control open's code; close an unexpected success without writing."""
        opened, handle = attempt(facts, key, call)
        if opened:
            handle.close()

    @staticmethod
    def fresh_end_of_file(directory, name: str) -> int:
        """End-of-file through a separate attributes-only relative open."""
        with directory.open_attributes(name) as handle:
            return handle.standard().end_of_file

    def copy(self, stack, store, maintenance, facts, main_payload, stage_payload):
        """Write Si's bytes into M through M's exclusive handle; observe both."""
        known = {
            "M": create_synthetic(store, ARCHIVE_MAIN_NAME, main_payload),
            "Si": create_synthetic(maintenance, ARCHIVE_STAGE_NAME, stage_payload),
        }
        opened, held_m = attempt(
            facts, "m_open", lambda: store.open_read_write_exclusive(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return
        stack.enter_context(held_m)
        opened, held_si = attempt(
            facts, "stage_open", lambda: maintenance.open_exclusive(ARCHIVE_STAGE_NAME)
        )
        if not opened:
            return
        stack.enter_context(held_si)
        stage = held_si.read_all()
        facts["stage_read_matches"] = stage == stage_payload
        if not facts["stage_read_matches"]:
            return
        for key, call in (
            ("m_rewind", held_m.rewind),
            ("m_write", lambda: held_m.write_all(stage)),
            ("m_set_length", lambda: held_m.set_length(len(stage))),
            ("m_flush", held_m.flush),
            ("m_reread_rewind", held_m.rewind),
        ):
            if not attempt(facts, key, call)[0]:
                return
        readback = held_m.read_all()
        facts["m_bytes_equal_stage"] = readback == stage
        facts["m_readback_length"] = len(readback)
        facts["m_held_end_of_file"] = held_m.standard().end_of_file
        facts["m_fresh_end_of_file"] = self.fresh_end_of_file(store, ARCHIVE_MAIN_NAME)
        facts["m_identity_unchanged"] = held_m.file_id() == known["M"]
        facts["main_name_label"] = locate(store, ARCHIVE_MAIN_NAME, known)
        if not attempt(facts, "si_rewind", held_si.rewind)[0]:
            return
        facts["si_identity_unchanged"] = held_si.file_id() == known["Si"]
        facts["si_bytes_unchanged"] = held_si.read_all() == stage_payload

    def shrink(self, stack, store_path, store, maintenance, facts):
        """Case 1: 96-byte M becomes the 64-byte stage."""
        self.copy(
            stack, store, maintenance, facts, SHRINK_MAIN_PAYLOAD, SHRINK_STAGE_PAYLOAD
        )

    def grow(self, stack, store_path, store, maintenance, facts):
        """Case 2: 64-byte M becomes the 128-byte stage."""
        self.copy(
            stack, store, maintenance, facts, GROW_MAIN_PAYLOAD, GROW_STAGE_PAYLOAD
        )

    def competing_opens(self, stack, store_path, store, maintenance, facts):
        """Case 3: hold M exclusively; record each competing open's actual code."""
        known = {"M": create_synthetic(store, ARCHIVE_MAIN_NAME, SHRINK_MAIN_PAYLOAD)}
        opened, held_m = attempt(
            facts, "m_open", lambda: store.open_read_write_exclusive(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return
        stack.enter_context(held_m)
        main_path = store_path / ARCHIVE_MAIN_NAME
        self.control(
            facts,
            "ordinary_read_open",
            lambda: self.api.open_ordinary_reader(main_path),
        )
        self.control(
            facts,
            "ordinary_write_open",
            lambda: self.api.open_ordinary_writer(main_path),
        )
        self.control(
            facts,
            "relative_delete_open",
            lambda: store.open_delete_only(ARCHIVE_MAIN_NAME),
        )
        opened, attributes = attempt(
            facts, "attributes_open", lambda: store.open_attributes(ARCHIVE_MAIN_NAME)
        )
        if opened:
            with attributes:
                facts["attributes_identity_matches"] = (
                    attributes.file_id() == known["M"]
                )
        if not attempt(facts, "m_rewind", held_m.rewind)[0]:
            return
        facts["m_identity_unchanged"] = held_m.file_id() == known["M"]
        facts["m_bytes_unchanged"] = held_m.read_all() == SHRINK_MAIN_PAYLOAD
        facts["main_name_label"] = locate(store, ARCHIVE_MAIN_NAME, known)

    def existing_reader(self, stack, store_path, store, maintenance, facts):
        """Case 4: an earlier shared reader; the exclusive open is only attempted."""
        known = {"M": create_synthetic(store, ARCHIVE_MAIN_NAME, SHRINK_MAIN_PAYLOAD)}
        opened, reader = attempt(
            facts, "reader_open", lambda: store.open_reader(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return
        stack.enter_context(reader)
        self.control(
            facts,
            "exclusive_open",
            lambda: store.open_read_write_exclusive(ARCHIVE_MAIN_NAME),
        )
        facts["m_identity_unchanged"] = reader.file_id() == known["M"]
        facts["m_bytes_unchanged"] = reader.read_all() == SHRINK_MAIN_PAYLOAD
        facts["main_name_label"] = locate(store, ARCHIVE_MAIN_NAME, known)

    def existing_writer(self, stack, store_path, store, maintenance, facts):
        """Case 5: an earlier ordinary writer, never written; fresh-reader readback."""
        known = {"M": create_synthetic(store, ARCHIVE_MAIN_NAME, SHRINK_MAIN_PAYLOAD)}
        opened, writer = attempt(
            facts,
            "writer_open",
            lambda: self.api.open_ordinary_writer(store_path / ARCHIVE_MAIN_NAME),
        )
        if not opened:
            return
        stack.enter_context(writer)
        self.control(
            facts,
            "exclusive_open",
            lambda: store.open_read_write_exclusive(ARCHIVE_MAIN_NAME),
        )
        opened, reader = attempt(
            facts, "fresh_reader_open", lambda: store.open_reader(ARCHIVE_MAIN_NAME)
        )
        if not opened:
            return
        with reader:
            facts["m_identity_unchanged"] = reader.file_id() == known["M"]
            facts["m_bytes_unchanged"] = reader.read_all() == SHRINK_MAIN_PAYLOAD
        facts["main_name_label"] = locate(store, ARCHIVE_MAIN_NAME, known)

    def reserved_sidecar(self, stack, store_path, store, maintenance, facts):
        """Case 6: a held empty guard reserves its name; released, it is not removed."""
        opened, guard = attempt(
            facts, "guard_create", lambda: store.create_file(WAL_GUARD_NAME)
        )
        if not opened:
            return
        stack.enter_context(guard)
        known = {"G": guard.file_id()}
        self.control(facts, "second_create", lambda: store.create_file(WAL_GUARD_NAME))
        self.control(
            facts,
            "ordinary_write_open",
            lambda: self.api.open_ordinary_writer(store_path / WAL_GUARD_NAME),
        )
        self.control(
            facts,
            "relative_delete_open",
            lambda: store.open_delete_only(WAL_GUARD_NAME),
        )
        facts["guard_identity_unchanged"] = guard.file_id() == known["G"]
        facts["guard_held_end_of_file"] = guard.standard().end_of_file
        facts["guard_fresh_end_of_file"] = self.fresh_end_of_file(store, WAL_GUARD_NAME)
        facts["guard_name_label"] = locate(store, WAL_GUARD_NAME, known)
        if not attempt(facts, "guard_close", guard.close)[0]:
            return
        # Contrast only: opened for DELETE after release, closed without acting.
        opened, released = attempt(
            facts,
            "released_delete_open",
            lambda: store.open_delete_only(WAL_GUARD_NAME),
        )
        if not opened:
            return
        with released:
            facts["released_identity_matches"] = released.file_id() == known["G"]
        facts["released_name_label"] = locate(store, WAL_GUARD_NAME, known)


if __name__ == "__main__":
    raise SystemExit(InplaceProtocol.main())
