"""Private, single-writer ledger. Objects are immutable and shared by digest."""

import fcntl
import json
import os
import re
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from itertools import batched
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .extract import (
    EXTRACTION_ERRORS,
    OCR_RETRY,
    TERM_REVISION,
    chunks,
    file_type,
    notice_numbers,
    ocr_available,
    recognize,
    terms,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory(
 id TEXT PRIMARY KEY, source TEXT, kind TEXT, parent TEXT, url TEXT,
 title TEXT, published TEXT, effective TEXT, meta TEXT, status TEXT, signature TEXT,
 sha256 TEXT, checked_at TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS queue ON inventory(source,status,kind);
CREATE INDEX IF NOT EXISTS children ON inventory(parent);
CREATE INDEX IF NOT EXISTS byte_references ON inventory(sha256);
CREATE TABLE IF NOT EXISTS versions(
 id TEXT, sha256 TEXT, retrieved_at TEXT, origin TEXT, metadata TEXT,
 PRIMARY KEY(id,sha256,metadata)
);
CREATE TABLE IF NOT EXISTS objects(
 sha256 TEXT PRIMARY KEY, size INTEGER, format TEXT, indexed INTEGER,
 matches TEXT, numbers TEXT, errors TEXT, term_revision TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS documents USING fts5(sha256 UNINDEXED, locator UNINDEXED, body);
CREATE TABLE IF NOT EXISTS scans(
 source TEXT, partition TEXT, started TEXT, checked_at TEXT, status TEXT,
 page INTEGER, scanned INTEGER, total INTEGER, oldest TEXT, newest TEXT, error TEXT,
 PRIMARY KEY(source,partition)
);
CREATE TABLE IF NOT EXISTS pages(
 source TEXT, partition TEXT, started TEXT, page INTEGER, url TEXT, retrieved_at TEXT,
 sha256 TEXT, size INTEGER, stored INTEGER, total INTEGER, rows INTEGER,
 PRIMARY KEY(source,partition,started,page)
);
CREATE TABLE IF NOT EXISTS members(
 source TEXT, partition TEXT, started TEXT, id TEXT, page INTEGER,
 PRIMARY KEY(source,partition,started,id)
);
CREATE INDEX IF NOT EXISTS observed ON members(source,id);
CREATE TABLE IF NOT EXISTS triage(
 id TEXT, version TEXT, reason TEXT, decided_at TEXT, PRIMARY KEY(id,version)
);
"""


def now():
    return datetime.now(UTC).isoformat()


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical(url: str) -> str:
    parsed = urlsplit(url)
    # Do not persist credentials, redirects to unrelated hosts or paging state.
    if (
        parsed.scheme != "https"
        or parsed.hostname
        not in {
            "www.hira.or.kr",
            "www.mohw.go.kr",
            "www.epeople.go.kr",
            "www.mfds.go.kr",
            "emedi.mfds.go.kr",
            "nedrug.mfds.go.kr",
            "apis.data.go.kr",
            "www.law.go.kr",
            "opinion.lawmaking.go.kr",
        }
        or parsed.netloc != parsed.hostname
    ):
        raise ValueError("untrusted_source")
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if any(
        re.search(
            r"^(oc|servicekey|key|token|api[_-]?key|access_token|auth|password)$",
            k,
            re.IGNORECASE,
        )
        for k, _ in pairs
    ):
        raise ValueError("credential_in_url")
    ignored = {
        "nPage",
        "pageIndex",
        "pageIndex2",
        "tag",
        "limit",
        "pageNum",
        "searchYn",
    }
    if parsed.hostname == "www.hira.or.kr" and parsed.path == "/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do":
        # The standards index pads the registration to four digits. Older
        # popup links can omit the padding and add display-only parameters.
        pairs = [
            (k, v.zfill(4) if k == "mtgMtrRegSno" and re.fullmatch(r"[0-9]{1,4}", v) else v)
            for k, v in pairs
            if (k, v) not in {("brdScnBltNo", "4"), ("isPopupYn", "Y")}
        ]
    return urlunsplit(
        parsed._replace(
            query=urlencode(sorted((k, v) for k, v in pairs if k not in ignored)),
            fragment="",
        )
    )


@dataclass
class Entry:
    source: str
    url: str
    title: str
    published: str = ""
    effective: str = ""
    kind: str = "post"
    parent: str = ""
    meta: dict = field(default_factory=dict)

    @property
    def id(self):
        identity = self.meta.get("key") or canonical(self.url)
        return self.source + ":" + digest(encode([self.parent, identity]).encode())[:24]


def private_root(root: Path) -> Path:
    root = root.expanduser().resolve()
    parent = next(p for p in [root, *root.parents] if p.exists())
    git = subprocess.run(
        ["git", "-C", parent, "rev-parse", "--show-toplevel"],
        capture_output=True,
        check=False,
        text=True,
    )
    if not git.returncode:
        top = Path(git.stdout.strip()).resolve()
        relative = root.relative_to(top)
        if (
            not relative.parts
            or relative.parts[0]
            in {
                ".git",
                ".github",
                "build",
                "web",
                "worker",
                "data",
                "content",
                "src",
                "tests",
            }
            or subprocess.run(
                ["git", "-C", top, "check-ignore", "-q", "--", str(relative) + "/"], check=False
            ).returncode
        ):
            raise ValueError("archive-dir must be external or a Git-ignored private directory")
    if ".git" in root.parts:
        raise ValueError("invalid archive directory")
    return root


@contextmanager
def open_archive(root: Path, *, create=False, write=False):
    root = private_root(root)
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = root / "archive.db"
    if not create and not database.is_file():
        raise ValueError("archive.db not found")
    if database.is_symlink() or (root / "objects").is_symlink():
        raise ValueError("archive paths cannot be symlinks")
    with (root / ".archive.lock").open("a") if write or create else nullcontext() as lock:
        if write or create:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("archive already has a writer") from None
        with closing(
            sqlite3.connect(
                database.as_uri() + ("?mode=rwc" if write or create else "?mode=ro"),
                uri=True,
            )
        ) as db:
            db.row_factory = sqlite3.Row
            if create:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(SCHEMA)
                database.chmod(0o600)
            if (create or write) and not db.execute(
                "SELECT 1 FROM pragma_table_info('objects') WHERE name='term_revision'"
            ).fetchone():
                db.execute("ALTER TABLE objects ADD COLUMN term_revision TEXT")
            yield Store(root, db)


def document_terms(locator, body):
    found = terms(body)
    if found and "ocr:" in locator:
        found.append("ocr_unverified")
    return found


class Store:
    def __init__(self, root, db):
        self.root, self.db = root, db
        self.changes = 0

    def path(self, sha):
        return self.root / "objects" / sha[:2] / sha

    def save(self, blob):
        sha = digest(blob)
        path = self.path(sha)
        if not path.exists() or digest(path.read_bytes()) != sha:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(blob)
            os.replace(tmp.name, path)
        return sha

    def register(self, item: Entry, *, queue=True):
        canonical(item.url)
        result = self.db.execute(
            """
          INSERT INTO inventory(id,source,kind,parent,url,title,published,effective,meta,status,signature)
          VALUES (?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET
            kind=excluded.kind,status=excluded.status,signature=excluded.signature,
            url=excluded.url,title=excluded.title, published=excluded.published,
            effective=excluded.effective, meta=excluded.meta
          WHERE signature!=excluded.signature OR inventory.status='prior_only'
             OR (inventory.status='listed' AND excluded.status='queued')
        """,
            (
                item.id,
                item.source,
                item.kind,
                item.parent,
                item.url,
                item.title,
                item.published,
                item.effective,
                encode(item.meta),
                "queued" if queue else "listed",
                digest(encode(asdict(item)).encode()),
            ),
        )
        self.changes += result.rowcount

    def reconcile(self, source, partitions):
        """Retain missing listings as history, never interpret a failed feed as a withdrawal."""
        if not partitions:
            return
        # A replaced query must not keep items in today's queue. Keep its
        # receipts, including failures, in the private manifest.
        self.db.execute(
            """UPDATE scans SET status='prior_only' WHERE source=? AND status!='prior_only'
               AND partition NOT IN (SELECT value FROM json_each(?))""",
            (source, encode(partitions)),
        )
        if self.db.execute(
            "SELECT 1 FROM scans WHERE source=? AND status NOT IN ('complete','prior_only')", (source,)
        ).fetchone():
            return
        # In the anti-join SQLite otherwise prefers the covering primary key
        # and scans a whole master (hundreds of thousands of rows) per item.
        result = self.db.execute(
            """UPDATE inventory AS i SET status='prior_only'
            WHERE i.source=? AND i.status!='prior_only'
              AND EXISTS (SELECT 1 FROM members m WHERE m.source=i.source AND m.id=i.id)
              AND NOT EXISTS (
                SELECT 1 FROM members m INDEXED BY observed JOIN scans s USING(source,partition,started)
                WHERE m.source=i.source AND m.id=i.id AND s.status='complete')""",
            (source,),
        )
        self.changes += result.rowcount
        if result.rowcount:
            self.retire_children(source)

    def retire_children(self, source):
        """An order can own earlier stages that have attachments of their own."""
        self.db.execute(
            """WITH RECURSIVE retired(id) AS (
                 SELECT id FROM inventory WHERE source=? AND status='prior_only'
                 UNION SELECT i.id FROM inventory i JOIN retired r ON i.parent=r.id)
               UPDATE inventory SET status='prior_only'
               WHERE id IN retired AND status!='prior_only'""",
            (source,),
        )

    def version(self, item: Entry, sha: str, origin: str, *, retrieved=None, status="ok"):
        at = retrieved or now()
        if not retrieved and origin == "cache":
            origin = "local_import"
        metadata = encode(asdict(item))
        inserted = self.db.execute(
            "INSERT OR IGNORE INTO versions VALUES (?,?,?,?,?)",
            (item.id, sha, at, origin, metadata),
        )
        if item.kind == "row" and inserted.rowcount:
            self.db.execute("INSERT INTO documents VALUES(?,?,?)", (sha, "row", metadata))
        self.db.execute(
            """UPDATE inventory SET sha256=?,
                       checked_at=CASE WHEN ? IN ('cache','local_import') AND sha256=? THEN checked_at ELSE ? END,
                       status=?,error=?,
                       title=?, published=?, effective=?, meta=? WHERE id=?""",
            (
                sha,
                origin,
                sha,
                at,
                status,
                item.meta.get("extraction_error"),
                item.title,
                item.published,
                item.effective,
                encode(item.meta),
                item.id,
            ),
        )

    def _insert_text(self, sha, locator, body):
        self.db.execute("INSERT INTO documents VALUES(?,?,?)", (sha, locator, body))
        return document_terms(locator, body)

    def index(self, blob: bytes, fmt: str, *, retry=False) -> str:
        sha = self.save(blob)
        if not retry and self.db.execute("SELECT 1 FROM objects WHERE sha256=?", (sha,)).fetchone():
            return sha
        errors, matches, numbers, count = [], set(), set(), 0
        try:
            for locator, body in chunks(blob, fmt, errors):
                if not body.strip():
                    continue
                matches.update(self._insert_text(sha, locator, body))
                count += 1
                if "ocr:" not in locator:
                    numbers.update(notice_numbers(body))
        except EXTRACTION_ERRORS as exc:
            errors.append([fmt, type(exc).__name__])
        if not count and not errors:
            errors.append([fmt, "no_text"])
        self.db.execute(
            "INSERT OR REPLACE INTO objects VALUES(?,?,?,?,?,?,?,?)",
            (
                sha,
                len(blob),
                fmt,
                count,
                encode(sorted(matches)),
                encode(sorted(numbers)),
                encode(errors),
                TERM_REVISION,
            ),
        )
        return sha

    def refresh_terms(self, sources):
        """Revisit indexed text only when the clinical discovery rules change."""
        pending = {
            sha: set()
            for (sha,) in self.db.execute(
                """SELECT DISTINCT sha256 FROM objects JOIN inventory USING(sha256)
                   WHERE term_revision IS NOT ? AND source IN (SELECT value FROM json_each(?))""",
                (TERM_REVISION, encode(sources)),
            )
        }
        if not pending:
            return
        for sha, locator, body in self.db.execute(
            "SELECT sha256,locator,body FROM documents WHERE sha256 IN (SELECT value FROM json_each(?))",
            (encode(list(pending)),),
        ):
            pending[sha].update(document_terms(locator, body))
        with self.db:
            self.db.executemany(
                "UPDATE objects SET matches=?,term_revision=? WHERE sha256=?",
                [(encode(sorted(hits)), TERM_REVISION, sha) for sha, hits in pending.items()],
            )

    def _recover_scans(self, pending):
        # Only rasterisation and recognition run concurrently. One bounded
        # batch in memory, a single SQLite writer and a checkpoint per batch.
        def pages():
            for sha, locators in pending.items():
                path = self.path(sha)
                if path.is_file() and digest(raw := path.read_bytes()) == sha:
                    for loc in locators:
                        yield sha, loc, raw

        def read(job):
            sha, loc, raw = job
            body, error = recognize(raw, None if loc == "image" else int(loc.removeprefix("p.")))
            return sha, loc, body, error

        workers = min(5, os.cpu_count() or 1)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # Dense drug sheets take much longer than blank pages. Queue a
            # few pages per worker without loading the whole archive at once.
            for batch in batched(pages(), workers * 4):
                results = list(pool.map(read, batch))
                with self.db:
                    for sha, loc, body, error in results:
                        errors, matches = self.db.execute(
                            "SELECT errors,matches FROM objects WHERE sha256=?", (sha,)
                        ).fetchone()
                        remaining = [e for e in json.loads(errors) if e[0] != loc]
                        signals = set(json.loads(matches))
                        if error:
                            remaining.append([loc, error])
                        else:
                            signals.update(self._insert_text(sha, "ocr:" + loc, body))
                        self.db.execute(
                            "UPDATE objects SET errors=?,matches=?,indexed=indexed+? WHERE sha256=?",
                            (encode(remaining), encode(sorted(signals)), int(not error), sha),
                        )

    def retry_extraction(self, sources):
        """Recover local dependency failures without downloading a second copy."""
        pending = {}
        images = {}
        partial = []
        for sha, fmt, count, issues, title, upgrade in self.db.execute(
            """SELECT o.sha256,o.format,o.indexed,o.errors,min(i.title),
                      max(i.kind='label_history' AND o.format='html') FROM objects o
               JOIN inventory i USING(sha256)
               WHERE (o.errors!='[]' OR (i.kind='label_history' AND o.format='html')
                   OR (o.format='pdf' AND o.sha256 IN (
                       SELECT sha256 FROM documents
                       WHERE locator GLOB 'p.[0-9]*' AND instr(body,char(65533)))))
               AND i.source IN (SELECT value FROM json_each(?)) GROUP BY o.sha256""",
            (encode(sources),),
        ):
            failures = json.loads(issues)
            if (
                fmt in ("pdf", "image")
                and failures
                and ocr_available()
                and all(
                    reason in OCR_RETRY or reason in ("ocr_no_text", "unmapped_glyph")
                    for _, reason in failures
                )
            ):
                if pages := [loc for loc, reason in failures if reason in OCR_RETRY]:
                    images[sha] = pages
                continue
            # An unflagged PDF with replacement characters predates page-level
            # recovery. A second failure is recorded as unmapped_glyph.
            if (
                upgrade
                or issues == "[]"
                or any(
                    reason
                    in (
                        "DependencyError",
                        "FileNotFoundError",
                        "TimeoutExpired",
                        "CalledProcessError",
                        "CalamineError",
                        "PdfReadError",
                        "UnicodeEncodeError",
                        "LimitReachedError",
                        "unknown_format",
                        "ValueError",
                    )
                    or ((reason in OCR_RETRY or reason == "no_text") and ocr_available())
                    for _, reason in failures
                )
            ):
                pending[sha] = ("label_history" if upgrade else fmt, count, title)
                if count:
                    partial.append(sha)
        if images:
            self._recover_scans(images)
        # sha256 is UNINDEXED in FTS5. Find all affected row ids in a single
        # pass. A page of only replacement characters has no text to preserve.
        spans = {}
        if partial:
            spans = {
                sha: (a, b, readable)
                for sha, a, b, readable in self.db.execute(
                    """SELECT sha256,min(rowid),max(rowid),
                          sum(trim(body,char(65533,9,10,12,13,32))!='') FROM documents
                   WHERE sha256 IN (SELECT value FROM json_each(?)) GROUP BY sha256""",
                    (encode(partial),),
                )
            }
        for sha, (fmt, count, title) in pending.items():
            path = self.path(sha)
            if not path.is_file() or digest(raw := path.read_bytes()) != sha:
                continue
            with self.db:
                if sha in spans:
                    start, end, count = spans[sha]
                    self.db.execute(
                        "DELETE FROM documents WHERE rowid BETWEEN ? AND ? AND sha256=?",
                        (start, end, sha),
                    )
                self.index(raw, file_type(raw, title) if fmt == "hwp" else fmt, retry=True)
                if (
                    count
                    > self.db.execute("SELECT indexed FROM objects WHERE sha256=?", (sha,)).fetchone()[0]
                ):
                    self.db.rollback()

    def check_objects(self, sources):
        """Check both complete source pages and files, including older revisions."""
        problems = []
        checked = 0
        rows = self.db.execute(
            """
            SELECT DISTINCT sha256 FROM pages WHERE stored AND source IN (SELECT value FROM json_each(?))
            UNION
            SELECT v.sha256 FROM versions v JOIN inventory i USING(id)
            JOIN objects o ON o.sha256=v.sha256 WHERE i.source IN (SELECT value FROM json_each(?))
        """,
            (encode(sources), encode(sources)),
        )
        for (sha,) in rows:
            checked += 1
            path = self.path(sha)
            if not path.is_file():
                problems.append([sha, "missing"])
            else:
                with path.open("rb") as fh:
                    if file_digest(fh, "sha256").hexdigest() != sha:
                        problems.append([sha, "checksum_mismatch"])
        return {"checked": checked, "problems": problems}

    def entry(self, row) -> Entry:
        return Entry(
            **{k: row[k] for k in Entry.__annotations__ if k != "meta"},
            meta=json.loads(row["meta"]),
        )
