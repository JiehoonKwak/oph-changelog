"""Regressions where a product, dose, or procedure might silently inherit a rule."""

import json
import shutil
import subprocess
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

import pytest

from oph_changelog.compile_db import as_of, readonly
from oph_changelog.publication import read_topics

ROOT = Path(__file__).resolve().parents[2]


def test_cli_by_indication(snapshot):
    output = subprocess.check_output(
        ["oph", "query", "--as-of", "2026-11-05", "--entity", "disease:rvo"],
        cwd=snapshot.parent.parent,
    )
    rows = {a["assertion_id"]: a["status"] for a in json.loads(output)["assertions"]}
    assert rows["rvo-2026"] == rows["mfds-8"] == "verified"
    assert rows["hira-8"] == "unverified_gap" and "rvo-2024" not in rows


def test_product_price_follows_the_claim_code_and_repricing_notice(snapshot):
    with closing(readonly(snapshot)) as db:

        def prices(entity, day, known):
            rows = as_of(
                db,
                date.fromisoformat(day),
                entity_id=entity,
                known_at=date.fromisoformat(known),
            )["assertions"]
            return sorted(
                (p["claim_code"], p["listed_ceiling_krw"])
                for row in rows
                if row["indication_entity_id"] == "proc:intravitreal_injection"
                for e in row["evidence"]
                if (p := e["structured_payload"]).get("listed_ceiling_krw")
            )

        old = [("051500121", 298000)]
        current = [("051500121", 198000), ("051500171", 198000)]
        assert prices("drug:afilivu", "2026-03-31", "2026-03-24") == old
        assert prices("drug:afilivu", "2026-04-01", "2026-03-23") == old
        assert prices("drug:afilivu", "2026-04-01", "2026-03-24") == current
        ingredient = prices("drug:aflibercept", "2026-04-01", "2026-03-24")
        assert [item for item in ingredient if item[0].startswith("051500")] == current

        # Lucentis 0.3 mL remained covered through the transition. Other packages stayed listed.
        lucentis = "drug:ranibizumab"
        before = dict(prices(lucentis, "2023-09-30", "2023-03-24"))
        assert before["653600321"] == 574445
        assert dict(prices(lucentis, "2023-10-01", "2023-03-23")) == before
        after = dict(prices(lucentis, "2023-10-01", "2023-03-24"))
        assert "653600321" not in after and "653602561" in after


def test_faricimab_has_separate_complete_product_histories(snapshot):
    with closing(readonly(snapshot)) as db:

        def facts(product, day):
            return {
                a["assertion_id"]: a["subject_entity_id"]
                for a in as_of(db, day, entity_id="drug:" + product)["assertions"]
            }

        for day, version in [(date(2023, 10, 1), "2023"), (date(2026, 4, 1), "2026")]:
            vial = facts("faricimab_vial", day)
            pfs = facts("faricimab_pfs", day)
            assert facts("faricimab", day) == vial | pfs
            assert set(vial.values()) == {"drug:faricimab_vial"}
            assert not vial.keys() & pfs.keys()
            for indication in ("namd", "dme"):
                assert f"mfds-far-vial-{indication}" in vial
                assert (
                    f"faricimab-{indication}-2023-184"
                    if version == "2023"
                    else f"faricimab-2026-{indication}"
                ) in vial
        assert pfs["listing-645001661"] == "drug:faricimab_pfs"


