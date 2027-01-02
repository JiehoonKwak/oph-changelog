"""Contract tests for workflow schema, month-precision bi-temporal logic, verifier, CLI, and D1 migration."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from oph_changelog.compile_db import (
    SCHEMA,
    as_of,
    compile_db,
    delta,
    populate,
    workflow_as_of,
)
from oph_changelog.models import (
    Artifact,
    Assertion,
    Entity,
    EvidenceItem,
    Facts,
    Lifecycle,
    Names,
    PolicyEvent,
    SourceFreshness,
    Span,
)
from oph_changelog.publication import event_specialties, export_web, read_workflows
from oph_changelog.verify import validate

WF_ID = "workflow:synthetic_medical_consultation"


def _sha(char: str) -> str:
    return char * 64


def _add_workflow_fixtures(catalog):
    """Attach a realistic synthetic workflow timeline to a clean catalog."""
    catalog.sources["fsc_wf_test"] = SourceFreshness(
        source_id="fsc_wf_test",
        last_success_at=datetime(2026, 12, 29, 0, 0, tzinfo=UTC),
        last_attempt_at=datetime(2026, 12, 29, 0, 0, tzinfo=UTC),
        status="ok",
    )
    catalog.entities[WF_ID] = Entity(
        entity_id=WF_ID,
        entity_type="workflow",
        subspecialties=["cataract_refractive", "retina"],
        names=Names(
            ko="실손보험 의료자문 절차",
            en="Indemnity Insurance Medical Consultation Workflow",
        ),
    )

    events = [
        PolicyEvent(
            event_id="fsc-wf-2026-02-mou",
            event_type="financial_regulatory_policy",
            notice_number="2026-10",
            lifecycle_stage="effective_current",
            decision_impact="notable_update",
            lifecycle_dates=Lifecycle(
                issued_at=date(2026, 2, 10),
                effective_from=date(2026, 2, 10),
                effective_from_precision="day",
            ),
        ),
        PolicyEvent(
            event_id="fsc-wf-2026-12-ext",
            event_type="financial_regulatory_policy",
            lifecycle_stage="effective_current",
            decision_impact="operational_clarification",
            lifecycle_dates=Lifecycle(
                issued_at=date(2026, 12, 29),
                effective_from=date(2026, 12, 29),
                effective_from_precision="day",
            ),
            supersedes_event_id="fsc-wf-2026-02-mou",
        ),
        PolicyEvent(
            event_id="fsc-wf-2027-03-reform",
            event_type="financial_regulatory_policy",
            lifecycle_stage="approved_pending_effective",
            decision_impact="practice_or_billing_changing",
            lifecycle_dates=Lifecycle(
                issued_at=date(2026, 12, 15),
                effective_from=date(2027, 3, 1),
                effective_from_precision="month",
            ),
        ),
    ]
    for ev in events:
        catalog.events[ev.event_id] = ev
        catalog.titles[ev.event_id] = f"합성 워크플로우 이벤트 {ev.event_id}"

    artifacts = [
        Artifact(
            artifact_id="wf-art-feb",
            event_id="fsc-wf-2026-02-mou",
            source_id="fsc_wf_test",
            artifact_role="press_release",
            source_url="https://example.org/wf/feb",
            filename_raw="wf-feb.pdf",
            sha256=_sha("a"),
            retrieved_at=datetime(2026, 2, 10, 1, 0, tzinfo=UTC),
            published_at=date(2026, 2, 10),
            license_class="kogl_1",
            attribution="FSC",
        ),
        Artifact(
            artifact_id="wf-art-dec-ext",
            event_id="fsc-wf-2026-12-ext",
            source_id="fsc_wf_test",
            artifact_role="regulatory_guidance",
            source_url="https://example.org/wf/dec-ext",
            filename_raw="wf-dec-ext.pdf",
            sha256=_sha("b"),
            retrieved_at=datetime(2026, 12, 29, 0, 0, tzinfo=UTC),
            published_at=date(2026, 12, 29),
            license_class="kogl_1",
            attribution="FSC",
        ),
        Artifact(
            artifact_id="wf-art-2027-mar",
            event_id="fsc-wf-2027-03-reform",
            source_id="fsc_wf_test",
            artifact_role="statute_text",
            source_url="https://example.org/wf/2027-mar",
            filename_raw="wf-2027-mar.pdf",
            sha256=_sha("c"),
            retrieved_at=datetime(2026, 12, 15, 1, 0, tzinfo=UTC),
            published_at=date(2026, 12, 15),
            license_class="copyright_exempt_kr_law",
            attribution="FSC",
        ),
    ]
    for art in artifacts:
        catalog.artifacts[art.artifact_id] = art

    evidence = [
        # Rule 1 (MOU pilot): Feb initial + Dec extension (timeline-versioned)
        EvidenceItem(
            evidence_id="wf-ev-mou-feb",
            artifact_id="wf-art-feb",
            artifact_sha256=_sha("a"),
            layer="regulatory_policy",
            entity_ids=[WF_ID],
            clause_path="MOU/1.",
            change_kind="new",
            claim_spans=[Span(locator="p.1", quote_or_value="2026-12-31", artifact_sha256=_sha("a"))],
            structured_payload=Facts(
                scope="workflow_rule",
                actor="insurer",
                authority_type="operational_guidance",
                applicable_tiers=["의원", "병원"],
                applicable_settings=["outpatient"],
                applies_to_ophthalmology=True,
                pilot_until=date(2026, 12, 31),
                deadline_days=14,
            ),
        ),
        EvidenceItem(
            evidence_id="wf-ev-mou-dec",
            artifact_id="wf-art-dec-ext",
            artifact_sha256=_sha("b"),
            layer="regulatory_policy",
            entity_ids=[WF_ID],
            clause_path="MOU/1.",
            change_kind="substantive_change",
            prior_evidence_id="wf-ev-mou-feb",
            claim_spans=[Span(locator="p.1", quote_or_value="2027-12-31", artifact_sha256=_sha("b"))],
            structured_payload=Facts(
                scope="workflow_rule",
                actor="insurer",
                authority_type="operational_guidance",
                applicable_tiers=["의원", "병원"],
                applicable_settings=["outpatient"],
                applies_to_ophthalmology=True,
                pilot_until=date(2027, 12, 31),
                deadline_days=14,
            ),
        ),
        # Rule 2 (Panel eligibility): transitions at 2027-03 (month precision)
        EvidenceItem(
            evidence_id="wf-ev-panel-old",
            artifact_id="wf-art-feb",
            artifact_sha256=_sha("a"),
            layer="regulatory_policy",
            entity_ids=[WF_ID],
            clause_path="Panel/1.",
            change_kind="new",
            claim_spans=[Span(locator="p.2", quote_or_value="old_panel", artifact_sha256=_sha("a"))],
            structured_payload=Facts(
                scope="workflow_rule",
                actor="provider",
                authority_type="self_regulatory_standard",
                applicable_tiers=["의원", "종합병원"],
                applicable_settings=["outpatient", "inpatient"],
                applies_to_ophthalmology=True,
            ),
        ),
        EvidenceItem(
            evidence_id="wf-ev-panel-new",
            artifact_id="wf-art-2027-mar",
            artifact_sha256=_sha("c"),
            layer="regulatory_policy",
            entity_ids=[WF_ID],
            clause_path="Panel/1.",
            change_kind="substantive_change",
            prior_evidence_id="wf-ev-panel-old",
            claim_spans=[Span(locator="p.2", quote_or_value="new_panel", artifact_sha256=_sha("c"))],
            structured_payload=Facts(
                scope="workflow_rule",
                actor="provider",
                authority_type="statute",
                applicable_tiers=["상급종합"],
                applicable_settings=["inpatient"],
                applies_to_ophthalmology=True,
                penalty_kind="administrative_fine",
                penalty_max_krw=10_000_000,
            ),
        ),
        # Rule 3 (Excluded non-ophthalmology rule)
        EvidenceItem(
            evidence_id="wf-ev-non-oph",
            artifact_id="wf-art-feb",
            artifact_sha256=_sha("a"),
            layer="regulatory_policy",
            entity_ids=[WF_ID],
            clause_path="Pilot/non-oph",
            change_kind="new",
            claim_spans=[Span(locator="p.3", quote_or_value="dental_only", artifact_sha256=_sha("a"))],
            structured_payload=Facts(
                scope="workflow_rule",
                actor="patient",
                authority_type="operational_guidance",
                applicable_tiers=["의원"],
                applicable_settings=["outpatient"],
                applies_to_ophthalmology=False,
            ),
        ),
    ]
    for item in evidence:
        catalog.evidence[item.evidence_id] = item

    assertions = [
        Assertion(
            assertion_id="wf-mou-2026-02",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "mou_pilot"},
            valid_from=date(2026, 2, 10),
            valid_to=date(2026, 12, 28),
            observed_at=date(2026, 2, 10),
            end_observed_at=date(2026, 12, 29),
            status="verified",
            summary_ko="2026년 2월 협약 기준 2026년 말까지 시범 운영.",
            supporting_evidence_ids=["wf-ev-mou-feb"],
        ),
        Assertion(
            assertion_id="wf-mou-2026-12",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "mou_pilot"},
            valid_from=date(2026, 12, 29),
            valid_to=None,
            observed_at=date(2026, 12, 29),
            status="verified",
            summary_ko="2026년 12월 연장 협약으로 2027년 말까지 연장.",
            supporting_evidence_ids=["wf-ev-mou-dec"],
        ),
        Assertion(
            assertion_id="wf-panel-old",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "panel_eligibility"},
            valid_from=date(2026, 2, 10),
            valid_to=None,
            observed_at=date(2026, 2, 10),
            status="verified",
            summary_ko="기존 자문의 자격 기준(의원·종합병원 포함).",
            supporting_evidence_ids=["wf-ev-panel-old"],
        ),
        Assertion(
            assertion_id="wf-panel-2027-mar",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "panel_eligibility"},
            valid_from=date(2027, 3, 1),
            valid_from_precision="month",
            valid_to=None,
            observed_at=date(2026, 12, 15),
            status="verified",
            summary_ko="2027년 3월 중 시행 예정인 상급종합 입원 한정 자문의 기준.",
            supporting_evidence_ids=["wf-ev-panel-new"],
        ),
        Assertion(
            assertion_id="wf-non-oph-pilot",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "non_oph_pilot"},
            valid_from=date(2026, 2, 10),
            valid_to=None,
            observed_at=date(2026, 2, 10),
            status="verified",
            summary_ko="안과 제외 타과 시범 대상 규정.",
            supporting_evidence_ids=["wf-ev-non-oph"],
        ),
    ]
    for rule in assertions:
        catalog.assertions[rule.assertion_id] = rule
    return catalog


def test_workflow_rule_key_and_non_workflow_indication_validation():
    # Missing rule_key on workflow:* must fail
    with pytest.raises(ValidationError, match="rule_key"):
        Assertion(
            assertion_id="wf-bad",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={},
            valid_from=date(2026, 2, 10),
            observed_at=date(2026, 2, 10),
            status="verified",
            summary_ko="누락된 rule_key",
            supporting_evidence_ids=["ev-1"],
        )

    # Non-workflow assertion with indication_entity_id=None must still fail
    with pytest.raises(ValidationError, match="indication_entity_id"):
        Assertion(
            assertion_id="drug-bad",
            subject_entity_id="drug:aflibercept_2mg",
            indication_entity_id=None,
            track="hira_coverage",
            qualifiers={"rule_key": "ignored"},
            valid_from=date(2026, 2, 10),
            observed_at=date(2026, 2, 10),
            status="verified",
            summary_ko="적응증 누락",
            supporting_evidence_ids=["ev-1"],
        )

    # Month precision requires day == 1 on both Lifecycle and Assertion
    with pytest.raises(ValidationError, match="day 1"):
        Lifecycle(
            issued_at=date(2026, 12, 15),
            effective_from=date(2027, 3, 15),
            effective_from_precision="month",
        )
    with pytest.raises(ValidationError, match="day 1"):
        Assertion(
            assertion_id="wf-bad-month",
            subject_entity_id=WF_ID,
            indication_entity_id=None,
            track="real_world_practice",
            qualifiers={"rule_key": "r1"},
            valid_from=date(2027, 3, 15),
            valid_from_precision="month",
            observed_at=date(2026, 12, 15),
            status="verified",
            summary_ko="잘못된 월 정밀도 날짜",
            supporting_evidence_ids=["ev-1"],
        )


def test_workflow_verifier_accepts_distinct_rule_keys_and_rejects_early_observed_at(
    clean_catalog,
):
    cat = _add_workflow_fixtures(clean_catalog)
    # Distinct rule_keys coexist without overlap; non-MOHW event with notice_number passes.
    validate(cat)

    # Astra #3: workflow:* assertion combining a Feb artifact and a Dec follow-up artifact
    # under the same Feb event cannot have observed_at=Feb (would leak Dec summary at Feb known_at).
    cat.artifacts["wf-art-feb-followup"] = Artifact(
        artifact_id="wf-art-feb-followup",
        event_id="fsc-wf-2026-02-mou",
        source_id="fsc_wf_test",
        artifact_role="qa_doc",
        source_url="https://example.org/wf/feb-qa",
        filename_raw="wf-feb-qa.pdf",
        sha256=_sha("d"),
        retrieved_at=datetime(2026, 12, 15, 1, 0, tzinfo=UTC),
        published_at=date(2026, 12, 15),
        license_class="kogl_1",
        attribution="FSC",
    )
    cat.evidence["wf-ev-feb-followup"] = EvidenceItem(
        evidence_id="wf-ev-feb-followup",
        artifact_id="wf-art-feb-followup",
        artifact_sha256=_sha("d"),
        layer="regulatory_policy",
        entity_ids=[WF_ID],
        clause_path="MOU/QA",
        change_kind="new",
        claim_spans=[
            Span(locator="Q1", quote_or_value="followup", artifact_sha256=_sha("d"))
        ],
        structured_payload=Facts(
            scope="workflow_rule",
            actor="insurer",
            authority_type="operational_guidance",
            applies_to_ophthalmology=True,
        ),
    )
    cat.assertions["wf-mou-2026-02"].supporting_evidence_ids = [
        "wf-ev-mou-feb",
        "wf-ev-feb-followup",
    ]
    with pytest.raises(
        ValueError, match="workflow assertion observed_at predates latest supporting"
    ):
        validate(cat)


def test_month_precision_transition_and_bitemporal_knowledge_clocks(clean_catalog):
    cat = _add_workflow_fixtures(clean_catalog)
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, cat)

        # 2027-02-28: only predecessor active; month-precision successor excluded
        feb28 = workflow_as_of(db, WF_ID, date(2027, 2, 28), actor="provider")
        assert [a["assertion_id"] for a in feb28["assertions"]] == ["wf-panel-old"]
        assert feb28["assertions"][0]["effective_date_uncertain"] is False
        assert "commencement_date_month_only" not in feb28["gap_flags"]

        # 2027-03-01 and 2027-03-31: BOTH predecessor and uncertain successor returned
        for march_day in (date(2027, 3, 1), date(2027, 3, 31)):
            mar = workflow_as_of(db, WF_ID, march_day, actor="provider")
            by_id = {a["assertion_id"]: a for a in mar["assertions"]}
            assert set(by_id) == {"wf-panel-old", "wf-panel-2027-mar"}
            assert by_id["wf-panel-old"]["effective_date_uncertain"] is False
            succ = by_id["wf-panel-2027-mar"]
            assert succ["effective_date_uncertain"] is True
            assert succ["commencement_window"] == "2027-03"
            assert "commencement_date_month_only" in succ["gap_flags"]
            assert "commencement_date_month_only" in mar["gap_flags"]

        # 2027-04-01: predecessor ended, successor definitively active
        apr1 = workflow_as_of(db, WF_ID, date(2027, 4, 1), actor="provider")
        assert [a["assertion_id"] for a in apr1["assertions"]] == ["wf-panel-2027-mar"]
        assert apr1["assertions"][0]["effective_date_uncertain"] is False
        assert apr1["assertions"][0]["commencement_window"] == "2027-03"
        assert "commencement_date_month_only" not in apr1["gap_flags"]

        # Verify as_of() shares identical month-precision handling
        cross_mar = as_of(db, date(2027, 3, 15), entity_id=WF_ID)["assertions"]
        cross_by_id = {a["assertion_id"]: a for a in cross_mar}
        assert {"wf-panel-old", "wf-panel-2027-mar"} <= set(cross_by_id)
        assert cross_by_id["wf-panel-2027-mar"]["effective_date_uncertain"] is True
        assert (
            "commencement_date_month_only"
            in cross_by_id["wf-panel-2027-mar"]["gap_flags"]
        )

        # Two timeline-versioned assertions (Feb MOU vs Dec extension)
        june_view = workflow_as_of(
            db, WF_ID, date(2027, 1, 15), known_at=date(2026, 6, 1), actor="insurer"
        )
        assert [a["assertion_id"] for a in june_view["assertions"]] == [
            "wf-mou-2026-02"
        ]
        assert june_view["assertions"][0]["valid_to"] is None
        assert (
            june_view["assertions"][0]["evidence"][0]["structured_payload"][
                "pilot_until"
            ]
            == "2026-12-31"
        )

        dec_view = workflow_as_of(
            db, WF_ID, date(2027, 1, 15), known_at=date(2026, 12, 29), actor="insurer"
        )
        assert [a["assertion_id"] for a in dec_view["assertions"]] == [
            "wf-mou-2026-12"
        ]
        assert (
            dec_view["assertions"][0]["evidence"][0]["structured_payload"][
                "pilot_until"
            ]
            == "2027-12-31"
        )


def test_workflow_as_of_filtering_alternatives_and_ophthalmology_exclusions(
    clean_catalog,
):
    cat = _add_workflow_fixtures(clean_catalog)
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, cat)

        # Omitted filters return all applicable rules with explicit applicability labels,
        # and ALWAYS separate applies_to_ophthalmology=False into exclusions!
        unfiltered = workflow_as_of(db, WF_ID, date(2027, 3, 15))
        assert unfiltered["status"] == "ok"
        assert {a["assertion_id"] for a in unfiltered["assertions"]} == {
            "wf-mou-2026-12",
            "wf-panel-old",
            "wf-panel-2027-mar",
        }
        assert [e["assertion_id"] for e in unfiltered["exclusions"]] == [
            "wf-non-oph-pilot"
        ]
        assert "ophthalmology_excluded" in unfiltered["gap_flags"]
        assert "ophthalmology_excluded" in unfiltered["exclusions"][0]["gap_flags"]
        assert all(
            a["applies_to_ophthalmology"] is not False
            for a in unfiltered["assertions"]
        )
        by_id = {a["assertion_id"]: a for a in unfiltered["assertions"]}
        assert by_id["wf-panel-old"]["applicable_tiers"] == ["의원", "종합병원"]
        assert by_id["wf-panel-2027-mar"]["applicable_tiers"] == ["상급종합"]
        assert by_id["wf-panel-2027-mar"]["authority_type"] == "statute"

        # facility_tier="의원" excludes the 상급종합-only rule
        clinic = workflow_as_of(db, WF_ID, date(2027, 3, 15), facility_tier="의원")
        assert {a["assertion_id"] for a in clinic["assertions"]} == {
            "wf-mou-2026-12",
            "wf-panel-old",
        }
        assert [e["assertion_id"] for e in clinic["exclusions"]] == ["wf-non-oph-pilot"]

        # setting="inpatient" excludes outpatient-only rules (including non-oph exclusion)
        inpatient = workflow_as_of(db, WF_ID, date(2027, 3, 15), setting="inpatient")
        assert {a["assertion_id"] for a in inpatient["assertions"]} == {
            "wf-panel-old",
            "wf-panel-2027-mar",
        }
        assert inpatient["exclusions"] == []

        # actor="patient" matches only the excluded rule -> assertions=[], exclusions=[wf-non-oph-pilot]
        patient = workflow_as_of(db, WF_ID, date(2027, 3, 15), actor="patient")
        assert patient["status"] == "ok"
        assert patient["assertions"] == []
        assert [e["assertion_id"] for e in patient["exclusions"]] == ["wf-non-oph-pilot"]


def test_workflow_doc_reading_event_specialties_and_web_export(clean_catalog, tmp_path):
    cat = _add_workflow_fixtures(clean_catalog)
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir()
    (wf_dir / "synthetic-medical-consultation.md").write_text(
        """---
