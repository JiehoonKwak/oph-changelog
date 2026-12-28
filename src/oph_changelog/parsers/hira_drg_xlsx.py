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


def _daily_rows(sheet, name):
    rows = enumerate(sheet.values, start=1)
    _, headers = next(rows)
    _, days = next(rows)
    prefix = f"{name}#{sheet.title}!"
    if headers[5:7] != ("보험자/본인", "입원일수"):
        raise ValueError(f"{prefix}F1:G1 unexpected daily fee layout")
    columns = {}
    for index, label in enumerate(days[6:], start=6):
        match = re.fullmatch(r"(\d+)일", str(label))
        if not match or int(match[1]) in columns:
            raise ValueError(f"{prefix}{get_column_letter(index + 1)}2 invalid day")
        columns[int(match[1])] = index

    for number, row in rows:
        if not _OPH.fullmatch(str(row[0])):
            continue
        group = [row, *(r for _, r in islice(rows, 2))]
        if [r[5] for r in group] != ["전체", "보험자", "본인"]:
            raise ValueError(f"{prefix}F{number} incomplete DRG payer group")
        code, start, end, modifier, rate = row[:5]
        modifier = _MODIFIERS[modifier]
        start, end = date.fromisoformat(start), date.fromisoformat(end)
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
                int(rate),
                modifier,
                day,
                total,
                insurer,
                patient,
                locator,
            )


def parse_drg_xlsx(
    path: Path | BytesIO, *, member: str | None = None
) -> list[DailyFee]:
    """Read a daily-fee table. Column E is a schedule type, not patient / total."""
    name = member or (path.name if isinstance(path, Path) else "workbook.xlsx")
    with closing(load_workbook(path, read_only=True, data_only=True)) as book:
        return [fee for tier in _TIERS for fee in _daily_rows(book[tier], name)]


def parse_drg_zip(
    path: Path, *, copay_rate_pct: int | None = None, time_modifier: str | None = None
) -> list[DailyFee]:
    """Read basic and night/holiday ophthalmology schedules without extracting files."""
    fees = []
    # Native ZIP decoding replaces the cp437 fallback with cp949, preserving UTF-8 flags.
    with ZipFile(path, metadata_encoding="cp949") as archive:
        for info in archive.infolist():
            name = info.filename
            # HIRA puts specialty-specific workbooks (different columns) in 2_… onward.
            if re.search(r"(?:^|/)\d+_(?!기본/)[^/]+/", name):
                continue
            match = re.search(r"본인부담\s*(\d+)%[^/]*\.xlsx$", name)
            if not match:
                continue
            rate = int(match[1])
            modifier = "야간공휴" if "야간공휴" in name else "기본"
            if copay_rate_pct is not None and rate != copay_rate_pct:
                continue
            if time_modifier is not None and modifier != time_modifier:
                continue
            rows = parse_drg_xlsx(BytesIO(archive.read(info)), member=name)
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
        (member,) = [n for n in archive.namelist() if n.endswith("DRG별 점수.xlsx")]
        data = BytesIO(archive.read(member))
    points = {}
    with closing(load_workbook(data, read_only=True, data_only=True)) as book:
        sheet = book["DRG 일자별 수가조회"]
        rows = sheet.iter_rows()
        headers, tiers = next(rows), next(rows)
        headers = [cell.value for cell in headers]
        tiers = [cell.value for cell in tiers]
        if (
            (headers[5], headers[12]) != ("점수당단가", "기준점수")
            or tiers[5:7] != ["병원", "의원"]
            or tiers[12:16] != ["상급", "종합", "병원", "의원"]
        ):
            raise ValueError(
                f"{member} unexpected base point or conversion factor layout"
            )
        for row in rows:
            code = row[0].value
            if not _OPH.fullmatch(str(code)):
                continue
            for tier, base in zip(_TIERS[:4], row[12:16], strict=True):
                factor = row[6] if tier == "의원" else row[5]
                points[code, tier] = DrgPoints(
                    Decimal(str(base.value)),
                    Decimal(str(factor.value)),
                    f"{member}#{sheet.title}!{base.coordinate},{factor.coordinate}",
                )
    if not points:
        raise ValueError("No matching C05 base points in archive")
    return points