def test_vabysmo_pfs_listing_and_criteria(snapshot):
    with closing(readonly(snapshot)) as db:

        def pfs(day):
            return as_of(db, day, entity_id="drug:faricimab_pfs")["assertions"]

        assert not pfs(date(2025, 12, 3))
        for day in (date(2025, 12, 4), date(2026, 3, 31)):
            labels = pfs(day)
            assert {a["track"] for a in labels} == {"mfds_label"}
            assert {a["indication_entity_id"] for a in labels} == {
                "disease:namd",
                "disease:dme",
                "disease:rvo",
            }
        coverage = [a for a in pfs(date(2026, 4, 1)) if a["track"] == "hira_coverage"]
        (gap,) = [a for a in coverage if a["indication_entity_id"] == "disease:rvo"]
        assert gap["status"] == "unverified_gap"
        assert gap["gap_flags"] == ["label_without_reimbursement"]
        rows = [a for a in coverage if a["status"] == "verified"]
    assert {a["assertion_id"] for a in rows} == {
        "vabysmo-pfs-namd",
        "vabysmo-pfs-dme",
        "listing-645001661",
    }
    (price,) = [
        a for a in rows if a["indication_entity_id"] == "proc:intravitreal_injection"
    ]
    assert price["assertion_id"] == "listing-645001661"
    for rule in (a for a in rows if a is not price):
        citations = {e["evidence_id"]: e for e in rule["evidence"]}
        assert citations["listing-645001661"]["event_id"] == "mohw-notice-2026-58"
        assert citations["vabysmo-pfs-basis"]["event_id"] == "mohw-notice-2026-69"
        assert (
            citations["faricimab-2026-" + rule["indication_entity_id"].split(":")[1]][
                "change_kind"
            ]
            == "carry_forward"
        )
        assert all(e["locators"] and len(e["sha256"]) == 64 for e in citations.values())


@pytest.mark.raw_cache
@pytest.mark.parametrize(
    ("name", "pmid", "nct", "treated", "enrolled"),
    [
        ("pulsar", "40876598", "NCT04423718", 1009, 1011),
        ("photon", "41223900", "NCT04429503", 658, 660),
    ],
)
def test_publication_vs_registry(catalog, name, pmid, nct, treated, enrolled):
    paper, registry = [
        catalog.evidence[name + suffix] for suffix in ("-96w", "-registry")
    ]
    p, r = paper.structured_payload, registry.structured_payload
    assert p.pmid == pmid and p.nct_id == r.nct_id == nct
    assert "96w" in p.endpoint and "48w" in r.endpoint
    assert p.population_n == treated and r.population_n == enrolled
    for key, record in [(pmid, paper), (nct, registry)]:
        file = catalog.artifacts[record.artifact_id]
        assert key in file.source_url and file.sha256 == record.artifact_sha256
    cache = ROOT / "synced/raw-cache/retina"
    xml = cache / (pmid + ".xml")
    if xml.exists():
        root = ElementTree.parse(xml)
        assert root.findtext(".//MedlineCitation/PMID") == pmid
        assert nct in "".join(root.getroot().itertext())
    study = cache / (nct + ".json")
    if study.exists():
        protocol = json.loads(study.read_text())["protocolSection"]
        assert protocol["identificationModule"]["nctId"] == nct
        assert protocol["designModule"]["enrollmentInfo"]["count"] == enrolled


def test_nine_specialty_publication(snapshot):
    data = json.loads((snapshot.parent / "web/reference.json").read_text())
    assert len(data["topics"]) == 9
    assert (
        {k for t in data["topics"] for k in t["assertion_ids"]}
        | {k for w in data.get("workflows", []) for k in w["assertion_ids"]}
    ) == data["assertions"].keys()
    rules = data["assertions"]
    assert rules["strabismus-surgery-criteria"]["linked_precedent_ids"] == [
        "strabismus-head-tilt-denial"
    ]
    assert rules["tepezza-coverage"]["gap_flags"] == ["label_without_reimbursement"]
    assert rules["fundus-drnoon-007"]["valid_from"] == "2026-12-01"
    assert "비급여" in rules["fundus-drnoon-007"]["summary_ko"]
    for key in (
        "hydrus-product-gap",
        "lifitegrast-gap",
        "cataract-iol-products",
        "myopia-atropine-coverage",
        "mogad-rituximab-gap",
        "optic-neuritis-plex-gap",
        "uveitis-anterior-adalimumab-gap",
        "ogi-vitrectomy-coverage",
    ):
        assert (
            rules[key]["status"] == "unverified_gap"
            and rules[key]["checked_artifact_ids"]
        )
    for key in ("ipl-mz015-listing", "ipl-mz015-book"):
        assert rules[key]["status"] == "verified"
        assert rules[key]["qualifiers"]["edi_act_code"] == "MZ015"
        fact = data["evidence"][key]["structured_payload"]
        assert fact["regulatory_finding"] == "noncovered_listing"
    assert data["evidence"]["ipl-mz015-book"]["change_kind"] == "carry_forward"
    evidence = data["evidence"]
    assert (
        evidence["iol-deduction-2026"]["structured_payload"]["iol_exclusion_krw"]
        == 129300
    )
    assert (
        evidence["iol-deduction-2027"]["structured_payload"]["iol_exclusion_krw"]
        == 139400
    )
    assert evidence["piggyback-note-2027"]["change_kind"] == "carry_forward"
    for key, values in [
        ("schlemm-copay-evidence", {"자504차(1)", "50%", "250098"}),
        ("mogad-plex-269", {"acute_MOGAD", "concurrent_IVIG_excluded"}),
        ("uveitis-adalimumab-2026", {"first_assessment_wk6", "reassess_every_8w"}),
        ("uveitis-dex-700", {"one_per_eye", "additional_requires_opinion"}),
        ("vabysmo-pfs-basis", {"2026-42", "2026-69", "2026-04-01"}),
    ]:
        assert values <= {s["quote_or_value"] for s in evidence[key]["claim_spans"]}


