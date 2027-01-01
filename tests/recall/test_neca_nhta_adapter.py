"""Regression tests for the NECA NHTA report-list adapter rewrite."""

from __future__ import annotations

from datetime import UTC, date, datetime

from oph_changelog import signals


def test_neca_nhta_spec_points_to_migrated_portal_and_reports_waf_400_honestly(
    monkeypatch, tmp_path
):
    spec = signals.SOURCE_REGISTRY["neca_nhta"]
    assert spec.url == signals.NECA_NHTA_REPORTS_URL
    assert spec.url.startswith("https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/")
    assert spec.required is False
    assert spec.private_fulltext_only is True

    state_file = tmp_path / "neca_state.json"

    # Seed a prior verified checkpoint so we can prove WAF HTTP 400 preserves the watermark.
    valid_html = (
        "<table><tbody><tr>"
        "<td>HTA-2026-301</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
        "심장 초음파 신의료기술평가 보고서</a></td>"
        "<td>2026.12.20</td>"
        "</tr></tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": valid_html)
    r1 = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 12, 1),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    prev_watermark = r1["receipt"]["sources"]["neca_nhta"]["last_success_at"]
    assert r1["receipt"]["sources"]["neca_nhta"]["status"] == "ok"
    assert prev_watermark is not None

    def waf_400(url, *, timeout=20.0, encoding="utf-8"):
        assert url == signals.NECA_NHTA_REPORTS_URL
        raise signals._HttpFailure(22, 400, "")

    monkeypatch.setattr(signals, "_http_get", waf_400)
    r2 = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    rec2 = r2["receipt"]
    assert rec2["outcome"] == "no_change_with_optional_gaps"
    assert rec2["is_clean_no_op"] is False
    assert rec2["required_complete"] is True
    assert rec2["optional_failures"] == ["neca_nhta"]
    assert rec2["sources"]["neca_nhta"]["status"] == "failed"
    assert rec2["sources"]["neca_nhta"]["last_success_at"] == prev_watermark
    assert "400" in r2["errors"]["neca_nhta"]


