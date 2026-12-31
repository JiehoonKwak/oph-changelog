"""Compare DRG payment schedules without inferring a clinical or coding transition."""

import json
import re
from collections import Counter, defaultdict

from openpyxl.utils import get_column_letter

from .boards import day
from .store import encode


def _day_header_gaps(sheet, body):
    # Amounts under a damaged label are not verified prices for that day.
    for row, line in enumerate(body.split("\n", 2)[:2], 1):
        cells = line.replace(" ", "").split("\t")
        offsets = Counter(
            i - int(m[1]) for i, cell in enumerate(cells, 1) if (m := re.fullmatch(r"(\d{1,3})일", cell))
        )
        for offset, count in offsets.most_common(1):
            if offset >= 0 and count > 15:
                # The earlier numeric schedules have 50 or 100 stay-day columns.
                width = 100 if count > 50 else 50 if count > 30 else 30
                return {
                    f"{sheet}!{get_column_letter(offset + n)}{row}": n
                    for n in range(1, width + 1)
                    if offset + n > len(cells) or cells[offset + n - 1] != f"{n}일"
                }
    return {}


def _daily_coverage(db, versions, *, numeric=False):
    # A code elsewhere in the ZIP cannot stand in for a missing facility
    # sheet. Compare schedules within the same edition, never across years.
    sheets = defaultdict(lambda: defaultdict(set))
    headers = defaultdict(dict)
    names = defaultdict(dict)
    if numeric:
        # Insurer and patient rows preceded the three-row format. The first
        # block also holds the old workbooks' short DRG name/number lists.
        query = "(039* OR 39*) AND DRG*"
        pattern = "*!1:[0-9]*"
        daily = re.compile(r"(?m)^(0?39\d{2,3})\t(?:총액|보험자)\t[\d,]+")
    else:
        query = "C05*"
        pattern = "*![0-9]*:[0-9]*"
        daily = re.compile(r"(?m)^\s*(C05\d{3})\t(?:[^\n]*?\t)?(?:총액|전체|보험자|본인)\t[\d,]+")
    for sha, locator, text in db.execute(
        """SELECT sha256,locator,body FROM documents WHERE documents MATCH ?
           AND locator GLOB ? AND sha256 IN (SELECT value FROM json_each(?))""",
        (query, pattern, encode([v["sha256"] for v in versions if not numeric or v["format"] != "zip"])),
    ):
        sheet, lines = locator.rsplit("!", 1)
        if numeric and not re.match(r"DRG_?NO\t[^\n]+\t1일\t", text):
            for row, line in enumerate(text.splitlines(), 1):
                if match := re.match(r"(0?39\d{2,3})\t.*(?:수정체|백내장)", line):
                    names[sha][int(match[1])] = {"code": match[1], "cell": f"{sheet}!A{row}"}
            continue
        if matches := daily.findall(text):
            member, _, tier = sheet.rpartition("#")
            sheets[sha][member, tier].update(matches)
            if lines.startswith("1:"):
                headers[sha].update(_day_header_gaps(sheet, text))
    result = {}
    for sha, observed in sheets.items():
        codes = set.union(*observed.values())
        members = sorted({name for name, _ in observed})
        tiers = sorted({tier for _, tier in observed})
        result[sha] = {
            "codes": sorted(codes),
            "workbooks_with_rows": len(members),
            "sheets_with_rows": len(observed),
            "day_header_gaps": headers[sha],
            "codes_not_observed_by_sheet": {
                (f"{name}#{tier}" if name else tier): sorted(missing)
                for name in members
                for tier in tiers
                if (missing := codes - observed.get((name, tier), set()))
            },
        }
        if numeric:
            # Leading zeroes may be stored only in Excel number formatting.
            # Match names within these bytes, never across postings or to C05.
            result[sha]["lens_labels"] = {
                code: names[sha][int(code)] for code in sorted(codes) if int(code) in names[sha]
            }
    return result


