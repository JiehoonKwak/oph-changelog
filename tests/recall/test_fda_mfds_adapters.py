"""Regression tests for fda_medwatch and mfds_device_recall_api adapters."""

from __future__ import annotations

import email.message
import io
import json
import urllib.error
import urllib.request
import urllib.response
from datetime import UTC, date, datetime
from urllib.parse import parse_qsl, urlsplit

import pytest

from oph_changelog import signals


class _StubFdaHttpsHandler(urllib.request.HTTPSHandler):
    """Transport-boundary stub so tests exercise the real _resolve_fda_redirect_url and _HttpsOnlyRedirectHandler."""

    def __init__(
        self,
        *,
        redirects: dict[str, str] | None = None,
        errors: dict[str, Exception] | None = None,
        calls: list[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__()
        self._redirects = redirects or {}
        self._errors = errors or {}
        self._calls = calls if calls is not None else []

    def https_open(self, req: urllib.request.Request):
        url = req.full_url
        self._calls.append((req.get_method(), url))
        if url in self._errors:
            raise self._errors[url]
        hdrs = email.message.Message()
        if url in self._redirects:
            hdrs["Location"] = self._redirects[url]
            resp = urllib.response.addinfourl(io.BytesIO(b""), hdrs, url, code=301)
            resp.msg = "Moved Permanently"
            return resp
        resp = urllib.response.addinfourl(io.BytesIO(b""), hdrs, url, code=200)
        resp.msg = "OK"
        return resp


def _install_fda_opener(
    monkeypatch,
    *,
    redirects: dict[str, str] | None = None,
    errors: dict[str, Exception] | None = None,
) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    opener = urllib.request.build_opener(
        _StubFdaHttpsHandler(redirects=redirects, errors=errors, calls=calls),
        signals._HttpsOnlyRedirectHandler,
    )
    monkeypatch.setattr(signals, "_FDA_HTTPS_OPENER", opener)
    return calls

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


def _healthy_fda_pages(
    iol_status: str = "Early Alert - FDA Collecting Information",
    *,
    iol_href: str = "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector",
) -> dict[str, str]:
    return {
        signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL: (
            "<table><tbody>"
            f"{CAPTURED_FDA_WATCHMAN_ROW}"
            '<tr><td>12/28/2026</td>'
            f'<td><a data-entity-uuid="11111111-2222-3333-4444-555555555555" href="{iol_href}">'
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

    rows, malformed = signals._parse_fda_table_rows(
        html,
        base_url=signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
        alert_kind="device_recall_or_early_alert",
        min_cols=4,
        require_status=True,
    )
    assert malformed == 0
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
    iol_href = {
        "value": "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector"
    }

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        return _healthy_fda_pages(iol_status["value"], iol_href=iol_href["value"])[url]

    monkeypatch.setattr(signals, "_http_get", fake_get)
    _install_fda_opener(monkeypatch)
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
    assert src["enumeration"]["pages_fetched"] == 4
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

    # Lifecycle transition (Early Alert -> Recall Confirmed) OUTSIDE overlap_days (Dec 28 < cutoff Dec 29)
    # EVEN WHEN FDA renames the canonical URL slug (keeping data-entity-uuid and original date)
    # MUST keep candidate_id and report 'changed' without repeating an explicit `since`.
    iol_status["value"] = "Recall Confirmed"
    iol_href["value"] = (
        "/medical-devices/medical-device-recalls-and-early-alerts/toric-iol-injector-recall-confirmed"
    )
    # Also test overlap_days=7 (where stale RSS link at old URL falls inside overlap):
    # persisted url->uuid mapping MUST reconcile the stale RSS link into the confirmed recall
    # without emitting a separate `new` RSS candidate.
    r2_wide_state = tmp_path / "fda_wide_overlap_state.json"
    r2_wide_state.write_text(state_file.read_text(encoding="utf-8"), encoding="utf-8")
    r2_wide = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=r2_wide_state,
        overlap_days=7,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    confirmed_url = f"https://www.fda.gov{iol_href['value']}"
    assert [row["url"] for row in r2_wide["new_or_changed_signals"]] == [confirmed_url]
    assert r2_wide["new_or_changed_signals"][0]["change_status"] == "changed"
    assert r2_wide["new_or_changed_signals"][0]["status"] == "Recall Confirmed"

    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_file,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert r2["receipt"]["sources"]["fda_medwatch"]["window"]["since"] == "2026-12-29"
    assert [row["url"] for row in r2["new_or_changed_signals"]] == [confirmed_url]
    changed = r2["new_or_changed_signals"][0]
    assert changed["candidate_id"] == "fda_medwatch:uuid:11111111-2222-3333-4444-555555555555"
    assert changed["candidate_id"] == iol_row["candidate_id"]
    assert changed["change_status"] == "changed"
    assert changed["status"] == "Recall Confirmed"
    assert changed["lifecycle_stage"] == "recall_confirmed"

    # Legacy schema-v1 state files persisted `fda_medwatch:<url>:<title-prefix>`.
    # Upgrading MUST still recognize those tracked alerts outside overlap_days EVEN WHEN the table URL
    # was renamed while RSS still retains the original link, and MUST NOT leak stale RSS on repeat runs.
    legacy_state = tmp_path / "legacy_v1_state.json"
    legacy_url = (
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/"
        "early-alert-iol-injector"
    )
    legacy_payload = {
        "schema_version": 1,
        "sources": {
            "fda_medwatch": {
                "last_success_at": "2027-01-01T00:00:00Z",
                "last_attempt_at": "2027-01-01T00:00:00Z",
                "last_status": "ok",
                "seen": {
                    f"fda_medwatch:{legacy_url}:Early Alert: Example Corp Recalls Toric Intraocular Lens Injector": "oldfingerprint00",
                },
            }
        },
    }
    legacy_state.write_text(json.dumps(legacy_payload), encoding="utf-8")
    r_legacy_renamed = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=legacy_state,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    legacy_by_url = {row["url"]: row for row in r_legacy_renamed["new_or_changed_signals"]}
    assert legacy_url not in legacy_by_url
    assert confirmed_url in legacy_by_url
    assert legacy_by_url[confirmed_url]["change_status"] == "changed"
    assert legacy_by_url[confirmed_url]["status"] == "Recall Confirmed"
    assert (
        legacy_by_url[confirmed_url]["candidate_id"]
        == "fda_medwatch:uuid:11111111-2222-3333-4444-555555555555"
    )
    # Second consecutive run MUST return clean no_change without re-emitting the stale RSS link.
    r_legacy_repeat = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=legacy_state,
        overlap_days=2,
        now=datetime(2027, 1, 3, 0, 0, tzinfo=UTC),
    )
    assert r_legacy_repeat["receipt"]["outcome"] == "no_change"
    assert r_legacy_repeat["new_or_changed_signals"] == []
    assert all(row["url"] != legacy_url for row in r_legacy_repeat["signals"])

    # When FDA renames BOTH the URL slug AND the title on upgrade (Arrow-style Early Alert -> Confirmed Recall),
    # HTTPS redirect resolution MUST reconcile the legacy URL to the current entity UUID outside overlap_days.
    redirect_state = tmp_path / "legacy_v1_redirect_state.json"
    redirect_state.write_text(json.dumps(legacy_payload), encoding="utf-8")

    def renamed_title_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages(iol_status="Recall Confirmed", iol_href=iol_href["value"])
        pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = pages[
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL
        ].replace(
            "Early Alert: Example Corp Recalls Toric Intraocular Lens Injector",
            "Toric Intraocular Lens Injector Recall: Example Corp Removes Affected Units",
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", renamed_title_pages)
    redirect_calls = _install_fda_opener(
        monkeypatch, redirects={legacy_url: confirmed_url}
    )
    r_redirect = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=redirect_state,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert ("HEAD", legacy_url) in redirect_calls
    assert ("HEAD", confirmed_url) in redirect_calls
    redirect_by_url = {row["url"]: row for row in r_redirect["new_or_changed_signals"]}
    assert legacy_url not in redirect_by_url
    assert confirmed_url in redirect_by_url
    assert redirect_by_url[confirmed_url]["change_status"] == "changed"
    assert redirect_by_url[confirmed_url]["status"] == "Recall Confirmed"
    monkeypatch.setattr(signals, "_http_get", fake_get)
    _install_fda_opener(monkeypatch)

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


def test_fda_medwatch_redirect_resolver_transport_errors_and_https_downgrade_fail_closed(
    monkeypatch, tmp_path
):
    legacy_url = (
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/"
        "early-alert-iol-injector"
    )
    confirmed_href = (
        "/medical-devices/medical-device-recalls-and-early-alerts/"
        "toric-iol-injector-recall-confirmed"
    )
    confirmed_url = f"https://www.fda.gov{confirmed_href}"
    seed_ts = "2027-01-01T00:00:00Z"

    def renamed_title_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages(iol_status="Recall Confirmed", iol_href=confirmed_href)
        pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = pages[
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL
        ].replace(
            "Early Alert: Example Corp Recalls Toric Intraocular Lens Injector",
            "Toric Intraocular Lens Injector Recall: Example Corp Removes Affected Units",
        )
        # Drop the legacy RSS item so reconciliation relies strictly on the redirect lookup.
        pages[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            "<item>"
            "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
            "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
            "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Cardiology device early alert.</description>"
            "</item>"
            "</channel></rss>"
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", renamed_title_pages)

    legacy_payload = {
        "schema_version": 1,
        "sources": {
            "fda_medwatch": {
                "last_success_at": seed_ts,
                "last_attempt_at": seed_ts,
                "last_status": "ok",
                "seen": {
                    f"fda_medwatch:{legacy_url}:Early Alert: Example Corp Recalls Toric Intraocular Lens Injector": "oldfingerprint00",
                },
            }
        },
    }

    # (a) Timeout, URLError(TimeoutError), HTTP 503, and HTTPS->HTTP downgrade MUST all fail closed
    # as coverage_gap without advancing last_success_at or returning fake no_change.
    error_cases = [
        ("timeout", {}, {legacy_url: TimeoutError("timed out")}),
        ("urlerror_timeout", {}, {legacy_url: urllib.error.URLError(TimeoutError("timed out"))}),
        (
            "http_503",
            {},
            {
                legacy_url: urllib.error.HTTPError(
                    legacy_url, 503, "Service Unavailable", email.message.Message(), None
                )
            },
        ),
        (
            "https_downgrade",
            {legacy_url: "http://www.fda.gov/medical-devices/downgraded"},
            {},
        ),
    ]

    for label, redirects, errors in error_cases:
        state_file = tmp_path / f"redirect_fail_{label}.json"
        state_file.write_text(json.dumps(legacy_payload), encoding="utf-8")
        calls = _install_fda_opener(monkeypatch, redirects=redirects, errors=errors)

        report = signals.fetch_signals(
            only={"fda_medwatch"},
            state_path=state_file,
            overlap_days=2,
            now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
        )
        assert ("HEAD", legacy_url) in calls, label
        src = report["receipt"]["sources"]["fda_medwatch"]
        assert src["status"] == "coverage_gap", label
        assert src["enumeration"]["coverage_complete"] is False, label
        assert src["last_success_at"] == seed_ts, f"{label} MUST NOT advance last_success_at"
        assert "redirect lookup failed" in (src["coverage_gap"] or "").lower(), label
        assert report["receipt"]["all_complete"] is False, label
        assert report["receipt"]["required_complete"] is False, label
        assert report["receipt"]["is_clean_no_op"] is False, label
        assert report["receipt"]["outcome"] != "no_change", label

        # Once the redirect recovers, the preserved legacy key MUST reconcile and emit Recall Confirmed.
        recovery_calls = _install_fda_opener(monkeypatch, redirects={legacy_url: confirmed_url})
        recovered = signals.fetch_signals(
            only={"fda_medwatch"},
            state_path=state_file,
            overlap_days=2,
            now=datetime(2027, 1, 2, 1, 0, tzinfo=UTC),
        )
        assert ("HEAD", legacy_url) in recovery_calls
        assert ("HEAD", confirmed_url) in recovery_calls
        rec_src = recovered["receipt"]["sources"]["fda_medwatch"]
        assert rec_src["status"] == "ok", label
        assert rec_src["enumeration"]["coverage_complete"] is True, label
        assert rec_src["last_success_at"] == "2027-01-02T01:00:00Z", label
        assert [row["url"] for row in recovered["new_or_changed_signals"]] == [confirmed_url], label
        assert recovered["new_or_changed_signals"][0]["change_status"] == "changed", label
        assert recovered["new_or_changed_signals"][0]["status"] == "Recall Confirmed", label

    # (b) Healthy non-redirect (HTTP 200 with unchanged URL) MUST succeed cleanly without a gap
    # and advance last_success_at, while direct transport checks verify error propagation.
    no_redirect_state = tmp_path / "redirect_healthy_non_redirect.json"
    no_redirect_state.write_text(json.dumps(legacy_payload), encoding="utf-8")
    ok_calls = _install_fda_opener(monkeypatch)
    r_ok = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=no_redirect_state,
        overlap_days=2,
        now=datetime(2027, 1, 2, 2, 0, tzinfo=UTC),
    )
    assert ("HEAD", legacy_url) in ok_calls
    ok_src = r_ok["receipt"]["sources"]["fda_medwatch"]
    assert ok_src["status"] == "ok"
    assert ok_src["enumeration"]["coverage_complete"] is True
    assert ok_src["last_success_at"] == "2027-01-02T02:00:00Z"
    assert signals._resolve_fda_redirect_url(legacy_url) is None

    _install_fda_opener(
        monkeypatch, redirects={legacy_url: "http://www.fda.gov/medical-devices/downgraded"}
    )
    with pytest.raises(signals._HttpFailure):
        signals._resolve_fda_redirect_url(legacy_url)

    _install_fda_opener(monkeypatch, errors={legacy_url: TimeoutError("timed out")})
    with pytest.raises(signals._HttpFailure):
        signals._resolve_fda_redirect_url(legacy_url)


def test_fda_medwatch_preserves_archive_gap_on_partial_retry_and_correlates_rss_only_keywords(
    monkeypatch, tmp_path
):
    _install_fda_opener(monkeypatch)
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

    # 3. Atomic retry after EITHER table OR RSS failure MUST preserve correlation in BOTH directions:
    # (a) Dec 28 generic table row + Dec 23 ophthalmic RSS entry with Dec 25 cutoff
    # (b) Dec 20 ophthalmic table row + Dec 28 generic RSS entry with Dec 25 cutoff
    # AND preserve license_class / private_fulltext_only on every returned candidate.
    for direction, table_date, table_title, rss_date, rss_desc in (
        (
            "rss_keyword_table_date",
            "12/28/2026",
            "Example Corp Recalls Sterile Procedure Kit",
            "Wed, 23 Dec 2026 00:00:00 EST",
            "Contains contaminated sterile eye drops used during eye ointment prep.",
        ),
        (
            "table_keyword_rss_date",
            "12/20/2026",
            "Example Corp Recalls Sterile Ophthalmic Procedure Kit",
            "Mon, 28 Dec 2026 00:00:00 EST",
            "Updated recall notice for hospital inventory.",
        ),
    ):
        for fail_url in (
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            signals.FDA_MEDWATCH_RSS_URL,
        ):
            retry_state = tmp_path / f"kit_retry_{direction}_{fail_url.rsplit('/', 1)[-1]}.json"
            should_fail = {"flag": True}

            def flaky(
                url,
                _fail=fail_url,
                _sf=should_fail,
                _td=table_date,
                _tt=table_title,
                _rd=rss_date,
                _rdesc=rss_desc,
                **kw,
            ):
                if url == _fail and _sf["flag"]:
                    raise signals._HttpFailure(28, 0, "")
                p = _healthy_fda_pages()
                p[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = (
                    "<table><tbody>"
                    f"{CAPTURED_FDA_WATCHMAN_ROW}"
                    f'<tr><td>{_td}</td>'
                    f'<td><a href="/medical-devices/example-kit">{_tt}</a></td>'
                    '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
                    '<tr><td>01/31/2025</td>'
                    '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/old-item">Old Item</a></td>'
                    '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
                    "</tbody></table>"
                )
                p[signals.FDA_MEDWATCH_RSS_URL] = (
                    "<rss><channel>"
                    "<item>"
                    f"<title>{_tt}</title>"
                    f"<link>{generic_http_url}</link>"
                    f"<pubDate>{_rd}</pubDate>"
                    f"<description>{_rdesc}</description>"
                    "</item>"
                    "</channel></rss>"
                )
                return p[url]

            monkeypatch.setattr(signals, "_http_get", flaky)
            p1 = signals.fetch_signals(
                only={"fda_medwatch"},
                since=date(2026, 12, 25),
                state_path=retry_state,
                now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
            )
            assert p1["receipt"]["sources"]["fda_medwatch"]["status"] == "failed"
            assert p1["receipt"]["sources"]["fda_medwatch"]["last_success_at"] is None
            should_fail["flag"] = False
            p2 = signals.fetch_signals(
                only={"fda_medwatch"},
                state_path=retry_state,
                retry_failed=True,
                now=datetime(2027, 1, 1, 0, 5, tzinfo=UTC),
            )
            assert p2["receipt"]["sources"]["fda_medwatch"]["status"] == "ok"
            hits = [row for row in p2["signals"] if row["url"] == generic_https_url]
            assert len(hits) == 1, direction
            assert hits[0]["alert_kind"] == "device_recall_or_early_alert"
            assert hits[0]["status"] == "Recall Confirmed"
            assert all(row.get("license_class") == "cc0" for row in p2["signals"])
            assert all(row.get("private_fulltext_only") is False for row in p2["signals"])

    # 4. Duplicate RSS-only entries at the same URL MUST keep the newer-dated RSS entry so updates surface.
    rss_dup_state = tmp_path / "rss_dup_state.json"
    rss_expanded = {"flag": False}
    rss_only_url = "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts/sterile-ophthalmic-eye-drops"

    def rss_dup_pages(url, *, timeout=20.0, encoding="utf-8"):
        p = _healthy_fda_pages()
        if url == signals.FDA_MEDWATCH_RSS_URL:
            extra = (
                "<item>"
                "<title>Expanded Sterile Ophthalmic Eye Drops Recall (Additional Lots)</title>"
                f"<link>{rss_only_url}</link>"
                "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Expanded lot recall for ophthalmic eye drops.</description>"
                "</item>"
                if rss_expanded["flag"]
                else ""
            )
            return (
                "<rss><channel>"
                "<item>"
                "<title>Sterile Ophthalmic Eye Drops Voluntary Recall</title>"
                f"<link>{rss_only_url}</link>"
                "<pubDate>Wed, 23 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Initial eye drops recall.</description>"
                "</item>"
                f"{extra}"
                "</channel></rss>"
            )
        return p[url]

    monkeypatch.setattr(signals, "_http_get", rss_dup_pages)
    d1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 12, 1),
        state_path=rss_dup_state,
        now=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
    )
    assert d1["receipt"]["sources"]["fda_medwatch"]["status"] == "ok"

    rss_expanded["flag"] = True
    d2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=rss_dup_state,
        overlap_days=2,
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    updated = [row for row in d2["new_or_changed_signals"] if row["url"] == rss_only_url]
    assert len(updated) == 1
    assert updated[0]["change_status"] == "changed"
    assert updated[0]["published_at"] == "2026-12-29"
    assert "Expanded" in updated[0]["title"]


def test_fda_medwatch_fails_closed_on_changed_markup_empty_table_or_unparseable_dates(
    monkeypatch, tmp_path
):
    _install_fda_opener(monkeypatch)
    seed_ts = "2026-12-30T00:00:00Z"

    cases = [
        (
            "apology_or_changed_html",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            "<html><body><h1>Access Denied</h1><p>Please try again later.</p></body></html>",
            "parsed 0 rows",
        ),
        (
            "missing_status_column",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            '<table><tbody><tr><td>12/29/2026</td><td><a href="/a">Changed 2-col table</a></td></tr></tbody></table>',
            "parsed 0 rows",
        ),
        (
            "mixed_valid_and_malformed_row",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            (
                "<table><tbody>"
                f"{CAPTURED_FDA_WATCHMAN_ROW}"
                '<tr><td>12/30/2026</td><td><a href="/g">Glaucoma Shunt Missing Status</a></td><td>Ophthalmic</td></tr>'
                '<tr><td>01/31/2025</td><td><a href="/old">Old Valid Row</a></td><td>General</td><td>Recall Confirmed</td></tr>'
                "</tbody></table>"
            ),
            "malformed row",
        ),
        (
            "empty_href_collapsing_rows",
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
            (
                "<table><tbody>"
                f"{CAPTURED_FDA_WATCHMAN_ROW}"
                '<tr><td>12/30/2026</td><td><a href="">Glaucoma Alert A</a></td><td>Ophthalmic</td><td>Recall Confirmed</td></tr>'
                '<tr><td>12/30/2026</td><td><a href="">Glaucoma Alert B</a></td><td>Ophthalmic</td><td>Recall Confirmed</td></tr>'
                '<tr><td>01/31/2025</td><td><a href="/old">Old Valid Row</a></td><td>General</td><td>Recall Confirmed</td></tr>'
                "</tbody></table>"
            ),
            "malformed row",
        ),
        (
            "device_comm_missing_product_area_col",
            signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL,
            (
                '<table><tbody>'
                '<tr><td>12/20/2026</td><td><a href="/laser">Generic Laser System Safety Communication</a></td></tr>'
                '<tr><td>10/25/2024</td><td><a href="/old">Old Comm</a></td><td>General</td></tr>'
                '</tbody></table>'
            ),
            "malformed row",
        ),
        (
            "unparseable_date",
            signals.FDA_DEVICE_SAFETY_COMMUNICATIONS_URL,
            (
                '<table><tbody>'
                '<tr><td>TBD</td><td><a href="/b">Corneal Alert</a></td><td>Ophthalmic</td></tr>'
                '<tr><td>10/25/2024</td><td><a href="/old">Old Comm</a></td><td>General</td></tr>'
                '</tbody></table>'
            ),
            "unparseable dates",
        ),
        (
            "empty_rss",
            signals.FDA_MEDWATCH_RSS_URL,
            "<rss><channel><title>Empty</title></channel></rss>",
            "parsed 0 rows",
        ),
    ]

    for label, broken_url, broken_body, expected_reason in cases:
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
        assert expected_reason in (src["coverage_gap"] or "").lower(), (label, src["coverage_gap"])
        assert src["last_success_at"] == seed_ts, f"{label} MUST NOT advance watermark"
        assert report["receipt"]["is_clean_no_op"] is False, label
        assert report["receipt"]["required_complete"] is False, label

    # Verify a schema-broken FDA stream on Run 1 recovers cleanly on --retry-failed.
    retry_state = tmp_path / "state_schema_retry.json"
    broken_mode = {"flag": True}

    def flapping_markup(url, *, timeout=20.0, encoding="utf-8"):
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

    broken_mode["flag"] = False
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=retry_state,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 5, tzinfo=UTC),
    )
    assert r2["receipt"]["sources"]["fda_medwatch"]["status"] == "ok"
    assert r2["receipt"]["sources"]["fda_medwatch"]["enumeration"]["coverage_complete"] is True
    assert all(row.get("license_class") == "cc0" for row in r2["signals"])
    assert all(row.get("private_fulltext_only") is False for row in r2["signals"])


def test_fda_medwatch_retry_after_timeout_preserves_lifecycle_and_rights_metadata(
    monkeypatch, tmp_path
):
    _install_fda_opener(monkeypatch)
    state_file = tmp_path / "state.json"
    fail_early_alerts = {"flag": True}
    pages = _healthy_fda_pages()

    def fake_get(url, *, timeout=20.0, encoding="utf-8"):
        if url == signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL and fail_early_alerts["flag"]:
            raise signals._HttpFailure(28, 0, "")
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", fake_get)

    r1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 11, 1),
        state_path=state_file,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    s1 = r1["receipt"]["sources"]["fda_medwatch"]
    assert s1["status"] == "failed"
    assert s1["enumeration"]["coverage_complete"] is False
    assert "fda_medwatch" in r1["errors"]

    fail_early_alerts["flag"] = False
    r2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=state_file,
        retry_failed=True,
        now=datetime(2026, 12, 31, 0, 5, tzinfo=UTC),
    )
    s2 = r2["receipt"]["sources"]["fda_medwatch"]
    assert s2["status"] == "ok"
    assert s2["enumeration"]["coverage_complete"] is True
    assert all(row.get("license_class") == "cc0" for row in r2["signals"])
    assert all(row.get("private_fulltext_only") is False for row in r2["signals"])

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

    # Redirect downgrade from HTTPS -> HTTP MUST be rejected before following,
    # and HTTPS -> HTTPS redirect MUST preserve HEAD across Python 3.12+ runtimes.
    handler = signals._HttpsOnlyRedirectHandler()
    req = urllib.request.Request(signals.FDA_MEDWATCH_RSS_URL, method="HEAD")
    redirected = handler.redirect_request(
        req, None, 301, "Moved Permanently", {}, "https://www.fda.gov/redirected"
    )
    assert redirected is not None
    assert redirected.get_method() == "HEAD"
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
            # Page 1 has an OLD 2021 generic-named receipt whose REPORT_SUBMIT_DATE updated in-place in Dec 2026!
            # It sits BEFORE page 2 (all 2024 dates), so any reverse-tail early stop would miss it.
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
    _install_fda_opener(monkeypatch)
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
    # OUTSIDE overlap_days (Dec 24 < cutoff Dec 30) MUST keep candidate_id and surface as 'changed',
    # AND a tracked generic-named recall (202100087188) whose EE_CONT loses '백내장' while changing state
    # MUST also surface as 'changed' rather than silently disappearing.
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

    # Case 5: page 2 returns totalCount=0 mid-scan with otherwise complete, distinct rows (isolated drift test)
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

    # Case 6: compensating page-length mismatches (3 + 1 == 4 distinct rows; isolates per-page cardinality check)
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

    # Case 7: mid-scan totalCount shrinkage/rebound (6 -> 5 -> 6) with keys AB / DE / FG (missing C)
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

    # Case 8: missing RECALL_ITEM_SEQ (even with DEPT_RECEIPT_NO present) MUST fail closed
    s_seq = _run_case(
        "missing_recall_item_seq",
        lambda url, **kw: _mfds_xml(
            1,
            [{"DEPT_RECEIPT_NO": "20260001", "ITEM_NAME": "인공수정체", "REPORT_SUBMIT_DATE": "20261220000000"}],
        ),
    )
    assert "recall_item_seq" in (s_seq["coverage_gap"] or "").lower()

    # Case 9: single-page response missing DEPT_RECEIPT_NO / RECALL_ITEM_SEQ (broken schema)
    _run_case(
        "single_page_broken_schema",
        lambda url, **kw: _mfds_xml(
            1,
            [{"RTRVL_RESN_CN": "알 수 없는 응답", "REPORT_SUBMIT_DATE": "20261220000000"}],
        ),
    )