@pytest.mark.parametrize("ref", ["ipl-mz015-listing", "rpe65-coverage#denial-atrophy"])
def test_unrelated_citation_rejected(catalog, tmp_path, ref):
    shutil.copytree(ROOT / "content/topics", tmp_path / "topics")
    retina = tmp_path / "topics/retina.md"
    retina.write_text(retina.read_text() + "\n{{" + ref + "}}\n")
    with pytest.raises(ValueError, match="invalid topic citations"):
        read_topics(retina.parent, catalog)


def test_contemporaneous_laser_warning_and_glaucoma_oct_scope(snapshot):
    with closing(readonly(snapshot)) as db:
        then = date(2010, 1, 1)
        laser = as_of(db, then, known_at=then, entity_id="disease:retinal_detachment")
        warning = next(
            r for r in laser["assertions"] if r["assertion_id"] == "rd-laser-outpatient"
        )
        assert "2017-118" not in str(warning["pitfall_warnings"])
        glaucoma = as_of(db, date(2027, 1, 1), entity_id="disease:glaucoma")
        assert "oct-glaucoma-duplicates" in {
            r["assertion_id"] for r in glaucoma["assertions"]
        }


def test_undated_device_wording_is_known_only_from_the_snapshot(snapshot):
    with closing(readonly(snapshot)) as db:

        def labels(cutoff):
            result = as_of(
                db,
                date(2027, 1, 1),
                indication="disease:myopia",
                known_at=cutoff,
            )
            return {
                r["assertion_id"]
                for r in result["assertions"]
                if r["track"] == "mfds_label"
            }

        before = labels(date(2026, 12, 28))
        assert "fargo-withdrawal" in before
        assert {"dims-label", "ortho-k-label"}.isdisjoint(before)
        assert {"dims-label", "ortho-k-label"} <= labels(date(2026, 12, 29))


def test_cornea_materials_and_technology_assessment_have_distinct_cutoffs(snapshot):
    with closing(readonly(snapshot)) as db:

        def rules(subject, day):
            return {
                a["assertion_id"]: a
                for a in as_of(db, date.fromisoformat(day), entity_id=subject)[
                    "assertions"
                ]
            }

        prior = rules("proc:corneal_transplantation", "2027-05-31")
        assert prior["cornea-material-trephine"]["valid_to"] == "2027-05-31"
        assert "cornea-trephine-suspension" not in prior
        after = rules("proc:corneal_transplantation", "2027-06-01")
        assert "cornea-material-trephine" not in after
        assert {
            e["artifact_id"] for e in after["cornea-trephine-suspension"]["evidence"]
        } == {"mohw-2026-240-xlsx", "mohw-2026-240-hwpx"}
        for name, procedure in [
            ("cxl", "corneal_crosslinking"),
            ("icrs", "intracorneal_ring_segments"),
        ]:
            rows = rules("proc:" + procedure, "2027-06-01")
            assert rows["cornea-material-" + name]["valid_to"] is None
            item = rows["cornea-" + name + "-assessment"]
            assert item["track"] == "clinical_evidence"
            assert {e["layer"] for e in item["evidence"]} == {"clinical_evidence"}


