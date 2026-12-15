"""Fixed native-install facts and bounds; single owner, never configurable."""

# Lineage identities (the caller's pinned document SHAs are the roots).
LOCK_SHA256 = "05a1b07666e3342047587c8bf0badb42ac46ec2680b56da9ca9a65da03b941f8"
NATIVE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
CORE_REVISION = "fc216dd7de80e70af068c634cabfc8f60c8a7e7a"
# Integrated descriptor (coordinator assembly of native lock + core pins).
STATE_STATUS = "assembled_hash_verified"
STATE_MODE = "IntegratedWheels"
# Core source pins (fc216 pyproject.toml); no core uv.lock exists.
CORE_REQUIREMENTS_SHA256 = (
    "35725143a7a1135be32be8151ac136fdffd04af0cd38781f454c51d4e08b268b"
)
CORE_METADATA_PINS = {"pyjwt": "2.15.1", "truststore": "0.10.4"}
CORE_METADATA_SOURCE = "https://pypi.org/pypi/{name}/{version}/json"
LOCKED_WHEEL_COUNT = 328
BUILT_WHEEL_COUNT = 8
CLOSURE_COUNT = LOCKED_WHEEL_COUNT + BUILT_WHEEL_COUNT
STATE_NAME = "result.json"
DOCUMENT_BYTES_MAX = 16 * 1024 * 1024
WHEEL_FILE_BYTES_MAX = 64 * 1024 * 1024

# Container identity and limits.
NAME_PREFIX = "native-install-"
LABEL_KEY = "laomedo.native-install"
CONTAINER_NAME_PATTERN = r"^native-install-[0-9a-f]{32}$"
CONTAINER_USER = "65532:65532"
ENTRYPOINT = "/usr/local/bin/python"
TMPFS_TARGET = "/out"
TMPFS_OPTIONS = "rw,nosuid,nodev,noexec,size=3g,mode=1777"
PIDS_LIMIT = 64
MEMORY_BYTES = 4 * 1024 * 1024 * 1024
NANO_CPUS = 2_000_000_000
IMAGE_ID_PATTERN = r"^sha256:[0-9a-f]{64}$"

# Derived read-only input image: COPY-only, no RUN, no `# syntax`.
DOCKERFILE_NAME = "Dockerfile"
COPY_ENTRIES = ("native_install", "wheels", "requirements.txt", "plan.json")
DOCKERFILE = (
    "FROM library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301\n"
    + "".join(f"COPY {name} /in/{name}\n" for name in COPY_ENTRIES)
)
DERIVED_LAYER_COUNT = len(COPY_ENTRIES)
CHILD_FILES = ("__init__.py", "child.py", "errors.py")
CHILD_FILE_BYTES_MAX = 1024 * 1024
IMAGE_TEMPLATE = (
    '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}},'
    '"diff_ids":{{json .RootFS.Layers}},'
    '"volumes_present":{{if index .Config "Volumes"}}true{{else}}false{{end}}}'
)

BOOTSTRAP = """\
import sys
sys.path.insert(0, "/in")
from native_install.child import InstallChild
raise SystemExit(InstallChild().run())
"""
COMMAND = ("-I", "-B", "-c", BOOTSTRAP)

# Container inspect projection; `.Id` is what this daemon renders (observed).
NAME_TOKEN = "@NAME@"
CONTAINER_TEMPLATE = (
    '{"id":{{json .Id}},"name":{{json .Name}},"image":{{json .Image}},'
    '"status":{{json .State.Status}},"running":{{json .State.Running}},'
    '"started_at":{{json .State.StartedAt}},'
    '"network":{{json .HostConfig.NetworkMode}},'
    '"log_driver":{{json .HostConfig.LogConfig.Type}},'
    '"mounts_present":{{if .Mounts}}true{{else}}false{{end}},'
    '"binds_present":{{if .HostConfig.Binds}}true{{else}}false{{end}},'
    '"ports_present":{{if .HostConfig.PortBindings}}true{{else}}false{{end}},'
    '"devices_present":{{if .HostConfig.Devices}}true{{else}}false{{end}},'
    '"cap_add_present":{{if .HostConfig.CapAdd}}true{{else}}false{{end}},'
    '"privileged":{{json .HostConfig.Privileged}},'
    '"read_only":{{json .HostConfig.ReadonlyRootfs}},"user":{{json .Config.User}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},'
    '"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"pids_limit":{{json .HostConfig.PidsLimit}},'
    '"memory":{{json .HostConfig.Memory}},'
    '"memory_swap":{{json .HostConfig.MemorySwap}},'
    '"nano_cpus":{{json .HostConfig.NanoCpus}},'
    '"tmpfs":{{json .HostConfig.Tmpfs}},'
    '"working_dir":{{json .Config.WorkingDir}},'
    '"entrypoint":{{json .Config.Entrypoint}},"cmd":{{json .Config.Cmd}},'
    '"open_stdin":{{json .Config.OpenStdin}},"tty":{{json .Config.Tty}},'
    '"own_label":{{if .Config.Labels}}{{if eq (index .Config.Labels '
    '"laomedo.native-install") "@NAME@"}}true{{else}}false{{end}}'
    "{{else}}false{{end}}}"
)

# Output frame: magic, three length-prefixed control sections, install tar to EOF.
FRAME_MAGIC = b"LAOMEDO-NATIVE-INSTALL-1\n"
FRAME_SECTIONS = ("receipt.json", "schemes.json", "logs.json")
FRAME_LENGTH_BYTES = 8
SECTION_BYTES_MAX = 4 * 1024 * 1024
INSTALL_TAR_BYTES_MAX = 2 * 1024 * 1024 * 1024
OUTPUT_BYTES_MAX = INSTALL_TAR_BYTES_MAX + 16 * 1024 * 1024

# Expected pip schemes, relative to the /usr/local prefix.
SITE_PACKAGES = "lib/python3.12/site-packages"
SCRIPTS_DIR = "bin"
HEADERS_PREFIX = "include/python3.12/"
WHEELS_URL_PREFIX = "file:///in/wheels/"
PIP_VERSION = "25.0.1"

# Bounds and timing.
CONTEXT_BYTES_MAX = 1536 * 1024 * 1024
BUILD_TIMEOUT_SECONDS = 900.0
BUILD_LOG_BYTES_MAX = 16 * 1024 * 1024
RUN_TIMEOUT_SECONDS = 1800.0
STEP_TIMEOUT_SECONDS = 900
QUERY_TIMEOUT_SECONDS = 30.0
CREATE_TIMEOUT_SECONDS = 60.0
REMOVE_TIMEOUT_SECONDS = 30.0
CHUNK_BYTES = 1024 * 1024
RECEIPT_SCHEMA_VERSION = 1
