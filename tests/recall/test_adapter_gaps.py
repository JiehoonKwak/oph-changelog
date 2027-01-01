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

CAPTURED_FDA_DRUG_COMM_2DIGIT_YEAR_ROW = (
    '<tr><td>9-1-21</td>'
    '<td><a href="/drugs/drug-safety-communications/jak-inhibitors-warning">'
    'FDA requires warnings about increased risk of serious heart-related events for JAK inhibitors'
    '</a></td></tr>'
)


def _healthy_fda_pages(iol_status: str = "Early Alert - FDA Collecting Information") -> dict[str, str]:
    return {
        signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL: (
            "<table><tbody>"
            f"{CAPTURED_FDA_WATCHMAN_ROW}"
            '<tr><td>12/28/2026</td>'
            '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector">'
            'Early Alert: Example Corp Recalls Toric Intraocular Lens Injector</a></td>'
            '<td>Ophthalmic Devices</td>'
            f'<td>{iol_status}</td></tr>'
            '<tr><td>01/31/2025</td>'
            '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/old-item">Old Item</a></td>'
            '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
            "</tbody></table>"
        ),
        signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL: (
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
        ),
        signals.FDA_DRUG_SAFETY_COMMUNICATIONS_URL: (
            "<table><tbody>"
            f"{CAPTURED_FDA_DRUG_COMM_ROW}"
            f"{CAPTURED_FDA_DRUG_COMM_2DIGIT_YEAR_ROW}"
            "</tbody></table>"
        ),
        signals.FDA_MEDWATCH_RSS_URL: (
            "<rss><channel>"
            "<item>"
            "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
            "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
            "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Cardiology device early alert.</description>"
            "</item>"
            "<item>"
            "<title>Toric Intraocular Lens Injector Recall (MedWatch summary)</title>"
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
        ),
    }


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
        return _healthy_fda_pages(iol_status["value"])[url]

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
    # Confirms 2-digit year '9-1-21' parses cleanly as 2021-09-01.
    assert src["enumeration"]["oldest_seen_date"] == "2021-09-01"

    by_url = {row["url"]: row for row in r1["signals"]}
    assert not any("WATCHMAN" in row["title"] for row in r1["signals"])
    assert not any("CryoGlow" in row["title"] for row in r1["signals"])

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

    # Lifecycle transition (Early Alert -> Recall Confirmed) OUTSIDE overlap_days (Dec 28 < cutoff Dec 30)
    # MUST still keep candidate_id and report 'changed' without repeating an explicit `since`.
    iol_status["value"] = "Recall Confirmed"
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["sources"]["fda_medwatch"]["window"]["since"] == "2026-12-29"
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


