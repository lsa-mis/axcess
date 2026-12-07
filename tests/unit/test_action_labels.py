"""The words the ``axcess`` command prints and takes are the app's own."""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest

from audit import labels
from audit.actions.catalogue import HOW_SURE_BY_WORD, STATUS_BY_WORD, HowSureWord, StatusWord

TERMS = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src/lib/terms.ts"


@pytest.mark.parametrize("name", ["STATUS_LABEL", "SCAN_STATUS_LABEL", "SCAN_END_LABEL"])
def test_labels_match_the_apps(name: str) -> None:
    source = TERMS.read_text(encoding="utf-8")
    match = re.search(rf"export const {name}: [^=]+ = \{{(.*?)\n\}};", source, re.DOTALL)
    assert match is not None
    in_app = dict(re.findall(r'^\s+(\w+): "([^"]+)",$', match.group(1), re.MULTILINE))
    assert getattr(labels, name) == in_app


def test_the_not_finished_label_matches_the_apps() -> None:
    assert f'SCAN_NOT_FINISHED_LABEL = "{labels.SCAN_NOT_FINISHED_LABEL}"' in TERMS.read_text(
        encoding="utf-8"
    )


def test_every_label_can_be_typed() -> None:
    assert tuple(STATUS_BY_WORD) == get_args(StatusWord)
    assert tuple(HOW_SURE_BY_WORD) == get_args(HowSureWord)
