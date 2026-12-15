"""Fixed wheel-builder facts and bounds; single owner, never configurable."""

# Public R2 inputs: (role, filename, name, version, sha256, size, hash_root).
LOG_DRIVER = "none"

INPUT_PINS = (
    (
        "sdist",
        "cuid-0.4.tar.gz",
        "cuid",
        "0.4",
        "74eaba154916a2240405c3631acee708c263ef8fa05a86820b87d0f59f84e978",
        4986,
        "native_lock",
    ),
    (
        "sdist",
        "ibm_cos_sdk-2.14.3.tar.gz",
        "ibm-cos-sdk",
        "2.14.3",
        "643b6f2aa1683adad7f432df23407d11ae5adb9d9ad01214115bee77dc64364a",
        58831,
        "native_lock",
    ),
    (
        "sdist",
        "ibm_cos_sdk_core-2.14.3.tar.gz",
        "ibm-cos-sdk-core",
        "2.14.3",
        "85dee7790c92e8db69bf39dae4c02cac211e3c1d81bb86e64fa2d1e929674623",
        1103637,
        "native_lock",
    ),
    (
        "sdist",
        "ibm_cos_sdk_s3transfer-2.14.3.tar.gz",
        "ibm-cos-sdk-s3transfer",
        "2.14.3",
        "2251ebfc4a46144401e431f4a5d9f04c262a0d6f95c88a8e71071da056e55f72",
        139594,
        "native_lock",
    ),
    (
        "backend",
        "packaging-24.2-py3-none-any.whl",
        "packaging",
        "24.2",
        "09abb1bccd265c01f4a3aa3f7a7db064b36514d2cba19a2f694fe6150451a759",
        65451,
        "native_lock",
    ),
    (
        "backend",
        "pluggy-1.6.0-py3-none-any.whl",
        "pluggy",
        "1.6.0",
        "e920276dd6813095e9377c0bc5566d94c932c33b27a3e3945d8389c374dd4746",
        20538,
        "native_lock",
    ),
    (
        "backend",
        "setuptools-83.0.0-py3-none-any.whl",
        "setuptools",
        "83.0.0",
        "29b23c360f22f414dc7336bb39178cc7bcbf6021ed2733cde173f09dba19abb3",
        1008090,
        "native_lock",
    ),
    (
        "backend",
        "wheel-0.47.0-py3-none-any.whl",
        "wheel",
        "0.47.0",
        "212281cab4dff978f6cedd499cd893e1f620791ca6ff7107cf270781e587eced",
        32218,
        "native_lock",
    ),
    (
        "backend",
        "hatchling-1.27.0-py3-none-any.whl",
        "hatchling",
        "1.27.0",
        "d3a2f3567c4f926ea39849cdf924c7e99e6686c9c8e288ae1037c8fa2a5d937b",
        75794,
        "pypi_https_metadata",
    ),
    (
        "backend",
        "pathspec-0.12.1-py3-none-any.whl",
        "pathspec",
        "0.12.1",
        "a0d503e138a4c123b27490a4f7beda6a01c6f288df0e4a8b79c7eb0dc7b4cc08",
        31191,
        "pypi_https_metadata",
    ),
    (
        "backend",
        "trove_classifiers-2026.9.21.13-py3-none-any.whl",
        "trove-classifiers",
        "2026.9.21.13",
        "8b1ff4f9c191b1040b71c37f1e445ab99732911e3cd91de52838453a854d7a17",
        14232,
        "pypi_https_metadata",
    ),
)

# Git exports (verified manifests inside this checkout's .local).
NATIVE_REVISION = "fec71dca901949c09ed4d63315804337cd2eb13d"
NATIVE_FILE_COUNT = 2322
NATIVE_TOTAL_BYTES = 46421892
NATIVE_LOCK_PATH = "uv.lock"
NATIVE_LOCK_SHA256 = "05a1b07666e3342047587c8bf0badb42ac46ec2680b56da9ca9a65da03b941f8"
NATIVE_SELECTED_PREFIXES = ("src/sdk/", "src/lfx/", "src/backend/base/")
CORE_REVISION = "fc216dd7de80e70af068c634cabfc8f60c8a7e7a"
CORE_FILE_COUNT = 634
CORE_TOTAL_BYTES = 3561180
SOURCE_MODES = frozenset({"100644", "100755"})

