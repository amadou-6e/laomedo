"""Isolated saved-provider pipe and supervisor contracts."""

from importlib.util import find_spec
from unittest import SkipTest

if find_spec("lfx") is None or find_spec("langflow") is None:
    raise SkipTest("Install Langflow to verify the isolated provider adapters")
