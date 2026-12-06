"""Host-side judgement of the child's output frame, pip report and schemes.

Classes only. Bytes in, typed data out; nothing is written or executed. The
install tar is parsed only by `catalog.manifest.BuildTransfer`; the frame is
a fixed wrapper around it, not a second archive parser.
"""

import json

from catalog.errors import CatalogFailure
from catalog.manifest import BuildTransfer, WheelArchive
from catalog.settings import SCHEME_KEYS
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from native_install.errors import InstallFailure
from native_install.models import ChildReceipt, ClosureWheel
from native_install.settings import (
    FRAME_LENGTH_BYTES,
    FRAME_MAGIC,
    FRAME_SECTIONS,
    HEADERS_PREFIX,
    INSTALL_TAR_BYTES_MAX,
    OUTPUT_BYTES_MAX,
    PIP_VERSION,
    SCRIPTS_DIR,
    SECTION_BYTES_MAX,
    SITE_PACKAGES,
    WHEELS_URL_PREFIX,
)


class InstallFrame:
    """Magic, three length-prefixed control sections, then the install tar to EOF."""

    def __init__(self, data: bytes) -> None:
        """Split the frame; any deviation is `output_invalid`. The tar is not parsed yet."""
        if len(data) > OUTPUT_BYTES_MAX or not data.startswith(FRAME_MAGIC):
            raise InstallFailure("output_invalid")
        offset = len(FRAME_MAGIC)
        self.sections: dict[str, bytes] = {}
        for name in FRAME_SECTIONS:
            header = data[offset : offset + FRAME_LENGTH_BYTES]
            if len(header) != FRAME_LENGTH_BYTES:
                raise InstallFailure("output_invalid")
            size = int.from_bytes(header, "big")
            offset += FRAME_LENGTH_BYTES
            if size > SECTION_BYTES_MAX or offset + size > len(data):
                raise InstallFailure("output_invalid")
            self.sections[name] = data[offset : offset + size]
            offset += size
        self.tail = data[offset:]
        if len(self.tail) > INSTALL_TAR_BYTES_MAX:
            raise InstallFailure("output_too_large")

    @staticmethod
    def unique_pairs(pairs: list) -> dict:
        """JSON hook refusing duplicate keys."""
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def json(self, name: str, reason: str) -> object:
        """One control section as strict JSON."""
        try:
            return json.loads(
                self.sections[name].decode("utf-8"), object_pairs_hook=self.unique_pairs
            )
        except (UnicodeError, ValueError, RecursionError):
            raise InstallFailure(reason) from None

    def receipt(self) -> ChildReceipt:
        """The strict child receipt."""
        self.json("receipt.json", "output_invalid")
        try:
            return ChildReceipt.model_validate_json(self.sections["receipt.json"])
        except (ValidationError, ValueError):
            raise InstallFailure("output_invalid") from None

    def logs(self) -> dict[str, str]:
        """Log tails as `{step: base64}`; only names and strings, bounded by section."""
        logs = self.json("logs.json", "output_invalid")
        if type(logs) is not dict or not all(
            type(key) is str and key.isidentifier() and type(value) is str
            for key, value in logs.items()
        ):
            raise InstallFailure("output_invalid")
        return logs

    def install(self) -> BuildTransfer:
        """The install tar through the existing BuildTransfer (`install` grammar)."""
        try:
            transfer = BuildTransfer(self.tail, "install")
        except CatalogFailure:
            raise InstallFailure("output_invalid") from None
        if transfer.report is None:
            raise InstallFailure("output_invalid")
        for path in transfer.files:
            parts = path.split("/")
            if (
                parts[-1] == "direct_url.json"
                or path.endswith(".pyc")
                or "__pycache__" in parts
            ):
                raise InstallFailure("output_invalid")
        return transfer


class ReportCheck:
    """pip's `--report` must select exactly the verified closure from /in/wheels."""

    def __init__(self, wheels: tuple[ClosureWheel, ...]) -> None:
        """Bind the verified closure; no parsing yet."""
        self.wheels = {wheel.filename: wheel for wheel in wheels}

    def verify(self, raw: bytes) -> None:
        """Exact version/pip, one item per wheel with URL, hash, name and version."""
        try:
            report = json.loads(
                raw.decode("utf-8"), object_pairs_hook=InstallFrame.unique_pairs
            )
            if report["version"] != "1" or report["pip_version"] != PIP_VERSION:
                raise ValueError("report")
            items = report["install"]
            if type(items) is not list or len(items) != len(self.wheels):
                raise ValueError("count")
            seen = set()
            for item in items:
                url = item["download_info"]["url"]
                if type(url) is not str or not url.startswith(WHEELS_URL_PREFIX):
                    raise ValueError("url")
                filename = url[len(WHEELS_URL_PREFIX) :]
                wheel = self.wheels.get(filename)
                metadata = item["metadata"]
                if (
                    wheel is None
                    or filename in seen
                    or item["download_info"]["archive_info"]["hashes"]["sha256"]
                    != wheel.sha256
                    or item["is_direct"] is not False
                    or item["requested"] is not True
                    or canonicalize_name(metadata["name"]) != wheel.name
                    or Version(metadata["version"]) != Version(wheel.version)
                ):
                    raise ValueError("item")
                seen.add(filename)
        except (
            UnicodeError,
            ValueError,
            RecursionError,
            KeyError,
            TypeError,
            InvalidVersion,
        ):
            raise InstallFailure("report_invalid") from None


class SchemeCheck:
    """pip's own per-dist schemes, prefix-relative, re-keyed by wheel filename."""

    def __init__(self, wheels: tuple[ClosureWheel, ...]) -> None:
        """Bind the verified closure; no parsing yet."""
        self.wheels = wheels

    def verify(self, schemes: object) -> dict[str, dict[str, str]]:
        """Exactly one expected scheme per closure name; returns `{filename: scheme}`."""
        if type(schemes) is not dict or set(schemes) != {
            wheel.name for wheel in self.wheels
        }:
            raise InstallFailure("scheme_invalid")
        result = {}
        for wheel in self.wheels:
            scheme = schemes[wheel.name]
            if (
                type(scheme) is not dict
                or set(scheme) != SCHEME_KEYS
                or scheme["purelib"] != SITE_PACKAGES
                or scheme["platlib"] != SITE_PACKAGES
                or scheme["scripts"] != SCRIPTS_DIR
                or scheme["data"] != ""
                or type(scheme["headers"]) is not str
                or not scheme["headers"].startswith(HEADERS_PREFIX)
                or not WheelArchive.safe(scheme["headers"])
            ):
                raise InstallFailure("scheme_invalid")
            result[wheel.filename] = dict(scheme)
        return result
