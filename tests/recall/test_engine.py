import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import duckdb
import pytest

from oph_changelog.compile_db import as_of, delta, populate, readonly
from oph_changelog.parsers.hira_hwp import parse_hwp
from oph_changelog.personal_overlay import personal_query
from oph_changelog.verify import check_cache, verify_snapshot

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "synced/raw-cache"
A2 = "drug:aflibercept_2mg"


@pytest.fixture
def db(snapshot):
    with closing(readonly(snapshot)) as connection:
        yield connection


def a2_coverage(rows):
    (label,) = [a for a in rows if a["track"] == "mfds_label"]
    (coverage,) = [a for a in rows if a["track"] == "hira_coverage"]
    assert label["status"] == "verified"
    return coverage


def test_rvo_versions_and_separate_tracks(db):
    def rvo(day):
        result = as_of(
            db, date.fromisoformat(day), entity_id=A2, indication="disease:rvo"
        )
        return a2_coverage(result["assertions"])

    before = rvo("2026-10-15")
    after = rvo("2026-11-05")
    assert "BRVO" in before["summary_ko"] and "CRVO" not in before["summary_ko"]
    assert "CRVO" in after["summary_ko"]
    assert any(
        item["change_kind"] == "substantive_change"
        and item["structured_payload"].get("per_eye_max") == 5
        for item in after["evidence"]
    )
    assert rvo("2026-10-31") == before and rvo("2026-11-01") == after
    forecast_rows = as_of(
        db,
        date(2026, 11, 5),
        known_at=date(2026, 10, 15),
        entity_id=A2,
        indication="disease:rvo",
    )["assertions"]
    forecast = a2_coverage(forecast_rows)
    assert forecast["valid_to"] is None and forecast["assertion_id"] == "rvo-2024"
    eight = as_of(
        db,
        date(2026, 11, 5),
        entity_id="drug:aflibercept_8mg",
        indication="disease:rvo",
    )
    assert {(x["track"], x["status"]) for x in eight["assertions"]} == {
        ("mfds_label", "verified"),
        ("hira_coverage", "unverified_gap"),
    }
    assert any(
        x["checked_artifacts"] and x["gap_flags"] == ["label_without_reimbursement"]
        for x in eight["assertions"]
    )
    earlier = as_of(db, date(2026, 2, 25), entity_id="drug:aflibercept_8mg")[
        "assertions"
    ]
    assert {(a["track"], a["indication_entity_id"], a["status"]) for a in earlier} == {
        ("mfds_label", "disease:namd", "verified"),
        ("mfds_label", "disease:dme", "verified"),
        ("hira_coverage", "disease:namd", "unverified_gap"),
        ("hira_coverage", "disease:dme", "unverified_gap"),
        ("hira_coverage", "proc:intravitreal_injection", "verified"),
    }
    assert not as_of(
        db,
        date(2026, 2, 25),
        entity_id="drug:aflibercept_8mg",
        indication="disease:rvo",
    )["assertions"]
    (avastin,) = as_of(db, date(2026, 11, 5), entity_id="drug:bevacizumab")[
        "assertions"
    ]
    assert avastin["status"] == "institution_specific"
    namd_rows = as_of(db, date(2026, 11, 5), entity_id=A2, indication="disease:namd")[
        "assertions"
    ]
    namd = a2_coverage(namd_rows)
    assert namd["evidence"][0]["change_kind"] == "carry_forward"


def test_eylea_8mg_coverage_is_form_specific(db):
    def coverage(entity, day):
        rows = as_of(db, day, entity_id=entity)["assertions"]
        criteria = [a for a in rows if a["track"] == "hira_coverage"]
        by_scope = {a["indication_entity_id"]: a for a in criteria}
        assert len(by_scope) == len(criteria)
        return by_scope

    vial = "drug:aflibercept_8mg_vial"
    assert not coverage(vial, date(2024, 9, 30))
    first = coverage(vial, date(2024, 10, 1))
    price = first.pop("proc:intravitreal_injection")
    assert price["qualifiers"] == {"claim_code": "641106231"}
    assert price["evidence"][0]["structured_payload"]["listed_ceiling_krw"] == 795000
    assert first.keys() == {"disease:namd", "disease:dme"}
    for rule in first.values():
        assert rule["status"] == "verified"
        assert {e["artifact_id"] for e in rule["evidence"]} == {
            "mohw-2024-186",
            "mohw-186-vial-basis",
            "mohw-189-notice",
            "list-2024-189",
        }
    assert (
        coverage(vial, date(2026, 11, 1))["disease:rvo"]["status"] == "unverified_gap"
    )
    pfs = "drug:aflibercept_8mg"
    assert not coverage(pfs, date(2025, 12, 31))
    listed = coverage(pfs, date(2026, 1, 1))
    price = listed.pop("proc:intravitreal_injection")
    assert price["qualifiers"] == {"claim_code": "641106241"}
    assert price["evidence"][0]["structured_payload"]["listed_ceiling_krw"] == 795000
    assert listed.keys() == first.keys()
    assert all(a["status"] == "unverified_gap" for a in listed.values())


