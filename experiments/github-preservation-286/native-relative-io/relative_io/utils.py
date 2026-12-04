"""Pure name admission and NTSTATUS normalisation; no IO."""

from relative_io.errors import FixtureNameRefused
from relative_io.settings import FIXTURE_NAMES, MAX_COMPONENT_CHARACTERS


def admit_component(name: str) -> str:
    """Return `name` only if it is one allowlisted single path component."""
    if (
        not isinstance(name, str)
        or name not in FIXTURE_NAMES
        or not 0 < len(name) <= MAX_COMPONENT_CHARACTERS
        or name in (".", "..")
        or name[-1] in ". "
        or any(c in name for c in '\\/:*?"<>|')
        or any(ord(c) < 32 for c in name)
    ):
        raise FixtureNameRefused()
    return name


def nt_status(value: int) -> int:
    """Normalize a signed ctypes NTSTATUS to its unsigned 32-bit value."""
    return value & 0xFFFFFFFF


def nt_success(status: int) -> bool:
    """NT_SUCCESS: severity success or informational (high bit clear)."""
    return not nt_status(status) & 0x80000000


def format_status(status: int) -> str:
    """Stable machine form, e.g. 0xC0000035."""
    return f"0x{nt_status(status):08X}"
