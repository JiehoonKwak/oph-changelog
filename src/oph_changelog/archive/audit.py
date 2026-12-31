"""Reconcile the private archive against the independently curated public catalog."""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl.utils import get_column_letter

from ..catalog import Catalog
from . import services
from .boards import day
from .cache import source_for
from .collect import GROUPS, coverage, selected_sources
from .extract import notice_numbers, terms
from .mfds import permit_claims
from .store import canonical, digest, encode, now, open_archive


def manifest(root, sources=None):
    """One read transaction, even while another process is collecting."""
    selected = encode(selected_sources(sources))
    queries = {
        "scan": """SELECT * FROM scans WHERE source IN (SELECT value FROM json_each(?))
                   ORDER BY source,partition""",
        "page": """SELECT * FROM pages WHERE source IN (SELECT value FROM json_each(?))
                   ORDER BY source,partition,started,page""",
        "member": """SELECT m.source,m.partition,m.started,m.page,m.id,p.sha256 AS page_sha256
                    FROM members m JOIN pages p USING(source,partition,started,page)
                    JOIN inventory i USING(id) WHERE m.source IN (SELECT value FROM json_each(?))
                    ORDER BY m.source,m.partition,m.started,m.page,m.id""",
        "item": """SELECT id,source,kind,parent,url,title,published,effective,meta,status,sha256,checked_at,error
                   FROM inventory WHERE source IN (SELECT value FROM json_each(?)) ORDER BY id""",
        "version": """SELECT v.id,v.sha256,v.retrieved_at,v.origin,v.metadata,o.size,o.format,o.indexed,o.errors
                      FROM versions v JOIN inventory i USING(id) LEFT JOIN objects o ON o.sha256=v.sha256
                      WHERE i.source IN (SELECT value FROM json_each(?))
                      ORDER BY v.id,v.retrieved_at,v.sha256,v.metadata""",
    }
    with open_archive(root) as store, store.db as db:
        db.execute("BEGIN")
        for kind, sql in queries.items():
            for row in db.execute(sql, (selected,)):
                record = dict(row)
                if kind == "item":
                    record["meta"] = json.loads(record["meta"])
                if kind == "version":
                    record["metadata"] = json.loads(record["metadata"])
                    record["errors"] = json.loads(record["errors"] or "[]")
                    record["stored"] = record["format"] is not None
                yield encode({"record": kind, **record})


def _search(db, query, selected):
    hits = defaultdict(list)
    cells = defaultdict(list)
    if query:
        phrase = '"' + query.replace('"', '""') + '"*'
        for sha, locator, body in db.execute(
            """SELECT sha256,locator,CASE WHEN locator GLOB '*![0-9]*:[0-9]*' THEN body END
                FROM documents WHERE documents MATCH ? AND sha256 IN (
                  SELECT v.sha256 FROM versions v JOIN inventory i USING(id)
                  WHERE i.source IN (SELECT value FROM json_each(?))) ORDER BY rowid""",
            (phrase, encode(selected)),
        ):
            if len(hits[sha]) < 10:
                hits[sha].append(locator)
            if body and len(cells[sha]) < 10 and (sheet := re.fullmatch(r"(.+)!(\d+):(\d+)", locator)):
                start, end = int(sheet[2]), int(sheet[3])
                lines = body.split("\n")
                if len(lines) != end - start + 1:
                    continue
                for n, line in enumerate(lines, start):
                    if query.casefold() not in line.casefold():
                        continue
                    for col, value in enumerate(line.split("\t"), 1):
                        if value.strip().casefold() == query.casefold() and len(cells[sha]) < 10:
                            cells[sha].append(f"{sheet[1]}!{get_column_letter(col)}{n}")
    return hits, cells


