"""The pinned base pip RECORD can name bytecode removed by its image recipe."""

import importlib.util

from catalog.models import FileDigest


class BaseCacheRecord:
    """Recognize cache references only; callers still prove absence/source identity."""

    SITE = "usr/local/lib/python3.12/site-packages/"
    RECORD = SITE + "pip-25.0.1.dist-info/RECORD"
    RECORD_SHA256 = "4af16711a1539d6b293f8e10feae2ba0e452295dc7fae8057aa591c77fb77649"

    @classmethod
    def source(cls, path: str) -> str | None:
        """Use the stdlib cache-name parser for canonical base-pip cache paths."""
        if not path.startswith(cls.SITE + "pip/") or not FileDigest.canonical(path):
            return None
        try:
            source = importlib.util.source_from_cache(path).replace(chr(92), "/")
        except ValueError:
            return None
        return (
            source
            if source.startswith(cls.SITE + "pip/") and FileDigest.canonical(source)
            else None
        )
