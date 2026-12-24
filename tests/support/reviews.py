"""What the page inspector sends to take an answer back."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def to_put_back(changed: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Made from what a save said that it changed, as ``undoAnswer`` in
    ``ElementReview.tsx`` makes it."""
    return [
        {
            "review_id": one["review_id"],
            "answer_id": one["answer_id"],
            "status_change_id": one["status_change_id"],
            "decision": one["before"]["decision"],
            "repeat_of": one["before"]["repeat_of"],
            "notes": (
                one["before"]["notes"] if one["before"]["notes"] != one["after"]["notes"] else None
            ),
        }
        for one in changed
    ]