def _aliases(rows, children):
    """Require a publisher, date, title and complete set of matching files."""
    groups = defaultdict(list)
    alias = {}
    live = {}
    cached = {r["sha256"] for r in rows if r["kind"] == "cached" and r["sha256"]}
    for item in rows:
        if (
            item["kind"] != "cached"
            and item["sha256"] in cached
            and item["status"] in ("ok", "metadata_only")
        ):
            live[canonical(item["url"]), item["sha256"]] = item["id"]
        files = children.get(item["id"])
        if item["source"] != "hira_drg" or item["kind"] != "post" or not files or not item["published"]:
            continue
        if item["status"] != "ok" or not all(f["status"] == "ok" for f in files):
            continue
        title = re.sub(r"\s+", "", item["title"])
        key = item["published"], title, tuple(sorted(f["sha256"] for f in files))
        groups[key].append(item)
    for group in groups.values():
        # Two posts on the same board can be different notices, even with
        # identical downloads. Only collapse mirrors across distinct boards.
        boards = {
            next((k for k in ("/bbsDummy.do", "/cms/", "/bbsView.do") if k in x["url"]), ""): x
            for x in group
        }
        if len(group) < 2 or len(boards) != len(group) or "" in boards:
            continue
        board = boards.get("/bbsDummy.do") or boards.get("/cms/") or boards["/bbsView.do"]
        other = {f["sha256"]: f["id"] for f in children[board["id"]]}
        for mirror in group:
            if mirror is board:
                continue
            alias[mirror["id"]] = board["id"]
            for f in children[mirror["id"]]:
                if len(other) == len(children[board["id"]]):
                    alias[f["id"]] = other[f["sha256"]]
    for item in rows:
        if item["kind"] == "cached" and (key := live.get((canonical(item["url"]), item["sha256"]))):
            alias[item["id"]] = alias.get(key, key)
    return alias


def _day_header_gaps(sheet, body):
    # Amounts under a damaged label are not verified prices for that day.
    for row, line in enumerate(body.split("\n", 2)[:2], 1):
        cells = line.replace(" ", "").split("\t")
        offsets = Counter(
            i - int(m[1]) for i, cell in enumerate(cells, 1) if (m := re.fullmatch(r"(\d{1,2})일", cell))
        )
        for offset, count in offsets.most_common(1):
            if offset >= 0 and count > 15:  # majority of the 30 stay-day labels
                return {
                    f"{sheet}!{get_column_letter(offset + n)}{row}": n
                    for n in range(1, 31)
                    if offset + n > len(cells) or cells[offset + n - 1] != f"{n}일"
                }
    return {}


def _daily_coverage(db, versions):
    # A code elsewhere in the ZIP cannot stand in for a missing facility
    # sheet. Compare schedules within the same edition, never across years.
    sheets = defaultdict(lambda: defaultdict(set))
    headers = defaultdict(dict)
    daily = re.compile(r"(?m)^\s*(C05\d{3})\t(?:[^\n]*?\t)?(?:총액|전체|보험자|본인)\t[\d,]+")
    for sha, locator, text in db.execute(
        """SELECT sha256,locator,body FROM documents WHERE documents MATCH 'C05*'
           AND locator GLOB '*![0-9]*:[0-9]*' AND sha256 IN (SELECT value FROM json_each(?))""",
        (encode([v["sha256"] for v in versions]),),
    ):
        if matches := daily.findall(text):
            sheet, lines = locator.rsplit("!", 1)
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
    return result


def _schedule_basis(db, item):
    try:
        return day(item["title"])
    except ValueError:
        if item["effective"]:
            return item["effective"]
    # Earlier workbooks often say only "붙임"; the parent gives the month.
    # Never invent a day or borrow a revised posting's title for an older file.
    titles = db.execute(
        "SELECT DISTINCT json_extract(metadata,'$.title') FROM versions WHERE id=?", (item["parent"],)
    ).fetchall()
    if len(titles) == 1:
        months = re.findall(r"(20\d\d)년\s*(1[0-2]|0?[1-9])월\s*(?:적용|기준)", titles[0][0])
        if len(months) == 1:
            year, month = months[0]
            return f"{year}-{month.zfill(2)}"
    return ""


