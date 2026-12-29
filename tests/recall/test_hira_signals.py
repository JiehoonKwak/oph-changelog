"""Captured HIRA master-list shapes, restricted to fields used by the signal collector."""

from datetime import date
from subprocess import CompletedProcess
from urllib.parse import parse_qsl, urlsplit

import pytest

from oph_changelog import signals


def test_hira_masters_keep_exact_codes_and_effective_dates_on_partial_failure(
    monkeypatch,
):
    monkeypatch.setenv("DATA_GO_KR_KEY", "fixture+only")
    paths = set()

    def get(url, *, timeout):
        parsed = urlsplit(url)
        paths.add(parsed.path.rsplit("/", 1)[-1])
        query = dict(parse_qsl(parsed.query))
        rows = ""
        if query.get("mdfeeCd") == "S5070":
            rows = (
                "<item><mdfeeCd>S5070</mdfeeCd><korNm>유리체내주입술/</korNm>"
                "<adtStaDd>20260101</adtStaDd><payTpCd>급여</payTpCd></item>"
                "<item><mdfeeCd>S5070001</mdfeeCd><korNm>유리체내주입술/제2의수술</korNm></item>"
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
    assert "S5121" in result["errors"]["hira_fee_api"]
    rows = {row["code"]: row for row in result["signals"]}
    assert rows.keys() == {"S5070", "EZ796", "641105770", "I0601073"}
    assert rows["S5070"]["effective_from"] == "2026-01-01"
    assert rows["641105770"]["effective_from"] == "2016-10-01"
    assert rows["641105770"]["pay_type"] == "삭제"
    assert rows["I0601073"]["title"] == "ISTENT"
    assert "effective_from" not in rows["I0601073"]
    assert all(not row.get("published_at") for row in rows.values())
    assert "fixture" not in str(result)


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
