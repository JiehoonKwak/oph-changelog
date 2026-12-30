"""Read HIRA's DRG workbooks in place. The operational fee always wins."""

import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

_TIERS = ("상급종합", "종합병원", "병원", "의원", "요양·정신병원")
_OPH = re.compile(r"C05[0-9]{3}")
_MODIFIERS = {"기본": "기본", "야간": "야간공휴", "야간공휴": "야간공휴"}


@dataclass(frozen=True)
class DailyFee:
    code: str
    facility_tier: str
    effective_from: date
    effective_to: date
    copay_rate_pct: int
    time_modifier: str
    stay_days: int
    total_krw: int
    insurer_krw: int
    patient_krw: int
    sheet_cell_locator: str


@dataclass(frozen=True)
class DrgPoints:
    base_points: Decimal
    conversion_factor_krw: Decimal
    sheet_cell_locator: str

    @property
    def nominal_krw(self) -> int:
        """Simple baseline rounded to 10 won, excluding stay adjustments and add-ons."""
        product = self.base_points * self.conversion_factor_krw
        return int(product.quantize(Decimal("1E1"), rounding=ROUND_HALF_UP))

    def difference_krw(self, total_krw: int) -> int:
        return total_krw - self.nominal_krw


def _daily_rows(sheet, name, undated_period):
    rows = enumerate(sheet.values, start=1)
    _, headers = next(rows)
    _, days = next(rows)
    prefix = f"{name}#{sheet.title}!"
    # The 2023 night/holiday 20% general-hospital sheet starts at G09701
    # (row 126). Never infer ophthalmic prices from adjacent tiers.
    if not any(headers) and not any(days):
        if any(_OPH.fullmatch(str(r[0])) for _, r in rows):
            raise ValueError(f"{prefix} missing daily fee headers")
        return
    payer = headers.index("보험자/본인")
    if payer not in (1, 5) or headers[payer + 1] != "입원일수":
        raise ValueError(f"{prefix} unexpected daily fee layout")
    if payer == 1:
        # In 2022 the member name and notice supply the fields absent from B:E.
        schedule = _schedule(name)
        if not undated_period or not schedule or undated_period[0] > undated_period[1]:
            raise ValueError(
                f"{prefix} undated worksheet needs --undated-period START END and a schedule in the filename"
            )
    columns = {}
    for index, label in enumerate(days[payer + 1 :], start=payer + 1):
        match = re.fullmatch(r"(\d+)일", str(label))
        if not match or int(match[1]) in columns:
            raise ValueError(f"{prefix}{get_column_letter(index + 1)}2 invalid day")
        columns[int(match[1])] = index

    for number, row in rows:
        if not _OPH.fullmatch(str(row[0])):
            continue
        group = [row, *(r for _, r in islice(rows, 2))]
        if [r[payer] for r in group] != ["전체", "보험자", "본인"]:
            raise ValueError(
                f"{prefix}{get_column_letter(payer + 1)}{number} incomplete DRG payer group"
            )
        code = row[0]
        if payer == 1:
            start, end = undated_period
            rate, modifier = schedule
        else:
            start, end = date.fromisoformat(row[1]), date.fromisoformat(row[2])
            modifier, rate = _MODIFIERS[row[3]], int(row[4])
        for day, index in columns.items():
            col = get_column_letter(index + 1)
            locator = f"{prefix}{col}{number}:{col}{number + 2}"
            total, insurer, patient = (int(str(r[index])) for r in group)
            if total != insurer + patient:
                raise ValueError(f"{locator} payer split differs from published total")
            yield DailyFee(
                code,
                sheet.title,
                start,
                end,
                rate,
                modifier,
                day,
                total,
                insurer,
                patient,
                locator,
            )


def _schedule(name):
    match = re.search(r"본인부담\s*(\d+)%[^/]*\.xlsx$", name)
    if match:
        return int(match[1]), "야간공휴" if "야간공휴" in name else "기본"


def parse_drg_xlsx(
    path: Path | BytesIO,
    *,
    member: str | None = None,
    undated_period: tuple[date, date] | None = None,
) -> list[DailyFee]:
    """Read a daily-fee table. Column E is a schedule type, not patient / total."""
    name = member or (path.name if isinstance(path, Path) else "workbook.xlsx")
    with closing(load_workbook(path, read_only=True, data_only=True)) as book:
        tiers = _TIERS if _TIERS[-1] in book.sheetnames else _TIERS[:4]
        return [
            fee
            for tier in tiers
            for fee in _daily_rows(book[tier], name, undated_period)
        ]


def parse_drg_zip(
    path: Path,
    *,
    copay_rate_pct: int | None = None,
    time_modifier: str | None = None,
    undated_period: tuple[date, date] | None = None,
) -> list[DailyFee]:
    """Read basic and night/holiday ophthalmology schedules without extracting files."""
    fees = []
    # Native ZIP decoding replaces the cp437 fallback with cp949, preserving UTF-8 flags.
    with ZipFile(path, metadata_encoding="cp949") as archive:
        for info in archive.infolist():
            name = info.filename
            # Specialty add-ons also include a rate in the workbook filename.
            if "/" in name and name.split("/")[-2] not in {"기본", "1_기본"}:
                continue
            if not (schedule := _schedule(name)):
                continue
            rate, modifier = schedule
            if copay_rate_pct is not None and rate != copay_rate_pct:
                continue
            if time_modifier is not None and modifier != time_modifier:
                continue
            rows = parse_drg_xlsx(
                BytesIO(archive.read(info)), member=name, undated_period=undated_period
            )
            if any(
                (r.copay_rate_pct, r.time_modifier) != (rate, modifier) for r in rows
            ):
                raise ValueError(f"{name} schedule differs from workbook cells")
            fees.extend(rows)
    if not fees:
        raise ValueError("No matching C05 daily fees in archive")
    return fees


def parse_drg_points(path: Path) -> dict[tuple[str, str], DrgPoints]:
    """Read 붙임1. No dedicated 요양·정신 base points are published in this sheet."""
    with ZipFile(path, metadata_encoding="cp949") as archive:
        (member,) = [
            n
            for n in archive.namelist()
            if re.search(r"DRG별 *점수\.xlsx(?:\.xlsx)?$", n)
        ]
        data = BytesIO(archive.read(member))
    points = {}
    with closing(load_workbook(data, read_only=True, data_only=True)) as book:
        sheet = book["DRG 일자별 수가조회"]
        rows = sheet.iter_rows()
        headers, tiers = next(rows), next(rows)
        headers = [cell.value for cell in headers]
        tiers = [cell.value for cell in tiers]
        base_idx = headers.index("기준점수")
        if (
            headers[5] != "점수당단가"
            or tiers[5:7] != ["병원", "의원"]
            or tiers[base_idx : base_idx + 4] != ["상급", "종합", "병원", "의원"]
        ):
            raise ValueError(
                f"{member} unexpected base point or conversion factor layout"
            )
        for row in rows:
            code = row[0].value
            if not _OPH.fullmatch(str(code)):
                continue
            for tier, base in zip(
                _TIERS[:4], row[base_idx : base_idx + 4], strict=True
            ):
                factor = row[6] if tier == "의원" else row[5]
                points[code, tier] = DrgPoints(
                    Decimal(str(base.value)),
                    Decimal(str(factor.value)),
                    f"{member}#{sheet.title}!{base.coordinate},{factor.coordinate}",
                )
    if not points:
        raise ValueError("No matching C05 base points in archive")
    return points
