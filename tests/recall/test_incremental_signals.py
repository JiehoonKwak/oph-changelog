"""Regression tests for incremental signal collection, multi-page surges, partition retries, and receipts."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, date, datetime
from subprocess import CompletedProcess
from urllib.parse import parse_qsl, urlsplit

from oph_changelog import cli, signals
from oph_changelog.compile_db import as_of


def _hira_notice_page(rows: list[tuple[str, str, str, str]]) -> str:
    body = "".join(
        f'<tr><td>{num}</td><td><a href="?pgmid=HIRAA020002000100&brdScnBltNo=4&brdBltNo={blt}">{title}</a></td>'
        f"<td>부서</td><td>{dt}</td><td>100</td></tr>"
        for num, blt, title, dt in rows
    )
    return f"<table><tbody>{body}</tbody></table>"


def test_hira_notices_paginates_past_two_pages_and_ignores_pinned_old_rows(monkeypatch):
    pages = {
        1: _hira_notice_page(
            [
                ("공지", "9001", "연중 고정 공지사항 안내", "2025-12-01"),
                ("8110", "12473", "[행위] 고시 제2026-306호 개정 새글", "2026-12-30"),
                ("8109", "12472", "[행위] 고시 제2026-287호 개정 새글", "2026-12-30"),
            ]
        ),
        2: _hira_notice_page(
            [
                ("8100", "12463", "[행위] 고시 제2026 - 298호 산정특례 기준 개정 새글", "2026-12-30"),
                ("8098", "12461", "[질병군] 소아연령 가산대상 항목 및 금액 새글", "2026-12-30"),
            ]
        ),
        3: _hira_notice_page(
            [
                ("8090", "12453", "[질병군] 치료재료 별도보상 코드 목록('27.1.1. 기준)", "2026-12-29"),
                ("8089", "12452", "[약제] 고시 제2026-286호 세부사항 안내(수정)", "2026-12-29"),
                ("8085", "12448", "[질병군] 2027.1.1. 적용 일자별 수가", "2026-12-28"),
            ]
        ),
        4: _hira_notice_page(
            [
                ("8080", "12440", "[행위] 고시 제2026-250호 개정", "2026-12-26"),
            ]
        ),
    }

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        page_idx = int(qs.get("pageIndex", "1"))
        return pages[page_idx]

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"hira_notices"},
        since=date(2026, 12, 28),
        max_pages=10,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert not report["errors"]
    src = report["receipt"]["sources"]["hira_notices"]
    assert src["status"] == "ok"
    assert src["enumeration"]["pages_fetched"] == 4
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["cursor_after"] == {"max_brd_blt_no": 12473}
    blts = [row["board_article_id"] for row in report["signals"]]
    # Includes page-3 notices (12453, 12452, 12448) and excludes older page-4 (12440) and pinned 2025 notice.
    assert blts == ["12473", "12472", "12463", "12461", "12453", "12452", "12448"]
    # Volatile '새글' suffix is stripped so badge expiry never causes spurious diffs.
    assert not any(row["title"].endswith("새글") for row in report["signals"])


def test_hira_notices_max_pages_cap_reports_coverage_gap_and_never_advances_watermark(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "state.json"
    receipt_file = tmp_path / "receipt.json"
    seed_ts = "2026-12-29T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "hira_notices": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "cursor": {"max_brd_blt_no": 12450},
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    pages = {
        1: _hira_notice_page([("8110", "12473", "[행위] 고시 제2026-306호 개정", "2026-12-30")]),
        2: _hira_notice_page([("8100", "12463", "[행위] 고시 제2026-298호 개정", "2026-12-29")]),
        3: _hira_notice_page([("8090", "12453", "[질병군] 별도보상 목록", "2026-12-28")]),
    }

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        return pages[int(qs.get("pageIndex", "1"))]

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"hira_notices"},
        state_path=state_file,
        receipt_path=receipt_file,
        overlap_days=2,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    assert report["receipt"] == receipt
    src = receipt["sources"]["hira_notices"]
    assert src["status"] == "coverage_gap"
    assert src["enumeration"]["coverage_complete"] is False
    assert "max_pages=2" in src["coverage_gap"]
    # Watermark and cursor MUST NOT advance on a coverage gap.
    assert src["previous_last_success_at"] == seed_ts
    assert src["last_success_at"] == seed_ts
    assert src["enumeration"]["cursor_after"] == {"max_brd_blt_no": 12450}
    assert receipt["is_clean_no_op"] is False
    assert receipt["required_complete"] is False
    assert receipt["required_failures"] == ["hira_notices"]
    assert receipt["coverage_gaps"] == ["hira_notices"]
    assert receipt["outcome"] == "candidates_found_with_gaps"
    persisted = json.loads(state_file.read_text(encoding="utf-8"))
    assert persisted["sources"]["hira_notices"]["last_success_at"] == seed_ts


def test_stateful_overlap_detects_revised_artifact_and_clean_no_op_on_repeat(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "state.json"
    receipt_file = tmp_path / "receipt.json"
    current_html = {
        "page": _hira_notice_page(
            [
                ("8089", "12452", "[약제] 고시 제2026-286호 안내 새글", "2026-12-29"),
                ("8080", "12440", "[행위] 고시 제2026-250호", "2026-12-20"),
            ]
        )
    }

    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: current_html["page"])

    # Run 1: discovers new notice 12452
    r1 = signals.fetch_signals(
        only={"hira_notices"},
        since=date(2026, 12, 28),
        state_path=state_file,
        receipt_path=receipt_file,
        overlap_days=2,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["outcome"] == "candidates_found"
    assert r1["new_or_changed_count"] == 1
    assert r1["new_or_changed_signals"][0]["change_status"] == "new"
    assert r1["receipt"]["sources"]["hira_notices"]["last_success_at"] == "2026-12-30T00:00:00Z"

    # Run 2: '새글' badge removed, content unchanged -> clean no-op with overlap window 2026-12-28
    current_html["page"] = _hira_notice_page(
        [
            ("8089", "12452", "[약제] 고시 제2026-286호 안내", "2026-12-29"),
            ("8080", "12440", "[행위] 고시 제2026-250호", "2026-12-20"),
        ]
    )
    r2 = signals.fetch_signals(
        only={"hira_notices"},
        state_path=state_file,
        receipt_path=receipt_file,
        overlap_days=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["outcome"] == "no_change"
    assert r2["receipt"]["is_clean_no_op"] is True
    assert r2["new_or_changed_count"] == 0
    assert r2["receipt"]["sources"]["hira_notices"]["window"]["since"] == "2026-12-28"
    assert r2["receipt"]["sources"]["hira_notices"]["window"]["basis"] == "state_checkpoint"

    # Run 3: post 12452 revised in place within overlap window -> detected as changed
    current_html["page"] = _hira_notice_page(
        [
            ("8089", "12452", "[약제] 고시 제2026-286호 안내(수정)", "2026-12-29"),
            ("8080", "12440", "[행위] 고시 제2026-250호", "2026-12-20"),
        ]
    )
    r3 = signals.fetch_signals(
        only={"hira_notices"},
        state_path=state_file,
        receipt_path=receipt_file,
        overlap_days=2,
        now=datetime(2026, 12, 31, 6, 0, tzinfo=UTC),
    )
    assert r3["receipt"]["outcome"] == "candidates_found"
    assert r3["new_or_changed_count"] == 1
    assert r3["new_or_changed_signals"][0]["change_status"] == "changed"
    assert r3["new_or_changed_signals"][0]["board_article_id"] == "12452"


def test_moleg_prenotice_and_nhis_copay_paginate_past_page_two_and_catch_workbook_notice(
    monkeypatch, tmp_path
):
    moleg_pages = {
        1: '<table><tbody><tr><td>624</td><td><a href="/gcom/admpp/1">일반 지침</a></td><td>환경부</td><td>2026. 12. 31. ~ 2027. 1. 20.</td></tr></tbody></table>',
        2: '<table><tbody><tr><td>620</td><td><a href="/gcom/admpp/2">일반 공고</a></td><td>국토부</td><td>2026. 12. 30. ~ 2027. 1. 19.</td></tr></tbody></table>',
        3: '<table><tbody><tr><td>615</td><td><a href="/gcom/admpp/3">요양급여 적용기준 개정안</a></td><td>보건복지부</td><td>2026. 12. 29. ~ 2027. 1. 18.</td></tr></tbody></table>',
        4: '<table><tbody><tr><td>610</td><td><a href="/gcom/admpp/4">과거 공고</a></td><td>보건복지부</td><td>2026. 12. 25. ~ 2027. 1. 10.</td></tr></tbody></table>',
    }
    nhis_pages = {
        0: """<table><tbody>
            <tr><td>공지</td><td><a href="?mode=view&articleNo=11008099">4대 보험료 안내</a></td><td></td><td>통합징수실</td><td>2025.12.30</td></tr>
            <tr><td>788</td><td><a href="?mode=view&articleNo=11016331">「희귀질환 산정특례 대상질환 등록기준 및 필수검사항목」 개정 공고</a></td>
                <td>(붙임1) 희귀질환 산정특례 등록기준 및 필수검사항목('27.1.1.).xlsx</td><td>의료비지원실</td><td>2026.12.30</td></tr>
        </tbody></table>""",
        10: """<table><tbody>
            <tr><td>770</td><td><a href="?mode=view&articleNo=11015000">일반 안내</a></td><td></td><td>총무실</td><td>2026.12.25</td></tr>
        </tbody></table>""",
    }

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        parsed = urlsplit(url)
        qs = dict(parse_qsl(parsed.query))
        if "lawmaking.go.kr" in parsed.netloc:
            return moleg_pages[int(qs.get("pageIndex", "1"))]
        if "nhis.or.kr" in parsed.netloc:
            return nhis_pages[int(qs.get("article.offset", "0"))]
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    state_file = tmp_path / "state.json"
    report = signals.fetch_signals(
        only={"moleg_prenotice", "nhis_copay"},
        since=date(2026, 12, 28),
        state_path=state_file,
        max_pages=10,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert not report["errors"]
    assert report["receipt"]["sources"]["moleg_prenotice"]["enumeration"]["pages_fetched"] == 4
    assert report["receipt"]["sources"]["nhis_copay"]["enumeration"]["pages_fetched"] == 2
    by_src = {row["source_id"]: row for row in report["signals"]}
    assert "요양급여 적용기준 개정안" in by_src["moleg_prenotice"]["title"]
    assert by_src["nhis_copay"]["board_article_id"] == "11016331"
    assert "27.1.1" in by_src["nhis_copay"]["attachments"]

    # Revision of NHIS workbook attachment is detected as changed on subsequent overlap run.
    nhis_pages[0] = nhis_pages[0].replace("('27.1.1.).xlsx", "('27.1.1._수정).xlsx")
    r2 = signals.fetch_signals(
        only={"moleg_prenotice", "nhis_copay"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2026, 12, 31, 6, 0, tzinfo=UTC),
    )
    assert [row["source_id"] for row in r2["new_or_changed_signals"]] == ["nhis_copay"]
    assert r2["new_or_changed_signals"][0]["change_status"] == "changed"


def test_partial_transport_failure_after_alternating_success_and_partition_retry_recovery(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    codes = tuple(f"S{5000 + i}" for i in range(12))
    monkeypatch.setattr(signals, "read_hira_fee_codes", lambda: codes)

    state_file = tmp_path / "state.json"
    receipt_file = tmp_path / "receipt.json"
    seed_ts = "2026-12-29T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "hira_fee_api": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    phase = {"mode": "flapping"}
    calls: list[str] = []
    points_override = {"S5001": "100.0"}

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        term = qs["mdfeeCd"]
        calls.append(term)
        if phase["mode"] == "flapping" and len(calls) % 2 == 1:
            raise signals._HttpFailure(28, 0, "")
        pts = points_override.get(term, "100.0")
        return (
            "<response><resultCode>00</resultCode><totalCount>1</totalCount><items>"
            f"<item><mdfeeCd>{term}</mdfeeCd><korNm>수술 {term}</korNm>"
            f"<adtStaDd>20260101</adtStaDd><payTpCd>급여</payTpCd><cvalPnt>{pts}</cvalPnt></item>"
            "</items></response>"
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)

    # Run 1: alternating timeouts abort after 4 transport timeouts (7 calls: 3 ok, 4 failed, 5 aborted -> 9 failed)
    r1 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        receipt_path=receipt_file,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert len(calls) == 7
    s1 = r1["receipt"]["sources"]["hira_fee_api"]
    assert s1["status"] == "partial_failure"
    assert s1["enumeration"]["partitions_total"] == 12
    assert s1["enumeration"]["partitions_succeeded"] == 3
    assert len(s1["enumeration"]["failed_partitions"]) == 9
    assert s1["enumeration"]["coverage_complete"] is False
    # Watermark MUST NOT advance on partial failure.
    assert s1["last_success_at"] == seed_ts
    assert r1["receipt"]["is_clean_no_op"] is False
    assert r1["receipt"]["retry_sources"] == ["hira_fee_api"]
    assert "aborted 5 remaining queries after transport timeouts" in r1["errors"]["hira_fee_api"]

    # Run 2: retry ONLY the 9 failed partitions; the 3 already-succeeded partitions are NOT re-fetched.
    calls.clear()
    phase["mode"] = "healthy"
    r2 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        receipt_path=receipt_file,
        retry_failed=True,
        now=datetime(2026, 12, 30, 0, 5, tzinfo=UTC),
    )
    assert len(calls) == 9
    assert not r2["errors"]
    s2 = r2["receipt"]["sources"]["hira_fee_api"]
    assert s2["status"] == "ok"
    assert s2["enumeration"]["partitions_total"] == 12
    assert s2["enumeration"]["partitions_succeeded"] == 12
    assert s2["enumeration"]["failed_partitions"] == []
    assert s2["enumeration"]["coverage_complete"] is True
    # Cached partitions were enumerated at 2026-12-30T00:00:00Z, so the safe source-wide
    # coverage watermark anchors at the original attempt rather than the later retry time.
    assert s2["last_success_at"] == "2026-12-30T00:00:00Z"
    assert s2["last_attempt_at"] == "2026-12-30T00:05:00Z"
    # Zero missed signals: all 12 codes are merged in the completed snapshot.
    assert sorted(row["code"] for row in r2["signals"]) == list(codes)

    # Run 3: repeat normal run with unchanged master rows -> clean no-op
    r3 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        receipt_path=receipt_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r3["receipt"]["outcome"] == "no_change"
    assert r3["receipt"]["is_clean_no_op"] is True
    assert r3["new_or_changed_count"] == 0

    # Run 4: one code's relative points change -> only that 1 code surfaces as changed
    points_override["S5001"] = "125.5"
    r4 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        receipt_path=receipt_file,
        now=datetime(2026, 12, 31, 6, 0, tzinfo=UTC),
    )
    assert r4["receipt"]["outcome"] == "candidates_found"
    assert [(row["code"], row["change_status"]) for row in r4["new_or_changed_signals"]] == [
        ("S5001", "changed")
    ]


def test_required_vs_optional_failure_classification_and_cli_fail_on_error(
    monkeypatch, tmp_path, capsys
):
    state_file = tmp_path / "state.json"
    receipt_file = tmp_path / "receipt.json"
    out_file = tmp_path / "out.json"
    fail_mode = {"hira_notices": True, "neca_nhta": False}
    fetched_sids: list[str] = []

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        if "hira.or.kr" in url:
            fetched_sids.append("hira_notices")
            if fail_mode["hira_notices"]:
                raise signals._HttpFailure(28, 0, "")
            return _hira_notice_page([("8080", "12440", "직원 채용 안내", "2026-12-01")])
        if "neca.re.kr" in url:
            fetched_sids.append("neca_nhta")
            if fail_mode["neca_nhta"]:
                raise signals._HttpFailure(22, 400, "")
            return (
                "<table><tbody><tr>"
                "<td>HTA-2026-301</td>"
                '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
                "심장 초음파 신의료기술평가 보고서</a></td>"
                "<td>2026-12-01</td>"
                "</tr></tbody></table>"
            )
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)

    # 1. Required source failure with 0 candidates MUST be 'failed' (never clean no-op) and exit 1 with --fail-on-error.
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oph",
            "fetch-signals",
            "--sources",
            "hira_notices",
            "neca_nhta",
            "--state",
            str(state_file),
            "--receipt",
            str(receipt_file),
            "--out",
            str(out_file),
            "--fail-on-error",
        ],
    )
    assert cli.main() == 1
    capsys.readouterr()
    rec1 = json.loads(receipt_file.read_text(encoding="utf-8"))
    assert rec1["outcome"] == "failed"
    assert rec1["is_clean_no_op"] is False
    assert rec1["required_complete"] is False
    assert rec1["required_failures"] == ["hira_notices"]
    assert rec1["sources"]["hira_notices"]["last_success_at"] is None
    assert rec1["sources"]["neca_nhta"]["last_success_at"] is not None

    # 2. Retry failed: re-fetches ONLY hira_notices (reuses neca_nhta from state) -> clean no-op.
    fail_mode["hira_notices"] = False
    fetched_sids.clear()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oph",
            "fetch-signals",
            "--sources",
            "hira_notices",
            "neca_nhta",
            "--state",
            str(state_file),
            "--receipt",
            str(receipt_file),
            "--retry-failed",
            "--fail-on-error",
        ],
    )
    assert cli.main() == 0
    capsys.readouterr()
    assert fetched_sids == ["hira_notices"]
    rec2 = json.loads(receipt_file.read_text(encoding="utf-8"))
    assert rec2["outcome"] == "no_change"
    assert rec2["is_clean_no_op"] is True
    assert rec2["counts"]["sources_reused"] == 1
    assert rec2["sources"]["neca_nhta"]["reused_from_state"] is True

    # 3. Optional source failure only: required_complete=True, all_complete=False, is_clean_no_op=False, --fail-on-error exits 0.
    fail_mode["neca_nhta"] = True
    neca_prev = rec2["sources"]["neca_nhta"]["last_success_at"]
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "oph",
            "fetch-signals",
            "--sources",
            "hira_notices",
            "neca_nhta",
            "--state",
            str(state_file),
            "--receipt",
            str(receipt_file),
            "--fail-on-error",
        ],
    )
    assert cli.main() == 0
    capsys.readouterr()
    rec3 = json.loads(receipt_file.read_text(encoding="utf-8"))
    assert rec3["outcome"] == "no_change_with_optional_gaps"
    assert rec3["is_clean_no_op"] is False
    assert rec3["required_complete"] is True
    assert rec3["all_complete"] is False
    assert rec3["optional_failures"] == ["neca_nhta"]
    assert rec3["sources"]["neca_nhta"]["last_success_at"] == neca_prev


def test_untrusted_source_boundaries_and_secret_redaction_in_receipts(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_GO_KR_KEY", "secret-key-do-not-leak")
    state_file = tmp_path / "state.json"
    receipt_file = tmp_path / "receipt.json"

    def fake_run(argv, **kwargs):
        return CompletedProcess(
            argv,
            22,
            stdout=b"https://apis.data.go.kr/test?serviceKey=secret-key-do-not-leak\n403",
            stderr=b"error secret-key-do-not-leak",
        )

    monkeypatch.setattr(signals.subprocess, "run", fake_run)
    report = signals.fetch_signals(
        only={"hira_drug_price_api"},
        state_path=state_file,
        receipt_path=receipt_file,
    )
    assert report["receipt"]["schema_version"] == 1
    assert "secret-key-do-not-leak" not in state_file.read_text(encoding="utf-8")
    assert "secret-key-do-not-leak" not in receipt_file.read_text(encoding="utf-8")
    for sid in (
        "mohw_health_policy_committee",
        "hira_case_reviews",
        "hira_drug_committee",
        "fss_dispute",
        "kmedi_dispute",
        "kca_dispute",
        "neca_nhta",
    ):
        assert signals.SOURCE_REGISTRY[sid].private_fulltext_only is True


def test_nance_horan_v900_511_curation_and_pitfall_recall(snapshot):
    with closing(sqlite3.connect(snapshot)) as db:
        before = as_of(db, date(2026, 12, 31), entity_id="disease:nance_horan_syndrome")
        assert before["assertions"] == []

        after = as_of(db, date(2027, 1, 1), entity_id="disease:nance_horan_syndrome")
        assert [row["assertion_id"] for row in after["assertions"]] == [
            "register-v900-511-nance-horan"
        ]
        rule = after["assertions"][0]
        assert rule["status"] == "verified"
        assert "511" in rule["summary_ko"]
        assert "NHS" in rule["summary_ko"]
        assert any("진단요양기관" in w for w in rule["pitfall_warnings"])
        assert any("신경학적 장애" in w for w in rule["pitfall_warnings"])
        assert any(e["artifact_id"] == "nhis-registration-2027-01" for e in rule["evidence"])


def test_delayed_partition_retry_retains_original_coverage_boundary(monkeypatch, tmp_path):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    codes = ("S5000", "S5001")
    monkeypatch.setattr(signals, "read_hira_fee_codes", lambda: codes)
    state_file = tmp_path / "state.json"
    fail_s5001 = {"fail": True}

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        term = dict(parse_qsl(urlsplit(url).query))["mdfeeCd"]
        if term == "S5001" and fail_s5001["fail"]:
            raise signals._HttpFailure(28, 0, "")
        return (
            "<response><resultCode>00</resultCode><totalCount>1</totalCount><items>"
            f"<item><mdfeeCd>{term}</mdfeeCd><korNm>수술 {term}</korNm>"
            "<adtStaDd>20260101</adtStaDd><payTpCd>급여</payTpCd><cvalPnt>100.0</cvalPnt></item>"
            "</items></response>"
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)

    # Dec 30: S5000 succeeds, S5001 times out
    r1 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["sources"]["hira_fee_api"]["status"] == "partial_failure"

    # Jan 5 (6 days later, > overlap_days=2): S5001 recovers via --retry-failed
    fail_s5001["fail"] = False
    r2 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        retry_failed=True,
        overlap_days=2,
        now=datetime(2027, 1, 5, 0, 0, tzinfo=UTC),
    )
    s2 = r2["receipt"]["sources"]["hira_fee_api"]
    assert s2["status"] == "ok"
    assert s2["last_success_at"] == "2026-12-30T00:00:00Z"

    # Next normal run on Jan 6 starts from Dec 28 (Dec 30 - 2d), NOT Jan 3 (Jan 5 - 2d).
    r3 = signals.fetch_signals(
        only={"hira_fee_api"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 6, 0, 0, tzinfo=UTC),
    )
    assert r3["receipt"]["sources"]["hira_fee_api"]["window"]["since"] == "2026-12-28"


def test_whole_source_retry_restores_failed_explicit_window(monkeypatch, tmp_path):
    state_file = tmp_path / "state.json"
    should_fail = {"flag": True}

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        if should_fail["flag"]:
            raise signals._HttpFailure(28, 0, "")
        return _hira_notice_page(
            [
                ("8050", "12400", "[행위] 고시 제2026-200호 개정", "2026-10-15"),
                ("8000", "12300", "[행위] 고시 제2026-150호 개정", "2026-09-15"),
            ]
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)

    # Initial run with explicit --since 2026-10-01 fails on Dec 30
    r1 = signals.fetch_signals(
        only={"hira_notices"},
        since=date(2026, 10, 1),
        state_path=state_file,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["sources"]["hira_notices"]["status"] == "failed"
    assert r1["receipt"]["sources"]["hira_notices"]["window"]["since"] == "2026-10-01"

    # Retrying with --retry-failed (without --since) MUST restore 2026-10-01, not default 14d lookback
    should_fail["flag"] = False
    r2 = signals.fetch_signals(
        only={"hira_notices"},
        state_path=state_file,
        retry_failed=True,
        now=datetime(2026, 12, 30, 1, 0, tzinfo=UTC),
    )
    s2 = r2["receipt"]["sources"]["hira_notices"]
    assert s2["status"] == "ok"
    assert s2["window"]["basis"] == "retry_failed_window"
    assert s2["window"]["since"] == "2026-10-01"
    assert [row["board_article_id"] for row in r2["signals"]] == ["12400"]


def test_court_deduplication_preserves_changed_scourt_summary_in_delta(monkeypatch, tmp_path):
    state_file = tmp_path / "state.json"
    scourt_title = {"value": "[민사] 백내장 수술 입원치료비 보험금 기각"}

    def fake_one(sid, spec, cutoff, timeout):
        if sid == "law_prec_api":
            return (
                [
                    {
                        "source_id": "law_prec_api",
                        "case_key": "서울서부지방법원:2024나44829",
                        "court": "서울서부지방법원",
                        "case_number": "2024나44829",
                        "prec_seq": "612965",
                        "title": "서울서부지방법원 2024나44829 보험금",
                        "published_at": "2025-04-11",
                        "url": "https://www.law.go.kr/LSW/precInfoP.do?mode=0&precSeq=612965",
                        "matched_keywords": ["백내장"],
                    }
                ],
                {},
            )
        if sid == "scourt_major_rulings":
            return (
                [
                    {
                        "source_id": "scourt_major_rulings",
                        "case_key": "서울서부지방법원:2024나44829",
                        "court": "서울서부지방법원",
                        "case_number": "2024나44829",
                        "title": scourt_title["value"],
                        "published_at": "2025-11-05",
                        "url": "https://www.scourt.go.kr/portal/dcboard/DcNewsViewAction.work?gubun=44&seqnum=27538&cbub_code=000215",
                        "matched_keywords": ["백내장"],
                    }
                ],
                {},
            )
        raise AssertionError(f"unexpected source {sid}")

    monkeypatch.setattr(signals, "_fetch_one_source", fake_one)

    # Run 1 seeds both sources
    r1 = signals.fetch_signals(
        only={"law_prec_api", "scourt_major_rulings"},
        since=date(2025, 1, 1),
        state_path=state_file,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["outcome"] == "candidates_found"

    # Run 2: law_prec_api is unchanged, but scourt_major_rulings summary is revised -> MUST surface in delta!
    scourt_title["value"] = "[민사] 백내장 수술 입원치료비 보험금 기각(요지 보완)"
    r2 = signals.fetch_signals(
        only={"law_prec_api", "scourt_major_rulings"},
        since=date(2025, 1, 1),
        state_path=state_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["outcome"] == "candidates_found"
    assert r2["receipt"]["is_clean_no_op"] is False
    assert r2["new_or_changed_count"] == 1
    delta_row = r2["new_or_changed_signals"][0]
    assert delta_row["case_key"] == "서울서부지방법원:2024나44829"
    assert delta_row["change_status"] == "changed"
    assert "요지 보완" in delta_row["alternate_title"]


def test_mfds_same_title_different_dates_keep_distinct_identities_and_reach_no_change(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    device_xml = (
        "<response><resultCode>00</resultCode><totalCount>2</totalCount><items>"
        "<item><DEPT_RECEIPT_NO>202600200001</DEPT_RECEIPT_NO><RECALL_ITEM_SEQ>1</RECALL_ITEM_SEQ>"
        "<ITEM_NAME>인공수정체A</ITEM_NAME><REPORT_SUBMIT_DATE>20261220000000</REPORT_SUBMIT_DATE></item>"
        "<item><DEPT_RECEIPT_NO>202600200002</DEPT_RECEIPT_NO><RECALL_ITEM_SEQ>1</RECALL_ITEM_SEQ>"
        "<ITEM_NAME>인공수정체A</ITEM_NAME><REPORT_SUBMIT_DATE>20261229000000</REPORT_SUBMIT_DATE></item>"
        "</items></response>"
    )
    drug_xml = (
        "<response><resultCode>00</resultCode><totalCount>2</totalCount><items>"
        "<item><PRDUCT>인공수정체A</PRDUCT><RECALL_COMMAND_DATE>20261220</RECALL_COMMAND_DATE></item>"
        "<item><PRDUCT>인공수정체A</PRDUCT><RECALL_COMMAND_DATE>20261229</RECALL_COMMAND_DATE></item>"
        "</items></response>"
    )
    for sid, xml in (
        ("mfds_device_recall_api", device_xml),
        ("mfds_drug_recall_api", drug_xml),
    ):
        monkeypatch.setattr(signals, "_http_get", lambda url, _xml=xml, **kw: _xml)
        state_file = tmp_path / f"state_{sid}.json"

        r1 = signals.fetch_signals(
            only={sid},
            since=date(2026, 12, 1),
            state_path=state_file,
            now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
        )
        assert len(r1["signals"]) == 2
        assert len({row["candidate_id"] for row in r1["signals"]}) == 2
        assert r1["new_or_changed_count"] == 2

        # Identical repeat run MUST classify as clean no-op rather than flapping 'changed'.
        r2 = signals.fetch_signals(
            only={sid},
            since=date(2026, 12, 1),
            state_path=state_file,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        assert r2["receipt"]["outcome"] == "no_change"
        assert r2["receipt"]["is_clean_no_op"] is True
        assert r2["new_or_changed_count"] == 0
