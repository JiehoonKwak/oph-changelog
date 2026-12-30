"""Regression tests for Korean court ruling signal collection and cross-source deduplication."""

from datetime import date
from urllib.parse import parse_qsl, unquote_to_bytes, urlsplit

from oph_changelog import signals


def test_court_signals_paginate_verify_ambiguous_hits_and_deduplicate_across_sources(monkeypatch):
    monkeypatch.setenv("MOLEG_OC", "fixture-oc")

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        parsed = urlsplit(url)
        params = dict(parse_qsl(parsed.query))
        if parsed.netloc == "www.law.go.kr" and parsed.path.endswith("lawSearch.do"):
            assert params["target"] == "prec"
            assert params["search"] == "2"
            term = params["query"]
            page = int(params["page"])
            if term == "백내장":
                return """<PrecSearch><totalCnt>4</totalCnt><prec>
                    <판례일련번호>614529</판례일련번호>
                    <법원명>서울서부지법</법원명>
                    <사건번호>2024나44829</사건번호>
                    <사건종류명>민사</사건종류명>
                    <사건명>보험금</사건명>
                    <선고일자>2025.04.11</선고일자>
                </prec><prec>
                    <판례일련번호>612965</판례일련번호>
                    <법원명>서울서부지방법원</법원명>
                    <사건번호>2024나44829</사건번호>
                    <사건종류명>민사</사건종류명>
                    <사건명>보험금</사건명>
                    <선고일자>2025.04.11</선고일자>
                </prec><prec>
                    <판례일련번호>999001</판례일련번호>
                    <법원명>대법원</법원명>
                    <사건번호>2025다10001</사건번호>
                    <사건종류명>민사</사건종류명>
                    <사건명>손해배상(기)·퇴직금</사건명>
                    <선고일자>2025.05.01</선고일자>
                </prec><prec>
                    <판례일련번호>999002</판례일련번호>
                    <법원명>서울행정법원</법원명>
                    <사건번호>2024구합100</사건번호>
                    <사건종류명>일반행정</사건종류명>
                    <사건명>손해배상(의)</사건명>
                    <선고일자>0001.01.01</선고일자>
                </prec></PrecSearch>"""
            if term == "안과의사" and page == 1:
                filler = "".join(
                    f"""<prec>
                        <판례일련번호>{800000 + i}</판례일련번호>
                        <법원명>서울고등법원</법원명>
                        <사건번호>2025나{10000 + i}</사건번호>
                        <사건종류명>민사</사건종류명>
                        <사건명>임료</사건명>
                        <선고일자>2025.04.01</선고일자>
                    </prec>"""
                    for i in range(99)
                )
                return f"""<PrecSearch><totalCnt>101</totalCnt><prec>
                    <판례일련번호>609345</판례일련번호>
                    <법원명>서울고등법원</법원명>
                    <사건번호>2024나2011656</사건번호>
                    <사건종류명>민사</사건종류명>
                    <사건명>손해배상(기)</사건명>
                    <선고일자>2025.04.09</선고일자>
                </prec>{filler}</PrecSearch>"""
            if term == "안과의사" and page == 2:
                return """<PrecSearch><totalCnt>101</totalCnt><prec>
                    <판례일련번호>179821</판례일련번호>
                    <법원명>대법원</법원명>
                    <사건번호>2014다22871</사건번호>
                    <사건종류명>민사</사건종류명>
                    <사건명>손해배상(의)</사건명>
                    <선고일자>2025.02.01</선고일자>
                </prec></PrecSearch>"""
            return "<PrecSearch><totalCnt>0</totalCnt></PrecSearch>"

        if parsed.netloc == "www.law.go.kr" and parsed.path.endswith("lawService.do"):
            if params["ID"] == "609345":
                return "<PrecService><판례내용>전력요금 제1안과 제2안 의사를 검토하였다.</판례내용></PrecService>"
            if params["ID"] == "179821":
                return "<PrecService><판례내용>안과의사가 시력교정술 전 설명의무를 위반하였다.</판례내용></PrecService>"
            raise AssertionError(f"unexpected detail ID: {params['ID']}")

        if parsed.path.endswith("DcNewsListAction.work"):
            raw_word = parsed.query.split("searchWord=")[-1]
            word = unquote_to_bytes(raw_word).decode("euc-kr", errors="replace")
            select_html = (
                '<select name="searchOption">'
                '<option value="000210">서울중앙지방법원</option>'
                '<option value="000215">서울서부지방법원</option>'
                '<option value="000510">광주지방법원</option>'
                "</select>"
            )
            if word == "백내장":
                return f"""{select_html}<table><tbody>
                <tr>
                  <td>1</td>
                  <td><a href="#" onclick="fn_view('27538','000215');return false;">[민사] 백내장 수술 후 입원치료비 보험금 기각</a></td>
                  <td>서울서부지방법원</td><td></td><td>100</td>
                </tr>
                <tr>
                  <td>2</td>
                  <td><a href="#" onclick="fn_view('28443','000510');return false;">[민사] 첫 내원 당일 백내장 수술 설명의무 위반</a></td>
                  <td>광주지방법원</td><td></td><td>200</td>
                </tr>
                </tbody></table>"""
            if word == "라식":
                return f"""{select_html}<table><tbody>
                <tr>
                  <td>1</td>
                  <td><a href="#" onclick="fn_view('6319','000210');return false;">라식수술과 관련하여 설명의무 위반을 인정한 사례</a></td>
                  <td></td><td></td><td>300</td>
                </tr>
                </tbody></table>"""
            return f"{select_html}<table><tbody><tr><td>자료가 없습니다.</td></tr></tbody></table>"

        if parsed.path.endswith("DcNewsViewAction.work"):
            if params["seqnum"] == "27538":
                return """<table>
                <tr><th>제목</th><td>[민사] 백내장 수술 후 입원치료를 받았다며 보험금을 청구하였으나 기각된 사안</td></tr>
                <tr><th>작성자</th><td>서울서부지방법원</td></tr>
                <tr><th>작성일</th><td>2025-11-05</td></tr>
                <tr><th>첨부파일</th><td>[1] 2024나44829_판결문.pdf</td></tr>
                </table>"""
            if params["seqnum"] == "28443":
                return """<table>
                <tr><th>제목</th><td>[민사] 첫 내원 당일 백내장 수술 설명의무 위반 (광주지방법원 2023가단537844)</td></tr>
                <tr><th>작성자</th><td>광주지방법원</td></tr>
                <tr><th>작성일</th><td>2026-08-21</td></tr>
                <tr><th>첨부파일</th><td>[1] 광주지방법원_2023가단537844.pdf</td></tr>
                </table>"""
            if params["seqnum"] == "6319":
                return """<table>
                <tr><th>제목</th><td>라식수술과 관련하여 설명의무 위반을 인정한 사례</td></tr>
                <tr><th>작성자</th><td></td></tr>
                <tr><th>작성일</th><td>2025-03-01</td></tr>
                <tr><th>첨부파일</th><td>[1] 2008가합107110[1].pdf</td></tr>
                </table>"""
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"law_prec_api", "scourt_major_rulings"},
        since=date(2025, 1, 1),
    )
    assert not report["errors"]
    keys = [row["case_key"] for row in report["signals"]]
    assert len(keys) == len(set(keys)) == 4

    by_key = {row["case_key"]: row for row in report["signals"]}
    assert set(by_key) == {
        "서울서부지방법원:2024나44829",
        "대법원:2014다22871",
        "광주지방법원:2023가단537844",
        "서울중앙지방법원:2008가합107110",
    }

    merged = by_key["서울서부지방법원:2024나44829"]
    assert merged["source_id"] == "law_prec_api"
    assert merged["prec_seq"] == "612965"
    assert merged["also_seen_in"] == ["scourt_major_rulings"]
    assert merged["alternate_urls"] == [
        "https://www.scourt.go.kr/portal/dcboard/DcNewsViewAction.work?gubun=44&seqnum=27538&cbub_code=000215"
    ]

    assert by_key["대법원:2014다22871"]["source_id"] == "law_prec_api"
    assert by_key["서울중앙지방법원:2008가합107110"]["court"] == "서울중앙지방법원"


def test_non_ophthalmic_korean_compound_words_do_not_match_eye_keywords():
    assert signals._matches("본 사안과 관련하여 제1안과 법안과 대안과 현안과를 검토", ("안과",)) == []
    assert signals._matches("안과의원 백내장 수술 설명의무", ("안과",)) == ["안과"]
    assert signals.normalize_case_key("서울고법", "2021-나-2046811, 2046812") == "서울고등법원:2021나2046811"
    assert signals.normalize_case_key("", "2008가합107110") is None
