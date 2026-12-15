"""Strict harness records; schema rows reuse the reviewed production core models."""

from collections import Counter
from unicodedata import category
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from laomedo.integrations.langflow.operational_storage.maintenance.models import (
    CatalogForeignKey,
    CatalogObject,
    TableCount,
)

from catalog.errors import CatalogFailure, CatalogPhase
from catalog.schema_comparison import schema_objects_match
from catalog.settings import (
    BASE_ENGINE_PATHS,
    BASE_ENGINE_PROFILE,
    BASE_PATH_ASCII_CHARACTERS,
    MAX_BASE_LINK_TARGET_BYTES,
    MAX_BASE_PATH_BYTES,
    NATIVE_FAILURE_CODES,
    NATIVE_MIGRATION_HEAD,
    NATIVE_SOURCE_REVISION,
    SIDECAR_SUFFIXES,
    VARIANTS,
)

STRICT = ConfigDict(frozen=True, strict=True, extra="forbid", hide_input_in_errors=True)
Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
SetName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.+=-]{1,200}$")]
TableName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
VersionText = Annotated[str, StringConstraints(pattern=r"^[0-9][0-9A-Za-z.+-]{0,63}$")]
PathText = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
WheelFilename = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9_.+!-]{1,250}\.whl$")
]
LinkTarget = Annotated[str, StringConstraints(pattern=r"^[^\x00]{1,4096}$")]
Origin = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.+!=-]{1,255}$")]
SAFE_PATH_CHARACTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.+-/@~=, []!&()"
)


class FileDigest(BaseModel):
    """One installed file by package-relative path and content digest."""

    model_config = STRICT

    path: PathText = Field(description="POSIX path relative to its set root.")
    sha256: Sha256 = Field(description="Lowercase SHA-256 of the file bytes.")

    @model_validator(mode="after")
    def check_path(self) -> "FileDigest":
        """Refuse absolute, traversal, empty-segment and unusual paths."""
        if not self.canonical(self.path):
            raise ValueError("catalog_path_invalid")
        return self

    @staticmethod
    def canonical(path: str) -> bool:
        """Relative POSIX path with safe characters and no empty/dot segments."""
        return (
            not path.startswith("/")
            and all(
                part not in ("", ".", "..") and part == part.strip(" ")
                for part in path.split("/")
            )
            and set(path) <= SAFE_PATH_CHARACTERS
        )


class FileSet(BaseModel):
    """Every file of one installed distribution, the unowned set or the harness."""

    model_config = STRICT

    name: SetName = Field(
        description="Distribution `name==version`, `unowned` or `harness`."
    )
    files: tuple[FileDigest, ...] = Field(
        description="All files, sorted by path, each path exactly once."
    )

    @model_validator(mode="after")
    def check_order(self) -> "FileSet":
        """Require sorted unique paths so equality is exact."""
        paths = [item.path for item in self.files]
        if paths != sorted(set(paths)):
            raise ValueError("catalog_file_set_invalid")
        return self