def test_neca_nhta_accepts_legitimate_hta_404_report_and_respects_cutoff(monkeypatch):
    html = (
        "<table><tbody>"
        "<tr>"
        "<td>HTA-2026-404</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=404">'
        "망막 인공지능 영상 보조진단 신의료기술평가 보고서</a></td>"
        "<td>2026.12.28</td>"
        "</tr>"
        "<tr>"
        "<td>HTA-2026-350</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=350">'
        "백내장 다초점 인공수정체 평가 보고서</a></td>"
        "<td>2026.12.10</td>"
        "</tr>"
        "</tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": html)

    res = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 12, 20),
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    src = res["receipt"]["sources"]["neca_nhta"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["rows_scanned"] == 2
    assert res["receipt"]["outcome"] == "candidates_found"
    assert len(res["signals"]) == 1
    sig = res["signals"][0]
    assert sig["report_no"] == "HTA-2026-404"
    assert sig["published_at"] == "2026-12-28"
    assert sig["url"] == (
        "https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=404"
    )
    assert sig["private_fulltext_only"] is True
    assert sig["license_class"] == "proprietary_metadata_only"


def test_neca_nhta_fails_closed_when_hta_row_uses_button_or_unextractable_link(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "neca_button_state.json"
    seed_html = (
        "<table><tbody><tr>"
        "<td>HTA-2026-301</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
        "심장 초음파 신의료기술평가 보고서</a></td>"
        "<td>2026.12.20</td>"
        "</tr></tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": seed_html)
    r_seed = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 12, 1),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    prev_watermark = r_seed["receipt"]["sources"]["neca_nhta"]["last_success_at"]

    # Recognized HTA row with <button onclick=...> instead of <a href> MUST fail closed
    # as coverage_gap without advancing last_success_at.
    button_html = (
        "<table><tbody><tr>"
        "<td>HTA-2026-404</td>"
        '<td><button onclick="viewReport(404)">망막 인공지능 영상 보조진단</button></td>'
        "<td>2026.12.28</td>"
        "</tr></tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": button_html)
    r_btn = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_btn["receipt"]["sources"]["neca_nhta"]["status"] == "coverage_gap"
    assert r_btn["receipt"]["sources"]["neca_nhta"]["enumeration"]["coverage_complete"] is False
    assert r_btn["receipt"]["sources"]["neca_nhta"]["last_success_at"] == prev_watermark
    assert r_btn["receipt"]["optional_failures"] == ["neca_nhta"]
    assert r_btn["receipt"]["outcome"] == "no_change_with_optional_gaps"

    # Mixed valid non-ophthalmic HTA row + sequential-ID button row MUST also fail closed.
    mixed_button_html = (
        "<table><tbody>"
        "<tr>"
        "<td>HTA-2026-301</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
        "심장 초음파 신의료기술평가 보고서</a></td>"
        "<td>2026.12.20</td>"
        "</tr>"
        "<tr>"
        "<td>128</td>"
        '<td><button onclick="fnView(128)">망막 인공지능 영상 보조진단</button></td>'
        "<td>2026.12.28</td>"
        "</tr>"
        "</tbody></table>"
    )
    monkeypatch.setattr(
        signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": mixed_button_html
    )
    r_mixed = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_mixed["receipt"]["sources"]["neca_nhta"]["status"] == "coverage_gap"
    assert r_mixed["receipt"]["sources"]["neca_nhta"]["last_success_at"] == prev_watermark

    # Button title + PDF download-only link under /publicationservice/pblcnmdltchevl/ MUST NOT
    # masquerade as a detail page link; it MUST fail closed as coverage_gap.
    download_only_html = (
        "<table><tbody><tr>"
        "<td>HTA-2026-405</td>"
        '<td><button onclick="viewReport(405)">망막 인공지능 영상 보조진단</button>'
        '<a href="/publicationservice/pblcnmdltchevl/download.do?fileId=405">다운로드</a></td>'
        "<td>2026.12.28</td>"
        "</tr></tbody></table>"
    )
    monkeypatch.setattr(
        signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": download_only_html
    )
    r_dl = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_dl["receipt"]["sources"]["neca_nhta"]["status"] == "coverage_gap"
    assert r_dl["receipt"]["sources"]["neca_nhta"]["last_success_at"] == prev_watermark

    # Report detail link missing a parseable date MUST also fail closed.
    undated_html = (
        "<table><tbody><tr>"
        "<td>HTA-2026-406</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=406">'
        "망막 인공지능 영상 보조진단</a></td>"
        "<td>미정</td>"
        "</tr></tbody></table>"
    )
    monkeypatch.setattr(
        signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": undated_html
    )
    r_undated = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_undated["receipt"]["sources"]["neca_nhta"]["status"] == "coverage_gap"
    assert r_undated["receipt"]["sources"]["neca_nhta"]["last_success_at"] == prev_watermark


def test_neca_nhta_excludes_unrelated_announcement_rows_in_mixed_table(monkeypatch):
    # A valid non-ophthalmic HTA report row MUST NOT authorize an unrelated /alarmservice/ notice
    # in the same table to be emitted as an NECA HTA candidate.
    mixed_html = (
        "<table><tbody>"
        "<tr>"
        "<td>HTA-2026-301</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
        "심장 초음파 신의료기술평가 보고서</a></td>"
        "<td>2026.12.28</td>"
        "</tr>"
        "<tr>"
        "<td>공지</td>"
        '<td><a href="/alarmservice/noticeView.do?seq=32">안과 홈페이지 이용 안내</a></td>'
        "<td>2026.12.28</td>"
        "</tr>"
        "</tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": mixed_html)
    res = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 12, 1),
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    src = res["receipt"]["sources"]["neca_nhta"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["rows_scanned"] == 1
    assert res["signals"] == []
    assert res["receipt"]["outcome"] == "no_change"


def test_neca_nhta_rejects_http_200_block_maintenance_error_and_unrelated_boards(
    monkeypatch, tmp_path
):
    bad_pages = [
        # Access Denied page WITH a diagnostic table
        (
            "<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1>"
            "<table><tbody><tr><td>Incident</td><td>2026-12-28</td></tr></tbody></table></body></html>"
        ),
        # Korean maintenance page with homepage link
        '<html><body><h1>서비스 점검 안내</h1><a href="/">홈으로</a></body></html>',
        # Korean 404 retaining official report-list nav link
        (
            "<html><body><nav>"
            '<a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpList.do">평가보고서</a>'
            "</nav><p>요청하신 페이지를 찾을 수 없습니다.</p></body></html>"
        ),
        # Timestamped incident-ID table without error banner
        "<table><tbody><tr><td>INC-2026-999</td><td>2026-12-28</td></tr></tbody></table>",
        # Standalone unrelated announcement board (/alarmservice/)
        (
            "<table><tbody><tr><td>32</td>"
            '<td><a href="/alarmservice/noticeView.do?seq=32">홈페이지 이용 안내</a></td>'
            "<td>2026.12.28</td></tr></tbody></table>"
        ),
        # Legacy standalone anchor without report row or date
        '<a href="/nhta/1">일반 공지</a>',
    ]

    for idx, html in enumerate(bad_pages):
        state_file = tmp_path / f"bad_{idx}.json"
        monkeypatch.setattr(
            signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8", _h=html: _h
        )
        res = signals.fetch_signals(
            only={"neca_nhta"},
            since=date(2026, 12, 1),
            state_path=state_file,
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        src = res["receipt"]["sources"]["neca_nhta"]
        assert src["status"] == "coverage_gap", f"bad_pages[{idx}] falsely returned {src['status']}"
        assert src["enumeration"]["coverage_complete"] is False
        assert src["last_success_at"] is None
        assert res["receipt"]["optional_failures"] == ["neca_nhta"]
        assert res["receipt"]["is_clean_no_op"] is False
