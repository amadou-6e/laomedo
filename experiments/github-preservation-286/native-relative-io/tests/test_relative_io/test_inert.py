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