class BuildManifest(BaseModel):
    """Trusted expected installed file sets, prepared independently of any run.

    Built from clean tracked exports, verified hash-pinned wheels and an explicit
    mapping of generated native files. Never learned from a container under
    inspection. Reproducibility evidence, not authentication.
    """

    model_config = STRICT

    version: Literal[1] = Field(description="Manifest format version.")
    native_revision: Literal["fec71dca901949c09ed4d63315804337cd2eb13d"] = Field(
        description="Pinned native Git revision of the exported sources."
    )
    python_version: VersionText = Field(description="Exact interpreter version.")
    sqlite_version: VersionText = Field(description="Exact sqlite3 library version.")
    file_sets: tuple[FileSet, ...] = Field(
        min_length=1, description="Expected sets, sorted by unique name."
    )
    entry_points: tuple[str, ...] = Field(
        description="Expected `lfx.services` entry-point names (reviewed: empty)."
    )
    runtime_files: tuple[FileDigest, ...] = Field(
        min_length=1,
        description="Independent root-relative regular base/install file hashes admitted for mapping.",
    )

    @model_validator(mode="after")
    def check_sets(self) -> "BuildManifest":
        """Require sorted unique set names and the reviewed source revision."""
        names = [item.name for item in self.file_sets]
        runtime = [item.path for item in self.runtime_files]
        if (
            names != sorted(set(names))
            or runtime != sorted(set(runtime))
            or self.native_revision != NATIVE_SOURCE_REVISION
        ):
            raise ValueError("catalog_manifest_invalid")
        return self

    def verify(self, candidate: "CatalogCandidate") -> None:
        """Refuse any missing, extra, unmapped or mismatched binding."""
        if (
            candidate.python_version != self.python_version
            or candidate.sqlite_version != self.sqlite_version
            or candidate.entry_points != self.entry_points
        ):
            raise CatalogFailure(CatalogPhase.BINDING, "runtime_mismatch")
        expected = {item.name: item.files for item in self.file_sets}
        actual = {item.name: item.files for item in candidate.file_sets}
        runtime = {item.path: item.sha256 for item in self.runtime_files}
        if any(
            runtime.get(item.path) != item.sha256 for item in candidate.runtime_files
        ):
            raise CatalogFailure(CatalogPhase.BINDING, "runtime_mapping_unproven")
        if expected.keys() != actual.keys():
            raise CatalogFailure(CatalogPhase.BINDING, "file_set_names_mismatch")
        for name, files in expected.items():
            if files != actual[name]:
                raise CatalogFailure(CatalogPhase.BINDING, "file_set_content_mismatch")


class SidecarObservation(BaseModel):
    """Presence and size of one SQLite sidecar name beside the main file."""

    model_config = STRICT

    suffix: Literal["-wal", "-shm", "-journal"] = Field(description="Sidecar suffix.")
    present: bool = Field(description="Whether a regular file exists at that name.")
    size: int | None = Field(
        ge=0, description="Byte size when present; None when absent."
    )

    @model_validator(mode="after")
    def check_size(self) -> "SidecarObservation":
        """Size exactly when present."""
        if self.present != (self.size is not None):
            raise ValueError("catalog_sidecar_invalid")
        return self


class ColdState(BaseModel):
    """Database header mode and sidecars before and after the stdlib export."""

    model_config = STRICT

    header_write: int = Field(ge=0, le=255, description="Header byte 18.")
    header_read: int = Field(ge=0, le=255, description="Header byte 19.")
    before: tuple[SidecarObservation, ...] = Field(
        min_length=3, max_length=3, description="After native exit, before export."
    )
    after: tuple[SidecarObservation, ...] = Field(
        min_length=3, max_length=3, description="After the read-only export closed."
    )

    @model_validator(mode="after")
    def check_cold(self) -> "ColdState":
        """Fixed order on both observations; the before state must be cold."""
        if (
            not self.admits_before(self.before)
            or tuple(item.suffix for item in self.after) != SIDECAR_SUFFIXES
        ):
            raise ValueError("catalog_cold_state_invalid")
        return self

    @staticmethod
    def admits_before(before: tuple[SidecarObservation, ...]) -> bool:
        """Canonical cold rule, also applied before any SQLite open.

        Fixed sidecar order, no journal, and a WAL that is absent or empty.
        """
        return (
            tuple(item.suffix for item in before) == SIDECAR_SUFFIXES
            and not before[2].present
            and (not before[0].present or before[0].size == 0)
        )


class NativeReceipt(BaseModel):
    """Bounded child receipt: success, or one fixed failure code."""

    model_config = STRICT

    status: Literal["ok", "failed"] = Field(description="Native phase outcome.")
    code: Code | None = Field(description="Fixed failure code when failed.")

    @model_validator(mode="after")
    def check_code(self) -> "NativeReceipt":
        """A code exactly when failed, and only from the fixed native code set."""
        if (self.status == "failed") != (self.code is not None) or (
            self.code is not None and self.code not in NATIVE_FAILURE_CODES
        ):
            raise ValueError("catalog_receipt_invalid")
        return self


