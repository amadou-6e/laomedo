"""One-off isolated base-runtime observation, not an application entry point.

Run only through the task-owned isolated host interpreter/caller. Imports the
existing bounded Docker transport and qualification; no client credentials,
host mounts, network, extraction or model tasks. JSON records are probe evidence.
Independent review is deferred by the human until the test results are complete.
"""

import hashlib
import json
from pathlib import Path
import re
import sys
import uuid

ROOT = Path("C:/CodeWorkspace/laomedo")
TREE = ROOT / ".tools/worktrees/claude-preservation-286-exp"
sys.path.extend(
    [
        str(TREE / "experiments/github-preservation-286/base-export"),
        str(TREE / "experiments/github-preservation-286/native-catalog"),
        str(ROOT / ".tools/worktrees/github-node-accounts/src"),
        str(ROOT / ".venv/Lib/site-packages"),
    ]
)
from export import BaseExport
from models import ExportBinding
from catalog.manifest import BaseView
from catalog.models import EngineEffect

CHILD = r"""
import hashlib,json,os,platform,sqlite3,stat,sys,sysconfig
from pip._internal.locations import get_scheme
from pip._internal.utils.compatibility_tags import get_supported
if sys.platform != "linux" or os.getuid() != 65532:
    raise SystemExit(2)
scheme=get_scheme("native_test")
tags=[str(tag) for tag in get_supported()]
libc=platform.libc_ver()
paths=sysconfig.get_paths()
with sqlite3.connect(":memory:") as database:
    integrity=database.execute("PRAGMA integrity_check").fetchone()[0]
mapped=[];seen=set();total=0
with open("/proc/self/maps",encoding="utf-8") as source:
    lines=source.read(1024*1024+1)
if len(lines)>1024*1024:
    raise SystemExit(2)
for line in lines.splitlines():
    fields=line.split(maxsplit=5)
    if len(fields)!=6 or not fields[5].startswith("/"):
        continue
    path=fields[5]
    if path in seen:
        continue
    if "\\" in path or path.endswith(" (deleted)") or len(seen)>=128:
        raise SystemExit(2)
    seen.add(path)
    handle=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(handle,"rb") as source:
        info=os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>64*1024*1024:
            raise SystemExit(2)
        digest=hashlib.sha256()
        while chunk:=source.read(1024*1024):
            total+=len(chunk)
            if total>128*1024*1024:
                raise SystemExit(2)
            digest.update(chunk)
    mapped.append({"path":path.lstrip("/"),"sha256":digest.hexdigest()})
print(json.dumps({"python_version":platform.python_version(),"machine":platform.machine(),"libc":libc,"sqlite_version":sqlite3.sqlite_version,"sqlite_memory_integrity":integrity,"pip_scheme":{key:getattr(scheme,key) for key in ("purelib","platlib","headers","scripts","data")},"sysconfig_paths":paths,"supported_tags":tags,"mapped_files":sorted(mapped,key=lambda item:item["path"])}))
"""

workspace = TREE / ".local" / ("base-runtime-" + uuid.uuid4().hex)
if (ROOT / ".tools/review/286-base-runtime-scope.json").exists():
    raise SystemExit("Probe scope exists; inspect retained run")
