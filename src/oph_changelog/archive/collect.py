"""Durable page checkpoints, a document queue and offline replay of known originals."""

import asyncio
import json
import re
import sqlite3
import time
from collections import Counter, deque
from dataclasses import asdict
from datetime import datetime
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

from .. import signals
from .boards import TABS, at, board_feeds, board_page, landmarks, posting, priority
from .cache import cache_files, cached_originals
from .extract import EXTRACTION_ERRORS, chunks, file_type, html, terms
from .mfds import permit_claims
from .store import canonical, digest, document_terms, encode, now, open_archive

GROUPS = {
    "drg": ("hira_drg",),
    "hira": tuple(TABS),
    "mohw": ("mohw_notices", "mohw_prenotices", "mohw_hearings"),
    "mfds": (
        "mfds_drugs",
        "mfds_devices",
        "mfds_changes",
        "mfds_device_changes",
        "mfds_safety_api",
        "mfds_device_safety",
    ),
    "data_go_kr": ("hira_drug_price_api", "hira_fee_api", "hira_material_api"),
    "law": ("law_history", "law_admrul_api"),
}
SOURCES = sum(GROUPS.values(), ())
# These public decisions may be inspected and matched, but their bodies are not mirrored.
RESTRICTED = {"hira_case_reviews", "hira_review_guides"}
# HIRA's billing program uses drg.CAB or numbered parts alongside install.exe.
# The current board also labels some training videos and codecs as "etc".
NON_DOCUMENT = re.compile(
    r"(?:\.(?:wmv|mp4|avi|exe|msi|mov|wav|mp3)|^drg\d*\.cab|^(?:동영상\s+.+|코덱\s*프로그램)\.etc)\s*$",
    re.IGNORECASE,
)


def selected_sources(sources):
    return list(dict.fromkeys(x for s in (sources or SOURCES) for x in GROUPS.get(s, (s,))))


def feeds(source, today):
    if source in GROUPS["mfds"]:
        from .mfds import mfds_feeds

        yield from mfds_feeds(source)
    elif source in GROUPS["data_go_kr"] + GROUPS["law"]:
        from .services import service_feeds

        yield from service_feeds(source)
    else:
        yield from board_feeds(source, today)


def parse_page(feed, raw, linked_codes=()):
    if feed.source in GROUPS["mfds"]:
        from .mfds import mfds_page

        return mfds_page(feed, raw)
    if feed.credential:
        from .services import service_page

        total, items = service_page(feed, raw)
        if feed.source == "hira_drug_price_api":
            for item in items:
                if item.meta["code"] in linked_codes:
                    item.meta["ophthalmic"] = True
        return total, items
    return board_page(feed, raw)


def problem(exc):
    # Network and parser exceptions can echo a credential or a response body.
    if isinstance(exc, signals._HttpFailure):
        if 200 <= exc.status < 300:
            return "incomplete_transfer"
        return f"http_{exc.status}" if exc.status else "transport_failure"
    if isinstance(exc, ValueError) and re.fullmatch("[a-z0-9_]+", str(exc)):
        return str(exc)
    return type(exc).__name__


