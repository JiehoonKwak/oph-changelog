"""Regression tests for the NECA NHTA report-list adapter rewrite."""

from __future__ import annotations

from datetime import UTC, date, datetime

from oph_changelog import signals

_VALID_NEIGHBOR_ROW = (
    "<tr>"
    "<td>HTA-2026-301</td>"
    '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=301">'
    "심장 초음파 신의료기술평가 보고서</a></td>"
    "<td>2026.12.20</td>"
    "</tr>"
)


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
    valid_html = f"<table><tbody>{_VALID_NEIGHBOR_ROW}</tbody></table>"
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


def test_neca_nhta_accepts_legitimate_hta_404_and_title_embedded_date_without_overriding_pub_date(
    monkeypatch,
):
    html = (
        "<table><tbody>"
        "<tr>"
        "<td>HTA-2026-404</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=404">'
        "망막 인공지능 영상 보조진단 (2026.01.01 기준)</a></td>"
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
    # Publication date cell (2026.12.28) MUST win over embedded date in title (2026.01.01).
    assert sig["published_at"] == "2026-12-28"
    assert sig["url"] == (
        "https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=404"
    )
    assert sig["private_fulltext_only"] is True
    assert sig["license_class"] == "proprietary_metadata_only"


def test_neca_nhta_fails_closed_on_unextractable_rows_even_with_valid_neighbor(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "neca_malformed_state.json"
    seed_html = f"<table><tbody>{_VALID_NEIGHBOR_ROW}</tbody></table>"
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": seed_html)
    r_seed = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 12, 1),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    prev_watermark = r_seed["receipt"]["sources"]["neca_nhta"]["last_success_at"]

    # Every malformed case includes _VALID_NEIGHBOR_ROW so zero-recognized-rows cannot mask a bug
    # in row-level malformed detection.
    malformed_cases = [
        (
            "hta_button",
            ("<tr><td>HTA-2026-404</td>"
            '<td><button onclick="viewReport(404)">망막 인공지능 영상 보조진단</button></td>'
            "<td>2026.12.28</td></tr>"),
        ),
        (
            "seq_anchor_without_href",
            ("<tr><td>128</td>"
            '<td><a onclick="fnView(128)">망막 검사</a></td>'
            "<td>2026.12.28</td></tr>"),
        ),
        (
            "seq_button_with_aux_http_attachment",
            ("<tr><td>128</td>"
            '<td><button onclick="fnView(128)">망막 인공지능 영상 보조진단</button>'
            '<a href="/common/fileDown.do?fileId=128">첨부파일</a></td>'
            "<td>2026.12.28</td></tr>"),
        ),
        (
            "download_attr_pdf_beside_button",
            ("<tr><td>HTA-2026-128</td>"
            '<td><button onclick="viewReport(128)">망막 인공지능 영상 보조진단</button>'
            '<a download href="HTA-2026-128.pdf">다운로드</a></td>'
            "<td>2026.12.28</td></tr>"),
        ),
        (
            "download_only_non_ophtho_pdf",
            ("<tr><td>HTA-2026-129</td>"
            '<td><a download href="HTA-2026-129.pdf">다운로드</a></td>'
            "<td>2026.12.28</td></tr>"),
        ),
        (
            "seq_row_level_onclick",
            (
                '<tr onclick="fnView(128)"><td>128</td><td>망막 검사</td><td>2026.12.28</td></tr>'
            ),
        ),
        (
            "seq_outside_prefix_download_only",
            (
                "<tr><td>128</td>"
                '<td><a download href="/common/fileDown.do?fileId=128">다운로드</a></td>'
                "<td>2026.12.28</td></tr>"
            ),
        ),
        (
            "undated_report_with_date_only_in_title",
            ("<tr><td>HTA-2026-406</td>"
            '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=406">'
            "망막 인공지능 영상 보조진단 (2026.01.01 기준)</a></td>"
            "<td>미정</td></tr>"),
        ),
    ]

    for label, bad_row in malformed_cases:
        html = f"<table><tbody>{_VALID_NEIGHBOR_ROW}{bad_row}</tbody></table>"
        monkeypatch.setattr(
            signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8", _h=html: _h
        )
        res = signals.fetch_signals(
            only={"neca_nhta"},
            state_path=state_file,
            now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
        )
        src = res["receipt"]["sources"]["neca_nhta"]
        assert src["status"] == "coverage_gap", f"{label} falsely returned {src['status']}"
        assert src["enumeration"]["coverage_complete"] is False
        assert src["enumeration"]["rows_scanned"] == 1
        assert "unextractable" in (src["coverage_gap"] or "")
        assert src["last_success_at"] == prev_watermark
        assert res["receipt"]["optional_failures"] == ["neca_nhta"]
        assert res["receipt"]["outcome"] == "no_change_with_optional_gaps"


def test_neca_nhta_excludes_unrelated_announcement_rows_including_maintenance_notices(monkeypatch):
    # A valid ophthalmic HTA report MUST be extracted even when an unrelated /alarmservice/ row
    # in the same table announces "시스템 점검 안내" or mentions ophthalmology.
    mixed_html = (
        "<table><tbody>"
        "<tr>"
        "<td>HTA-2026-404</td>"
        '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpView.do?seq=404">'
        "망막 인공지능 영상 보조진단 신의료기술평가 보고서</a></td>"
        "<td>2026.12.28</td>"
        "</tr>"
        "<tr>"
        "<td>공지</td>"
        '<td><a href="/alarmservice/noticeView.do?seq=32" onclick="return openNotice(32)">'
        "시스템 점검 안내</a></td>"
        "<td>2026.12.28</td>"
        "</tr>"
        "<tr>"
        "<td>공지</td>"
        '<td><a href="/alarmservice/noticeView.do?seq=33">안과 홈페이지 이용 안내</a></td>'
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
    assert [s["report_no"] for s in res["signals"]] == ["HTA-2026-404"]
    assert res["receipt"]["outcome"] == "candidates_found"


def test_neca_nhta_rejects_http_200_block_maintenance_error_and_unrelated_boards(
    monkeypatch, tmp_path
):
    bad_pages = [
        # Error page retaining a structurally valid HTA report row exercises chrome block detection
        # independently of the zero-recognized-rows fallback.
        (
            "block_with_valid_table",
            ("<html><head><title>404 Not Found</title></head><body>"
            "<h1>요청하신 페이지를 찾을 수 없습니다.</h1>"
            f"<table><tbody>{_VALID_NEIGHBOR_ROW}</tbody></table></body></html>"),
            "block, error, or maintenance",
        ),
        # Error banner rendered inside <table> alongside a valid report row MUST still fail closed.
        (
            "table_inline_access_denied_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3">Access Denied</td></tr>'
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        # Access Denied page WITH a diagnostic table
        (
            "access_denied_with_table",
            ("<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1>"
            "<table><tbody><tr><td>Incident</td><td>2026-12-28</td></tr></tbody></table></body></html>"),
            "block, error, or maintenance",
        ),
        # Korean maintenance page with homepage link
        (
            "maintenance_page",
            '<html><body><h1>서비스 점검 안내</h1><a href="/">홈으로</a></body></html>',
            "block, error, or maintenance",
        ),
        # Korean 404 retaining official report-list nav link
        (
            "korean_404_with_nav",
            ("<html><body><nav>"
            '<a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpList.do">평가보고서</a>'
            "</nav><p>요청하신 페이지를 찾을 수 없습니다.</p></body></html>"),
            "block, error, or maintenance",
        ),
        # Timestamped incident-ID table without error banner
        (
            "incident_table",
            "<table><tbody><tr><td>INC-2026-999</td><td>2026-12-28</td></tr></tbody></table>",
            "0 recognized report rows",
        ),
        # Standalone unrelated announcement board (/alarmservice/)
        (
            "standalone_alarmservice",
            ("<table><tbody><tr><td>32</td>"
            '<td><a href="/alarmservice/noticeView.do?seq=32">홈페이지 이용 안내</a></td>'
            "<td>2026.12.28</td></tr></tbody></table>"),
            "0 recognized report rows",
        ),
        # Legacy standalone anchor without report row or date
        (
            "legacy_anchor",
            '<a href="/nhta/1">일반 공지</a>',
            "0 recognized report rows",
        ),
    ]

    for label, html, expected_gap in bad_pages:
        state_file = tmp_path / f"bad_{label}.json"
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
        assert src["status"] == "coverage_gap", f"{label} falsely returned {src['status']}"
        assert src["enumeration"]["coverage_complete"] is False
        assert expected_gap in (src["coverage_gap"] or "")
        assert src["last_success_at"] is None
        assert res["receipt"]["optional_failures"] == ["neca_nhta"]
        assert res["receipt"]["is_clean_no_op"] is False
