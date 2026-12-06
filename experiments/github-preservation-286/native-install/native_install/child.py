"""In-container offline installer. Stdlib only; runs ONLY inside the hardened container.

Imported from the read-only `/in` by the fixed bootstrap. Classes only, no
module-level effects. stdout carries only the output frame; every subprocess
writes to `/out/logs`. No dependency checking here: pip's own selection is
judged on the host; `pip check` belongs to the later assembled runtime.
"""

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

from native_install.errors import InstallChildStop


class InstallChild:
    """Verify /in, run pip dry-run then install, query schemes, emit the frame."""

    INPUT = Path("/in")
    OUT = Path("/out")
    ROOT = Path("/out/root")
    PREFIX = Path("/out/root/usr/local")
    LOGS = Path("/out/logs")
    HOME = Path("/out/home")
    TEMP = Path("/out/tmp")
    REPORT = Path("/out/report.json")
    SCHEMES_RAW = Path("/out/schemes-raw.json")
    PYTHON = "/usr/local/bin/python"
    BASE_PREFIX = "/usr/local"
    PLAN = "plan.json"
    LOG_TAIL = 64 * 1024
    MAGIC = b"LAOMEDO-NATIVE-INSTALL-1\n"
    SHARED = (
        "--no-index",
        "--find-links",
        "/in/wheels",
        "--require-hashes",
        "--no-deps",
        "-r",
        "/in/requirements.txt",
        "--ignore-installed",
        "--root",
        "/out/root",
        "--no-compile",
    )
    SCHEMES = """\
import json, sys
from pip._internal.locations import get_scheme
names = json.load(open(sys.argv[1], encoding="utf-8"))["names"]
result = {}
for name in names:
    scheme = get_scheme(name)
    result[name] = {key: getattr(scheme, key) for key in ("purelib", "platlib", "headers", "scripts", "data")}
json.dump(result, sys.stdout, sort_keys=True)
"""

    def __init__(self) -> None:
        """Start an empty record; no I/O."""
        self.steps: list[dict] = []
        self.schemes: dict = {}
        self.files: list[str] = []

    def run(self) -> int:
        """Run once; always emit the frame; exit 0 only when installed."""
        reason = None
        try:
            if sys.platform != "linux" or os.getuid() != 65532 or os.listdir(self.OUT):
                raise InstallChildStop("plan_invalid")
            plan = self.load_plan()
            self.verify_inputs(plan)
            self.prepare()
            environment = self.environment()
            timeout = plan["step_timeout"]
            self.step(
                "select",
                [
                    self.PYTHON,
                    "-I",
                    "-m",
                    "pip",
                    "install",
                    "--dry-run",
                    "--report",
                    str(self.REPORT),
                    *self.SHARED,
                ],
                environment,
                timeout,
            )
            self.step(
                "install",
                [self.PYTHON, "-I", "-m", "pip", "install", *self.SHARED],
                environment,
                timeout,
            )
            self.query_schemes(environment, timeout)
            self.files = self.tree()
        except InstallChildStop as stop:
            reason = stop.reason
        except Exception:
            reason = "unexpected_failure"
        self.emit(reason)
        return 0 if reason is None else 2

    def load_plan(self) -> dict:
        """Load the transferred plan (the host is its root of trust)."""
        try:
            plan = json.loads(Path(self.INPUT, self.PLAN).read_text(encoding="utf-8"))
            if plan["schema_version"] != 1 or not plan["names"] or not plan["files"]:
                raise ValueError("plan")
            return plan
        except (OSError, ValueError, KeyError, TypeError):
            raise InstallChildStop("plan_invalid") from None

    def verify_inputs(self, plan: dict) -> None:
        """The /in tree equals the plan's files exactly, by SHA-256; no links."""
        found = {}
        for current, directories, names in os.walk(self.INPUT, followlinks=False):
            for name in directories + names:
                if Path(current, name).is_symlink():
                    raise InstallChildStop("input_mismatch")
            for name in names:
                path = Path(current, name)
                relative = path.relative_to(self.INPUT).as_posix()
                if relative == self.PLAN:
                    continue
                digest = hashlib.sha256()
                with open(path, "rb") as handle:
                    while chunk := handle.read(1024 * 1024):
                        digest.update(chunk)
                found[relative] = digest.hexdigest()
        if found != plan["files"]:
            raise InstallChildStop("input_mismatch")

    def prepare(self) -> None:
        """Fresh owned directories on the tmpfs; an existing one refuses."""
        for path in (self.LOGS, self.HOME, self.TEMP, self.ROOT):
            path.mkdir(mode=0o700)

    def environment(self) -> dict[str, str]:
        """Fixed clean subprocess environment; nothing inherited."""
        return {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.HOME),
            "TMPDIR": str(self.TEMP),
            "LANG": "C.UTF-8",
            "PIP_CONFIG_FILE": "/dev/null",
            "PIP_NO_INPUT": "1",
            "PIP_NO_INDEX": "1",
            "PIP_NO_CACHE_DIR": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def step(self, name, argv, environment, timeout, stdout=None) -> None:
        """One bounded subprocess; output to its log; nonzero or timeout stops."""
        with open(Path(self.LOGS, f"{name}.log"), "xb") as log:
            try:
                result = subprocess.run(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout if stdout is not None else log,
                    stderr=log if stdout is not None else subprocess.STDOUT,
                    env=environment,
                    cwd=str(self.TEMP),
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                self.steps.append({"step": name, "exit_code": None, "timed_out": True})
                raise InstallChildStop("step_timeout") from None
        self.steps.append(
            {"step": name, "exit_code": result.returncode, "timed_out": False}
        )
        if result.returncode != 0:
            raise InstallChildStop("step_failed")

    def query_schemes(self, environment, timeout) -> None:
        """pip's own get_scheme per name, made relative to the /usr/local prefix."""
        with open(self.SCHEMES_RAW, "xb") as handle:
            self.step(
                "schemes",
                [
                    self.PYTHON,
                    "-I",
                    "-B",
                    "-c",
                    self.SCHEMES,
                    str(Path(self.INPUT, self.PLAN)),
                ],
                environment,
                timeout,
                stdout=handle,
            )
        try:
            raw = json.loads(self.SCHEMES_RAW.read_text(encoding="utf-8"))
            for name, scheme in raw.items():
                relative = {}
                for key, value in scheme.items():
                    if value == self.BASE_PREFIX:
                        relative[key] = ""
                    elif value.startswith(self.BASE_PREFIX + "/"):
                        relative[key] = value[len(self.BASE_PREFIX) + 1 :]
                    else:
                        raise ValueError("scheme outside prefix")
                self.schemes[name] = relative
        except (OSError, ValueError, AttributeError, TypeError):
            raise InstallChildStop("scheme_invalid") from None

    def tree(self) -> list[str]:
        """Regular files only, all under usr/local, USTAR-encodable, no pyc/direct_url."""
        files = []
        allowed = {"usr", "usr/local"}
        for current, directories, names in os.walk(self.ROOT, followlinks=False):
            for name in directories + names:
                path = Path(current, name)
                relative = path.relative_to(self.ROOT).as_posix()
                mode = os.lstat(path).st_mode
                if stat.S_ISDIR(mode):
                    if relative not in allowed and not relative.startswith(
                        "usr/local/"
                    ):
                        raise InstallChildStop("tree_unexpected")
                    continue
                if (
                    not stat.S_ISREG(mode)
                    or not relative.startswith("usr/local/")
                    or name.endswith(".pyc")
                    or name == "direct_url.json"
                    or "__pycache__" in relative.split("/")
                ):
                    raise InstallChildStop("tree_unexpected")
                try:
                    tarfile.TarInfo("root/" + relative).tobuf(
                        tarfile.USTAR_FORMAT, "utf-8", "strict"
                    )
                except (ValueError, UnicodeError):
                    raise InstallChildStop("tree_unexpected") from None
                files.append(relative)
        if not files or not self.REPORT.is_file():
            raise InstallChildStop("tree_unexpected")
        return sorted(files)

    def section(self, data: bytes) -> None:
        """One length-prefixed control section."""
        sys.stdout.buffer.write(len(data).to_bytes(8, "big"))
        sys.stdout.buffer.write(data)

    def emit(self, reason) -> None:
        """Frame: magic, receipt, schemes, log tails, then the install tar (success only)."""
        installed = reason is None
        receipt = {
            "schema_version": 1,
            "outcome": "installed" if installed else "failed",
            "reason": reason,
            "steps": self.steps,
            "file_count": len(self.files) if installed else 0,
        }
        logs = {}
        if self.LOGS.is_dir():
            for log in sorted(self.LOGS.iterdir()):
                with log.open("rb") as source:
                    source.seek(max(0, log.stat().st_size - self.LOG_TAIL))
                    tail = source.read(self.LOG_TAIL)
                logs[log.stem] = base64.b64encode(tail).decode("ascii")
        out = sys.stdout.buffer
        out.write(self.MAGIC)
        self.section(json.dumps(receipt, sort_keys=True).encode("utf-8"))
        self.section(
            json.dumps(self.schemes if installed else {}, sort_keys=True).encode(
                "utf-8"
            )
        )
        self.section(json.dumps(logs, sort_keys=True).encode("utf-8"))
        if installed:
            with tarfile.open(
                fileobj=out, mode="w|", format=tarfile.USTAR_FORMAT
            ) as archive:
                self.member(archive, "report.json", self.REPORT, 0o644)
                for relative in self.files:
                    path = Path(self.ROOT, relative)
                    executable = os.lstat(path).st_mode & 0o111
                    self.member(
                        archive,
                        "root/" + relative,
                        path,
                        0o755 if executable else 0o644,
                    )
        out.flush()

    @staticmethod
    def member(archive: tarfile.TarFile, name: str, path: Path, mode: int) -> None:
        """One regular member with fixed metadata, streamed from the file."""
        info = tarfile.TarInfo(name)
        info.size = os.lstat(path).st_size
        info.mode = mode
        info.mtime = 0
        with open(path, "rb") as handle:
            archive.addfile(info, handle)
