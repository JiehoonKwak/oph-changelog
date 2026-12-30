"""Captured HIRA index and master-list shapes, restricted to fields used by the signal collector."""

from datetime import date
from subprocess import CompletedProcess
from urllib.parse import parse_qsl, urlsplit

import pytest

from oph_changelog import signals


def test_hira_masters_keep_exact_codes_and_effective_dates_on_partial_failure(
    monkeypatch, catalog,
):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fixture+only")
    paths = set()
    requested_acts = set()

    def get(url, *, timeout):
        parsed = urlsplit(url)
        paths.add(parsed.path.rsplit("/", 1)[-1])
        query = dict(parse_qsl(parsed.query))
        if "mdfeeCd" in query:
            requested_acts.add(query["mdfeeCd"])
        rows = ""
        if query.get("mdfeeCd") == "S5070":
            rows = (
                "<item><mdfeeCd>S5070</mdfeeCd><korNm>유리체내주입술/</korNm>"
                "<adtStaDd>20260101</adtStaDd><payTpCd>급여</payTpCd>"
                "<cvalPnt>1379.02</cvalPnt><unprc1>131830</unprc1></item>"
                "<item><mdfeeCd>S5070001</mdfeeCd><korNm>유리체내주입술/제2의수술</korNm></item>"
            )
        if query.get("mdfeeCd") == "D8101":
            rows = (
                "<item><mdfeeCd>D8101006</mdfeeCd><payTpCd>급여</payTpCd>"
                "<cvalPnt>396.99</cvalPnt></item>"
                "<item><mdfeeCd>D8101006Z</mdfeeCd><payTpCd>급여</payTpCd>"
                "<cvalPnt>345.38</cvalPnt></item>"
            )
        if query.get("mdfeeCd") == "S5121":
            raise RuntimeError("HTTP fetch failed (rc=28)")
        if query.get("mdfeeCd") == "EZ796":
            rows = "<item><mdfeeCd>EZ796</mdfeeCd><korNm>안구광학단층촬영[편측]/</korNm></item>"
        if query.get("mdivCd") == "250098":
            rows = (
                "<item><mcatCd>I0601073</mcatCd><mdivCd>250098</mdivCd>"
                "<itmNm>ISTENT</itmNm><payTpNm>급여</payTpNm></item>"
            )
        if query.get("mdivCd") == "090017":
            rows = (
                "<item><mcatCd>I0601001</mcatCd><mdivCd>090017</mdivCd>"
                "<itmNm>GLAUCOMA VALVE</itmNm><payTpNm>급여</payTpNm></item>"
            )
        if query.get("mdivCd") == "090019":
            rows = (
                "<item><mcatCd>I0651053</mcatCd><mdivCd>090019</mdivCd>"
                "<itmNm>RINGJECT</itmNm><payTpNm>급여</payTpNm>"
                "<mxUnprc>128460</mxUnprc><unit>1SET</unit></item>"
            )
        if query.get("mcatCd") == "BC8002QH":
            rows = (
                "<item><mcatCd>BC8002QH</mcatCd><mdivCd>900212</mdivCd>"
                "<itmNm>PRIMARY-O</itmNm><payTpNm>비급여</payTpNm></item>"
            )
        if query.get("mdivCd") == "090009":
            # A suspended product still carries a nonzero unit price in the master.
            rows = (
                "<item><mcatCd>I0201073</mcatCd><mdivCd>090009</mdivCd>"
                "<itmNm>INNOSELF-L</itmNm><payTpNm>급여</payTpNm>"
                "<nomNm>전규격</nomNm><mxUnprc>110920</mxUnprc><unit>1EA</unit></item>"
                "<item><mcatCd>I0201013</mcatCd><mdivCd>090009</mdivCd>"
                "<payTpNm>급여중지</payTpNm><mxUnprc>97720</mxUnprc><unit>1EA</unit></item>"
            )
        if query.get("itmNm") == "아일리아":
            rows = (
                "<item><mdsCd>641105770</mdsCd><itmNm>아일리아프리필드시린지(애플리버셉트)</itmNm>"
                "<adtStaDd>20161001</adtStaDd><payTpNm>삭제</payTpNm></item>"
            )
        return f"<response><resultCode>00</resultCode><items>{rows}</items></response>"

    monkeypatch.setattr(signals, "_http_get", get)
    result = signals.fetch_signals(
        only={"hira_drug_price_api", "hira_fee_api", "hira_material_api"}
    )
    assert paths == {
        "getDgamtList",
        "getDiagnossMdfeeList",
        "getPaymentNonPaymentList1.2",
    }
    # HIRA accepts five-character prefixes, then the collector filters exact fee codes.
    fee_codes = {
        code
        for item in catalog.evidence.values()
        for code in (item.structured_payload.edi_act_code, item.structured_payload.edi_fee_code)
        if code
    }
    assert {code[:5] for code in fee_codes} <= requested_acts
    assert fee_codes <= signals.read_hira_fee_codes()
    # Some fees (e.g. FST) identify the act on the procedure, not in the payload.
    assert {
        code
        for entity in catalog.entities.values()
        if entity.entity_type == "procedure"
        for key, code in entity.external_ids.items()
        if key.startswith("edi_") or key == "hira_procedure_code"
    } <= requested_acts
    # Both routes share the MIGS entity and appear only in the coverage notice.
    assert {"S5038", "S5039"} <= requested_acts
    assert "S5121" in result["errors"]["hira_fee_api"]
    rows = {row["code"]: row for row in result["signals"]}
    assert rows.keys() == {
        "S5070", "EZ796", "D8101006", "641105770", "I0601073", "I0201073", "I0201013",
        "I0601001", "I0651053", "BC8002QH",
    }
    assert rows["I0601001"]["title"] == "GLAUCOMA VALVE"
    assert rows["I0651053"]["unit"] == "1SET"
    assert rows["BC8002QH"]["pay_type"] == "비급여"
    assert rows["D8101006"]["api_relative_points"] == 396.99
    assert rows["I0201073"]["listed_ceiling_krw"] == 110920
    assert rows["I0201073"]["unit"] == "1EA"
    assert "effective_from" not in rows["I0201073"]
    assert rows["I0201013"]["pay_type"] == "급여중지"
    assert "listed_ceiling_krw" not in rows["I0201013"]
    assert rows["S5070"]["effective_from"] == "2026-01-01"
    assert rows["S5070"]["api_relative_points"] == 1379.02
    assert "listed_ceiling_krw" not in rows["S5070"]
    assert rows["641105770"]["effective_from"] == "2016-10-01"
    assert rows["641105770"]["pay_type"] == "삭제"
    assert rows["I0601073"]["title"] == "ISTENT"
    assert "effective_from" not in rows["I0601073"]
    assert all(not row.get("published_at") for row in rows.values())
    assert "fixture" not in str(result)


