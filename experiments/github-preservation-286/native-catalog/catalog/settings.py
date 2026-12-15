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
# Trailing constraint count and sorted-block SHA-256 from both native candidates.
# These data bind only the native migration revision above.
REORDERABLE_CONSTRAINT_HASHES = {
    "apikey": (2, "09ada079bf74d84603d99996ccee42f9bb4666225b1cc603103e9720e872590c"),
    "authz_audit_log": (
        2,
        "ea55af3d4630c668d2b952b634799b4f9b21f65fc3b7d681cd5d8021c2a6ed87",
    ),
    "authz_edit_lock": (
        2,
        "e7d7f1627b7b3d26ab629d497e186bcacf1b28ad4bc601866a3f8ef9b0608b45",
    ),
    "authz_role": (
        2,
        "03cb21a6c8f98816af56ecf8f4414b414f9f2876a4458cdddbb4c79b409de39f",
    ),
    "authz_role_assignment": (
        3,
        "1656bc67f257107aa8ef1589120412a05bb757bee282cf26475f082d4fea35f2",
    ),
    "authz_role_assignment_grant": (
        3,
        "c27723ca976b113297db7cb5c68f155eae8213b4c613016c2240029da512d38d",
    ),
    "authz_share": (
        4,
        "cef82a8a46ccc54df6706f364bc263505969e0be826555d402d792eaf28512b4",
    ),
    "authz_team_member": (
        3,
        "bb30158ea251fed3aec673f38abd487359a4f62d5c10393695d325617476a3cf",
    ),
    "catalog_policy_rule": (
        5,
        "c96f1c622cd99e032b65bff16734890316a960187ba32a96264adc2ff34da0f1",
    ),
    "deployment": (
        4,
        "f62b47a2a854c0f4596407b1efb50668663a3e223804358128bc89d892174c5a",
    ),
    "deployment_provider_account": (
        3,
        "7bae5d49dc72133fbb97f7a8abee6b543ebbd89b66fb4fbff2c3006dd8b991a9",
    ),
    "file": (3, "51f60fbc9f89093b61f9551bc34cf39e214a04832bf449f486d34315f6538376"),
    "flow": (5, "b3a68403535f9c5d9d80f9710a4e65b78db20f0da6f3f4b234685875ba3aaaf1"),
    "flow_version": (
        4,
        "ba13052c953291c8f58859125e8f7165151b625bd49fee36d9934bcd73f28877",
    ),
    "flow_version_deployment_attachment": (
        4,
        "ac72f14c5c199156a2e3ba77fe14aae952d64b7b43ad2f61c153e016d1bd1488",
    ),
    "folder": (3, "eacf63f4a06e5e876e5535ab9500b4116ddeaa09dcfa3718d687b1d05b5e4761"),
    "ingestion_run": (
        2,
        "af36271d0a012a07a5d9a0e0f050915d3cd409264d842d59ee463b2cd0db4e66",
    ),
    "knowledge_base": (
        3,
        "1040ff69d2963cf105a9427f4f1dec8d62e0f183afb6df56e6595aadc9d95b18",
    ),
    "mcp_server": (
        2,
        "9eac313cd367e6de968b54fea8bc747562782a0519800b1091615f20ba48f2e8",
    ),
    "memory_base_preprocessing_output": (
        2,
        "48f3479ea65ec481e149736b0516f620d1ef1db5e49caa723ea7b172ead02cdc",
    ),
    "memory_base_session": (
        2,
        "1fd10e0a373b74a161f0a53121385cde22e268e196813ff3805e2c03ea2e7caa",
    ),
    "memory_base_workflow_run": (
        4,
        "db0dd9d186f5c0f6ddcf98a4e81de5f9fb0e01c63d80530c3947d0eb68aecc2f",
    ),
    "message_ingestion_record": (
        4,
        "22e9e8e94abaccafe9a3bac6a9083716ee0f16ac1fd87697b4e390948d909eab",
    ),
    "model_provider_policy": (
        2,
        "97663f4724e83cb9f499d93941c3c5e2b0ddc72928ecebf4d3de26ab8d3fbe84",
    ),
    "policy_bundle_active": (
        2,
        "1a02bf0b6b1c52ae858964c17c1b26bbe3226bb5f441f76262c09215dd002b0f",
    ),
    "policy_bundle_revision": (
        3,
        "24784a86b73f0a87c1120f8bfab884d7605fcfca476496e60e9620848d0e2aaa",
    ),
    "span": (2, "091fcd14d596a3eda90e81081784976d82718cf908458a9f72ecbdda4e7d6431"),
    "sso_config": (
        5,
        "d398f7c41ea1c585e925ae3955b1973dae6d30bd026cc4715e8db3d82d229cc0",
    ),
    "trace": (2, "f949eebbafb3bbf36e5b4380820373680f7e55f65c837847ed96f86d7118d016"),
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
