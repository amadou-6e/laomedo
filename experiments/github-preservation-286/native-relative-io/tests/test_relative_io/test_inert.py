"""Supporting: imports and refusals perform no DLL load or fixture creation."""

from contextlib import ExitStack, redirect_stdout
import importlib
import io
import json
import sys
import unittest

from tests.support import forbidden
from unittest.mock import patch

MODULES = (
    "relative_io",
    "relative_io.settings",
    "relative_io.errors",
    "relative_io.abi",
    "relative_io.models",
    "relative_io.utils",
    "relative_io.native",
    "relative_io.runner",
    "relative_io.replacement",
    "relative_io.fixture_steps",
    "relative_io.archive",
    "relative_io.inplace",
    "relative_io.frozen_copy",
    "relative_io.empty_sidecar",
)


class InertTest(unittest.TestCase):
    def guard(self, stack):
        stack.enter_context(patch("ctypes.WinDLL", forbidden, create=True))
        stack.enter_context(patch("ctypes.CDLL", forbidden))
        stack.enter_context(patch("tempfile.mkdtemp", forbidden))
        stack.enter_context(patch("os.mkdir", forbidden))

    def test_fresh_import_loads_no_dll_and_creates_nothing(self):
        saved = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
        try:
            with ExitStack() as stack:
                self.guard(stack)
                for name in MODULES:
                    importlib.import_module(name)
        finally:
            for name in MODULES:
                sys.modules.pop(name, None)
            sys.modules.update(saved)

    def test_arguments_refuse_before_any_io(self):
        from relative_io.runner import RelativeIoProtocol

        output = io.StringIO()
        with ExitStack() as stack:
            self.guard(stack)
            stack.enter_context(redirect_stdout(output))
            code = RelativeIoProtocol.main(["C:\\any\\path"])
        self.assertEqual(code, 2)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["code"], "no_arguments_allowed")
        self.assertNotIn("any", output.getvalue())

    def test_replacement_runner_refuses_before_any_io(self):
        from relative_io.replacement import ReplacementProtocol

        for argv, patched, code in (
            (["C:\\any\\path"], None, "no_arguments_allowed"),
            ([], "posix", "native_runtime_unsupported"),
        ):
            output = io.StringIO()
            with self.subTest(code=code), ExitStack() as stack:
                self.guard(stack)
                if patched:
                    stack.enter_context(patch("relative_io.native.os.name", patched))
                stack.enter_context(redirect_stdout(output))
                self.assertEqual(ReplacementProtocol.main(argv), 2)
                payload = json.loads(output.getvalue())
                self.assertEqual(payload["code"], code)
                self.assertEqual(payload["protocol"], "replace-target-v1")

    def test_archive_runner_refuses_before_any_io(self):
        from relative_io.archive import ArchiveProtocol

        for argv, patched, code in (
            (["C:\\any\\path"], None, "no_arguments_allowed"),
            ([], "posix", "native_runtime_unsupported"),
        ):
            output = io.StringIO()
            with self.subTest(code=code), ExitStack() as stack:
                self.guard(stack)
                if patched:
                    stack.enter_context(patch("relative_io.native.os.name", patched))
                stack.enter_context(redirect_stdout(output))
                self.assertEqual(ArchiveProtocol.main(argv), 2)
                payload = json.loads(output.getvalue())
                self.assertEqual(payload["code"], code)
                self.assertEqual(payload["protocol"], "archive-publish-v1")
                self.assertNotIn("any", output.getvalue())

    def test_inplace_runner_refuses_before_any_io(self):
        from relative_io.inplace import InplaceProtocol

        for argv, patched, code in (
            (["C:\\any\\path"], None, "no_arguments_allowed"),
            ([], "posix", "native_runtime_unsupported"),
        ):
            output = io.StringIO()
            with self.subTest(code=code), ExitStack() as stack:
                self.guard(stack)
                if patched:
                    stack.enter_context(patch("relative_io.native.os.name", patched))
                stack.enter_context(redirect_stdout(output))
                self.assertEqual(InplaceProtocol.main(argv), 2)
                payload = json.loads(output.getvalue())
                self.assertEqual(payload["code"], code)
                self.assertEqual(payload["protocol"], "inplace-copy-v1")
                self.assertNotIn("any", output.getvalue())

    def test_sqlite_protocol_import_and_refusals_never_initialize_sqlite(self):
        """Both composed protocols refuse without importing SQLite or doing IO."""
        for module_name, runner, protocol in (
            ("relative_io.frozen_copy", "FrozenCopyProtocol", "frozen-copy-v1"),
            ("relative_io.empty_sidecar", "EmptySidecarProtocol", "empty-sidecar-v1"),
        ):
            with self.subTest(protocol=protocol):
                self.check_sqlite_protocol_inert(module_name, runner, protocol)

    def check_sqlite_protocol_inert(self, module_name, runner, protocol):
        """Check import and both refusal boundaries using the common IO guard."""
        saved = sys.modules.pop(module_name, None)
        try:
            with ExitStack() as stack:
                self.guard(stack)
                stack.enter_context(patch.dict(sys.modules, {"sqlite3": None}))
                module = importlib.import_module(module_name)
                for argv, patched, code in (
                    (["C:\\any\\path"], None, "no_arguments_allowed"),
                    ([], "posix", "native_runtime_unsupported"),
                ):
                    output = io.StringIO()
                    with self.subTest(code=code), ExitStack() as inner:
                        if patched:
                            inner.enter_context(
                                patch("relative_io.native.os.name", patched)
                            )
                        else:
                            inner.enter_context(
                                patch.object(module, "NativeApi", forbidden)
                            )
                        inner.enter_context(redirect_stdout(output))
                        self.assertEqual(getattr(module, runner).main(argv), 2)
                        payload = json.loads(output.getvalue())
                        self.assertEqual(payload["code"], code)
                        self.assertEqual(payload["protocol"], protocol)
                        self.assertNotIn("any", output.getvalue())
        finally:
            sys.modules.pop(module_name, None)
            if saved is not None:
                sys.modules[module_name] = saved

    def test_unsupported_runtime_refuses_before_any_io(self):
        from relative_io.runner import RelativeIoProtocol

        output = io.StringIO()
        with ExitStack() as stack:
            self.guard(stack)
            stack.enter_context(patch("relative_io.native.os.name", "posix"))
            stack.enter_context(redirect_stdout(output))
            code = RelativeIoProtocol.main([])
        self.assertEqual(code, 2)
        self.assertEqual(
            json.loads(output.getvalue())["code"], "native_runtime_unsupported"
        )


if __name__ == "__main__":
    unittest.main()