def _daily_tables(db, catalog):
    """C05 daily payer rows, excluding label lists, base-point sheets and explanatory PDFs."""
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
    coverage = _daily_coverage(db, versions)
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
    for year in sorted(set(range(2013, 2028)) | archived.keys() | public.keys()):
        gold = public[year]
        entries = sorted(archived[year].values(), key=lambda x: (x["basis"], x["sha256"]))
        for item in entries:
            item["urls"].sort()
            item["gold_fee_artifacts"] = sorted(
                k for k in gold if catalog.artifacts[k].sha256 == item["sha256"]
            )
        years.append(
            {
                "year": year,
                "archive_status": "c05_daily_rows" if entries else "unverified",
                "zip_files": [x for x in entries if x["format"] == "zip"],
                "standalone_files": [x for x in entries if x["format"] != "zip"],
                "gold": {k: sorted(v) for k, v in sorted(gold.items())},
            }
        )
    return {"years": years, "undated": sorted(set(undated))}


def _signals(item):
    info = json.loads(item["meta"])
    matched = set(terms(item["title"])) | set(json.loads(item["matches"] or "[]"))
    # A retained document can be reclassified offline. Preserve the original
    # detector output as provenance, not as a permanent vote for a false match.
    if not item["indexed"] or item["status"] in ("queued", "failed", "metadata_only"):
        matched.update(info.get("matches", []))
        matched.update(info.get("preview_matches", []))
    numbers = set(info.get("references", [])) | set(notice_numbers(item["title"]))
    numbers.update(json.loads(item["numbers"] or "[]"))
    if item["source"] == "hira_drg" and "일자별" in item["title"]:
        matched.add("DRG")
    if item["source"] in GROUPS["data_go_kr"]:
        matched.add("code_snapshot")
    if item["source"] in ("mfds_drugs", "mfds_devices") and info.get("permit"):
        matched.add("permit")
    return info, matched, numbers


def _flags(info, references, files):
    declared = set(notice_numbers(info.get("issued_number", "")))
    flags = []
    if any(len(x.split("-")[0]) != 4 for x in declared):
        flags.append("malformed_issued_number")
    attached = set()
    for f in files:
        attached.update(notice_numbers(f["title"]))
        attached.update(re.findall(r"\((20\d\d-\d{1,4})\)", f["title"]))
    if declared and (attached or references) and not declared.intersection(attached or references):
        flags.append("number_mismatch")
    if info.get("correction"):
        flags.append("correction_requires_annex_check")
    return flags


def _decision(db, key, version, reason, restore):
    if restore:
        if not db.execute("DELETE FROM triage WHERE id=? AND version=?", (key, version)).rowcount:
            raise ValueError("candidate was not dropped")
        return None
    if not reason or not reason.strip():
        raise ValueError("--drop requires a reason")
    db.execute(
        "INSERT OR REPLACE INTO triage VALUES(?,?,?,?)",
        (key, version, reason.strip(), now()),
    )
    return reason.strip()


def _previous_hits(db, sources, query, hits, cells):
    # Keep superseded bytes discoverable without reporting them as current gaps.
    for key, sha, stamp, metadata in db.execute(
        """
      SELECT v.id,v.sha256,v.retrieved_at,v.metadata FROM versions v JOIN inventory i USING(id)
       WHERE v.sha256!=i.sha256 AND i.source IN (SELECT value FROM json_each(?))
       AND (v.sha256 IN (SELECT value FROM json_each(?)) OR instr(lower(v.metadata),lower(?)))
       ORDER BY v.id,v.retrieved_at,v.sha256""",
        (encode(sources), encode(sorted(hits)), query),
    ):
        record = json.loads(metadata)
        record.pop("meta")
        yield record | {
            "id": key,
            "sha256": sha,
            "checked_at": stamp,
            "status": "previous",
            "locators": hits.get(sha, []),
            "cells": cells.get(sha, []),
        }


