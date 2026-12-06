"""R0 outer probe: one bound parent launches one owned child for the public chain.

Classes only. Module load imports the standard library only; feature modules
are imported by the parent solely from its verified source copy after binding,
and by the child from that same copy. No retry, caller, cache or replay.
"""

import base64
import binascii
import datetime
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path


class RegistryProbe:
    """Parent: binds scope, interpreter and source, runs one child, persists public results.

    Owns the stdlib-only bootstrap protocol (scope keys and the five source
    basenames), because the unverified ``settings`` file cannot be trusted
    before binding. Every other probe constant is owned by ``settings``.
    Construction performs no I/O.
    """

    SOURCE_FILES = ("settings.py", "errors.py", "models.py", "metadata.py", "probe.py")
    FEATURE_MODULES = ("settings", "errors", "models", "metadata", "probe")
    SCOPE_PATH = (".local", "registry-metadata-scope.json")
    RUN_PARENT = (".local", "registry-metadata-r0")
    SCOPE_KEYS = frozenset(
        {
            "schema_version",
            "source_commit",
            "interpreter_path",
            "interpreter_sha256",
            "dependency_directory",
            "pydantic_version",
            "files",
        }
    )
    SCOPE_SCHEMA_VERSION = 1
    SCOPE_BYTES_MAX = 64 * 1024
    BOOTSTRAP_CODE = "registry_probe_bootstrap_refused"
    BOOTSTRAP_REASONS = frozenset(
        {
            "interpreter_flags",
            "scope_invalid",
            "interpreter_unbound",
            "source_unbound",
            "path_unsafe",
            "feature_import_failed",
        }
    )

    def __init__(self, workspace_root: Path, source_directory: Path) -> None:
        """Store the workspace root and source directory only; no I/O or import."""
        self._root = workspace_root
        self._source = source_directory
        self._scope: dict | None = None
        self._run: Path | None = None
        self._stdout_bytes = 0
        self._stderr_bytes = 0
        self._settings = None
        self._errors = None
        self._models = None
        self._metadata = None

    @classmethod
    def main(cls) -> int:
        """Entry point: refuse unless ``-I -S -X utf8 -B`` are set, then ``run``."""
        script = Path(__file__).resolve()
        probe = cls(script.parents[3], script.parent)
        flags = sys.flags
        if not (
            flags.isolated
            and flags.no_site
            and flags.utf8_mode
            and sys.dont_write_bytecode
        ):
            return probe._emit(
                "bootstrap_refused", cls.BOOTSTRAP_CODE, "interpreter_flags"
            )
        return probe.run()

    def run(self) -> int:
        """Bind, probe once and persist; print one fixed JSON line; 0 only if verified."""
        reason = self._bind()
        if reason is not None:
            return self._emit("bootstrap_refused", self.BOOTSTRAP_CODE, reason)
        refused = self._errors.ProbeRefused
        try:
            try:
                record = self._probe()
            except refused as refusal:
                record = self._record(
                    "probe_refused", refusal.code, refusal.reason, None
                )
            try:
                self._write("record.json", record.model_dump_json().encode("utf-8"))
            except refused:
                return self._emit("probe_refused", refused.code, "persist_failed")
            return self._emit(record.outcome, record.code, record.reason)
        except Exception:
            # Never render an unexpected exception or its frame locals. Writing
            # the fixed record is best effort; a broken model/store may refuse it.
            try:
                record = self._record(
                    "probe_refused", refused.code, "unexpected_failure", None
                )
                self._write("record.json", record.model_dump_json().encode("utf-8"))
            except Exception:
                pass
            return self._emit("probe_refused", refused.code, "unexpected_failure")

    def _bind(self) -> str | None:
        """Run the stdlib-only bootstrap; return a fixed bootstrap reason or None."""
        scope = self._read_scope()
        if scope is None:
            return "scope_invalid"
        self._scope = scope
        if not self._interpreter_bound():
            return "interpreter_unbound"
        buffers = self._read_sources()
        if buffers is None:
            return "source_unbound"
        if not self._create_run_directory() or not self._copy_sources(buffers):
            return "path_unsafe"
        if not self._load_features():
            return "feature_import_failed"
        return None

    def _read_scope(self) -> dict | None:
        """Read the trusted operator scope; None unless it is the exact closed shape."""
        path = self._root.joinpath(*self.SCOPE_PATH)
        if not (self._contained(path.parent) and self._contained(path)):
            return None
        try:
            if not path.is_file() or path.stat().st_size > self.SCOPE_BYTES_MAX:
                return None
            raw = path.read_bytes()
            if len(raw) > self.SCOPE_BYTES_MAX:
                return None
            scope = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=self._unique_pairs,
                parse_constant=self._unique_pairs,
            )
        except (OSError, ValueError, RecursionError):
            return None
        return scope if self._scope_shape(scope) else None

    @classmethod
    def _unique_pairs(cls, pairs: object) -> dict:
        """JSON hook: duplicate keys and non-finite constants raise ``ValueError``."""
        if not isinstance(pairs, list):
            raise ValueError("non-finite constant")
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    @classmethod
    def _scope_shape(cls, scope: object) -> bool:
        """Check exact keys and value types; hashes are later compared by equality."""
        if not isinstance(scope, dict) or scope.keys() != cls.SCOPE_KEYS:
            return False
        version = scope["schema_version"]
        if type(version) is not int or version != cls.SCOPE_SCHEMA_VERSION:
            return False
        strings = ("source_commit", "interpreter_sha256", "pydantic_version")
        if not all(isinstance(scope[key], str) and scope[key] for key in strings):
            return False
        for key in ("interpreter_path", "dependency_directory"):
            value = scope[key]
            if (
                not isinstance(value, str)
                or "\x00" in value
                or not os.path.isabs(value)
            ):
                return False
        files = scope["files"]
        return (
            isinstance(files, dict)
            and files.keys() == set(cls.SOURCE_FILES)
            and all(isinstance(value, str) for value in files.values())
        )

    def _interpreter_bound(self) -> bool:
        """``sys.executable`` must be the scope's base interpreter with the bound hash."""
        bound = os.path.normcase(os.path.normpath(self._scope["interpreter_path"]))
        actual = os.path.normcase(os.path.normpath(os.path.abspath(sys.executable)))
        if bound != actual:
            return False
        try:
            digest = hashlib.sha256(Path(bound).read_bytes()).hexdigest()
        except OSError:
            return False
        return digest == self._scope["interpreter_sha256"]

    def _read_sources(self) -> dict[str, bytes] | None:
        """Read each fixed source file once; None if any is linked, missing or mismatched."""
        buffers: dict[str, bytes] = {}
        for name in self.SOURCE_FILES:
            path = self._source / name
            try:
                if path.is_symlink():
                    return None
                data = path.read_bytes()
            except OSError:
                return None
            if hashlib.sha256(data).hexdigest() != self._scope["files"][name]:
                return None
            buffers[name] = data
        return buffers

    def _contained(self, path: Path) -> bool:
        """True if ``path`` is no symlink/junction and resolves under the workspace."""
        try:
            if path.is_symlink() or (
                hasattr(path, "is_junction") and path.is_junction()
            ):
                return False
            resolved = path.resolve()
            root = self._root.resolve()
        except OSError:
            return False
        return resolved == root or root in resolved.parents

    def _create_run_directory(self) -> bool:
        """Create a fresh UUID run directory with ``src`` and ``tmp``; never reuse one."""
        parent = self._root
        for part in self.RUN_PARENT:
            parent = parent / part
            try:
                if not parent.exists():
                    parent.mkdir()
            except FileExistsError:
                pass
            except OSError:
                return False
            if not (self._contained(parent) and parent.is_dir()):
                return False
        run = parent / uuid.uuid4().hex
        try:
            run.mkdir()
        except OSError:
            return False
        self._run = run
        try:
            if not self._contained(run) or run.resolve().parent != parent.resolve():
                return False
            (run / "src").mkdir()
            (run / "tmp").mkdir()
        except OSError:
            return False
        return True

    def _copy_sources(self, buffers: dict[str, bytes]) -> bool:
        """Write only the verified buffers into ``src`` exclusively."""
        try:
            for name, data in buffers.items():
                with open(self._run / "src" / name, "xb") as handle:
                    handle.write(data)
        except OSError:
            return False
        return True

    def _load_features(self) -> bool:
        """Import ``settings``, set the plugin control, then the remaining feature modules."""
        try:
            self._prepare_imports()
            settings = self._import("settings")
            os.environ[settings.PYDANTIC_PLUGINS_VARIABLE] = (
                settings.PYDANTIC_PLUGINS_DISABLED
            )
            errors = self._import("errors")
            models = self._import("models")
            pydantic = importlib.import_module("pydantic")
            dependency = Path(self._scope["dependency_directory"]).resolve()
            if (
                pydantic.__version__ != self._scope["pydantic_version"]
                or not Path(pydantic.__file__).resolve().is_relative_to(dependency)
                or re.fullmatch(
                    settings.GIT_COMMIT_PATTERN, self._scope["source_commit"]
                )
                is None
            ):
                return False
            metadata = self._import("metadata")
        except Exception:
            return False
        self._settings, self._errors = settings, errors
        self._models, self._metadata = models, metadata
        return True

    def _prepare_imports(self) -> None:
        """Refuse cached feature modules, then expose only the bound paths.

        The dependency directory is appended after the standard library; the
        verified copy is inserted first. ``site`` and ``.pth`` files are never used.
        """
        if any(name in sys.modules for name in self.FEATURE_MODULES):
            raise ImportError("feature module already cached")
        sys.path.append(self._scope["dependency_directory"])
        sys.path.insert(0, str(self._run / "src"))

    def _import(self, name: str) -> object:
        """Import one feature module and require that it comes from the verified copy."""
        module = importlib.import_module(name)
        if Path(module.__file__).resolve().parent != (self._run / "src").resolve():
            raise ImportError("feature module outside the verified copy")
        return module

    def _probe(self) -> object:
        """Launch once, validate the output and persist public bytes; return the record.

        Raises ``ProbeRefused`` with a fixed reason at the first failed check.
        """
        settings, refused = self._settings, self._errors.ProbeRefused
        stdout, stderr, returncode = self._launch()
        self._stdout_bytes, self._stderr_bytes = len(stdout), len(stderr)
        del stderr
        if self._stderr_bytes:
            raise refused("child_stderr")
        if self._stdout_bytes > settings.PROBE_STDOUT_MAX:
            raise refused("output_too_large")
        payload = self._payload(stdout, returncode)
        if payload["outcome"] != "verified":
            return self._record(
                payload["outcome"], payload["code"], payload.get("reason"), None
            )
        receipt, documents = self._verified(payload)
        self._write("root.bin", documents.root)
        if documents.manifest is not None:
            self._write("manifest.bin", documents.manifest)
        self._write("config.bin", documents.config)
        return self._record("verified", None, None, receipt)

    def _launch(self) -> tuple[bytes, bytes, int]:
        """Run one child; on timeout or communication failure kill and try to reap it."""
        settings, refused = self._settings, self._errors.ProbeRefused
        argv = [
            self._scope["interpreter_path"],
            "-I",
            "-S",
            "-X",
            "utf8",
            "-B",
            "-c",
            settings.PROBE_CHILD_SOURCE,
            str(self._run / "src"),
            self._scope["dependency_directory"],
        ]
        environment = self._child_environment()
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                close_fds=True,
                cwd=str(self._run),
                env=environment,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, ValueError):
            raise refused("launch_failed") from None
        failure = None
        try:
            stdout, stderr = process.communicate(
                timeout=settings.PROBE_DEADLINE_SECONDS
            )
        except subprocess.TimeoutExpired:
            failure = "deadline_exceeded"
        except Exception:
            failure = "launch_failed"
        if failure is None:
            return stdout, stderr, process.returncode
        try:
            process.kill()
        except Exception:
            pass
        reaped = True
        try:
            process.communicate(timeout=settings.PROBE_REAP_SECONDS)
        except Exception:
            reaped = False
        raise refused(failure if reaped else "kill_unconfirmed") from None

    def _child_environment(self) -> dict[str, str]:
        """Fresh mapping: named OS essentials, owned TEMP and the fixed plugin control."""
        settings, refused = self._settings, self._errors.ProbeRefused
        temporary = str(self._run / "tmp")
        environment: dict[str, str] = {}
        if os.name == "nt":
            pattern = re.compile(settings.WINDOWS_DIRECTORY_PATTERN)
            for name in settings.PROBE_WINDOWS_VARIABLES:
                value = os.environ.get(name)
                if value is None or pattern.fullmatch(value) is None:
                    raise refused("environment_invalid")
                environment[name] = value
            environment["TEMP"] = temporary
            environment["TMP"] = temporary
        else:
            environment["TMPDIR"] = temporary
        environment[settings.PYDANTIC_PLUGINS_VARIABLE] = (
            settings.PYDANTIC_PLUGINS_DISABLED
        )
        return environment

    def _payload(self, stdout: bytes, returncode: int) -> dict:
        """Parse one strict JSON line and require the exact outcome/key/exit-code pairing."""
        settings, refused = self._settings, self._errors.ProbeRefused
        if stdout.count(b"\n") != 1 or not stdout.endswith(b"\n"):
            raise refused("output_malformed")
        try:
            payload = self._metadata.StrictJson.loads(stdout[:-1])
        except self._errors.DocumentRefused:
            raise refused("output_malformed") from None
        shapes = {
            "verified": (
                {"outcome", "receipt", "documents"},
                settings.PROBE_CHILD_EXIT_VERIFIED,
            ),
            "refused": (
                {"outcome", "code", "reason"},
                settings.PROBE_CHILD_EXIT_REFUSED,
            ),
            "failed": ({"outcome", "code"}, settings.PROBE_CHILD_EXIT_FAILED),
        }
        outcome = payload.get("outcome") if isinstance(payload, dict) else None
        if not isinstance(outcome, str) or outcome not in shapes:
            raise refused("output_malformed")
        keys, exit_code = shapes[outcome]
        if payload.keys() != keys or returncode != exit_code:
            raise refused("output_malformed")
        if outcome == "refused" and not self._registered(
            payload["code"], payload["reason"]
        ):
            raise refused("output_malformed")
        if outcome == "failed" and payload["code"] != settings.PROBE_CHILD_FAILURE_CODE:
            raise refused("output_malformed")
        return payload

    def _registered(self, code: object, reason: object) -> bool:
        """True if a helper error class registers exactly this code and reason."""
        if not isinstance(code, str) or not isinstance(reason, str):
            return False
        return any(
            error.code == code and reason in error.reasons
            for error in ProbeChild.helper_errors(self._errors)
        )

    def _verified(self, payload: dict) -> tuple[object, object]:
        """Validate the receipt and documents, then rehash them against the pin and receipt."""
        models, refused = self._models, self._errors.ProbeRefused
        try:
            receipt = models.RegistryReceipt.model_validate_json(
                json.dumps(payload["receipt"])
            )
        except ValueError:
            raise refused("output_malformed") from None
        documents = payload["documents"]
        if not isinstance(documents, dict) or documents.keys() != {
            "root",
            "manifest",
            "config",
        }:
            raise refused("output_malformed")
        root = self._decode(documents["root"])
        config = self._decode(documents["config"])
        manifest = (
            None
            if documents["manifest"] is None
            else self._decode(documents["manifest"])
        )
        pin = self._root_pin()
        if self._sha(root) != pin or receipt.root_digest != pin:
            raise refused("digest_mismatch")
        if manifest is None:
            manifest_ok = (
                receipt.manifest.digest == pin and receipt.manifest.size == len(root)
            )
        else:
            manifest_ok = (
                self._sha(manifest) == receipt.manifest.digest
                and len(manifest) == receipt.manifest.size
            )
        config_ok = (
            self._sha(config) == receipt.config.digest
            and len(config) == receipt.config.size
        )
        if not (manifest_ok and config_ok):
            raise refused("digest_mismatch")
        try:
            verified = models.PublicDocuments(
                root=root, manifest=manifest, config=config
            )
        except ValueError:
            raise refused("output_malformed") from None
        return receipt, verified

    def _decode(self, value: object) -> bytes:
        """Strict base64 of one public document, bounded before and after decoding."""
        bound, refused = self._settings.METADATA_BODY_MAX, self._errors.ProbeRefused
        if not isinstance(value, str) or len(value) > 4 * ((bound + 2) // 3):
            raise refused("output_malformed")
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            raise refused("output_malformed") from None
        if len(data) > bound:
            raise refused("output_malformed")
        return data

    def _root_pin(self) -> str:
        """The fixed public root digest from the verified settings copy."""
        return self._settings.ROOT_DIGEST

    @classmethod
    def _sha(cls, data: bytes) -> str:
        """``sha256:``-prefixed digest of exact bytes."""
        return "sha256:" + hashlib.sha256(data).hexdigest()

    def _record(
        self, outcome: str, code: str | None, reason: str | None, receipt: object
    ) -> object:
        """Build the public ``ProbeRecord``; no path, environment or stderr content."""
        return self._models.ProbeRecord(
            source_commit=self._scope["source_commit"],
            source_sha256=dict(self._scope["files"]),
            interpreter_sha256=self._scope["interpreter_sha256"],
            outcome=outcome,
            code=code,
            reason=reason,
            receipt=receipt,
            stdout_bytes=self._stdout_bytes,
            stderr_bytes=self._stderr_bytes,
            completed_utc=datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        )

    def _write(self, name: str, data: bytes) -> None:
        """Create one new file in the run directory; never overwrite."""
        try:
            with open(self._run / name, "xb") as handle:
                handle.write(data)
        except OSError:
            raise self._errors.ProbeRefused("persist_failed") from None

    def _emit(self, outcome: str, code: str | None, reason: str | None) -> int:
        """Print the fixed outcome and run UUID only; return the parent exit code."""
        line = json.dumps(
            {
                "outcome": outcome,
                "code": code,
                "reason": reason,
                "run": None if self._run is None else self._run.name,
            },
            separators=(",", ":"),
        )
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        return 0 if outcome == "verified" else 1


class ProbeChild:
    """Child: verifies the pinned chain once from the copied source; one JSON line out."""

    @classmethod
    def run(cls) -> int:
        """Import from ``argv[1]`` only, call ``outcome`` and write it; exit 4 silently on import failure."""
        source = Path(sys.argv[1]).resolve()
        try:
            errors = importlib.import_module("errors")
            metadata = importlib.import_module("metadata")
            settings = importlib.import_module("settings")
            for name in RegistryProbe.FEATURE_MODULES:
                if Path(sys.modules[name].__file__).resolve().parent != source:
                    raise ImportError("feature module outside the verified copy")
        except Exception:
            # Mirrors PROBE_CHILD_EXIT_FAILED: settings may not be importable yet.
            return 4
        payload, exit_code = cls.outcome(
            metadata.RegistryMetadataVerifier, errors, settings
        )
        sys.stdout.buffer.write(
            json.dumps(payload, separators=(",", ":")).encode("ascii") + b"\n"
        )
        sys.stdout.buffer.flush()
        return exit_code

    @classmethod
    def outcome(
        cls, verifier_type: type, errors: object, settings: object
    ) -> tuple[dict, int]:
        """Call ``verify`` once; return the public payload and its paired exit code.

        Registered helper refusals keep only their fixed code and reason; any
        other exception becomes the fixed failure code without its text.
        """
        failed = (
            {"outcome": "failed", "code": settings.PROBE_CHILD_FAILURE_CODE},
            settings.PROBE_CHILD_EXIT_FAILED,
        )
        try:
            result = verifier_type().verify()
            documents = result.documents
            return (
                {
                    "outcome": "verified",
                    "receipt": result.receipt.model_dump(mode="json"),
                    "documents": {
                        "root": cls._encode(documents.root),
                        "manifest": (
                            None
                            if documents.manifest is None
                            else cls._encode(documents.manifest)
                        ),
                        "config": cls._encode(documents.config),
                    },
                },
                settings.PROBE_CHILD_EXIT_VERIFIED,
            )
        except errors.RegistryMetadataError as error:
            kind = type(error)
            if kind in cls.helper_errors(errors) and error.reason in kind.reasons:
                return (
                    {"outcome": "refused", "code": kind.code, "reason": error.reason},
                    settings.PROBE_CHILD_EXIT_REFUSED,
                )
            return failed
        except Exception:
            return failed

    @classmethod
    def helper_errors(cls, errors: object) -> tuple[type, ...]:
        """The verifier's refusal classes; ``ProbeRefused`` is deliberately excluded."""
        return (
            errors.TransportRefused,
            errors.AuthRefused,
            errors.DigestMismatch,
            errors.DocumentRefused,
            errors.PlatformRefused,
        )

    @classmethod
    def _encode(cls, data: bytes) -> str:
        """Standard base64 text of verified public bytes."""
        return base64.b64encode(data).decode("ascii")


if __name__ == "__main__":
    raise SystemExit(RegistryProbe.main())
