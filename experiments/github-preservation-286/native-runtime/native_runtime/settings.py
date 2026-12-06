"""Fixed runtime-preparation facts and bounds; single owner, never configurable."""

BASE_ARCHIVE_SHA256 = "5a6ec7135ddab8298eca6bcb370b4304d03591415c705afa41872d9ef53ad10e"
BASE_ARCHIVE_BYTES = 125586944
PREFIX = "usr/local/"
SITE = "usr/local/lib/python3.12/site-packages"
PIP_DIST_INFO = "pip-25.0.1.dist-info"
PIP_SET = "pip==25.0.1"
UNOWNED_SET = "unowned"
RECORD_BYTES_MAX = 4 * 1024 * 1024

HARNESS_FILE_BYTES_MAX = 4 * 1024 * 1024
HARNESS_PREFIX = "catalog/"

NATIVE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
PYTHON_VERSION = "3.12.12"
SQLITE_VERSION = "3.40.1"
DOCUMENT_BYTES_MAX = 16 * 1024 * 1024

DOCKERFILE_NAME = "Dockerfile"
DOCKERFILE = (
    "FROM library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301\n"
    'RUN ["/usr/local/bin/python", "-I", "-B", "-m", "pip", "--disable-pip-version-check", "uninstall", "--yes", "pip"]\n'
    "COPY prefix /usr/local\n"
    "COPY catalog /opt/native-catalog/catalog\n"
)
DERIVED_LAYER_COUNT = 3
INSTALL_MODE = 0o755
HARNESS_MODE = 0o644
CONTEXT_BYTES_MAX = 2 * 1024 * 1024 * 1024
CONTEXT_MEMBERS_MAX = 400_000
CONTEXT_MEMBER_BYTES_MAX = 512 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
RECEIPT_SCHEMA_VERSION = 1
