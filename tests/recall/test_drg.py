"""Clinical recall 004. Exercise ZIP metadata and real XLSX cells even offline."""

import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
from bs4 import BeautifulSoup
from openpyxl import Workbook

from oph_changelog.parsers.hira_drg_xlsx import parse_drg_points, parse_drg_zip

TESTS = Path(__file__).resolve().parents[1]
PROBE = TESTS.parent / "synced/raw-cache/probes/drg_2027_01_01_daily_fee.zip"
BASIC = "1_기본/붙임2_본인부담 20%(10원미만 4사5입).xlsx"


def _xlsx(book):
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def _synthetic_zip(path):
    facts = json.loads((TESTS / "fixtures/drg_2027.json").read_text())
    daily = Workbook()
    daily.active.title = "질병군명칭"
    for tier, codes in facts["daily"].items():
        sheet = daily.create_sheet(tier)
        sheet.append([None] * 5 + ["보험자/본인", "입원일수"])
        sheet.append([None] * 6 + ["1일", "2일"])
        decoy = {"O01600": [[100, 110], [80, 88], [20, 22]]}
        for code, (total, insurer, patient) in (codes | decoy).items():
            schedule = [code, "2027-01-01", "2027-12-31", "기본", "20"]
            sheet.append([*schedule, "전체", *map(str, total)])
            sheet.append([None] * 5 + ["보험자", *map(str, insurer)])
            sheet.append([None] * 5 + ["본인", *map(str, patient)])
    points = Workbook()
    sheet = points.active
    sheet.title = "DRG 일자별 수가조회"
    sheet.append([None] * 5 + ["점수당단가"] + [None] * 6 + ["기준점수"])
    sheet.append(
        [None] * 5
        + ["병원", "의원", "요양·정신"]
        + [None] * 4
        + ["상급", "종합", "병원", "의원"]
    )
    for code, values in facts["points"].items():
        sheet.append([code] + [None] * 4 + facts["factors"] + [None] * 4 + values)

    # Use equal-width bytes in local and central headers to model an unflagged
    # CP949 member alongside a UTF-8 member without depending on private zipfile APIs.
    encoded = BASIC.encode("cp949")
    placeholder = "X" * len(encoded)
    with ZipFile(path, "w") as archive:
        archive.writestr(placeholder, _xlsx(daily))
        archive.writestr("붙임1_DRG별 점수.xlsx", _xlsx(points))
        archive.writestr(
            "4_고위험분만 가산/붙임28_본인부담 0%.xlsx", b"unrelated layout"
        )
    path.write_bytes(path.read_bytes().replace(placeholder.encode(), encoded))
    return path


@pytest.fixture(params=["fixture"] + (["probe"] if PROBE.exists() else []))
def drg_zip(request, tmp_path):
    return PROBE if request.param == "probe" else _synthetic_zip(tmp_path / "daily.zip")


@pytest.mark.raw_cache
def test_drg_baseline(drg_zip):
    fees = parse_drg_zip(drg_zip, copay_rate_pct=20, time_modifier="기본")
    assert {r.code for r in fees} == (
        {f"C05{i}0{j}" for i in range(1, 5) for j in range(3)}
        if drg_zip == PROBE
        else {"C05100", "C05101"}
    )
    baseline = {(r.facility_tier, r.code): r for r in fees if r.stay_days == 1}
    expected = {
        "상급종합": (1272400, 1435820),
        "종합병원": (1129910, 1285460),
        "병원": (1055930, 1144280),
        "의원": (1037190, 1131980),
        "요양·정신병원": (1063410, 1152390),
    }
    for tier, totals in expected.items():
        assert (
            tuple(baseline[tier, code].total_krw for code in ("C05100", "C05101"))
            == totals
        )
    clinic = baseline["의원", "C05100"]
    assert (clinic.insurer_krw, clinic.patient_krw) == (830220, 206970)
    assert (clinic.effective_from, clinic.effective_to) == (
        date(2027, 1, 1),
        date(2027, 12, 31),
    )
    assert clinic.sheet_cell_locator.endswith(f"{BASIC}#의원!G3:G5")
    assert any(
        r.sheet_cell_locator.endswith("#의원!H6:H8")
        and r.stay_days == 2
        and r.total_krw == 1161430
        for r in fees
    )
    points = parse_drg_points(drg_zip)
    nominal = points["C05100", "의원"]
    assert nominal.sheet_cell_locator.endswith("DRG 일자별 수가조회!P3,G3")
    assert nominal.nominal_krw == 1037780
    assert nominal.difference_krw(clinic.total_krw) == -590
    assert points["C05101", "종합병원"].conversion_factor_krw == Decimal("84.7")
    assert ("C05100", "요양·정신병원") not in points


