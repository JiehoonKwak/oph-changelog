"""Keep surgical classification, copay and product prices on separate timelines."""

from contextlib import closing
from datetime import date

from oph_changelog.compile_db import as_of, readonly


def test_migs_split_and_copay_revisions(snapshot):
    with closing(readonly(snapshot)) as db:

        def routes(day, known=None):
            rows = as_of(
                db,
                date.fromisoformat(day),
                entity_id="proc:migs",
                known_at=date.fromisoformat(known) if known else None,
            )["assertions"]
            return {
                row["assertion_id"]
                for row in rows
                if row["track"] == "hira_coverage"
                and "material_classes" not in row["qualifiers"]
            }

        initial = {"schlemm-2017", "schlemm-rate-2017"}
        codes = {"stent-routes-2020", "subconj-code-2020"}
        split = codes | {"schlemm-rate-2020", "subconj-rate-2020"}
        reviewed = codes | {"stent-review-2025", "subconj-review-2025"}
        current = codes | {"schlemm-copay", "subconj-copay"}
        jan = initial | {"act-s5039-2020-jan"}
        prices_2020 = {"act-s5038-2020", "act-s5039-2020"}
        prices_2025 = {"act-s5038-2025", "act-s5039-2025"}
        prices_2026 = {"act-s5038-2026", "act-s5039-2026"}
        prices_2027 = {"act-s5038-2027", "act-s5039-2027"}
        assert routes("2020-01-31") == routes("2020-02-01", "2020-01-06") == jan
        assert routes("2020-02-01", "2020-01-07") == split | prices_2020
        assert routes("2025-03-31") == routes("2025-04-01", "2025-03-30") == split | prices_2025
        assert routes("2025-04-01", "2025-03-31") == reviewed | prices_2025
        assert routes("2026-12-23") == reviewed | prices_2026
        assert routes("2027-01-01", "2026-12-10") == reviewed
        assert routes("2027-01-01", "2026-12-11") == reviewed | prices_2027
        assert routes("2027-01-01", "2026-12-22") == reviewed | prices_2027
        assert routes("2026-12-24", "2026-12-23") == current | prices_2026
        assert routes("2027-01-01", "2026-12-23") == current | prices_2027
        assert routes("2027-01-01") == current | prices_2027


def test_istent_price_uses_both_publication_and_effective_dates(snapshot):
    with closing(readonly(snapshot)) as db:

        def ceiling(day, known):
            rows = as_of(db, day, entity_id="device:istent", known_at=known)[
                "assertions"
            ]
            [price] = [
                row
                for row in rows
                if row["qualifiers"].get("material_code") == "I0601073"
            ]
            [citation] = price["evidence"]
            return citation["structured_payload"]["listed_ceiling_krw"]

        published = date(2026, 4, 23)
        effective = date(2026, 4, 27)
        assert ceiling(effective, date(2026, 4, 22)) == 1_049_400
        assert ceiling(date(2026, 4, 26), published) == 1_049_400
        assert ceiling(effective, published) == 1_070_380


def test_glazol_s_revision_and_delisting_stay_on_the_same_single_use_tube(snapshot):
    with closing(readonly(snapshot)) as db:

        def history(day, known):
            [row] = as_of(
                db,
                date.fromisoformat(day),
                entity_id="drug:dt_649508121",
                known_at=date.fromisoformat(known),
            )["assertions"]
            return {
                e["artifact_id"]: e["structured_payload"].get("listed_ceiling_krw")
                or e["structured_payload"]["regulatory_finding"]
                for e in row["evidence"]
            }

        first = {"list-2022-41": 763}
        revised = first | {"list-2022-41-correction": 763}
        assert history("2022-03-01", "2022-02-21") == first
        assert history("2022-03-01", "2022-02-23") == revised
        assert history("2026-11-01", "2026-10-26") == revised
        assert history("2026-10-31", "2026-10-27") == revised
        assert history("2026-11-01", "2026-10-27") == {"list-2026-219": "delisted"}


def test_new_stent_route_does_not_backdate_the_code_or_reprice_schlemm(snapshot):
    with closing(readonly(snapshot)) as db:
        def stents(day, known):
            return {
                r["qualifiers"]["edi_act_code"]: (
                    r["qualifiers"]["classification"],
                    r["evidence"][0]["structured_payload"]["relative_points"],
                )
                for r in as_of(db, day, known_at=known, entity_id="proc:migs")["assertions"]
                if r["qualifiers"].get("edi_act_code") in {"S5038", "S5039"}
            }

        jan, feb = date(2020, 1, 31), date(2020, 2, 1)
        before = {"S5039": ("자504차", 2869.97)}
        assert stents(jan, jan) == before
        assert stents(feb, date(2020, 1, 6)) == before
        assert stents(feb, date(2020, 1, 7)) == {
            "S5038": ("자504차(2)", 2869.97),
            "S5039": ("자504차(1)", 2869.97),
        }


def test_april_master_repeats_the_valve_notice_without_a_second_increase(snapshot):
    with closing(readonly(snapshot)) as db:
        rows = as_of(
            db,
            date(2026, 4, 27),
            entity_id="device:ahmed_glaucoma_valve",
            known_at=date(2026, 4, 23),
        )["assertions"]
    ceilings = {}
    for row in rows:
        if code := row["qualifiers"].get("material_code"):
            ceilings[code] = {
                e["artifact_id"]: (e["change_kind"], e["structured_payload"]["listed_ceiling_krw"])
                for e in row["evidence"]
            }
    assert ceilings == {
        code: {
            "mohw-2026-04-fx": ("substantive_change", amount),
            "hira-stent-master-53124": ("carry_forward", amount),
        }
        for code, amount in [("I0601005", 504930), ("I0601006", 605910)]
    }
