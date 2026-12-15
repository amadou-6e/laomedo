"""Fixed harness protocol values; experiment-only budgets, never normal runners."""

NATIVE_SOURCE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
NATIVE_MIGRATION_HEAD = "386662af02e9"

ROOT = "/run/fc"
DB_DIRECTORY = "/run/fc/db"
CONFIG_DIRECTORY = "/run/fc/config"
HOME_DIRECTORY = "/run/fc/home"
WORK_DIRECTORY = "/run/fc/cwd"
CAPTURE_DIRECTORY = "/run/fc/capture"
COPY_DIRECTORY = "/run/fc/copy"
DATABASE_PATH = "/run/fc/db/langflow.db"
DATABASE_ENV_URL = "sqlite:////run/fc/db/langflow.db"
DATABASE_SERVICE_URL = "sqlite+aiosqlite:////run/fc/db/langflow.db"
FRESH_DIRECTORIES = (
    DB_DIRECTORY,
    CONFIG_DIRECTORY,
    HOME_DIRECTORY,
    WORK_DIRECTORY,
    CAPTURE_DIRECTORY,
    COPY_DIRECTORY,
)
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

HARNESS_ROOT = "/opt/native-catalog"
BOOT_CODE = (
    "import runpy,sys;sys.path.insert(0,'/opt/native-catalog');"
    "module=sys.argv.pop(1);runpy.run_module(module,run_name='__main__',alter_sys=True)"
)
CONTAINER_UID = 65532
CONTAINER_USER = "65532:65532"
LINUX_PATH = "/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin"

# Exact environment of the native child; nothing else is inherited.
CHILD_ENVIRONMENT = {
    "PATH": LINUX_PATH,
    "HOME": HOME_DIRECTORY,
    "LANG": "C.UTF-8",
    "LANGFLOW_CONFIG_DIR": CONFIG_DIRECTORY,
    "LANGFLOW_DATABASE_URL": DATABASE_ENV_URL,
    "LANGFLOW_ALEMBIC_LOG_TO_STDOUT": "true",
    "LANGFLOW_DO_NOT_TRACK": "true",
    "PYTHONDONTWRITEBYTECODE": "1",
}
RECEIPT_FD = 3
EXPECTED_ENTRY_POINTS: tuple[str, ...] = ()
# The only codes a native child receipt may carry.
NATIVE_FAILURE_CODES = frozenset(
    {
        "child_preconditions",
        "entry_points_unexpected",
        "config_dir_mismatch",
        "database_service_identity",
        "database_url_mismatch",
        "initialize_failed",
        "head_mismatch",
        "alembic_check_failed",
        "metadata_tables_missing",
        "capture_missing",
        "capture_too_large",
        "swallow_marker_present",
        "native_unexpected",
        "runtime_mapping_unproven",
    }
)

# Fixed markers of native swallow/skip paths (database utils/service source).
SWALLOW_MARKERS = (
    "already exists",
    "Wrong revision in DB",
    "Failed to set PRAGMA",
    "Migration attempted to create existing table",
    "Error checking migrations",
)

# Experiment-only budgets.
CHILD_TIMEOUT_SECONDS = 600
CONTAINER_TIMEOUT_SECONDS = 900
DOCKER_COMMAND_TIMEOUT_SECONDS = 60
MAX_RECEIPT_BYTES = 4096
CHILD_KILL_WAIT_SECONDS = 10
RECEIPT_READ_SECONDS = 10