qualified = BaseExport(
    ExportBinding(
        client_path="C:/Program Files/Docker/Docker/resources/bin/docker.exe"
    ),
    workspace,
)
qualified._prepare_workspace()
report = {
    "operation": "isolated public base runtime probe",
    "status": "started",
    "network": "none",
    "host_mounts": False,
    "personal_data": False,
    "review_deferred": True,
}
with (ROOT / ".tools/review/286-base-runtime-scope.json").open(
    "x", encoding="utf-8"
) as stream:
    json.dump(
        {
            "workspace": str(workspace),
            "container_name": qualified.name,
            "source_base_commit": "104e9ffad7d2fa58aedbc158fa901d944b92ac65",
            "operator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        },
        stream,
    )
cleanup = "not_created"
try:
    qualified._verify_client()
    qualified._verify_engine()
    qualified._verify_image()
    report.update({"engine_qualified": True, "image_bound": True})
    arguments = qualified.create_arguments()
    arguments[arguments.index("/nonexistent")] = "/usr/local/bin/python"
    arguments[-1:-1] = [
        "--workdir",
        "/",
        "--pids-limit",
        "64",
        "--memory",
        "536870912",
        "--memory-swap",
        "536870912",
        "--cpus",
        "1",
    ]
    arguments.extend(["-I", "-B", "-c", CHILD])
    qualified.create_attempted = True
    code, output = qualified.docker.capture(arguments, 60)
    identifier = qualified._single_line(output)
    if code or identifier is None or re.fullmatch(r"[0-9a-f]{64}", identifier) is None:
        raise RuntimeError("create_unconfirmed")
    qualified.container_id = identifier
    code, output = qualified.docker.capture(["container", "inspect", identifier], 30)
    facts = json.loads(output, object_pairs_hook=qualified._unique_pairs)
    if code or not isinstance(facts, list) or len(facts) != 1:
        raise RuntimeError("inspect_refused")
    facts = facts[0]
    config = facts["Config"]
    host = facts["HostConfig"]
    if (
        facts["Id"] != identifier
        or facts["Name"] != "/" + qualified.name
        or config["Labels"].get("laomedo.base-export") != qualified.name
    ):
        raise RuntimeError("ownership_unproved")
    qualified.owned = True
    if not (
        facts["Image"] == qualified.binding.image_id
        and facts["State"]["Status"] == "created"
        and not facts["State"]["Running"]
        and not facts["Mounts"]
        and not host.get("Binds")
        and not host.get("Tmpfs")
        and not host.get("PortBindings")
        and not host.get("Devices")
        and not host.get("CapAdd")
        and host["NetworkMode"] == "none"
        and not host["Privileged"]
        and host["ReadonlyRootfs"]
        and config["User"] == "65532:65532"
        and host["CapDrop"] == ["ALL"]
        and host["SecurityOpt"] == ["no-new-privileges"]
        and config["WorkingDir"] == "/"
        and config["Entrypoint"] == ["/usr/local/bin/python"]
        and config["Cmd"] == ["-I", "-B", "-c", CHILD]
        and host["Memory"] == 536870912
        and host["MemorySwap"] == 536870912
        and host["NanoCpus"] == 1000000000
        and host["PidsLimit"] == 64
    ):
        raise RuntimeError("hardening_refused")
    report["hardening_verified_before_start"] = True
    code, output = qualified.docker.capture(["start", "--attach", identifier], 90)
    if code:
        raise RuntimeError("probe_failed")
    observed = json.loads(output, object_pairs_hook=qualified._unique_pairs)
    source_scope = json.loads(
        (TREE / ".local/r1b-invocation-scope-typed-id.json").read_text()
    )
    data = (Path(source_scope["workspace"]) / "rootfs.tar").read_bytes()
    if (
        hashlib.sha256(data).hexdigest()
        != "5a6ec7135ddab8298eca6bcb370b4304d03591415c705afa41872d9ef53ad10e"
    ):
        raise RuntimeError("base_bytes_changed")
    expected = {
        entry.path: entry
        for entry in BaseView(data, EngineEffect.qualified_profile()).entries
    }
    for mapped in observed["mapped_files"]:
        entry = expected.get(mapped["path"])
        if (
            entry is None
            or entry.kind not in ("regular", "hardlink")
            or entry.sha256 != mapped["sha256"]
        ):
            raise RuntimeError("mapped_file_unbound")
    if observed["sqlite_memory_integrity"] != "ok" or not observed["mapped_files"]:
        raise RuntimeError("native_probe_refused")
    report.update(
        {
            "status": "observed",
            "facts": observed,
            "mapped_files_match_export": True,
            "not_final_native_or_migration_acceptance": True,
        }
    )
except Exception as failure:
    report.update(
        {
            "status": "refused",
            "failure_type": type(failure).__name__,
            "code": (
                str(failure)
                if type(failure) is RuntimeError
                and str(failure)
                in {
                    "create_unconfirmed",
                    "inspect_refused",
                    "ownership_unproved",
                    "hardening_refused",
                    "probe_failed",
                    "base_bytes_changed",
                    "mapped_file_unbound",
                    "native_probe_refused",
                }
                else "transport_or_probe_failure"
            ),
        }
    )
finally:
    if qualified.owned:
        try:
            code, output = qualified.docker.capture(
                ["rm", "--force", qualified.container_id], 30
            )
            cleanup = (
                "removed"
                if code == 0
                and qualified._single_line(output) == qualified.container_id
                else "failed"
            )
        except Exception:
            cleanup = "unconfirmed"
    elif qualified.container_id is not None:
        cleanup = "unowned_not_removed"
    elif qualified.create_attempted:
        cleanup = "create_unconfirmed"
    report["cleanup"] = cleanup
    if cleanup != "removed":
        report["status"] = "refused"
    with (workspace / "result.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, sort_keys=True)
    print(
        json.dumps(
            {
                "status": report["status"],
                "cleanup": cleanup,
                "mapped_files": len(report.get("facts", {}).get("mapped_files", [])),
            }
        )
    )