def test_revisions_and_search(db):
    rows = db.execute(
        "SELECT attachment_version,sha256 FROM artifacts WHERE event_id='mohw-notice-2024-235' AND attachment_version>1"
    ).fetchall()
    assert {v for v, _ in rows} == {2, 3} and len({h for _, h in rows}) == 2
    key = "drug:sodium_hyaluronate_eyedrop"
    assert (key,) in db.execute(
        "SELECT entity_id FROM search WHERE search MATCH '히알루론산'"
    ).fetchall()
    rules = {
        r["assertion_id"]: r
        for r in as_of(db, date(2024, 12, 1), entity_id=key)["assertions"]
    }
    assert rules.keys() == {"ha-dry-eye", "ha-multidose"}
    assert rules["ha-multidose"]["qualifiers"] == {"form": "multidose"}
    rule = rules["ha-dry-eye"]
    assert any(
        e["structured_payload"].get("tubes_per_day") == 6 for e in rule["evidence"]
    )
    assert "쇼그렌" in rule["summary_ko"]


def test_dme_knowledge_and_treatment_clocks(db):
    def dme(day, known=None):
        rows = as_of(db, day, entity_id=A2, indication="disease:dme", known_at=known)[
            "assertions"
        ]
        return a2_coverage(rows)

    treatment = date(2022, 8, 19)
    historical = dme(treatment, date(2024, 8, 29))
    assert not historical["gap_flags"]
    assert all(e["role"] == "support" for e in historical["evidence"])
    assert "HbA1c" not in dme(date(2024, 6, 30))["summary_ko"]
    assert "HbA1c" in dme(date(2024, 7, 1))["summary_ko"]
    # The June 28 distribution predates both corrected attachments.
    july = date(2024, 7, 1)
    assert "HbA1c" not in dme(july, date(2024, 6, 27))["summary_ko"]
    issued = dme(july, date(2024, 6, 28))
    assert "HbA1c" in issued["summary_ko"]
    assert [e["published_at"] for e in issued["evidence"]] == ["2024-06-28"]
    for day in (
        date(2023, 10, 1),
        date(2024, 4, 1),
        date(2024, 5, 1),
        date(2024, 10, 1),
        date(2024, 12, 1),
        date(2026, 11, 1),
    ):
        warnings = " ".join(dme(day, day)["pitfall_warnings"])
        assert "위축" in warnings
        assert ("HbA1c" in warnings) == (day >= date(2024, 7, 1))
    for day in (treatment, date(2024, 7, 23), date(2024, 8, 30), date(2027, 1, 1)):
        result = dme(day)
        assert result["gap_flags"] == ["precedent_denial_despite_cutoff"]
        (precedent,) = [e for e in result["evidence"] if e["role"] == "precedent"]
        assert precedent["event_id"] == "hira-case-2024-08-30-dme-aflibercept"
        facts = precedent["structured_payload"]
        assert (facts["outcome"], facts["crt_um"], facts["rationale"]) == (
            "denied",
            725,
            "severe_macular_atrophy",
        )
        assert precedent["locators"] and len(precedent["sha256"]) == 64


