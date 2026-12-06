"""In-container wheel builder. Stdlib only; runs ONLY inside the hardened container.

Loaded by the fixed bootstrap (`settings.BOOTSTRAP`) from read-only `/in`.
Classes only, no module-level effects. stdout is
reserved for the single result tar; every subprocess writes to `/out/logs`.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from builder.errors import ChildStop


class BuilderChild:
    """Verify transferred inputs, prepare the backend venv, build eight wheels, emit tar."""

    INPUT = Path("/in")
    VENV = Path("/out/venv")
    VENV_PYTHON = "/out/venv/bin/python"
    WORK = Path("/out/work")
    WHEELS = Path("/out/wheels")
    LOGS = Path("/out/logs")
    HOME = Path("/out/home")
    TEMP = Path("/out/tmp")
    BASE_PYTHON = "/usr/local/bin/python"
    PLAN = "builder/plan.json"
    LOG_TAIL = 64 * 1024
    WHEEL_TAGS = ("py3-none-any", "py2.py3-none-any")
    CLOSURE = """\
import json, re, sys
from importlib import metadata
installed = [re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
             for dist in metadata.distributions()]
json.dump({"dists": sorted(installed)}, sys.stdout)
"""

    def __init__(self) -> None:
        """Start an empty record; no I/O."""
        self.steps: list[dict] = []
        self.wheels: list[dict] = []
        self.backends: list[str] = []

    def run(self) -> int:
        """Run once; always emit the result tar; exit 0 only when all eight are built."""
        reason = None
        try:
            plan = self.load_plan()
            self.verify_inputs(plan)
            self.prepare()
            environment = self.environment(plan)
            timeout = plan["step_timeout"]
            self.step(
                "venv",
                [self.BASE_PYTHON, "-I", "-m", "venv", "--without-pip", str(self.VENV)],
                environment,
                timeout,
            )
            self.step(
                "backends",
                [
                    self.BASE_PYTHON,
                    "-I",
                    "-m",
                    "pip",
                    "--python",
                    self.VENV_PYTHON,
                    "install",
                    "--no-index",
                    "--no-deps",
                    "--require-hashes",
                    "--only-binary=:all:",
                    "--no-compile",
                    "--find-links",
                    str(Path(self.INPUT, "backend")),
                    "-r",
                    str(Path(self.INPUT, "builder", "backend-requirements.txt")),
                ],
                environment,
                timeout,
            )
            self.check_closure(plan, environment, timeout)
            for target in plan["targets"]:
                self.build(target, environment, timeout)
        except ChildStop as stop:
            reason = stop.reason
        except Exception:
            reason = "unexpected_failure"
        receipt = {
            "schema_version": 1,
            "outcome": "built" if reason is None else "failed",
            "reason": reason,
            "backends": self.backends,
            "steps": self.steps,
            "wheels": self.wheels,
        }
        self.emit(receipt)
        return 0 if reason is None else 2

    @staticmethod
    def key(name: str) -> str:
        """PEP 503 normalized distribution name."""
        return re.sub(r"[-_.]+", "-", name).lower()

    def load_plan(self) -> dict:
        """Load the transferred plan (the host is its root of trust)."""
        try:
            plan = json.loads(Path(self.INPUT, self.PLAN).read_text(encoding="utf-8"))
            if plan["schema_version"] != 1 or len(plan["targets"]) != 8:
                raise ValueError("plan")
            return plan
        except (OSError, ValueError, KeyError, TypeError):
            raise ChildStop("plan_invalid") from None

    def verify_inputs(self, plan: dict) -> None:
        """The unpacked tree equals the plan's files exactly, by SHA-256."""
        found = {}
        for current, _directories, names in os.walk(self.INPUT, followlinks=False):
            for name in names:
                path = Path(current, name)
                relative = path.relative_to(self.INPUT).as_posix()
                if relative == self.PLAN:
                    continue
                if path.is_symlink():
                    raise ChildStop("input_mismatch")
                found[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        if found != plan["files"]:
            raise ChildStop("input_mismatch")

    def prepare(self) -> None:
        """Create the owned working directories on the tmpfs."""
        for path in (self.WORK, self.WHEELS, self.LOGS, self.HOME, self.TEMP):
            path.mkdir(mode=0o700)

    def environment(self, plan: dict) -> dict[str, str]:
        """Fixed clean subprocess environment; nothing inherited, no secrets."""
        return {
            "PATH": "/out/venv/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.HOME),
            "TMPDIR": str(self.TEMP),
            "LANG": "C.UTF-8",
            "SOURCE_DATE_EPOCH": plan["source_date_epoch"],
            "PIP_CONFIG_FILE": "/dev/null",
            "PIP_NO_INPUT": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }

    def step(self, name, argv, environment, timeout, stdout=None, cwd="/") -> None:
        """Run one bounded subprocess; output to its log; nonzero/timeout stops."""
        log = Path(self.LOGS, f"{name}.log")
        with open(log, "xb") as handle:
            try:
                result = subprocess.run(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout if stdout is not None else handle,
                    stderr=handle if stdout is not None else subprocess.STDOUT,
                    env=environment,
                    cwd=cwd,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                self.steps.append({"step": name, "exit_code": None, "timed_out": True})
                raise ChildStop("step_timeout") from None
        self.steps.append(
            {"step": name, "exit_code": result.returncode, "timed_out": False}
        )
        if result.returncode != 0:
            raise ChildStop("step_failed")

    def check_closure(self, plan: dict, environment: dict, timeout: int) -> None:
        """Installed set equals the seven backends; every active requirement holds."""
        self.step(
            "backend-check",
            [
                self.BASE_PYTHON,
                "-I",
                "-m",
                "pip",
                "--python",
                self.VENV_PYTHON,
                "--disable-pip-version-check",
                "check",
            ],
            environment,
            timeout,
        )
        output = Path(self.TEMP, "closure.json")
        with open(output, "xb") as handle:
            self.step(
                "closure",
                [self.VENV_PYTHON, "-I", "-B", "-c", self.CLOSURE],
                environment,
                timeout,
                stdout=handle,
            )
        try:
            closure = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ChildStop("backend_closure") from None
        self.backends = list(closure.get("dists", []))
        expected = sorted(self.key(name) for name in plan["backends"])
        if sorted(self.backends) != expected:
            raise ChildStop("backend_closure")

    def build(self, target: dict, environment: dict, timeout: int) -> None:
        """Build one target with pip, without isolation or index; exactly one new wheel."""
        if target["kind"] == "sdist":
            source = Path(self.INPUT, "sdist", target["input"])
        else:
            source = Path(self.WORK, target["key"])
            shutil.copytree(
                Path(self.INPUT, *target["input"].split("/")), source, symlinks=False
            )
        before = set(os.listdir(self.WHEELS))
        self.step(
            f"wheel-{target['key']}",
            [
                self.BASE_PYTHON,
                "-I",
                "-m",
                "pip",
                "--python",
                self.VENV_PYTHON,
                "wheel",
                "--no-deps",
                "--no-build-isolation",
                "--no-index",
                "--find-links",
                str(Path(self.INPUT, "backend")),
                "--wheel-dir",
                str(self.WHEELS),
                str(source),
            ],
            environment,
            timeout,
            cwd=str(self.TEMP),
        )
        created = sorted(set(os.listdir(self.WHEELS)) - before)
        prefix = (
            re.sub(r"[-_.]+", "_", target["dist"]).lower()
            + "-"
            + target["version"]
            + "-"
        )
        if len(created) != 1 or created[0] not in {
            f"{prefix}{tag}.whl" for tag in self.WHEEL_TAGS
        }:
            raise ChildStop("wheel_unexpected")
        data = Path(self.WHEELS, created[0]).read_bytes()
        self.wheels.append(
            {
                "key": target["key"],
                "filename": created[0],
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
        )

    def emit(self, receipt: dict) -> None:
        """Write the single USTAR result tar to stdout: receipt, wheels, log tails."""
        with tarfile.open(
            fileobj=sys.stdout.buffer, mode="w|", format=tarfile.USTAR_FORMAT
        ) as archive:
            self.member(
                archive,
                "receipt.json",
                json.dumps(receipt, sort_keys=True).encode("utf-8"),
            )
            for wheel in self.wheels:
                self.member(
                    archive,
                    f"wheels/{wheel['filename']}",
                    Path(self.WHEELS, wheel["filename"]).read_bytes(),
                )
            if self.LOGS.is_dir():
                for log in sorted(self.LOGS.iterdir()):
                    with log.open("rb") as stream:
                        stream.seek(max(0, log.stat().st_size - self.LOG_TAIL))
                        tail = stream.read(self.LOG_TAIL)
                    self.member(archive, f"logs/{log.name}", tail)
        sys.stdout.buffer.flush()

    @staticmethod
    def member(archive: tarfile.TarFile, name: str, data: bytes) -> None:
        """One regular member with fixed metadata."""
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = 0o644
        info.mtime = 0
        archive.addfile(info, io.BytesIO(data))