def _gold(db, selected, catalog, rows):
    """Reverse check: a Gold event can have many different required attachments."""
    codes = {}
    for source in selected:
        if source not in GROUPS["data_go_kr"]:
            continue
        expected = services.catalog_codes(source)
        observed = {
            row[0]
            for row in db.execute(
                """SELECT DISTINCT json_extract(meta,'$.code') FROM inventory
                   WHERE source=? AND kind='row' AND status='ok'""",
                (source,),
            )
        }
        codes[source] = {
            "catalog": len(expected),
            "observed": len(observed),
            "matches": len(expected & observed),
            "not_observed": sorted(expected - observed),
        }
    seen = defaultdict(set)
    # The version carries the source and URL observed together. Filter by the
    # small set of Gold digests before decoding metadata for a large archive.
    for url, sha in db.execute(
        """SELECT json_extract(metadata,'$.url'),sha256 FROM versions
           WHERE sha256 IN (SELECT value FROM json_each(?))
           AND json_extract(metadata,'$.source') IN (SELECT value FROM json_each(?))""",
        (encode([a.sha256 for a in catalog.artifacts.values()]), encode(selected)),
    ):
        seen[canonical(url)].add(sha)
    groups = defaultdict(list)
    missing = []
    observations = defaultdict(list)
    unmapped = Counter()
    for a in catalog.artifacts.values():
        source = source_for(a.source_url, a.model_dump(), Path(a.filename_raw or ""))
        if source is None:
            unmapped[a.source_id] += 1
        if source not in selected:
            continue
        url = canonical(a.source_url)
        year = str(a.published_at.year) if a.published_at else "undated"
        matched = a.sha256 in seen[url]
        groups[source, year].append((a.event_id, matched))
        if not matched:
            missing.append(
                {
                    "source": source,
                    "year": year,
                    "artifact_id": a.artifact_id,
                    "event_id": a.event_id,
                    "url": a.source_url,
                    "sha256": a.sha256,
                    "observations": observations[url],
                }
            )
    # A missing digest may belong to a known, dynamic page. Distinguish that
    # from a failed request or a URL absent from the inventory altogether.
    needed = {row["source"] for row in missing}
    for row in rows:
        if row["source"] in needed and (url := canonical(row["url"])) in observations:
            observations[url].append(
                {k: row[k] for k in ("id", "url", "status", "sha256", "checked_at", "error")}
            )
    return {
        "scope": {
            "catalog": len(catalog.artifacts),
            "selected": sum(map(len, groups.values())),
            "unmapped": dict(sorted(unmapped.items())),
        },
        "by_year": [
            {
                "source": src,
                "year": year,
                "artifacts": len(outcomes),
                "events": len({e for e, _ in outcomes}),
                "archived": sum(match for _, match in outcomes),
            }
            for (src, year), outcomes in sorted(groups.items())
        ],
        "missing": sorted(missing, key=lambda x: x["artifact_id"]),
        "codes": codes,
    }