def test_visible_approval_does_not_reveal_later_denial(db):
    # A second, earlier case stays visible when the later denial is unpublished.
    with closing(sqlite3.connect(":memory:")) as sample:
        db.backup(sample)
        sample.execute(
            """INSERT INTO evidence
            SELECT 'earlier-case', 'mohw-111', artifact_sha256, layer, clause_path,
                   change_kind, NULL, json_set(structured_payload, '$.outcome', 'approved')
            FROM evidence WHERE evidence_id='denial-atrophy'"""
        )
        sample.execute(
            "INSERT INTO assertion_evidence VALUES ('dme-2022','earlier-case','precedent')"
        )
        rows = as_of(
            sample, date(2022, 8, 19), entity_id=A2, indication="disease:dme",
            known_at=date(2024, 8, 29),
        )["assertions"]
        rule = a2_coverage(rows)
        assert [e["evidence_id"] for e in rule["evidence"] if e["role"] == "precedent"] == ["earlier-case"]
        assert not rule["gap_flags"]


def test_drg_payers_and_effective_dates(db, snapshot):
    def clinic(day, known=None):
        return as_of(db, day, entity_id="drg:c05100", facility="의원", known_at=known)[
            "fees"
        ]

    assert not clinic(date(2021, 12, 31)) and not clinic(date(2028, 1, 1))
    assert not clinic(date(2022, 1, 1), date(2021, 12, 29))
    (first,) = clinic(date(2022, 1, 1), date(2021, 12, 30))
    assert first["total_krw"] == 1090420
    assert first["sheet_cell_locator"].endswith("의원!C3:C5")
    assert clinic(date(2024, 7, 1)) == clinic(date(2024, 6, 30))
    assert not clinic(date(2025, 1, 1), date(2025, 1, 14))
    (late,) = clinic(date(2025, 1, 1), date(2025, 1, 15))
    assert (late["total_krw"], late["insurer_krw"], late["patient_krw"]) == (
        1126810,
        902190,
        224620,
    )
    assert not clinic(date(2026, 1, 1), date(2025, 12, 23))
    (current,) = clinic(date(2026, 12, 31), date(2025, 12, 24))
    assert (current["total_krw"], current["insurer_krw"], current["patient_krw"]) == (
        1140970,
        913520,
        227450,
    )
    assert current["event_id"] == "mohw-notice-2025-208"
    assert not clinic(date(2027, 1, 1), date(2026, 12, 27))
    (f,) = clinic(date(2027, 1, 1))
    assert (
        f["total_krw"],
        f["insurer_krw"],
        f["patient_krw"],
        f["difference_krw"],
    ) == (1037190, 830220, 206970, -590)
    assert f["event_id"] == "mohw-notice-2026-261"
    assert "순이익" in f["exclusions"]
    assert f["sheet_cell_locator"].endswith("의원!G3:G5")
    with duckdb.connect() as con:
        rows = con.execute(
            """SELECT effective_from,code,count(*),min(stay_days),max(stay_days),sum(total_krw-insurer_krw-patient_krw)
           FROM read_parquet(?) WHERE insurer_calculation IS NULL
           GROUP BY effective_from,code ORDER BY effective_from,code""",
            [str(snapshot.parent / "parquet/fees.parquet")],
        ).fetchall()
        assert rows == [
            (f"{year}-01-01", code, count, 1, 30, 0)
            for year, count in [
                (2022, 1200),
                (2023, 1170),  # HIRA #10050 omits one 30-day schedule per code.
                (2024, 1200),
                (2025, 1500),
                (2026, 1500),
                (2027, 1500),
            ]
            for code in ("C05100", "C05101")
        ]


def test_missing_2023_night_rows_only_appear_with_the_dated_hira_lookup(db, snapshot):
    with duckdb.connect() as con:
        assert con.execute(
            """SELECT code,count(distinct stay_days),min(stay_days),max(stay_days),
                sum(abs(total_krw-insurer_krw-patient_krw))
            FROM read_parquet(?) WHERE insurer_calculation = 'total_krw - patient_krw'
            GROUP BY code ORDER BY code""",
            [str(snapshot.parent / "parquet/fees.parquet")],
        ).fetchall() == [("C05100", 30, 1, 30, 0), ("C05101", 30, 1, 30, 0)]

    for code, stay, total, patient in [
        ("C05100", 1, 1500140, 299220),
        ("C05101", 1, 1659730, 324410),
        ("C05100", 30, 5838420, 1274490),
        ("C05101", 30, 5998000, 1299680),
    ]:
        filters = {
            "entity_id": "drg:" + code.lower(), "facility": "종합병원", "stay_days": stay,
            "modifier": "야간공휴", "copay": 20,
        }
        day = date(2023, 6, 1)
        assert not as_of(db, day, known_at=date(2026, 12, 28), **filters)["fees"]
        (fee,) = as_of(db, day, known_at=date(2026, 12, 29), **filters)["fees"]
        assert (fee["total_krw"], fee["patient_krw"], fee["insurer_krw"]) == (
            total, patient, total - patient,
        )
        assert fee["insurer_calculation"] == "total_krw - patient_krw"
        assert fee["nominal_krw"] is fee["points_locator"] is None
        assert f"&ipatDdcnt={stay}&" in fee["source_url"]
        assert fee["event_id"] == "mohw-notice-2022-293"


