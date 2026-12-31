"""Live-page interaction probe: click controls, re-run axe on what appears."""

from audit.analyzer.interaction.base import (
    InteractionResult,
    RevealedViolation,
    StateCapture,
)
from audit.analyzer.interaction.probe import (
    DEFAULT_BLOCKED_LABELS,
    DEFAULT_MAX_STATE_CAPTURES,
    DEFAULT_TIMEOUT_S,
    SENDS_LIMITS,
    InteractionProbe,
)

__all__ = [
    "DEFAULT_BLOCKED_LABELS",
    "DEFAULT_MAX_STATE_CAPTURES",
    "DEFAULT_TIMEOUT_S",
    "SENDS_LIMITS",
    "InteractionProbe",
    "InteractionResult",
    "RevealedViolation",
    "StateCapture",
]