# NC-4 process quiescence (own PID namespace, unfiltered procfs).
PROC_ROOT = "/proc"
PROC_SELF = "/proc/self"
PROC_MOUNTINFO = "/proc/self/mountinfo"
MAX_MOUNTINFO_BYTES = 64 * 1024
MAX_PROC_ENTRIES = 4096
# Per-mount flags (mountinfo field 6) and superblock options (last field).
PROC_MOUNT_FLAGS = frozenset(
    {"rw", "ro", "nosuid", "nodev", "noexec", "relatime", "noatime", "strictatime"}
)
PROC_SUPER_OPTIONS = frozenset({"rw", "ro", "hidepid=0", "hidepid=off"})
PROC_OPTIONAL_FIELD = r"^(?:(?:shared|master|propagate_from):[0-9]+|unbindable)$"
MAX_CAPTURE_SCAN_BYTES = 64 * 1024 * 1024
MAX_ENVELOPE_BYTES = 64 * 1024 * 1024
MAX_STDIN_BYTES = 64 * 1024 * 1024
MAX_FILES = 200_000
TMPFS_OPTIONS = "rw,nosuid,nodev,noexec,size=512m,mode=1777"

# Manifest data block: refusal bounds, not a claim that the full closure fits.
MAX_WHEEL_BYTES = 512 * 1024 * 1024
MAX_WHEEL_MEMBERS = 50_000
MAX_WHEEL_MEMBER_BYTES = 256 * 1024 * 1024
MAX_WHEEL_EXPANDED_BYTES = 1024 * 1024 * 1024
# Observed locked SciPy text fixtures reach 235:1. Absolute member/total bounds
# still apply and every member is streamed and RECORD-verified.
MAX_COMPRESSION_RATIO = 256
MAX_WHEEL_METADATA_BYTES = 16 * 1024 * 1024
MAX_SCRIPT_BYTES = 1024 * 1024
MAX_SHEBANG_BYTES = 256
HASH_CHUNK_BYTES = 1024 * 1024
MAX_TRANSFER_BYTES = 2 * 1024 * 1024 * 1024
MAX_TRANSFER_ENTRIES = 400_000
MAX_TRANSFER_MEMBER_BYTES = 512 * 1024 * 1024
# Install scheme keys of the wheel format; values are injected per wheel.
SCHEME_KEYS = frozenset({"purelib", "platlib", "headers", "scripts", "data"})
# Closed G list: installed dist-info files written by the pinned pip.
GENERATED_REQUIRED = ("RECORD", "INSTALLER")
GENERATED_OPTIONAL = ("REQUESTED",)
RECORD_SIGNATURES = ("RECORD.jws", "RECORD.p7s")
# `Wheel-Version` header grammar: ASCII `<major>.<minor>`; only major 1 is
# supported, and any decimal minor within it is accepted.
WHEEL_VERSION_PATTERN = r"([0-9]+)\.([0-9]+)"
SUPPORTED_WHEEL_MAJOR = 1
ENTRY_POINT_GROUPS = ("console_scripts", "gui_scripts")
ENTRY_POINT_NAME = r"^[A-Za-z0-9_.+-]{1,200}$"
TRANSFER_WHEEL_NAME = r"^[A-Za-z0-9_.+!-]{1,250}\.whl$"
TRANSFER_INSTALL_ROOT = "root/usr/local/"
TRANSFER_INSTALL_DIRECTORIES = frozenset({"root", "root/usr", "root/usr/local"})
TRANSFER_REPORT_NAME = "report.json"

# Base view reader: proposed refusal bounds, not proven by sizing.
MAX_BASE_BYTES = 1024 * 1024 * 1024
MAX_BASE_ENTRIES = 200_000
MAX_BASE_MEMBER_BYTES = 512 * 1024 * 1024
WHITEOUT_PREFIX = ".wh."
# Qualified Docker export profile (M6): the six engine leaves observed in the
# reviewed public export, as (path, kind, size, link_target, mode, uid, gid).
# Refused unless BaseView receives exactly these expectations.
BASE_ENGINE_PROFILE = (
    (".dockerenv", "regular", 0, None, 0o755, 0, 0),
    ("dev/console", "regular", 0, None, 0o755, 0, 0),
    ("etc/hosts", "regular", 0, None, 0o755, 0, 0),
    ("etc/hostname", "regular", 0, None, 0o755, 0, 0),
    ("etc/resolv.conf", "regular", 0, None, 0o755, 0, 0),
    ("etc/mtab", "symlink", 0, "/proc/mounts", 0o777, 0, 0),
)
BASE_ENGINE_PATHS = frozenset(record[0] for record in BASE_ENGINE_PROFILE)
# MD-7: the parser hooks and offsets are qualified only on this interpreter.
BASE_TARFILE_PYTHON = ("cpython", (3, 12, 10))
MAX_BASE_PAX_BYTES = 64 * 1024
MAX_BASE_PATH_BYTES = 1024
BASE_PATH_ASCII_CHARACTERS = frozenset(chr(value) for value in range(0x20, 0x7F)) - {
    "\\"
}
MAX_BASE_LINK_TARGET_BYTES = 4096
BASE_PAX_KEYS = frozenset({"path", "linkpath"})