def test_rare_disease_drg_uses_admission_day_for_copay_cut(db):
    def admission(day, rate, known=None):
        return as_of(
            db,
            day,
            entity_id="drg:c05100",
            facility="의원",
            stay_days=2,
            copay=rate,
            known_at=known,
        )["fees"]

    # MOHW 2026-243 Q17 overrides the end date printed in the January workbook.
    before = date(2026, 11, 29)
    (provisional,) = admission(date(2026, 12, 1), 10, before)
    assert provisional["effective_to"] == "2026-12-31"
    assert provisional["end_observed_at"] is provisional["scheduled_to"] is None
    assert not admission(date(2027, 1, 1), 10, before)
    assert not admission(date(2026, 12, 1), 10, date(2026, 11, 30))
    assert admission(date(2026, 11, 30), 10)
    assert not admission(date(2026, 12, 1), 10)
    assert not admission(date(2026, 12, 31), 7)
    assert admission(date(2027, 1, 1), 7)


def test_d1_preserves_predecessor_order_when_syncing_to_existing_schema(
    snapshot, tmp_path, db
):
    empty = tmp_path / "empty.db"
    with closing(sqlite3.connect(empty, uri=True)) as mirror:
        mirror.execute("PRAGMA synchronous=OFF")
        mirror.executescript(
            "PRAGMA foreign_keys=ON;" + (snapshot.parent / "d1-schema.sql").read_text()
        )
        mirror.executescript(delta(db, empty, retention_baseline=snapshot).sql())
        assert delta(mirror, snapshot).count == 0


def test_d1_replay_and_incremental_changes(catalog, snapshot):
    with closing(sqlite3.connect(":memory:", uri=True)) as mirror:
        mirror.executescript(
            "PRAGMA foreign_keys=ON;" + (snapshot.parent / "d1-schema.sql").read_text()
        )
        mirror.executescript((snapshot.parent / "d1.sql").read_text())
        assert mirror.execute("PRAGMA foreign_key_check").fetchall() == []
        assert delta(mirror, snapshot).count == 0
        catalog.entities[A2].names.aliases_en.append("A scientist's test")
        catalog.entities[A2].names.ko = "테스트"
        with closing(sqlite3.connect(":memory:", uri=True)) as candidate:
            populate(candidate, catalog)
            plan = delta(candidate, snapshot)
            assert len(plan.upserts) == 2 and not plan.deletes
            mirror.executescript(plan.sql())
            assert mirror.execute(
                "SELECT ko FROM entities WHERE entity_id=?", (A2,)
            ).fetchone() == ("테스트",)
            assert mirror.execute(
                "SELECT count(*) FROM aliases WHERE name=?", ("A scientist's test",)
            ).fetchone() == (1,)


def test_external_markdown_never_changes_public_snapshot(tmp_path, snapshot):
    notes = tmp_path / "notes"
    notes.mkdir()
    marker = "local-only-unique-marker"
    (notes / "test.md").write_text(f"---\nentity_id: {A2}\n---\n{marker}")
    (notes / "other.md").write_text("---\nentity_id: disease:rvo\n---\nUnrelated")
    original = snapshot.read_bytes()
    result = personal_query(
        notes,
        date(2026, 11, 5),
        entity_id=A2,
        indication="disease:rvo",
        database=snapshot,
    )
    assert a2_coverage(result["assertions"])["assertion_id"] == "rvo-2026"
    assert [x["body"] for x in result["notes"]] == [marker]
    verify_snapshot(snapshot)
    assert original == snapshot.read_bytes() and marker.encode() not in original
    assert sorted(p.name for p in notes.iterdir()) == ["other.md", "test.md"]
    (notes / "bad.md").write_text("---\nentity_id: drug:unknown\n---\ntext")
    with pytest.raises(ValueError, match="invalid note entity"):
        personal_query(notes, date(2026, 11, 5), database=snapshot)