def test_fda_medwatch_preserves_archive_gap_on_partial_retry_and_correlates_rss_only_keywords(
    monkeypatch, tmp_path
):
    # 1. Archive gaps on primary tables MUST NOT disappear when a failed RSS partition recovers on retry.
    state_file = tmp_path / "archive_retry.json"
    rss_empty = {"flag": True}

    def archive_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages()
        if url == signals.FDA_MEDWATCH_RSS_URL and rss_empty["flag"]:
            return "<rss><channel><title>Empty</title></channel></rss>"
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", archive_pages)
    r1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2023, 1, 1),
        state_path=state_file,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert r1["receipt"]["sources"]["fda_medwatch"]["last_success_at"] is None

    rss_empty["flag"] = False
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_file,
        retry_failed=True,
        now=datetime(2027, 1, 1, 0, 5, tzinfo=UTC),
    )
    s2 = r2["receipt"]["sources"]["fda_medwatch"]
    assert s2["status"] == "coverage_gap"
    assert s2["enumeration"]["coverage_complete"] is False
    assert s2["last_success_at"] is None

    # 2. When only RSS description contains the ophthalmic keyword at the same URL as a generic table row
    # (including live-faithful HTTP RSS links vs HTTPS table links, non-standard paths outside fixed prefixes,
    # and table dates earlier than RSS pubDate), correlation MUST emit the authoritative table row.
    generic_https_url = "https://www.fda.gov/medical-devices/example-kit"
    generic_http_url = "http://www.fda.gov/medical-devices/example-kit"
    kit_status = {"value": "Early Alert - FDA Collecting Information"}
    rss_has_kit = {"flag": True}

    def build_kit_pages():
        p = _healthy_fda_pages()
        p[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = (
            "<table><tbody>"
            f"{CAPTURED_FDA_WATCHMAN_ROW}"
            '<tr><td>11/30/2026</td>'
            '<td><a href="/medical-devices/example-kit">'
            'Example Corp Recalls Sterile Procedure Kit</a></td>'
            '<td>General Hospital</td>'
            f'<td>{kit_status["value"]}</td></tr>'
            '<tr><td>01/31/2025</td>'
            '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/old-item">Old Item</a></td>'
            '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
            "</tbody></table>"
        )
        p[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            + (
                "<item>"
                "<title>Example Corp Recalls Sterile Procedure Kit</title>"
                f"<link>{generic_http_url}</link>"
                "<pubDate>Mon, 14 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Contains contaminated sterile eye drops used during eye ointment prep.</description>"
                "</item>"
                "<item>"
                "<title>Example Corp Recalls Sterile Procedure Kit (newer generic entry)</title>"
                f"<link>{generic_http_url}</link>"
                "<pubDate>Tue, 15 Dec 2026 00:00:00 EST</pubDate>"
                "<description>General sterile kit notice for hospital inventory.</description>"
                "</item>"
                if rss_has_kit["flag"]
                else "<item>"
                "<title>Unrelated Cardiology Update</title>"
                "<link>http://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts/unrelated</link>"
                "<pubDate>Thu, 31 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Cardiology device update.</description>"
                "</item>"
            )
            + "</channel></rss>"
        )
        return p

    kit_state = tmp_path / "kit_state.json"
    monkeypatch.setattr(signals, "_http_get", lambda url, **kw: build_kit_pages()[url])
    # Cutoff 2026-12-15 is AFTER table date (11/30) but <= RSS date (12/15): authoritative table row MUST win.
    r3 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 12, 15),
        state_path=kit_state,
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    matched = [row for row in r3["signals"] if row["url"] == generic_https_url]
    assert len(matched) == 1
    assert matched[0]["alert_kind"] == "device_recall_or_early_alert"
    assert matched[0]["status"] == "Early Alert - FDA Collecting Information"
    assert matched[0]["lifecycle_stage"] == "early_alert"

    # After RSS rollover drops the generic-title item, table transition Early Alert -> Recall Confirmed MUST still surface.
    rss_has_kit["flag"] = False
    kit_status["value"] = "Recall Confirmed"
    r4 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=kit_state,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert [row["url"] for row in r4["new_or_changed_signals"]] == [generic_https_url]
    assert r4["new_or_changed_signals"][0]["change_status"] == "changed"
    assert r4["new_or_changed_signals"][0]["status"] == "Recall Confirmed"

    # 3. Partial retry of either table OR RSS independently MUST still correlate generic-title table status.
    rss_has_kit["flag"] = True
    kit_status["value"] = "Recall Confirmed"
    for fail_url in (
        signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
        signals.FDA_MEDWATCH_RSS_URL,
    ):
        retry_state = tmp_path / f"kit_retry_{fail_url.rsplit('/', 1)[-1]}.json"
        should_fail = {"flag": True}

        def flaky(url, _fail=fail_url, _sf=should_fail, **kw):
            if url == _fail and _sf["flag"]:
                raise signals._HttpFailure(28, 0, "")
            return build_kit_pages()[url]

        monkeypatch.setattr(signals, "_http_get", flaky)
        p1 = signals.fetch_signals(
            only={"fda_medwatch"},
            since=date(2026, 12, 15),
            state_path=retry_state,
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        assert p1["receipt"]["sources"]["fda_medwatch"]["status"] == "partial_failure"
        should_fail["flag"] = False
        p2 = signals.fetch_signals(
            only={"fda_medwatch"},
            state_path=retry_state,
            retry_failed=True,
            now=datetime(2027, 1, 1, 0, 5, tzinfo=UTC),
        )
        assert p2["receipt"]["sources"]["fda_medwatch"]["status"] == "ok"
        hits = [row for row in p2["signals"] if row["url"] == generic_https_url]
        assert len(hits) == 1
        assert hits[0]["alert_kind"] == "device_recall_or_early_alert"
        assert hits[0]["status"] == "Recall Confirmed"


def test_fda_medwatch_fails_closed_on_changed_markup_empty_table_or_unparseable_dates(
    monkeypatch, tmp_path
):
    seed_ts = "2026-12-30T00:00:00Z"

    cases = [
        (
            "apology_or_changed_html",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            "<html><body><h1>Access Denied</h1><p>Please try again later.</p></body></html>",
        ),
        (
            "missing_status_column",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            '<table><tbody><tr><td>12/29/2026</td><td><a href="/a">Changed 2-col table</a></td></tr></tbody></table>',
        ),
        (
            "mixed_valid_and_malformed_row",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            (
                "<table><tbody>"
                f"{CAPTURED_FDA_WATCHMAN_ROW}"
                '<tr><td>12/30/2026</td><td><a href="/g">Glaucoma Shunt Missing Status</a></td><td>Ophthalmic</td></tr>'
                "</tbody></table>"
            ),
        ),
        (
            "empty_href_collapsing_rows",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            (
                "<table><tbody>"
                f"{CAPTURED_FDA_WATCHMAN_ROW}"
                '<tr><td>12/30/2026</td><td><a href="">Glaucoma Alert A</a></td><td>Ophthalmic</td><td>Recall Confirmed</td></tr>'
                '<tr><td>12/30/2026</td><td><a href="">Glaucoma Alert B</a></td><td>Ophthalmic</td><td>Recall Confirmed</td></tr>'
                "</tbody></table>"
            ),
        ),
        (
            "unparseable_date",
            signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL,
            '<table><tbody><tr><td>TBD</td><td><a href="/b">Corneal Alert</a></td><td>Ophthalmic</td></tr></tbody></table>',
        ),
        (
            "empty_rss",
            signals.FDA_MEDWATCH_RSS_URL,
            "<rss><channel><title>Empty</title></channel></rss>",
        ),
    ]

    for label, broken_url, broken_body in cases:
        state_file = tmp_path / f"state_{label}.json"
        state_file.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "sources": {
                        "fda_medwatch": {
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
        pages = _healthy_fda_pages()
        pages[broken_url] = broken_body
        monkeypatch.setattr(signals, "_http_get", lambda url, _p=pages, **kw: _p[url])

        report = signals.fetch_signals(
            only={"fda_medwatch"},
            since=date(2026, 12, 1),
            state_path=state_file,
            now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        )
        src = report["receipt"]["sources"]["fda_medwatch"]
        assert src["status"] == "coverage_gap", f"{label} MUST fail closed as coverage_gap"
        assert src["enumeration"]["coverage_complete"] is False, label
        assert src["enumeration"]["failed_partitions"], f"{label} MUST mark broken stream failed for retry"
        assert src["last_success_at"] == seed_ts, f"{label} MUST NOT advance watermark"
        assert report["receipt"]["is_clean_no_op"] is False, label
        assert report["receipt"]["required_complete"] is False, label

    # Verify a schema-broken FDA stream on Run 1 is re-fetched (never cached as ok) on --retry-failed.
    retry_state = tmp_path / "state_schema_retry.json"
    broken_mode = {"flag": True}
    fetched_urls: list[str] = []

    def flapping_markup(url, *, timeout=20.0, encoding="utf-8"):
        fetched_urls.append(url)
        if url == signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL and broken_mode["flag"]:
            return "<html><body>Access Denied</body></html>"
        return _healthy_fda_pages()[url]

    monkeypatch.setattr(signals, "_http_get", flapping_markup)
    r1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=retry_state,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert r1["receipt"]["sources"]["fda_medwatch"]["status"] == "coverage_gap"
    assert r1["receipt"]["sources"]["fda_medwatch"]["enumeration"]["failed_partitions"] == [
        "device_recalls_early_alerts"
    ]

    broken_mode["flag"] = False
    fetched_urls.clear()
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=retry_state,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 5, tzinfo=UTC),
    )
    assert fetched_urls == [signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL]
    assert r2["receipt"]["sources"]["fda_medwatch"]["status"] == "ok"
    assert r2["receipt"]["sources"]["fda_medwatch"]["enumeration"]["coverage_complete"] is True


def test_fda_medwatch_partial_retry_preserves_lifecycle_status_and_deduplicates_rss(
    monkeypatch, tmp_path
):
    state_file = tmp_path / "state.json"
    fail_early_alerts = {"flag": True}
    fetched_urls: list[str] = []
    pages = _healthy_fda_pages()

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        fetched_urls.append(url)
        if url == signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL and fail_early_alerts["flag"]:
            raise signals._HttpFailure(28, 0, "")
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", fake_get)

    # Run 1: Early Alerts table times out, while MedWatch RSS succeeds and caches the duplicate RSS row.
    r1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=state_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    s1 = r1["receipt"]["sources"]["fda_medwatch"]
    assert s1["status"] == "partial_failure"
    assert s1["enumeration"]["failed_partitions"] == ["device_recalls_early_alerts"]
    assert s1["enumeration"]["coverage_complete"] is False

    # Run 2 (--retry-failed): re-fetches ONLY device_recalls_early_alerts; merged result MUST upgrade RSS duplicate.
    fail_early_alerts["flag"] = False
    fetched_urls.clear()
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_file,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 5, tzinfo=UTC),
    )
    assert fetched_urls == [signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL]
    s2 = r2["receipt"]["sources"]["fda_medwatch"]
    assert s2["status"] == "ok"
    assert s2["enumeration"]["coverage_complete"] is True
    assert s2["enumeration"]["partitions_succeeded"] == 4

    iol_url = (
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/"
        "early-alert-iol-injector"
    )
    iol_matches = [row for row in r2["signals"] if row["url"] == iol_url]
    assert len(iol_matches) == 1
    assert iol_matches[0]["alert_kind"] == "device_recall_or_early_alert"
    assert iol_matches[0]["status"] == "Early Alert - FDA Collecting Information"
    assert iol_matches[0]["lifecycle_stage"] == "early_alert"
    assert iol_matches[0]["product_area"] == "Ophthalmic Devices"

    # When RSS fails on Run 1 (table caches Early Alert) and RSS retry re-fetches the table
    # with an updated Recall Confirmed status + an unrelated malformed row, fresh Recall Confirmed
    # MUST beat cached Early Alert and partition counts MUST remain 4 total (3 ok, 1 failed).
    retry2_state = tmp_path / "state_rss_refetch_malformed.json"
    phase = {"rss_fail": True, "table_updated_malformed": False}

    def refetch_scenario(url, *, timeout=20.0, encoding="utf-8"):
        if url == signals.FDA_MEDWATCH_RSS_URL and phase["rss_fail"]:
            raise signals._HttpFailure(28, 0, "")
        if url == signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL and phase["table_updated_malformed"]:
            return (
                _healthy_fda_pages("Recall Confirmed")[url].replace(
                    "</tbody></table>",
                    '<tr><td>12/30/2026</td><td><a href="/bad">Broken Row</a></td><td>General</td></tr></tbody></table>',
                )
            )
        return _healthy_fda_pages("Early Alert - FDA Collecting Information")[url]

    monkeypatch.setattr(signals, "_http_get", refetch_scenario)
    m1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=retry2_state,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert m1["receipt"]["sources"]["fda_medwatch"]["status"] == "partial_failure"

    phase["rss_fail"] = False
    phase["table_updated_malformed"] = True
    m2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=retry2_state,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 5, tzinfo=UTC),
    )
    ms2 = m2["receipt"]["sources"]["fda_medwatch"]
    assert ms2["status"] == "coverage_gap"
    assert ms2["enumeration"]["partitions_total"] == 4
    assert ms2["enumeration"]["partitions_succeeded"] == 3
    assert ms2["enumeration"]["failed_partitions"] == ["device_recalls_early_alerts"]
    iol_fresh = [row for row in m2["signals"] if row["url"] == iol_url]
    assert len(iol_fresh) == 1
    assert iol_fresh[0]["status"] == "Recall Confirmed"