class Client:
    def __init__(self, slots):
        self.slots = slots
        self.last = 0
        self.requests = Counter()
        self.failures = Counter()
        self.rate_limited = set()

    async def get(self, url, credential="", *, post_json=None, referer=None):
        # A portal's rate limit should not occupy another portal's network slot.
        if (wait := self.last + 1.0 - time.monotonic()) > 0:
            await asyncio.sleep(wait)
        async with self.slots:
            return await asyncio.to_thread(self.fetch, url, credential, post_json, referer)

    def fetch(self, url, credential, post_json=None, referer=None):
        canonical(url)
        host = urlsplit(url).hostname
        if host in self.rate_limited or self.failures[host] >= 3:
            raise ValueError("source_paused")
        token = None
        if credential:
            token = signals._env(credential)
            if not token:
                raise ValueError("credential_unavailable")
            key = "OC" if credential == "MOLEG_OC" else "serviceKey"
            url = at(url, **{key: unquote(token)})
        timeout = 60
        for attempt in range(3):
            time.sleep(max(0, self.last + 1.0 - time.monotonic()))
            self.requests[host] += 1
            self.last = time.monotonic()
            try:
                raw = signals.fetch_bytes(url, timeout=timeout, post_json=post_json, referer=referer)
                if not raw:
                    raise ValueError("empty_response")
                if (
                    token
                    and not (credential == "MOLEG_OC" and "lawSearch.do" in url)
                    and any(
                        k.encode() in raw for k in {token, unquote(token), quote(unquote(token), safe="")}
                    )
                ):
                    raise ValueError("credential_echo")
                # HIRA reports a busy pool with HTTP 200 and application code 99.
                if credential == "DATA_GO_KR_KEY" and b"<resultCode>99</resultCode>" in raw:
                    raise ValueError("service_busy")
                self.failures[host] = 0
                return raw
            except (signals._HttpFailure, ValueError) as exc:
                status = getattr(exc, "status", 0)
                if 200 <= status < 300:
                    # A large attachment can exceed the initial transfer budget.
                    # Discard the partial body and allow the retry more time.
                    timeout = 300
                if status in (400, 401, 403, 404, 410):
                    if status in (401, 403):
                        self.failures[host] += 1
                    raise
                if attempt == 2:
                    if status == 429:
                        self.rate_limited.add(host)
                    self.failures[host] += 1
                    raise
                time.sleep((30 if getattr(exc, "status", 0) == 429 else 3) * 2**attempt)


def include_post(item, pinned):
    # A generic ministry posting can hide an entire specialty in an annex.
    # Only the HIRA news and resources boards are scoped to DRG announcements.
    return item.source != "hira_drg" or priority(item) or item.id in pinned


def register_listing(store, item, observed, pinned=()):
    if item.meta.get("ophthalmic") is False:
        # A previous edition could have matched, e.g. a revised code name.
        if store.db.execute("SELECT 1 FROM inventory WHERE id=?", (item.id,)).fetchone():
            store.register(item, queue=False)
        return  # The original page and row membership remain auditable.
    store.register(item, queue=include_post(item, pinned))
    if item.kind == "row":
        store.version(item, digest(encode(asdict(item)).encode()), "index", retrieved=observed)


def replay_snapshots(store, selected, linked_codes):
    """Discover newly recognised codes in verified pages without refreshing a snapshot."""
    db = store.db
    issues = []
    for source in selected:
        if source in GROUPS["law"]:
            from .services import law_annexes

            # Re-evaluate linked schedules using the saved version's XML,
            # without another round of authenticated bulk requests.
            laws = db.execute(
                "SELECT * FROM inventory WHERE source=? AND kind='law' AND status='ok'", (source,)
            ).fetchall()
            for row in laws:
                sha = row["sha256"]
                path = store.path(sha)
                if not path.is_file() or digest(raw := path.read_bytes()) != sha:
                    continue
                try:
                    with db:
                        register_children(store, law_annexes(store.entry(row), ET.fromstring(raw)))
                except (ValueError, ET.ParseError) as exc:
                    issues.append([sha, problem(exc)])
            continue
        if source not in GROUPS["data_go_kr"]:
            continue
        by_part = {f.part: f for f in feeds(source, "")}
        pages = db.execute(
            """SELECT p.* FROM pages p JOIN scans s USING(source,partition,started)
               WHERE p.source=? AND p.stored AND s.status='complete'
               ORDER BY p.retrieved_at DESC""",
            (source,),
        ).fetchall()
        for page in pages:
            feed = by_part.get(page["partition"])
            sha = page["sha256"]
            path = store.path(sha)
            if not feed or not path.is_file() or digest(raw := path.read_bytes()) != sha:
                continue  # File integrity is reported for all editions by check_objects.
            try:
                total, rows = parse_page(feed, raw, linked_codes)
                if total != page["total"] or len(rows) != page["rows"]:
                    raise ValueError("snapshot_mismatch")
            except (ValueError, TypeError, KeyError, ET.ParseError) as exc:
                issues.append([sha, problem(exc)])
                continue
            current = dict(
                db.execute(
                    """SELECT m.id,i.meta FROM members m LEFT JOIN inventory i USING(id)
                   WHERE m.source=? AND m.partition=? AND m.started=? AND m.page=?""",
                    (source, feed.part, page["started"], page["page"]),
                )
            )
            with db:
                for item in rows:
                    if item.id not in current:
                        continue
                    # Re-evaluate relevance in either direction, without substituting
                    # an older page for a later correction to the same code.
                    if observed := current[item.id]:
                        old = json.loads(observed)
                        if (
                            old["fields"] != item.meta["fields"]
                            or old["ophthalmic"] == item.meta["ophthalmic"]
                        ):
                            continue
                    elif not item.meta["ophthalmic"]:
                        continue
                    register_listing(store, item, page["retrieved_at"])
    return issues


