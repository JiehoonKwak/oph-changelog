"""Recall 001. Synthetic rhwp grid in CI, plus direct HIRA/MOHW files locally."""

import json
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import pytest

from oph_changelog.parsers.hira_hwp import (
    diff_clauses,
    parse_hwp,
    parse_tables,
    split_clauses,
)
from oph_changelog.signals import parse_notice

TESTS = Path(__file__).resolve().parents[1]
CACHE = TESTS.parent / "synced/raw-cache"
HIRA = CACHE / "probes/2026-222_aflibercept.hwp"
PREVIOUS = CACHE / "extra-hwp/mohw_2024_235.hwpx"
CURRENT = CACHE / "extra-hwp/mohw_2026_222.hwpx"


@pytest.fixture
def grid():
    return json.loads((TESTS / "fixtures/hwp_drug.json").read_text())


def test_mixed_notice_zip_keeps_the_drug_annex_locator(tmp_path, grid, monkeypatch):
    path = tmp_path / "notices.zip"
    annex = "제2024-130호 별지. 신설 및 변경 급여기준.hwp"
    with ZipFile(path, "w") as archive:
        archive.writestr("고시문.hwp", b"notice")
        archive.writestr(annex, b"criteria")
        archive.writestr("질의응답.hwp", b"qa")

    def export_tables(command):
        assert Path(command[-1]).read_bytes() == b"criteria"
        return json.dumps(grid).encode()

    monkeypatch.setattr(
        "oph_changelog.parsers.hira_hwp.subprocess.check_output", export_tables
    )
    parsed = parse_notice(path)
    assert parsed["kind"] == "hwp"
    assert parsed["clauses"][0]["locator"] == f"{annex} · table[0]/row[1]/col[1]"


@pytest.mark.raw_cache
@pytest.mark.parametrize("source", ["fixture"] + (["hira"] if HIRA.exists() else []))
def test_aflibercept_2026_222(source, grid):
    (current,) = parse_hwp(HIRA) if source == "hira" else parse_tables(grid)
    assert current.locator == "table[0]/row[1]/col[1]"
    assert current.header.startswith("[439] Aflibercept 주사제")
    assert "8mg" not in current.header
    clauses = current.clauses
    assert "RVO" in clauses["다."] and "BRVO" not in clauses["다."]
    assert "교체" in clauses["가./3)/가)"]
    assert "14회" in clauses["나./3)"]
    assert "0.3" in clauses["다./1)/가)"]
    for text in ("0.4", "2∼3개월", "0.5 이하"):
        assert text in clauses["다./1)/나)"]
    for text in ("단안당", "5회", "Ranibizumab"):
        assert text in clauses["다./2)"]
    assert "300㎛" in clauses["다./2)/※"]
    assert "5회" in clauses["라./○"]


@pytest.mark.raw_cache
@pytest.mark.parametrize(
    "source", ["fixture"] + (["mohw"] if PREVIOUS.exists() and CURRENT.exists() else [])
)
def test_indication_expanded_without_revising_the_injection_limit(source, grid):
    if source == "mohw":
        old = parse_hwp(PREVIOUS)
        previous = old[11]
        current = parse_hwp(CURRENT)[6]
        assert "Sodium hyaluronate" in old[0].clauses["2./가."]
        assert "6관" in old[5].clauses["나./○"]
    else:
        (current,) = parse_tables(grid)
        body = grid["tables"][0]["cells"][3]
        body["text"] = body["text"].replace(
            "망막정맥폐쇄성(RVO)", "망막분지정맥폐쇄성(BRVO)"
        )
        (previous,) = parse_tables(grid)
    assert "BRVO" in previous.clauses["다."]
    assert "망막정맥폐쇄성" in current.clauses["다."]
    changes = diff_clauses(previous, current)
    assert changes["가./2)"] == changes["가./3)"] == "carry_forward"
    assert changes["다./2)"] == "carry_forward"
    assert {p: v for p, v in changes.items() if v != "carry_forward"} == {
        "다.": "substantive_change"
    }


def test_child_changes_reach_parent_and_repeated_notes_survive(grid):
    (row,) = parse_tables(grid)
    old = replace(
        row, clauses=split_clauses("가. 기준\n 1) 5회\n ※ 300㎛\n ※ 비고\n나. 삭제")
    )
    new = replace(
        row, clauses=split_clauses("가. 기준\n 1) 6회\n ※ 300μm\n ※ 비고\n 2) 추가")
    )
    assert diff_clauses(old, new) == {
        "가.": "substantive_change",
        "가./1)": "substantive_change",
        "가./1)/※": "carry_forward",
        "가./1)/※#2": "carry_forward",
        "가./2)": "new",
        "나.": "rescinded",
    }
    with pytest.raises(ValueError, match="drug headers"):
        diff_clauses(old, replace(new, header="[439] Aflibercept 8mg"))


def test_unexpected_table_is_not_a_rescission(grid):
    grid["tables"][0]["cells"][1]["text"] = "개정 사유"
    with pytest.raises(ValueError, match="no HIRA"):
        parse_tables(grid)
