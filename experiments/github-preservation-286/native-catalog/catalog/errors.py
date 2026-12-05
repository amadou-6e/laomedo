"""Fixed harness failures; machine phase and code only, never diagnostics."""

from enum import Enum


class CatalogPhase(str, Enum):
    """Harness phase in which a failure was decided."""

    ENVIRONMENT = "environment"
    OUTPUT = "output"
    NATIVE = "native"
    COLD_STATE = "cold_state"
    EXPORT = "export"
    BINDING = "binding"
    VARIANT = "variant"
    CONTAINER = "container"
    SEAL = "seal"


class CatalogFailure(Exception):
    """The harness refused; no candidate, artifact or variant outcome exists.

    Carries only a fixed phase and a fixed lowercase code chosen by harness
    source. Raw native messages, paths, logs, keys and row values are never
    attached, chained or serialized. Nothing is retried or replayed.
    """

    def __init__(self, phase: CatalogPhase, code: str) -> None:
        """Keep the fixed phase and code as the only state."""
        if not isinstance(phase, CatalogPhase) or not code.isidentifier():
            raise ValueError("catalog_failure_invalid")
        super().__init__(f"{phase.value}:{code}")
        self.phase = phase
        self.code = code

    def __reduce__(self):
        """Round-trip without diagnostics."""
        return type(self), (self.phase, self.code)