async def scan(store, client, feed, today, limit, refresh, pinned, linked_codes):
    db = store.db
    key = (feed.source, feed.part)
    prev = db.execute("SELECT * FROM scans WHERE source=? AND partition=?", key).fetchone()
    if prev and not refresh:
        if (
            prev["status"] == "complete"
            and datetime.fromisoformat(prev["checked_at"]).astimezone(signals.KST).date().isoformat()
            == today
        ):
            return
        if prev["status"] in ("complete", "prior_only") or prev["error"] in (
            "inventory_changed",
            "duplicate_page",
        ):
            prev = None
    else:
        prev = None
    started = prev["started"] if prev else now()
    page, scanned, total, oldest, newest = (
        tuple(prev[k] for k in ("page", "scanned", "total", "oldest", "newest"))
        if prev
        else (0, 0, None, None, None)
    )

    def checkpoint(state, error=None):
        db.execute(
            "INSERT OR REPLACE INTO scans VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (*key, started, now(), state, page, scanned, total, oldest, newest, error),
        )

    with db:
        checkpoint("partial", "interrupted")
    try:
        for offset in range(limit):
            url = feed.url(page + 1)
            raw = await client.get(url, feed.credential, referer=feed.referer)
            expected, rows = parse_page(feed, raw, linked_codes)
            if total is not None and total != expected:
                raise ValueError("inventory_changed")
            total = expected
            if len(rows) != min(feed.size or total, total - scanned):
                raise ValueError("incomplete_page")
            # A page with echoed access parameters must never reach the object store.
            keep = feed.credential != "MOLEG_OC" and feed.source not in RESTRICTED | {"mohw_hearings"}
            observed = now()
            sha = store.save(raw) if keep else digest(raw)
            with db:
                try:
                    db.executemany(
                        "INSERT INTO members VALUES(?,?,?,?,?)",
                        [(*key, started, r.id, page + 1) for r in rows],
                    )
                except sqlite3.IntegrityError:
                    raise ValueError("duplicate_page") from None
                db.execute(
                    "INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        *key,
                        started,
                        page + 1,
                        url,
                        observed,
                        sha,
                        len(raw),
                        int(keep),
                        total,
                        len(rows),
                    ),
                )
                for item in rows:
                    register_listing(store, item, observed, pinned)
                dates = [x.published or x.effective for x in rows if x.published or x.effective]
                if dates:
                    oldest = min(oldest or "9999", *dates)
                    newest = max(newest or "", *dates)
                page += 1
                scanned += len(rows)
                checkpoint(
                    "complete" if scanned == total else "partial",
                    None if scanned == total else "page_limit" if offset + 1 == limit else "interrupted",
                )
            if scanned == total:
                return
    except (
        signals._HttpFailure,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ET.ParseError,
    ) as exc:
        with db:
            checkpoint("failed", problem(exc))


