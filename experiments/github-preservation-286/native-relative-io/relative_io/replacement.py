"""replace-target-v1 fixture run (REPLACEMENT-PROTOCOL.md); module entry only."""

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
from relative_io.models import ReplacementCase, ReplacementReport
from relative_io.native import NativeApi
from relative_io.runner import RelativeIoProtocol
from relative_io.settings import (
    DESTINATION_DIRECTORY,
    INTERLEAVED_PAYLOAD,
    MOVE_NAME,
    MOVE_PAYLOAD,
    MOVED_NAME,
    OCCUPIED_NAME,
    OCCUPIED_PAYLOAD,
    REPLACEMENT_CASES,
    REPLACEMENT_PREFIX,
    REPLACEMENT_PROTOCOL,
    SOURCE_DIRECTORY,
)
from relative_io.utils import format_status


class ReplacementProtocol:
    """Three cases, each in its own fresh root; records facts, never verdicts.

    Successful replacing renames may unlink only the fresh synthetic target
    this run created (M in case B, X in case C). Nothing else is deleted and
    no fixture file is cleaned up.
    """

    def __init__(self, api: NativeApi) -> None:
        """Retain the bound API; no fixture exists until run()."""
        self.api = api

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse arguments or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": REPLACEMENT_PROTOCOL, "status": "refused"}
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

    def run(self) -> ReplacementReport:
        """Run every case in a new root; one case's failure never skips others."""
        return ReplacementReport(
            protocol=REPLACEMENT_PROTOCOL,
            source_sha256=RelativeIoProtocol.source_digests(),
            python=platform.python_version(),
            windows_build=sys.getwindowsversion().build,
            cases=tuple(self.run_case(case) for case in REPLACEMENT_CASES),
        )

    def run_case(self, case: str) -> ReplacementCase:
        """Fresh root, held directories, the case body; facts kept on failure."""
        facts = dict.fromkeys(ReplacementCase.FACTS[case])
        fixture_name, error_type, winerror = None, None, None
        try:
            path = Path(tempfile.mkdtemp(prefix=REPLACEMENT_PREFIX))
            fixture_name = path.name
            with ExitStack() as stack:
                source, destination = open_admitted_fixture(
                    stack, self.api, path, (SOURCE_DIRECTORY, DESTINATION_DIRECTORY)
                )
                getattr(self, case)(stack, source, destination, facts)
        except NativeStatusError as error:
            error_type = "NativeStatusError:" + format_status(error.status)
        except Exception as error:
            error_type = type(error).__name__
            winerror = getattr(error, "winerror", None)
        return ReplacementCase(case, fixture_name, facts, error_type, winerror)

    def target_held_denying_delete(self, stack, source, destination, facts):
        """A: holder denies DELETE sharing; independent open and replace attempted."""
        known = {
            "S": create_synthetic(source, MOVE_NAME, MOVE_PAYLOAD),
            "M": create_synthetic(destination, OCCUPIED_NAME, OCCUPIED_PAYLOAD),
        }
        holder = stack.enter_context(
            destination.open_holder(OCCUPIED_NAME, allow_delete=False)
        )
        opened, extra = attempt(
            facts,
            "independent_delete_open",
            lambda: destination.open_delete_only(OCCUPIED_NAME),
        )
        if opened:
            extra.close()
        moving = stack.enter_context(source.open_exclusive(MOVE_NAME))
        attempt(
            facts, "replace", lambda: moving.replace_by_name(destination, OCCUPIED_NAME)
        )
        facts["target_name"] = locate(destination, OCCUPIED_NAME, known)
        facts["source_identity_unchanged"] = moving.file_id() == known["S"]
        facts["source_bytes_unchanged"] = moving.read_all() == MOVE_PAYLOAD
        facts["target_holder_identity_unchanged"] = holder.file_id() == known["M"]
        facts["target_holder_bytes_unchanged"] = holder.read_all() == OCCUPIED_PAYLOAD

    def target_held_sharing_delete(self, stack, source, destination, facts):
        """B: holder allows DELETE sharing; replace attempted, never forced."""
        known = {
            "S": create_synthetic(source, MOVE_NAME, MOVE_PAYLOAD),
            "M": create_synthetic(destination, OCCUPIED_NAME, OCCUPIED_PAYLOAD),
        }
        holder = stack.enter_context(
            destination.open_holder(OCCUPIED_NAME, allow_delete=True)
        )
        moving = stack.enter_context(source.open_exclusive(MOVE_NAME))
        attempt(
            facts, "replace", lambda: moving.replace_by_name(destination, OCCUPIED_NAME)
        )
        facts["target_name"] = locate(destination, OCCUPIED_NAME, known)
        facts["source_identity_unchanged"] = moving.file_id() == known["S"]
        facts["target_holder_identity_unchanged"] = holder.file_id() == known["M"]
        facts["target_holder_bytes_unchanged"] = holder.read_all() == OCCUPIED_PAYLOAD

    def interleaved_target_substitution(self, stack, source, destination, facts):
        """C: M moved away by an independent handle, X takes its name, then replace."""
        known = {
            "S": create_synthetic(source, MOVE_NAME, MOVE_PAYLOAD),
            "M": create_synthetic(destination, OCCUPIED_NAME, OCCUPIED_PAYLOAD),
        }
        holder = stack.enter_context(
            destination.open_holder(OCCUPIED_NAME, allow_delete=True)
        )
        opened, second = attempt(
            facts,
            "independent_delete_open",
            lambda: destination.open_delete_only(OCCUPIED_NAME),
        )
        if not opened:
            return
        with second:
            moved, _ = attempt(
                facts,
                "archive_move",
                lambda: second.move_without_replace(destination, MOVED_NAME),
            )
        if not moved:
            return
        known["X"] = create_synthetic(destination, OCCUPIED_NAME, INTERLEAVED_PAYLOAD)
        moving = stack.enter_context(source.open_exclusive(MOVE_NAME))
        attempt(
            facts, "replace", lambda: moving.replace_by_name(destination, OCCUPIED_NAME)
        )
        facts["target_name"] = locate(destination, OCCUPIED_NAME, known)
        facts["archive_name"] = locate(destination, MOVED_NAME, known)
        if facts["archive_name"] == "M":
            with destination.open_reader(MOVED_NAME) as archived:
                facts["archived_bytes_unchanged"] = (
                    archived.read_all() == OCCUPIED_PAYLOAD
                )
        else:
            facts["archived_bytes_unchanged"] = False
        facts["target_holder_identity_unchanged"] = holder.file_id() == known["M"]
        facts["x_still_named"] = "X" in (facts["target_name"], facts["archive_name"])


if __name__ == "__main__":
    raise SystemExit(ReplacementProtocol.main())