class CatalogCandidate(BaseModel):
    """Public DDL inventory and bindings of one fresh container run; no authority."""

    model_config = STRICT

    version: Literal[1] = Field(description="Candidate format version.")
    native_revision: Literal["386662af02e9"] = Field(description="Observed head.")
    objects: tuple[CatalogObject, ...] = Field(
        min_length=1, description="sqlite_schema rows sorted by (type, name)."
    )
    foreign_keys: tuple[CatalogForeignKey, ...] = Field(
        description="Foreign-key tuples sorted by child table and position."
    )
    autoincrement_tables: tuple[TableName, ...] = Field(
        description="Sorted tables whose stored SQL declares AUTOINCREMENT."
    )
    counts: tuple[TableCount, ...] = Field(description="Per-table row counts.")
    seeded_tables: tuple[TableName, ...] = Field(
        description="Populated tables other than alembic_version; a Q4 gate."
    )
    cold_state: ColdState = Field(description="Header mode and sidecars.")
    file_sets: tuple[FileSet, ...] = Field(description="Installed file bindings.")
    runtime_files: tuple[FileDigest, ...] = Field(
        min_length=1,
        max_length=512,
        description="Mapped native-child files; host compares against verified base/install bytes.",
    )
    entry_points: tuple[str, ...] = Field(description="Observed lfx.services names.")
    python_version: VersionText = Field(description="Interpreter version.")
    sqlite_version: VersionText = Field(description="sqlite3 library version.")

    def matches_fields(self, observed: dict) -> bool:
        """Match supplied candidate fields, allowing the pinned SQL order variance."""
        for name, value in observed.items():
            if name == "objects":
                matches = schema_objects_match(self.objects, value)
            elif name == "foreign_keys":
                matches = Counter(self.foreign_keys) == Counter(value)
            else:
                matches = getattr(self, name) == value
            if not matches:
                return False
        return True

    def matches(self, other: "CatalogCandidate") -> bool:
        """Match the entire candidate, including file and runtime provenance."""
        return self.matches_fields(dict(other))

    @model_validator(mode="after")
    def check_inventory(self) -> "CatalogCandidate":
        """Internal objects, sequence rule, sorted counts and seeded consistency."""
        names = [item.name for item in self.objects]
        tables = {item.name for item in self.objects if item.type.value == "table"}
        counted = [item.name for item in self.counts]
        populated = {item.name for item in self.counts if item.rows}
        mapped = [item.path for item in self.runtime_files]
        if (
            mapped != sorted(set(mapped))
            or self.native_revision != NATIVE_MIGRATION_HEAD
            or len(names) != len(set(names))
            or counted != sorted(tables)
            or ("sqlite_sequence" in tables) != bool(self.autoincrement_tables)
            or not set(self.autoincrement_tables) <= tables
            or list(self.autoincrement_tables) != sorted(set(self.autoincrement_tables))
            or list(self.seeded_tables) != sorted(populated - {"alembic_version"})
        ):
            raise ValueError("catalog_candidate_invalid")
        return self


class CandidateEnvelope(BaseModel):
    """The only stdout document of a container run."""

    model_config = STRICT

    status: Literal["candidate", "failure"] = Field(description="Run outcome.")
    candidate: CatalogCandidate | None = Field(description="Present on success.")
    phase: CatalogPhase | None = Field(description="Failure phase.")
    code: Code | None = Field(description="Bounded fixed failure code.")

    @model_validator(mode="after")
    def check_shape(self) -> "CandidateEnvelope":
        """Candidate only with no failure field; failure only with both and no candidate."""
        if self.status == "candidate":
            valid = (
                self.candidate is not None and self.phase is None and self.code is None
            )
        else:
            valid = (
                self.candidate is None
                and self.phase is not None
                and self.code is not None
            )
        if not valid:
            raise ValueError("catalog_envelope_invalid")
        return self

    @classmethod
    def failure(cls, error: CatalogFailure) -> "CandidateEnvelope":
        """Envelope of a fixed failure."""
        return cls(status="failure", candidate=None, phase=error.phase, code=error.code)


class SealedCatalog(BaseModel):
    """Host-sealed artifact: two equal candidates matching the trusted manifest.

    `complete` means only that DDL collection finished; it is not authentication,
    classification, Windows or history coverage, or preservation authority.
    """

    model_config = STRICT

    version: Literal[1] = Field(description="Artifact format version.")
    complete: Literal[True] = Field(description="Set only by the sealer.")
    image_id: Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")] = (
        Field(description="Exact derived image ID both containers ran.")
    )
    manifest_sha256: Sha256 = Field(
        description="SHA-256 of the trusted manifest bytes."
    )
    candidate: CatalogCandidate = Field(description="The agreed candidate.")


