"""Fixed protocol names, payloads and documented Windows values; no configuration."""

PROTOCOL = "relative-io-v1"
FIXTURE_PREFIX = "laomedo-286-relative-io-"

SOURCE_DIRECTORY = "source"
DESTINATION_DIRECTORY = "destination"
MOVE_NAME = "fixture-move.txt"
MOVED_NAME = "fixture-moved.txt"
COLLIDE_NAME = "fixture-collide.txt"
OCCUPIED_NAME = "fixture-occupied.txt"
# archive-publish-v1 names (ARCHIVE-PROTOCOL.md).
STORE_DIRECTORY = "store"
MAINTENANCE_DIRECTORY = "maintenance"
ARCHIVE_MAIN_NAME = "flow.db"
ARCHIVE_STAGE_NAME = "identity-flow.db.stage"
ARCHIVED_MAIN_NAME = "identity-flow.db.archived"
# inplace-copy-v1 reservation control name (INPLACE-PROTOCOL.md case 6).
WAL_GUARD_NAME = "flow.db-wal"
# frozen-copy-v1 names (FROZEN-COPY-PROTOCOL.md); sidecars observed only.
SNAPSHOT_NAME = "flow.db.snapshot"
BACKUP_NAME = "flow.db.backup"
PUBLICATION_OPERATIONS_DIRECTORY = "operations"
PUBLICATION_OPERATIONS_STAGE = "operations-flow.db.stage"
PUBLICATION_INTENT = "fixture-intent"
PUBLICATION_REWRITE_PENDING = "fixture-rewrite-pending"
PUBLICATION_VERIFIED = "fixture-verified"
SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")
SOURCE_SIDECAR_NAMES = tuple(ARCHIVE_MAIN_NAME + s for s in SIDECAR_SUFFIXES)
COPY_SIDECAR_NAMES = tuple(
    name + suffix
    for name in (SNAPSHOT_NAME, BACKUP_NAME)
    for suffix in SIDECAR_SUFFIXES
)
FIXTURE_NAMES = frozenset(
    {
        SOURCE_DIRECTORY,
        DESTINATION_DIRECTORY,
        MOVE_NAME,
        MOVED_NAME,
        COLLIDE_NAME,
        OCCUPIED_NAME,
        STORE_DIRECTORY,
        MAINTENANCE_DIRECTORY,
        ARCHIVE_MAIN_NAME,
        ARCHIVE_STAGE_NAME,
        ARCHIVED_MAIN_NAME,
        WAL_GUARD_NAME,
        SNAPSHOT_NAME,
        BACKUP_NAME,
        PUBLICATION_OPERATIONS_DIRECTORY,
        PUBLICATION_OPERATIONS_STAGE,
        PUBLICATION_INTENT,
        PUBLICATION_REWRITE_PENDING,
        PUBLICATION_VERIFIED,
        *SOURCE_SIDECAR_NAMES,
        *COPY_SIDECAR_NAMES,
    }
)
MOVE_PAYLOAD = b"nonsecret fixture: move\n"
COLLIDE_PAYLOAD = b"nonsecret fixture: collide\n"
OCCUPIED_PAYLOAD = b"nonsecret fixture: occupant\n"
INTERLEAVED_PAYLOAD = b"nonsecret fixture: interleaved\n"
MAX_FIXTURE_BYTES = 4096

# replace-target-v1 (REPLACEMENT-PROTOCOL.md); one fresh root per case.
REPLACEMENT_PROTOCOL = "replace-target-v1"
REPLACEMENT_PREFIX = "laomedo-286-replace-"
REPLACEMENT_CASES = (
    "target_held_denying_delete",
    "target_held_sharing_delete",
    "interleaved_target_substitution",
)