def read_document(store, item, raw, origin, at_time=None, *, recheck=False):
    details = []
    if item.kind in ("post", "order_stage"):
        details = list(posting(item, raw))
        fmt = "html"
    elif item.kind == "law":
        from .services import law_document

        details = list(law_document(item, raw))
        fmt = "xml"
    elif item.kind == "permit":
        from .mfds import device_detail

        details = list(device_detail(item, raw))
        fmt = "json"
    elif item.kind == "label_history":
        if not html(raw).select_one("#hist_list a[data-docdata]"):
            raise ValueError("missing_label_history")
        fmt = "label_history"
    else:
        fmt = file_type(raw, item.title)
        if item.kind in ("attachment", "explanation") and fmt == "html":
            raise ValueError("unexpected_attachment_body")
    # Public hearing forms contain session fields and may contain public comments.
    if item.source in RESTRICTED or (item.source == "mohw_hearings" and item.kind == "post"):
        if item.kind != "post":
            # A scanned page in a long casebook need not erase evidence that
            # the file was retrieved. Keep cues and counts, never the text.
            item.meta.pop("extraction_error", None)
            item.meta.pop("extraction_counts", None)
            errors = []
            matches = set()
            readable = False
            try:
                for locator, text in chunks(raw, fmt, errors):
                    readable |= bool(text.strip())
                    matches.update(document_terms(locator, text))
            except EXTRACTION_ERRORS as exc:
                errors.append([fmt, type(exc).__name__])
            if not readable and not errors:
                errors.append([fmt, "no_text"])
            item.meta["matches"] = sorted(matches)
            if errors:
                item.meta["extraction_error"] = errors[0][1]
                item.meta["extraction_counts"] = dict(Counter(reason for _, reason in errors))
        store.version(item, digest(raw), origin, retrieved=at_time, status="metadata_only")
    else:
        sha = store.index(raw, fmt)
        store.version(item, sha, origin, retrieved=at_time)
    if item.kind in ("post", "law", "order_stage", "permit"):
        removed = store.db.execute(
            """UPDATE inventory SET status='prior_only'
               WHERE parent=? AND status!='prior_only' AND id NOT IN (SELECT value FROM json_each(?))""",
            (item.id, encode([child.id for child in details])),
        ).rowcount
        if removed:
            store.changes += removed
            store.retire_children(item.source)
    return register_children(store, details, recheck)


def register_children(store, details, recheck=False):
    pending = []
    for child in details:
        if child.meta.get("listed_only"):
            store.register(child, queue=False)
            continue
        store.register(child)
        pending.append(child)
        if recheck:
            # A revised posting may reuse both filename and download URL.
            store.db.execute(
                """UPDATE inventory SET status='queued'
               WHERE id=? AND status IN ('ok','metadata_only')""",
                (child.id,),
            )
    return pending