workflow_id: synthetic-medical-consultation
entity_id: workflow:synthetic_medical_consultation
related_subspecialties:
  - cataract_refractive
  - retina
as_of: 2026-12-29
title_ko: 합성 실손보험 의료자문 절차
summary_ko: 실손 의료자문 협약 및 개정 예정 기준 정리.
---
## 현행 및 개정 예정 기준

연장 협약은 {{wf-mou-2026-12}}에 근거하며, 기존 자문 기준은 {{wf-panel-old}}이고 제외 시범은 {{wf-non-oph-pilot}}이다.

개정 예정 기준은 {{wf-panel-2027-mar#wf-ev-panel-new}}에서 2027년 3월 시행을 예고했다.
""",
        encoding="utf-8",
    )
    cat.workflows = read_workflows(wf_dir, cat)
    assert len(cat.workflows) == 1
    assert cat.workflows[0]["workflow_id"] == "synthetic-medical-consultation"
    specs = event_specialties(cat)
    assert specs["fsc-wf-2027-03-reform"] == ["cataract_refractive", "retina"]

    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, cat)
        web_dir = tmp_path / "web"
        export_web(web_dir, db, cat)
        ref = json.loads((web_dir / "reference.json").read_text(encoding="utf-8"))
        assert len(ref["workflows"]) == 1
        assert ref["workflows"][0]["entity_id"] == WF_ID


def test_d1_migration_handles_missing_precision_columns_and_new_tables(
    clean_catalog, tmp_path
):
    cat = _add_workflow_fixtures(clean_catalog)
    fresh_db = tmp_path / "fresh.db"
    compile_db(cat, fresh_db)

    # Create a legacy DB missing valid_from_precision, effective_from_precision,
    # AND completely missing an entire table (checked_artifacts) + an extra new table with index.
    legacy_schema = SCHEMA.replace(
        "effective_from_precision TEXT DEFAULT 'day',", ""
    ).replace("valid_from_precision TEXT DEFAULT 'day',", "")
    # Remove checked_artifacts table from legacy schema
    legacy_schema = "\n".join(
        line
        for line in legacy_schema.splitlines()
        if not line.startswith("CREATE TABLE checked_artifacts(")
    )

    legacy_db = tmp_path / "legacy.db"
    with closing(sqlite3.connect(legacy_db, uri=True)) as ldb:
        ldb.executescript("PRAGMA foreign_keys=ON;" + legacy_schema)
        ldb.execute(
            "ATTACH DATABASE ? AS cur", (fresh_db.resolve().as_uri() + "?mode=ro",)
        )
        for (tbl,) in ldb.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid"
        ).fetchall():
            cols = ",".join(
                r[1] for r in ldb.execute(f"PRAGMA table_info({tbl})").fetchall()
            )
            ldb.execute(
                f"INSERT INTO main.{tbl} ({cols}) SELECT {cols} FROM cur.{tbl}"
            )
        ldb.commit()
        ldb.execute("DETACH DATABASE cur")

    # Add a brand-new indexed table in a candidate DB on top of fresh_db to test index DDL too
    candidate_db = tmp_path / "candidate.db"
    candidate_db.write_bytes(fresh_db.read_bytes())
    with closing(sqlite3.connect(candidate_db, uri=True)) as cdb:
        cdb.execute(
            "CREATE TABLE workflow_tags(entity_id TEXT REFERENCES entities, tag TEXT, PRIMARY KEY(entity_id, tag)) WITHOUT ROWID"
        )
        cdb.execute("CREATE INDEX idx_workflow_tags_tag ON workflow_tags(tag)")
        cdb.execute(
            "INSERT INTO workflow_tags VALUES (?, 'indemnity')", (WF_ID,)
        )
        cdb.commit()

        plan = delta(cdb, legacy_db)

    # Verify precision migrations use DEFAULT 'day' and do NOT rewrite untouched 'day' rows!
    assert (
        "ALTER TABLE events ADD COLUMN effective_from_precision TEXT DEFAULT 'day';"
        in plan.migrations
    )
    assert (
        "ALTER TABLE assertions ADD COLUMN valid_from_precision TEXT DEFAULT 'day';"
        in plan.migrations
    )
    assert any(
        m.startswith("CREATE TABLE IF NOT EXISTS checked_artifacts(")
        for m in plan.migrations
    )
    assert any(
        m.startswith("CREATE TABLE IF NOT EXISTS workflow_tags(")
        for m in plan.migrations
    )
    assert any(
        m.startswith("CREATE INDEX IF NOT EXISTS idx_workflow_tags_tag ")
        for m in plan.migrations
    )

    # Only month-precision events/assertions differ from DEFAULT 'day' and should be upserted!
    expected_month_events = sum(
        1
        for ev in cat.events.values()
        if ev.lifecycle_dates.effective_from_precision == "month"
    )
    expected_month_assertions = sum(
        1 for a in cat.assertions.values() if a.valid_from_precision == "month"
    )
    event_upserts = [u for u in plan.upserts if u.startswith("INSERT INTO events ")]
    assertion_upserts = [
        u for u in plan.upserts if u.startswith("INSERT INTO assertions ")
    ]
    assert len(event_upserts) == expected_month_events
    assert len(assertion_upserts) == expected_month_assertions

    # Replay migration onto legacy_db and verify exact parity + idempotency
    with closing(sqlite3.connect(legacy_db, uri=True)) as ldb:
        ldb.executescript("PRAGMA foreign_keys=ON;" + plan.sql())
        assert ldb.execute("PRAGMA foreign_key_check").fetchall() == []
        assert ldb.execute("SELECT tag FROM workflow_tags").fetchall() == [
            ("indemnity",)
        ]
        assert ldb.execute(
            "SELECT valid_from_precision FROM assertions WHERE assertion_id='wf-panel-2027-mar'"
        ).fetchone() == ("month",)
        assert ldb.execute(
            "SELECT valid_from_precision FROM assertions WHERE assertion_id='wf-panel-old'"
        ).fetchone() == ("day",)

    # Second delta MUST emit 0 upserts, 0 deletes, 0 migrations!
    with closing(sqlite3.connect(candidate_db, uri=True)) as cdb:
        second = delta(cdb, legacy_db)
    assert second.upserts == []
    assert second.deletes == []
    assert second.migrations == []
    assert second.total_writes == 0


def test_facts_omits_unset_workflow_applicability_lists():
    dumped = Facts(scope="rvo").model_dump(mode="json", exclude_none=True)
    assert "applicable_tiers" not in dumped
    assert "applicable_settings" not in dumped
    assert dumped["scope"] == "rvo"


def test_as_of_delegates_workflow_and_excludes_workflows_from_generic_query(
    clean_catalog,
):
    cat = _add_workflow_fixtures(clean_catalog)
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, cat)

        wf_res = as_of(db, date(2027, 2, 28), entity_id=WF_ID)
        assert wf_res["fees"] == []
        assert "wf-non-oph-pilot" not in {
            a["assertion_id"] for a in wf_res["assertions"]
        }
        assert [e["assertion_id"] for e in wf_res["exclusions"]] == [
            "wf-non-oph-pilot"
        ]
        assert "ophthalmology_excluded" in wf_res["exclusions"][0]["gap_flags"]

        generic = as_of(db, date(2027, 2, 28))
        assert not any(
            a["subject_entity_id"].startswith("workflow:")
            for a in generic["assertions"]
        )


def test_penalty_max_krw_requires_explicit_penalty_kind():
    with pytest.raises(ValidationError, match="penalty_kind"):
        Facts(scope="workflow_rule", penalty_max_krw=5_000_000)


def test_mohw_notice_id_canonical_check_covers_non_mohw_notice_types(clean_catalog):
    """Non-financial MOHW notices (e.g. hira_fee_material) keep canonical ID checks."""
    import copy

    cat = copy.deepcopy(clean_catalog)
    target = cat.events["mohw-notice-2026-38"]
    cat.events["mohw-notice-2026-38"] = target.model_copy(
        update={"notice_number": "2026-269"}
    )
    with pytest.raises(ValueError, match="duplicate or miskeyed notice"):
        validate(cat)