# archive-publish-v1 (ARCHIVE-PROTOCOL.md); one fresh root per case.
ARCHIVE_PROTOCOL = "archive-publish-v1"
ARCHIVE_PREFIX = "laomedo-286-archive-"
ARCHIVE_CASES = ("archive_then_publish", "publish_collision", "archive_collision")
MAIN_PAYLOAD = b"nonsecret fixture: identity main\n"
STAGE_PAYLOAD = b"nonsecret fixture: identity stage\n"
INTRUDER_PAYLOAD = b"nonsecret fixture: vacancy intruder\n"
ARCHIVE_OCCUPANT_PAYLOAD = b"nonsecret fixture: archive occupant\n"
ARCHIVE_FACT_PATTERN = (
    r"(?:M|Si|X|Y|other|absent|succeeded|0x[0-9A-F]{8}|winerror:[0-9]+"
    r"|error:[A-Za-z_][A-Za-z0-9_]*)"
)

# inplace-copy-v1 (INPLACE-PROTOCOL.md); one fresh root per case.
INPLACE_PROTOCOL = "inplace-copy-v1"
INPLACE_PREFIX = "laomedo-286-inplace-"
INPLACE_CASES = (
    "shrink",
    "grow",
    "competing_opens",
    "existing_reader",
    "existing_writer",
    "reserved_sidecar",
)
SHRINK_MAIN_PAYLOAD = b"A" * 96
SHRINK_STAGE_PAYLOAD = b"B" * 64
GROW_MAIN_PAYLOAD = b"A" * 64
GROW_STAGE_PAYLOAD = b"B" * 128
INPLACE_FACT_PATTERN = (
    r"(?:M|Si|G|other|absent|succeeded|0x[0-9A-F]{8}|winerror:[0-9]+"
    r"|error:[A-Za-z_][A-Za-z0-9_]*)"
)
MAX_COMPONENT_CHARACTERS = 255

# frozen-copy-v1 (FROZEN-COPY-PROTOCOL.md); one fresh root per case.
FROZEN_PROTOCOL = "frozen-copy-v1"
FROZEN_PREFIX = "laomedo-286-frozen-copy-"
FROZEN_CASES = ("held_copy_backup", "held_original_sqlite_refused")
FROZEN_FACT_PATTERN = (
    r"(?:M|S|B|other|absent|succeeded|0x[0-9A-F]{8}|winerror:[0-9]+"
    r"|sqlite:[0-9]+|error:[A-Za-z_][A-Za-z0-9_]*)"
)
SQLITE_VERSION_PATTERN = r"[0-9]+(?:\.[0-9]+){1,3}"
SQLITE_CANTOPEN = 14
# Literal nonsecret oracle; DDL text has no trailing semicolon (stored form).
ACCOUNT_DDL = "CREATE TABLE account(id INTEGER PRIMARY KEY, label TEXT NOT NULL)"
FLOW_DDL = (
    "CREATE TABLE flow(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL"
    " REFERENCES account(id), name TEXT NOT NULL)"
)
ACCOUNT_ROWS = ((1, "alpha"), (2, "beta"))
FLOW_ROWS = ((10, 1, "one"), (11, 2, "two"), (12, 1, "three"))
EXPECTED_SCHEMA = (
    ("table", "account", "account", ACCOUNT_DDL),
    ("table", "flow", "flow", FLOW_DDL),
)
ACCOUNT_INSERT = "INSERT INTO account(id, label) VALUES (?, ?)"
FLOW_INSERT = "INSERT INTO flow(id, account_id, name) VALUES (?, ?, ?)"
SCHEMA_QUERY = "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY name"
ACCOUNT_QUERY = "SELECT * FROM account ORDER BY id"
FLOW_QUERY = "SELECT * FROM flow ORDER BY id"
CONTROL_QUERY = "SELECT count(*) FROM sqlite_schema"
SQLITE_PAGE_SIZE = 512
# PRAGMA temp_store value 2 is MEMORY; compile-time TEMP_STORE 0 forces files.
TEMP_STORE_MEMORY = 2
TEMP_STORE_ALLOWED = frozenset({"1", "2", "3"})
# Experiment-only backup budget, checked between single-page batches.
BACKUP_PAGES_PER_STEP = 1
BACKUP_MAX_CALLBACKS = 64
BACKUP_MAX_SECONDS = 10.0

