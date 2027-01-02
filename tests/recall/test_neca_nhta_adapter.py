"""Regression tests for the NECA NHTA report-list adapter rewrite."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime

import pytest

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
        "<span>시스템 점검 안내</span></a></td>"
        "<td>2026.12.28</td>"
        '<td><a href="javascript:void(0);" onclick="downloadFile(\'32\', \'F\')">첨부</a></td>'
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
        # Unlinked inline maintenance banner inside <table> alongside a valid report row AND a
        # linked /alarmservice/ announcement row MUST fail closed as coverage_gap.
        (
            "table_inline_maintenance_with_valid_and_announcement_neighbors",
            (
                "<table><tbody>"
                '<tr><td colspan="3">시스템 점검 중입니다</td></tr>'
                "<tr><td>공지</td>"
                '<td><a href="/alarmservice/noticeView.do?seq=32" onclick="return openNotice(32)">'
                "일반 공지</a></td><td>2026.12.28</td></tr>"
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        # Table caption / header maintenance banner alongside valid report row MUST fail closed.
        (
            "table_caption_maintenance_with_valid_neighbor",
            (
                "<table><caption>서비스 점검 중입니다</caption>"
                f"<tbody>{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        (
            "table_header_maintenance_with_valid_neighbor",
            (
                "<table><thead><tr><th colspan=\"3\">시스템 점검 중입니다</th></tr></thead>"
                f"<tbody>{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        # Root homepage link AND actual portal homepage (/portalservice/dashboard/mainPage.do)
        # wrapping maintenance text inside a table MUST still fail closed.
        (
            "table_root_link_maintenance_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3"><a href="/">서비스 점검 중입니다</a></td></tr>'
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        (
            "table_portal_homepage_link_maintenance_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3"><a href="/portalservice/dashboard/mainPage.do">'
                "시스템 점검 중입니다</a></td></tr>"
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        # Non-detail /alarmservice/ listing routes (e.g. bbsList.do, relSttList.do) and empty-seq
        # notice links MUST NOT be exempted from inline table maintenance detection.
        (
            "table_alarmservice_bbslist_maintenance_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3"><a href="/alarmservice/all/bbsList.do">'
                "시스템 점검 중입니다</a></td></tr>"
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        (
            "table_alarmservice_relsttlist_maintenance_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3"><a href="/alarmservice/common/relSttList.do">'
                "서비스 점검 중입니다</a></td></tr>"
                f"{_VALID_NEIGHBOR_ROW}</tbody></table>"
            ),
            "block, error, or maintenance",
        ),
        (
            "table_alarmservice_empty_seq_maintenance_with_valid_neighbor",
            (
                "<table><tbody>"
                '<tr><td colspan="3"><a href="/alarmservice/noticeView.do?seq=">'
                "시스템 점검 중입니다</a></td></tr>"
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
        # Seed a prior verified checkpoint so every failure case proves last_success_at does not advance.
        seed_html = f"<table><tbody>{_VALID_NEIGHBOR_ROW}</tbody></table>"
        monkeypatch.setattr(
            signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8", _s=seed_html: _s
        )
        r_seed = signals.fetch_signals(
            only={"neca_nhta"},
            since=date(2026, 12, 1),
            state_path=state_file,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        prev_watermark = r_seed["receipt"]["sources"]["neca_nhta"]["last_success_at"]
        assert prev_watermark is not None

        monkeypatch.setattr(
            signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8", _h=html: _h
        )
        res = signals.fetch_signals(
            only={"neca_nhta"},
            state_path=state_file,
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        src = res["receipt"]["sources"]["neca_nhta"]
        assert src["status"] == "coverage_gap", f"{label} falsely returned {src['status']}"
        assert src["enumeration"]["coverage_complete"] is False
        assert expected_gap in (src["coverage_gap"] or "")
        assert src["last_success_at"] == prev_watermark
        assert res["receipt"]["optional_failures"] == ["neca_nhta"]
        assert res["receipt"]["is_clean_no_op"] is False


def test_neca_nhta_parses_live_gotodetail_markup_and_paginates_cleanly(monkeypatch, tmp_path):
    # Live NECA interleaves HTA, RR, and PV report series by (report_year DESC, seq DESC), NOT by
    # publication date: page 2 can have a June 5 row while page 3 has a July 7 ophthalmic PV report.
    # Commented-out maintenance banners MUST be ignored as non-visible HTML comments.
    page1_html = (
        "<!-- 시스템 점검 중입니다 -->"
        "<table><tbody>"
        "<tr>"
        '<td><span class="hiddenTitle">보고서번호</span>HTA-2026-19</td>'
        '<td class="tal al_l -td-title"><span class="hiddenTitle">보고서명</span>'
        '<a href="#" onclick="goToDetail(\'1179\')" class="view_pub_info" id="1179">'
        "미세카테터를 이용한 내측 접근식 슈렘관 성형술</a></td>"
        '<td><span class="hiddenTitle">작성일</span>2026.10.07</td>'
        '<td><span class="hiddenTitle">조회수</span>318</td>'
        '<td><span class="hiddenTitle">첨부파일</span>'
        '<a href="javascript:void(0);" onclick="downloadFile(\'1179\', \'F\')">전문</a></td>'
        "</tr>"
        "</tbody></table>"
        '<nav class="paginationWrap"><ul>'
        '<li><button type="button" onclick="fnLinkPage(1)">1</button></li>'
        '<li><button type="button" onclick="fnLinkPage(2)">2</button></li>'
        "</ul></nav>"
    )
    page2_html = (
        "<table><tbody>"
        "<tr>"
        '<td><span class="hiddenTitle">보고서번호</span>HTA-2026-8</td>'
        '<td class="tal al_l -td-title"><span class="hiddenTitle">보고서명</span>'
        '<a href="#" onclick="goToDetail(\'1163\')" class="view_pub_info" id="1163">'
        "극초단파 자궁근종용해술</a></td>"
        '<td><span class="hiddenTitle">작성일</span>2026.06.05</td>'
        '<td><span class="hiddenTitle">조회수</span>210</td>'
        '<td><span class="hiddenTitle">첨부파일</span>'
        '<a href="javascript:void(0);" onclick="downloadFile(\'1163\', \'F\')">전문</a></td>'
        "</tr>"
        "</tbody></table>"
        '<nav class="paginationWrap"><ul>'
        '<li><button type="button" onclick="fnLinkPage(3)">3</button></li>'
        "</ul></nav>"
    )
    page3_html = (
        "<table><tbody>"
        "<tr>"
        '<td><span class="hiddenTitle">보고서번호</span>PV-2026-3</td>'
        '<td class="tal al_l -td-title"><span class="hiddenTitle">보고서명</span>'
        '<a href="#" onclick="goToDetail(\'1168\')" class="view_pub_info" id="1168">'
        "안저영상을 활용한 인공지능기반 안질환 선별</a></td>"
        '<td><span class="hiddenTitle">작성일</span>2026.07.07</td>'
        '<td><span class="hiddenTitle">조회수</span>412</td>'
        '<td><span class="hiddenTitle">첨부파일</span>'
        '<a href="javascript:void(0);" onclick="downloadFile(\'1168\', \'F\')">전문</a></td>'
        "</tr>"
        "</tbody></table>"
        '<nav class="paginationWrap"><ul>'
        '<li><button type="button" onclick="fnLinkPage(4)">4</button></li>'
        "</ul></nav>"
    )
    page4_html = (
        "<table><tbody>"
        "<tr>"
        '<td><span class="hiddenTitle">보고서번호</span>HTA-2024-47</td>'
        '<td class="tal al_l -td-title"><span class="hiddenTitle">보고서명</span>'
        '<a href="#" onclick="goToDetail(\'1040\')" class="view_pub_info" id="1040">'
        "이전 연도 심장 초음파 보고서</a></td>"
        '<td><span class="hiddenTitle">작성일</span>2024.11.29</td>'
        '<td><span class="hiddenTitle">조회수</span>150</td>'
        "</tr>"
        "</tbody></table>"
        '<nav class="paginationWrap"><ul>'
        '<li><button type="button" onclick="fnLinkPage(5)">5</button></li>'
        "</ul></nav>"
    )
    seen_urls: list[str] = []

    def paged_get(url, *, timeout=20.0, encoding="utf-8"):
        seen_urls.append(url)
        if "pageIndex=2" in url:
            return page2_html
        if "pageIndex=3" in url:
            return page3_html
        if "pageIndex=4" in url:
            return page4_html
        return page1_html

    monkeypatch.setattr(signals, "_http_get", paged_get)
    res = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 7, 1),
        max_pages=5,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    # MUST NOT stop on page 2 (2026-06-05 < 2026-07-01); MUST continue past 2026/2025 to page 4 (2024)
    # and stop cleanly before page 5.
    assert seen_urls == [
        signals.NECA_NHTA_REPORTS_URL,
        f"{signals.NECA_NHTA_REPORTS_URL}?pageIndex=2",
        f"{signals.NECA_NHTA_REPORTS_URL}?pageIndex=3",
        f"{signals.NECA_NHTA_REPORTS_URL}?pageIndex=4",
    ]
    src = res["receipt"]["sources"]["neca_nhta"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["pages_fetched"] == 4
    assert src["enumeration"]["rows_scanned"] == 4
    by_no = {sig["report_no"]: sig for sig in res["signals"]}
    assert set(by_no.keys()) == {"HTA-2026-19", "PV-2026-3"}
    assert by_no["HTA-2026-19"]["published_at"] == "2026-10-07"
    assert by_no["HTA-2026-19"]["url"] == (
        "https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/"
        "pblcNmdltchEvlRptpDetail.do?pblctnSeq=1179"
    )
    assert by_no["PV-2026-3"]["published_at"] == "2026-07-07"
    assert by_no["PV-2026-3"]["url"] == (
        "https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/"
        "pblcNmdltchEvlRptpDetail.do?pblctnSeq=1168"
    )

    # Hitting max_pages=2 while still in report year 2026 MUST fail closed without advancing watermark.
    res_cap = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 7, 1),
        max_pages=2,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    cap_src = res_cap["receipt"]["sources"]["neca_nhta"]
    assert cap_src["status"] == "coverage_gap"
    assert "max_pages=2" in (cap_src["coverage_gap"] or "")

    # Broken pagination repeating page 1 rows on page 2 before crossing report-year boundary MUST fail closed.
    monkeypatch.setattr(signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8": page1_html)
    res_stall = signals.fetch_signals(
        only={"neca_nhta"},
        since=date(2026, 7, 1),
        max_pages=5,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    stall_src = res_stall["receipt"]["sources"]["neca_nhta"]
    assert stall_src["status"] == "coverage_gap"
    assert "stalled" in (stall_src["coverage_gap"] or "")

    # Malformed goToDetail(''), empty/missing direct detail identifiers, or downloadFile-only row
    # MUST fail closed even alongside a valid neighbor.
    for bad_row in (
        (
            '<tr><td>HTA-2026-28</td><td><a href="#" onclick="goToDetail(\'\')">망막 검사</a></td>'
            "<td>2026.12.28</td></tr>"
        ),
        (
            "<tr><td>HTA-2026-29</td>"
            '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpDetail.do?pblctnSeq=">'
            "망막 인공지능 보조진단</a></td><td>2026.12.28</td></tr>"
        ),
        (
            "<tr><td>HTA-2026-30</td>"
            '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpDetail.do">'
            "망막 인공지능 보조진단</a></td><td>2026.12.28</td></tr>"
        ),
        (
            "<tr><td>HTA-2026-31</td>"
            '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpDetail.do?id=1179">'
            "미세카테터를 이용한 내측 접근식 슈렘관 성형술</a></td><td>2026.10.07</td></tr>"
        ),
        (
            "<tr><td>HTA-2026-32</td>"
            '<td><a href="/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpDetail.do?seq=1179">'
            "미세카테터를 이용한 내측 접근식 슈렘관 성형술</a></td><td>2026.10.07</td></tr>"
        ),
        (
            "<tr><td>128</td>"
            '<td><a href="javascript:void(0);" onclick="downloadFile(\'128\', \'F\')">전문</a></td>'
            "<td>2026.12.28</td></tr>"
        ),
    ):
        html = f"<table><tbody>{_VALID_NEIGHBOR_ROW}{bad_row}</tbody></table>"
        monkeypatch.setattr(
            signals, "_http_get", lambda url, *, timeout=20.0, encoding="utf-8", _h=html: _h
        )
        r_bad = signals.fetch_signals(
            only={"neca_nhta"},
            since=date(2026, 12, 1),
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        assert r_bad["receipt"]["sources"]["neca_nhta"]["status"] == "coverage_gap"


def test_neca_fetch_bytes_uses_agent_browser_on_waf_400_and_closes_session(monkeypatch):
    # 1. curl HTTP 400 + agent-browser present -> opens isolated session, evaluates HTML, closes session.
    commands: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        commands.append(list(cmd))
        if cmd[0] == "curl":
            return subprocess.CompletedProcess(cmd, 22, stdout=b"<html>400</html>\n400", stderr=b"")
        if "open" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
        if "eval" in cmd:
            inner = json.dumps(
                {
                    "url": signals.NECA_NHTA_REPORTS_URL,
                    "status": 200,
                    "html": "<html><body><table><tbody></tbody></table></body></html>",
                }
            )
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps({"success": True, "data": {"result": inner}}), stderr=""
            )
        if "close" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr(signals.subprocess, "run", fake_run)
    monkeypatch.setattr(
        signals.shutil,
        "which",
        lambda name: "/usr/bin/agent-browser" if name == "agent-browser" else None,
    )

    raw = signals.fetch_bytes(signals.NECA_NHTA_REPORTS_URL, timeout=15.0)
    assert b"<table><tbody></tbody></table>" in raw
    assert [c[0] for c in commands] == [
        "curl",
        "/usr/bin/agent-browser",
        "/usr/bin/agent-browser",
        "/usr/bin/agent-browser",
    ]
    assert commands[1][3] == "open"
    assert commands[2][3] == "eval"
    assert commands[3][3] == "close"
    assert commands[1][2] == commands[2][2] == commands[3][2]  # same isolated session ID

    # 2. curl HTTP 400 without agent-browser installed -> propagates original HTTP 400 _HttpFailure.
    monkeypatch.setattr(signals.shutil, "which", lambda name: None)
    with pytest.raises(signals._HttpFailure) as exc_info:
        signals.fetch_bytes(signals.NECA_NHTA_REPORTS_URL, timeout=15.0)
    assert exc_info.value.status == 400

    # 3. Any browser fallback failure (open failure, missing/null/0/403 status, HTTP downgrade,
    # off-host redirect) MUST close the session AND preserve the original curl HTTP 400 diagnostic.
    monkeypatch.setattr(signals.shutil, "which", lambda name: "/usr/bin/agent-browser")
    open_closed = {"flag": False}

    def open_fail_run(cmd, **kwargs):
        if cmd[0] == "curl":
            return subprocess.CompletedProcess(cmd, 22, stdout=b"400\n400", stderr=b"")
        if "open" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="launch failed")
        if "close" in cmd:
            open_closed["flag"] = True
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(cmd)

    monkeypatch.setattr(signals.subprocess, "run", open_fail_run)
    with pytest.raises(signals._HttpFailure) as open_exc:
        signals.fetch_bytes(signals.NECA_NHTA_REPORTS_URL, timeout=15.0)
    assert open_exc.value.status == 400
    assert open_closed["flag"] is True

    for bad_payload in (
        {"url": "http://hta.neca.re.kr/downgrade", "status": 200, "html": "<html></html>"},
        {"url": "https://evil.example/phish", "status": 200, "html": "<html></html>"},
        {"url": signals.NECA_NHTA_REPORTS_URL, "status": None, "html": "<html><table></table></html>"},
        {"url": signals.NECA_NHTA_REPORTS_URL, "status": 0, "html": "<html><table></table></html>"},
        {"url": signals.NECA_NHTA_REPORTS_URL, "status": 403, "html": "<html>Forbidden</html>"},
    ):
        closed = {"flag": False}

        def bad_browser_run(cmd, _p=bad_payload, _cl=closed, **kwargs):
            if cmd[0] == "curl":
                return subprocess.CompletedProcess(cmd, 22, stdout=b"400\n400", stderr=b"")
            if "open" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
            if "eval" in cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"success": True, "data": {"result": json.dumps(_p)}}),
                    stderr="",
                )
            if "close" in cmd:
                _cl["flag"] = True
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            raise AssertionError(cmd)

        monkeypatch.setattr(signals.subprocess, "run", bad_browser_run)
        with pytest.raises(signals._HttpFailure) as bad_exc:
            signals.fetch_bytes(signals.NECA_NHTA_REPORTS_URL, timeout=15.0)
        assert bad_exc.value.status == 400
        assert closed["flag"] is True

    # 4. Direct curl HTTP 200 MUST NOT invoke agent-browser.
    def curl_200(cmd, **kwargs):
        assert cmd[0] == "curl"
        return subprocess.CompletedProcess(cmd, 0, stdout=b"<html>ok</html>\n200", stderr=b"")

    monkeypatch.setattr(signals.subprocess, "run", curl_200)
    assert signals.fetch_bytes(signals.NECA_NHTA_REPORTS_URL, timeout=15.0) == b"<html>ok</html>"