def test_conditional_pricing_review_does_not_clear_the_inebilizumab_gap(snapshot):
    with closing(readonly(snapshot)) as db:
        for day in [date(2025, 10, 2), date(2026, 11, 30), date(2026, 12, 1)]:
            rows = as_of(db, day, entity_id="drug:inebilizumab_100mg")["assertions"]
            (rule,) = [r for r in rows if r["track"] == "hira_coverage"]
            assert rule["status"] == "unverified_gap"
            assert rule["gap_flags"] == ["label_without_reimbursement"]


def test_corneal_allograft_mmf_uses_notice_date_before_hira_republication(snapshot):
    with closing(readonly(snapshot)) as db:

        def rules(day):
            return {
                a["assertion_id"]: a
                for a in as_of(
                    db,
                    date(2025, 10, 1),
                    known_at=day,
                    entity_id="drug:mycophenolate",
                    indication="proc:corneal_transplantation",
                )["assertions"]
            }

        assert rules(date(2025, 9, 25))["cornea-mmf-2018"]["valid_to"] is None
        sept = rules(date(2025, 9, 26))["cornea-mmf-2025"]
        assert "mohw-cornea-2025-169-5" in {e["artifact_id"] for e in sept["evidence"]}
        assert all(e["published_at"] <= "2025-09-26" for e in sept["evidence"])


def test_conjunctivochalasis_electrode_starts_after_the_glaucoma_only_notices(catalog):
    for key in ("mohw-notice-2022-223", "mohw-notice-2023-54"):
        assert "결막이완" not in catalog.titles[key]
    listing = catalog.events["mohw-notice-2023-118"]
    initial = catalog.assertions["material-i0810001-2023"]
    assert listing.lifecycle_dates.effective_from == initial.valid_from == date(2023, 7, 1)
    assert listing.lifecycle_dates.effective_to == initial.valid_to == date(2025, 3, 31)
    assert listing.lifecycle_stage == "superseded"


def test_icga_listing_precedes_coverage_conditions(snapshot):
    with closing(readonly(snapshot)) as db:

        def known_on(day):
            result = as_of(db, date(2020, 9, 1), known_at=day, entity_id="proc:icga")
            return {r["assertion_id"] for r in result["assertions"]}

        assert not known_on(date(2020, 7, 29))
        listed = {"icga-classification", "act-ez795-2020"}
        assert known_on(date(2020, 7, 30)) == listed
        assert known_on(date(2020, 8, 13)) == listed
        assert known_on(date(2020, 8, 14)) == listed | {"icga-repeat"}


def test_visual_test_denials_follow_publication_and_outlive_a_fee_book(snapshot):
    with closing(readonly(snapshot)) as db:

        def cases(procedure, day):
            rows = as_of(db, date(2027, 1, 1), known_at=day, entity_id=procedure)["assertions"]
            return {
                item["evidence_id"]: item["structured_payload"]["outcome"]
                for row in rows
                for item in row["evidence"]
                if item["role"] == "precedent"
            }

        for procedure in ("proc:electroretinography", "proc:visual_evoked_potential"):
            assert not cases(procedure, date(2015, 8, 30))
            assert cases(procedure, date(2015, 8, 31)) == {
                "preop-erg-vep-2015-a": "denied",
                "preop-erg-vep-2015-b": "denied",
            }

        before = date(2024, 3, 28)
        public = date(2024, 3, 29)
        assert not cases("proc:keratometry", before)
        assert not cases("proc:slit_lamp_staining", before)
        assert not cases("proc:multifocal_erg", before)
        assert cases("proc:multifocal_erg", public) == {
            "visual-02-multifocal-erg": "denied",
            "visual-03-multifocal-erg": "denied",
        }
        keratometry = cases("proc:keratometry", public)
        assert keratometry["visual-06-keratometry"] == "denied"
        assert keratometry["visual-07-keratometry"] == "approved"
        assert cases("proc:slit_lamp_staining", public)["visual-05-staining"] == "denied"
        assert cases("proc:tear_breakup_test", public)["visual-05-staining"] == "denied"


