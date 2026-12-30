"""Regression tests for Korean court ruling signal collection and cross-source deduplication."""

from datetime import date
from urllib.parse import parse_qsl, unquote_to_bytes, urlsplit

from oph_changelog import signals


def test_court_signals_deduplicate_within_and_across_law_and_scourt(monkeypatch):
    monkeypatch.setenv("MOLEG_OC", "fixture-oc")

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        parsed = urlsplit(url)
        params = dict(parse_qsl(parsed.query))
        if parsed.netloc == "www.law.go.kr":
            assert params["target"] == "prec"
            assert params["search"] == "2"
            term = params["query"]
            if term == "백내장":
                return """<PrecSearch><prec>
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
                    <사건번호>2025두10001</사건번호>
                    <사건종류명>일반행정</사건종류명>
                    <사건명>장해급여부지급처분취소</사건명>
                    <선고일자>2025.05.01</선고일자>
                </prec><prec>
                    <판례일련번호>999002</판례일련번호>
                    <법원명>서울행정법원</법원명>
                    <사건번호>2024구합100</사건번호>
                    <사건종류명>일반행정</사건종류명>
                    <사건명>손해배상(의)</사건명>
                    <선고일자>0001.01.01</선고일자>
                </prec></PrecSearch>"""
            return "<PrecSearch/>"

        if parsed.path.endswith("DcNewsListAction.work"):
            raw_word = parsed.query.split("searchWord=")[-1]
            word = unquote_to_bytes(raw_word).decode("euc-kr", errors="replace")
            if word == "백내장":
                return """<table><tbody>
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
            return "<table><tbody><tr><td>자료가 없습니다.</td></tr></tbody></table>"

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
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"law_prec_api", "scourt_major_rulings"},
        since=date(2025, 1, 1),
    )
    assert not report["errors"]
    by_key = {row["case_key"]: row for row in report["signals"]}
    assert set(by_key) == {"서울서부지방법원:2024나44829", "광주지방법원:2023가단537844"}

    merged = by_key["서울서부지방법원:2024나44829"]
    assert merged["source_id"] == "law_prec_api"
    assert merged["prec_seq"] == "612965"
    assert merged["also_seen_in"] == ["scourt_major_rulings"]
    assert any("seqnum=27538" in u for u in merged["alternate_urls"])

    lower = by_key["광주지방법원:2023가단537844"]
    assert lower["source_id"] == "scourt_major_rulings"
    assert lower["case_number"] == "2023가단537844"
    assert lower["published_at"] == "2026-08-21"


def test_non_ophthalmic_korean_compound_words_do_not_match_eye_keywords():
    assert signals._matches("본 사안과 관련하여 법안과 대안과 현안과를 검토", ("안과",)) == []
    assert signals._matches("안과의원 백내장 수술 설명의무", ("안과",)) == ["안과"]
    assert signals.normalize_case_key("서울고법", "2021-나-2046811, 2046812") == "서울고등법원:2021나2046811"
