"""Current separate-storage boundaries, exercised with real SQLite files."""

from importlib.util import find_spec
from unittest import SkipTest

if find_spec("langflow") is None:
    raise SkipTest("Install Langflow to verify canonical operational storage")
