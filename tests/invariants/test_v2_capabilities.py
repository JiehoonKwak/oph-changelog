"""Regression tests for v2 decision-changelog model, additive D1 migrations, public hygiene, overlay safety, and CLI."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from oph_changelog import cli
from oph_changelog.compile_db import SCHEMA, compile_db, delta, populate
from oph_changelog.personal_overlay import personal_query
from oph_changelog.signals import SOURCE_REGISTRY, diff_clauses
from oph_changelog.verify import scan_file


@pytest.mark.parametrize(
    ("relpath", "text", "match"),
    [
        (".agents/" + "interview/README.md", "notes", "private path"),
        ("docs/guide.md", "See ~/" + ".agents/rules/REVIEW.md", "local workflow"),
        ("docs/guide.md", "Run on m1" + "pro daily", "local workflow"),
        ("docs/guide.md", "session m3" + "max:codex:abc123", "local workflow"),
        ("docs/guide.md", "Triggered by daily" + "-interview", "local workflow"),
    ],
)
def test_public_hygiene_blocks_local_workflow_leaks(relpath, text, match):
    with pytest.raises(ValueError, match=match):
        scan_file(Path(relpath), text.encode())


def test_personal_overlay_ignores_repo_docs_and_agent_skills(snapshot, tmp_path):
    personal = tmp_path / "ext-notes"
    (personal / "notes" / "retina").mkdir(parents=True)
    (personal / ".agents" / "skills" / "verify-local").mkdir(parents=True)
    (personal / "VISION.md").write_text("---\nstatus: confirmed\n---\n# Vision\n")
    (personal / ".agents" / "skills" / "verify-local" / "SKILL.md").write_text(
        "---\nname: verify-local\n---\n# Skill\n"
    )
    (personal / "notes" / "retina" / "rvo.md").write_text(
        "---\nentity_ids:\n  - disease:rvo\n---\nPrivate clinical pearl.\n"
    )
    res = personal_query(
        personal,
        date(2026, 11, 5),
        database=snapshot,
        entity_id="disease:rvo",
    )
    assert len(res["notes"]) == 1
    assert res["notes"][0]["path"] == "notes/retina/rvo.md"


def test_additive_schema_migration_and_cross_schema_failed_retention(
    clean_catalog, tmp_path
):
    """Older live D1 lacking newly added columns receives ALTER TABLE migrations and still validates retention."""
    legacy_db = tmp_path / "legacy.db"
    # Project an earlier release without the new event, warning and fee columns.
    legacy_schema = (
        SCHEMA.replace(
            "proposal_notice_number TEXT,lifecycle_stage TEXT,decision_impact TEXT,before_vs_after_ko TEXT,",
            "",
        )
        .replace("pitfall_warnings TEXT,", "")
        .replace("scheduled_to TEXT,end_observed_at TEXT,", "")
        .replace("insurer_calculation TEXT,", "")
    )
    with closing(sqlite3.connect(legacy_db, uri=True)) as ldb:
        ldb.executescript("PRAGMA foreign_keys=ON;" + legacy_schema)
        # Seed legacy DB from a fresh current DB by projecting shared columns
        cur_db = tmp_path / "cur.db"
        compile_db(clean_catalog, cur_db)
        ldb.execute("ATTACH DATABASE ? AS cur", (cur_db.resolve().as_uri() + "?mode=ro",))
        for (tbl,) in ldb.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid"
        ).fetchall():
            cols = ",".join(
                r[1] for r in ldb.execute(f"PRAGMA table_info({tbl})").fetchall()
            )
            ldb.execute(f"INSERT INTO main.{tbl} ({cols}) SELECT {cols} FROM cur.{tbl}")
        ldb.commit()
        ldb.execute("DETACH DATABASE cur")

    # 1. Compiling against legacy_db as --previous emits ALTER TABLE migrations and replays cleanly
    plan = compile_db(clean_catalog, tmp_path / "migrated.db", previous=legacy_db)
    assert any("ALTER TABLE events ADD COLUMN decision_impact TEXT;" in m for m in plan.migrations)
    assert any("ALTER TABLE assertions ADD COLUMN pitfall_warnings TEXT;" in m for m in plan.migrations)
    assert "ALTER TABLE fees ADD COLUMN end_observed_at TEXT;" in plan.migrations
    assert "ALTER TABLE fees ADD COLUMN insurer_calculation TEXT;" in plan.migrations
    # Only schedules with an end revision or calculated insurer share need a write.
    fee_updates = [q for q in plan.upserts if q.startswith("INSERT INTO fees ")]
    revised = sum(f.end_observed_at is not None for f in clean_catalog.fees)
    calculated = sum(
        clean_catalog.artifacts[f.artifact_id].artifact_role == "drg_fee_lookup"
        for f in clean_catalog.fees
    )
    assert len(fee_updates) == revised + calculated

    with closing(sqlite3.connect(legacy_db, uri=True)) as ldb:
        ldb.executescript("PRAGMA foreign_keys=ON;" + plan.sql())
        assert ldb.execute("PRAGMA foreign_key_check").fetchall() == []
        assert ldb.execute("SELECT count(end_observed_at) FROM fees").fetchone()[0] == revised
        assert ldb.execute("SELECT count(insurer_calculation) FROM fees").fetchone()[0] == calculated
        ev_cols = {r[1] for r in ldb.execute("PRAGMA table_info(events)").fetchall()}
        assert {"lifecycle_stage", "decision_impact", "before_vs_after_ko", "proposal_notice_number"} <= ev_cols

    # 2. Failed-source retention against an older-schema baseline still works via shared-column intersection
    hira_fail = clean_catalog.sources["hira"].after_attempt(
        clean_catalog.sources["hira"].last_attempt_at + timedelta(hours=1),
        status_code=500,
    )
    failed_cat = replace(
        clean_catalog, sources=clean_catalog.sources | {"hira": hira_fail}
    )
    # Build a second un-migrated legacy snapshot for retention test
    legacy_ret = tmp_path / "legacy-ret.db"
    with closing(sqlite3.connect(legacy_ret, uri=True)) as rdb:
        rdb.executescript("PRAGMA foreign_keys=ON;" + legacy_schema)
        rdb.execute("ATTACH DATABASE ? AS cur", (cur_db.resolve().as_uri() + "?mode=ro",))
        for (tbl,) in rdb.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid"
        ).fetchall():
            cols = ",".join(
                r[1] for r in rdb.execute(f"PRAGMA table_info({tbl})").fetchall()
            )
            rdb.execute(f"INSERT INTO main.{tbl} ({cols}) SELECT {cols} FROM cur.{tbl}")
        rdb.commit()
        rdb.execute("DETACH DATABASE cur")

    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, failed_cat)
        ret_plan = delta(db, retention_baseline=legacy_ret)
    assert ret_plan.count > 0


def test_clause_diff_separates_carry_forward_editorial_and_substantive():
    old = "가. 투여대상: 분지망막정맥폐쇄(BRVO)\n나. 교체투여: nAMD 1회 인정\n다. 기존 삭제 조항\n"
    new = "가. 투여대상: 망막정맥폐쇄(BRVO, CRVO)\n나. 교체투여: nAMD 1회 인정\n라. 신설 단서 조항\n"
    changes = diff_clauses(old, new)
    by_kind = {c["change_kind"] for c in changes}
    assert "substantive_change" in by_kind
    assert "carry_forward" in by_kind
    assert "new" in by_kind
    # Punctuation-only tweak classifies as editorial_wording
    ed = diff_clauses("가. 투여대상: BRVO", "가. 투여대상: BRVO.")
    assert [c["change_kind"] for c in ed] == ["editorial_wording"]
    # Numeric decimals and range hyphens MUST be preserved as substantive_change
    dose = diff_clauses("가. 투여용량: 1.0 mg", "가. 투여용량: 10 mg")
    assert [c["change_kind"] for c in dose] == ["substantive_change"]
    interval = diff_clauses("가. 투여간격: 1-2주", "가. 투여간격: 12주")
    assert [c["change_kind"] for c in interval] == ["substantive_change"]


def test_parse_notice_cli_serializes_dates_cleanly(tmp_path, monkeypatch, capsys):
    html = tmp_path / "notice.html"
    html.write_text(
        """<html><body>
        <div class="viewCont">
          <div class="title">보건복지부 고시 제2026-222호 일부개정</div>
          <ul class="writer"><li>2026-10-29</li></ul>
          <div class="view">시행일: 2026년 11월 1일</div>
        </div>
        </body></html>""",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["oph", "parse-notice", str(html)])
    assert cli.main() == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["kind"] == "hira_notice_html"
    assert parsed["notice"]["posted_at"] == "2026-10-29"
    assert parsed["notice"]["effective_from"] == "2026-11-01"


def test_dispute_links_do_not_treat_professional_exams_as_strabismus(monkeypatch):
    from oph_changelog import signals

    monkeypatch.setattr(
        signals,
        "_http_get",
        lambda *args, **kwargs: (
            '<a href="/exam">공인회계사시험</a><a href="/case">소아 사시수술 분쟁</a>'
        ),
    )
    results = signals.fetch_signals(only={"fss_dispute"})
    assert [item["title"] for item in results["signals"]] == ["소아 사시수술 분쟁"]


def test_source_registry_marks_restricted_sources_private_fulltext_only():
    for sid in ("mohw_health_policy_committee", "fss_dispute", "kmedi_dispute", "kca_dispute", "neca_nhta"):
        assert SOURCE_REGISTRY[sid].private_fulltext_only is True
    assert SOURCE_REGISTRY["mohw_health_policy_committee"].license_class == "kogl_4_link_only"


def test_cli_sources_and_diff_clauses(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["oph", "sources"])
    assert cli.main() == 0
    rows = json.loads(capsys.readouterr().out)
    assert any(r["source_id"] == "hira_fee_api" for r in rows)

    old_f = tmp_path / "old.txt"
    new_f = tmp_path / "new.txt"
    old_f.write_text("동일 문장\n구 문장\n", encoding="utf-8")
    new_f.write_text("동일 문장\n신 문장\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["oph", "diff-clauses", str(old_f), str(new_f)])
    assert cli.main() == 0
    diff_out = json.loads(capsys.readouterr().out)
    assert diff_out["summary"]["carry_forward"] == 1
    assert diff_out["summary"]["substantive_change"] == 1