def test_fda_and_mfds_baseline_older_ophthalmic_records_on_first_run_and_surface_in_place_updates(
    monkeypatch, tmp_path
):
    # 1. MFDS: first run on Jan 10 (default 14d lookback -> since Dec 27) sees HOYA 202600242485
    # dated Dec 24 in unapproved closure state. It MUST NOT emit on Run 1, MUST persist its baseline
    # fingerprint in state, and MUST surface as 'changed' on Jan 11 when approved without date change.
    monkeypatch.setattr(signals, "_env", lambda name: "dummy-key")
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_PAGE_SIZE", 5)
    monkeypatch.setattr(signals, "MFDS_DEVICE_RECALL_MAX_PAGES", 10)
    hoya_code = {"value": "2", "name": "보고완료"}

    def mfds_pages(url, *, timeout=20.0, encoding="utf-8"):
        return _mfds_xml(
            1,
            [
                {
                    "DEPT_RECEIPT_NO": "202600242485",
                    "RECALL_ITEM_SEQ": "1",
                    "ITEM_NAME": "다초점인공수정체",
                    "RECALL_REPORT_CODE": "20",
                    "RECALL_REPORT_NAME": "종료보고",
                    "REPORT_STATE_CODE": hoya_code["value"],
                    "REPORT_STATE_NAME": hoya_code["name"],
                    "REPORT_SUBMIT_DATE": "20261224121400",
                }
            ],
        )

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
    saved_mfds = json.loads(mfds_state.read_text(encoding="utf-8"))
    assert "mfds_device_recall_api:202600242485:1" in saved_mfds["sources"]["mfds_device_recall_api"]["seen"]

    hoya_code["value"] = "3"
    hoya_code["name"] = "승인"
    m2 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=mfds_state,
        overlap_days=2,
        now=datetime(2027, 1, 11, 0, 0, tzinfo=UTC),
    )
    assert [row["dept_receipt_no"] for row in m2["new_or_changed_signals"]] == ["202600242485"]
    assert m2["new_or_changed_signals"][0]["change_status"] == "changed"
    assert m2["new_or_changed_signals"][0]["api_closure_approved"] is True

    m3 = signals.fetch_signals(
        only={"mfds_device_recall_api"},
        state_path=mfds_state,
        overlap_days=2,
        now=datetime(2027, 1, 12, 0, 0, tzinfo=UTC),
    )
    assert m3["receipt"]["outcome"] == "no_change"
    assert m3["new_or_changed_signals"] == []

    # 2. FDA: first run on Jan 10 (since Dec 27) baselines Dec 24 UUID-backed Early Alert without
    # emitting it, then Jan 11 Recall Confirmed upgrade (same Dec 24 date, renamed slug) MUST surface.
    fda_state = tmp_path / "fda_baseline_state.json"
    iol_state = {
        "status": "Early Alert - FDA Collecting Information",
        "href": "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector",
    }

    def fda_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages(iol_state["status"], iol_href=iol_state["href"])
        pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = pages[
            signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL
        ].replace("12/28/2026", "12/24/2026")
        pages[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            "<item>"
            "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
            "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
            "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Cardiology device early alert.</description>"
            "</item>"
            "</channel></rss>"
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", fda_pages)
    _install_fda_opener(monkeypatch)

    f1 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=fda_state,
        overlap_days=2,
        now=datetime(2027, 1, 10, 0, 0, tzinfo=UTC),
    )
    assert f1["receipt"]["outcome"] == "no_change"
    assert f1["new_or_changed_signals"] == []
    saved_fda = json.loads(fda_state.read_text(encoding="utf-8"))
    assert (
        "fda_medwatch:uuid:11111111-2222-3333-4444-555555555555"
        in saved_fda["sources"]["fda_medwatch"]["seen"]
    )

    iol_state["status"] = "Recall Confirmed"
    iol_state["href"] = (
        "/medical-devices/medical-device-recalls-and-early-alerts/confirmed-iol-injector"
    )
    f2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=fda_state,
        overlap_days=2,
        now=datetime(2027, 1, 11, 0, 0, tzinfo=UTC),
    )
    confirmed_url = f"https://www.fda.gov{iol_state['href']}"
    assert [row["url"] for row in f2["new_or_changed_signals"]] == [confirmed_url]
    assert f2["new_or_changed_signals"][0]["change_status"] == "changed"
    assert f2["new_or_changed_signals"][0]["status"] == "Recall Confirmed"

    f3 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=fda_state,
        overlap_days=2,
        now=datetime(2027, 1, 12, 0, 0, tzinfo=UTC),
    )
    assert f3["receipt"]["outcome"] == "no_change"
    assert f3["new_or_changed_signals"] == []


