"""Red/green regression tests for fda_medwatch, mfds_device_recall_api, and neca_nhta adapters."""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, date, datetime
from urllib.parse import parse_qsl, urlsplit

from oph_changelog import signals

CAPTURED_FDA_WATCHMAN_ROW = (
    '<tr><td>12/29/2026</td>'
    '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/'
    'early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery">'
    'Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System'
    '</a></td>'
    '<td>Left Atrial Appendage Closure Device</td>'
    '<td>Early Alert - FDA Collecting Information</td></tr>'
)

CAPTURED_FDA_DEVICE_COMM_ROW = (
    '<tr><td>12/22/2026</td>'
    '<td><a href="/medical-devices/safety-communications/'
    'evaluation-safety-concerns-shark-cryoglow-and-shark-cryoglow-plus-led-face-masks-fda-safety">'
    'Evaluation of Safety Concerns with Shark CryoGlow and Shark CryoGlow Plus LED Face Masks: FDA Safety Communication'
    '</a></td>'
    '<td>Light Based Face Masks</td></tr>'
)

CAPTURED_FDA_DRUG_COMM_ROW = (
    '<tr><td>11-9-2026</td>'
    '<td><a href="/drugs/drug-safety-communications/'
    'fda-requires-safety-labeling-changes-glucagon-peptide-1-receptor-agonists-glp-1-ras-due-potential">'
    'FDA Requires Safety Labeling Changes for Glucagon-Like Peptide-1 Receptor Agonists (GLP-1 RAs) '
    'Due to Potential Increased Risk of Rare But Serious Eye Condition'
    '</a></td></tr>'
)


def test_fda_device_recalls_early_alerts_parser_preserves_watchman_and_lifecycle_status():
    html = (
        "<table><tbody>"
        f"{CAPTURED_FDA_WATCHMAN_ROW}"
        '<tr><td>12/28/2026</td>'
        '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector">'
        'Early Alert: Example Corp Recalls Toric Intraocular Lens Injector</a></td>'
        '<td>Ophthalmic Devices</td>'
        '<td>Early Alert - FDA Collecting Information</td></tr>'
        '<tr><td>12/15/2026</td>'
        '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/confirmed-glaucoma-shunt">'
        'Confirmed Recall: Example Glaucoma Drainage Implant</a></td>'
        '<td>Ophthalmic Devices</td>'
        '<td>Recall Confirmed</td></tr>'
        "</tbody></table>"
    )

    rows = signals._parse_fda_device_recalls_early_alerts(html)
    assert len(rows) == 3

    watchman = rows[0]
    assert watchman["published_at"] == "2026-12-29"
    assert watchman["alert_kind"] == "device_recall_or_early_alert"
    assert watchman["product_area"] == "Left Atrial Appendage Closure Device"
    assert watchman["status"] == "Early Alert - FDA Collecting Information"
    assert watchman["lifecycle_stage"] == "early_alert"
    assert watchman["url"].startswith(
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/"
    )

    confirmed = rows[2]
    assert confirmed["published_at"] == "2026-12-15"
    assert confirmed["status"] == "Recall Confirmed"
    assert confirmed["lifecycle_stage"] == "recall_confirmed"


