"""Fixed offline-maintenance protocol names; no environment configuration."""

PENDING_NAME = "maintenance-pending.json"
ABANDONED_INTENT_NAME = "abandoned-intent.json"
RELEASED_INTENT_NAME = "released-intent.json"
DIRECTORY_NAME = "maintenance"
JOURNAL_NAME = "journal.json"
MAX_RECORD_BYTES = 4096
BACKUP_CHUNK_BYTES = 1024 * 1024
SNAPSHOT_SCHEMA = "source_snapshot"
BACKUP_NAME = "backup.db"
IDENTITY_STAGE_NAME = "identity-stage.db"
OPERATIONS_STAGE_NAME = "operations-stage.db"
PREPARATION_MANIFEST_NAME = "prepared.json"
PREPARATION_ORIGIN_NAME = "preparation-origin.json"
ORIGINAL_PROFILE_MARKER_NAME = "original-profile-marker.json"
SIDECAR_MANIFEST_NAME = "sidecars.json"
GUARD_RELEASE_INTENT_NAME = "guard-release.json"
WINDOWS_OPEN_REPARSE_POINT = 0x00200000
WINDOWS_FILE_RENAME_INFO_CLASS = 3
LEGACY_INSPECTION_MAX_BYTES = 64 * 1024 * 1024
MAX_NATIVE_TEXT_BUILD_CHARS = 512 * 1024
NATIVE_TEXT_RENDERER_VERSION = "6.0.3"

# Installation inspection: pinned native source and its single migration head.
NATIVE_SOURCE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
NATIVE_MIGRATION_HEAD = "386662af02e9"
NATIVE_CATALOG_SHA256 = (
    "4b26598da1dbbe3515e52ab367a06999bd4bded7912be3f8365d9242de2676d5"
)
NATIVE_CATALOG_BYTES = 69091
NATIVE_GRAPH_TEMPLATES_BYTES = 122675
NATIVE_GRAPH_TEMPLATES_SHA256 = (
    "08463bc7732f6cd7fd2bff6c2af34e0378b40df10f078710e8f34215540f64db"
)
NATIVE_GRAPH_SQL_BYTES = 22715
NATIVE_GRAPH_SQL_SHA256 = (
    "25bbe19c913e0341915c6ed065e5f18196c59e85ec21909fc72312949b9a1584"
)
NATIVE_MESSAGE_SQL_BYTES = 4748
NATIVE_MESSAGE_SQL_SHA256 = (
    "4e835255570fac0974157ed92047777756455d26c49551cd3c358dae7e81855d"
)
VERSION_TABLE = "alembic_version"
VERSION_COLUMN = "version_num"
PROJECT_TABLE = "folder"
PROJECT_AUTH_COLUMN = "auth_settings"
SEQUENCE_TABLE = "sqlite_sequence"
AUTOINDEX_PREFIX = "sqlite_autoindex_"
RESERVED_PREFIX = "sqlite_"
IDENTIFIER_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
MAX_ROW_COUNT = (1 << 63) - 1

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
