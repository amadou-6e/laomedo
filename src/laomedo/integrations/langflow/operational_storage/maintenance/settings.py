"""Fixed offline-maintenance protocol names; no environment configuration."""

PENDING_NAME = "maintenance-pending.json"
DIRECTORY_NAME = "maintenance"
JOURNAL_NAME = "journal.json"
MAX_RECORD_BYTES = 4096
BACKUP_CHUNK_BYTES = 1024 * 1024
SNAPSHOT_SCHEMA = "source_snapshot"

# Installation inspection: pinned native source and its single migration head.
NATIVE_SOURCE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
NATIVE_MIGRATION_HEAD = "386662af02e9"
VERSION_TABLE = "alembic_version"
VERSION_COLUMN = "version_num"
PROJECT_TABLE = "folder"
PROJECT_AUTH_COLUMN = "auth_settings"
SEQUENCE_TABLE = "sqlite_sequence"
AUTOINDEX_PREFIX = "sqlite_autoindex_"
RESERVED_PREFIX = "sqlite_"
IDENTIFIER_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
MAX_ROW_COUNT = (1 << 63) - 1