def test_fluorescein_exclusion_was_clarified_when_noninvasive_tbut_was_added(catalog):
    exclusion = catalog.evidence["tbut-fluorescein-combined"]
    assert exclusion.change_kind == "carry_forward"
    assert exclusion.prior_evidence_id == "tbut-combined-2018"
    assert catalog.evidence["noninvasive-tbut"].change_kind == "new"
    assert catalog.evidence["meibography-code"].change_kind == "new"


def test_announced_delisting_bounds_the_price_before_an_intervening_repricing(snapshot):
    # February announced a June deletion. Only in March was an April price announced.
    with closing(readonly(snapshot)) as db:
        def item(day, known):
            result = as_of(
                db, date.fromisoformat(day), entity_id="device:lacrimal_intubation_set",
                known_at=date.fromisoformat(known),
            )
            row, = (
                r for r in result["assertions"]
                if r["qualifiers"].get("material_code") == "I0201046"
            )
            return row

        assert item("2013-06-01", "2013-02-18")["valid_to"] is None
        announced = item("2013-06-01", "2013-02-19")
        assert announced["evidence"][0]["structured_payload"]["regulatory_finding"] == "delisted"
        march = item("2013-04-01", "2013-03-17")
        assert (march["valid_to"], march["end_observed_at"]) == ("2013-05-31", "2013-02-19")
        assert march["evidence"][0]["structured_payload"]["listed_ceiling_krw"] == 100470
        assert item("2013-03-31", "2013-03-18")["valid_to"] == "2013-03-31"
        april = item("2013-04-01", "2013-03-18")
        assert [
            e["structured_payload"]["listed_ceiling_krw"] for e in april["evidence"]
            if "listed_ceiling_krw" in e["structured_payload"]
        ] == [96610]
        assert april["valid_to"] == "2013-05-31"
        # Only the comparison workbook contains both prices on this row.
        comparison, = (
            e for e in april["evidence"] if "listed_ceiling_krw" in e["structured_payload"]
        )
        assert comparison["source_url"].endswith("list_no=321591&seq=3")


def test_lacrimal_price_expiry_was_public_before_the_next_amount(snapshot):
    with closing(readonly(snapshot)) as db:

        def quotes(day, known):
            rows = as_of(
                db,
                date.fromisoformat(day),
                entity_id="device:lacrimal_intubation_set",
                known_at=date.fromisoformat(known),
            )["assertions"]
            return {
                a["qualifiers"]["material_code"]: a
                for a in rows
                if "material_code" in a["qualifiers"]
            }

        april = quotes("2026-04-27", "2026-04-23")
        assert april["I0201073"]["valid_to"] == "2026-12-31"
        assert april["I0201073"]["end_observed_at"] == "2026-04-23"
        assert not april["I0201318"]["valid_to"]
        assert "I0201073" not in quotes("2027-01-01", "2026-12-27")
        replacement = quotes("2027-01-01", "2026-12-28")["I0201073"]
        assert {
            e["structured_payload"].get("listed_ceiling_krw")
            for e in replacement["evidence"]
            if "listed_ceiling_krw" in e["structured_payload"]
        } == {105_650}


def test_same_day_cryo_decisions_were_published_in_two_batches(snapshot):
    with closing(readonly(snapshot)) as db:

        def denials(known):
            rows = as_of(
                db,
                date(2015, 2, 11),
                entity_id="proc:retinal_cryopexy",
                known_at=known,
            )["assertions"]
            return {
                e["evidence_id"]
                for row in rows
                for e in row["evidence"]
                if e["role"] == "precedent"
            }

        first = {"endolaser-cryo-denial", "endolaser-cryo-denial-b"}
        assert not denials(date(2015, 8, 30))
        assert denials(date(2015, 8, 31)) == denials(date(2015, 11, 29)) == first
        assert denials(date(2015, 11, 30)) == first | {"endolaser-cryo-denial-nov"}