def test_fda_fetch_bytes_uses_urllib_with_honest_collector_ua_and_rejects_http_downgrade(monkeypatch):
    seen_req: dict[str, object] = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"<rss/>"

    def fake_open(req, timeout=20.0):
        seen_req["url"] = req.full_url
        seen_req["headers"] = {k.lower(): v for k, v in req.header_items()}
        seen_req["timeout"] = timeout
        return _FakeResp()

    def forbid_curl(*args, **kwargs):
        raise AssertionError("www.fda.gov GET should use stdlib urllib, not macOS curl")

    monkeypatch.setattr(signals._FDA_HTTPS_OPENER, "open", fake_open)
    monkeypatch.setattr(signals.subprocess, "run", forbid_curl)

    raw = signals.fetch_bytes(signals.FDA_MEDWATCH_RSS_URL, timeout=15.0)
    assert raw == b"<rss/>"
    headers = seen_req["headers"]
    assert isinstance(headers, dict)
    assert headers["user-agent"] == signals.COLLECTOR_AGENT
    assert "mozilla" not in headers["user-agent"].lower()
    assert headers["accept"] == "*/*"

    # Redirect downgrade from HTTPS -> HTTP MUST be rejected before following.
    handler = signals._HttpsOnlyRedirectHandler()
    req = urllib.request.Request(signals.FDA_MEDWATCH_RSS_URL)
    try:
        handler.redirect_request(req, None, 302, "Found", {}, "http://www.fda.gov/downgrade")
        raise AssertionError("expected HTTPS-to-HTTP redirect downgrade to raise _HttpFailure")
    except signals._HttpFailure:
        pass


