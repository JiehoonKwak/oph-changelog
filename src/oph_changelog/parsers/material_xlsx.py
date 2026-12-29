"""Match material-list evidence to the cited cells of a pinned workbook."""

import re
from collections import defaultdict
from contextlib import closing
from datetime import date
from io import BytesIO

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

from ..models import Artifact, EvidenceItem

_CELL = re.compile(r"(.+)!([A-Z]{1,3})([1-9][0-9]*)")


def _value(value):
    if isinstance(value, date):
        return value.isoformat()[:10]
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def _matches(actual, expected, metadata_only):
    if actual is None:
        return False
    text, fact = _value(actual), _value(expected)
    if text == fact:
        return True
    # Restricted HIRA notes can supply a date or rate without republishing the note.
    return (
        metadata_only
        and re.fullmatch(r"\d{4}-\d\d-\d\d|\d+(?:\.\d+)?%", fact) is not None
        and fact in text.split()
    )


def check_material_cells(raw: bytes, artifact: Artifact, items: list[EvidenceItem]):
    sheets = defaultdict(lambda: defaultdict(list))
    for item in items:
        for span in item.claim_spans:
            match = _CELL.fullmatch(span.locator)
            if not match:
                raise ValueError(
                    f"{item.evidence_id}: expected sheet!cell at {span.locator}"
                )
            sheet, col, row = match.groups()
            sheets[sheet][int(row)].append((column_index_from_string(col), item, span))

    # HIRA lists can contain tens of thousands of products. Read each sheet once.
    with closing(load_workbook(BytesIO(raw), read_only=True, data_only=True)) as book:
        for name, pending in sheets.items():
            if name not in book:
                raise ValueError(f"missing worksheet {name!r}")
            sheet = book[name]
            sheet.reset_dimensions()
            first, last = min(pending), max(pending)
            rows = sheet.iter_rows(min_row=first, max_row=last, values_only=True)
            for index, row in enumerate(rows, first):
                for column, item, span in pending.pop(index, []):
                    cell = row[column - 1] if column <= len(row) else None
                    if not _matches(
                        cell, span.quote_or_value, not artifact.redistributable
                    ):
                        raise ValueError(
                            f"{item.evidence_id}: cell mismatch at {span.locator}"
                        )
            if pending:
                _, item, span = pending[min(pending)][0]
                raise ValueError(f"{item.evidence_id}: missing cell at {span.locator}")