async def download(store, client, source, cache, limit, refresh, pinned):
    db = store.db
    with db:
        if refresh:
            db.execute(
                """UPDATE inventory SET status='queued' WHERE source=? AND status IN ('ok','metadata_only')
                   AND parent='' AND kind NOT IN ('row','cached')""",
                (source,),
            )

    # A device permit already contains indication, status and classification.
    # On resume, reach use instructions and warnings before routine eyewear.
    # For orders, ingredients in the permit inventory affect priority only.
    ingredients = set()
    if source == "mfds_changes":
        ingredients = {
            name.strip()
            for (names,) in db.execute(
                """SELECT DISTINCT json_extract(meta,'$.ingredient') FROM inventory
                   WHERE source='mfds_drugs' AND kind='post' AND status!='prior_only'"""
            )
            for name in (names or "").split("/")
            if len(name.strip()) >= 4
        }

    def ingredient_match(title):
        return any(name in title for name in ingredients)

    def rank(row):
        # A few broken files can exhaust a portal's retries before a bounded
        # run reaches any new work. Retry failures last, oldest attempt first.
        if row["status"] == "failed":
            return 7
        if source == "mfds_devices" and row["kind"] == "attachment":
            return 3 if json.loads(row["meta"]).get("category") in ("A05", "A08") else 6
        if (
            source == "mfds_changes"
            and row["parent"]
            and not (terms(row["title"]) or ingredient_match(row["title"]))
        ):
            return 5
        if row["id"] in pinned or row["kind"] in ("attachment", "label_history", "order_stage"):
            return 0
        if row["kind"] == "permit":
            # Thousands of routine spectacle listings precede some diagnostic
            # instruments. A77010.03 (myopia control) is a separate class.
            info = json.loads(row["meta"])
            if info.get("class") == "A77010.03" or re.search(
                r"인공\s*수정체|녹내장|각막|망막|유리체|누관", row["title"]
            ):
                return 1
            if info.get("class") in ("A76010", "A76010.01", "A77010", "A77010.01"):
                return 4 if info.get("state") == "정상" else 5
            return 2
        if "일자별" in row["title"]:
            return 1
        if terms(row["title"]) or json.loads(row["meta"]).get("preview_matches"):
            return 2
        if (source == "mohw_notices" and priority(store.entry(row))) or (
            source == "mfds_changes" and ingredient_match(row["title"])
        ):
            return 3
        return 4

    pending = db.execute(
        """SELECT * FROM inventory WHERE source=? AND kind!='cached' AND status IN ('queued','failed')
                          ORDER BY CASE WHEN status='failed' THEN checked_at END, rowid""",
        (source,),
    )
    queue = deque(row["id"] for row in sorted(pending, key=rank))
    consecutive = 0
    fetched = {}
    while queue and limit:
        row = db.execute(
            "SELECT * FROM inventory WHERE id=? AND status IN ('queued','failed')", (queue.popleft(),)
        ).fetchone()
        if not row:
            continue
        limit -= 1
        item = store.entry(row)
        if item.kind == "attachment" and NON_DOCUMENT.search(item.title):
            with db:
                db.execute(
                    "UPDATE inventory SET status='non_document',error=NULL WHERE id=?",
                    (item.id,),
                )
            continue
        url = canonical(item.url)
        hit = fetched.get(url) or (None if refresh or row["sha256"] else cache.get(url))
        try:
            if hit:
                path, sha, at_time, origin = hit
                raw = path.read_bytes() if path.is_file() else b""
                if digest(raw) != sha or (item.kind == "permit" and not raw.lstrip().startswith(b"{")):
                    hit = None
            if not hit and item.kind == "permit":
                raw = await client.get(item.meta["request_url"], post_json=item.meta["request_body"])
                at_time = now()
            elif not hit:
                raw = await client.get(
                    item.url.strip(),
                    "MOLEG_OC" if item.kind == "law" else "",
                    referer=item.meta.get("viewer_url"),
                )
                at_time = now()
            with db:
                children = read_document(
                    store, item, raw, origin if hit else "network", at_time, recheck=bool(row["sha256"])
                )
            if not hit and item.kind == "attachment" and source not in RESTRICTED:
                sha = digest(raw)
                fetched[url] = (store.path(sha), sha, at_time, "cache")
            if source == "mfds_devices" or (
                source == "mfds_changes"
                and not item.meta.get("matches")
                and not (terms(item.title) or ingredient_match(item.title))
            ):
                queue.extend(c.id for c in children)
            else:
                queue.extendleft(c.id for c in reversed(children))
            consecutive = 0
        except (
            signals._HttpFailure,
            ValueError,
            TypeError,
            AttributeError,
            IndexError,
            KeyError,
            BadZipFile,
            ET.ParseError,
        ) as exc:
            if str(exc) == "source_paused":
                # The circuit was already open. This URL was never requested.
                break
            with db:
                db.execute(
                    "UPDATE inventory SET status='failed',error=?,checked_at=? WHERE id=?",
                    (problem(exc), now(), item.id),
                )
            # Unsupported/missing attachments must not starve later postings.
            consecutive = (
                consecutive + 1
                if isinstance(exc, signals._HttpFailure) and exc.status not in (404, 410)
                else 0
            )
            if (
                consecutive >= 3
                or getattr(exc, "status", None) in (429, 403)
                or str(exc) == "credential_unavailable"
            ):
                break