def test_keyword_matching_preserves_optic_nerve_and_eye_drop_terms_while_blocking_reagent_noise():
    assert "시신경" in signals._matches("안저 검사 시신경 병변 평가", signals.OPHTHO_KO_KEYWORDS)
    assert "시력교정" in signals._matches("수술 전 검사 시력교정 안내", signals.OPHTHO_KO_KEYWORDS)
    assert "사시" in signals._matches("소아 사시수술 분쟁", signals.OPHTHO_KO_KEYWORDS)
    assert not signals._matches("일반면역검사시약 혈청 검사시 정성 분석", signals.OPHTHO_KO_KEYWORDS)
    assert "eye drops" in signals._matches("Recall of Lubricant Eye Drops", signals.OPHTHO_EN_KEYWORDS)
    assert "eye ointment" in signals._matches("Sterile Eye Ointment Contamination", signals.OPHTHO_EN_KEYWORDS)
    assert "dry eye" in signals._matches("Dry Eye Device Alert", signals.OPHTHO_EN_KEYWORDS)


def _mfds_xml(total_count: int, items: list[dict[str, str]]) -> str:
    body = "".join(
        "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in row.items()) + "</item>"
        for row in items
    )
    return f"<response><resultCode>00</resultCode><totalCount>{total_count}</totalCount><items>{body}</items></response>"