def test_additional_cryo_denials_do_not_apply_to_retinal_repair_or_base_fees(snapshot):
    with closing(readonly(snapshot)) as db:
        for day, version in [
            (date(2016, 11, 1), "2016"),
            (date(2019, 1, 1), "2019"),
            (date(2023, 3, 29), "2023"),
            (date(2026, 3, 5), "2023"),
        ]:
            rows = as_of(
                db, day, indication="proc:retinal_detachment_repair", known_at=day
            )["assertions"]
            assert {f"cryo-rd-{version}", f"vitrectomy-combined-{version}"} <= {
                row["assertion_id"] for row in rows
            }
            assert not any(
                item["evidence_id"].startswith("endolaser-cryo-denial")
                for row in rows
                for item in row["evidence"]
            )

        for procedure in ("proc:retinal_cryopexy", "proc:endolaser"):
            rows = as_of(db, date(2026, 3, 5), entity_id=procedure)["assertions"]
            assert {
                row["assertion_id"]
                for row in rows
                for item in row["evidence"]
                if item["evidence_id"].startswith("endolaser-cryo-denial")
            } == {"cryo-endolaser"}


def test_rpe65_review_volumes_are_separate_from_repeat_response_assessments(snapshot):
    with closing(readonly(snapshot)) as db:
        def read(known):
            return {
                a["assertion_id"]: a["evidence"]
                for a in as_of(
                    db, date(2026, 12, 29), entity_id="drug:luxturna", known_at=known
                )["assertions"]
            }

        def decisions(known):
            cases = {}
            for item in read(known)["rpe65-coverage"]:
                if item["role"] != "precedent":
                    continue
                facts = item["structured_payload"]
                key = (facts["review_stage"], facts["outcome"])
                cases[key] = cases.get(key, 0) + facts["case_count"]
                assert facts["review_date"] < item["published_at"] <= known.isoformat()
            return cases

        yes = ("prior_authorization", "approved")
        no = ("prior_authorization", "denied")
        appeal = ("appeal", "denied")
        assert decisions(date(2024, 3, 28)) == {}
        assert decisions(date(2024, 3, 29)) == {yes: 2, no: 1}
        assert decisions(date(2025, 2, 26)) == {yes: 5, no: 2}
        assert decisions(date(2025, 2, 27)) == {yes: 6, no: 2, appeal: 1}
        assert decisions(date(2026, 3, 2)) == {yes: 7, no: 2, appeal: 1}
        assert decisions(date(2026, 3, 3)) == {yes: 8, no: 3, appeal: 1}
        assert "rpe65-response-202609" not in read(date(2026, 9, 16))
        assessments = {}
        for key, items in read(date(2026, 9, 17)).items():
            if key.startswith("rpe65-response-"):
                (support,) = items
                facts = support["structured_payload"]
                assert support["role"] == "support" and "outcome" not in facts
                assessments[support["published_at"]] = (
                    facts["case_count"], facts["met_criterion_count"]
                )
        assert assessments == {
            "2024-10-31": (4, 2), "2025-08-29": (6, 3),
            "2026-03-31": (2, 1), "2026-09-17": (4, 2),
        }


@pytest.mark.parametrize("procedure", ["proc:aqp4_antibody", "proc:mog_antibody"])
def test_antibody_reading_is_a_condition_even_before_the_2026_book(snapshot, procedure):
    with closing(readonly(snapshot)) as db:
        for known in (date(2026, 3, 4), date(2026, 3, 5)):
            results = as_of(db, date(2026, 1, 1), known_at=known, entity_id=procedure)
            condition, = (
                row for row in results["assertions"]
                if row["qualifiers"].get("scope") == "specialist_reading"
            )
            assert "경우에만 산정" in condition["summary_ko"]
            facts = [ev["structured_payload"] for ev in condition["evidence"]]
            assert any(
                fact.get("requires_specialist_report") and fact["specialist_reading_pct"] == 10
                for fact in facts
            )
            assert all(ev["published_at"] <= known.isoformat() for ev in condition["evidence"])
            assert (condition["observed_at"] == "2026-03-05") == (known == date(2026, 3, 5))