def test_fda_medwatch_combines_distinct_official_pages_filters_watchman_and_tracks_lifecycle_change(
    monkeypatch, tmp_path
):
    iol_status = {"value": "Early Alert - FDA Collecting Information"}

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        if url == signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL:
            return (
                "<table><tbody>"
                f"{CAPTURED_FDA_WATCHMAN_ROW}"
                '<tr><td>12/28/2026</td>'
                '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector">'
                'Early Alert: Example Corp Recalls Toric Intraocular Lens Injector</a></td>'
                '<td>Ophthalmic Devices</td>'
                f'<td>{iol_status["value"]}</td></tr>'
                '<tr><td>01/31/2025</td>'
                '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/old-item">Old Item</a></td>'
                '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
                "</tbody></table>"
            )
        if url == signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL:
            return (
                "<table><tbody>"
                f"{CAPTURED_FDA_DEVICE_COMM_ROW}"
                '<tr><td>12/20/2026</td>'
                '<td><a href="/medical-devices/safety-communications/corneal-crosslinking-warning">'
                'Update on Corneal Cross-Linking Ultraviolet System: FDA Safety Communication</a></td>'
                '<td>Ophthalmic Devices</td></tr>'
                '<tr><td>10/25/2024</td>'
                '<td><a href="/medical-devices/safety-communications/old-comm">Old Comm</a></td>'
                '<td>General</td></tr>'
                "</tbody></table>"
            )
        if url == signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL:
            return (
                "<table><tbody>"
                f"{CAPTURED_FDA_DRUG_COMM_ROW}"
                '<tr><td>01-15-2024</td>'
                '<td><a href="/drugs/drug-safety-communications/old-drug">Old Drug</a></td></tr>'
                "</tbody></table>"
            )
        if url == signals.FDA_MEDWATCH_RSS_URL:
            return (
                "<rss><channel>"
                "<item>"
                "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
                "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
                "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Cardiology device early alert.</description>"
                "</item>"
                "<item>"
                "<title>Early Alert: Example Corp Recalls Toric Intraocular Lens Injector</title>"
                "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector</link>"
                "<pubDate>Mon, 28 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Duplicate RSS entry without table status column.</description>"
                "</item>"
                "<item>"
                "<title>Sterile Ophthalmic Eye Drops Voluntary Recall</title>"
                "<link>https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts/sterile-ophthalmic-eye-drops</link>"
                "<pubDate>Wed, 30 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Contamination risk in ophthalmic drops.</description>"
                "</item>"
                "</channel></rss>"
            )
        raise AssertionError(f"unexpected FDA URL: {url}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    state_file = tmp_path / "state.json"

    r1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=state_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert not r1["errors"]
    src = r1["receipt"]["sources"]["fda_medwatch"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["partitions_total"] == 4
    assert src["enumeration"]["partitions_succeeded"] == 4

    by_url = {row["url"]: row for row in r1["signals"]}
    # Non-ophthalmic WATCHMAN FLX and LED face masks MUST be excluded.
    assert not any("WATCHMAN" in row["title"] for row in r1["signals"])
    assert not any("CryoGlow" in row["title"] for row in r1["signals"])

    # All 4 distinct ophthalmic signals are retained with distinct alert_kind, and RSS duplicate preserves table status.
    assert len(by_url) == 4
    iol_row = by_url[
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector"
    ]
    assert iol_row["alert_kind"] == "device_recall_or_early_alert"
    assert iol_row["status"] == "Early Alert - FDA Collecting Information"
    assert iol_row["lifecycle_stage"] == "early_alert"
    assert iol_row["product_area"] == "Ophthalmic Devices"

    comm_row = by_url[
        "https://www.fda.gov/medical-devices/safety-communications/corneal-crosslinking-warning"
    ]
    assert comm_row["alert_kind"] == "device_safety_communication"

    drug_row = by_url[
        "https://www.fda.gov/drugs/drug-safety-communications/"
        "fda-requires-safety-labeling-changes-glucagon-peptide-1-receptor-agonists-glp-1-ras-due-potential"
    ]
    assert drug_row["alert_kind"] == "drug_safety_communication"
    assert drug_row["published_at"] == "2026-11-09"

    rss_row = by_url[
        "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts/sterile-ophthalmic-eye-drops"
    ]
    assert rss_row["alert_kind"] == "medwatch_rss"

    # Lifecycle transition (Early Alert -> Recall Confirmed) MUST keep candidate_id and report 'changed'.
    iol_status["value"] = "Recall Confirmed"
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert [row["url"] for row in r2["new_or_changed_signals"]] == [iol_row["url"]]
    changed = r2["new_or_changed_signals"][0]
    assert changed["candidate_id"] == iol_row["candidate_id"]
    assert changed["change_status"] == "changed"
    assert changed["status"] == "Recall Confirmed"
    assert changed["lifecycle_stage"] == "recall_confirmed"

    # Cutoff older than an active table's oldest row MUST honestly report coverage_gap (archive boundary).
    r3 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2023, 1, 1),
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    src3 = r3["receipt"]["sources"]["fda_medwatch"]
    assert src3["status"] == "coverage_gap"
    assert src3["enumeration"]["coverage_complete"] is False
    assert "oldest" in (src3["coverage_gap"] or "").lower()


def test_fda_fetch_bytes_uses_urllib_with_honest_collector_ua_and_accept_header(monkeypatch):
    seen_req: dict[str, object] = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"<rss/>"

    def fake_urlopen(req, timeout=20.0):
        seen_req["url"] = req.full_url
        seen_req["headers"] = {k.lower(): v for k, v in req.header_items()}
        seen_req["timeout"] = timeout
        return _FakeResp()

    def forbid_curl(*args, **kwargs):
        raise AssertionError("www.fda.gov GET should use stdlib urllib, not macOS curl")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(signals.subprocess, "run", forbid_curl)

    raw = signals.fetch_bytes(signals.FDA_MEDWATCH_RSS_URL, timeout=15.0)
    assert raw == b"<rss/>"
    headers = seen_req["headers"]
    assert isinstance(headers, dict)
    assert headers["user-agent"] == signals.COLLECTOR_AGENT
    assert "mozilla" not in headers["user-agent"].lower()
    assert headers["accept"] == "*/*"


def _mfds_xml(total_count: int, items: list[dict[str, str]]) -> str:
    body = "".join(
        "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in row.items()) + "</item>"
        for row in items
    )
    return f"<response><resultCode>00</resultCode><totalCount>{total_count}</totalCount><items>{body}</items></response>"


def test_mfds_device_recall_uses_item_list_reverse_tail_and_ophthalmic_partitions(
    monkeypatch, tmp_path
):
    spec = signals.SOURCE_REGISTRY["mfds_device_recall_api"]
    assert "MdlpRtrvlSleStpgeInfoService04/getItemNameList04" in spec.url
    assert "15059114" not in spec.url

    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    hoya_state = {"report": "종료보고", "state": "보고완료"}
    requested_pages: list[tuple[str, str, str]] = []

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        page = qs.get("pageNo", "1")
        rows = qs.get("numOfRows", "100")
        item_name = qs.get("item_name", "")
        requested_pages.append((item_name, page, rows))

        if item_name:
            if item_name == "인공수정체":
                return _mfds_xml(
                    1,
                    [
                        {
                            "DEPT_RECEIPT_NO": "202600242485",
                            "RECALL_ITEM_SEQ": "1",
                            "ITEM_NAME": "다초점인공수정체",
                            "MEA_CLASS_NO": "B04140.02",
                            "MEA_CLASS_NAME": "다초점 인공 수정체",
                            "GRADE": "4",
                            "RECALL_REPORT_NAME": hoya_state["report"],
                            "REPORT_STATE_NAME": hoya_state["state"],
                            "REPORT_SUBMIT_DATE": "20261224121400",
                            "REPORT_KIND_NAME": "영업자회수보고",
                        }
                    ],
                )
            if item_name == "콘택트렌즈":
                # Older 2024 filing updated in-place in Dec 2026 (sits far before tail pages).
                return _mfds_xml(
                    1,
                    [
                        {
                            "DEPT_RECEIPT_NO": "202400012345",
                            "RECALL_ITEM_SEQ": "1",
                            "ITEM_NAME": "매일착용소프트콘택트렌즈",
                            "MEA_CLASS_NO": "A78010.02",
                            "RECALL_REPORT_NAME": "종료보고",
                            "REPORT_STATE_NAME": "승인",
                            "REPORT_SUBMIT_DATE": "20261228100000",
                            "REPORT_KIND_NAME": "영업자회수보고",
                        }
                    ],
                )
            return _mfds_xml(0, [])

        # Unfiltered ascending list: 7171 total -> 72 pages.
        if rows == "1" and page == "1":
            return _mfds_xml(
                7171,
                [
                    {
                        "DEPT_RECEIPT_NO": "201000000001",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "구형기기",
                        "REPORT_SUBMIT_DATE": "20100105090000",
                    }
                ],
            )
        if page == "72":
            return _mfds_xml(
                7171,
                [
                    {
                        "DEPT_RECEIPT_NO": "202600242485",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "다초점인공수정체",
                        "MEA_CLASS_NO": "B04140.02",
                        "RECALL_REPORT_NAME": hoya_state["report"],
                        "REPORT_STATE_NAME": hoya_state["state"],
                        "REPORT_SUBMIT_DATE": "20261224121400",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600260001",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일회용수술팩",
                        "EE_CONT": "백내장 수술용 멸균 팩",
                        "RECALL_REPORT_NAME": "계획보고",
                        "REPORT_STATE_NAME": "승인",
                        "REPORT_SUBMIT_DATE": "20261227093000",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600270293",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "개인용온열기",
                        "RECALL_REPORT_NAME": "계획보고",
                        "REPORT_STATE_NAME": "보고완료",
                        "REPORT_SUBMIT_DATE": "20261231100439",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600263592",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반면역검사시약",
                        "EE_CONT": "혈청 검사시 정성 분석용 시약",
                        "RECALL_REPORT_NAME": "계획보고",
                        "REPORT_STATE_NAME": "승인",
                        "REPORT_SUBMIT_DATE": "20261223100000",
                    },
                ],
            )
        if page == "71":
            return _mfds_xml(
                7171,
                [
                    {
                        "DEPT_RECEIPT_NO": "202600102929",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기A",
                        "REPORT_SUBMIT_DATE": "20260612100000",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600150000",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기B",
                        "REPORT_SUBMIT_DATE": "20261015100000",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600200000",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기C",
                        "REPORT_SUBMIT_DATE": "20261110100000",
                    },
                ],
            )
        raise AssertionError(f"should not walk deep middle pages: page={page}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    state_file = tmp_path / "state.json"

    r1 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        since=date(2026, 12, 18),
        state_path=state_file,
        max_pages=5,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert not r1["errors"]
    src = r1["receipt"]["sources"]["mfds_device_recall_api"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True

    by_receipt = {row["dept_receipt_no"]: row for row in r1["signals"]}
    assert set(by_receipt.keys()) == {"202600242485", "202600260001", "202400012345"}

    hoya = by_receipt["202600242485"]
    assert hoya["title"] == "다초점인공수정체"
    assert hoya["published_at"] == "2026-12-24"
    assert hoya["status"] == "종료보고 / 보고완료"
    assert hoya["url"] == "https://emedi.mfds.go.kr/recall/view/MNU20278?deptReceiptNo=202600242485"
    assert hoya["candidate_id"] == "mfds_device_recall_api:202600242485:1"

    # Unfiltered tail scan MUST start from last page (72) backwards, never forward pages 2..5.
    unfiltered_pages = [p for term, p, rows in requested_pages if not term and rows == "100"]
    assert unfiltered_pages == ["72", "71"]

    # Lifecycle update on existing receipt keeps same candidate_id and surfaces as 'changed'.
    hoya_state["state"] = "승인"
    r2 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        since=date(2026, 12, 18),
        state_path=state_file,
        max_pages=5,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert [row["dept_receipt_no"] for row in r2["new_or_changed_signals"]] == ["202600242485"]
    changed = r2["new_or_changed_signals"][0]
    assert changed["candidate_id"] == hoya["candidate_id"]
    assert changed["change_status"] == "changed"
    assert changed["status"] == "종료보고 / 승인"


def test_mfds_device_recall_never_silently_marks_complete_when_tail_hits_max_pages(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    state_file = tmp_path / "state.json"
    seed_ts = "2026-12-29T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "mfds_device_recall_api": {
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

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        if qs.get("item_name"):
            return _mfds_xml(0, [])
        if qs.get("numOfRows") == "1":
            return _mfds_xml(500, [{"DEPT_RECEIPT_NO": "201000000001", "ITEM_NAME": "구형", "REPORT_SUBMIT_DATE": "20100101000000"}])
        # Every tail page still has all dates >= since (2026-12-20) so max_pages=2 cannot cross cutoff!
        return _mfds_xml(
            500,
            [
                {
                    "DEPT_RECEIPT_NO": f"2026002{qs.get('pageNo')}0000",
                    "RECALL_ITEM_SEQ": "1",
                    "ITEM_NAME": "일반기기",
                    "REPORT_SUBMIT_DATE": "20261229120000",
                }
            ],
        )

    monkeypatch.setattr(signals, "_http_get", fake_get)

    report = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        since=date(2026, 12, 20),
        state_path=state_file,
        max_pages=2,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    src = report["receipt"]["sources"]["mfds_device_recall_api"]
    assert src["status"] == "coverage_gap"
    assert src["enumeration"]["coverage_complete"] is False
    assert "max_pages=2" in (src["coverage_gap"] or "")
    assert src["last_success_at"] == seed_ts
    assert report["receipt"]["required_complete"] is False
    assert report["receipt"]["is_clean_no_op"] is False


def test_neca_nhta_migrated_url_and_truthful_waf_block_gap(monkeypatch, tmp_path):
    spec = signals.SOURCE_REGISTRY["neca_nhta"]
    assert "hta.neca.re.kr" in spec.url
    assert "nhta.neca.re.kr" not in spec.url
    assert spec.required is False
    assert spec.private_fulltext_only is True

    state_file = tmp_path / "state.json"
    seed_ts = "2026-12-20T00:00:00Z"
    state_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "neca_nhta": {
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

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        assert "hta.neca.re.kr" in url
        raise signals._HttpFailure(22, 400, "")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    report = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    rec = report["receipt"]
    src = rec["sources"]["neca_nhta"]
    assert src["status"] == "failed"
    assert src["enumeration"]["coverage_complete"] is False
    assert src["last_success_at"] == seed_ts
    assert rec["optional_failures"] == ["neca_nhta"]
    assert rec["required_complete"] is True
    assert rec["all_complete"] is False
    assert rec["is_clean_no_op"] is False
    assert rec["outcome"] == "no_change_with_optional_gaps"