def _compare(db, selected, catalog, query, drop, restore, reason):
    by_sha = {a.sha256: a for a in catalog.artifacts.values()}
    by_url = defaultdict(list)
    for a in catalog.artifacts.values():
        try:
            by_url[canonical(a.source_url)].append(a)
        except ValueError:
            continue  # outside the official sources being archived
    events = {e.notice_number: e.event_id for e in catalog.events.values() if e.notice_number}
    rows = list(
        db.execute(
            """
        SELECT i.*,o.format,o.indexed,o.matches,o.numbers,o.errors
        FROM inventory i LEFT JOIN objects o USING(sha256)
        WHERE i.source IN (SELECT value FROM json_each(?)) ORDER BY i.source,i.published,i.id
    """,
            (encode(selected),),
        )
    )
    children = defaultdict(list)
    for item in rows:
        if item["parent"] and item["status"] != "prior_only":
            children[item["parent"]].append(item)
    aliases = _aliases(rows, children)
    related = defaultdict(list)
    for item in rows:
        if item["id"] in aliases:
            related[aliases[item["id"]]].append(
                {"id": item["id"], "url": item["url"], "sha256": item["sha256"]}
            )
    hits, cells = _search(db, query, selected)
    dropped = {
        (key, version): why for key, version, why in db.execute("SELECT id,version,reason FROM triage")
    }
    summary = defaultdict(Counter)
    gaps, problems, found = [], [], []
    decision = drop or restore
    for item in rows:
        key, sha = item["id"], item["sha256"]
        stamp = item["published"] or item["effective"]
        counts = summary[item["source"], stamp[:4] or "undated"]
        counts["inventory"] += 1
        counts[item["status"]] += 1
        if item["error"] or item["errors"] not in (None, "[]"):
            problems.append(
                {
                    "id": key,
                    "url": item["url"],
                    "error": item["error"],
                    "extraction": json.loads(item["errors"] or "[]"),
                }
            )
        if key in aliases:
            counts["aliases"] += 1
            continue
        if item["status"] in ("listed", "non_document", "prior_only") and not query:
            continue
        info, matched, numbers = _signals(item)
        files = children.get(key, [])
        for child in files:
            _, signals, refs = _signals(child)
            matched.update(signals)
            numbers.update(refs)
        flags = _flags(info, numbers, files)
        addresses = [item, *related.get(key, [])]
        links = [a for address in addresses for a in by_url.get(canonical(address["url"]), [])]
        exact = next((a for a in links if a.sha256 == sha), None)
        if exact:
            counts["gold_artifacts"] += 1
        elif links and sha:
            flags.append("url_digest_changed")
        if flags:
            counts["review_flags"] += 1
        actionable = (
            item["status"] not in ("listed", "non_document", "prior_only")
            and (matched or set(flags) - {"correction_requires_annex_check"})
            and (not exact or flags)
        )
        if not query and not actionable:
            continue
        version = digest(
            encode([sha, item["signature"], [(c["id"], c["sha256"]) for c in files]]).encode()
        )
        why = dropped.get((key, version))
        if actionable and decision == key:
            why = _decision(db, key, version, reason, restore)
            decision = None
        if actionable:
            counts["dropped" if why else "candidates"] += 1
        if why and not query:
            continue
        evidence = {
            k: item[k]
            for k in (
                "id",
                "source",
                "kind",
                "title",
                "url",
                "published",
                "effective",
                "status",
                "checked_at",
                "sha256",
                "parent",
            )
        }
        evidence.update(
            aliases=related.get(key, []),
            flags=flags,
            signals=sorted(matched),
            issued_number=info.get("issued_number", ""),
            references=sorted(numbers),
            stage=info.get("stage", ""),
            code=info.get("code") or info.get("permit"),
            attachments=[c["id"] for c in files],
            related_events=sorted({events[x] for x in numbers if x in events}),
            gold_artifact=exact.artifact_id if exact else None,
            gold_event=exact.event_id if exact else None,
            same_bytes_artifact=by_sha[sha].artifact_id if sha in by_sha else None,
            same_url_artifacts=sorted({a.artifact_id for a in links}),
        )
        if query:
            locations = [sha, *[a["sha256"] for a in related.get(key, [])]]
            if (
                any(s in hits for s in locations)
                or query.casefold() in encode(evidence | {"metadata": info}).casefold()
            ):
                found.append(
                    evidence
                    | {"locators": hits.get(sha, []), "cells": cells.get(sha, []), "drop_reason": why}
                )
        else:
            gaps.append(evidence)
    if decision:
        raise ValueError("unknown or no longer actionable candidate")
    result = {
        "sources": coverage(db, selected),
        "by_year": [dict(source=s, year=y, **values) for (s, y), values in sorted(summary.items())],
        "gold": _gold(db, selected, catalog, rows),
        "problems": problems,
    }
    if "hira_drg" in selected:
        result["drg"] = _daily_tables(db, catalog)
    if "hira_drug_price_api" in selected:
        claims = permit_claims(db)
        observed = {
            json.loads(row["meta"])["code"]
            for row in rows
            if row["source"] == "hira_drug_price_api" and row["kind"] == "row" and row["status"] == "ok"
        }
        result["permit_price_codes"] = {
            "mfds_permits_by_code": claims,
            "matches": len(claims.keys() & observed),
            "not_observed": sorted(claims.keys() - observed),
        }
    if query:
        found.extend(_previous_hits(db, selected, query, hits, cells))
        result["search_hits"] = found
    else:
        result["candidates"] = gaps
    return result


def audit(root, sources=None, *, search=None, drop=None, restore=None, reason=None):
    selected = selected_sources(sources)
    with open_archive(root, write=bool(drop or restore)) as store, store.db as db:
        db.execute("BEGIN")
        return _compare(db, selected, Catalog.read(), search, drop, restore, reason)