def test_mfds_full_scan_catches_older_receipt_update_and_preserves_non_terminated_hoya_status(
    monkeypatch, tmp_path
):
    spec = signals.SOURCE_REGISTRY["mfds_device_recall_api"]
    assert "MdlpRtrvlSleStpgeInfoService04/getItemNameList04" in spec.url
    assert "15059114" not in spec.url
    assert signals.MFDS_DEVICE_RECALL_PAGE_SIZE == 500

    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_PAGE_SIZE", 2)
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 10)
    hoya_state = {"code": "2", "name": "보고완료"}
    requested: list[tuple[str, str, str]] = []

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        qs = dict(parse_qsl(urlsplit(url).query))
        page = qs.get("pageNo", "1")
        rows = qs.get("numOfRows", "")
        item_name = qs.get("item_name", "")
        requested.append((item_name, page, rows))
        assert not item_name, "single-path full scan should not rely on item_name partition heuristics"

        if page == "1":
            # Page 1 has an OLD 2021 generic-named receipt whose REPORT_SUBMIT_DATE updated in-place in Dec 2026!
            # It sits BEFORE page 2 (all 2024 dates), so any reverse-tail early stop would miss it.
            return _mfds_xml(
                6,
                [
                    {
                        "DEPT_RECEIPT_NO": "202100087188",
                        "RECALL_ITEM_SEQ": "1",
                        "ITEM_NAME": "일회용수술팩",
                        "EE_CONT": "백내장 수술용 멸균 팩",
                        "RECALL_REPORT_CODE": "20",
                        "RECALL_REPORT_NAME": "종료보고",
                        "REPORT_STATE_CODE": "2",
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
            # Page 2 has strictly older dates (< since) — proves full scan does NOT early-stop before page 1.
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
    # Catches BOTH hidden Page 1 older-receipt update AND Page 3 HOYA, while excluding 검사시약 false positive.
    assert set(by_receipt.keys()) == {"202100087188", "202600242485"}

    hoya = by_receipt["202600242485"]
    assert hoya["title"] == "다초점인공수정체"
    assert hoya["published_at"] == "2026-12-24"
    assert hoya["url"] == "https://emedi.mfds.go.kr/recall/view/MNU20278?deptReceiptNo=202600242485"
    assert hoya["candidate_id"] == "mfds_device_recall_api:202600242485:1"
    # API 종료보고 + 보고완료 MUST NOT be classified as approved/publicly terminated recall.
    assert hoya["api_closure_approved"] is False
    assert "미승인" in hoya["status"]

    # Later MFDS code-only approval (REPORT_STATE_CODE 2 -> 3 even if REPORT_STATE_NAME is unchanged)
    # OUTSIDE overlap_days (Dec 24 < cutoff Dec 30) MUST keep candidate_id and surface as 'changed'.
    hoya_state["code"] = "3"
    r2 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["sources"]["mfds_device_recall_api"]["window"]["since"] == "2026-12-30"
    assert [row["dept_receipt_no"] for row in r2["new_or_changed_signals"]] == ["202600242485"]
    changed = r2["new_or_changed_signals"][0]
    assert changed["candidate_id"] == hoya["candidate_id"]
    assert changed["change_status"] == "changed"
    assert changed["api_closure_approved"] is True
    assert "미승인" not in changed["status"]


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

    # Case 3: totalCount=4 claims 2 pages, but page 2 returns empty items (inconsistent pagination)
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

    # Case 4: totalCount=4 claims 4 distinct rows, but page 2 repeats page 1 keys (distinct_keys < totalCount)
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

    # Case 5: page 2 returns totalCount=0 mid-scan (inconsistent pagination metadata)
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
            ],
        )

    _run_case("zero_total_page2", zero_total_page2)

    # Case 6: mid-scan totalCount shrinkage/rebound (6 -> 5 -> 6) with keys AB / DE / FG (missing C)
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

    # Case 7: overfull page with duplicate key (totalCount=4, page 1 returns 3 items A, B, A)
    def overfull_duplicate(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        if page == "1":
            return _mfds_xml(
                4,
                [
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "A", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260002", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "B", "REPORT_SUBMIT_DATE": "20261220000000"},
                    {"DEPT_RECEIPT_NO": "20260001", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "A", "REPORT_SUBMIT_DATE": "20261220000000"},
                ],
            )
        return _mfds_xml(
            4,
            [
                {"DEPT_RECEIPT_NO": "20260003", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "C", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"DEPT_RECEIPT_NO": "20260004", "RECALL_ITEM_SEQ": "1", "ITEM_NAME": "D", "REPORT_SUBMIT_DATE": "20261220000000"},
            ],
        )

    _run_case("overfull_duplicate", overfull_duplicate)

    # Case 8: multi-page response missing DEPT_RECEIPT_NO keys (cannot prove pagination uniqueness)
    def missing_keys_multipage(url, **kw):
        page = dict(parse_qsl(urlsplit(url).query))["pageNo"]
        return _mfds_xml(
            4,
            [
                {"ITEM_NAME": f"기기{page}A", "REPORT_SUBMIT_DATE": "20261220000000"},
                {"ITEM_NAME": f"기기{page}B", "REPORT_SUBMIT_DATE": "20261221000000"},
            ],
        )

    _run_case("missing_keys_multipage", missing_keys_multipage)

    # Case 9: single-page response missing BOTH ITEM_NAME and DEPT_RECEIPT_NO (broken schema)
    _run_case(
        "single_page_broken_schema",
        lambda url, **kw: _mfds_xml(
            1,
            [{"RTRVL_RESN_CN": "알 수 없는 응답", "REPORT_SUBMIT_DATE": "20261220000000"}],
        ),
    )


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

    # HTTP 200 Access Denied / WAF block HTML (even containing a diagnostic table) MUST fail closed.
    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda url, **kw: (
            "<html><body><h1>Access Denied</h1>"
            "<table><tbody><tr><td>Incident ID</td><td>02DAD81B</td></tr></tbody></table>"
            "</body></html>"
        ),
    )
    report_200 = signals.fetch_signals(
        only={"neca_nhta"},
        state_path=state_file,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    rec200 = report_200["receipt"]
    src200 = rec200["sources"]["neca_nhta"]
    assert src200["status"] == "coverage_gap"
    assert src200["enumeration"]["coverage_complete"] is False
    assert src200["last_success_at"] == seed_ts
    assert rec200["optional_failures"] == ["neca_nhta"]
    assert rec200["is_clean_no_op"] is False
    assert rec200["outcome"] == "no_change_with_optional_gaps"