async def _online(store, selected, cache, max_pages, max_documents, refresh, linked_codes):
    # Network waits may overlap across portals only. All transactions and
    # file writes run on the calling thread and never span an await.
    slots = asyncio.Semaphore(3)
    requests = Counter()
    by_source = {}
    today = datetime.now(signals.KST).date().isoformat()

    async def publisher(sources):
        client = Client(slots)
        for source in sources:
            # Broken files stop their own source. Keep the publisher's
            # pacing and explicit HTTP 429 backoff across sibling services.
            client.failures.clear()
            before = client.requests.total()
            pinned = {entry.id: entry for entry in landmarks(source)}
            if max_pages:
                with store.db:
                    for entry in pinned.values():
                        if not store.db.execute(
                            "SELECT 1 FROM inventory WHERE id=?", (entry.id,)
                        ).fetchone():
                            store.register(entry)
                    # Same-day scans are reused. Newly recognised posts must still
                    # enter the queue without refreshing every page and attachment.
                    for row in store.db.execute(
                        "SELECT * FROM inventory WHERE source=? AND kind='post' AND status='listed'",
                        (source,),
                    ):
                        if include_post(entry := store.entry(row), pinned):
                            store.register(entry)
                plan = list(feeds(source, today))
                for feed in plan:
                    await scan(store, client, feed, today, max_pages, refresh, pinned, linked_codes)
                with store.db:
                    store.reconcile(source, [feed.part for feed in plan])
            await download(store, client, source, cache, max_documents, refresh, pinned)
            # Several public services share a host but have separate quotas.
            # Include retries and failed responses, not only committed pages.
            by_source[source] = client.requests.total() - before
        requests.update(client.requests)

    groups = {key: group for group, keys in GROUPS.items() for key in keys}
    publishers = {}
    for source in selected:
        group = groups[source]
        if group == "drg":
            group = "hira"
        elif source.startswith("mfds_device"):
            # Separate device registry and drug-safety portals.
            group = "mfds_devices"
        publishers.setdefault(group, []).append(source)
    await asyncio.gather(*(publisher(sources) for sources in publishers.values()))
    return dict(sorted(requests.items())), dict(sorted(by_source.items()))


def collect(
    root,
    sources,
    *,
    max_pages,
    max_documents,
    cache_dir=None,
    offline=False,
    refresh=False,
):
    selected = selected_sources(sources)
    create = bool(cache_dir) if offline else bool(max_pages)
    with open_archive(root, create=create, write=True) as store:
        db = store.db
        before = db.execute("SELECT count(*) FROM versions").fetchone()[0]
        cache = {}

        def remember(url, path, sha, at_time, origin="cache"):
            # An address can be reused after correction. Only reuse an
            # unambiguous cache entry when fetching the current edition.
            if url in cache and (cache[url] is None or cache[url][1] != sha):
                cache[url] = None
            elif url not in cache or at_time:
                cache[url] = (path, sha, at_time, origin)

        for url, info in cached_originals(store, selected):
            remember(url, *info)
        lookup = set(selected) if offline else set()
        if set(selected).intersection(TABS):
            lookup.update(TABS)
        known = (
            {
                canonical(row["url"]): row
                for row in db.execute(
                    """SELECT * FROM inventory
                 WHERE source IN (SELECT value FROM json_each(?)) AND kind!='cached'""",
                    (encode(sorted(lookup)),),
                )
            }
            if lookup and cache_dir
            else {}
        )
        imports = list(cache_files(cache_dir, selected, known))
        for item, path, sha, at_time in imports:
            remember(canonical(item.url), path, sha, at_time)
        if offline and imports and "hira_case_reviews" in selected:
            # Before any board crawl, unlabelled HIRA popups are handled
            # conservatively as restricted. Keep that first receipt as history
            # once the same URL and bytes have an identified owner.
            resolved = [
                item.meta["key"]
                for item, *_ in imports
                if item.source in TABS and item.source != "hira_case_reviews"
            ]
            with db:
                db.execute(
                    """UPDATE inventory SET status='prior_only'
                       WHERE source='hira_case_reviews' AND kind='cached' AND status!='prior_only'
                         AND json_extract(meta,'$.key') IN (SELECT value FROM json_each(?))""",
                    (encode(resolved),),
                )
        # Resolve ambiguity before hydrating any pending entry. A directory can
        # contain a previous and a corrected edition at the same official URL.
        for item, path, sha, at_time in imports if offline else ():
            url = canonical(item.url)
            if url in known and known[url]["source"] == item.source:
                row = known[url]
                if row["sha256"] == sha:
                    if row["status"] == "ok":
                        store.save(path.read_bytes())
                    if row["status"] != "metadata_only" or not row["error"]:
                        continue
                    item = store.entry(row)
                if (
                    not row["sha256"]
                    and cache[url]
                    and row["status"] in ("queued", "failed")
                    and (row["kind"] != "permit" or path.suffix.lower() == ".json")
                ):
                    item = store.entry(row)
            with db:
                if item.kind == "cached":
                    store.register(item)
                try:
                    read_document(store, item, path.read_bytes(), "cache", at_time)
                except (
                    ValueError,
                    BadZipFile,
                    KeyError,
                    IndexError,
                    AttributeError,
                    TypeError,
                    ET.ParseError,
                ) as exc:
                    db.execute(
                        "UPDATE inventory SET status='failed',error=?,checked_at=? WHERE id=?",
                        (problem(exc), now(), item.id),
                    )
        prices = "hira_drug_price_api"
        linked = permit_claims(db).keys() if prices in selected else set()
        if offline:
            store.retry_extraction(selected)
            store.refresh_terms(selected)
        requests, by_source = (
            ({}, {})
            if offline
            else asyncio.run(_online(store, selected, cache, max_pages, max_documents, refresh, linked))
        )
        # A price page may finish before a permit on another portal. Reconcile
        # against the final permit set without making receipt order significant.
        current = permit_claims(db).keys() if prices in selected and "mfds_drugs" in selected else linked
        replay = selected if offline else [prices] if current != linked else []
        replay_issues = replay_snapshots(store, replay, current)
        added = db.execute("SELECT count(*) FROM versions").fetchone()[0] - before
        results = coverage(db, selected)
        complete = not offline and not replay_issues and all(x["complete"] for x in results.values())
        outcome = (
            "cache_only"
            if offline
            else "coverage_gap"
            if not complete
            else "queue_only"
            if not max_pages
            else "updated"
            if added or store.changes
            else "no_change"
        )
        report = {
            "outcome": outcome,
            "versions_added": added,
            "requests": requests,
            "requests_by_source": by_source,
            "sources": results,
        }
        if cache_dir:
            report["cache_matches"] = len(imports)
        if replay_issues and not offline:
            report["replay_errors"] = replay_issues
        if offline:
            report["integrity"] = store.check_objects(selected)
            report["integrity"]["problems"].extend(replay_issues)
            if (
                (cache_dir and not imports)
                or report["integrity"]["problems"]
                or any(s["extraction_gaps"] or s["inventory"].get("failed") for s in results.values())
            ):
                report["outcome"] = "coverage_gap"
        return report


