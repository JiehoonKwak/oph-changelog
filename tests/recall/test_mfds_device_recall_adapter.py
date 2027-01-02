"""Regression tests for the MFDS device recall full-scan OpenAPI adapter."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from urllib.parse import parse_qsl, urlsplit

from oph_changelog import signals


def _mfds_xml(total_count: int, items: list[dict[str, str]]) -> str:
    body = "".join(
        "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in row.items()) + "</item>"
        for row in items
    )
    return f"<response><resultCode>00</resultCode><totalCount>{total_count}</totalCount><items>{body}</items></response>"


def test_keyword_matching_preserves_optic_nerve_and_strabismus_while_blocking_reagent_noise():
    assert "시신경" in signals._matches("안저 검사 시신경 병변 평가", signals.OPHTHO_KO_KEYWORDS)
    assert "시력교정" in signals._matches("수술 전 검사 시력교정 안내", signals.OPHTHO_KO_KEYWORDS)
    assert "사시" in signals._matches("소아 사시수술 분쟁", signals.OPHTHO_KO_KEYWORDS)
    assert "콘택트렌즈" in signals._matches("매일착용소프트콘택트렌즈", signals.OPHTHO_KO_KEYWORDS)
    assert "수정체" in signals._matches("다초점 인공 수정체", signals.OPHTHO_KO_KEYWORDS)
    assert not signals._matches(
        "일반면역검사시약 혈청 검사시 정성 분석", signals.OPHTHO_KO_KEYWORDS
    )
    assert not signals._matches(
        "내시경 검사시에 조직 채취용 일회용 생검 기구", signals.OPHTHO_KO_KEYWORDS
    )
    assert not signals._matches("자동 혈액 검사시스템", signals.OPHTHO_KO_KEYWORDS)


def test_mfds_full_scan_catches_older_receipt_update_and_preserves_non_terminated_hoya_status(
    monkeypatch, tmp_path
):
    spec = signals.SOURCE_REGISTRY["mfds_device_recall_api"]
    assert "MdlpRtrvlSleStpgeInfoService04/getItemNameList04" in spec.url
    assert "15059114" not in spec.url
    assert "getSerialNumList04" in spec.notes
    assert "emedi.mfds.go.kr" in spec.notes
    assert signals.MFDS_DEVICE_RECALL_PAGE_SIZE == 500

    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_PAGE_SIZE", 2)
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 10)
    hoya_state = {"code": "2", "name": "보고완료"}
    pack_state = {"ee_cont": "백내장 수술용 멸균 팩", "code": "2"}
    requested: list[tuple[str, str, str]] = []

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        page = qs.get("pageNo", "1")
        rows = qs.get("numOfRows", "")
        item_name = qs.get("item_name", "")
        requested.append((item_name, page, rows))
        assert not item_name, "single-path full scan should not rely on item_name partition heuristics"

        if page == "1":
            return _mfds_xml(
                6,
                [
                    {
                        "DEPT_RECEIPT_NO": "202100087188",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일회용수술팩",
                        "EE_CONT": pack_state["ee_cont"],
                        "RECALL_REPORT_CODE": "20",
                        "RECALL_REPORT_NAME": "종료보고",
                        "REPORT_STATE_CODE": pack_state["code"],
                        "REPORT_STATE_NAME": "보고완료",
                        "REPORT_SUBMIT_DATE": "20261229100000",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202200010001",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기A",
                        "REPORT_SUBMIT_DATE": "20220315090000",
                    },
                ],
            )
        if page == "2":
            return _mfds_xml(
                6,
                [
                    {
                        "DEPT_RECEIPT_NO": "202400050001",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기B",
                        "REPORT_SUBMIT_DATE": "20240501100000",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202400060002",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반진단기기C",
                        "REPORT_SUBMIT_DATE": "20240601100000",
                    },
                ],
            )
        if page == "3":
            return _mfds_xml(
                6,
                [
                    {
                        "DEPT_RECEIPT_NO": "202600242485",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "다초점인공수정체",
                        "MEA_CLASS_NO": "B04140.02",
                        "MEA_CLASS_NAME": "다초점 인공 수정체",
                        "GRADE": "4",
                        "RECALL_REPORT_CODE": "20",
                        "RECALL_REPORT_NAME": "종료보고",
                        "REPORT_STATE_CODE": hoya_state["code"],
                        "REPORT_STATE_NAME": hoya_state["name"],
                        "REPORT_SUBMIT_DATE": "20261224121400",
                        "REPORT_KIND_NAME": "영업자회수보고",
                    },
                    {
                        "DEPT_RECEIPT_NO": "202600263592",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일반면역검사시약",
                        "EE_CONT": "혈청 검사시 정성 분석용 시약",
                        "RECALL_REPORT_CODE": "10",
                        "RECALL_REPORT_NAME": "계획보고",
                        "REPORT_STATE_CODE": "3",
                        "REPORT_STATE_NAME": "승인",
                        "REPORT_SUBMIT_DATE": "20261223100000",
                    },
                ],
            )
        raise AssertionError(f"unexpected page={page}")

    monkeypatch.setattr(signals, "_http_get", fake_get)
    state_file = tmp_path / "state.json"

    r1 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        since=date(2026, 12, 18),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert not r1["errors"]
    src = r1["receipt"]["sources"]["mfds_device_recall_api"]
    assert src["status"] == "ok"
    assert src["enumeration"]["coverage_complete"] is True
    assert src["enumeration"]["pages_fetched"] == 3
    assert src["enumeration"]["rows_scanned"] == 6
    assert [p for _, p, _ in requested] == ["1", "2", "3"]
    assert all(rows == "2" for _, _, rows in requested)

    by_receipt = {row["dept_receipt_no"]: row for row in r1["signals"]}
    assert set(by_receipt.keys()) == {"202100087188", "202600242485"}

    hoya = by_receipt["202600242485"]
    assert hoya["title"] == "다초점인공수정체"
    assert hoya["published_at"] == "2026-12-24"
    assert hoya["url"] == "https://emedi.mfds.go.kr/recall/view/MNU20278?deptReceiptNo=202600242485"
    assert hoya["candidate_id"] == "mfds_device_recall_api:202600242485:1"
    assert hoya["api_closure_approved"] is False
    assert "미승인" in hoya["status"]

    # Later MFDS code-only approval (REPORT_STATE_CODE 2 -> 3) OUTSIDE overlap_days MUST keep
    # candidate_id and surface as 'changed', AND a tracked generic-named recall losing '백내장'
    # while changing state MUST still surface rather than disappearing.
    hoya_state["code"] = "3"
    pack_state["ee_cont"] = "일반 멸균 팩"
    pack_state["code"] = "3"
    r2 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["sources"]["mfds_device_recall_api"]["window"]["since"] == "2026-12-30"
    changed_by_rec = {row["dept_receipt_no"]: row for row in r2["new_or_changed_signals"]}
    assert set(changed_by_rec.keys()) == {"202600242485", "202100087188"}
    changed = changed_by_rec["202600242485"]
    assert changed["candidate_id"] == hoya["candidate_id"]
    assert changed["change_status"] == "changed"
    assert changed["api_closure_approved"] is True
    assert "미승인" not in changed["status"]
    assert changed_by_rec["202100087188"]["api_closure_approved"] is True


def test_mfds_baselines_older_ophthalmic_receipts_on_first_run_and_surfaces_in_place_approval(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_PAGE_SIZE", 10)
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 10)
    hoya_code = {"value": "2", "name": "보고완료"}
    include_late_item = {"flag": False}
    corrected_fundus = {"flag": False}

    def mfds_pages(url, *, timeout=20.0, encoding="utf-8"):
        items = [
            {
                "DEPT_RECEIPT_NO": "202600242485",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "다초점인공수정체",
                "RECALL_REPORT_CODE": "20",
                "RECALL_REPORT_NAME": "종료보고",
                "REPORT_STATE_CODE": hoya_code["value"],
                "REPORT_STATE_NAME": hoya_code["name"],
                "REPORT_SUBMIT_DATE": "20261224121400",
            },
            # Live ophthalmic device classes (fundus camera, lacrimal tube, punctal plug, contact lens,
            # space-separated 인공 수정체) MUST be enrolled, while endoscopic '검사시에' MUST be excluded.
            {
                "DEPT_RECEIPT_NO": "202000069150",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "누액·누도 실리콘 튜브",
                "MEA_CLASS_NAME": "누액·누도 실리콘 튜브",
                "REPORT_SUBMIT_DATE": "20261217100000",
            },
            {
                "DEPT_RECEIPT_NO": "202000069150",
                "RECALL_ITEM_SEQ": "2",
                "ITEM_NAME": "누점 플러그",
                "MEA_CLASS_NAME": "누점 플러그",
                "REPORT_SUBMIT_DATE": "20261217100000",
            },
            {
                "DEPT_RECEIPT_NO": "202200178943",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "안저 카메라" if corrected_fundus["flag"] else "의료용 영상장치",
                "MEA_CLASS_NAME": "안저 카메라" if corrected_fundus["flag"] else "의료용 영상장치",
                "REPORT_SUBMIT_DATE": "20220901100000",
            },
            {
                "DEPT_RECEIPT_NO": "202500099001",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "매일착용소프트콘택트렌즈",
                "MEA_CLASS_NAME": "매일착용소프트콘택트렌즈",
                "REPORT_SUBMIT_DATE": "20251201100000",
            },
            {
                "DEPT_RECEIPT_NO": "202500099002",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "인공 수정체",
                "MEA_CLASS_NAME": "단초점 인공 수정체",
                "REPORT_SUBMIT_DATE": "20251202100000",
            },
            {
                "DEPT_RECEIPT_NO": "202500010537",
                "RECALL_ITEM_SEQ": "1",
                "ITEM_NAME": "일회용내시경생검용기구",
                "MEA_CLASS_NAME": "일회용 내시경 생검용 기구",
                "EE_CONT": "내시경 검사시에 조직 채취를 위해 사용하는 기구",
                "REPORT_SUBMIT_DATE": "20261224100000",
            },
        ]
        if include_late_item["flag"]:
            # Additional ophthalmic item appended to an existing receipt retaining an older submission date.
            items.append(
                {
                    "DEPT_RECEIPT_NO": "202600242485",
                    "RECALL_ITEM_SEQ": "2",
                    "ITEM_NAME": "단초점 인공 수정체",
                    "MEA_CLASS_NAME": "인공 수정체",
                    "REPORT_SUBMIT_DATE": "20261224121400",
                }
            )
        return _mfds_xml(len(items), items)

    monkeypatch.setattr(signals, "_http_get", mfds_pages)
    mfds_state = tmp_path / "mfds_baseline_state.json"

    m1 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=mfds_state,
        overlap_days=2,
        now=datetime(2027, 1, 10, 0, 0, tzinfo=UTC),
    )
    assert m1["receipt"]["outcome"] == "no_change"
    assert m1["new_or_changed_signals"] == []
    saved = json.loads(mfds_state.read_text(encoding="utf-8"))
    seen_keys = set(saved["sources"]["mfds_device_recall_api"]["seen"].keys())
    assert {
        "mfds_device_recall_api:202600242485:1",
        "mfds_device_recall_api:202000069150:1",
        "mfds_device_recall_api:202000069150:2",
        "mfds_device_recall_api:202500099001:1",
        "mfds_device_recall_api:202500099002:1",
    }.issubset(seen_keys)
    # Endoscopic '내시경 검사시에' device MUST NOT be enrolled.
    assert "mfds_device_recall_api:202500010537:1" not in seen_keys

    # Subsequent scan: (1) in-place approval on baselined HOYA, (2) late-added item under existing
    # receipt with old date, (3) corrected older receipt newly matching '안저 카메라' MUST all surface!
    hoya_code["value"] = "3"
    hoya_code["name"] = "승인"
    include_late_item["flag"] = True
    corrected_fundus["flag"] = True
    m2 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=mfds_state,
        overlap_days=2,
        now=datetime(2027, 1, 11, 0, 0, tzinfo=UTC),
    )
    by_cid = {row["candidate_id"]: row for row in m2["new_or_changed_signals"]}
    assert set(by_cid.keys()) == {
        "mfds_device_recall_api:202600242485:1",
        "mfds_device_recall_api:202600242485:2",
        "mfds_device_recall_api:202200178943:1",
    }
    assert by_cid["mfds_device_recall_api:202600242485:1"]["change_status"] == "changed"
    assert by_cid["mfds_device_recall_api:202600242485:1"]["api_closure_approved"] is True
    assert by_cid["mfds_device_recall_api:202600242485:2"]["change_status"] == "new"
    assert by_cid["mfds_device_recall_api:202200178943:1"]["change_status"] == "new"

    m3 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=mfds_state,
        overlap_days=2,
        now=datetime(2027, 1, 12, 0, 0, tzinfo=UTC),
    )
    assert m3["receipt"]["outcome"] == "no_change"
    assert m3["new_or_changed_signals"] == []

    # Upgrading from a legacy RSS/company-name checkpoint (last_success_at set, cursor=None,
    # legacy seen keys) MUST perform initial full-scan enrollment silently without flooding
    # historical 2015 fundus-camera receipts as 'new', then persist full_scan_enrolled=True.
    legacy_state = tmp_path / "mfds_legacy_upgrade_state.json"
    legacy_state.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "mfds_device_recall_api": {
                        "last_success_at": "2027-01-01T00:00:00Z",
                        "last_attempt_at": "2027-01-01T00:00:00Z",
                        "last_status": "ok",
                        "cursor": None,
                        "seen": {
                            "mfds_device_recall_api:https://www.mfds.go.kr/legacy:2026-12-20:인공수정체": "legacyfp00000000"
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    m_upg = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=legacy_state,
        overlap_days=2,
        now=datetime(2027, 1, 10, 0, 0, tzinfo=UTC),
    )
    assert m_upg["receipt"]["outcome"] == "no_change"
    assert m_upg["new_or_changed_signals"] == []
    saved_upg = json.loads(legacy_state.read_text(encoding="utf-8"))
    upg_entry = saved_upg["sources"]["mfds_device_recall_api"]
    assert upg_entry["cursor"] == {"full_scan_enrolled": True}
    assert "mfds_device_recall_api:202200178943:1" in upg_entry["seen"]


def test_mfds_full_scan_fails_closed_on_empty_total_page_cap_or_inconsistent_pagination(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_PAGE_SIZE", 2)
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 2)
    seed_ts = "2026-12-29T00:00:00Z"

    def _run_case(label: str, responder):
        state_file = tmp_path / f"mfds_{label}.json"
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
        monkeypatch.setattr(signals, "_http_get", responder)
        report = signals.fetch_signals(
            only={"mfds_device_recall_api"},
            since=date(2026, 12, 18),
            state_path=state_file,
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        src = report["receipt"]["sources"]["mfds_device_recall_api"]
        assert src["status"] == "coverage_gap", label
        assert src["enumeration"]["coverage_complete"] is False, label
        assert src["last_success_at"] == seed_ts, label
        assert report["receipt"]["required_complete"] is False, label
        assert report["receipt"]["is_clean_no_op"] is False, label
        return src

    # Case 1: totalCount=0 with empty items
    _run_case("empty_total", lambda url, **kw: _mfds_xml(0, []))

    # Case 2: totalCount=10 requires 5 pages > MFDS_DEVICE_RECALL_MAX_PAGES=2
    _run_case(
        "exceeds_max_pages",
        lambda url, **kw: _mfds_xml(
            10,
            [
                {"DEPT_RECEIPT_NO": f"2026000{dict(parse_qsl(urlsplit(url).query))['pageNo']}1", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반A", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"DEPT_RECEIPT_NO": f"2026000{dict(parse_qsl(urlsplit(url).query))['pageNo']}2", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반B", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        ),
    )

    # Case 3: totalCount=4 claims 2 pages, but page 2 returns empty items
    def short_page2(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        if page == "1":
            return _mfds_xml(
                4,
                [
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반A", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반B", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        return _mfds_xml(4, [])

    _run_case("short_page2", short_page2)

    # Case 4: page 2 repeats page 1 keys (distinct_keys < totalCount)
    _run_case(
        "duplicate_pages",
        lambda url, **kw: _mfds_xml(
            4,
            [
                {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반A", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반B", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        ),
    )

    # Case 5: page 2 returns totalCount=0 mid-scan
    def zero_total_page2(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        if page == "1":
            return _mfds_xml(
                4,
                [
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반A", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반B", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        return _mfds_xml(
            0,
            [
                {"DEPT_RECEIPT_NO": "20260003", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반C", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"DEPT_RECEIPT_NO": "20260004", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "일반D", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        )

    s_zero = _run_case("zero_total_page2", zero_total_page2)
    assert "drifted" in (s_zero["coverage_gap"] or "").lower()

    # Case 6: compensating page-length mismatches (3 + 1 == 4)
    def compensating_page_lengths(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        if page == "1":
            return _mfds_xml(
                4,
                [
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "A", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "B", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260003", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "C", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        return _mfds_xml(
            4,
            [
                {"DEPT_RECEIPT_NO": "20260004", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "D", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        )

    s_len = _run_case("compensating_page_lengths", compensating_page_lengths)
    assert "expected 2" in (s_len["coverage_gap"] or "").lower()

    # Case 7: mid-scan totalCount drift 6 -> 5 -> 6
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 4)

    def drifted_totals(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        if page == "1":
            return _mfds_xml(
                6,
                [
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "A", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "B", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        if page == "2":
            return _mfds_xml(
                5,
                [
                    {"DEPT_RECEIPT_NO": "20260004", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "D", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260005", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "E", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        return _mfds_xml(
            6,
            [
                {"DEPT_RECEIPT_NO": "20260006", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "F", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"DEPT_RECEIPT_NO": "20260007", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "G", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        )

    _run_case("drifted_totals_6_5_6", drifted_totals)

    # Case 8: missing RECALL_ITEM_SEQ MUST fail closed
    s_seq = _run_case(
        "missing_recall_item_seq",
        lambda url, **kw: _mfds_xml(
            1,
            [{"DEPT_RECEIPT_NO": "20260001", "ITEM_NAME": "인공수정체", "REPORT_SUBMIT_DATE": "20261220000000"}],
        ),
    )
    assert "recall_item_seq" in (s_seq["coverage_gap"] or "").lower()

    # Case 9: single-page broken schema missing DEPT_RECEIPT_NO / RECALL_ITEM_SEQ
    _run_case(
        "single_page_broken_schema",
        lambda url, **kw: _mfds_xml(
            1,
            [{"RTRVL_RESN_CN": "알 수 없는 응답", "REPORT_SUBMIT_DATE": "20261220000000"}],
        ),
    )
