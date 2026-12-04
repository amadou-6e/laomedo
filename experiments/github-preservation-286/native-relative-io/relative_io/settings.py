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