def _schedule_basis(db, item):
    try:
        return day(item["title"])
    except ValueError:
        if item["effective"]:
            return item["effective"]
    # Earlier workbooks often say only "붙임"; the parent gives the month.
    # Never invent a day or borrow a revised posting's title for an older file.
    parents = db.execute(
        "SELECT sha256,json_extract(metadata,'$.title') FROM versions WHERE id=?", (item["parent"],)
    ).fetchall()
    titles = {row[1] for row in parents}
    if len(titles) == 1:
        title = titles.pop()
        months = re.findall(
            r"((?:19|20)\d\d)[년.]\s*(1[0-2]|0?[1-9])월\s*(?:부터\s*)?(?:적용|기준)", title
        )
        if len(months) == 1:
            year, month = months[0]
            return f"{year}-{month.zfill(2)}"
        if re.search(r"DRG\s*수가표", title, re.IGNORECASE):
            if found := re.search(r"((?:19|20)\d\d\.\d{1,2}\.\d{1,2})\.?부터", title):
                return day(found[1])
            years = set(re.findall(r"((?:19|20)\d\d)년", title))
            if len(years) == 1:
                return years.pop()  # e.g. separate January and April schedules
        if len(parents) == 1:
            for (body,) in db.execute(
                """SELECT body FROM documents WHERE documents MATCH '적용일자'
                   AND locator='html' AND sha256=?""",
                (parents[0][0],),
            ):
                dates = re.findall(r"적용일자\s*[:：]\s*(\d{4}\.\s*\d+\.\s*\d+)", body)
                if len(dates) == 1:
                    return day(dates[0])
    return ""


def daily_tables(db, catalog):
    """Keep numeric DRGs distinct from C05. A label or a point sheet alone is insufficient."""
    # A corrected ZIP can replace an older one under the same address. Use
    # the filename, basis and URL observed with those bytes, not today's listing.
    versions = db.execute("""
        SELECT v.id,v.sha256,v.retrieved_at,v.metadata,o.errors,o.format,
               CASE WHEN v.sha256!=i.sha256 THEN 'previous'
                    WHEN i.kind='cached' AND i.status='ok' THEN 'cache_only'
                    ELSE i.status END AS status
        FROM versions v JOIN inventory i USING(id) JOIN objects o ON o.sha256=v.sha256
        WHERE i.source='hira_drg' AND o.format IN ('zip','xls','xlsx')
        ORDER BY v.id,v.retrieved_at,v.sha256,v.metadata
    """).fetchall()
    coverage = _daily_coverage(db, versions, numeric=True) | _daily_coverage(db, versions)
    archived = defaultdict(dict)
    undated = []
    for version in versions:
        sha = version["sha256"]
        if sha not in coverage:
            continue
        item = json.loads(version["metadata"])
        basis = _schedule_basis(db, item)
        if not basis:
            undated.append(version["id"])
            continue
        entry = archived[int(basis[:4])].setdefault(
            (basis, sha),
            {
                "basis": basis,
                "format": version["format"],
                "sha256": sha,
                **coverage[sha],
                "urls": [],
                "extraction_gaps": json.loads(version["errors"]),
                "observations": [],
            },
        )
        if item["url"] not in entry["urls"]:
            entry["urls"].append(item["url"])
        entry["observations"].append(
            {k: version[k] for k in ("id", "retrieved_at", "status")} | {"url": item["url"]}
        )
    public = defaultdict(lambda: defaultdict(set))
    for fee in catalog.fees:
        if fee.code_system == "drg" and fee.code.startswith("C05"):
            public[fee.effective_from.year][fee.artifact_id].add(fee.code)
    years = []
    bounds = {2013, *archived, *public}
    for year in range(min(bounds), max(bounds) + 1):
        gold = public[year]
        entries = sorted(archived[year].values(), key=lambda x: (x["basis"], x["sha256"]))
        for item in entries:
            item["urls"].sort()
            item["gold_fee_artifacts"] = sorted(
                k for k in gold if catalog.artifacts[k].sha256 == item["sha256"]
            )
        c05 = [x for x in entries if "lens_labels" not in x]
        years.append(
            {
                "year": year,
                "archive_status": "c05_daily_rows"
                if c05
                else "numeric_rows_only"
                if entries
                else "unverified",
                "zip_files": [x for x in c05 if x["format"] == "zip"],
                "standalone_files": [x for x in c05 if x["format"] != "zip"],
                "numeric_files": [x for x in entries if "lens_labels" in x],
                "gold": {k: sorted(v) for k, v in sorted(gold.items())},
            }
        )
    return {"years": years, "undated": sorted(set(undated))}
