"""Pure fixture builders and inertness guard; no IO."""

from relative_io.models import Observation, ProtocolReport
from relative_io.settings import CASES


def report(outcomes):
    """Report with the fixed cases and the given outcomes."""
    return ProtocolReport(
        protocol="relative-io-v1",
        source_sha256={"runner.py": "0" * 64},
        python="3.12.13",
        windows_build=19045,
        fixture_name="laomedo-286-relative-io-abc",
        observations=tuple(Observation(c, o) for c, o in zip(CASES, outcomes)),
    )


def forbidden(*_args, **_kwargs):
    """Any call is a test failure."""
    raise AssertionError("io_forbidden")