def test_vitrectomy_fee_uses_the_notice_and_dated_files_not_the_printed_discrepancy(snapshot):
    with closing(readonly(snapshot)) as db:
        def lookup(day, known):
            return {
                r["assertion_id"]: r
                for r in as_of(
                    db, day, known_at=known, entity_id="proc:vitrectomy"
                )["assertions"]
            }

        for year in range(2020, 2028):
            first = date(year, 1, 1)
            rule = lookup(first, first)[f"act-s5121-{year}"]
            assert {
                e["structured_payload"]["relative_points"] for e in rule["evidence"]
            } == {10669.04 if year < 2024 else 12269.40}

        first = date(2024, 1, 1)
        assert "act-s5121-2024" not in lookup(first, date(2023, 10, 9))
        (annex,) = lookup(first, date(2023, 10, 10))["act-s5121-2024"]["evidence"]
        assert annex["change_kind"] == "substantive_change"
        assert "제1편 제2부!F8903" in annex["locators"]
        first = date(2026, 1, 1)
        get_fee = "act-s5121-2026"
        assert get_fee not in lookup(first, date(2025, 12, 30))
        before = lookup(first, first)[get_fee]
        assert "12,269.40점" in before["summary_ko"]
        assert {e["published_at"] for e in before["evidence"]} == {"2023-10-10", "2025-12-31"}
        revised = lookup(first, date(2026, 1, 2))[get_fee]
        assert any("의치과_급여_전체!O394352" in e["locators"] for e in revised["evidence"])
        assert "vitrectomy-book-note" not in lookup(first, date(2026, 3, 4))
        after = lookup(first, date(2026, 3, 5))
        assert after[get_fee] == revised
        note = after["vitrectomy-book-note"]
        assert "12,269.49점" in note["summary_ko"]
        book = next(e for e in note["evidence"] if e["artifact_id"] == "hira-fee-book-2026-01")
        assert "relative_points" not in book["structured_payload"]


@pytest.mark.parametrize(
    ("entity", "code", "limit", "value", "old", "new"),
    [
        ("proc:fundus_examination", "E6660", "weekly_max", 2, 51.45, 59.17),
        ("proc:slit_lamp_staining", "EY792", "weekly_max", 2, 40.57, 46.66),
        (
            "proc:fluorescein_angiography",
            "E6682",
            "minimum_field_degrees",
            135,
            887.41,
            1020.52,
        ),
    ],
)
def test_repricing_preserves_the_preexisting_exam_limits(
    snapshot, entity, code, limit, value, old, new
):
    with closing(readonly(snapshot)) as db:
        for day, points in [(date(2023, 12, 31), old), (date(2024, 1, 1), new)]:
            evidence = [
                e
                for row in as_of(db, day, entity_id=entity, known_at=day)["assertions"]
                for e in row["evidence"]
                if e["structured_payload"].get("edi_act_code") == code
            ]
            assert {
                p["relative_points"]
                for e in evidence
                if "relative_points" in (p := e["structured_payload"])
            } == {points}
            notes = [e for e in evidence if limit in e["structured_payload"]]
            assert {e["structured_payload"][limit] for e in notes} == {value}
            if day.year == 2024:
                assert {e["change_kind"] for e in notes} == {"carry_forward"}


def test_ophthalmology_casebook_appears_at_publication_before_repository_deposit(
    snapshot,
):
    with closing(readonly(snapshot)) as db:
        for day in (date(2019, 7, 1), date(2019, 7, 2)):
            rows = as_of(db, day, entity_id="disease:strabismus", known_at=day)[
                "assertions"
            ]
            precedents = {
                e["evidence_id"]
                for row in rows
                for e in row["evidence"]
                if e["role"] == "precedent"
            }
            assert precedents == (
                set() if day.day == 1 else {"strabismus-head-tilt-denial"}
            )