def test_hira_drug_master_finds_biosimilars_without_oncology_or_deleted_prices(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fixture+only")
    # HIRA uses 애플리버셉트 for both classes. An old Lucentis listing has a zero amount.
    medicines = (
        ("051500121", "아필리부주40밀리그램/밀리리터(애플리버셉트)", "439", "급여", 198000),
        ("652000931", "잘트랩주25mg/mL(애플리버셉트)", "421", "급여", 351402),
        ("643309211", "루센비에스주10밀리그램/밀리리터(라니비주맙)", "439", "급여", 149914),
        ("653603301", "비오뷰프리필드시린지(브롤루시주맙)", "439", "급여", 735050),
        ("665600191", "코솝에스점안액_(0.2mL)", "131", "급여", 726),
        ("E01631541", "루센티스주10mg/ml", "439", "삭제", 0),
    )

    def get(url, *, timeout):
        query = dict(parse_qsl(urlsplit(url).query))["itmNm"]
        rows = "".join(
            f"<item><mdsCd>{code}</mdsCd><itmNm>{title}</itmNm><meftDivNo>{group}</meftDivNo>"
            f"<payTpNm>{status}</payTpNm><mxCprc>{price}</mxCprc></item>"
            for code, title, group, status, price in medicines
            if query in title
        )
        return f"<response><resultCode>00</resultCode><items>{rows}</items></response>"

    monkeypatch.setattr(signals, "_http_get", get)
    report = signals.fetch_signals(only={"hira_drug_price_api"})
    assert not report["errors"]
    assert {s["code"]: s.get("listed_ceiling_krw") for s in report["signals"]} == {
        "051500121": 198000,
        "643309211": 149914,
        "653603301": 735050,
        "665600191": 726,
        "E01631541": None,
    }


def test_glaucoma_combination_signals_exclude_unrelated_brand_matches(monkeypatch):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fixture+only")
    # The same substring occurs in a single-agent eyedrop and a systemic injection.
    medicines = (
        ("651203651", "에스솝점안액_(5mL)", "538300COS", "5", "mL/병", 10615),
        ("665600181", "트루솝점안액(도르졸라미드염산염)", "148830COS", "5", "mL/병", 0),
        ("664001562", "비아트리스이솝틴주5밀리그램", "247630BIJ", "5", "mL/관", 0),
        ("643903652", "듀얼콥점안액_(10mL)", "538400COS", "10", "mL/병", 17685),
        ("670606201", "코도르에스점안액_(0.4mL)", "541900COS", "0.4", "mL/관", 829),
        ("655500390", "코솝점안액", "332100COS", "1", "ml", 0),
    )

    def get(url, *, timeout):
        term = dict(parse_qsl(urlsplit(url).query))["itmNm"]
        rows = "".join(
            f"<item><mdsCd>{code}</mdsCd><itmNm>{title}</itmNm>"
            f"<gnlNmCd>{ingredient}</gnlNmCd><payTpNm>{'급여' if price else '삭제'}</payTpNm>"
            f"<nomNm>{size}</nomNm><unit>{unit}</unit><mxCprc>{price}</mxCprc></item>"
            for code, title, ingredient, size, unit, price in medicines
            if term in title
        )
        return f"<response><resultCode>00</resultCode><items>{rows}</items></response>"

    monkeypatch.setattr(signals, "_http_get", get)
    report = signals.fetch_signals(only={"hira_drug_price_api"})
    assert not report["errors"]
    assert {
        s["code"]: (s.get("listed_ceiling_krw"), s.get("unit"))
        for s in report["signals"]
    } == {
        "651203651": (10615, "5mL/병"),
        "643903652": (17685, "10mL/병"),
        "670606201": (829, "0.4mL/관"),
        "655500390": (None, None),
    }


def test_api_credentials_stay_out_of_curl_arguments_and_error_reports(monkeypatch):
    url = "https://apis.data.go.kr/example?serviceKey=fixture-only"
    commands = []

    def fail(argv, **kwargs):
        commands.append(argv)
        return CompletedProcess(
            argv,
            22,
            stdout=f"{url}\n403".encode(),
            stderr=f"curl failed for {url}".encode(),
        )

    monkeypatch.setattr(signals.subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="rc=22") as failure:
        signals._http_get(url)
    assert "fixture-only" not in str(commands)
    assert "fixture-only" not in str(failure.value)


def test_openfda_empty_window_is_distinct_from_missing_endpoint(monkeypatch):
    responses = iter(
        [
            '{"error":{"code":"NOT_FOUND","message":"No matches found!"}}\n404',
            "page not found\n404",
        ]
    )

    def request(argv, **kwargs):
        return CompletedProcess(argv, 22, stdout=next(responses).encode())

    monkeypatch.setattr(signals.subprocess, "run", request)
    assert signals._fetch_openfda_drugs(date.today(), 5) == []
    with pytest.raises(RuntimeError, match="status=404"):
        signals._fetch_openfda_drugs(date.today(), 5)


def _case_index(total, records):
    rows = "".join(
        f"""<tr><td class="col-tit">
            <a href="#" onclick="viewInsuAdtCrtr({n}, '20241031', '1', '{reg}', '{n}'); return false;">{title}</a>
            </td><td class="col-date">2024-10-31</td></tr>"""
        for n, (reg, title) in enumerate(records, 1)
    )
    return f"""<ul id="searchLy"><li class="on">심의사례공개({total}건)</li></ul>
        <p class="total-txt">전체 : <span>{total}</span>건</p>
        <table><tbody>{rows}</tbody></table>"""


def test_hira_case_titles_retain_separate_same_day_releases(monkeypatch):
    def get(url, *, timeout):
        params = dict(parse_qsl(urlsplit(url).query))
        assert params["tabGbn"] == params["decIteTpCd"] == "10"
        assert params["startDt"] == params["startDate"] == "2024-10-31"
        assert params["searchCondition"] == "TXT12"  # TXT_KWD can omit untagged releases.
        return _case_index(3, [
            ("0004", "럭스터나주 성과평가"),
            ("0005", "럭스터나주 사전승인"),
            ("0006", "Octreotide 주사제"),
        ])

    monkeypatch.setattr(signals, "_http_get", get)
    report = signals.fetch_signals(only={"hira_case_reviews"}, since=date(2024, 10, 31))
    assert not report["errors"]
    assert [row["url"].split("?")[1] for row in report["signals"]] == [
        "mtgHmeDd=20241031&mtgMtrRegSno=0004&sno=1",
        "mtgHmeDd=20241031&mtgMtrRegSno=0005&sno=1",
    ]
    for row in report["signals"]:
        assert row["published_at"] == "2024-10-31"
        assert row["private_fulltext_only"] and row["license_class"] == "kogl_4_link_only"


@pytest.mark.parametrize(
    "total,records,failed",
    [
        (0, [], False),
        (2, [("0001", "황반부종")], True),
        (2, [("0001", "황반부종")] * 2, True),
    ],
)
def test_hira_case_index_distinguishes_empty_from_incomplete(monkeypatch, total, records, failed):
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: _case_index(total, records))
    report = signals.fetch_signals(only={"hira_case_reviews"}, since=date(2020, 1, 1))
    assert ("hira_case_reviews" in report["errors"]) == failed
    assert not report["signals"]


