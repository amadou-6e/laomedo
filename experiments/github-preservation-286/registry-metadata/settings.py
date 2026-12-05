"""Fixed R0 protocol and security values; single owner, never configurable."""

REPOSITORY = "library/python"
REFERENCE_LABEL = (
    "python:3.12.12-slim-bookworm"
    "@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301"
)
ROOT_DIGEST = "sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301"
SHA256_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"

AUTH_HOST = "auth.docker.io"
REGISTRY_HOST = "registry-1.docker.io"
CDN_HOST = "production.cloudfront.docker.com"
AUTH_PATH = (
    "/token?service=registry.docker.io" "&scope=repository%3Alibrary%2Fpython%3Apull"
)
MANIFEST_PATH_PREFIX = "/v2/library/python/manifests/"
BLOB_PATH_PREFIX = "/v2/library/python/blobs/"
HTTPS_PORT = 443
USER_AGENT = "laomedo-r0-registry-metadata/1"

OS = "linux"
ARCHITECTURE = "amd64"

TOKEN_BODY_MAX = 64 * 1024
METADATA_BODY_MAX = 2 * 1024 * 1024
READ_CHUNK = 64 * 1024
# Checked before int() so oversized headers refuse with a fixed code; covers every body bound.
CONTENT_LENGTH_DIGITS_MAX = 16
TOKEN_LENGTH_MAX = 8192
REQUEST_COUNT_MAX = 8
TOTAL_BUDGET_SECONDS = 120.0
SOCKET_TIMEOUT_SECONDS = 10.0
INDEX_ENTRY_MAX = 64
LAYER_COUNT_MAX = 128
LAYER_SIZE_MAX = 1 << 36
SCHEMA_VERSION = 2
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

TOKEN_CONTENT_TYPES = frozenset({"application/json"})
INDEX_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    }
)
MANIFEST_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    }
)
CONFIG_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.config.v1+json",
        "application/vnd.docker.container.image.v1+json",
    }
)
# Ordinary distributable layers only; recorded as descriptors, never processed.
LAYER_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.layer.v1.tar",
        "application/vnd.oci.image.layer.v1.tar+gzip",
        "application/vnd.oci.image.layer.v1.tar+zstd",
        "application/vnd.docker.image.rootfs.diff.tar.gzip",
    }
)

DESCRIPTOR_KEYS = frozenset(
    {
        "mediaType",
        "digest",
        "size",
        "platform",
        "annotations",
        "urls",
        "artifactType",
        "data",
    }
)
PLATFORM_KEYS = frozenset(
    {"architecture", "os", "os.version", "os.features", "variant", "features"}
)
INDEX_KEYS = frozenset(
    {
        "schemaVersion",
        "mediaType",
        "manifests",
        "annotations",
        "subject",
        "artifactType",
    }
)
MANIFEST_KEYS = frozenset(
    {
        "schemaVersion",
        "mediaType",
        "config",
        "layers",
        "annotations",
        "subject",
        "artifactType",
    }
)
ROOTFS_KEYS = frozenset({"type", "diff_ids"})

# Outer probe values, used only after the parent's source binding succeeds. The
# bootstrap scope keys and the five source basenames are owned by RegistryProbe.
PROBE_DEADLINE_SECONDS = 120.0
PROBE_REAP_SECONDS = 10.0
PROBE_STDOUT_MAX = 9 * 1024 * 1024
PROBE_RECORD_SCHEMA_VERSION = 1
PROBE_CHILD_EXIT_VERIFIED = 0
PROBE_CHILD_EXIT_REFUSED = 3
PROBE_CHILD_EXIT_FAILED = 4
PROBE_CHILD_FAILURE_CODE = "probe_child_unexpected"
# Fixed child program; argv[1] is the verified source copy, argv[2] the bound
# dependency directory. Paths are never interpolated into this source.
PROBE_CHILD_SOURCE = (
    "import sys; sys.path.append(sys.argv[2]); sys.path.insert(0, sys.argv[1]); "
    "import probe; raise SystemExit(probe.ProbeChild.run())"
)
# Fixed, non-credential control; set in the parent before model imports and in
# the fresh child environment, never inherited.
PYDANTIC_PLUGINS_VARIABLE = "PYDANTIC_DISABLE_PLUGINS"
PYDANTIC_PLUGINS_DISABLED = "__all__"
# OS essentials read individually by name on Windows; nothing else is inherited.
PROBE_WINDOWS_VARIABLES = ("SYSTEMROOT", "WINDIR")
WINDOWS_DIRECTORY_PATTERN = r'^[A-Za-z]:\\[^;%"\x00-\x1f]*$'
GIT_COMMIT_PATTERN = r"^[0-9a-f]{40}$"
SHA256_HEX_PATTERN = r"^[0-9a-f]{64}$"
UTC_SECONDS_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"