# empty-sidecar-v1 (EMPTY-SIDECAR-PROTOCOL.md); one fresh root per case.
EMPTY_PROTOCOL = "empty-sidecar-v1"
EMPTY_PREFIX = "laomedo-286-empty-sidecar-"
EMPTY_CASES = ("fresh_empty_sidecars", "no_sidecar_baseline")
EMPTY_FACT_PATTERN = (
    r"(?:M|W|H|other|absent|delete|wal|succeeded|0x[0-9A-F]{8}|winerror:[0-9]+"
    r"|sqlite:[0-9]+|error:[A-Za-z_][A-Za-z0-9_]*)"
)
EMPTY_INSERTED_ACCOUNT = (3, "gamma")
EMPTY_MIN_MAIN_BYTES = 100
# Database header bytes 18/19 (write/read format version): 1 legacy, 2 WAL.
HEADER_WRITE_VERSION_OFFSET = 18
HEADER_READ_VERSION_OFFSET = 19
ROLLBACK_FORMAT_VERSION = 1

CASES = (
    "fixture_root_admitted",
    "held_directories_distinct_same_volume",
    "synthetic_files_created",
    "relative_identity_matches_ordinary",
    "exclusive_handle_refuses_ordinary_read",
    "relative_move_without_replace",
    "moved_identity_retained",
    "source_absent_destination_present",
    "collision_refused",
    "collision_left_both_intact",
)

# Access masks (winnt.h).
FILE_READ_DATA = 0x0001  # FILE_LIST_DIRECTORY for directories.
FILE_WRITE_DATA = 0x0002  # FILE_ADD_FILE for directories.
FILE_ADD_SUBDIRECTORY = 0x0004
FILE_TRAVERSE = 0x0020
FILE_READ_ATTRIBUTES = 0x0080
DELETE = 0x00010000
SYNCHRONIZE = 0x00100000
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000

# SetFilePointerEx move method (fileapi.h).
FILE_BEGIN = 0

# Share modes (winnt.h).
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
FILE_SHARE_DELETE = 0x4

# NtCreateFile dispositions and options (wdm.h).
FILE_OPEN = 1
FILE_CREATE = 2
FILE_DIRECTORY_FILE = 0x00000001
FILE_SYNCHRONOUS_IO_NONALERT = 0x00000020
FILE_NON_DIRECTORY_FILE = 0x00000040
FILE_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_NORMAL = 0x80
OBJ_CASE_INSENSITIVE = 0x00000040

# CreateFileW (fileapi.h).
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000

# File attributes (winnt.h).
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400

# Information classes.
FILE_STANDARD_INFO_CLASS = 1  # FILE_INFO_BY_HANDLE_CLASS FileStandardInfo.
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9  # FileAttributeTagInfo.
FILE_ID_INFO_CLASS = 18  # FileIdInfo.
FILE_RENAME_INFORMATION_CLASS = 10  # FILE_INFORMATION_CLASS (wdm.h).
FILE_RENAME_INFORMATION_EX_CLASS = 65  # FileRenameInformationEx (wdm.h).

# FILE_RENAME_INFORMATION_EX flags (ntifs.h); used only by replace-target-v1.
FILE_RENAME_REPLACE_IF_EXISTS = 0x00000001
FILE_RENAME_POSIX_SEMANTICS = 0x00000002

# NTSTATUS values (ntstatus.h) and Win32 errors (winerror.h).
STATUS_SUCCESS = 0x00000000
STATUS_ACCESS_DENIED = 0xC0000022
STATUS_OBJECT_NAME_NOT_FOUND = 0xC0000034
STATUS_OBJECT_NAME_COLLISION = 0xC0000035
STATUS_SHARING_VIOLATION = 0xC0000043
ERROR_SHARING_VIOLATION = 32
