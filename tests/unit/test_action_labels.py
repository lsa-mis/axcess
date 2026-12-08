"""The words the ``axcess`` command prints and takes are the app's own."""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest

from audit import labels
from audit.actions.catalogue import (
    FILE_BY_WORD,
    HOW_SURE_BY_WORD,
    STATUS_BY_WORD,
    WORD_BY_CHANGE,
    ChangeWord,
    FileWord,
    HowSureWord,
    StatusWord,
)
from audit.web.export_options import PANEL_FORMATS

FRONTEND = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src"
TERMS = FRONTEND / "lib/terms.ts"
CHANGES = FRONTEND / "components/compare/ChangeTag.tsx"


@pytest.mark.parametrize(
    ("name", "in_app_as", "file"),
    [
        ("STATUS_LABEL", "STATUS_LABEL", TERMS),
        ("SCAN_STATUS_LABEL", "SCAN_STATUS_LABEL", TERMS),
        ("SCAN_END_LABEL", "SCAN_END_LABEL", TERMS),
        ("EXPORT_FORMAT_LABEL", "EXPORT_FORMAT_LABEL", TERMS),
        ("CHANGE_LABEL", "CHANGE_LABEL", CHANGES),
    ],
)
def test_labels_match_the_apps(name: str, in_app_as: str, file: Path) -> None:
    source = file.read_text(encoding="utf-8")
    match = re.search(rf"const {in_app_as}: [^=]+ = \{{(.*?)\n\}};", source, re.DOTALL)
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
    assert tuple(WORD_BY_CHANGE.values()) == get_args(ChangeWord)
    assert tuple(FILE_BY_WORD) == get_args(FileWord)


def test_every_file_the_app_offers_can_be_saved() -> None:
    assert tuple(FILE_BY_WORD.values()) == (*PANEL_FORMATS, "jira")
