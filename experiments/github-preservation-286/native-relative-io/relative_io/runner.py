"""Fixed relative-io-v1 fixture run; executes only when invoked as a module."""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import platform
import sys
import tempfile

from relative_io.errors import NativeStatusError, UnsupportedRuntime
from relative_io.models import Observation, ProtocolReport
from relative_io.native import HeldDirectory, NativeApi
from relative_io.settings import (
    CASES,
    COLLIDE_NAME,
    COLLIDE_PAYLOAD,
    DESTINATION_DIRECTORY,
    ERROR_SHARING_VIOLATION,
    FIXTURE_PREFIX,
    MOVE_NAME,
    MOVE_PAYLOAD,
    MOVED_NAME,
    OCCUPIED_NAME,
    OCCUPIED_PAYLOAD,
    PROTOCOL,
    SOURCE_DIRECTORY,
    STATUS_OBJECT_NAME_COLLISION,
    STATUS_OBJECT_NAME_NOT_FOUND,
    STATUS_SUCCESS,
)
from relative_io.utils import format_status


class RelativeIoProtocol:
    """One fresh owned fixture, the fixed cases in order, a safe report.

    Each case method returns (passed, codes). The first failure stops the run;
    later cases are reported not_reached. Handles close on exit; fixture files
    are retained and nothing is deleted.
    """

    def __init__(self, api: NativeApi) -> None:
        """Retain the bound API; no fixture exists until run()."""
        self.api = api
        self.stack = ExitStack()
        self.path = None

    @classmethod
    def main(cls, argv=None) -> int:
        """Refuse any argument or unsupported runtime before IO; print the report."""
        arguments = sys.argv[1:] if argv is None else list(argv)
        refused = {"protocol": PROTOCOL, "status": "refused"}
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
        return 0 if report.status == "completed" else 1

    def run(self) -> ProtocolReport:
        """Create the fixture directory and record every fixed case."""
        observations, stopped = [], False
        lifecycle_error_type, lifecycle_winerror = None, None
        try:
            self.path = Path(tempfile.mkdtemp(prefix=FIXTURE_PREFIX))
            with self.stack:
                for case in CASES:
                    if stopped:
                        observations.append(Observation(case, "not_reached"))
                        continue
                    try:
                        passed, codes = getattr(self, case)()
                    except NativeStatusError as error:
                        passed, codes = False, {
                            "nt_status": format_status(error.status)
                        }
                    except OSError as error:
                        passed, codes = False, {"winerror": error.winerror}
                    except Exception as error:
                        passed, codes = False, {"error_type": type(error).__name__}
                    outcome = "passed" if passed else "failed"
                    observations.append(Observation(case, outcome, **codes))
                    stopped = not passed
        except Exception as error:
            lifecycle_error_type = type(error).__name__
            lifecycle_winerror = getattr(error, "winerror", None)
        observations.extend(
            Observation(case, "not_reached") for case in CASES[len(observations) :]
        )
        return ProtocolReport(
            protocol=PROTOCOL,
            source_sha256=self.source_digests(),
            python=platform.python_version(),
            windows_build=sys.getwindowsversion().build,
            fixture_name=self.path.name if self.path is not None else None,
            lifecycle_error_type=lifecycle_error_type,
            lifecycle_winerror=lifecycle_winerror,
            observations=tuple(observations),
        )

    @staticmethod
    def source_digests() -> dict:
        """SHA-256 of each package module, for exact-source evidence."""
        package = Path(__file__).resolve().parent
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(package.glob("*.py"))
        }

    def hold(self, handle):
        """Keep a handle open until the run ends."""
        return self.stack.enter_context(handle)

    def fixture_root_admitted(self):
        """Root is a non-reparse NTFS directory."""
        self.root = self.hold(HeldDirectory.open_root(self.api, self.path))
        tag = self.root.attribute_tag()
        ntfs = self.api.filesystem_name(self.root) == "NTFS"
        return tag.is_directory and not tag.is_reparse and ntfs, {}

    def held_directories_distinct_same_volume(self):
        """Relative FILE_CREATE directories are distinct objects on one volume."""
        self.source = self.hold(self.root.create_directory(SOURCE_DIRECTORY))
        self.destination = self.hold(self.root.create_directory(DESTINATION_DIRECTORY))
        handles = (self.root, self.source, self.destination)
        ids = [h.file_id() for h in handles]
        tags = [h.attribute_tag() for h in handles]
        return (
            len(set(ids)) == 3
            and len({i.volume for i in ids}) == 1
            and all(t.is_directory and not t.is_reparse for t in tags)
        ), {}

    def synthetic_files_created(self):
        """Three new synthetic files, written and closed; identities kept."""
        self.created = {}
        for directory, name, payload in (
            (self.source, MOVE_NAME, MOVE_PAYLOAD),
            (self.source, COLLIDE_NAME, COLLIDE_PAYLOAD),
            (self.destination, OCCUPIED_NAME, OCCUPIED_PAYLOAD),
        ):
            with directory.create_file(name) as handle:
                handle.write_all(payload)
                self.created[name] = handle.file_id()
        return len(set(self.created.values())) == 3, {}

    def relative_identity_matches_ordinary(self):
        """Exclusive relative open equals creation and ordinary-path identity."""
        self.moving = self.hold(self.source.open_exclusive(MOVE_NAME))
        relative = self.moving.file_id()
        tag, standard = self.moving.attribute_tag(), self.moving.standard()
        ordinary_path = self.path / SOURCE_DIRECTORY / MOVE_NAME
        with self.api.open_ordinary_attributes(ordinary_path) as ordinary:
            ordinary_id = ordinary.file_id()
        return (
            relative == ordinary_id == self.created[MOVE_NAME]
            and not tag.is_reparse
            and not tag.is_directory
            and standard.links == 1
            and not standard.directory
        ), {}

    def exclusive_handle_refuses_ordinary_read(self):
        """An ordinary data read of the held file is a sharing violation."""
        try:
            with self.api.open_ordinary_reader(
                self.path / SOURCE_DIRECTORY / MOVE_NAME
            ):
                return False, {}
        except NativeStatusError:
            raise
        except OSError as error:
            refused = error.winerror == ERROR_SHARING_VIOLATION
            return refused, {"winerror": error.winerror}

    def relative_move_without_replace(self):
        """Non-replacing rename into the held destination directory."""
        self.moved_id = self.moving.file_id()
        status = self.moving.move_without_replace(self.destination, MOVED_NAME)
        return status == STATUS_SUCCESS, {"nt_status": format_status(status)}

    def moved_identity_retained(self):
        """The held handle still identifies the same object."""
        return self.moving.file_id() == self.moved_id, {}

    def source_absent_destination_present(self):
        """Source name not found; destination name holds the moved object."""
        try:
            with self.source.open_attributes(MOVE_NAME):
                return False, {"nt_status": format_status(STATUS_SUCCESS)}
        except NativeStatusError as error:
            absent = error.status
        if absent != STATUS_OBJECT_NAME_NOT_FOUND:
            return False, {"nt_status": format_status(absent)}
        with self.destination.open_attributes(MOVED_NAME) as moved:
            relative = moved.file_id()
        ordinary_path = self.path / DESTINATION_DIRECTORY / MOVED_NAME
        with self.api.open_ordinary_attributes(ordinary_path) as ordinary:
            ordinary_id = ordinary.file_id()
        present = relative == ordinary_id == self.moved_id
        return present, {"nt_status": format_status(absent)}

    def collision_refused(self):
        """A non-replacing move onto an occupied name is refused."""
        self.colliding = self.hold(self.source.open_exclusive(COLLIDE_NAME))
        try:
            status = self.colliding.move_without_replace(
                self.destination, OCCUPIED_NAME
            )
        except NativeStatusError as error:
            refused = error.status == STATUS_OBJECT_NAME_COLLISION
            return refused, {"nt_status": format_status(error.status)}
        return False, {"nt_status": format_status(status)}

    def collision_left_both_intact(self):
        """Both synthetic files keep identity, location and bytes."""
        expected = self.created[COLLIDE_NAME]
        colliding = (
            self.colliding.file_id() == expected
            and self.colliding.read_all() == COLLIDE_PAYLOAD
        )
        with self.source.open_attributes(COLLIDE_NAME) as located:
            in_source = located.file_id() == expected
        with self.destination.open_reader(OCCUPIED_NAME) as occupant:
            occupied = (
                occupant.file_id() == self.created[OCCUPIED_NAME]
                and occupant.read_all() == OCCUPIED_PAYLOAD
            )
        return colliding and in_source and occupied, {}


if __name__ == "__main__":
    raise SystemExit(RelativeIoProtocol.main())