@pytest.mark.raw_cache
def test_evidence_cache_matches(catalog):
    check_cache(catalog, ROOT)
    manifest = json.loads((ROOT / "tests/fixtures/provenance.json").read_text())
    assert set(manifest.values()) == set(catalog.artifacts)
    for path, key in manifest.items():
        if (
            path.startswith("extra-hwp/")
            and (CACHE / path).exists()
            and "qa" not in path
        ):
            (item,) = parse_hwp(CACHE / path, drug="Aflibercept")
            (facts,) = [
                e
                for e in catalog.evidence.values()
                if e.artifact_id == key
                and A2 in e.entity_ids
                and e.structured_payload.scope == "dme"
            ]
            assert facts.clause_path == item.locator + "/나."
            assert ("10%" in item.clauses.get("나./1)/가)", "")) == (
                facts.structured_payload.hba1c_max_pct == 10
            )


@pytest.mark.raw_cache
def test_mfds_change_is_dated_from_approval_not_filing(catalog):
    approved = catalog.events["mfds-review-20260000172"].lifecycle_dates.effective_from
    assert approved == date(2026, 2, 26)
    report = CACHE / "mfds.pdf"
    if report.is_file():
        from pypdf import PdfReader

        pdf = PdfReader(report)
        assert "변경허가일자2026.02.26" in "".join(pdf.pages[0].extract_text().split())
        assert "망막정맥폐쇄성황반부종" in "".join(pdf.pages[1].extract_text().split())


def test_biosimilar_class_is_qualified(db):
    result = as_of(db, date(2026, 11, 5), entity_id="drug:aflibercept_biosimilar_2mg")
    (rule,) = result["assertions"]
    assert rule["qualifiers"]["scope"] == "products_under_same_criteria"
    assert {e["event_id"] for e in rule["evidence"]} == {
        "mohw-notice-2024-72",
        "mohw-notice-2026-222",
    }
    assert not as_of(db, date(2025, 9, 21), entity_id="drug:vgenfli")["assertions"]
    for day in (date(2025, 9, 22), date(2025, 11, 30), date(2025, 12, 1), date(2026, 11, 5)):
        rows = as_of(db, day, entity_id="drug:vgenfli")["assertions"]
        prices = [
            a for a in rows if a["indication_entity_id"] == "proc:intravitreal_injection"
        ]
        expected = [] if day < date(2025, 12, 1) else ["651206261", "651206271"]
        assert sorted(a["qualifiers"]["claim_code"] for a in prices) == expected
        for price in prices:
            assert price["track"] == "hira_coverage" and price["status"] == "verified"
            (evidence,) = price["evidence"]
            facts = evidence["structured_payload"]
            assert facts["scope"] == "product_listing"
            assert facts["claim_code"] == price["qualifiers"]["claim_code"]
            assert facts["listed_ceiling_krw"] == 198000
        labels = [a for a in rows if a not in prices]
        assert not any(a["track"] == "hira_coverage" for a in labels)
        assert {a["track"] for a in labels} == {"mfds_label"}
        assert {a["valid_from"] for a in labels} == {"2025-09-22"}
        assert {a["indication_entity_id"] for a in labels} == {
            "disease:namd",
            "disease:dme",
            "disease:rvo",
            "disease:myopic_cnv",
        }


def test_disease_lookup_without_indication(db):
    day = date(2026, 11, 5)
    query = as_of(db, day, entity_id="disease:rvo")["assertions"]
    assert query == as_of(db, day, indication="disease:rvo")["assertions"]
    assert {"rvo-2026", "mfds-8", "hira-8"} <= {a["assertion_id"] for a in query}
    assert not as_of(db, day, entity_id="disease:rvo", indication="disease:rvo")[
        "assertions"
    ]


def test_note_with_multiple_entities(tmp_path, snapshot):
    (tmp_path / "pair.md").write_text(
        "---\nentity_ids: [drug:aflibercept_2mg, disease:rvo]\n---\nlocal"
    )
    original = snapshot.read_bytes()
    for key in [A2, "disease:rvo"]:
        r = personal_query(
            tmp_path, date(2026, 11, 5), database=snapshot, entity_id=key
        )
        assert r["notes"][0]["entity_id"] == key and r["assertions"]
    assert snapshot.read_bytes() == original