@pytest.mark.raw_cache
def test_all_ophthalmology_schedules(drg_zip, catalog):
    fees = parse_drg_zip(drg_zip)
    keys = {
        (r.code, r.facility_tier, r.copay_rate_pct, r.time_modifier, r.stay_days)
        for r in fees
    }
    if drg_zip == PROBE:
        rows = {
            f.sheet_cell_locator: f
            for f in catalog.fees
            if f.artifact_id == "hira-bbs-12448-drg-zip"
        }
        points = parse_drg_points(drg_zip)
        for f in fees:
            if f.code in {"C05100", "C05101"}:
                stored = rows.pop(f.sheet_cell_locator)
                assert asdict(f) == stored.model_dump(include=set(asdict(f)))
                pair = points.get((f.code, f.facility_tier))
                assert (
                    stored.base_points,
                    stored.conversion_factor_krw,
                    stored.points_locator,
                ) == (
                    (
                        pair.base_points,
                        pair.conversion_factor_krw,
                        pair.sheet_cell_locator,
                    )
                    if pair
                    else (None, None, None)
                )
        assert not rows
        assert len(keys) == len(fees) == 12 * 5 * 5 * 2 * 30
        assert {r.copay_rate_pct for r in fees} == {3, 5, 7, 14, 20}
        assert {r.time_modifier for r in fees} == {"기본", "야간공휴"}
        assert {r.stay_days for r in fees} == set(range(1, 31))
    else:
        assert len(keys) == len(fees) == 2 * 5 * 2


def test_annual_drg_points_match_cited_cells_and_daily_table(snapshot, catalog):
    exported = json.loads((snapshot.parent / "web/fees.json").read_text())
    points = {
        (p["effective_from"], p["code"], p["facility_tier"]): p
        for p in exported["points"]
    }
    expected = {
        (f"{year}-01-01", code, tier)
        for year in range(2020, 2028)
        for code in ("C05100", "C05101")
        for tier in ("상급종합", "종합병원", "병원", "의원")
    }
    assert expected <= points.keys()
    assert len(points) == len(exported["points"])
    cells = {
        (e.artifact_id, span.locator): span.quote_or_value
        for e in catalog.evidence.values()
        for span in e.claim_spans
    }
    for row in points.values():
        assert cells[row["artifact_id"], row["points_locator"]] == row["base_points"]
        assert (
            row["observed_at"]
            == catalog.artifacts[row["artifact_id"]].published_at.isoformat()
        )
    for row in exported["rows"]:
        if row["base_points"] is not None:
            point = points[row["effective_from"], row["code"], row["facility_tier"]]
            assert point["base_points"] == row["base_points"]


@pytest.mark.raw_cache
def test_night_lookup_uses_general_hospital_column_and_actual_patient_share(catalog):
    cache = TESTS.parent / "synced/raw-cache"
    manifest = json.loads((TESTS / "fixtures/provenance.json").read_text())
    paths = {key: cache / name for name, key in manifest.items()}
    rows = {
        (f.code, f.stay_days, f.copay_rate_pct): f
        for f in catalog.fees
        if f.effective_from == date(2023, 1, 1)
        and f.time_modifier == "야간공휴"
        and f.facility_tier == "종합병원"
    }
    for days in range(1, 31):
        first = rows["C05100", days, 20]
        file = catalog.artifacts[first.artifact_id]
        assert file.artifact_role == "drg_fee_lookup"
        # The gross amount is also printed in the lower copay workbooks.
        for code in ("C05100", "C05101"):
            f = rows[code, days, 20]
            assert f.artifact_id == first.artifact_id
            assert f.total_krw == rows[code, days, 14].total_krw
            assert f.patient_krw != f.total_krw // 5
        path = paths[file.artifact_id]
        if not path.is_file():
            continue
        page = BeautifulSoup(path.read_bytes(), "html.parser")
        query = parse_qs(urlsplit(file.source_url).query)
        assert page.select_one("[name=adpDt]")["value"] == query["adpDt"][0]
        assert page.select_one("[name=ngtHolYn][checked]")
        assert page.select_one("[name=ipatDdcnt] option[selected]")["value"] == str(days)
        assert page.select_one("[name=qlfCrtrCd] option[selected]").get_text(strip=True) == "본인부담금 20%"
        labels = [h.get_text(strip=True) for h in page.select("table th")]
        total = labels.index("종합병원총진료비")
        patient = labels.index("종합병원본인부담금")
        for label in page.select("td .phide"):
            label.decompose()
        result = {
            cells[0]: cells
            for tr in page.select("table tr")
            if (cells := [td.get_text(strip=True) for td in tr.select("td")])
        }
        for code in ("C05100", "C05101"):
            f = rows[code, days, 20]
            assert result[code][total] == f"{f.total_krw:,}"
            assert result[code][patient] == f"{f.patient_krw:,}"


def test_undated_layout_reads_the_notice_period_and_leaves_missing_tier_empty(tmp_path):
    # 2022 columns A:B contain only code and payer. A headerless tier starting
    # with non-ophthalmic rows also occurs in HIRA #10050, attachment 7.
    book = Workbook()
    book.active.title = "종합병원"
    book.active["A126"] = "G09701"
    for tier in ("상급종합", "병원", "의원"):
        sheet = book.create_sheet(tier)
        sheet.append(["DRG 번호", "보험자/본인", "입원일수"])
        sheet.append([None, None, "1일"])
        sheet.append(["C05100", "전체", "1090420"])
        sheet.append([None, "보험자", "873080"])
        sheet.append([None, "본인", "217340"])
    path = tmp_path / "undated.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("기본/붙임2_본인부담 20%.xlsx", _xlsx(book))
    with pytest.raises(ValueError, match="undated"):
        parse_drg_zip(path)
    period = date(2022, 1, 1), date(2022, 12, 31)
    rows = parse_drg_zip(path, undated_period=period)
    assert [r.facility_tier for r in rows] == ["상급종합", "병원", "의원"]
    assert all((r.effective_from, r.effective_to) == period for r in rows)
    assert rows[-1].sheet_cell_locator.endswith("#의원!C3:C5")
