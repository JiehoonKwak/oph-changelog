"""Read document-level HIRA drug criteria grids, preserving cell and clause paths."""

import json
import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zipfile import ZipFile


@dataclass(frozen=True)
class DrugCriteria:
    header: str
    locator: str
    clauses: dict[str, str]


# Dotted articles, subparagraphs, and then notes. The decimal guard keeps
# continuation lines like "0.5 이하" in their parent clause.
_HANGUL = "[가나다라마바사아자차카타파하]"
_MARKER = re.compile(
    rf"^(\d+\.(?!\d))|^({_HANGUL}\.)|^(\d+\))|^({_HANGUL}\))|^(\(\d+\))|^(\({_HANGUL}\))|^([○※])"
)


def split_clauses(text: str) -> dict[str, str]:
    """Map paths to direct text. Unnumbered opening paragraphs use the empty path."""
    stack: list[tuple[int, str]] = []
    clauses: dict[str, str] = {}
    path = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if match := _MARKER.match(line):
            level = match.lastindex
            marker = match[0]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, marker))
            path = "/".join(label for _, label in stack)
            if path in clauses:
                if marker not in {"○", "※"}:
                    raise ValueError(f"ambiguous clause path: {path}")
                number = 2
                while f"{path}#{number}" in clauses:
                    number += 1
                path = f"{path}#{number}"
            line = line[match.end() :].strip()
        clauses[path] = f"{clauses.get(path, '')} {line}".strip()
    return clauses


def parse_tables(payload: dict, *, drug: str | None = None) -> list[DrugCriteria]:
    """Extract only two-column 구분 / 세부인정기준 및 방법 tables from rhwp JSON."""
    result = []
    for table in payload["tables"]:
        if table["cols"] != 2:
            continue
        cells = {(c["row"], c["col"]): c["text"].strip() for c in table["cells"]}
        titles = ["".join(cells.get((0, col), "").split()) for col in (0, 1)]
        if titles != ["구분", "세부인정기준및방법"]:
            continue
        for row in range(1, table["rows"]):
            locator = f"table[{table['index']}]/row[{row}]/col[1]"
            header = cells.get((row, 0))
            if drug and header and drug.casefold() not in header.casefold():
                continue
            body = cells.get((row, 1))
            if not header or not body:
                raise ValueError(f"incomplete drug criteria at {locator}")
            result.append(
                DrugCriteria(" ".join(header.split()), locator, split_clauses(body))
            )
    if not result:
        raise ValueError("no HIRA drug criteria tables found")
    return result


def parse_drug_zip(path: Path, *, drug: str | None = None) -> list[DrugCriteria] | None:
    """Identify the MOHW criteria annex in a bundle of notices and Q&As."""
    with ZipFile(path, metadata_encoding="cp949") as archive:
        members = [
            info
            for info in archive.infolist()
            if re.search(
                r"별지.*급여기준.*\.hwpx?$",
                "".join(Path(info.filename).name.split()),
                re.IGNORECASE,
            )
        ]
        if not members:
            return None
        if len(members) > 1:
            raise ValueError("multiple drug criteria annexes in notice archive")
        (member,) = members
        with TemporaryDirectory() as tmp:
            document = Path(tmp) / ("criteria" + Path(member.filename).suffix)
            document.write_bytes(archive.read(member))
            rows = parse_hwp(document, drug=drug)
        return [
            replace(row, locator=f"{member.filename} · {row.locator}") for row in rows
        ]


def parse_hwp(path: Path, *, drug: str | None = None) -> list[DrugCriteria]:
    """Use a single document grid so page-spanning cells are only parsed once."""
    if path.suffix.lower() == ".zip":
        rows = parse_drug_zip(path, drug=drug)
        if rows is None:
            raise ValueError("no drug criteria annex in notice archive")
        return rows
    output = subprocess.check_output(["rhwp", "export-tables", "--json", path])
    return parse_tables(json.loads(output), drug=drug)


def _canonical(text: str) -> str:
    return " ".join(normalize("NFKC", text).split())


def diff_clauses(previous: DrugCriteria, current: DrugCriteria) -> dict[str, str]:
    """Compare matching paths. Propagate edits up to their enclosing sections.

    An unchanged limit stays unchanged even if its indication expands. A changed
    drug heading requires an explicit review before comparing different products.
    """
    if _canonical(previous.header) != _canonical(current.header):
        raise ValueError("drug headers differ")
    before, after = previous.clauses, current.clauses
    changes = {}
    for path in after | before:
        if path not in before:
            changes[path] = "new"
        elif path not in after:
            changes[path] = "rescinded"
        elif _canonical(before[path]) == _canonical(after[path]):
            changes[path] = "carry_forward"
        else:
            changes[path] = "substantive_change"
    for path, status in changes.items():
        if status != "carry_forward":
            while "/" in path:
                path = path.rsplit("/", 1)[0]
                if changes[path] == "carry_forward":
                    changes[path] = "substantive_change"
    return changes
