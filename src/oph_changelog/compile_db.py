"""Relational projection shared by SQLite, Parquet and D1. FTS stays local."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from graphlib import TopologicalSorter
from hashlib import sha256
from operator import attrgetter, itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory

from .catalog import Catalog
from .parsers.hira_drg_xlsx import DrgPoints
from .publication import event_specialties, export_web
from .verify import MAX_WRITES, budget, validate

DB = Path("build/oph-changelog.db")

# Store new tables in their primary index. Existing D1 tables retain their layout.
# Entity search reads evidence_entities by entity_id, so cluster the bridge in that order.
SCHEMA = """
CREATE TABLE sources(source_id TEXT PRIMARY KEY, last_success_at TEXT, last_attempt_at TEXT, status TEXT) WITHOUT ROWID;
CREATE TABLE entities(entity_id TEXT PRIMARY KEY,entity_type TEXT,ko TEXT,en TEXT,external_ids TEXT,market_status_kr TEXT,parent_entity_id TEXT REFERENCES entities) WITHOUT ROWID;
CREATE TABLE specialties(entity_id TEXT REFERENCES entities,subspecialty TEXT,PRIMARY KEY(entity_id,subspecialty)) WITHOUT ROWID;
CREATE TABLE aliases(entity_id TEXT REFERENCES entities,lang TEXT,name TEXT,PRIMARY KEY(entity_id,lang,name)) WITHOUT ROWID;
CREATE TABLE events(event_id TEXT PRIMARY KEY,event_type TEXT,notice_number TEXT,proposal_notice_number TEXT,lifecycle_stage TEXT,decision_impact TEXT,before_vs_after_ko TEXT,proposed_at TEXT,decided_at TEXT,issued_at TEXT,effective_from TEXT,effective_from_precision TEXT DEFAULT 'day',effective_to TEXT,corrected_at TEXT,supersedes_event_id TEXT REFERENCES events,subspecialties TEXT) WITHOUT ROWID;
CREATE TABLE artifacts(artifact_id TEXT PRIMARY KEY,event_id TEXT REFERENCES events,source_id TEXT REFERENCES sources,artifact_role TEXT,source_url TEXT,filename_raw TEXT,attachment_version INTEGER,sha256 TEXT,retrieved_at TEXT,published_at TEXT,license_class TEXT,attribution TEXT,redistributable INTEGER) WITHOUT ROWID;
CREATE TABLE evidence(evidence_id TEXT PRIMARY KEY,artifact_id TEXT REFERENCES artifacts,artifact_sha256 TEXT,layer TEXT,clause_path TEXT,change_kind TEXT,prior_evidence_id TEXT REFERENCES evidence,structured_payload TEXT) WITHOUT ROWID;
CREATE TABLE evidence_entities(evidence_id TEXT REFERENCES evidence,entity_id TEXT REFERENCES entities,PRIMARY KEY(entity_id,evidence_id)) WITHOUT ROWID;
CREATE TABLE claim_spans(evidence_id TEXT REFERENCES evidence,ordinal INTEGER,locator TEXT,quote_or_value TEXT,artifact_sha256 TEXT,PRIMARY KEY(evidence_id,ordinal)) WITHOUT ROWID;
CREATE TABLE assertions(assertion_id TEXT PRIMARY KEY,subject_entity_id TEXT REFERENCES entities,indication_entity_id TEXT REFERENCES entities,track TEXT,qualifiers TEXT,valid_from TEXT,valid_from_precision TEXT DEFAULT 'day',valid_to TEXT,observed_at TEXT,end_observed_at TEXT,status TEXT,summary_ko TEXT,pitfall_warnings TEXT,gap_flags TEXT) WITHOUT ROWID;
CREATE TABLE assertion_evidence(assertion_id TEXT REFERENCES assertions,evidence_id TEXT REFERENCES evidence,role TEXT,PRIMARY KEY(assertion_id,evidence_id,role)) WITHOUT ROWID;
CREATE TABLE checked_artifacts(assertion_id TEXT REFERENCES assertions,artifact_id TEXT REFERENCES artifacts,PRIMARY KEY(assertion_id,artifact_id)) WITHOUT ROWID;
CREATE TABLE fee_assumptions(code_system TEXT PRIMARY KEY,formula TEXT,scope TEXT,exclusions TEXT) WITHOUT ROWID;
CREATE TABLE fees(code TEXT,code_system TEXT REFERENCES fee_assumptions,facility_tier TEXT,effective_from TEXT,effective_to TEXT,observed_at TEXT,copay_rate_pct INTEGER,time_modifier TEXT,stay_days INTEGER,total_krw INTEGER,insurer_krw INTEGER,patient_krw INTEGER,base_points REAL,conversion_factor_krw REAL,points_locator TEXT,scheduled_to TEXT,end_observed_at TEXT,artifact_id TEXT REFERENCES artifacts,sheet_cell_locator TEXT,insurer_calculation TEXT,nominal_krw INTEGER,difference_krw INTEGER,entity_id TEXT REFERENCES entities,
PRIMARY KEY(code_system,code,stay_days,copay_rate_pct,time_modifier,effective_from,facility_tier)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_assertions_subject_entity_id ON assertions(subject_entity_id,valid_from);
CREATE INDEX IF NOT EXISTS idx_assertions_indication_entity_id ON assertions(indication_entity_id,valid_from);
CREATE INDEX IF NOT EXISTS idx_artifacts_event_id ON artifacts(event_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_source_id ON artifacts(source_id,retrieved_at DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_artifact_id ON evidence(artifact_id);
CREATE INDEX IF NOT EXISTS idx_events_issued_at ON events(issued_at DESC,event_id);
CREATE INDEX IF NOT EXISTS idx_aliases_name ON aliases(name COLLATE NOCASE,entity_id);
CREATE INDEX IF NOT EXISTS idx_entities_ko ON entities(ko COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_entities_en ON entities(en COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_specialties_subspecialty ON specialties(subspecialty,entity_id);
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _dependency_order(records, predecessor):
    graph = TopologicalSorter()
    for key, record in records.items():
        prior = predecessor(record)
        graph.add(key, *([prior] if prior in records else []))
    for key in graph.static_order():
        yield records[key]


def _rows(c):
    for source in c.sources.values():
        yield "sources", source.model_dump(mode="json")
    for entity in _dependency_order(c.entities, attrgetter("parent_entity_id")):
        key = entity.entity_id
        yield (
            "entities",
            {
                "entity_id": key,
                "entity_type": entity.entity_type,
                "parent_entity_id": entity.parent_entity_id,
                "ko": entity.names.ko,
                "en": entity.names.en,
                "external_ids": entity.external_ids,
                "market_status_kr": entity.market_status_kr
                and entity.market_status_kr.model_dump(mode="json"),
            },
        )
        for specialty in entity.subspecialties:
            yield "specialties", {"entity_id": key, "subspecialty": specialty}
        for lang, names in [
            ("ko", entity.names.aliases_ko),
            ("en", entity.names.aliases_en),
        ]:
            for name in names:
                yield "aliases", {"entity_id": key, "lang": lang, "name": name}
    specialties = event_specialties(c)
    for event in _dependency_order(c.events, attrgetter("supersedes_event_id")):
        yield (
            "events",
            event.model_dump(exclude={"lifecycle_dates"})
            | event.lifecycle_dates.model_dump(mode="json")
            | {"subspecialties": specialties[event.event_id]},
        )
    for artifact in c.artifacts.values():
        yield "artifacts", artifact.model_dump(mode="json")
    for item in _dependency_order(c.evidence, attrgetter("prior_evidence_id")):
        row = item.model_dump(mode="json", exclude={"entity_ids", "claim_spans"})
        row["structured_payload"] = item.structured_payload.model_dump(
            mode="json", exclude_none=True
        )
        yield "evidence", row
        for entity_id in item.entity_ids:
            yield (
                "evidence_entities",
                {"evidence_id": item.evidence_id, "entity_id": entity_id},
            )
        for ordinal, span in enumerate(item.claim_spans, 1):
            yield (
                "claim_spans",
                dict(
                    evidence_id=item.evidence_id, ordinal=ordinal, **span.model_dump()
                ),
            )
    peers = list(c.assertions.values())
    for a in peers:
        row = a.model_dump(
            mode="json",
            exclude={
                "supporting_evidence_ids",
                "linked_precedent_ids",
                "checked_artifact_ids",
            },
        )
        yield "assertions", dict(row, gap_flags=a.gap_flags(c.evidence, peers))
        for role, ids in [
            ("support", a.supporting_evidence_ids),
            ("precedent", a.linked_precedent_ids),
        ]:
            for key in ids:
                yield (
                    "assertion_evidence",
                    {"assertion_id": a.assertion_id, "evidence_id": key, "role": role},
                )
        for key in a.checked_artifact_ids:
            yield (
                "checked_artifacts",
                {"assertion_id": a.assertion_id, "artifact_id": key},
            )
    yield "fee_assumptions", dict(code_system="drg", **c.assumptions.model_dump())
    for f in c.fees:
        row = f.model_dump(mode="json")
        nominal = delta = None
        if f.points_locator and (f.time_modifier, f.stay_days, f.copay_rate_pct) == (
            "기본",
            1,
            20,
        ):
            points = DrgPoints(f.base_points, f.conversion_factor_krw, f.points_locator)
            nominal, delta = points.nominal_krw, points.difference_krw(f.total_krw)
        yield (
            "fees",
            dict(
                row,
                insurer_calculation=(
                    "total_krw - patient_krw"
                    if c.artifacts[f.artifact_id].artifact_role == "drg_fee_lookup"
                    else None
                ),
                nominal_krw=nominal,
                difference_krw=delta,
                entity_id="drg:" + f.code.lower(),
            ),
        )


def populate(db: sqlite3.Connection, c: Catalog):
    validate(c)
    db.executescript("PRAGMA foreign_keys=ON;" + SCHEMA)
    with db:
        db.execute("BEGIN")
        for table, row in _rows(c):
            fields = ",".join(row)
            params = ",".join("?" for _ in row)
            db.execute(
                f"INSERT INTO {table} ({fields}) VALUES ({params})",
                [_json(v) if isinstance(v, (dict, list)) else v for v in row.values()],
            )
    db.executescript("""
        CREATE VIRTUAL TABLE search USING fts5(entity_id UNINDEXED,terms);
        INSERT INTO search SELECT e.entity_id,e.ko||' '||e.en||' '||coalesce(group_concat(a.name,' '),'')
        FROM entities e LEFT JOIN aliases a USING(entity_id) GROUP BY e.entity_id;
        INSERT INTO search SELECT subject_entity_id,summary_ko FROM assertions;
    """)


def readonly(path: Path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _tables(db):
    return [
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'search%' ORDER BY rowid"
        )
    ]


@dataclass
class Delta:
    upserts: list[str]
    deletes: list[str]
    migrations: list[str] = field(default_factory=list)
    estimated_writes: int = 0
    schema_writes: int = 0

    @property
    def total_writes(self):
        return self.estimated_writes + self.schema_writes

    @property
    def count(self):
        return len(self.upserts) + len(self.deletes)

    def sql(self):
        return "\n".join(self.migrations + self.upserts + list(reversed(self.deletes)))

    def reservation_sql(self) -> str:
        """Charge each nonempty deployment to its UTC day before any content writes."""
        if not self.total_writes:
            return ""
        # One row per day in D1 only. First use also pays for the table and schema.
        return f"""CREATE TABLE IF NOT EXISTS oph_sync_budget(
    utc_day TEXT PRIMARY KEY,
    writes INTEGER NOT NULL CONSTRAINT daily_write_limit CHECK(writes < {MAX_WRITES})
) WITHOUT ROWID;
INSERT INTO oph_sync_budget(utc_day,writes)
VALUES(date('now'), {self.total_writes + 1} + CASE WHEN EXISTS(SELECT 1 FROM oph_sync_budget) THEN 0 ELSE 2 END)
ON CONFLICT(utc_day) DO UPDATE SET writes=writes+excluded.writes;
"""


def _check_failed_source_retention(
    db: sqlite3.Connection, baseline: Path | None
):
    """Ensure a failed source cannot delete or mutate its previously verified clinical records."""
    failed = [
        r[0]
        for r in db.execute(
            "SELECT source_id FROM main.sources WHERE status != 'ok'"
        )
    ]
    if not failed:
        return
    if baseline is None:
        raise ValueError(
            "failed source requires a previous snapshot to verify clinical retention"
        )
    db.execute(
        "ATTACH DATABASE ? AS retention", (baseline.resolve().as_uri() + "?mode=ro",)
    )
    try:
        placeholders = ",".join("?" for _ in failed)
        prior_sources = dict(
            db.execute(
                f"SELECT source_id, last_success_at FROM retention.sources WHERE source_id IN ({placeholders})",
                failed,
            ).fetchall()
        )
        main_sources = dict(
            db.execute(
                f"SELECT source_id, last_success_at FROM main.sources WHERE source_id IN ({placeholders})",
                failed,
            ).fetchall()
        )
        for sid in failed:
            if sid not in prior_sources:
                raise ValueError(
                    f"failed source missing from previous snapshot ({sid})"
                )
            if main_sources[sid] != prior_sources[sid]:
                raise ValueError(
                    f"failed source cannot alter last_success_at ({sid})"
                )
        checks = [
            (
                "artifacts",
                "a",
                f"SELECT {{cols}} FROM {{s}}.artifacts a WHERE a.source_id IN ({placeholders})",
            ),
            (
                "events",
                "ev",
                f"SELECT DISTINCT {{cols}} FROM {{s}}.events ev JOIN {{s}}.artifacts a USING(event_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "evidence",
                "e",
                f"SELECT {{cols}} FROM {{s}}.evidence e JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "claim_spans",
                "cs",
                f"SELECT {{cols}} FROM {{s}}.claim_spans cs JOIN {{s}}.evidence e USING(evidence_id) JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "evidence_entities",
                "ee",
                f"SELECT {{cols}} FROM {{s}}.evidence_entities ee JOIN {{s}}.evidence e USING(evidence_id) JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "assertion_evidence",
                "ae",
                f"SELECT {{cols}} FROM {{s}}.assertion_evidence ae JOIN {{s}}.evidence e USING(evidence_id) JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "checked_artifacts",
                "ca",
                f"SELECT {{cols}} FROM {{s}}.checked_artifacts ca JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
            (
                "assertions",
                "r",
                f"""SELECT DISTINCT {{cols}} FROM {{s}}.assertions r WHERE r.assertion_id IN (
                    SELECT ae.assertion_id FROM {{s}}.assertion_evidence ae
                    JOIN {{s}}.evidence e USING(evidence_id) JOIN {{s}}.artifacts a USING(artifact_id)
                    WHERE a.source_id IN ({placeholders})
                    UNION SELECT ca.assertion_id FROM {{s}}.checked_artifacts ca
                    JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})
                )""",
            ),
            (
                "fees",
                "f",
                f"SELECT {{cols}} FROM {{s}}.fees f JOIN {{s}}.artifacts a USING(artifact_id) WHERE a.source_id IN ({placeholders})",
            ),
        ]
        for label, alias, template in checks:
            main_cols = [
                r[1] for r in db.execute(f"PRAGMA main.table_info({label})")
            ]
            ret_cols = {
                r[1] for r in db.execute(f"PRAGMA retention.table_info({label})")
            }
            shared = [c for c in main_cols if c in ret_cols]
            cols = ",".join(f"{alias}.{c}" for c in shared)
            params = failed * (2 if label == "assertions" else 1)
            m_sql = template.format(s="main", cols=cols)
            p_sql = template.format(s="retention", cols=cols)
            dropped = db.execute(
                f"SELECT 1 FROM ({p_sql} EXCEPT {m_sql}) LIMIT 1",
                params * 2,
            ).fetchone()
            added = db.execute(
                f"SELECT 1 FROM ({m_sql} EXCEPT {p_sql}) LIMIT 1",
                params * 2,
            ).fetchone()
            if dropped or added:
                raise ValueError(
                    f"failed source cannot modify retained clinical snapshot ({label})"
                )
    finally:
        db.execute("DETACH DATABASE retention")


def _writes_per_row(db, schema, table):
    clustered = db.execute(f"PRAGMA {schema}.table_list({table})").fetchone()[4]
    indexes = list(db.execute(f"PRAGMA {schema}.index_list({table})"))
    # WITHOUT ROWID stores the table itself in its primary index.
    return 1 + len(indexes) - clustered


def _changes(db, schema, table, keys, columns, where):
    """Emit changed rows in dependency order, regardless of physical storage."""
    ref = next(
        (
            fk[3]
            for fk in db.execute(f"PRAGMA {schema}.foreign_key_list({table})")
            if fk[2] == table
        ),
        None,
    )
    alias = "n" if schema == "main" else "p"
    fields = columns + [ref] if ref else columns
    quoted = ",".join(f"quote({alias}.{k})" for k in fields)
    rows = db.execute(
        f"SELECT {quoted} FROM {schema}.{table} {alias} {where} ORDER BY {','.join(keys)}"
    )
    if not ref:
        return rows
    # Entity, event and evidence histories each reference their own single-column
    # key. Only changed predecessors need ordering. Delta.sql reverses deletes.
    (key,) = keys
    position = columns.index(key)
    changed = {row[position]: row for row in rows}
    return (row[:-1] for row in _dependency_order(changed, itemgetter(-1)))


def _if_not_exists(ddl: str, kind: str) -> str:
    return (
        re.sub(
            rf"^\s*CREATE\s+(UNIQUE\s+)?{kind}\s+(?!IF\s+NOT\s+EXISTS\b)",
            rf"CREATE \1{kind} IF NOT EXISTS ",
            ddl.strip(),
            count=1,
            flags=re.IGNORECASE,
        ).rstrip(";")
        + ";"
    )


def _missing_col_default(col_name: str, col_default: str | None) -> tuple[str, str]:
    if col_name in ("effective_from_precision", "valid_from_precision"):
        return " DEFAULT 'day'", "'day'"
    if col_default is not None:
        return f" DEFAULT {col_default}", col_default
    return "", "NULL"


def delta(
    db: sqlite3.Connection,
    previous: Path | None = None,
    *,
    retention_baseline: Path | None = None,
) -> Delta:
    """Compare by primary key. Never send the local FTS index or a table reset."""
    result = Delta([], [])
    if previous:
        db.execute(
            "ATTACH DATABASE ? AS prior", (previous.resolve().as_uri() + "?mode=ro",)
        )
    try:
        if "sources" in _tables(db):
            _check_failed_source_retention(db, retention_baseline or previous)
        prior_tables = (
            {
                r[0]
                for r in db.execute(
                    "SELECT name FROM prior.sqlite_master WHERE type='table' AND name NOT LIKE 'search%'"
                )
            }
            if previous
            else None
        )
        for table in _tables(db):
            info = list(db.execute(f"PRAGMA table_info({table})"))
            keys = [r[1] for r in sorted(info, key=lambda col: col[5]) if r[5]]
            initial_count = result.count
            updates = ",".join(f"{r[1]}=excluded.{r[1]}" for r in info if not r[5])
            conflict = "UPDATE SET " + updates if updates else "NOTHING"
            columns = [r[1] for r in info]
            cols = ",".join(columns)
            is_new_table = previous is not None and table not in prior_tables
            if is_new_table:
                (table_sql,) = db.execute(
                    "SELECT sql FROM main.sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                result.migrations.append(_if_not_exists(table_sql, "TABLE"))
                for (index_sql,) in db.execute(
                    "SELECT sql FROM main.sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL ORDER BY name",
                    (table,),
                ):
                    result.migrations.append(_if_not_exists(index_sql, "INDEX"))
                missing_cols = []
                where = ""
            else:
                prior_cols = (
                    {r[1] for r in db.execute(f"PRAGMA prior.table_info({table})")}
                    if previous
                    else set(columns)
                )
                missing_cols = [
                    (r[1], r[2], r[4]) for r in info if r[1] not in prior_cols
                ]
                defaults = {}
                for col_name, col_type, col_default in missing_cols:
                    default_sql, default_expr = _missing_col_default(
                        col_name, col_default
                    )
                    defaults[col_name] = default_expr
                    result.migrations.append(
                        f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}{default_sql};"
                    )
                where = ""
                if previous:
                    # ADD COLUMN above fills NULL (or DEFAULT) on existing rows. Compare
                    # that projection so adding an optional or defaulted field does not
                    # rewrite every untouched row in D1.
                    same = " AND ".join(
                        f"p.{k} IS n.{k}"
                        if k in prior_cols
                        else f"n.{k} IS {defaults[k]}"
                        for k in columns
                    )
                    where = (
                        f"WHERE NOT EXISTS (SELECT 1 FROM prior.{table} p WHERE {same})"
                    )
            for values in _changes(db, "main", table, keys, columns, where):
                result.upserts.append(
                    f"INSERT INTO {table} ({cols}) VALUES ({','.join(values)}) ON CONFLICT({','.join(keys)}) DO {conflict};"
                )
            if previous and not is_new_table:
                match = " AND ".join(f"n.{k} IS p.{k}" for k in keys)
                missing = (
                    f"WHERE NOT EXISTS (SELECT 1 FROM main.{table} n WHERE {match})"
                )
                for values in _changes(db, "prior", table, keys, keys, missing):
                    where = " AND ".join(
                        f"{k}={v}" for k, v in zip(keys, values, strict=True)
                    )
                    result.deletes.append(f"DELETE FROM {table} WHERE {where};")
            # ADD COLUMN leaves the deployed indexes and physical layout intact.
            writes = _writes_per_row(
                db, "prior" if previous and not is_new_table else "main", table
            )
            result.estimated_writes += (result.count - initial_count) * writes
            budget(result.estimated_writes)
            # Local D1 reports one write per ADD COLUMN and two per new table
            # plus one per additional index (including a rowid table's PK).
            result.schema_writes += (
                len(missing_cols) if previous and not is_new_table else 1 + writes
            )
        budget(result.total_writes)
    finally:
        if previous:
            db.execute("DETACH DATABASE prior")
    return result


def _parquet(db, folder):
    import pyarrow as pa
    import pyarrow.parquet as pq

    folder.mkdir()
    types = {"TEXT": pa.string(), "INTEGER": pa.int64(), "REAL": pa.float64()}
    for table in _tables(db):
        schema = pa.schema(
            [(r[1], types[r[2]]) for r in db.execute(f"PRAGMA table_info({table})")]
        )
        rows = [
            dict(zip(schema.names, r, strict=True))
            for r in db.execute(f"SELECT * FROM {table}")
        ]
        pq.write_table(
            pa.Table.from_pylist(rows, schema=schema), folder / f"{table}.parquet"
        )


def compile_db(
    c: Catalog,
    target: Path = DB,
    previous: Path | None = None,
    baseline: Path | None = None,
) -> Delta:
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp:
        staging = Path(temp)
        path = staging / target.name
        with closing(sqlite3.connect(path, uri=True)) as db:
            populate(db, c)
            retention = baseline or previous or (target if target.exists() else None)
            plan = delta(db, previous, retention_baseline=retention)
            _parquet(db, staging / "parquet")
            export_web(staging / "web", db, c)
        path.with_suffix(".sha256").write_text(
            sha256(path.read_bytes()).hexdigest() + "\n"
        )
        (staging / "d1-schema.sql").write_text(SCHEMA)
        (staging / "d1-reserve.sql").write_text(plan.reservation_sql())
        (staging / "d1.sql").write_text(plan.sql())
        (folder / "parquet").mkdir(exist_ok=True)
        (folder / "web").mkdir(exist_ok=True)
        for file in staging.rglob("*"):
            if file.is_file():
                file.replace(folder / file.relative_to(staging))
    return plan


def _hydrate_assertion(db: sqlite3.Connection, row: dict, params: dict):
    def rows(sql, **extra):
        cursor = db.execute(sql, params | extra)
        return [
            dict(zip([col[0] for col in cursor.description], r, strict=True))
            for r in cursor
        ]

    scheduled_to = row.pop("scheduled_to")
    scheduled_at = row.pop("scheduled_at")
    if row["end_observed_at"] and row["end_observed_at"] > params["known"]:
        row["valid_to"] = scheduled_to
        row["end_observed_at"] = scheduled_at
    key = row["assertion_id"]
    row["evidence"] = rows(
        """SELECT ae.role,e.evidence_id,e.layer,e.change_kind,e.structured_payload,a.event_id,a.published_at,a.attribution,a.source_url,a.sha256,a.artifact_id,
      (SELECT json_group_array(locator) FROM claim_spans s WHERE s.evidence_id=e.evidence_id) AS locators
      FROM assertion_evidence ae JOIN evidence e USING(evidence_id) JOIN artifacts a USING(artifact_id)
      WHERE ae.assertion_id=:key AND a.published_at<=:known ORDER BY ae.role,e.evidence_id""",
        key=key,
    )
    row["checked_artifacts"] = rows(
        """SELECT artifact_id,event_id,published_at,attribution,source_url,sha256 FROM checked_artifacts JOIN artifacts USING(artifact_id)
      WHERE assertion_id=:key AND published_at<=:known""",
        key=key,
    )
    for e in row["evidence"]:
        for col in ("structured_payload", "locators"):
            e[col] = json.loads(e[col])
    row["qualifiers"] = json.loads(row["qualifiers"])
    row["pitfall_warnings"] = json.loads(row.get("pitfall_warnings") or "[]")
    row["gap_flags"] = json.loads(row["gap_flags"])
    # Only the visible cases and supporting thresholds can justify this flag.
    if not any(
        case["role"] == "precedent"
        and case["structured_payload"].get("outcome") == "denied"
        and rule["role"] == "support"
        and (cutoff := rule["structured_payload"].get("crt_min_um"))
        and case["structured_payload"].get("crt_um", 0) >= cutoff
        for case in row["evidence"]
        for rule in row["evidence"]
    ):
        row["gap_flags"] = [
            f for f in row["gap_flags"] if f != "precedent_denial_despite_cutoff"
        ]
    precision = row.get("valid_from_precision") or "day"
    row["valid_from_precision"] = precision
    is_month = precision == "month"
    uncertain = is_month and params["day"][:7] == row["valid_from"][:7]
    row["effective_date_uncertain"] = uncertain
    row["commencement_window"] = row["valid_from"][:7] if is_month else None
    if uncertain and "commencement_date_month_only" not in row["gap_flags"]:
        row["gap_flags"] = sorted({*row["gap_flags"], "commencement_date_month_only"})
    return row


def as_of(
    db: sqlite3.Connection,
    day: date,
    *,
    entity_id=None,
    indication=None,
    known_at: date | None = None,
    facility=None,
    stay_days=1,
    copay=20,
    modifier="기본",
):
    """Retrospective by default. Set known_at to hide later publications."""
    if entity_id and entity_id.startswith("workflow:"):
        result = workflow_as_of(
            db,
            entity_id,
            day,
            known_at=known_at,
            facility_tier=facility,
        )
        return {**result, "fees": []}
    params = {
        "day": day.isoformat(),
        "known": (known_at or date.max).isoformat(),
        "id": entity_id,
        "ind": indication,
        "facility": facility,
        "days": stay_days,
        "rate": copay,
        "modifier": modifier,
    }

    def rows(sql, **extra):
        cursor = db.execute(sql, params | extra)
        return [
            dict(zip([col[0] for col in cursor.description], r, strict=True))
            for r in cursor
        ]

    # Publication order can differ from effective order. A known delisting still
    # bounds the old price when an intervening price change is not yet public.
    rules = rows("""WITH announced AS (
      SELECT *,
             CASE WHEN lead(valid_from_precision) OVER timeline = 'month'
                  THEN date(lead(valid_from) OVER timeline, '+1 month', '-1 day')
                  ELSE date(lead(valid_from) OVER timeline, '-1 day')
             END AS scheduled_to,
             lead(observed_at) OVER timeline AS scheduled_at
      FROM assertions
      WHERE observed_at<=:known AND subject_entity_id NOT LIKE 'workflow:%'
        AND (:id IS NULL OR subject_entity_id=:id
          OR subject_entity_id IN (SELECT entity_id FROM entities WHERE parent_entity_id=:id)
          OR (:ind IS NULL AND indication_entity_id=:id))
        AND (:ind IS NULL OR indication_entity_id=:ind) AND :facility IS NULL
      WINDOW timeline AS (
        PARTITION BY subject_entity_id,indication_entity_id,track,qualifiers ORDER BY valid_from
      )
    )
    SELECT * FROM announced
    WHERE valid_from<=:day AND (valid_to IS NULL OR valid_to>=:day OR end_observed_at>:known)
      AND (scheduled_to IS NULL OR scheduled_to>=:day)
    ORDER BY assertion_id""")
    for row in rules:
        _hydrate_assertion(db, row, params)
    fees = rows("""SELECT f.*,a.event_id,a.attribution,a.source_url,a.sha256,n.formula,n.scope,n.exclusions FROM fees f JOIN artifacts a USING(artifact_id)
      JOIN fee_assumptions n USING(code_system) WHERE effective_from<=:day AND (effective_to IS NULL OR effective_to>=:day
        OR (end_observed_at>:known AND scheduled_to>=:day))
      AND observed_at<=:known AND (:id IS NULL OR entity_id=:id) AND :ind IS NULL
      AND (:facility IS NULL OR facility_tier=:facility) AND time_modifier=:modifier AND stay_days=:days AND copay_rate_pct=:rate
      ORDER BY code,facility_tier""")
    for fee in fees:
        if fee["end_observed_at"] and fee["end_observed_at"] > params["known"]:
            fee["effective_to"] = fee["scheduled_to"]
            fee["scheduled_to"] = fee["end_observed_at"] = None
    return {"assertions": rules, "fees": fees}


def workflow_as_of(
    db: sqlite3.Connection,
    workflow_id: str,
    day: date,
    *,
    known_at: date | None = None,
    actor: str | None = None,
    facility_tier: str | None = None,
    setting: str | None = None,
):
    """Query workflow rules bi-temporally with applicability filtering and ophthalmology exclusions."""
    if not workflow_id.startswith("workflow:"):
        raise ValueError(f"workflow_id must start with 'workflow:': {workflow_id}")
    params = {
        "day": day.isoformat(),
        "known": (known_at or date.max).isoformat(),
        "workflow_id": workflow_id,
    }
    cursor = db.execute(
        """WITH announced AS (
      SELECT *,
             CASE WHEN lead(valid_from_precision) OVER timeline = 'month'
                  THEN date(lead(valid_from) OVER timeline, '+1 month', '-1 day')
                  ELSE date(lead(valid_from) OVER timeline, '-1 day')
             END AS scheduled_to,
             lead(observed_at) OVER timeline AS scheduled_at
      FROM assertions
      WHERE subject_entity_id=:workflow_id AND observed_at<=:known
      WINDOW timeline AS (
        PARTITION BY subject_entity_id,indication_entity_id,track,qualifiers ORDER BY valid_from
      )
    )
    SELECT * FROM announced
    WHERE valid_from<=:day AND (valid_to IS NULL OR valid_to>=:day OR end_observed_at>:known)
      AND (scheduled_to IS NULL OR scheduled_to>=:day)
    ORDER BY assertion_id""",
        params,
    )
    raw_rules = [
        dict(zip([col[0] for col in cursor.description], r, strict=True))
        for r in cursor
    ]
    assertions = []
    exclusions = []
    for row in raw_rules:
        _hydrate_assertion(db, row, params)
        supports = [e for e in row["evidence"] if e["role"] == "support"]
        actors = list(
            dict.fromkeys(
                v
                for e in supports
                if (v := e["structured_payload"].get("actor"))
            )
        )
        authority_type = next(
            (
                v
                for e in supports
                if (v := e["structured_payload"].get("authority_type"))
            ),
            None,
        )
        applicable_tiers = list(
            dict.fromkeys(
                t
                for e in supports
                for t in (e["structured_payload"].get("applicable_tiers") or [])
            )
        )
        applicable_settings = list(
            dict.fromkeys(
                s
                for e in supports
                for s in (e["structured_payload"].get("applicable_settings") or [])
            )
        )
        oph_flags = [
            e["structured_payload"]["applies_to_ophthalmology"]
            for e in supports
            if "applies_to_ophthalmology" in e["structured_payload"]
            and isinstance(e["structured_payload"]["applies_to_ophthalmology"], bool)
        ]
        if False in oph_flags:
            applies_to_oph = False
        elif True in oph_flags:
            applies_to_oph = True
        else:
            applies_to_oph = None

        if actor and actors and actor not in actors:
            continue
        if facility_tier and applicable_tiers and facility_tier not in applicable_tiers:
            continue
        if setting and applicable_settings and setting not in applicable_settings:
            continue

        row["actor"] = actors[0] if actors else None
        row["authority_type"] = authority_type
        row["applicable_tiers"] = applicable_tiers
        row["applicable_settings"] = applicable_settings
        row["applies_to_ophthalmology"] = applies_to_oph

        if applies_to_oph is False:
            if "ophthalmology_excluded" not in row["gap_flags"]:
                row["gap_flags"] = sorted({*row["gap_flags"], "ophthalmology_excluded"})
            exclusions.append(row)
        else:
            assertions.append(row)

    all_flags = sorted(
        {
            flag
            for item in (*assertions, *exclusions)
            for flag in item["gap_flags"]
        }
    )
    return {
        "status": "ok" if (assertions or exclusions) else "no_match",
        "workflow_id": workflow_id,
        "as_of": params["day"],
        "known_at": known_at.isoformat() if known_at else None,
        "filters": {
            "actor": actor,
            "facility_tier": facility_tier,
            "setting": setting,
        },
        "gap_flags": all_flags,
        "assertions": assertions,
        "exclusions": exclusions,
    }
