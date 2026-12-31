import sqlite3
import subprocess
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook
from pydantic import ValidationError

from oph_changelog.cli import _parser
from oph_changelog.compile_db import compile_db, delta, populate
from oph_changelog.models import EvidenceItem
from oph_changelog.verify import (
    budget,
    recheck_attachments,
    scan_file,
    scan_tree,
    validate,
    verify_snapshot,
)


def test_reference_catalog(catalog):
    validate(catalog)


def test_future_notice_cannot_be_shown_as_in_force(catalog):
    notice = catalog.events["mohw-notice-2026-281"]
    notice.lifecycle_dates.effective_from = date.max
    notice.lifecycle_stage = "effective_current"
    with pytest.raises(ValueError, match="not yet in force"):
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


def test_repeated_recheck_keeps_every_requested_attachment():
    args = _parser().parse_args(
        ["verify", "--recheck", "first", "second", "--recheck", "third"]
    )
    assert args.recheck == ["first", "second", "third"]


def test_download_recheck_detects_a_wrong_attachment_even_with_a_good_digest(
    catalog, monkeypatch
):
    notice = catalog.artifacts["mohw-222-comparison"]
    raw = b"\xff\r\n\x00\n"
    notice.sha256 = sha256(raw).hexdigest()
    correct = notice.source_url

    def download(argv, **kwargs):
        data = raw if correct.encode() in kwargs["input"] else b"unrelated Q&A"
        return subprocess.CompletedProcess(argv, 0, stdout=data + b"\n200")

    monkeypatch.setattr(subprocess, "run", download)
    recheck_attachments(catalog, [notice.artifact_id])
    notice.source_url = catalog.artifacts["mohw-222-annex"].source_url
    with pytest.raises(
        ValueError, match="mohw-222-comparison: download digest mismatch"
    ):
        recheck_attachments(catalog, [notice.artifact_id])


def test_material_recheck_rejects_the_wrong_column_in_a_matching_file(catalog, monkeypatch):
    book = Workbook()
    sheet = book.active
    sheet.title = "별지1. 본인일부부담"
    sheet["H5"], sheet["I5"] = 550000, 561000
    sheet["I6"], sheet["I7"], sheet["I8"] = 561000, 550000, 561000
    data = BytesIO()
    book.save(data)
    raw = data.getvalue()
    monkeypatch.setattr("oph_changelog.verify.fetch_bytes", lambda url, *, timeout: raw)

    item = catalog.evidence["ex-press-transition"]
    notice = catalog.artifacts[item.artifact_id]
    notice.sha256 = item.artifact_sha256 = sha256(raw).hexdigest()
    span = item.claim_spans[0]
    item.claim_spans = [span]
    span.artifact_sha256 = notice.sha256
    span.locator, span.quote_or_value = f"{sheet.title}!I5", 561000
    recheck_attachments(catalog, [item.artifact_id])

    span.locator = f"{sheet.title}!H5"
    with pytest.raises(ValueError, match=r"ex-press-transition.*!H5"):
        recheck_attachments(catalog, [item.artifact_id])

    # Contiguous identical values can share a locator. A different middle cell
    # must fail even when the first and last values match.
    span.locator = f"{sheet.title}!I5:I6"
    recheck_attachments(catalog, [item.artifact_id])
    span.locator = f"{sheet.title}!I5:I8"
    with pytest.raises(ValueError, match=r"ex-press-transition.*!I7"):
        recheck_attachments(catalog, [item.artifact_id])
    span.locator = f"{sheet.title}!I6:I5"
    with pytest.raises(ValueError, match=r"ex-press-transition.*!I6:I5"):
        recheck_attachments(catalog, [item.artifact_id])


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


def test_lockfile_package_digest_is_not_an_identifier_exemption():
    digits = "900101" + "1234567"
    segment = "a" * 10 + digits + "b" * 37
    url = f"https://files.pythonhosted.org/packages/12/ab/{segment}/demo.whl"
    scan_file(Path("uv.lock"), f'{{ url = "{url}" }}'.encode())
    for unsafe in (url + digits, url.replace("pythonhosted.org", "example.org"), digits):
        with pytest.raises(ValueError, match="RRN"):
            scan_file(Path("uv.lock"), f'{{ url = "{unsafe}" }}'.encode())
    with pytest.raises(ValueError, match="RRN"):
        scan_file(Path("notes.txt"), url.encode())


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