@pytest.mark.parametrize(
    "code,generic,procedure,criterion,issued,effective",
    [
        (
            "E6672", "proc:anterior_segment_photography", "proc:meibography",
            "meibography-code", date(2020, 11, 30), date(2020, 12, 1),
        ),
        (
            "S5346", "proc:conjunctivoplasty", "proc:rf_conjunctivochalasis",
            "cch-rf-criteria", date(2023, 6, 30), date(2023, 7, 1),
        ),
    ],
)
def test_generic_fee_predates_its_specific_use(
    snapshot, code, generic, procedure, criterion, issued, effective
):
    with closing(readonly(snapshot)) as db:

        def fees(entity, day, known):
            return [
                row for row in as_of(db, day, entity_id=entity, known_at=known)["assertions"]
                if row["qualifiers"].get("edi_act_code") == code
            ]

        before = issued - timedelta(days=1)
        assert not fees(procedure, issued, effective)
        assert not fees(procedure, effective, before)
        assert len(fees(generic, issued, before)) == 1
        mapped, = fees(procedure, effective, issued)
        assert criterion in {e["evidence_id"] for e in mapped["evidence"]}
        assert mapped["valid_from"] == effective.isoformat()


def test_corneal_fees_do_not_project_past_the_table_year(snapshot):
    with closing(readonly(snapshot)) as db:
        for procedure in ("proc:corneal_transplantation", "proc:limbal_cell_transplantation"):
            rows = as_of(
                db, date(2026, 1, 1), entity_id=procedure, known_at=date(2025, 12, 30)
            )["assertions"]
            assert not any(r["qualifiers"].get("edi_act_code") for r in rows)


def test_corneal_laser_copay_precedes_detailed_indication(snapshot):
    with closing(readonly(snapshot)) as db:

        def laser(day, known):
            return {
                row["assertion_id"]: row
                for row in as_of(
                    db, day, entity_id="proc:corneal_photocoagulation", known_at=known
                )["assertions"]
            }

        start = date(2024, 3, 1)
        assert "act-s5375-2024" not in laser(date(2024, 2, 29), start)
        assert "act-s5375-2024" not in laser(start, date(2024, 2, 6))
        early = laser(start, date(2024, 2, 7))
        assert "cornea-laser-benefit" not in early
        assert any(
            e["structured_payload"].get("copay_rate_pct") == 80
            for e in early["act-s5375-2024"]["evidence"]
        )
        assert "cornea-laser-benefit" in laser(start, date(2024, 2, 29))


def test_historical_fee_points_to_the_cases_visible_at_the_cutoff(snapshot):
    with closing(readonly(snapshot)) as db:

        def cases(entity, year, known):
            return {
                rule["qualifiers"]["edi_act_code"]: {
                    e["evidence_id"] for e in rule["evidence"] if e["role"] == "precedent"
                }
                for rule in as_of(
                    db, date(year, 8, 17), entity_id=entity, known_at=known
                )["assertions"]
                if "edi_act_code" in rule["qualifiers"]
            }

        for year in (2020, 2025):
            assert cases("proc:strabismus_surgery", year, date(year, 8, 17)) == {
                code: {"strabismus-head-tilt-denial"}
                for code in ("S5173", "S5174", "S5175", "S5176")
            }

        assert cases("proc:ophthalmic_biometry", 2023, date(2024, 3, 28)) == {
            "E7800": set(),
            "E7801": set(),
        }
        assert cases("proc:ophthalmic_biometry", 2023, date(2024, 3, 29)) == {
            "E7800": set(),
            "E7801": {"visual-07-biometry"},
        }


def test_fst_listing_precedes_the_annual_and_bilateral_limits(snapshot):
    with closing(readonly(snapshot)) as db:
        def fst(known):
            return {
                r["assertion_id"]: r
                for r in as_of(
                    db, date(2024, 6, 1), known_at=known, entity_id="proc:full_field_light_threshold"
                )["assertions"]
            }

        assert not fst(date(2024, 5, 9))
        assert set(fst(date(2024, 5, 10))) == {"act-e6761-2024"}
        assert set(fst(date(2024, 5, 30))) == {"act-e6761-2024"}
        current = fst(date(2024, 5, 31))
        assert current["act-e6761-2024"]["evidence"][0]["structured_payload"]["relative_points"] == 318.96
        limits = current["fst-criteria"]["evidence"][0]["structured_payload"]
        assert (limits["annual_max"], limits["bilateral_claim_limit"]) == (4, 1)
