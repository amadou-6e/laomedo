"""Fixed R1B facts and bounds; single owner, never configurable."""

REFERENCE = "library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301"
PINNED_DIGEST = (
    "sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301"
)
# Qualified containerd store rule: the image Id is the root/platform-manifest digest.
IMAGE_ID = PINNED_DIGEST
R0_DIFF_IDS = (
    "sha256:9eb9a78eeb101ab215acf43ffb2a709d5fca9ca2a22178564c7ee5cc30774c60",
    "sha256:9a0912b10e7336b5032c96abfaaad92f0fba6c03cbb315ea5f9ff37442520911",
    "sha256:78a4eeeff9630145665d0439c75b49eb0fb4ae92de07a5fa541365d8587ac5aa",
    "sha256:1f6b48d1b8f31d448ca0c4f981b51eaec48e38809d015e7d941534aa12c452b6",
)
PLATFORM = "linux/amd64"
IMAGE_OS = "linux"
IMAGE_ARCHITECTURE = "amd64"

CLIENT_SHA256 = "f5de6066365d0d94ef6d92a044f93d96f20e247430707334ae603eb89f23aae1"
DOCKER_HOST = "npipe:////./pipe/docker_engine"
SERVER_VERSION = "27.3.1"
ENGINE_OS_TYPE = "linux"
ENGINE_ARCHITECTURE = "x86_64"
STORAGE_DRIVER = "overlayfs"
DRIVER_TYPE = ("driver-type", "io.containerd.snapshotter.v1")

NAME_PREFIX = "base-export-"
LABEL_KEY = "laomedo.base-export"
CONTAINER_USER = "65532:65532"
ENTRYPOINT = "/nonexistent"
NEVER_STARTED = "0001-01-01T00:00:00Z"

QUERY_TIMEOUT_SECONDS = 30.0
CREATE_TIMEOUT_SECONDS = 60.0
EXPORT_TIMEOUT_SECONDS = 180.0
REMOVE_TIMEOUT_SECONDS = 30.0
KILL_WAIT_SECONDS = 5.0
QUERY_OUTPUT_MAX = 64 * 1024
EXPORT_BYTES_MAX = 1024 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
RECEIPT_SCHEMA_VERSION = 1

WINDOWS_VARIABLES = ("SYSTEMROOT", "WINDIR")
WINDOWS_DIRECTORY_PATTERN = r'^[A-Za-z]:\\[^;%"\x00-\x1f]*$'
SHA256_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"
SHA256_HEX_PATTERN = r"^[0-9a-f]{64}$"
CONTAINER_ID_PATTERN = r"^[0-9a-f]{64}$"
CONTAINER_NAME_PATTERN = r"^base-export-[0-9a-f]{32}$"
# Values compared inside Go templates; no quotes, braces or whitespace.
TEMPLATE_VALUE_PATTERN = r"^[A-Za-z0-9._:/,-]{0,255}$"