def coverage(db, selected):
    result = {}
    today = datetime.now(signals.KST).date().isoformat()
    for src in selected:
        expected = {feed.part for feed in feeds(src, today)}
        scans = [
            dict(r)
            for r in db.execute("SELECT * FROM scans WHERE source=? ORDER BY partition", (src,))
            if r["partition"] in expected and r["status"] != "prior_only"
        ]
        missing = sorted(expected - {row["partition"] for row in scans})
        # Overlapping class/name searches and partial refreshes make both the
        # sum of portal totals and the retained inventory misleading denominators.
        listing = db.execute(
            """SELECT count(*) AS rows, count(DISTINCT m.id) AS unique_entries
               FROM members m JOIN scans s USING(source,partition,started)
               WHERE m.source=? AND m.partition IN (SELECT value FROM json_each(?))""",
            (src, encode([s["partition"] for s in scans])),
        ).fetchone()
        counts = dict(
            db.execute(
                "SELECT status,count(*) FROM inventory WHERE source=? GROUP BY status",
                (src,),
            )
        )
        failures = db.execute(
            """SELECT count(*) FROM inventory LEFT JOIN objects USING(sha256)
          WHERE source=? AND (errors!='[]' OR (status='metadata_only' AND error IS NOT NULL))""",
            (src,),
        ).fetchone()[0]
        complete = (
            bool(scans)
            and not missing
            and all(x["status"] == "complete" for x in scans)
            and not (counts.get("queued") or counts.get("failed") or failures)
        )
        result[src] = {
            "complete": complete,
            "latest_listing": dict(listing),
            "inventory": counts,
            "failures": dict(
                db.execute(
                    """SELECT error,count(*) FROM inventory
                       WHERE source=? AND status='failed' GROUP BY error""",
                    (src,),
                )
            ),
            "extraction_gaps": failures,
            "unscanned_partitions": missing,
            "partitions": scans,
        }
    return result
