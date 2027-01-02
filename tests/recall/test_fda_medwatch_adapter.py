"""Focused regression tests for the simplified FDA safety-table adapter."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
import urllib.response
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from oph_changelog import signals


def _device_recalls_html(rows: list[tuple[str, str, str, str, str | None]]) -> str:
    body = []
    for dt_s, href, title, area, entity_uuid in rows:
        uuid_attr = f' data-entity-uuid="{entity_uuid}"' if entity_uuid else ""
        # Optional status passed via "area||status" or default "Recall Confirmed"
        if "||" in area:
            prod_area, status = area.split("||", 1)
        else:
            prod_area, status = area, "Recall Confirmed"
        body.append(
            f'<tr><td>{dt_s}</td><td><a{uuid_attr} href="{href}">{title}</a></td>'
            f"<td>{prod_area}</td><td>{status}</td></tr>"
        )
    return (
        "<table><thead><tr><th>Date</th><th>Issue</th><th>Product Area</th>"
        f"<th>Status</th></tr></thead><tbody>{''.join(body)}</tbody></table>"
    )


def _device_safety_html(rows: list[tuple[str, str, str, str, str | None]]) -> str:
    body = []
    for dt_s, href, title, area, entity_uuid in rows:
        uuid_attr = f' data-entity-uuid="{entity_uuid}"' if entity_uuid else ""
        body.append(
            f'<tr><td>{dt_s}</td><td><a{uuid_attr} href="{href}">{title}</a>'
            ' [<a href="/medical-devices/safety-communications/es-copy">Español</a>]</td>'
            f"<td>{area}</td></tr>"
        )
    return (
        "<table><thead><tr><th>Date</th><th>Issue</th><th>Product Area</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _drug_safety_html(rows: list[tuple[str, str, str, str | None]]) -> str:
    body = []
    for dt_s, href, title, entity_uuid in rows:
        uuid_attr = f' data-entity-uuid="{entity_uuid}"' if entity_uuid else ""
        body.append(
            f'<tr><td>{dt_s}</td><td><a{uuid_attr} href="{href}">{title}</a></td></tr>'
        )
    return (
        "<table><thead><tr><th>Date</th><th>Title</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _default_pages() -> dict[str, str]:
    return {
        signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL: _device_recalls_html(
            [
                (
                    "12/29/2026",
                    "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-watchman-flx",
                    "Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device",
                    "Left Atrial Appendage Closure Device||Early Alert - FDA Collecting Information",
                    "11111111-1111-1111-1111-111111111111",
                ),
                (
                    "01/02/2026",
                    "/medical-devices/medical-device-recalls-and-early-alerts/alcon-custom-pak",
                    "Custom Surgical Pack Recall: Alcon Removes Custom Pak Ophthalmic Procedure Packs",
                    "Custom Surgical Pack||Recall Confirmed",
                    "e79d13ff-ad7e-4645-8c9b-28ca1d58d56a",
                ),
                (
                    "12/18/2024",
                    "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                    "Infusion Pump Recall: Generic Pump",
                    "Infusion Pumps||Recall Confirmed",
                    "22222222-2222-2222-2222-222222222222",
                ),
            ]
        ),
        signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL: _device_safety_html(
            [
                (
                    "12/22/2026",
                    "/medical-devices/safety-communications/shark-cryoglow",
                    "Evaluation of Safety Concerns with Shark CryoGlow LED Face Masks",
                    "Light Based Face Masks",
                    "33333333-3333-3333-3333-333333333333",
                ),
                (
                    "10/25/2024",
                    "/medical-devices/safety-communications/biozorb-marker",
                    "Update: Do Not Use BioZorb Marker Devices",
                    "Breast Tissue",
                    "44444444-4444-4444-4444-444444444444",
                ),
            ]
        ),
        signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL: _drug_safety_html(
            [
                (
                    "11-9-2026",
                    "/drugs/drug-safety-communications/glp-1-eye-condition",
                    "FDA Requires Safety Labeling Changes for GLP-1 RAs Due to Rare But Serious Eye Condition",
                    "271f2fd1-0225-4579-94e9-cb14f06d5caf",
                ),
                (
                    "9-1-21",
                    "/drugs/drug-safety-communications/jak-inhibitors",
                    "FDA requires warnings about increased risk of serious heart-related events",
                    "55555555-5555-5555-5555-555555555555",
                ),
            ]
        ),
    }


def _make_response(url: str, body: bytes, status: int = 200) -> urllib.response.addinfourl:
    resp = urllib.response.addinfourl(io.BytesIO(body), {}, url, code=status)
    resp.msg = "OK"
    return resp


def test_fda_medwatch_parses_three_tables_filters_noise_and_handles_two_digit_years(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pages = _default_pages()
    monkeypatch.setattr(signals, "_http_get", lambda url, timeout=20.0: pages[url])

    state_path = tmp_path / "state.json"
    res = signals.fetch_signals(
        since=date(2026, 1, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
    )

    assert res["errors"] == {}
    src = res["receipt"]["sources"]["fda_medwatch"]
    assert src["status"] == "ok"
    assert src["enumeration"]["pages_fetched"] == 3
    assert src["enumeration"]["rows_scanned"] == 7
    assert src["enumeration"]["oldest_seen_date"] == "2021-09-01"
    assert src["enumeration"]["newest_seen_date"] == "2026-12-29"
    assert src["enumeration"]["cursor_after"] == {"full_scan_enrolled": True}

    by_uuid = {s["fda_entity_uuid"]: s for s in res["signals"]}
    assert set(by_uuid) == {
        "e79d13ff-ad7e-4645-8c9b-28ca1d58d56a",
        "271f2fd1-0225-4579-94e9-cb14f06d5caf",
    }
    assert by_uuid["e79d13ff-ad7e-4645-8c9b-28ca1d58d56a"]["status"] == "Recall Confirmed"
    assert by_uuid["e79d13ff-ad7e-4645-8c9b-28ca1d58d56a"]["license_class"] == "cc0"
    assert by_uuid["e79d13ff-ad7e-4645-8c9b-28ca1d58d56a"]["private_fulltext_only"] is False

    # Second run with identical HTML produces clean no_change.
    res2 = signals.fetch_signals(
        since=date(2026, 1, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 2, 0, tzinfo=UTC),
    )
    assert res2["receipt"]["outcome"] == "no_change"
    assert res2["receipt"]["is_clean_no_op"] is True
    assert res2["new_or_changed_count"] == 0


def test_fda_medwatch_split_anchor_title_joins_same_url_and_excludes_translations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = _default_pages()
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = (
        "<table><thead><tr><th>Date</th><th>Issue</th><th>Product Area</th>"
        "<th>Status</th></tr></thead><tbody>"
        '<tr><td>12/28/2026</td><td>'
        '<a data-entity-uuid="aaaa1111-1111-1111-1111-111111111111" '
        'href="/medical-devices/medical-device-recalls-and-early-alerts/split-lens-recall">'
        "Recall Alert: Alcon Removes</a><br/>"
        '<a data-entity-uuid="aaaa1111-1111-1111-1111-111111111111" '
        'href="/medical-devices/medical-device-recalls-and-early-alerts/split-lens-recall">'
        "Intraocular Lens Injector</a> "
        '[<a href="/medical-devices/medical-device-recalls-and-early-alerts/es-split">Español</a>]'
        "</td><td>Surgical Device</td><td>Early Alert - FDA Collecting Information</td></tr>"
        '<tr><td>12/18/2024</td><td>'
        '<a data-entity-uuid="22222222-2222-2222-2222-222222222222" '
        'href="/medical-devices/medical-device-recalls-and-early-alerts/older-pump">'
        "Generic Pump</a></td><td>Infusion Pumps</td><td>Recall Confirmed</td></tr>"
        "</tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, timeout=20.0: pages[url])

    res = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
    )
    assert len(res["signals"]) == 1
    assert res["signals"][0]["title"] == "Recall Alert: Alcon Removes Intraocular Lens Injector"
    assert "Español" not in res["signals"][0]["title"]


def test_fda_medwatch_enrollment_legacy_upgrade_lifecycle_transition_and_duplicate_uuid(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    # Seed a legacy RSS checkpoint without full_scan_enrolled cursor.
    state_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fda_medwatch": {
                        "last_success_at": "2026-12-30T00:00:00Z",
                        "last_attempt_at": "2026-12-30T00:00:00Z",
                        "last_status": "ok",
                        "last_window_since": "2026-12-28",
                        "cursor": None,
                        "seen": {
                            "fda_medwatch:http://www.fda.gov/legacy-rss-item:Old Title": "deadbeef00000000"
                        },
                        "last_signals": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    iol_uuid = "99999999-9999-9999-9999-999999999999"
    pages = _default_pages()
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = _device_recalls_html(
        [
            (
                "11/20/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-toric-iol",
                "Early Alert: Toric Intraocular Lens Injector Issue",
                "Ophthalmic Devices||Early Alert - FDA Collecting Information",
                iol_uuid,
            ),
            (
                "12/18/2024",
                "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                "Generic Pump",
                "Infusion Pumps||Recall Confirmed",
                "22222222-2222-2222-2222-222222222222",
            ),
        ]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, timeout=20.0: pages[url])

    # Run 1 (upgrade from legacy RSS): silently baselines older 2026-11-20/11-09/01-02 items
    # instead of flooding backlog, and commits full_scan_enrolled=True.
    run1 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_path,
        overlap_days=2,
        now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
    )
    assert run1["receipt"]["outcome"] == "no_change"
    assert run1["new_or_changed_count"] == 0
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["sources"]["fda_medwatch"]["cursor"] == {"full_scan_enrolled": True}
    assert f"fda_medwatch:uuid:{iol_uuid}" in saved["sources"]["fda_medwatch"]["seen"]

    # Run 2: FDA keeps the older Early Alert row FIRST and the newer Recall Confirmed
    # row SECOND with the SAME UUID and renamed slug (both outside the overlap window),
    # AND adds a backdated ophthalmic alert. Both MUST surface without silent suppression.
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = _device_recalls_html(
        [
            (
                "11/20/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-toric-iol",
                "Early Alert: Toric Intraocular Lens Injector Issue",
                "Ophthalmic Devices||Early Alert - FDA Collecting Information",
                iol_uuid,
            ),
            (
                "12/05/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/recall-confirmed-toric-iol",
                "Intraocular Lens Recall: Toric Injector Confirmed",
                "Ophthalmic Devices||Recall Confirmed",
                iol_uuid,
            ),
            (
                "10/10/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/late-backdated-eye-drops-kit",
                "Recall: Sterile Eye Drops Administration Kit",
                "Ophthalmic Devices||Recall Confirmed",
                "88888888-8888-8888-8888-888888888888",
            ),
            (
                "12/18/2024",
                "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                "Generic Pump",
                "Infusion Pumps||Recall Confirmed",
                "22222222-2222-2222-2222-222222222222",
            ),
        ]
    )

    run2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_path,
        overlap_days=2,
        now=datetime(2027, 1, 3, 1, 0, tzinfo=UTC),
    )
    assert run2["receipt"]["outcome"] == "candidates_found"
    by_uuid = {s["fda_entity_uuid"]: s for s in run2["signals"]}
    assert by_uuid[iol_uuid]["change_status"] == "changed"
    assert by_uuid[iol_uuid]["status"] == "Recall Confirmed"
    assert by_uuid[iol_uuid]["published_at"] == "2026-12-05"
    assert by_uuid["88888888-8888-8888-8888-888888888888"]["change_status"] == "new"

    # Run 3: Reverse duplicate order (winning Recall Confirmed FIRST, older Early Alert SECOND)
    # stays clean no_change, proving neither first-wins nor last-wins is assumed.
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = _device_recalls_html(
        [
            (
                "12/05/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/recall-confirmed-toric-iol",
                "Intraocular Lens Recall: Toric Injector Confirmed",
                "Ophthalmic Devices||Recall Confirmed",
                iol_uuid,
            ),
            (
                "11/20/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-toric-iol",
                "Early Alert: Toric Intraocular Lens Injector Issue",
                "Ophthalmic Devices||Early Alert - FDA Collecting Information",
                iol_uuid,
            ),
            (
                "10/10/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/late-backdated-eye-drops-kit",
                "Recall: Sterile Eye Drops Administration Kit",
                "Ophthalmic Devices||Recall Confirmed",
                "88888888-8888-8888-8888-888888888888",
            ),
            (
                "12/18/2024",
                "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                "Generic Pump",
                "Infusion Pumps||Recall Confirmed",
                "22222222-2222-2222-2222-222222222222",
            ),
        ]
    )
    run3 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_path,
        overlap_days=2,
        now=datetime(2027, 1, 4, 1, 0, tzinfo=UTC),
    )
    assert run3["receipt"]["outcome"] == "no_change"
    assert run3["new_or_changed_count"] == 0

    # Run 4: URL-only slug rename on an enrolled UUID-backed alert (same date, title, status)
    # MUST surface as 'changed' with the same UUID-backed candidate_id.
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = _device_recalls_html(
        [
            (
                "12/05/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/toric-iol-final-slug",
                "Intraocular Lens Recall: Toric Injector Confirmed",
                "Ophthalmic Devices||Recall Confirmed",
                iol_uuid,
            ),
            (
                "10/10/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/late-backdated-eye-drops-kit",
                "Recall: Sterile Eye Drops Administration Kit",
                "Ophthalmic Devices||Recall Confirmed",
                "88888888-8888-8888-8888-888888888888",
            ),
            (
                "12/18/2024",
                "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                "Generic Pump",
                "Infusion Pumps||Recall Confirmed",
                "22222222-2222-2222-2222-222222222222",
            ),
        ]
    )
    run4 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_path,
        overlap_days=2,
        now=datetime(2027, 1, 5, 1, 0, tzinfo=UTC),
    )
    assert run4["receipt"]["outcome"] == "candidates_found"
    assert len(run4["signals"]) == 1
    assert run4["signals"][0]["candidate_id"] == f"fda_medwatch:uuid:{iol_uuid}"
    assert run4["signals"][0]["change_status"] == "changed"
    assert run4["signals"][0]["url"].endswith("/toric-iol-final-slug")


def test_fda_medwatch_same_date_duplicate_uuid_prefers_recall_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dup_uuid = "bbbb2222-2222-2222-2222-222222222222"
    pages = _default_pages()
    pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = _device_recalls_html(
        [
            (
                "12/20/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/same-day-iol",
                "Early Alert: Toric Intraocular Lens Injector",
                "Ophthalmic Devices||Early Alert - FDA Collecting Information",
                dup_uuid,
            ),
            (
                "12/20/2026",
                "/medical-devices/medical-device-recalls-and-early-alerts/same-day-iol",
                "Intraocular Lens Recall: Toric Injector",
                "Ophthalmic Devices||Recall Confirmed",
                dup_uuid,
            ),
            (
                "12/18/2024",
                "/medical-devices/medical-device-recalls-and-early-alerts/older-pump",
                "Generic Pump",
                "Infusion Pumps||Recall Confirmed",
                "22222222-2222-2222-2222-222222222222",
            ),
        ]
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, timeout=20.0: pages[url])

    res = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
    )
    assert len(res["signals"]) == 1
    assert res["signals"][0]["status"] == "Recall Confirmed"
    assert res["signals"][0]["title"] == "Intraocular Lens Recall: Toric Injector"


def test_fda_medwatch_fail_closed_on_malformed_empty_archive_gap_and_transport_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_path = tmp_path / "state.json"
    prior_ts = "2026-12-31T00:00:00Z"
    state_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {
                    "fda_medwatch": {
                        "last_success_at": prior_ts,
                        "last_attempt_at": prior_ts,
                        "last_status": "ok",
                        "last_window_since": "2026-12-29",
                        "cursor": {"full_scan_enrolled": True},
                        "seen": {},
                        "last_signals": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # 1. Empty table (with valid headers) -> coverage_gap, preserves last_success_at.
    pages = _default_pages()
    pages[signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL] = (
        "<table><thead><tr><th>Date</th><th>Issue</th><th>Product Area</th></tr></thead>"
        "<tbody></tbody></table>"
    )
    monkeypatch.setattr(signals, "_http_get", lambda url, timeout=20.0: pages[url])
    r_empty = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
    )
    assert r_empty["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert r_empty["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts

    # 2. Wrong FDA table schema (e.g. device safety table substituted for drug safety page)
    # -> coverage_gap, preserves last_success_at.
    pages = _default_pages()
    pages[signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL] = pages[
        signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL
    ]
    r_schema = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 1, 30, tzinfo=UTC),
    )
    assert r_schema["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert "expected table headers" in (
        r_schema["receipt"]["sources"]["fda_medwatch"]["coverage_gap"] or ""
    )
    assert r_schema["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts

    # 3a. Malformed row: invalid date ONLY -> coverage_gap, preserves last_success_at.
    pages = _default_pages()
    pages[signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL] = _drug_safety_html(
        [
            (
                "not-a-date",
                "/drugs/drug-safety-communications/bad-date",
                "Eye Condition Alert",
                "66666666-6666-6666-6666-666666666666",
            ),
            (
                "9-1-21",
                "/drugs/drug-safety-communications/jak-inhibitors",
                "Valid Row",
                "55555555-5555-5555-5555-555555555555",
            ),
        ]
    )
    r_bad_date = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 2, 0, tzinfo=UTC),
    )
    assert r_bad_date["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert "malformed" in (
        r_bad_date["receipt"]["sources"]["fda_medwatch"]["coverage_gap"] or ""
    )
    assert r_bad_date["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts

    # 3b. Malformed row: off-domain link ONLY -> coverage_gap, preserves last_success_at.
    pages = _default_pages()
    pages[signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL] = _drug_safety_html(
        [
            (
                "11-9-2026",
                "https://evil.example/phish",
                "Off-domain link",
                "77777777-7777-7777-7777-777777777777",
            ),
            (
                "9-1-21",
                "/drugs/drug-safety-communications/jak-inhibitors",
                "Valid Row",
                "55555555-5555-5555-5555-555555555555",
            ),
        ]
    )
    r_bad_link = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 2, 30, tzinfo=UTC),
    )
    assert r_bad_link["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert "malformed" in (
        r_bad_link["receipt"]["sources"]["fda_medwatch"]["coverage_gap"] or ""
    )
    assert r_bad_link["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts

    # 4. Requested since earlier than table archive start -> coverage_gap.
    pages = _default_pages()
    r_gap = signals.fetch_signals(
        since=date(2024, 1, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 3, 0, tzinfo=UTC),
    )
    assert r_gap["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert "archive starts at 2024-12-18" in (
        r_gap["receipt"]["sources"]["fda_medwatch"]["coverage_gap"] or ""
    )
    assert r_gap["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts

    # 4. Transport failure on one table -> failed, preserves last_success_at.
    def _fail_second(url: str, timeout: float = 20.0) -> str:
        if url == signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL:
            raise signals._HttpFailure(28, 0, "")
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", _fail_second)
    r_err = signals.fetch_signals(
        since=date(2026, 12, 1),
        only={"fda_medwatch"},
        state_path=state_path,
        now=datetime(2027, 1, 2, 4, 0, tzinfo=UTC),
    )
    assert r_err["receipt"]["sources"]["fda_medwatch"]["status"] == "failed"
    assert r_err["receipt"]["sources"]["fda_medwatch"]["last_success_at"] == prior_ts
    assert "fda_medwatch" in r_err["receipt"]["required_failures"]


def test_fda_urllib_transport_enforces_https_and_fda_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = signals._HttpsOnlyRedirectHandler()
    req = urllib.request.Request(signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL)
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(
            req,
            io.BytesIO(b""),
            302,
            "Found",
            {},
            "http://www.fda.gov/downgraded",
        )
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(
            req,
            io.BytesIO(b""),
            302,
            "Found",
            {},
            "https://evil.example/off-domain",
        )
    allowed = handler.redirect_request(
        req,
        io.BytesIO(b""),
        301,
        "Moved Permanently",
        {},
        "/medical-devices/new-location",
    )
    assert allowed is not None
    assert allowed.full_url == "https://www.fda.gov/medical-devices/new-location"

    class _StubOpener:
        def __init__(self) -> None:
            self.requests: list[urllib.request.Request] = []

        def open(self, request: urllib.request.Request, timeout: float = 20.0):
            self.requests.append(request)
            return _make_response(request.full_url, b"<html>ok</html>", status=200)

    stub = _StubOpener()
    monkeypatch.setattr(signals, "_FDA_HTTPS_OPENER", stub)
    body = signals.fetch_bytes(signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL, timeout=12.0)
    assert body == b"<html>ok</html>"
    assert len(stub.requests) == 1
    assert stub.requests[0].get_header("User-agent") == signals.COLLECTOR_AGENT
    assert "text/html" in (stub.requests[0].get_header("Accept") or "")

    # Direct HTTP error surfaces as _HttpFailure(22, 404).
    class _ErrOpener:
        def open(self, request: urllib.request.Request, timeout: float = 20.0):
            raise urllib.error.HTTPError(
                request.full_url, 404, "Not Found", {}, io.BytesIO(b"not found")
            )

    monkeypatch.setattr(signals, "_FDA_HTTPS_OPENER", _ErrOpener())
    with pytest.raises(signals._HttpFailure) as exc_info:
        signals.fetch_bytes(signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL, timeout=12.0)
    assert exc_info.value.status == 404
