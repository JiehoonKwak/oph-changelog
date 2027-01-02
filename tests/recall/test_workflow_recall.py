"""Recall tests for cross-cutting ophthalmology workflows on the real compiled catalog."""

from contextlib import closing
from datetime import date

from oph_changelog.compile_db import readonly, workflow_as_of


def test_indemnity_medical_consultation_month_precision_bitemporal_and_kma_exclusion(
    snapshot,
):
    wf = "workflow:indemnity_medical_consultation"
    with closing(readonly(snapshot)) as db:
        # 2027-02-28: March-2027 standard internal control criteria not yet active;
        # KMA pilot extension is active ONLY under exclusions (ophthalmology_excluded).
        feb28 = workflow_as_of(db, wf, date(2027, 2, 28))
        assert feb28["assertions"] == []
        assert [e["assertion_id"] for e in feb28["exclusions"]] == [
            "wf-consult-kma-pilot-2026-12"
        ]
        assert "ophthalmology_excluded" in feb28["gap_flags"]
        assert "commencement_date_month_only" not in feb28["gap_flags"]

        # 2027-03-01 and 2027-03-31: month-precision March-2027 rules active with uncertainty flag.
        march_ids = {
            "wf-consult-tertiary-2027",
            "wf-consult-selection-2027",
            "wf-consult-disclosure-2027",
        }
        for march_day in (date(2027, 3, 1), date(2027, 3, 31)):
            mar = workflow_as_of(db, wf, march_day)
            assert {a["assertion_id"] for a in mar["assertions"]} == march_ids
            for rule in mar["assertions"]:
                assert rule["effective_date_uncertain"] is True
                assert rule["commencement_window"] == "2027-03"
                assert "commencement_date_month_only" in rule["gap_flags"]
            assert [e["assertion_id"] for e in mar["exclusions"]] == [
                "wf-consult-kma-pilot-2026-12"
            ]
            assert "commencement_date_month_only" in mar["gap_flags"]
            assert "ophthalmology_excluded" in mar["gap_flags"]

        # 2027-04-01: March-2027 rules definitively active (uncertainty cleared).
        apr1 = workflow_as_of(db, wf, date(2027, 4, 1))
        assert {a["assertion_id"] for a in apr1["assertions"]} == march_ids
        for rule in apr1["assertions"]:
            assert rule["effective_date_uncertain"] is False
            assert rule["commencement_window"] == "2027-03"
            assert "commencement_date_month_only" not in rule["gap_flags"]
        assert "commencement_date_month_only" not in apr1["gap_flags"]

        # Tier filter: 의원 does NOT inherit the 상급종합-only tertiary restriction.
        clinic = workflow_as_of(db, wf, date(2027, 4, 1), facility_tier="의원")
        assert {a["assertion_id"] for a in clinic["assertions"]} == {
            "wf-consult-selection-2027",
            "wf-consult-disclosure-2027",
        }

        # Bi-temporal KMA pilot separation: known_at=2026-06-01 sees Feb MOU only
        # (planning phase without a 2026-12-31 pilot_until), while known_at=2026-12-29
        # sees Dec extension (June 2026 actual launch, extended to 2027-06-30), both excluded for ophthalmology.
        june_view = workflow_as_of(
            db, wf, date(2026, 6, 15), known_at=date(2026, 6, 1)
        )
        assert june_view["assertions"] == []
        assert [e["assertion_id"] for e in june_view["exclusions"]] == [
            "wf-consult-kma-pilot-2026-02"
        ]
        assert (
            june_view["exclusions"][0]["evidence"][0]["structured_payload"].get(
                "pilot_until"
            )
            is None
        )
        assert "실제 시범사업 개시 시점을 확정하지 않는다" in june_view["exclusions"][0]["summary_ko"]
        assert "ophthalmology_excluded" in june_view["exclusions"][0]["gap_flags"]

        dec_view = workflow_as_of(
            db, wf, date(2027, 1, 15), known_at=date(2026, 12, 29)
        )
        assert dec_view["assertions"] == []
        assert [e["assertion_id"] for e in dec_view["exclusions"]] == [
            "wf-consult-kma-pilot-2026-12"
        ]
        assert "2026년 6월 개시" in dec_view["exclusions"][0]["summary_ko"]
        assert (
            dec_view["exclusions"][0]["evidence"][0]["structured_payload"][
                "pilot_until"
            ]
            == "2027-06-30"
        )
        assert "ophthalmology_excluded" in dec_view["exclusions"][0]["gap_flags"]