# Page 1 b-tree header page-type byte (sqlite_schema root), which always sits at
# file offset 100. Expected to hold a b-tree table type before the write; 0xFF is
# no valid type, so reading the schema must fail in the driver, not as payload.
CORRUPT_PAGE_OFFSET = 100
CORRUPT_PAGE_EXPECTED = (0x05, 0x0D)
CORRUPT_PAGE_BYTES = b"\xff"
VARIANTS = (
    "baseline",
    "extra_view",
    "altered_ddl",
    "version_wrong",
    "version_extra",
    "version_missing",
    "corrupt_page",
)
# Exact trailing constraint bytes from the two native 386662af02e9 candidates.
REORDERABLE_CONSTRAINT_HASHES = {
    "flow": frozenset(
        {
            "c7a6233e1643964722dc745e9011147ec6d084c4db4c81eb92516cb21c2be31c",
            "2cf67cded36bf21b5dbc75e39fd74dae4bdf31ef2997f95dcde9ede7a20e3b4e",
            "2384585127248e95d807fdd4af3b635993d7b066a92856a9a635fbaadb87d251",
            "1da2c12cea0961a2e38deec0a4944398af33a8d70e36f1062a8665b838de49ff",
            "0d7f6a868dbddaffe72a847fdda14e5f3050d6bdb6f3ef8e55e877a741cf0970",
        }
    ),
    "sso_config": frozenset(
        {
            "6f00149462c5410cf10df77a7598c6c9ebeea748229baf5308c2013cfafe6160",
            "6f14c0bbb6f035bbdfbab7fe635fa886ff909384a0b1a56a7162400da9e8d1e6",
            "20bd17c9cc99bd0c47c4ea8db5d8b37a6472bebc1db83c64ac5af6cb74d7ce51",
            "4c516387adce41e940f96b3d5ae8961c188f4bafb1caacb433867787636086f4",
            "409f001f96e98ccb57b293ecc82a44adda47f6f32834ed49cec512df03c4f005",
        }
    ),
}
VARIANT_SQL = {
    "extra_view": ("CREATE VIEW catalog_variant_view AS SELECT 1",),
    "version_wrong": ("UPDATE alembic_version SET version_num = '000000000000'",),
    "version_extra": ("INSERT INTO alembic_version VALUES ('111111111111')",),
    "version_missing": ("DELETE FROM alembic_version",),
}
ALTERED_DDL_TABLE = "alembic_version"
ALTERED_DDL_SQL = (
    'ALTER TABLE "alembic_version" ADD COLUMN catalog_variant_column INTEGER',
)
# Host-enforced expected outcome per variant. A seeded baseline must reach a
# late classification refusal (never waived). `corrupt_page` expects the core's
# safe driver refusal; the `corrupt` integrity refusal is a
# distinct code that this variant does not claim to exercise.
VARIANT_EXPECTED = {
    "baseline": "admitted",
    "extra_view": "extra_objects",
    "altered_ddl": "unrecognized_schema",
    "version_wrong": "unrecognized_version",
    "version_extra": "unrecognized_version",
    "version_missing": "unrecognized_version",
    "corrupt_page": "driver_refused",
}