def test_upstream_500_retains_snapshot_and_reports_failure(clean_catalog, tmp_path):
    catalog = clean_catalog
    prior = tmp_path / "prior.db"
    target = tmp_path / "oph.db"
    compile_db(catalog, prior)
    compile_db(catalog, target)
    source = catalog.sources["mohw"]
    failure = source.after_attempt(
        source.last_attempt_at + timedelta(days=1), status_code=500
    )
    assert failure.last_success_at == source.last_success_at
    assert failure.status == "upstream-failure"
    # A failed crawl cannot be disguised as "ok" when last_attempt_at > last_success_at
    with pytest.raises(ValidationError, match="inconsistent freshness"):
        type(source).model_validate(failure.model_dump() | {"status": "ok"})
    # Publishing a failed source with no baseline snapshot at all MUST fail
    catalog.sources["mohw"] = failure
    with pytest.raises(ValueError, match="requires a previous snapshot"):
        compile_db(catalog, tmp_path / "fresh.db")
    # Publishing source freshness failure against existing target (no --previous) retains snapshot
    compile_db(catalog, target)
    before_bytes = target.read_bytes()
    dropped_no_prev = catalog.assertions.pop("dme-2023-184")
    with pytest.raises(ValueError, match="failed source cannot modify retained clinical snapshot"):
        compile_db(catalog, target)
    assert target.read_bytes() == before_bytes
    catalog.assertions["dme-2023-184"] = dropped_no_prev
    # Publishing source freshness failure with intact clinical records and explicit --previous succeeds
    plan = compile_db(catalog, target, previous=prior)
    assert plan.count == 1
    with closing(sqlite3.connect(target)) as db:
        row = db.execute(
            "SELECT status, last_success_at, last_attempt_at FROM sources WHERE source_id='mohw'"
        ).fetchone()
    assert row[0] == "upstream-failure"
    assert datetime.fromisoformat(row[1]) == source.last_success_at
    assert datetime.fromisoformat(row[2]) == failure.last_attempt_at
    # Dropping a previously verified clinical record under a failed source MUST fail
    before_bytes = target.read_bytes()
    dropped = catalog.assertions.pop("dme-2023-184")
    with pytest.raises(ValueError, match="failed source cannot modify retained clinical snapshot"):
        compile_db(catalog, target, previous=prior)
    assert target.read_bytes() == before_bytes
    catalog.assertions["dme-2023-184"] = dropped
    # Removing a dependent claim span under a failed source MUST fail
    removed_span = catalog.evidence["dme-2023-184"].claim_spans.pop()
    with pytest.raises(ValueError, match="claim_spans"):
        compile_db(catalog, target, previous=prior)
    assert target.read_bytes() == before_bytes
    catalog.evidence["dme-2023-184"].claim_spans.append(removed_span)
    # Removing a checked artifact link under a failed source MUST fail
    gap = catalog.assertions["cosopt-current-gap"]
    orig_checked = list(gap.checked_artifact_ids)
    gap.checked_artifact_ids = [a for a in orig_checked if a != "list-2024-177"]
    with pytest.raises(ValueError, match="checked_artifacts"):
        compile_db(catalog, target, previous=prior)
    assert target.read_bytes() == before_bytes
    gap.checked_artifact_ids = orig_checked
    # Sneaking in an artifact newer than last_success_at is also rejected
    catalog.artifacts["mohw-222-annex"].retrieved_at = failure.last_attempt_at
    with pytest.raises(ValueError, match="artifact newer than successful fetch"):
        compile_db(catalog, target, previous=prior)
    assert target.read_bytes() == before_bytes


def test_strabismus_2010_cutoff_does_not_leak_2015_denial(snapshot):
    from oph_changelog.compile_db import as_of

    with closing(sqlite3.connect(snapshot)) as db:
        early = as_of(
            db,
            date(2010, 1, 1),
            entity_id="disease:strabismus",
            known_at=date(2010, 1, 1),
        )
        assert [r["assertion_id"] for r in early["assertions"]] == [
            "strabismus-surgery-criteria"
        ]
        assert "인정하지 않았다" not in early["assertions"][0]["summary_ko"]
        assert not any(
            e["role"] == "precedent" for e in early["assertions"][0]["evidence"]
        )
        later = as_of(
            db,
            date(2020, 2, 5),
            entity_id="disease:strabismus",
            known_at=date(2020, 2, 5),
        )
        precedents = {
            rule["assertion_id"]: [
                e["evidence_id"] for e in rule["evidence"] if e["role"] == "precedent"
            ]
            for rule in later["assertions"]
        }
        assert precedents["strabismus-surgery-criteria"] == [
            "strabismus-head-tilt-denial"
        ]
        assert precedents["orbit-mri-strabismus-229"] == []


def test_verified_assertion_cannot_postdate_all_supporting_publications(catalog):
    catalog.assertions["cataract-iol-2026"].observed_at = date(2026, 12, 28)
    with pytest.raises(ValueError, match="postdates all supporting publications"):
        validate(catalog)


def test_june_2026_cutoff_returns_2026_iol_and_omidenepag_oht(snapshot):
    from oph_changelog.compile_db import as_of

    with closing(sqlite3.connect(snapshot)) as db:
        cat = as_of(
            db,
            date(2026, 6, 1),
            entity_id="disease:cataract",
            known_at=date(2026, 6, 1),
        )
        cat_ids = {a["assertion_id"] for a in cat["assertions"]}
        assert "cataract-iol-2026" in cat_ids
        assert "cataract-iol-2027" not in cat_ids

        oht = as_of(
            db,
            date(2026, 11, 5),
            entity_id="disease:ocular_hypertension",
        )
        oht_ids = {a["assertion_id"] for a in oht["assertions"]}
        assert "omidenepag-oht" in oht_ids