def test_fda_medwatch_reconciles_generic_rss_redirect_and_url_only_table_slug_rename(
    monkeypatch, tmp_path
):
    # 1. Generic RSS entry at an old redirected URL supplying the ONLY in-window date (>= Dec 30)
    # for a Dec 28 UUID-backed ophthalmic table row MUST be reconciled before keyword filtering.
    old_rss_url = (
        "https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/"
        "early-alert-old-slug"
    )
    new_table_href = (
        "/medical-devices/medical-device-recalls-and-early-alerts/confirmed-iol-new-slug"
    )
    new_table_url = f"https://www.fda.gov{new_table_href}"

    def generic_rss_redirect_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages("Recall Confirmed", iol_href=new_table_href)
        pages[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            "<item>"
            "<title>Updated Recall Notice for Hospital Inventory</title>"
            f"<link>{old_rss_url}</link>"
            "<pubDate>Thu, 31 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Generic inventory update without specialty keywords.</description>"
            "</item>"
            "</channel></rss>"
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", generic_rss_redirect_pages)
    calls = _install_fda_opener(monkeypatch, redirects={old_rss_url: new_table_url})
    r_rss = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 12, 30),
        now=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert ("HEAD", old_rss_url) in calls
    assert ("HEAD", new_table_url) in calls
    matched = [row for row in r_rss["signals"] if row["url"] == new_table_url]
    assert len(matched) == 1
    assert matched[0]["alert_kind"] == "device_recall_or_early_alert"
    assert matched[0]["status"] == "Recall Confirmed"

    # 2. Tracked URL-only table row (NO data-entity-uuid) whose slug AND title change outside
    # overlap_days MUST preserve its resolved URL association across runs without stale RSS leaks.
    url_only_state = tmp_path / "url_only_rename_state.json"
    old_kit_href = "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-url-only-kit"
    new_kit_href = "/medical-devices/medical-device-recalls-and-early-alerts/confirmed-url-only-kit"
    old_kit_url = f"https://www.fda.gov{old_kit_href}"
    new_kit_url = f"https://www.fda.gov{new_kit_href}"
    kit_phase = {"renamed": False}

    def url_only_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages()
        href = new_kit_href if kit_phase["renamed"] else old_kit_href
        title = (
            "Ophthalmic Sterile Kit Recall: Example Corp Removes Affected Lots"
            if kit_phase["renamed"]
            else "Early Alert: Example Corp Ophthalmic Sterile Kit"
        )
        status = "Recall Confirmed" if kit_phase["renamed"] else "Early Alert - FDA Collecting Information"
        pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = (
            "<table><tbody>"
            f"{CAPTURED_FDA_WATCHMAN_ROW}"
            '<tr><td>12/28/2026</td>'
            f'<td><a href="{href}">{title}</a></td>'
            '<td>Ophthalmic Devices</td>'
            f'<td>{status}</td></tr>'
            '<tr><td>01/31/2025</td>'
            '<td><a href="/medical-devices/medical-device-recalls-and-early-alerts/old-item">Old Item</a></td>'
            '<td>General Hospital</td><td>Recall Confirmed</td></tr>'
            "</tbody></table>"
        )
        pages[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            "<item>"
            "<title>Early Alert: Example Corp Ophthalmic Sterile Kit</title>"
            f"<link>{old_kit_url}</link>"
            "<pubDate>Mon, 28 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Ophthalmic kit notice.</description>"
            "</item>"
            "</channel></rss>"
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", url_only_pages)
    _install_fda_opener(monkeypatch)
    u1 = signals.fetch_signals(
        only={"fda_medwatch"},
        since=date(2026, 12, 25),
        state_path=url_only_state,
        now=datetime(2026, 12, 31, 0, 0, tzinfo=UTC),
    )
    assert any(row["url"] == old_kit_url for row in u1["new_or_changed_signals"])

    kit_phase["renamed"] = True
    u2_calls = _install_fda_opener(monkeypatch, redirects={old_kit_url: new_kit_url})
    u2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=url_only_state,
        overlap_days=2,
        now=datetime(2027, 1, 2, 0, 0, tzinfo=UTC),
    )
    assert ("HEAD", old_kit_url) in u2_calls
    assert [row["url"] for row in u2["new_or_changed_signals"]] == [new_kit_url]
    assert u2["new_or_changed_signals"][0]["change_status"] == "changed"
    assert u2["new_or_changed_signals"][0]["status"] == "Recall Confirmed"

    # Repeat run with stale RSS link still pointing to old_kit_url MUST return clean no_change.
    u3 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=url_only_state,
        overlap_days=2,
        now=datetime(2027, 1, 3, 0, 0, tzinfo=UTC),
    )
    assert u3["receipt"]["outcome"] == "no_change"
    assert u3["new_or_changed_signals"] == []
    assert all(row["url"] != old_kit_url for row in u3["signals"])