# The eight wheels: (key, kind, input, distribution, version).
# kind "sdist": input is the sdist filename. kind "source": input is the
# transfer-relative project directory (copied to /out/work/<key> in the child).
BUILD_TARGETS = (
    ("cuid", "sdist", "cuid-0.4.tar.gz", "cuid", "0.4"),
    (
        "ibm-cos-sdk-core",
        "sdist",
        "ibm_cos_sdk_core-2.14.3.tar.gz",
        "ibm-cos-sdk-core",
        "2.14.3",
    ),
    (
        "ibm-cos-sdk-s3transfer",
        "sdist",
        "ibm_cos_sdk_s3transfer-2.14.3.tar.gz",
        "ibm-cos-sdk-s3transfer",
        "2.14.3",
    ),
    ("ibm-cos-sdk", "sdist", "ibm_cos_sdk-2.14.3.tar.gz", "ibm-cos-sdk", "2.14.3"),
    ("langflow-sdk", "source", "native/src/sdk", "langflow-sdk", "0.4.0"),
    ("lfx", "source", "native/src/lfx", "lfx", "1.12.3"),
    ("langflow-base", "source", "native/src/backend/base", "langflow-base", "1.12.3"),
    ("laomedo", "source", "core", "laomedo", "0.1.0"),
)
WHEEL_TAGS = ("py3-none-any", "py2.py3-none-any")
BUILD_STEPS = ("venv", "backends", "backend-check", "closure") + tuple(
    f"wheel-{target[0]}" for target in BUILD_TARGETS
)

# Container and transfer bounds (experiment-local, not normal-runner caps).
NAME_PREFIX = "native-builder-"
LABEL_KEY = "laomedo.native-builder"
CONTAINER_NAME_PATTERN = r"^native-builder-[0-9a-f]{32}$"
CONTAINER_USER = "65532:65532"
ENTRYPOINT = "/usr/local/bin/python"
TMPFS_TARGET = "/out"
TMPFS_OPTIONS = "rw,nosuid,nodev,noexec,size=1g,mode=1777"
PIDS_LIMIT = 64
MEMORY_BYTES = 2 * 1024 * 1024 * 1024
NANO_CPUS = 2_000_000_000
SOURCE_DATE_EPOCH = "315532800"
TRANSFER_BYTES_MAX = 256 * 1024 * 1024
OUTPUT_BYTES_MAX = 512 * 1024 * 1024
OUTPUT_MEMBERS_MAX = 64
WHEEL_BYTES_MAX = 128 * 1024 * 1024
WHEEL_MEMBERS_MAX = 50_000
WHEEL_METADATA_BYTES_MAX = 1024 * 1024
LOG_TAIL_BYTES = 64 * 1024
RECEIPT_BYTES_MAX = 256 * 1024
MANIFEST_BYTES_MAX = 16 * 1024 * 1024
RUN_TIMEOUT_SECONDS = 1800.0
STEP_TIMEOUT_SECONDS = 600
FEED_WAIT_SECONDS = 5.0
CHUNK_BYTES = 1024 * 1024
RECEIPT_SCHEMA_VERSION = 1

BUILD_TIMEOUT_SECONDS = 600.0
BUILD_LOG_BYTES_MAX = 16 * 1024 * 1024
IMAGE_ID_PATTERN = r"^sha256:[0-9a-f]{64}$"

# Derived read-only input image: COPY-only, no RUN, no `# syntax` (builtin
# frontend), FROM the exact pinned base. Every transferred file lands under
# the read-only rootfs `/in`, owned by root and unwritable by 65532.
INPUT_ROOT = "/in"
COPY_DIRECTORIES = ("builder", "backend", "sdist", "native", "core")
DOCKERFILE_NAME = "Dockerfile"
DOCKERFILE = (
    "FROM library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301\n"
    + "".join(f"COPY {name} /in/{name}\n" for name in COPY_DIRECTORIES)
)
# Each COPY adds exactly one layer on top of the R0 diff IDs.
DERIVED_LAYER_COUNT = len(COPY_DIRECTORIES)
DERIVED_IMAGE_TEMPLATE = (
    '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}},'
    '"diff_ids":{{json .RootFS.Layers}},'
    '"volumes_present":{{if index .Config "Volumes"}}true{{else}}false{{end}}}'
)

# Fixed in-container bootstrap (the container Cmd, verified by inspect): the
# child and its errors module are imported from the read-only image `/in`.
BOOTSTRAP = """\
import sys
sys.path.insert(0, "/in")
from builder.child import BuilderChild
raise SystemExit(BuilderChild().run())
"""
COMMAND = ("-I", "-B", "-c", BOOTSTRAP)

# Container inspect projection; NAME_TOKEN is replaced by the generated name.
# `container inspect` uses the JSON-map `.Id` on the observed Docker 27 client.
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
    '"laomedo.native-builder") "@NAME@"}}true{{else}}false{{end}}'
    "{{else}}false{{end}}}"
)