class VariantOutcome(BaseModel):
    """Only output of a variant run: its name and one fixed outcome code."""

    model_config = STRICT

    variant: TableName = Field(description="Fixed variant name.")
    outcome: TableName = Field(
        description="Actual core refusal code, `admitted` or a failure code."
    )

    @model_validator(mode="after")
    def check_variant(self) -> "VariantOutcome":
        """Only fixed variants."""
        if self.variant not in VARIANTS:
            raise ValueError("catalog_variant_invalid")
        return self


class RuntimeEntry(BaseModel):
    """One root-relative entry of a base root filesystem, link-aware.

    regular: `sha256` of its bytes, no target. symlink: `link_target` as data
    (absolute or relative, never followed or normalized), no hash. hardlink:
    canonical `link_target` naming a regular entry, plus that entry's hash.
    """

    model_config = STRICT

    path: PathText = Field(description="Canonical root-relative POSIX path.")
    kind: Literal["regular", "symlink", "hardlink"] = Field(
        description="Entry kind; fixes which other fields are present."
    )
    sha256: Sha256 | None = Field(
        description="Content hash for regular entries and resolved hardlinks."
    )
    link_target: LinkTarget | None = Field(
        description="Symlink target string, or the hardlink's canonical target."
    )

    @model_validator(mode="after")
    def check_kind(self) -> "RuntimeEntry":
        """Canonical rootfs path, and the field closure fixed by `kind`."""
        if self.kind == "regular":
            valid = self.sha256 is not None and self.link_target is None
        elif self.kind == "symlink":
            valid = (
                self.sha256 is None
                and self.link_target is not None
                and self.symlink_target(self.link_target)
            )
        else:
            valid = (
                self.sha256 is not None
                and self.link_target is not None
                and self.canonical_rootfs_path(self.link_target)
                and self.link_target != self.path
            )
        if not valid or not self.canonical_rootfs_path(self.path):
            raise ValueError("catalog_runtime_entry_invalid")
        return self

    @staticmethod
    def canonical_rootfs_path(path: object) -> bool:
        """Relative POSIX rootfs path: printable ASCII or Unicode L/M/N.

        No leading `/`, no empty, `.` or `..` segment, no backslash or NUL,
        strict UTF-8 (no surrogates) of at most 1024 bytes, exact spelling with
        no normalization. Distinct from `FileDigest.canonical`, which stays ASCII.
        """
        if not isinstance(path, str) or not path or path.startswith("/"):
            return False
        try:
            encoded = path.encode("utf-8", errors="strict")
        except UnicodeError:
            return False
        return (
            len(encoded) <= MAX_BASE_PATH_BYTES
            and all(part not in ("", ".", "..") for part in path.split("/"))
            and all(
                character in BASE_PATH_ASCII_CHARACTERS
                or (not character.isascii() and category(character)[0] in "LMN")
                for character in path
            )
        )

    @staticmethod
    def symlink_target(target: object) -> bool:
        """Raw symlink target data: non-empty, no NUL, strict UTF-8 <= 4096 bytes."""
        if not isinstance(target, str) or not target or "\x00" in target:
            return False
        try:
            encoded = target.encode("utf-8", errors="strict")
        except UnicodeError:
            return False
        return len(encoded) <= MAX_BASE_LINK_TARGET_BYTES