def test_hira_notices_retains_regulatory_titles_without_ophthalmic_keywords(monkeypatch):
    html = """
    <table><tbody>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12455">허가초과 약제 비급여 사용 승인·불승인 사례 공개</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12453">[질병군] 치료재료 별도보상 코드 목록('27.1.1. 기준)</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12452">[약제] 고시 제2026-286호 요양급여의 적용기준 및 방법에 관한 세부사항 안내(수정)</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12446">2027년 선별집중심사 대상항목 안내</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12500">고시 제 2027-1호 개정 안내</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12499">정기 직원 채용 안내</a></td></tr>
      <tr><td><a href="/bbsDummy.do?brdBltNo=12498">홈페이지 시스템 점검 안내</a></td></tr>
    </tbody></table>
    """
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: html)
    report = signals.fetch_signals(only={"hira_notices"}, since=date(2026, 12, 28))
    assert not report["errors"]
    urls = [row["url"].split("?")[1] for row in report["signals"]]
    assert urls == [
        "brdBltNo=12455",
        "brdBltNo=12453",
        "brdBltNo=12452",
        "brdBltNo=12446",
        "brdBltNo=12500",
    ]
    assert "제2026-286호" in report["signals"][2]["matched_keywords"]
    assert "제2027-1호" in report["signals"][4]["matched_keywords"]


