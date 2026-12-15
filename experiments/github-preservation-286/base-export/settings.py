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

CLIENT_SHA256 = "41fe25a6707bb5e1c0ce19315cd7c9ada6e3cafd8db135f9d283d4888dcb58d5"
DOCKER_HOST = "npipe:////./pipe/docker_engine"
SERVER_VERSION = "29.10.1"
ENGINE_OS_TYPE = "linux"
ENGINE_ARCHITECTURE = "x86_64"
STORAGE_DRIVER = "overlayfs"

# Exact reviewed and executed Phase A templates (R1A operator), unchanged.
ENGINE_TEMPLATE = (
    '{"server_version":{{json .ServerVersion}},"os":{{json .OSType}},'
    '"architecture":{{json .Architecture}},"storage_driver":{{json .Driver}},'
    '"docker_desktop":{{if eq .OperatingSystem "Docker Desktop"}}true{{else}}false{{end}},'
    '"containerd_snapshotter":{{$matched := false}}{{range .DriverStatus}}'
    '{{if and (eq (index . 0) "driver-type") (eq (index . 1) "io.containerd.snapshotter.v1")}}'
    "{{$matched = true}}{{end}}{{end}}{{$matched}},"
    '"http_proxy_known":{{if or (eq .HTTPProxy "http.docker.internal:3128") '
    '(eq .HTTPProxy "http://http.docker.internal:3128") (eq .HTTPProxy "")}}'
    "true{{else}}false{{end}},"
    '"https_proxy_known":{{if or (eq .HTTPSProxy "http.docker.internal:3128") '
    '(eq .HTTPSProxy "http://http.docker.internal:3128") (eq .HTTPSProxy "")}}'
    "true{{else}}false{{end}},"
    '"no_proxy_known":{{if or (eq .NoProxy "hubproxy.docker.internal") '
    '(eq .NoProxy "localhost,127.0.0.1") (eq .NoProxy "")}}true{{else}}false{{end}},'
    '"mirror_present":{{if .RegistryConfig.Mirrors}}true{{else}}false{{end}}}'
)
IMAGE_TEMPLATE = (
    '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}},'
    '"diff_ids":{{json .RootFS.Layers}},'
    '"volumes_present":{{if index .Config "Volumes"}}true{{else}}false{{end}},'
    '"pinned_digest_present":{{$matched := false}}{{range .RepoDigests}}'
    '{{if or (eq . "python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301") '
    '(eq . "library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301") '
    '(eq . "docker.io/library/python@sha256:2986c55feb36e6cae00fa1fefb454283e4b33f35e75ff8bdd123b134130be301")}}'
    "{{$matched = true}}{{end}}{{end}}{{$matched}}}"
)
# Fixed-engine container projection; collections use null-safe if predicates.
# NAME_TOKEN is replaced by the validated generated container name only.
NAME_TOKEN = "@NAME@"
CONTAINER_TEMPLATE = (
    '{"id":{{json .ID}},"name":{{json .Name}},"image":{{json .Image}},'
    '"status":{{json .State.Status}},"running":{{json .State.Running}},'
    '"started_at":{{json .State.StartedAt}},'
    '"network":{{json .HostConfig.NetworkMode}},'
    '"mounts_present":{{if .Mounts}}true{{else}}false{{end}},'
    '"binds_present":{{if .HostConfig.Binds}}true{{else}}false{{end}},'
    '"tmpfs_present":{{if .HostConfig.Tmpfs}}true{{else}}false{{end}},'
    '"ports_present":{{if .HostConfig.PortBindings}}true{{else}}false{{end}},'
    '"devices_present":{{if .HostConfig.Devices}}true{{else}}false{{end}},'
    '"cap_add_present":{{if .HostConfig.CapAdd}}true{{else}}false{{end}},'
    '"privileged":{{json .HostConfig.Privileged}},'
    '"read_only":{{json .HostConfig.ReadonlyRootfs}},"user":{{json .Config.User}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},'
    '"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"entrypoint":{{json .Config.Entrypoint}},'
    '"own_label":{{if .Config.Labels}}{{if eq (index .Config.Labels "laomedo.base-export") '
    '"@NAME@"}}true{{else}}false{{end}}{{else}}false{{end}}}'
)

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