class EngineEffect(BaseModel):
    """One expected engine-injected leaf of the qualified export profile.

    Parser expectation only: it is not provenance or admission authority.
    """

    model_config = STRICT

    path: PathText = Field(description="One of the six fixed engine leaf paths.")
    kind: Literal["regular", "symlink"] = Field(description="Exact entry kind.")
    size: int = Field(ge=0, le=0, description="Exact member size; zero here.")
    link_target: LinkTarget | None = Field(
        description="Exact symlink target, or None for a regular leaf."
    )
    mode: int = Field(ge=0, le=0o7777, description="Exact permission bits.")
    uid: int = Field(ge=0, description="Exact owner user id.")
    gid: int = Field(ge=0, description="Exact owner group id.")

    @model_validator(mode="after")
    def check_effect(self) -> "EngineEffect":
        """A known engine path, and a target exactly when the kind is symlink."""
        if self.path not in BASE_ENGINE_PATHS or (self.kind == "symlink") != (
            self.link_target is not None
        ):
            raise ValueError("catalog_engine_effect_invalid")
        return self

    @classmethod
    def qualified_profile(cls) -> tuple["EngineEffect", ...]:
        """The six fixed records of the qualified Docker export profile."""
        return tuple(
            cls(
                path=path,
                kind=kind,
                size=size,
                link_target=target,
                mode=mode,
                uid=uid,
                gid=gid,
            )
            for path, kind, size, target, mode, uid, gid in BASE_ENGINE_PROFILE
        )


class WheelInput(BaseModel):
    """One wheel admitted only by an independently verified whole-file hash."""

    model_config = STRICT

    filename: WheelFilename = Field(description="Exact wheel file name.")
    sha256: Sha256 = Field(
        description="SHA-256 of the whole wheel, from the lock or a reviewed build."
    )
    origin: Literal["lock", "built"] = Field(
        description="`lock`: a lock `--hash`; `built`: a reviewed workspace build."
    )


class FileAttribution(BaseModel):
    """One expected installed file and the independent input it came from.

    `generated` is explicit trust in the pinned pip, not identity or ownership.
    """

    model_config = STRICT

    set_name: SetName = Field(description="Owning `FileSet` name.")
    file: FileDigest = Field(description="Prefix- or harness-relative file digest.")
    source: Literal["wheel", "generated", "base", "harness"] = Field(
        description="W wheel member, G pinned-pip output, B base data, H Git blob."
    )
    origin: Origin = Field(
        description="Wheel file name (W/G), base set name (B) or `harness` (H)."
    )

    @model_validator(mode="after")
    def check_origin(self) -> "FileAttribution":
        """Origin form follows the source; base and harness name their own set."""
        if self.source in ("wheel", "generated"):
            valid = self.origin.endswith(".whl")
        elif self.source == "base":
            valid = self.origin == self.set_name and self.set_name != "harness"
        else:
            valid = self.origin == "harness" and self.set_name == "harness"
        if not valid:
            raise ValueError("catalog_attribution_invalid")
        return self

    @staticmethod
    def file_sets(
        attributions: tuple["FileAttribution", ...], names: frozenset[str]
    ) -> tuple[FileSet, ...]:
        """Group into canonical sorted `FileSet`s; every name appears, even empty."""
        grouped: dict[str, list[FileDigest]] = {name: [] for name in names}
        for item in attributions:
            if item.set_name not in grouped:
                raise ValueError("catalog_attribution_invalid")
            grouped[item.set_name].append(item.file)
        return tuple(
            FileSet(name=name, files=tuple(sorted(files, key=lambda f: f.path)))
            for name, files in sorted(grouped.items())
        )


class ManifestReceipt(BaseModel):
    """Provenance of an expected manifest; built by a future reviewed sealer only."""

    model_config = STRICT

    wheels: tuple[WheelInput, ...] = Field(
        min_length=1, description="Admitted wheels, sorted by unique file name."
    )
    attributions: tuple[FileAttribution, ...] = Field(
        min_length=1, description="Every expected file, sorted by set and path."
    )
    manifest_sha256: Sha256 = Field(description="SHA-256 of the manifest bytes.")

    @model_validator(mode="after")
    def check_receipt(self) -> "ManifestReceipt":
        """Sorted unique wheels and files; W/G origins name an admitted wheel."""
        names = [item.filename for item in self.wheels]
        keys = [(item.set_name, item.file.path) for item in self.attributions]
        if (
            names != sorted(set(names))
            or keys != sorted(set(keys))
            or any(
                item.origin not in names
                for item in self.attributions
                if item.source in ("wheel", "generated")
            )
        ):
            raise ValueError("catalog_receipt_invalid")
        return self

    def file_sets(self, names: frozenset[str]) -> tuple[FileSet, ...]:
        """Projection to the existing manifest `FileSet` format."""
        return FileAttribution.file_sets(self.attributions, names)