def test_d1_replays_history_even_when_the_latest_code_sorts_first(tmp_path):
    previous = tmp_path / "live.db"
    schema = (
        "CREATE TABLE evidence(id TEXT PRIMARY KEY, prior TEXT REFERENCES evidence)"
        " WITHOUT ROWID"
    )
    with closing(sqlite3.connect(previous)) as live:
        live.execute(schema)
        live.execute(
            "INSERT INTO evidence VALUES ('start',NULL),('deleted','start'),"
            "('before','deleted')"
        )
        live.commit()
    with closing(sqlite3.connect(":memory:", uri=True)) as current:
        current.execute(schema)
        current.execute(
            "INSERT INTO evidence VALUES ('start',NULL),('new','start'),('after','new')"
        )
        current.commit()
        plan = delta(current, previous)
        with closing(sqlite3.connect(previous)) as live:
            live.execute("PRAGMA foreign_keys=ON")
            live.executescript(plan.sql())
        assert not delta(current, previous).sql()


def test_live_indexes_count_when_a_fresh_snapshot_needs_fewer_writes(
    tmp_path, monkeypatch
):
    previous = tmp_path / "live.db"
    table = "CREATE TABLE fees(code TEXT, day INTEGER, PRIMARY KEY(code, day))"
    with closing(sqlite3.connect(previous)) as live:
        live.execute(table)
        live.execute("CREATE INDEX by_day ON fees(day)")
    with closing(sqlite3.connect(":memory:", uri=True)) as current:
        current.execute(table + " WITHOUT ROWID")
        current.execute("INSERT INTO fees VALUES ('C05100', 1), ('C05101', 1)")
        current.commit()
        # The two rows need two writes in a new clustered table but six in the live layout.
        monkeypatch.setattr("oph_changelog.verify.MAX_WRITES", 5)
        with pytest.raises(ValueError, match="D1 budget exceeded: 6"):
            delta(current, previous)
        assert delta(current).estimated_writes == 2


def test_d1_budget_includes_schema_even_without_row_changes(tmp_path, monkeypatch):
    previous = tmp_path / "before.db"
    with closing(sqlite3.connect(previous)) as live:
        live.execute("CREATE TABLE fees(code TEXT PRIMARY KEY) WITHOUT ROWID")
    with closing(sqlite3.connect(":memory:", uri=True)) as current:
        current.execute(
            "CREATE TABLE fees(code TEXT PRIMARY KEY, start TEXT, end TEXT) WITHOUT ROWID"
        )
        monkeypatch.setattr("oph_changelog.verify.MAX_WRITES", 1)
        with pytest.raises(ValueError, match="D1 budget exceeded: 2"):
            delta(current, previous)
        current.execute("CREATE INDEX by_start ON fees(start)")
        with pytest.raises(ValueError, match="D1 budget exceeded: 3"):
            delta(current)


def test_d1_daily_budget_prevents_two_small_deploys_exceeding_the_limit(tmp_path):
    # Each deployment fits alone. A second sync on the same UTC day must fail
    # before changing content, including when the limit is reached exactly.
    previous = tmp_path / "live.db"
    table = "CREATE TABLE fees(code TEXT PRIMARY KEY) WITHOUT ROWID"
    with (
        closing(sqlite3.connect(previous)) as live,
        closing(sqlite3.connect(":memory:", uri=True, isolation_level=None)) as current,
    ):
        live.execute(table)
        current.execute(table)
        current.execute("INSERT INTO fees VALUES ('A')")
        plan = delta(current, previous)
        live.executescript(plan.reservation_sql() + plan.sql())
        assert live.execute("SELECT writes FROM oph_sync_budget").fetchone() == (4,)
        assert delta(current, previous).reservation_sql() == ""

        current.execute("INSERT INTO fees VALUES ('B')")
        plan = delta(current, previous)
        live.execute("UPDATE oph_sync_budget SET writes=49998")
        with pytest.raises(sqlite3.IntegrityError, match="daily_write_limit"):
            live.executescript(plan.reservation_sql() + plan.sql())
        assert live.execute("SELECT code FROM fees").fetchall() == [("A",)]

        live.execute("UPDATE oph_sync_budget SET utc_day=date('now','-1 day')")
        live.executescript(plan.reservation_sql() + plan.sql())
        assert live.execute(
            "SELECT writes FROM oph_sync_budget ORDER BY utc_day"
        ).fetchall() == [(49998,), (2,)]
        assert not delta(current, previous).sql()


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
        and f.effective_from == date(2027, 1, 1)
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