def test_fetch_signals_runs_sources_concurrently_and_isolates_errors(monkeypatch):
    import threading

    barrier = threading.Barrier(2, timeout=2.0)

    def fake_one(sid, spec, cutoff, timeout):
        if sid == "hira_notices":
            barrier.wait()
            return ([{"source_id": sid, "title": "제2026-286호"}], {})
        if sid == "kmedi_dispute":
            barrier.wait()
            return ([], {sid: "upstream timeout"})
        raise AssertionError(f"unexpected source {sid}")

    monkeypatch.setattr(signals, "_fetch_one_source", fake_one)
    report = signals.fetch_signals(only={"kmedi_dispute", "hira_notices"}, since=date(2026, 12, 28))
    assert report["sources_checked"] == ["hira_notices", "kmedi_dispute"]
    assert [row["source_id"] for row in report["signals"]] == ["hira_notices"]
    assert report["errors"] == {"kmedi_dispute": "upstream timeout"}


def test_hira_notices_scans_page_2_and_deduplicates_board_posts(monkeypatch):
    page1 = """
    <table><tbody>
      <tr><td><a href="/bbsDummy.do?pgmid=HIRAA020002000100&brdBltNo=12470&pageIndex=1">[행위] 고시 제2026-306호 개정</a></td></tr>
      <tr><td><a href="/bbsDummy.do?pgmid=HIRAA020002000100&brdBltNo=12469&pageIndex=1">[행위] 고시 제2026-252호 질의응답</a></td></tr>
    </tbody></table>
    """
    page2 = """
    <table><tbody>
      <tr><td><a href="/bbsDummy.do?pgmid=HIRAA020002000100&brdBltNo=12469&pageIndex=2">[행위] 고시 제2026-252호 질의응답</a></td></tr>
      <tr><td><a href="/bbsDummy.do?pgmid=HIRAA020002000100&brdBltNo=12463&pageIndex=2">[행위] 고시 제2026 - 298호 「본인일부부담금 산정특례에 관한 기준」 일부개정</a></td></tr>
      <tr><td><a href="/bbsDummy.do?pgmid=HIRAA020002000100&brdBltNo=12461&pageIndex=2">[질병군] 소아연령 가산대상 항목 및 금액</a></td></tr>
    </tbody></table>
    """

    def fake_get(url, **kw):
        return page2 if "pageIndex=2" in url else page1

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(only={"hira_notices"}, since=date(2026, 12, 28))
    assert not report["errors"]
    blt_nos = [
        row["url"].split("brdBltNo=")[1].split("&")[0]
        for row in report["signals"]
    ]
    assert blt_nos == ["12470", "12469", "12463", "12461"]


def test_hira_master_aborts_after_flapping_transport_timeouts(monkeypatch):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(
        signals,
        "read_hira_fee_codes",
        lambda: tuple(f"S{5000 + i}" for i in range(12)),
    )
    calls: list[str] = []

    def fake_items(url, key, timeout, params, max_pages=2):
        term = params["mdfeeCd"]
        calls.append(term)
        # Alternate success and timeout so consecutive_transport_failures never hits 2,
        # verifying the total_transport_failures cap still aborts early.
        if len(calls) % 2 == 1:
            raise signals._HttpFailure("HTTP fetch failed (rc=28, status=0)", status=0, body="")
        return iter([])

    monkeypatch.setattr(signals, "_data_go_kr_items", fake_items)
    errors: dict[str, str] = {}
    signals._fetch_hira_master(signals.SOURCE_REGISTRY["hira_fee_api"], 5.0, errors)
    assert len(calls) == 7
    assert "aborted 5 remaining queries after transport timeouts" in errors["hira_fee_api"]
