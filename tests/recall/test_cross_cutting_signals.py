"""Offline deterministic tests for 2-channel cross-cutting profiles, resilient board/law collectors, and archive bridge."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from oph_changelog import freshness, profiles, signals
from oph_changelog.archive import audit, services


def _fss_press_page(rows: list[tuple[str, str, str, str, str]]) -> str:
    body = "".join(
        f"<tr><td>{num}</td>"
        f'<td><a href="./view.do?menuNo=200218&nttId={ntt_id}&pageIndex=2&srchWrd=test">{title}</a></td>'
        f"<td>{dept}</td><td>{dt}</td>"
        f'<td>{att_html}</td></tr>'
        for num, ntt_id, title, dept, dt, att_html in (
            (num, ntt_id, title, dept, dt, att_html)
            for num, ntt_id, title, dept, dt in rows
            for att_html in [
                f'<a href="/fss/cmmn/file/fileDown.do?atchFileId=F{ntt_id}&fileSn=1" title="{title}.hwp">첨부</a>'
            ]
        )
    )
    return f'<html><body><table class="list-data"><tbody>{body}</tbody></table></body></html>'


def _fsc_press_page(items: list[tuple[str, str, str, str]]) -> str:
    # Include a header/divider <li> without any subject link to exercise empty_row_skip_without_link=True.
    lis = ['<li class="list-header"><span>구분</span></li>']
    for post_id, title, dt, file_id in items:
        lis.append(
            "<li>"
            '<div class="cont">'
            f'<div class="subject"><a href="/no010101/{post_id}?curPage=1&srchCnd=1">{title}</a></div>'
            f'<div class="day">{dt}</div>'
            f'<a href="/comm/getFile?srvcId=BBSTY1&upperNo={post_id}&fileTy=ATTACH&fileNo={file_id}" title="보도자료_{file_id}.pdf">PDF</a>'
            "</div>"
            "</li>"
        )
    return f'<html><body><div class="board-list-wrap"><ul>{"".join(lis)}</ul></div></body></html>'


def test_fss_press_page2_recovers_eye_free_cross_cutting_rejects_noise_and_tags_both(
    monkeypatch,
):
    pages = {
        1: _fss_press_page(
            [
                ("500", "20001", "은행권 예대금리차 비교공시 개선 방안", "은행감독국", "2026-12-30"),
                ("499", "20002", "증권사 임직원 불공정거래 제재 결과", "자본시장조사국", "2026-12-29"),
                ("498", "20003", "백내장 다초점렌즈 실손보험 의료자문 분쟁 예방 안내", "보험감독국", "2026-12-29"),
            ]
        ),
        2: _fss_press_page(
            [
                ("497", "20004", "보험회사의 공정한 의료자문 표준내부통제기준 제정 안내", "보험감독국", "2026-12-28"),
                ("496", "20005", "가계대출 금리 동향 안내", "은행감독국", "2026-12-20"),
            ]
        ),
    }

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        return pages[int(qs.get("pageIndex", "1"))]

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"fss_press"},
        since=date(2026, 12, 27),
        max_pages=5,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )

    assert not report["errors"]
    src = report["receipt"]["sources"]["fss_press"]
    assert src["status"] == "ok"
    assert src["enumeration"]["pages_fetched"] == 2
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["cursor_after"] == {"max_article_id": 20005}

    by_id = {row["board_article_id"]: row for row in report["signals"]}
    assert set(by_id) == {"20003", "20004"}

    # Eye-keyword-free page-2 notice recovered via cross_cutting channel
    cc = by_id["20004"]
    assert cc["match_channel"] == "cross_cutting"
    assert cc["matched_workflows"] == ["workflow:indemnity_medical_consultation"]
    # Relative ./view.do resolved and transient pageIndex/srchWrd stripped
    assert cc["url"] == "https://www.fss.or.kr/fss/bbs/B0000188/view.do?menuNo=200218&nttId=20004"

    # Dual-channel match preserves match_channel="both"
    both = by_id["20003"]
    assert both["match_channel"] == "both"
    assert "workflow:indemnity_medical_consultation" in both["matched_workflows"]
    assert "백내장" in both["matched_keywords"]


def test_attachment_change_on_existing_notice_surfaces_as_changed(
    monkeypatch, tmp_path: Path
):
    state_file = tmp_path / "state.json"
    current_file = {"sn": "1", "name": "의료자문_표준내부통제기준_v1.hwp"}

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        return (
            '<html><body><table class="list-data"><tbody>'
            '<tr><td>500</td>'
            '<td><a href="./view.do?menuNo=200218&nttId=30001">의료자문 표준내부통제기준 제정 안내</a></td>'
            "<td>보험감독국</td><td>2026-12-29</td>"
            f'<td><a href="/fss/cmmn/file/fileDown.do?atchFileId=A1&fileSn={current_file["sn"]}" '
            f'title="{current_file["name"]}">첨부</a></td></tr>'
            '<tr><td>499</td>'
            '<td><a href="./view.do?menuNo=200218&nttId=30000">은행권 예대금리차 공시</a></td>'
            "<td>은행감독국</td><td>2026-12-20</td><td></td></tr>"
            "</tbody></table></body></html>"
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)

    r1 = signals.fetch_signals(
        only={"fss_press"},
        since=date(2026, 12, 28),
        state_path=state_file,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["outcome"] == "candidates_found"
    assert r1["new_or_changed_count"] == 1
    cid = r1["signals"][0]["candidate_id"]
    fp1 = r1["signals"][0]["fingerprint"]

    # Unchanged run -> clean no-op
    r2 = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2026, 12, 30, 6, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["outcome"] == "no_change"
    assert r2["new_or_changed_count"] == 0

    # Attachment revised in place (same nttId, same title) -> fingerprint changes, surfaces as changed
    current_file["sn"] = "2"
    current_file["name"] = "의료자문_표준내부통제기준_v2_수정.hwp"
    r3 = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
    )
    assert r3["receipt"]["outcome"] == "candidates_found"
    assert r3["new_or_changed_count"] == 1
    changed = r3["new_or_changed_signals"][0]
    assert changed["candidate_id"] == cid
    assert changed["change_status"] == "changed"
    assert changed["fingerprint"] != fp1


def test_truncated_crawl_and_repeated_page_report_coverage_gap_without_advancing_watermark(
    monkeypatch, tmp_path: Path
):
    state_file = tmp_path / "state.json"
    seed_ts = "2026-12-28T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fss_press": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                        "cursor": {"max_article_id": 19999},
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    page1 = _fss_press_page(
        [("500", "20010", "의료자문 표준내부통제기준 안내", "보험감독국", "2026-12-30")]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: page1)

    # 1. Truncated at max_pages=1 before reaching cutoff -> coverage_gap, watermark preserved
    r_trunc = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        max_pages=1,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    s_trunc = r_trunc["receipt"]["sources"]["fss_press"]
    assert s_trunc["status"] == "coverage_gap"
    assert s_trunc["enumeration"]["coverage_complete"] is False
    assert "max_pages=1" in (s_trunc["coverage_gap"] or "")
    assert s_trunc["last_success_at"] == seed_ts
    assert s_trunc["enumeration"]["cursor_after"] == {"max_article_id": 19999}

    # 2. Repeated identical page on page 2 -> repeated_page coverage_gap, watermark preserved
    r_rep = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        max_pages=3,
        now=datetime(2026, 12, 31, 1, 0, tzinfo=UTC),
    )
    s_rep = r_rep["receipt"]["sources"]["fss_press"]
    assert s_rep["status"] == "coverage_gap"
    assert s_rep["enumeration"]["coverage_complete"] is False
    assert "repeated_page" in (s_rep["coverage_gap"] or "")
    assert s_rep["last_success_at"] == seed_ts


def test_fss_and_fsc_missing_board_container_fails_closed(monkeypatch):
    waf_html = "<html><body><h1>Access Denied</h1><p>웹방화벽에 의해 접근이 차단되었습니다.</p><a href='/'>홈</a></body></html>"
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: waf_html)

    report = signals.fetch_signals(
        only={"fss_press", "fsc_press"},
        since=date(2026, 12, 20),
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    for sid in ("fss_press", "fsc_press"):
        assert sid in report["errors"]
        assert "expected board structure missing" in report["errors"][sid]
        src = report["receipt"]["sources"][sid]
        assert src["status"] == "failed"
        assert src["enumeration"]["coverage_complete"] is False


def test_fsc_press_and_mohw_rollup_board_adapters(monkeypatch):
    fsc_html = _fsc_press_page(
        [
            ("83001", "실손보험 청구 전산화 2단계 시행 안내", "2026-12-29", "1"),
            ("83000", "가상자산 이용자 보호 가이드라인", "2026-12-25", "2"),
        ]
    )
    mohw_html = (
        '<html><body><table class="tstyle_list"><tbody>'
        '<tr><td>10</td><td><a class="txt_title" href="/board.es?act=view&bid=0045&list_no=412345">2026년 건강보험정책심의위원회 의결(비급여 관리급여 신설)</a></td>'
        "<td>보건의료정책실</td><td>2026-01-15</td></tr>"
        "</tbody></table></body></html>"
    )

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        if "fsc.go.kr" in url:
            return fsc_html
        if "mohw.go.kr" in url:
            return mohw_html
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"fsc_press", "mohw_health_policy_committee"},
        since=date(2026, 12, 28),
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert not report["errors"]
    by_src = {row["source_id"]: row for row in report["signals"]}

    assert by_src["fsc_press"]["board_article_id"] == "83001"
    assert by_src["fsc_press"]["url"] == "https://www.fsc.go.kr/no010101/83001"
    assert by_src["fsc_press"]["match_channel"] == "cross_cutting"
    assert "workflow:records_release" in by_src["fsc_press"]["matched_workflows"]

    # MOHW rollup post from 2026-01-15 MUST NOT be filtered out on page 1 despite since=2026-12-28
    assert by_src["mohw_health_policy_committee"]["board_article_id"] == "412345"
    assert "workflow:noncovered_reporting" in by_src["mohw_health_policy_committee"]["matched_workflows"]


def test_law_admrul_api_auth_error_xml_fails_closed_and_valid_xml_strips_oc(monkeypatch):
    monkeypatch.setenv("MOLEG_OC", "super-secret-oc")

    # 1. Auth/IP error envelope MUST fail instead of silent empty success
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: "<Response><msg>미등록 IP 또는 인증 오류</msg></Response>",
    )
    r_err = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 1))
    assert "law_admrul_api" in r_err["errors"]
    assert r_err["receipt"]["sources"]["law_admrul_api"]["status"] == "failed"
    assert r_err["receipt"]["sources"]["law_admrul_api"]["enumeration"]["coverage_complete"] is False
    assert "super-secret-oc" not in json.dumps(r_err, ensure_ascii=False)

    # 2. Valid AdmRulSearch XML expands ADMIN_RULE_SPECS (e.g. 보험업감독규정) and strips OC from URLs
    def fake_admrul(url, **kw):
        qs = dict(parse_qsl(urlsplit(url).query))
        if qs.get("query") == "보험업감독규정":
            return (
                "<AdmRulSearch><totalCnt>1</totalCnt><admrul>"
                "<행정규칙일련번호>2100000123</행정규칙일련번호>"
                "<행정규칙명>보험업감독규정</행정규칙명>"
                "<소관부처명>금융위원회</소관부처명>"
                "<발령일자>20261229</발령일자>"
                "<발령번호>제2026-88호</발령번호>"
                "<행정규칙상세링크>/DRF/lawService.do?OC=super-secret-oc&amp;target=admrul&amp;ID=2100000123</행정규칙상세링크>"
                "</admrul></AdmRulSearch>"
            )
        return "<AdmRulSearch><totalCnt>0</totalCnt></AdmRulSearch>"

    monkeypatch.setattr(signals, "_http_get", fake_admrul)
    r_ok = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 1))
    assert not r_ok["errors"]
    assert len(r_ok["signals"]) == 1
    row = r_ok["signals"][0]
    assert "super-secret-oc" not in row["url"]
    assert "OC=" not in row["url"]
    assert row["match_channel"] == "cross_cutting"
    assert "workflow:indemnity_medical_consultation" in row["matched_workflows"]


def test_law_statute_api_drf_secret_free_urls_and_auth_free_fallback_coverage_gap(monkeypatch):
    # 1. DRF primary path with MOLEG_OC -> canonical lsInfoP.do URL without OC
    monkeypatch.setenv("MOLEG_OC", "secret-moleg-token")

    def fake_drf(url, **kw):
        qs = dict(parse_qsl(urlsplit(url).query))
        assert qs["target"] == "eflaw"
        if qs["LID"] == "001788":
            return (
                "<LawSearch><totalCnt>1</totalCnt><law>"
                "<법령일련번호>270111</법령일련번호>"
                "<법령명한글>의료법</법령명한글>"
                "<소관부처명>보건복지부</소관부처명>"
                "<공포일자>20261228</공포일자>"
                "<공포번호>제20901호</공포번호>"
                "<시행일자>20270301</시행일자>"
                "<현행연혁코드>시행예정</현행연혁코드>"
                "</law></LawSearch>"
            )
        return (
            "<LawSearch><totalCnt>1</totalCnt><law>"
            f"<법령일련번호>900{qs['LID']}</법령일련번호>"
            f"<법령명한글>법령{qs['LID']}</법령명한글>"
            "<소관부처명>보건복지부</소관부처명>"
            "<공포일자>20200101</공포일자>"
            "<공포번호>제10000호</공포번호>"
            "<시행일자>20200101</시행일자>"
            "<현행연혁코드>현행</현행연혁코드>"
            "</law></LawSearch>"
        )

    monkeypatch.setattr(signals, "_http_get", fake_drf)
    r_drf = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert not r_drf["errors"]
    src_drf = r_drf["receipt"]["sources"]["law_statute_api"]
    assert src_drf["status"] == "ok"
    assert src_drf["enumeration"]["coverage_complete"] is True
    assert len(r_drf["signals"]) == 1
    item = r_drf["signals"][0]
    assert item["url"] == "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=270111&efYd=20270301"
    assert "secret-moleg-token" not in json.dumps(r_drf, ensure_ascii=False)
    assert "workflow:records_release" in item["matched_workflows"]

    # 2. Fallback path when MOLEG_OC is unavailable -> checks statute pages & sets coverage_complete=False
    monkeypatch.setattr(signals, "_env", lambda name: None)

    def fake_public_statute(url, **kw):
        assert "https://www.law.go.kr/%EB%B2%95%EB%A0%B9/" in url
        if "%EC%9D%98%EB%A3%8C%EB%B2%95" in url and "%EC%8B%9C%ED%96%89" not in url:
            return (
                '<html><body><form>'
                '<input type="hidden" id="lsiSeq" value="268901" />'
                '<input type="hidden" id="lsId" value="001788" />'
                '<input type="hidden" id="ancYd" value="20261229" />'
                '<input type="hidden" id="frm_efYd" value="20270101" />'
                "</form></body></html>"
            )
        return "<html><body><form></form></body></html>"

    monkeypatch.setattr(signals, "_http_get", fake_public_statute)
    r_fb = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert not r_fb["errors"]
    src_fb = r_fb["receipt"]["sources"]["law_statute_api"]
    assert src_fb["status"] == "coverage_gap"
    assert src_fb["enumeration"]["coverage_complete"] is False
    assert "MOLEG_OC unavailable or rejected" in (src_fb["coverage_gap"] or "")
    assert len(r_fb["signals"]) == 1
    assert r_fb["signals"][0]["url"] == "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=268901&efYd=20270101"

    # 3. Fallback when MOLEG_OC IS set but DRF rejects IP -> falls back and still records coverage_gap
    monkeypatch.setattr(signals, "_env", lambda name: "secret-moleg-token")

    def fake_drf_reject_then_public(url, **kw):
        if "lawSearch.do" in url:
            return "<Response><msg>미등록 IP</msg></Response>"
        return fake_public_statute(url, **kw)

    monkeypatch.setattr(signals, "_http_get", fake_drf_reject_then_public)
    r_rej = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert not r_rej["errors"]
    src_rej = r_rej["receipt"]["sources"]["law_statute_api"]
    assert src_rej["status"] == "coverage_gap"
    assert src_rej["enumeration"]["coverage_complete"] is False
    assert "secret-moleg-token" not in json.dumps(r_rej, ensure_ascii=False)
    assert len(r_rej["signals"]) == 1


def test_profile_registry_version_bump_widens_cutoff_and_triggers_reclassification(
    monkeypatch, tmp_path: Path
):
    state_file = tmp_path / "state.json"
    html = _fss_press_page(
        [
            ("502", "40002", "의료자문 표준내부통제기준 안내", "보험감독국", "2026-12-22"),
            ("501", "40001", "은행권 예대금리차 공시", "은행감독국", "2026-12-10"),
        ]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: html)

    # Seed state with recent watermark (2026-12-30 -> normal overlap cutoff would be 2026-12-28,
    # which would skip the 2026-12-22 post!) and an older profile_registry_version.
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fss_press": {
                        "last_success_at": "2026-12-30T00:00:00Z",
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "ok",
                        "profile_registry_version": "0000000000000000",
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    report = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src = report["receipt"]["sources"]["fss_press"]
    assert src["reclassified_for_profile_update"] is True
    assert src["window"]["basis"] == "profile_update_reclassification"
    # Cutoff widened from 2026-12-28 back to default 14d lookback (2026-12-17), recovering 2026-12-22!
    assert src["window"]["since"] == "2026-12-17"
    assert [row["board_article_id"] for row in report["signals"]] == ["40002"]

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["sources"]["fss_press"]["profile_registry_version"] == profiles.PROFILE_REGISTRY_VERSION

    # Next run with matching profile_registry_version returns to normal overlap checkpoint
    r2 = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    src2 = r2["receipt"]["sources"]["fss_press"]
    assert src2["reclassified_for_profile_update"] is False
    assert src2["window"]["basis"] == "state_checkpoint"
    assert src2["window"]["since"] == "2026-12-29"


def test_ophtho_ko_keywords_unpolluted_and_archive_freshness_bridge():
    # Channel 1 vocabulary must NEVER contain generic legal/insurance noise terms
    for forbidden in ("보험", "의료법", "동의", "금융", "실손"):
        assert forbidden not in signals.OPHTHO_KO_KEYWORDS
        assert forbidden not in profiles.OPHTHO_KO_KEYWORDS

    # Freshness probe URLs automatically include fss_press and fsc_press
    assert "fss_press" in freshness.PROBE_URLS
    assert "fsc_press" in freshness.PROBE_URLS

    # Archive services include all profile statutes and admin rules
    for name in ("보험업법", "환자안전법", "의료법 시행규칙"):
        assert name in services.STATUTES
    for rule in ("보험업감독규정", "보험업감독업무시행세칙", "선별급여"):
        assert rule in services.RULES

    # Archive audit _signals promotes eye-keyword-free cross-cutting documents with workflow:* tags
    fake_item = {
        "source": "law_admrul_api",
        "title": "보험업감독규정 일부개정고시",
        "meta": json.dumps({"issuer": "금융위원회"}),
        "matches": "[]",
        "numbers": "[]",
        "indexed": 1,
        "status": "ok",
    }
    _info, matched, _numbers = audit._signals(fake_item)
    assert "workflow:indemnity_medical_consultation" in matched


def test_systemic_ocular_toxicity_profile_across_safety_sources():
    m1 = profiles.classify_candidate(
        "mfds_safety_api",
        "세마글루타이드 성분 제제 안전성 서한 배포",
    )
    assert m1.matched is True
    assert m1.channel == "cross_cutting"
    assert m1.matched_workflows == ("workflow:systemic_ocular_toxicity",)

    m2 = profiles.classify_candidate(
        "fda_medwatch",
        "FDA Safety Communication: Semaglutide and NAION Risk",
        ophtho_keywords=profiles.OPHTHO_EN_KEYWORDS,
    )
    assert m2.matched is True
    assert m2.channel == "both"
    assert m2.matched_workflows == ("workflow:systemic_ocular_toxicity",)


def test_mohw_abbreviated_geonjeongsim_board_markup_matches_noncovered_reporting(monkeypatch):
    mohw_html = (
        '<html><body><table class="tstyle_list"><tbody>'
        '<tr><td>13</td>'
        '<td><a href="/board.es?mid=a10107010000&bid=0045&act=view&list_no=1489285" '
        'class="txt_title">2026년 제1차~제19차 건정심 회의 내용</a></td>'
        "<td>보험정책과</td><td>2026-03-04</td><td>1234</td></tr>"
        "</tbody></table></body></html>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: mohw_html)

    report = signals.fetch_signals(
        only={"mohw_health_policy_committee"},
        since=date(2026, 4, 1),
        now=datetime(2026, 4, 15, 0, 0, tzinfo=UTC),
    )
    assert not report["errors"]
    src = report["receipt"]["sources"]["mohw_health_policy_committee"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert len(report["signals"]) == 1
    row = report["signals"][0]
    assert row["board_article_id"] == "1489285"
    assert row["match_channel"] == "cross_cutting"
    assert "workflow:noncovered_reporting" in row["matched_workflows"]
    assert "건정심" in row["matched_keywords"]


def test_moleg_xml_validation_rejects_nested_errors_and_structural_mismatches(monkeypatch):
    monkeypatch.setenv("MOLEG_OC", "super-secret-oc")

    # 1. Nested <msg> error node inside <AdmRulSearch> must fail (never clean no_change)
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: "<AdmRulSearch><msg>오류</msg></AdmRulSearch>",
    )
    r_msg = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 1))
    assert "law_admrul_api" in r_msg["errors"]
    assert r_msg["receipt"]["outcome"] != "no_change"
    src_msg = r_msg["receipt"]["sources"]["law_admrul_api"]
    assert src_msg["status"] == "failed"
    assert src_msg["enumeration"]["coverage_complete"] is False

    # 2. Nested <result> error node inside <AdmRulSearch> must also fail
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: "<AdmRulSearch><result>ERROR</result></AdmRulSearch>",
    )
    r_res = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 1))
    assert "law_admrul_api" in r_res["errors"]
    assert r_res["receipt"]["sources"]["law_admrul_api"]["status"] == "failed"

    # 3. Structural mismatch <LawSearch><totalCnt>1</totalCnt></LawSearch> must fail (not no_change)
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: "<LawSearch><totalCnt>1</totalCnt></LawSearch>",
    )
    r_mismatch = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert "law_statute_api" in r_mismatch["errors"]
    assert r_mismatch["receipt"]["outcome"] != "no_change"
    src_mis = r_mismatch["receipt"]["sources"]["law_statute_api"]
    assert src_mis["status"] == "failed"
    assert src_mis["enumeration"]["coverage_complete"] is False

    # 4. Missing required <law> field (법령일련번호) must fail closed
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (
            "<LawSearch><totalCnt>1</totalCnt><law>"
            "<법령명한글>의료법</법령명한글>"
            "<공포일자>20261228</공포일자>"
            "</law></LawSearch>"
        ),
    )
    r_missing = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert "law_statute_api" in r_missing["errors"]
    assert r_missing["receipt"]["sources"]["law_statute_api"]["status"] == "failed"


def test_law_statute_api_truncated_pagination_reports_coverage_gap(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MOLEG_OC", "secret-moleg-token")
    state_file = tmp_path / "state.json"
    seed_ts = "2026-12-20T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "law_statute_api": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    law_rows = "".join(
        f"<law>"
        f"<법령일련번호>{270000 + i}</법령일련번호>"
        f"<법령명한글>의료법</법령명한글>"
        f"<소관부처명>보건복지부</소관부처명>"
        f"<공포일자>20261228</공포일자>"
        f"<공포번호>제{20900 + i}호</공포번호>"
        f"<시행일자>20270301</시행일자>"
        f"<현행연혁코드>현행</현행연혁코드>"
        f"</law>"
        for i in range(100)
    )

    def fake_drf(url, **kw):
        qs = dict(parse_qsl(urlsplit(url).query))
        if qs["LID"] == "001788":
            return f"<LawSearch><totalCnt>150</totalCnt>{law_rows}</LawSearch>"
        return (
            "<LawSearch><totalCnt>1</totalCnt><law>"
            f"<법령일련번호>900{qs['LID']}</법령일련번호>"
            f"<법령명한글>법령{qs['LID']}</법령명한글>"
            "<소관부처명>보건복지부</소관부처명>"
            "<공포일자>20200101</공포일자>"
            "<공포번호>제10000호</공포번호>"
            "<시행일자>20200101</시행일자>"
            "<현행연혁코드>현행</현행연혁코드>"
            "</law></LawSearch>"
        )

    monkeypatch.setattr(signals, "_http_get", fake_drf)
    report = signals.fetch_signals(
        only={"law_statute_api"},
        since=date(2026, 12, 1),
        state_path=state_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert not report["errors"]
    src = report["receipt"]["sources"]["law_statute_api"]
    assert src["status"] == "coverage_gap"
    assert src["enumeration"]["coverage_complete"] is False
    assert "의료법(100/150)" in (src["coverage_gap"] or "")
    assert src["last_success_at"] == seed_ts


def test_board_unexpected_empty_page2_and_unparseable_dates_preserve_watermark(
    monkeypatch, tmp_path: Path
):
    seed_ts = "2026-12-28T00:00:00Z"

    def _seed_state(path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "sources": {
                        "fss_press": {
                            "last_success_at": seed_ts,
                            "last_attempt_at": seed_ts,
                            "last_status": "ok",
                            "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                            "cursor": {"max_article_id": 19999},
                            "seen": {},
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

    # 1. Unexpected empty page 2 (no empty-list marker, no pagination total_pages) -> coverage_gap
    state_empty = tmp_path / "state_empty.json"
    _seed_state(state_empty)
    pages_unexpected_empty = {
        1: _fss_press_page(
            [("500", "20010", "의료자문 표준내부통제기준 안내", "보험감독국", "2026-12-30")]
        ),
        2: '<html><body><table class="list-data"><tbody></tbody></table></body></html>',
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: pages_unexpected_empty[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_empty = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_empty,
        overlap_days=2,
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_empty = r_empty["receipt"]["sources"]["fss_press"]
    assert src_empty["status"] == "coverage_gap"
    assert src_empty["enumeration"]["coverage_complete"] is False
    assert src_empty["coverage_gap"] == "fss_press unexpected empty page 2"
    assert src_empty["last_success_at"] == seed_ts
    assert src_empty["enumeration"]["cursor_after"] == {"max_article_id": 19999}

    # 1b. Explicit empty-list marker on page 2 IS clean exhaustion
    pages_explicit_empty = {
        1: pages_unexpected_empty[1],
        2: (
            '<html><body><table class="list-data"><tbody>'
            '<tr><td colspan="5">검색된 결과가 없습니다.</td></tr>'
            "</tbody></table></body></html>"
        ),
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: pages_explicit_empty[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_clean = signals.fetch_signals(
        only={"fss_press"},
        since=date(2026, 12, 26),
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_clean["receipt"]["sources"]["fss_press"]["status"] == "ok"
    assert r_clean["receipt"]["sources"]["fss_press"]["enumeration"]["coverage_complete"] is True

    # 2. Dated board with unparseable dates on every row -> coverage_gap, watermark preserved
    state_bad_dates = tmp_path / "state_bad_dates.json"
    _seed_state(state_bad_dates)
    bad_date_pages = {
        1: _fss_press_page(
            [
                ("500", "20020", "의료자문 표준내부통제기준 안내", "보험감독국", "날짜미상"),
                ("499", "20019", "실손보험 분쟁 안내", "보험감독국", "TBD"),
            ]
        ),
        2: (
            '<html><body><table class="list-data"><tbody>'
            '<tr><td colspan="5">등록된 게시물이 없습니다.</td></tr>'
            "</tbody></table></body></html>"
        ),
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: bad_date_pages[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_dates = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_bad_dates,
        overlap_days=2,
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_dates = r_dates["receipt"]["sources"]["fss_press"]
    assert src_dates["status"] == "coverage_gap"
    assert src_dates["enumeration"]["coverage_complete"] is False
    assert src_dates["coverage_gap"] == "fss_press failed to parse dates on dated board"
    assert src_dates["last_success_at"] == seed_ts
    assert src_dates["enumeration"]["cursor_after"] == {"max_article_id": 19999}

    # 3. Single malformed current row alongside valid older row -> coverage_gap, watermark preserved
    state_partial_dates = tmp_path / "state_partial_dates.json"
    _seed_state(state_partial_dates)
    partial_date_html = _fss_press_page(
        [
            ("500", "20020", "의료자문 표준내부통제기준 안내", "보험감독국", "날짜미상"),
            ("499", "20019", "일반 금융 안내", "기획국", "2026-12-20"),
        ]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: partial_date_html)
    r_partial = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_partial_dates,
        overlap_days=2,
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_partial = r_partial["receipt"]["sources"]["fss_press"]
    assert src_partial["status"] == "coverage_gap"
    assert src_partial["enumeration"]["coverage_complete"] is False
    assert "failed to parse dates on 1 regular row(s)" in src_partial["coverage_gap"]
    assert src_partial["last_success_at"] == seed_ts

    # 4. Contradictory MOLEG XML (totalCnt=0 with 1 <law> element) fails closed
    monkeypatch.setattr(signals, "_env", lambda name: "test-oc" if name == "MOLEG_OC" else None)
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (
            "<LawSearch><totalCnt>0</totalCnt>"
            "<law><법령일련번호>280431</법령일련번호><법령명한글>의료법</법령명한글></law>"
            "</LawSearch>"
        ),
    )
    r_contradict = signals.fetch_signals(only={"law_statute_api"}, since=date(2026, 12, 1))
    assert "law_statute_api" in r_contradict["errors"]
    assert r_contradict["receipt"]["sources"]["law_statute_api"]["status"] == "failed"

    # 5. law_statute_api returning 0 rows for core statutes marks coverage_gap (not ok)
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: "<LawSearch><totalCnt>0</totalCnt></LawSearch>",
    )
    r_zero_statutes = signals.fetch_signals(
        only={"law_statute_api"}, since=date(2026, 12, 1)
    )
    src_zero = r_zero_statutes["receipt"]["sources"]["law_statute_api"]
    assert src_zero["status"] == "coverage_gap"
    assert src_zero["enumeration"]["coverage_complete"] is False
    assert "empty statute responses" in src_zero["coverage_gap"]

    # 6. law_admrul_api emits public unauthenticated admRulInfoR.do URLs (never DRF)
    #    and retains newly created/effective rules whose 발령일자 predates since.
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (
            "<AdmRulSearch><totalCnt>1</totalCnt>"
            "<admrul>"
            "<행정규칙일련번호>2100000291556</행정규칙일련번호>"
            "<행정규칙명>보험업감독규정</행정규칙명>"
            "<소관부처명>금융위원회</소관부처명>"
            "<발령일자>20261218</발령일자>"
            "<생성일자>20261231</생성일자>"
            "<시행일자>20270101</시행일자>"
            "<발령번호>제2026-57호</발령번호>"
            "<행정규칙상세링크>/DRF/lawService.do?OC=secret&amp;target=admrul&amp;ID=2100000291556&amp;type=HTML</행정규칙상세링크>"
            "</admrul></AdmRulSearch>"
        ),
    )
    r_admrul = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 30))
    admrul_urls = [s["url"] for s in r_admrul["signals"]]
    assert admrul_urls
    assert all(
        u == "https://www.law.go.kr/LSW/admRulInfoR.do?admRulSeq=2100000291556&chrClsCd=010201&urlMode=admRulR"
        for u in admrul_urls
    )

    # 6b. law_admrul_api with totalCnt > len(items) reports coverage_gap even if page-1 발령일자 < since
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (
            "<AdmRulSearch><totalCnt>51</totalCnt>"
            "<admrul>"
            "<행정규칙일련번호>2100000291556</행정규칙일련번호>"
            "<행정규칙명>보험업감독규정</행정규칙명>"
            "<소관부처명>금융위원회</소관부처명>"
            "<발령일자>20261219</발령일자>"
            "<발령번호>제2026-57호</발령번호>"
            "</admrul></AdmRulSearch>"
        ),
    )
    r_admrul_trunc = signals.fetch_signals(only={"law_admrul_api"}, since=date(2026, 12, 30))
    src_admrul_trunc = r_admrul_trunc["receipt"]["sources"]["law_admrul_api"]
    assert src_admrul_trunc["status"] == "coverage_gap"
    assert src_admrul_trunc["enumeration"]["coverage_complete"] is False

    # 7. Malformed board rows missing link fail closed and preserve watermark
    state_malformed = tmp_path / "state_malformed.json"
    _seed_state(state_malformed)
    malformed_html = (
        '<html><body><table class="list-data"><tbody>'
        '<tr><td>501</td><td>링크가 빠진 깨진 행</td><td>보험감독국</td><td>2026-12-30</td><td>1</td></tr>'
        '<tr><td>500</td><td><a href="/fss/bbs/B0000188/view.do?nttId=20020&amp;menuNo=200218">일반 금융 안내</a></td>'
        '<td>기획국</td><td>2026-12-20</td><td>1</td></tr>'
        "</tbody></table></body></html>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: malformed_html)
    r_malformed = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_malformed,
        overlap_days=2,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_malformed = r_malformed["receipt"]["sources"]["fss_press"]
    assert src_malformed["status"] == "coverage_gap"
    assert src_malformed["enumeration"]["coverage_complete"] is False
    assert "malformed row(s)" in src_malformed["coverage_gap"]
    assert src_malformed["last_success_at"] == seed_ts

    # 8. Short undated board page with explicit next page does NOT stop cleanly
    state_undated = tmp_path / "state_undated.json"
    state_undated.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "hira_drug_committee": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                        "cursor": {"max_article_id": 100},
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    undated_p1 = (
        '<html><body><table><tbody>'
        '<tr><td>1</td><td class="col-tit">'
        '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=101">2026년 제12차 약제급여평가위원회 심의결과</a>'
        "</td></tr></tbody></table>"
        '<div class="pagination"><a href="?pageIndex=1">1</a><a href="?pageIndex=2" class="next">2</a></div>'
        "</body></html>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: undated_p1)
    r_undated = signals.fetch_signals(
        only={"hira_drug_committee"},
        state_path=state_undated,
        max_pages=1,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_undated = r_undated["receipt"]["sources"]["hira_drug_committee"]
    assert src_undated["status"] == "coverage_gap"
    assert src_undated["enumeration"]["coverage_complete"] is False
    assert src_undated["last_success_at"] == seed_ts

    # 10. FSC malformed article row (missing link) and FSS empty-title link fail closed
    state_fsc_bad = tmp_path / "state_fsc_bad.json"
    state_fsc_bad.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fsc_press": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    fsc_malformed_html = (
        '<html><body><div class="board-list-wrap"><ul>'
        '<li><div class="cont"><div class="subject">링크 누락 실손보험 보도자료</div><div class="day">2026-12-30</div></div></li>'
        '<li><div class="cont"><div class="subject"><a href="/no010101/85500">일반 금융 안내</a></div><div class="day">2026-12-20</div></div></li>'
        "</ul></div></body></html>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: fsc_malformed_html)
    r_fsc_bad = signals.fetch_signals(
        only={"fsc_press"},
        state_path=state_fsc_bad,
        overlap_days=2,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_fsc_bad["receipt"]["sources"]["fsc_press"]["status"] == "coverage_gap"
    assert r_fsc_bad["receipt"]["sources"]["fsc_press"]["last_success_at"] == seed_ts

    state_empty_title = tmp_path / "state_empty_title.json"
    _seed_state(state_empty_title)
    fss_empty_title_html = _fss_press_page(
        [
            ("501", "20021", "", "보험감독국", "2026-12-30"),
            ("500", "20020", "일반 금융 안내", "기획국", "2026-12-20"),
        ]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: fss_empty_title_html)
    r_empty_title = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_empty_title,
        overlap_days=2,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_empty_title["receipt"]["sources"]["fss_press"]["status"] == "coverage_gap"
    assert r_empty_title["receipt"]["sources"]["fss_press"]["last_success_at"] == seed_ts

    # 10b. Empty/fragment href on FSC article rows must fail closed rather than collapsing on board URL
    fsc_empty_href_html = (
        '<html><body><div class="board-list-wrap"><ul>'
        '<li><div class="cont"><div class="subject"><a href="">일반 금융 안내</a></div><div class="day">2026-12-30</div></div></li>'
        '<li><div class="cont"><div class="subject"><a href="#">실손보험 의료자문 지급 심사</a></div><div class="day">2026-12-29</div></div></li>'
        '<li><div class="cont"><div class="subject"><a href="/no010101/85500">예전 안내</a></div><div class="day">2026-12-20</div></div></li>'
        "</ul></div></body></html>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: fsc_empty_href_html)
    r_fsc_href = signals.fetch_signals(
        only={"fsc_press"},
        state_path=state_fsc_bad,
        overlap_days=2,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_fsc_href["receipt"]["sources"]["fsc_press"]["status"] == "coverage_gap"
    assert r_fsc_href["receipt"]["sources"]["fsc_press"]["last_success_at"] == seed_ts

    # 11. Short undated HIRA page with enabled native/data-page next <button> fails closed
    for btn_markup in (
        '<button class="next" onclick="goNext()">다음</button>',
        '<button class="next" data-page="2">다음</button>',
        '<button type="submit" name="pageIndex" value="2">다음</button>',
    ):
        hira_btn_html = (
            '<html><body><table><tbody>'
            '<tr><td>1</td><td class="col-tit">'
            '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=101">2026년 제12차 약제급여평가위원회 심의결과</a>'
            "</td></tr></tbody></table>"
            f'<div class="pagination"><strong>1</strong>{btn_markup}</div>'
            "</body></html>"
        )
        monkeypatch.setattr(signals, "_http_get", lambda url, _h=hira_btn_html, **kw: _h)
        r_hira_btn = signals.fetch_signals(
            only={"hira_drug_committee"},
            state_path=state_undated,
            max_pages=1,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        assert r_hira_btn["receipt"]["sources"]["hira_drug_committee"]["status"] == "coverage_gap"
        assert r_hira_btn["receipt"]["sources"]["hira_drug_committee"]["last_success_at"] == seed_ts

    # 11b. Two-page icon-only button pagination where page 2 is unexpectedly empty must fail closed
    for btn_markup in (
        '<button data-page="2" aria-label="다음">›</button>',
        '<button type="submit" name="pageIndex" value="2">›</button>',
    ):
        hira_2p = {
            1: (
                '<html><body><table><tbody>'
                '<tr><td>1</td><td class="col-tit">'
                '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=101">2026년 제12차 약제급여평가위원회 심의결과</a>'
                "</td></tr></tbody></table>"
                f'<div class="pagination"><strong>1</strong>{btn_markup}</div>'
                "</body></html>"
            ),
            2: '<html><body><table><tbody></tbody></table><div class="pagination"><strong>1</strong></div></body></html>',
        }
        monkeypatch.setattr(
            signals,
            "_http_get",
            lambda url, _pages=hira_2p, **kw: _pages[
                int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
            ],
        )
        r_hira_2p = signals.fetch_signals(
            only={"hira_drug_committee"},
            state_path=state_undated,
            max_pages=3,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        src_2p = r_hira_2p["receipt"]["sources"]["hira_drug_committee"]
        assert src_2p["status"] == "coverage_gap"
        assert src_2p["enumeration"]["coverage_complete"] is False
        assert src_2p["last_success_at"] == seed_ts
        assert src_2p["enumeration"]["cursor_after"] == {"max_article_id": 100}

        state_fss_2p = tmp_path / f"state_fss_2p_{abs(hash(btn_markup))}.json"
        _seed_state(state_fss_2p)
        fss_2p = {
            1: (
                '<html><body><table class="list-data"><tbody>'
                '<tr><td>500</td><td><a href="/fss/bbs/B0000188/view.do?nttId=20020&amp;menuNo=200218">의료자문 안내</a></td>'
                '<td>보험감독국</td><td>2026-12-30</td><td>1</td></tr>'
                "</tbody></table>"
                f'<div class="pagination"><strong>1</strong>{btn_markup}</div>'
                "</body></html>"
            ),
            2: '<html><body><table class="list-data"><tbody></tbody></table><div class="pagination"><strong>1</strong></div></body></html>',
        }
        monkeypatch.setattr(
            signals,
            "_http_get",
            lambda url, _pages=fss_2p, **kw: _pages[
                int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
            ],
        )
        r_fss_2p = signals.fetch_signals(
            only={"fss_press"},
            state_path=state_fss_2p,
            overlap_days=2,
            max_pages=3,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        src_fss_2p = r_fss_2p["receipt"]["sources"]["fss_press"]
        assert src_fss_2p["status"] == "coverage_gap"
        assert src_fss_2p["enumeration"]["coverage_complete"] is False
        assert src_fss_2p["last_success_at"] == seed_ts
        assert src_fss_2p["enumeration"]["cursor_after"] == {"max_article_id": 19999}

    # 11c. Multiple pagination containers (first empty) and multi-attribute submit button still paginate page 2
    for nav_html in (
        '<div class="pagination"></div><div class="paging"><strong>1</strong><a href="?pageIndex=2">2</a></div>',
        '<div class="pagination"><strong>1</strong><button type="submit" name="pageIndex" value="2" data-page="1">2</button></div>',
    ):
        hira_valid_2p = {
            1: (
                '<html><body><table><tbody>'
                '<tr><td>1</td><td class="col-tit">'
                '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=102">2026년 제12차 약제급여평가위원회 심의결과</a>'
                "</td></tr></tbody></table>"
                f"{nav_html}</body></html>"
            ),
            2: (
                '<html><body><table><tbody>'
                '<tr><td>2</td><td class="col-tit">'
                '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=101">2026년 제11차 약제급여평가위원회 심의결과</a>'
                "</td></tr></tbody></table>"
                '<div class="pagination"><a href="?pageIndex=1">1</a><strong>2</strong></div>'
                "</body></html>"
            ),
        }
        monkeypatch.setattr(
            signals,
            "_http_get",
            lambda url, _pages=hira_valid_2p, **kw: _pages[
                int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
            ],
        )
        r_hira_ok = signals.fetch_signals(
            only={"hira_drug_committee"},
            max_pages=3,
            now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
        )
        src_ok = r_hira_ok["receipt"]["sources"]["hira_drug_committee"]
        assert src_ok["status"] == "ok"
        assert src_ok["enumeration"]["pages_fetched"] == 2
        assert src_ok["enumeration"]["rows_scanned"] == 2

    # 11d. Undated board honors previously advertised page 3 even if page 2 omits page-3 link
    hira_3p = {
        1: (
            '<html><body><table><tbody>'
            '<tr><td>1</td><td class="col-tit">'
            '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=103">2026년 제12차 약제급여평가위원회</a>'
            "</td></tr></tbody></table>"
            '<div class="pagination"><strong>1</strong><a href="?pageIndex=2">2</a><a href="?pageIndex=3">3</a></div>'
            '<div class="paging"><a href="?pageIndex=2" class="next">다음</a></div>'
            "</body></html>"
        ),
        2: (
            '<html><body><table><tbody>'
            '<tr><td>2</td><td class="col-tit">'
            '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=102">2026년 제11차 약제급여평가위원회</a>'
            "</td></tr></tbody></table>"
            '<div class="pagination"><a href="?pageIndex=1">1</a><strong>2</strong></div>'
            "</body></html>"
        ),
        3: (
            '<html><body><table><tbody>'
            '<tr><td>3</td><td class="col-tit">'
            '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=101">2026년 제10차 약제급여평가위원회 아일리아 황반변성 심의결과</a>'
            "</td></tr></tbody></table>"
            '<div class="pagination"><a href="?pageIndex=1">1</a><a href="?pageIndex=2">2</a><strong>3</strong></div>'
            "</body></html>"
        ),
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: hira_3p[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_hira_3p_ok = signals.fetch_signals(
        only={"hira_drug_committee"},
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_hira_3p_ok["receipt"]["sources"]["hira_drug_committee"]["status"] == "ok"
    assert r_hira_3p_ok["receipt"]["sources"]["hira_drug_committee"]["enumeration"]["pages_fetched"] == 3
    assert any("아일리아" in s["title"] for s in r_hira_3p_ok["signals"])

    r_hira_3p_cap = signals.fetch_signals(
        only={"hira_drug_committee"},
        state_path=state_undated,
        max_pages=2,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_cap = r_hira_3p_cap["receipt"]["sources"]["hira_drug_committee"]
    assert src_cap["status"] == "coverage_gap"
    assert src_cap["enumeration"]["coverage_complete"] is False
    assert src_cap["last_success_at"] == seed_ts

    # 11e. Empty-list marker on intermediate page 2 when page 3 was advertised must fail closed
    hira_3p_empty_p2 = {
        1: hira_3p[1],
        2: '<html><body><table><tbody><tr><td colspan="2">조회 결과가 없습니다.</td></tr></tbody></table></body></html>',
        3: hira_3p[3],
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: hira_3p_empty_p2[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_hira_mid_empty = signals.fetch_signals(
        only={"hira_drug_committee"},
        state_path=state_undated,
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_mid = r_hira_mid_empty["receipt"]["sources"]["hira_drug_committee"]
    assert src_mid["status"] == "coverage_gap"
    assert src_mid["enumeration"]["coverage_complete"] is False
    assert src_mid["last_success_at"] == seed_ts

    # 11e2. Empty-list marker on intermediate page 2 when page 1 advertised textual "페이지 1 / 3" must fail closed
    hira_text_total_empty_p2 = {
        1: (
            '<html><body><p>페이지 1 / 3</p><table><tbody>'
            '<tr><td>1</td><td class="col-tit">'
            '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=103">2026년 제12차 약제급여평가위원회</a>'
            "</td></tr></tbody></table></body></html>"
        ),
        2: '<html><body><table><tbody><tr><td colspan="2">조회 결과가 없습니다.</td></tr></tbody></table></body></html>',
    }
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: hira_text_total_empty_p2[
            int(dict(parse_qsl(urlsplit(url).query)).get("pageIndex", "1"))
        ],
    )
    r_text_mid_empty = signals.fetch_signals(
        only={"hira_drug_committee"},
        state_path=state_undated,
        max_pages=3,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    src_text_mid = r_text_mid_empty["receipt"]["sources"]["hira_drug_committee"]
    assert src_text_mid["status"] == "coverage_gap"
    assert src_text_mid["enumeration"]["coverage_complete"] is False
    assert src_text_mid["last_success_at"] == seed_ts

    # 11f. Final page with explicit backward/current-page next/last links stops cleanly without extra request
    hira_final_p9 = (
        '<html><body><table><tbody>'
        '<tr><td>9</td><td class="col-tit">'
        '<a href="/bbsDummy.do?pgmid=HIRAA030014040000&amp;brdBltNo=90">2025년 제1차 약제급여평가위원회</a>'
        "</td></tr></tbody></table>"
        '<div class="pagination">'
        '<a href="?pageIndex=1">1</a><strong>1</strong>'
        '<a class="next" href="?pageIndex=1">다음</a>'
        '<a class="last" href="?pageIndex=1">마지막</a>'
        "</div></body></html>"
    )
    fetched_final: list[str] = []
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (fetched_final.append(url), hira_final_p9)[1],
    )
    r_final = signals.fetch_signals(
        only={"hira_drug_committee"},
        max_pages=1,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r_final["receipt"]["sources"]["hira_drug_committee"]["status"] == "ok"
    assert len(fetched_final) == 1


def test_retry_failed_profile_invalidation_and_window_preservation(
    monkeypatch, tmp_path: Path
):
    seed_ts = "2026-12-28T00:00:00Z"

    # 1. retry_failed invalidates cached partitions when profile_registry_version changes
    state_retry = tmp_path / "state_retry_profile.json"
    state_retry.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "law_prec_api": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "partial",
                        "last_window_since": "2026-12-20",
                        "profile_registry_version": "old-profile-v0",
                        "seen": {},
                        "pending_retry": {
                            "attempt_started_at": "2026-12-30T00:00:00Z",
                            "run_date_kst": "2026-12-30",
                            "window_since": "2026-12-20",
                            "profile_registry_version": "old-profile-v0",
                            "succeeded_partitions": ["p1", "p2"],
                            "failed_partitions": ["p3"],
                            "partial_by_partition": {"p1": [], "p2": []},
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    captured_only_parts: list[object] = []

    def fake_fetch_one(
        sid,
        spec,
        cutoff,
        timeout,
        *,
        max_pages=10,
        only_partitions=None,
        prev_seen=None,
        has_full_scan_baseline=False,
        outcome=None,
    ):
        captured_only_parts.append(only_partitions)
        if outcome is not None:
            outcome.partitions_total = 3
            outcome.partitions_succeeded = 3
            outcome.succeeded_partitions = ["p1", "p2", "p3"]
            outcome.failed_partitions = []
            outcome.coverage_complete = True
        return [], {}

    monkeypatch.setattr(signals, "_fetch_one_source", fake_fetch_one)
    monkeypatch.setattr(signals, "_DEFAULT_FETCH_ONE_SOURCE", fake_fetch_one)
    r_retry = signals.fetch_signals(
        only={"law_prec_api"},
        state_path=state_retry,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert captured_only_parts == [None]
    src_retry = r_retry["receipt"]["sources"]["law_prec_api"]
    assert src_retry["reclassified_for_profile_update"] is True
    assert src_retry["window"]["basis"] == "profile_update_reclassification"
    assert src_retry["window"]["since"] <= "2026-12-20"

    # 2. First-run partial failure with current profile version preserves retry partitions & original window,
    #    and a stale profile change during retry also preserves the original wider retry window.
    state_first_partial = tmp_path / "state_first_partial.json"
    state_first_partial.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "law_prec_api": {
                        "last_success_at": None,
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "partial",
                        "last_window_since": "2026-10-01",
                        "profile_registry_version": None,
                        "seen": {},
                        "pending_retry": {
                            "attempt_started_at": "2026-12-30T00:00:00Z",
                            "run_date_kst": "2026-12-30",
                            "window_since": "2026-10-01",
                            "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                            "succeeded_partitions": ["p1"],
                            "failed_partitions": ["p2"],
                            "partial_by_partition": {
                                "p1": [
                                    {
                                        "source_id": "law_prec_api",
                                        "title": "안과 판례",
                                        "published_at": "2026-10-15",
                                        "url": "https://www.law.go.kr/LSW/precInfoP.do?precSeq=99999",
                                        "matched_keywords": ["안과"],
                                    }
                                ]
                            },
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    captured_first: list[tuple[date, object]] = []

    def fake_fetch_first(
        sid,
        spec,
        cutoff,
        timeout,
        *,
        max_pages=10,
        only_partitions=None,
        prev_seen=None,
        has_full_scan_baseline=False,
        outcome=None,
    ):
        captured_first.append((cutoff, only_partitions))
        if outcome is not None:
            outcome.partitions_total = 2
            outcome.partitions_succeeded = 1
            outcome.succeeded_partitions = ["p2"]
            outcome.failed_partitions = []
            outcome.partial_by_partition = {"p2": []}
            outcome.coverage_complete = True
        return [], {}

    monkeypatch.setattr(signals, "_fetch_one_source", fake_fetch_first)
    monkeypatch.setattr(signals, "_DEFAULT_FETCH_ONE_SOURCE", fake_fetch_first)
    r_first = signals.fetch_signals(
        only={"law_prec_api"},
        state_path=state_first_partial,
        retry_failed=True,
        now=datetime(2026, 12, 30, 1, 0, tzinfo=UTC),
    )
    assert captured_first == [(date(2026, 10, 1), {"p2"})]
    assert r_first["receipt"]["sources"]["law_prec_api"]["status"] == "ok"
    assert any(s["url"].endswith("precSeq=99999") for s in r_first["signals"])

    # Stale profile version on pending_retry must still preserve the 2026-10-01 window!
    state_stale_win = tmp_path / "state_stale_win.json"
    state_stale_win.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "law_prec_api": {
                        "last_success_at": None,
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "partial",
                        "last_window_since": "2026-10-01",
                        "profile_registry_version": "old-v0",
                        "seen": {},
                        "pending_retry": {
                            "attempt_started_at": "2026-12-30T00:00:00Z",
                            "run_date_kst": "2026-12-30",
                            "window_since": "2026-10-01",
                            "profile_registry_version": "old-v0",
                            "succeeded_partitions": ["p1"],
                            "failed_partitions": ["p2"],
                            "partial_by_partition": {"p1": []},
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    captured_stale: list[tuple[date, object]] = []

    def fake_fetch_stale(
        sid,
        spec,
        cutoff,
        timeout,
        *,
        max_pages=10,
        only_partitions=None,
        prev_seen=None,
        has_full_scan_baseline=False,
        outcome=None,
    ):
        captured_stale.append((cutoff, only_partitions))
        if outcome is not None:
            outcome.partitions_total = 2
            outcome.partitions_succeeded = 2
            outcome.succeeded_partitions = ["p1", "p2"]
            outcome.failed_partitions = []
            outcome.coverage_complete = True
        return [], {}

    monkeypatch.setattr(signals, "_fetch_one_source", fake_fetch_stale)
    monkeypatch.setattr(signals, "_DEFAULT_FETCH_ONE_SOURCE", fake_fetch_stale)
    r_stale = signals.fetch_signals(
        only={"law_prec_api"},
        state_path=state_stale_win,
        retry_failed=True,
        now=datetime(2026, 12, 30, 1, 0, tzinfo=UTC),
    )
    assert captured_stale == [(date(2026, 10, 1), None)]
    assert r_stale["receipt"]["sources"]["law_prec_api"]["reclassified_for_profile_update"] is True
    assert r_stale["receipt"]["sources"]["law_prec_api"]["window"]["since"] == "2026-10-01"

    # 3. Post-upgrade partial failure (prev_success on old profile, pending_retry already on current profile)
    #    must retain fresh current-profile cached partitions instead of restarting all partitions.
    state_post_upgrade = tmp_path / "state_post_upgrade.json"
    state_post_upgrade.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "law_prec_api": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "partial",
                        "last_window_since": "2026-12-16",
                        "profile_registry_version": "old-v0",
                        "seen": {},
                        "pending_retry": {
                            "attempt_started_at": "2026-12-30T00:00:00Z",
                            "run_date_kst": "2026-12-30",
                            "window_since": "2026-12-16",
                            "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                            "succeeded_partitions": ["p1"],
                            "failed_partitions": ["p2"],
                            "partial_by_partition": {"p1": []},
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    captured_post: list[tuple[date, object]] = []

    def fake_fetch_post(
        sid,
        spec,
        cutoff,
        timeout,
        *,
        max_pages=10,
        only_partitions=None,
        prev_seen=None,
        has_full_scan_baseline=False,
        outcome=None,
    ):
        captured_post.append((cutoff, only_partitions))
        if outcome is not None:
            outcome.partitions_total = 2
            outcome.partitions_succeeded = 1
            outcome.succeeded_partitions = ["p2"]
            outcome.failed_partitions = []
            outcome.partial_by_partition = {"p2": []}
            outcome.coverage_complete = True
        return [], {}

    monkeypatch.setattr(signals, "_fetch_one_source", fake_fetch_post)
    monkeypatch.setattr(signals, "_DEFAULT_FETCH_ONE_SOURCE", fake_fetch_post)
    r_post = signals.fetch_signals(
        only={"law_prec_api"},
        state_path=state_post_upgrade,
        retry_failed=True,
        now=datetime(2026, 12, 30, 1, 0, tzinfo=UTC),
    )
    assert captured_post == [(date(2026, 12, 16), {"p2"})]
    assert r_post["receipt"]["sources"]["law_prec_api"]["status"] == "ok"
    assert r_post["receipt"]["sources"]["law_prec_api"]["reclassified_for_profile_update"] is True

    # 4. Non-partitioned failed retry across a profile upgrade preserves its original last_window_since
    state_nonpart = tmp_path / "state_nonpart_retry.json"
    state_nonpart.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fss_press": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "failed",
                        "last_window_since": "2026-10-01",
                        "profile_registry_version": "old-v0",
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    captured_nonpart: list[date] = []

    def fake_fetch_nonpart(
        sid,
        spec,
        cutoff,
        timeout,
        *,
        max_pages=10,
        only_partitions=None,
        prev_seen=None,
        has_full_scan_baseline=False,
        outcome=None,
    ):
        captured_nonpart.append(cutoff)
        if outcome is not None:
            outcome.coverage_complete = True
        return [], {}

    monkeypatch.setattr(signals, "_fetch_one_source", fake_fetch_nonpart)
    monkeypatch.setattr(signals, "_DEFAULT_FETCH_ONE_SOURCE", fake_fetch_nonpart)
    r_nonpart = signals.fetch_signals(
        only={"fss_press"},
        state_path=state_nonpart,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert captured_nonpart == [date(2026, 10, 1)]
    assert r_nonpart["receipt"]["sources"]["fss_press"]["window"]["since"] == "2026-10-01"

    # 5. Unchanged records without workflow classification keep identical pre-Wave-1 fingerprints
    legacy_item = {
        "source_id": "hira_fee_api",
        "title": "S5070 유리체강내주입술",
        "published_at": "2026-12-01",
        "effective_from": "2026-12-01",
        "api_relative_points": 1234.5,
    }
    legacy_payload = {
        "title": legacy_item["title"],
        "published_at": legacy_item["published_at"],
        "effective_from": legacy_item["effective_from"],
        "pay_type": "",
        "listed_ceiling_krw": None,
        "unit": "",
        "api_relative_points": 1234.5,
        "status": "",
        "prec_seq": "",
        "attachments": "",
    }
    import hashlib

    expected_fp = hashlib.sha256(
        json.dumps(legacy_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    assert signals._candidate_fingerprint(legacy_item) == expected_fp


def test_kops_safety_alerts_data_attr_pagination_and_malformed_fail_closed(
    monkeypatch, tmp_path: Path
):
    page1 = (
        '<html><body><div class="tbl_list"><table><tbody>'
        '<tr><td>48</td>'
        '<td class="txt_info"><a class="fnMoveDetail" data-atentalarmno="501">정확한 수술 부위 표시 및 확인 필요</a></td>'
        '<td>2024-08-29</td></tr>'
        '<tr><td>47</td>'
        '<td class="txt_info"><a class="fnMoveDetail" data-atentalarmno="500">기타 일반 행정 안내</a></td>'
        '<td>2024-06-05</td></tr>'
        '</tbody></table></div><script>var totalPage = Number(\'2\');</script></body></html>'
    )
    page2 = (
        '<html><body><div class="tbl_list"><table><tbody>'
        '<tr><td>46</td>'
        '<td class="txt_info"><a class="fnMoveDetail" data-atentalarmno="480">백내장 수술 후 안내염 환자안전사고 예방</a></td>'
        '<td>2020-12-11</td></tr>'
        '</tbody></table></div><script>var totalPage = Number(\'2\');</script></body></html>'
    )

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        page = qs.get("page", "1")
        if page == "1":
            return page1
        if page == "2":
            return page2
        return (
            '<html><body><div class="tbl_list"><table><tbody>'
            '<tr><td colspan="4">등록된 데이터가 존재하지 않습니다.</td></tr>'
            '</tbody></table></div><script>var totalPage = Number(\'2\');</script></body></html>'
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)
    r = signals.fetch_signals(
        only={"kops_safety_alerts"},
        since=date(2024, 1, 1),
        max_pages=5,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert not r["errors"]
    src = r["receipt"]["sources"]["kops_safety_alerts"]
    assert src["status"] == "ok"
    assert src["enumeration"]["pages_fetched"] == 2
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["cursor_after"] == {"max_article_id": 501}
    assert len(r["signals"]) == 1
    sig = r["signals"][0]
    assert sig["board_article_id"] == "501"
    assert sig["url"] == (
        "https://www.kops.or.kr/portal/aam/atent/atentAlarmCntrmsrDetail.do?atentAlarmNo=501"
    )
    assert "workflow:patient_safety_kops" in sig["matched_workflows"]

    # Exhausting past totalPage into KOPS empty-list placeholder row completes cleanly.
    r_full = signals.fetch_signals(
        only={"kops_safety_alerts"},
        since=date(2015, 1, 1),
        max_pages=5,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert not r_full["errors"]
    src_full = r_full["receipt"]["sources"]["kops_safety_alerts"]
    assert src_full["status"] == "ok"
    assert src_full["enumeration"]["coverage_complete"] is True
    assert {s["board_article_id"] for s in r_full["signals"]} == {"501", "480"}

    # Missing data-atentalarmno on an article row must fail closed without advancing watermark.
    state_file = tmp_path / "kops_state.json"
    seed_ts = "2026-12-28T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "kops_safety_alerts": {
                        "last_success_at": seed_ts,
                        "last_attempt_at": seed_ts,
                        "last_status": "ok",
                        "profile_registry_version": profiles.PROFILE_REGISTRY_VERSION,
                        "cursor": {"max_article_id": 500},
                        "seen": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    bad_page = (
        '<html><body><div class="tbl_list"><table><tbody>'
        '<tr><td>49</td><td class="txt_info"><a class="fnMoveDetail">속성 누락 주의경보</a></td><td>2026-12-30</td></tr>'
        '<tr><td>48</td><td class="txt_info"><a class="fnMoveDetail" data-atentalarmno="499">이전 안내</a></td><td>2026-12-20</td></tr>'
        '</tbody></table></div><script>var totalPage = Number(\'1\');</script></body></html>'
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: bad_page)
    r_bad = signals.fetch_signals(
        only={"kops_safety_alerts"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_bad["receipt"]["sources"]["kops_safety_alerts"]["status"] == "coverage_gap"
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["sources"]["kops_safety_alerts"]["last_success_at"] == seed_ts

    # Script-advertised totalPage=3 must reject an empty intermediate page 2
    # even when page 2 carries the KOPS empty-list placeholder and no visible nav controls exist.
    page1_three = page1.replace("Number('2')", "Number('3')")
    empty_mid = (
        '<html><body><div class="tbl_list"><table><tbody>'
        '<tr><td colspan="4">등록된 데이터가 존재하지 않습니다.</td></tr>'
        '</tbody></table></div><script>var totalPage = Number(\'3\');</script></body></html>'
    )
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: page1_three if dict(parse_qsl(urlsplit(url).query)).get("page", "1") == "1" else empty_mid,
    )
    r_conflict = signals.fetch_signals(
        only={"kops_safety_alerts"},
        since=date(2015, 1, 1),
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r_conflict["receipt"]["sources"]["kops_safety_alerts"]["status"] == "coverage_gap"
    saved_after = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved_after["sources"]["kops_safety_alerts"]["last_success_at"] == seed_ts