def test_fda_medwatch_preserves_uuid_when_attribute_drops_and_surfaces_rss_update_without_rollover_flap(
    monkeypatch, tmp_path
):
    iol_href = "/medical-devices/medical-device-recalls-and-early-alerts/early-alert-iol-injector"
    iol_url = f"https://www.fda.gov{iol_href}"
    _install_fda_opener(monkeypatch)

    # 1. Table row losing its optional data-entity-uuid on Run 2 at the same URL MUST preserve
    # the persisted UUID identity and surface Early Alert -> Recall Confirmed as 'changed'.
    drop_uuid_state = tmp_path / "drop_uuid_state.json"
    drop_phase = {"dropped": False}

    def drop_uuid_pages(url, *, timeout=20.0, encoding="utf-8"):
        status = (
            "Recall Confirmed"
            if drop_phase["dropped"]
            else "Early Alert - FDA Collecting Information"
        )
        pages = _healthy_fda_pages(status, iol_href=iol_href)
        if drop_phase["dropped"]:
            pages[signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL] = pages[
                signals.FDA_DEVICE_RECALLS_EARLY_ALERTS_URL
            ].replace('data-entity-uuid="11111111-2222-3333-4444-555555555555" ', "")
        pages[signals.FDA_MEDWATCH_RSS_URL] = (
            "<rss><channel>"
            "<item>"
            "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
            "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
            "<pubDate>Tue, 29 Dec 2026 00:00:00 EST</pubDate>"
            "<description>Cardiology device early alert.</description>"
            "</item>"
            "</channel></rss>"
        )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", drop_uuid_pages)
    d1 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=drop_uuid_state,
        overlap_days=2,
        now=datetime(2027, 1, 15, 0, 0, tzinfo=UTC),
    )
    assert d1["receipt"]["outcome"] == "no_change"

    drop_phase["dropped"] = True
    d2 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=drop_uuid_state,
        overlap_days=2,
        now=datetime(2027, 1, 16, 0, 0, tzinfo=UTC),
    )
    assert [row["url"] for row in d2["new_or_changed_signals"]] == [iol_url]
    assert (
        d2["new_or_changed_signals"][0]["candidate_id"]
        == "fda_medwatch:uuid:11111111-2222-3333-4444-555555555555"
    )
    assert d2["new_or_changed_signals"][0]["change_status"] == "changed"
    assert d2["new_or_changed_signals"][0]["status"] == "Recall Confirmed"

    d3 = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=drop_uuid_state,
        overlap_days=2,
        now=datetime(2027, 1, 17, 0, 0, tzinfo=UTC),
    )
    assert d3["receipt"]["outcome"] == "no_change"

    # 2. Baselined older table row receiving an in-window correlated RSS update (unchanged table
    # row) MUST surface as 'changed', stay 'no_change' on repeat, and NOT flap when RSS rolls over.
    rss_update_state = tmp_path / "rss_update_state.json"
    rss_mode = {"mode": "initial"}

    def rss_update_pages(url, *, timeout=20.0, encoding="utf-8"):
        pages = _healthy_fda_pages("Early Alert - FDA Collecting Information", iol_href=iol_href)
        if rss_mode["mode"] == "initial":
            pages[signals.FDA_MEDWATCH_RSS_URL] = (
                "<rss><channel>"
                "<item>"
                "<title>Toric Intraocular Lens Injector Recall (MedWatch summary)</title>"
                f"<link>{iol_url}</link>"
                "<pubDate>Mon, 28 Dec 2026 00:00:00 EST</pubDate>"
                "<description>Initial MedWatch summary.</description>"
                "</item>"
                "</channel></rss>"
            )
        elif rss_mode["mode"] == "expanded":
            pages[signals.FDA_MEDWATCH_RSS_URL] = (
                "<rss><channel>"
                "<item>"
                "<title>Toric Intraocular Lens Injector Recall: Additional Lots Added</title>"
                f"<link>{iol_url}</link>"
                "<pubDate>Sat, 16 Jan 2027 00:00:00 EST</pubDate>"
                "<description>Expanded lot scope in MedWatch RSS.</description>"
                "</item>"
                "</channel></rss>"
            )
        else:
            pages[signals.FDA_MEDWATCH_RSS_URL] = (
                "<rss><channel>"
                "<item>"
                "<title>Early Alert: Boston Scientific Removes WATCHMAN FLX Left Atrial Appendage Closure Device with Delivery System</title>"
                "<link>https://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/early-alert-boston-scientific-removes-watchman-flx-left-atrial-appendage-closure-device-delivery</link>"
                "<pubDate>Fri, 22 Jan 2027 00:00:00 EST</pubDate>"
                "<description>Cardiology device early alert.</description>"
                "</item>"
                "</channel></rss>"
            )
        return pages[url]

    monkeypatch.setattr(signals, "_http_get", rss_update_pages)
    r_base = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=rss_update_state,
        overlap_days=2,
        now=datetime(2027, 1, 15, 0, 0, tzinfo=UTC),
    )
    assert r_base["receipt"]["outcome"] == "no_change"

    rss_mode["mode"] = "expanded"
    r_exp = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=rss_update_state,
        overlap_days=2,
        now=datetime(2027, 1, 16, 0, 0, tzinfo=UTC),
    )
    assert [row["url"] for row in r_exp["new_or_changed_signals"]] == [iol_url]
    sig = r_exp["new_or_changed_signals"][0]
    assert sig["change_status"] == "changed"
    assert sig["alert_kind"] == "device_recall_or_early_alert"
    assert sig["rss_updated_at"] == "2027-01-16"
    assert sig["rss_update_title"] == "Toric Intraocular Lens Injector Recall: Additional Lots Added"

    # Repeat with same RSS update -> clean no_change
    r_rep = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=rss_update_state,
        overlap_days=2,
        now=datetime(2027, 1, 17, 0, 0, tzinfo=UTC),
    )
    assert r_rep["receipt"]["outcome"] == "no_change"
    assert r_rep["new_or_changed_signals"] == []

    # RSS rollover removing the item -> clean no_change (zero false flap)
    rss_mode["mode"] = "rolled_off"
    r_roll = signals.fetch_signals(
        only={"fda_medwatch"},
        state_path=rss_update_state,
        overlap_days=2,
        now=datetime(2027, 1, 25, 0, 0, tzinfo=UTC),
    )
    assert r_roll["receipt"]["outcome"] == "no_change"
    assert r_roll["new_or_changed_signals"] == []

