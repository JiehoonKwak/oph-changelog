import sqlite3
import subprocess
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from oph_changelog.compile_db import compile_db, delta, populate
from oph_changelog.models import EvidenceItem
from oph_changelog.verify import budget, scan_file, scan_tree, validate, verify_snapshot


def test_reference_catalog(catalog):
    validate(catalog)


@pytest.mark.parametrize(
    "field", ["artifact_id", "artifact_sha256", "claim_spans", "locator", "span_digest"]
)
def test_provenance_is_required(catalog, field):
    data = catalog.evidence["rvo-2026"].model_dump()
    if field == "locator":
        data["claim_spans"][0]["locator"] = "  "
    elif field == "span_digest":
        data["claim_spans"][0].pop("artifact_sha256")
    else:
        del data[field]
    with pytest.raises(
        ValidationError, match="artifact_sha256" if field == "span_digest" else field
    ):
        EvidenceItem.model_validate(data)


def test_verified_assertions_need_matching_support(catalog):
    rule = catalog.assertions["mfds-8"]
    with pytest.raises(ValueError, match="supporting evidence"):
        type(rule).model_validate(rule.model_dump() | {"supporting_evidence_ids": []})
    rule.supporting_evidence_ids = ["rvo-2026"]
    with pytest.raises(ValueError, match="wrong strength"):
        validate(catalog)


def test_digest_cannot_be_borrowed(catalog):
    catalog.evidence["ha"].artifact_id = "mohw-235-revised"
    with pytest.raises(ValueError, match="digest mismatch"):
        validate(catalog)


@pytest.mark.parametrize(
    ("name", "text", "reason"),
    [
        ("article.md", "Eye" + "Wiki.aao.org excerpt", "restricted"),
        ("case.json", "900101" + "-" + "1234567", "RRN"),
        ("case.md", "환자명" + ": test", "private"),
        ("o" + "ph-" + "personal/notes.md", "notes", "private path"),
        ("synced" + "/design/file.md", "notes", "private path"),
        ("scan.txt", "%PDF-1.7", "raw binary"),
        ("copy.hwp", "body", "raw binary"),
        ("copy.pdf", "body", "raw binary"),
        ("copy.xlsx", "body", "raw binary"),
        ("copy.zip", "body", "raw binary"),
        ("article.md", "KOGL" + "-4 " + "full_text", "restricted"),
    ],
)
def test_public_boundary(name, text, reason):
    with pytest.raises(ValueError, match=reason):
        scan_file(Path(name), text.encode())


def test_restricted_claim_spans_are_metadata_only(catalog):
    catalog.evidence["denial-atrophy"].claim_spans[
        0
    ].quote_or_value = "원문을 붙여 넣은 경우"
    with pytest.raises(ValueError, match="restricted full text"):
        validate(catalog)


def test_index_is_checked_independently(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    git("init", "-q")
    file = tmp_path / "article.md"
    file.write_text("Eye" + "Wiki body")
    git("add", "article.md")
    file.write_text("clean")
    with pytest.raises(ValueError, match="private or restricted"):
        scan_tree(tmp_path)


def test_endpoints_are_inclusive(catalog):
    catalog.assertions["rvo-2024"].valid_to = date(2026, 11, 1)
    with pytest.raises(ValueError, match="overlapping"):
        validate(catalog)


def test_missing_fee_dates(catalog):
    fee = catalog.fees[0]
    row = fee.model_dump()
    del row["effective_from"]
    with pytest.raises(ValidationError, match="effective_from"):
        type(fee).model_validate(row)
    catalog.fees.append(fee)
    with pytest.raises(ValueError, match="overlapping"):
        validate(catalog)


def test_followup_is_not_a_second_event(catalog):
    duplicate = catalog.events["mohw-notice-2026-261"].model_copy(
        update={"event_id": "followup-12448"}
    )
    catalog.events[duplicate.event_id] = duplicate
    catalog.artifacts["hira-bbs-12448-drg-zip"].event_id = duplicate.event_id
    with pytest.raises(ValueError, match="duplicate or miskeyed"):
        validate(catalog)


def test_revision_is_per_file(catalog):
    catalog.artifacts["mohw-235-annex"].attachment_version = 2
    with pytest.raises(ValueError, match="attachment version"):
        validate(catalog)


def test_carry_over_is_not_a_new_restriction(catalog):
    catalog.evidence["namd-2026"].change_kind = "substantive_change"
    with pytest.raises(ValueError, match="clause diff"):
        validate(catalog)


def test_upstream_500_cannot_replace_good_snapshot(catalog, tmp_path):
    target = tmp_path / "oph.db"
    compile_db(catalog, target)
    original = target.read_bytes()
    source = catalog.sources["hira"]
    failure = source.after_attempt(
        source.last_attempt_at + timedelta(days=1), status_code=500
    )
    assert failure.last_success_at == source.last_success_at
    assert failure.status == "upstream-failure"
    catalog.sources["hira"] = failure
    with pytest.raises(ValueError, match="upstream-failure"):
        compile_db(catalog, target)
    assert target.read_bytes() == original


def test_abort_actual_oversize_plan():
    budget(50_000)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE entities(id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO entities VALUES (?)", ((i,) for i in range(50001)))
        with pytest.raises(ValueError, match="D1 budget exceeded: 50001"):
            delta(db)


def test_link_to_treatment_version_is_mandatory(catalog):
    catalog.assertions["dme-2022"].linked_precedent_ids = []
    with pytest.raises(ValueError, match="treatment-date"):
        validate(catalog)


def test_no_blanket_reimbursement(catalog):
    catalog.assertions["dme-2026"].summary_ko = "300 μm 이상이면 급여 가능"
    with pytest.raises(ValueError, match="unconditional coverage"):
        validate(catalog)


def test_denial_recall(catalog):
    catalog.assertions["dme-2026"].linked_precedent_ids = []
    with pytest.raises(ValueError, match="recall failure: denial"):
        validate(catalog)


def test_daily_fee_recall_even_if_payers_balance(catalog):
    fee = next(
        f
        for f in catalog.fees
        if f.code == "C05100"
        and f.facility_tier == "의원"
        and f.copay_rate_pct == 20
        and f.stay_days == 1
        and f.time_modifier == "기본"
    )
    fee.total_krw += 590
    fee.insurer_krw += 590
    with pytest.raises(ValueError, match="recall failure: C05100"):
        validate(catalog)


def test_reject_out_of_scope_d1_writes(catalog):
    catalog.fees[0].code = "X12345"
    with (
        closing(sqlite3.connect(":memory:")) as db,
        pytest.raises(ValueError, match="outside ophthalmology"),
    ):
        populate(db, catalog)


def test_detect_snapshot_contamination(tmp_path, snapshot):
    path = tmp_path / "copy.db"
    path.write_bytes(snapshot.read_bytes())
    path.with_suffix(".sha256").write_bytes(
        snapshot.with_suffix(".sha256").read_bytes()
    )
    verify_snapshot(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE notes(body TEXT)")
    with pytest.raises(ValueError, match="snapshot modified"):
        verify_snapshot(path)