def test_records_release_actor_and_silson24_setting_separation(snapshot):
    wf = "workflow:records_release"
    day = date(2027, 1, 1)
    with closing(readonly(snapshot)) as db:
        patient = workflow_as_of(db, wf, day, actor="patient")
        assert [a["assertion_id"] for a in patient["assertions"]] == [
            "wf-records-patient-right"
        ]
        assert patient["exclusions"] == []
        assert (
            patient["assertions"][0]["evidence"][0]["structured_payload"][
                "penalty_max_krw"
            ]
            == 5_000_000
        )

        relative = workflow_as_of(db, wf, day, actor="relative")
        assert [a["assertion_id"] for a in relative["assertions"]] == [
            "wf-records-relative-req"
        ]
        assert relative["exclusions"] == []
        assert "2021년 6월 30일 삭제" in relative["assertions"][0]["summary_ko"]

        agent = workflow_as_of(db, wf, day, actor="agent")
        assert [a["assertion_id"] for a in agent["assertions"]] == [
            "wf-records-agent-insurer"
        ]
        assert agent["exclusions"] == []
        assert "만 14세 미만" in agent["assertions"][0]["summary_ko"]
        assert "법정대리인" in agent["assertions"][0]["summary_ko"]
        penalties = [
            e["structured_payload"].get("penalty_max_krw")
            for e in agent["assertions"][0]["evidence"]
            if e["structured_payload"].get("penalty_max_krw")
        ]
        assert penalties == [30_000_000]

        # Phase 1 (2024-10-25): hospital tiers (including 요양·정신병원) active on 2025-01-15;
        # clinic tier (의원) is NOT yet active.
        jan2025 = date(2025, 1, 15)
        for tier in ("상급종합", "요양·정신병원"):
            hosp_phase1 = workflow_as_of(
                db,
                wf,
                jan2025,
                known_at=jan2025,
                actor="provider",
                facility_tier=tier,
                setting="electronic_claim",
            )
            assert [a["assertion_id"] for a in hosp_phase1["assertions"]] == [
                "wf-records-silson24-hospital"
            ]
            assert hosp_phase1["exclusions"] == []
            assert hosp_phase1["assertions"][0]["authority_type"] == "administrative_rule"
            hosp_text = hosp_phase1["assertions"][0]["summary_ko"] + " ".join(
                hosp_phase1["assertions"][0]["pitfall_warnings"]
            )
            assert "연계 계약" in hosp_text

        clinic_phase1 = workflow_as_of(
            db,
            wf,
            jan2025,
            known_at=jan2025,
            actor="provider",
            facility_tier="의원",
            setting="electronic_claim",
        )
        assert clinic_phase1["assertions"] == []
        assert clinic_phase1["exclusions"] == []

        # Phase 2 (2025-10-25): clinic tier becomes active with executed connection contract prerequisite.
        oct2025 = date(2025, 10, 25)
        clinic_phase2 = workflow_as_of(
            db,
            wf,
            oct2025,
            known_at=oct2025,
            actor="provider",
            facility_tier="의원",
            setting="electronic_claim",
        )
        assert [a["assertion_id"] for a in clinic_phase2["assertions"]] == [
            "wf-records-silson24-clinic"
        ]
        assert clinic_phase2["exclusions"] == []
        assert clinic_phase2["assertions"][0]["authority_type"] == "administrative_rule"
        clinic_text = clinic_phase2["assertions"][0]["summary_ko"] + " ".join(
            clinic_phase2["assertions"][0]["pitfall_warnings"]
        )
        assert "연계 계약" in clinic_text


def test_noncovered_reporting_tier_cycles_list1_vs_list2_and_managed_benefit_exclusion(
    snapshot,
):
    wf = "workflow:noncovered_reporting"
    day = date(2027, 1, 1)
    with closing(readonly(snapshot)) as db:
        # Clinic tier gets annual cycle + list1/list2 rule, NOT hospital semiannual cycle.
        clinic = workflow_as_of(db, wf, day, facility_tier="의원")
        assert {a["assertion_id"] for a in clinic["assertions"]} == {
            "wf-noncovered-clinic-cycle",
            "wf-noncovered-ophtho-list1-vs-list2",
        }
        assert [e["assertion_id"] for e in clinic["exclusions"]] == [
            "wf-noncovered-managed-benefit"
        ]
        assert "ophthalmology_excluded" in clinic["gap_flags"]

        # Hospital tiers (상급종합 and 요양·정신병원) get semiannual cycle + list1/list2 rule, NOT clinic annual cycle.
        for tier in ("상급종합", "요양·정신병원"):
            hosp = workflow_as_of(db, wf, day, facility_tier=tier)
            assert {a["assertion_id"] for a in hosp["assertions"]} == {
                "wf-noncovered-hospital-cycle",
                "wf-noncovered-ophtho-list1-vs-list2",
            }
            assert [e["assertion_id"] for e in hosp["exclusions"]] == [
                "wf-noncovered-managed-benefit"
            ]

        # List 1 (IOL/LASIK/Ortho-K) vs List 2 (IPL MZ0150000 / PRP SZ6770000) & penalty cap.
        list_rule = next(
            a
            for a in clinic["assertions"]
            if a["assertion_id"] == "wf-noncovered-ophtho-list1-vs-list2"
        )
        assert "MZ0150000" in list_rule["summary_ko"]
        assert "조절성 인공수정체" in list_rule["summary_ko"]
        assert any(
            e["structured_payload"].get("penalty_max_krw") == 2_000_000
            for e in list_rule["evidence"]
        )

        # Managed benefit (관리급여) is ALWAYS in exclusions with ophthalmology_excluded.
        managed = workflow_as_of(db, wf, day, setting="managed_benefit")
        assert managed["assertions"] == []
        assert [e["assertion_id"] for e in managed["exclusions"]] == [
            "wf-noncovered-managed-benefit"
        ]
        excluded = managed["exclusions"][0]
        assert excluded["applies_to_ophthalmology"] is False
        assert "ophthalmology_excluded" in excluded["gap_flags"]
        assert any(
            e["structured_payload"].get("copay_rate_pct") == 95
            for e in excluded["evidence"]
        )
