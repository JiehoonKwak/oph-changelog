"""End-to-end clean-checkout tests for source-failure freshness, retention, and recovery."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from oph_changelog import cli, freshness
from oph_changelog.catalog import Catalog
from oph_changelog.compile_db import compile_db, delta, populate
from oph_changelog.freshness import PROBE_URLS, check_sources


def _copy_clean_checkout(repo_root: Path, dest: Path) -> None:
    """Create a fresh checkout with no build/ directory (simulating clean GitHub Actions CI)."""
    shutil.copytree(repo_root / "data", dest / "data")
    shutil.copytree(repo_root / "content", dest / "content")
    shutil.copy2(repo_root / "pyproject.toml", dest / "pyproject.toml")
    shutil.copy2(repo_root / "uv.lock", dest / "uv.lock")


def _write_sources(path: Path, sources: dict) -> None:
    path.write_text(
        "\n".join(s.model_dump_json() for s in sources.values()) + "\n",
        encoding="utf-8",
    )


def test_every_configured_source_has_probe_url(catalog):
    assert set(catalog.sources.keys()) <= set(PROBE_URLS.keys())


def test_clean_checkout_failure_retention_and_recovery_lifecycle(clean_catalog, tmp_path):
    repo_root = Path.cwd()
    # 1. Build trusted published baseline from a healthy catalog (all sources ok)
    baseline_db = tmp_path / "trusted-release" / "oph-changelog.db"
    compile_db(clean_catalog, baseline_db)

    # 2. Create a completely fresh checkout (no build/ directory) seeded with healthy sources
    checkout = tmp_path / "clean-checkout"
    checkout.mkdir()
    _copy_clean_checkout(repo_root, checkout)
    sources_file = checkout / "data" / "events" / "sources.jsonl"
    _write_sources(sources_file, clean_catalog.sources)
    orig_rules = (checkout / "data" / "assertions" / "rules.jsonl").read_bytes()

    # 3. Run real collector check_sources() with simulated HTTP 500 on hira
    orig_catalog = Catalog.read(checkout / "data")
    fail_time = orig_catalog.sources["hira"].last_attempt_at + timedelta(hours=1)
    updated = check_sources(
        sources_file,
        only={"hira"},
        now=fail_time,
        probe=lambda _url: 500,
    )
    hira_failed = next(s for s in updated if s.source_id == "hira")
    assert hira_failed.status == "upstream-failure"
    assert hira_failed.last_success_at == orig_catalog.sources["hira"].last_success_at
    assert hira_failed.last_attempt_at == fail_time
    # Clinical files untouched by collector
    assert (checkout / "data" / "assertions" / "rules.jsonl").read_bytes() == orig_rules

    failed_catalog = Catalog.read(checkout / "data")

    # 4. Safe bootstrap/no-baseline rejection: fresh checkout WITHOUT --baseline MUST fail
    with pytest.raises(ValueError, match="requires a previous snapshot"):
        compile_db(failed_catalog, checkout / "build" / "oph-changelog.db")
    assert not (checkout / "build" / "oph-changelog.db").exists()

    # 5. Clean CI WITH trusted --baseline passes, builds full d1.sql + web JSON showing failure
    full_plan = compile_db(
        failed_catalog,
        checkout / "build" / "oph-changelog.db",
        baseline=baseline_db,
    )
    assert full_plan.count > 4000
    web_ref = json.loads((checkout / "build" / "web" / "reference.json").read_text())
    assert web_ref["sources"]["hira"]["status"] == "upstream-failure"
    assert (
        web_ref["sources"]["hira"]["last_attempt_at"]
        != web_ref["sources"]["hira"]["last_success_at"]
    )

    # 6. Live D1 deploy WITH --previous emits ONLY 1 sources upsert and 0 clinical deletes
    d1_plan = compile_db(
        failed_catalog,
        checkout / "build-d1" / "oph-changelog.db",
        previous=baseline_db,
    )
    assert len(d1_plan.upserts) == 1
    assert len(d1_plan.deletes) == 0
    assert "INSERT INTO sources" in d1_plan.upserts[0]

    # 7. Tampering with last_success_at on a failed source MUST fail against trusted baseline
    tampered = Catalog.read(checkout / "data")
    tampered.sources["hira"] = tampered.sources["hira"].model_copy(
        update={
            "last_success_at": orig_catalog.sources["hira"].last_success_at
            + timedelta(minutes=1)
        }
    )
    with (
        closing(sqlite3.connect(":memory:", uri=True)) as db,
        pytest.raises(ValueError, match="cannot alter last_success_at"),
    ):
        populate(db, tampered)
        delta(db, retention_baseline=baseline_db)

    # 8. Dropping a non-sentinel clinical record backed by failed source MUST fail against trusted baseline
    dropped = Catalog.read(checkout / "data")
    dropped.assertions.pop("dme-2023-184")
    with pytest.raises(
        ValueError, match="failed source cannot modify retained clinical snapshot"
    ):
        compile_db(
            dropped,
            checkout / "build-bad" / "oph-changelog.db",
            baseline=baseline_db,
        )

    # 9. Recovery: collector probes HTTP 200 later, restoring status == "ok" and clean bootstrap compile
    recover_time = fail_time + timedelta(hours=1)
    recovered = check_sources(
        sources_file,
        only={"hira"},
        now=recover_time,
        probe=lambda _url: 200,
    )
    hira_ok = next(s for s in recovered if s.source_id == "hira")
    assert hira_ok.status == "ok"
    assert hira_ok.last_success_at == recover_time
    assert hira_ok.last_attempt_at == recover_time
    recovered_catalog = Catalog.read(checkout / "data")
    compile_db(recovered_catalog, checkout / "build-recovered" / "oph-changelog.db")
    with closing(
        sqlite3.connect(checkout / "build-recovered" / "oph-changelog.db")
    ) as db:
        status_row = db.execute(
            "SELECT status FROM sources WHERE source_id='hira'"
        ).fetchone()
    assert status_row == ("ok",)


def test_missed_d1_deploy_catchup_separates_baseline_and_previous(
    clean_catalog, tmp_path
):
    """When live D1 missed an earlier healthy release, --baseline verifies retention while --previous diffs D1."""
    # T0: older snapshot currently live in D1
    stale_d1 = tmp_path / "live-d1.db"
    compile_db(clean_catalog, stale_d1)

    # T1: newer published GitHub Release where hira succeeded later (D1 missed this deploy)
    hira_t0 = clean_catalog.sources["hira"]
    t1 = hira_t0.last_success_at + timedelta(hours=1)
    release_cat = replace(
        clean_catalog,
        sources=clean_catalog.sources
        | {"hira": hira_t0.after_attempt(t1, status_code=200)},
    )
    release_baseline = tmp_path / "prior-release.db"
    compile_db(release_cat, release_baseline)

    # T2: subsequent crawl fails on hira (retaining last_success_at == T1)
    t2 = t1 + timedelta(hours=1)
    failed_cat = replace(
        release_cat,
        sources=release_cat.sources
        | {"hira": release_cat.sources["hira"].after_attempt(t2, status_code=500)},
    )

    # Passing only --previous=stale_d1 rejects because live D1 still has T0 != T1
    with pytest.raises(ValueError, match="cannot alter last_success_at"):
        compile_db(failed_cat, tmp_path / "fail.db", previous=stale_d1)

    # Passing both --previous=stale_d1 and --baseline=release_baseline succeeds and emits D1 catch-up delta
    plan = compile_db(
        failed_cat,
        tmp_path / "catchup.db",
        previous=stale_d1,
        baseline=release_baseline,
    )
    assert len(plan.upserts) == 1
    assert len(plan.deletes) == 0
    assert "INSERT INTO sources" in plan.upserts[0]
    assert t1.isoformat().replace("+00:00", "Z") in plan.upserts[0]
    assert t2.isoformat().replace("+00:00", "Z") in plan.upserts[0]


def test_check_sources_fail_on_error_scopes_to_selected_sources(
    clean_catalog, tmp_path, monkeypatch
):
    sources_file = tmp_path / "sources.jsonl"
    hira_failed = clean_catalog.sources["hira"].after_attempt(
        clean_catalog.sources["hira"].last_attempt_at + timedelta(hours=1),
        status_code=500,
    )
    _write_sources(
        sources_file,
        clean_catalog.sources | {"hira": hira_failed},
    )
    monkeypatch.setattr(cli, "SOURCES_PATH", sources_file)

    # Probing only mfds (200) must succeed even though unrelated hira is already failed
    monkeypatch.setattr(freshness, "http_status", lambda _url, timeout=20.0: 200)
    monkeypatch.setattr(
        sys, "argv", ["oph", "check-sources", "--sources", "mfds", "--fail-on-error"]
    )
    assert cli.main() == 0

    # Probing mfds when it returns 500 must fail
    monkeypatch.setattr(freshness, "http_status", lambda _url, timeout=20.0: 500)
    monkeypatch.setattr(
        sys, "argv", ["oph", "check-sources", "--sources", "mfds", "--fail-on-error"]
    )
    assert cli.main() == 1


def test_real_cli_clean_checkout_with_baseline_and_astro_failure_render(
    clean_catalog, tmp_path
):
    """Run real `oph verify`, `pytest`, `oph compile`, and Astro build in a fresh failed-source worktree."""
    repo_root = Path.cwd()
    baseline_db = tmp_path / "baseline.db"
    compile_db(clean_catalog, baseline_db)

    # Copy one coherent snapshot, including pending provenance and data edits.
    # A detached HEAD plus working-tree tests mixes incompatible snapshots.
    wt = tmp_path / "wt"
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    public_files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=repo_root,
    )
    for name in public_files.decode().split("\0"):
        if name and (repo_root / name).is_file():
            (wt / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo_root / name, wt / name)

    # Seed healthy baseline sources, then simulate failed HIRA fetch using real check_sources()
    sources_file = wt / "data" / "events" / "sources.jsonl"
    _write_sources(sources_file, clean_catalog.sources)
    orig = Catalog.read(wt / "data")
    check_sources(
        sources_file,
        only={"hira"},
        now=orig.sources["hira"].last_attempt_at + timedelta(hours=1),
        probe=lambda _url: 500,
    )
    # Without --baseline, real CLI MUST reject
    no_base = subprocess.run(
        ["uv", "run", "--project", str(repo_root), "oph", "compile"],
        cwd=wt,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_base.returncode != 0
    assert "requires a previous snapshot" in no_base.stderr

    # With --baseline, real CLI verify MUST pass
    ver = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(repo_root),
            "oph",
            "verify",
            "--baseline",
            str(baseline_db),
        ],
        cwd=wt,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ver.returncode == 0, ver.stderr
    assert "hira upstream-failure" in ver.stdout

    # Full pytest suite MUST also pass on a clean failed-source checkout when OPH_BASELINE_DB is set
    raw_workers = os.environ.get("PYTEST_XDIST_WORKER_COUNT", "")
    outer_workers = int(raw_workers) if raw_workers.isdigit() else 0
    inner_env = {
        k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST_")
    }
    inner_env["OPH_BASELINE_DB"] = str(baseline_db)
    inner_xdist = (
        ["-n", str(min(outer_workers, 4)), "--dist", "worksteal"]
        if outer_workers >= 2
        else ["-n", "0"]
    )
    suite = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(repo_root),
            "pytest",
            "-q",
            *inner_xdist,
            "-k",
            "not test_real_cli_clean_checkout_with_baseline_and_astro_failure_render",
        ],
        cwd=wt,
        env=inner_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert suite.returncode == 0, suite.stdout + "\n" + suite.stderr

    # With --baseline, real CLI compile MUST pass
    comp = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(repo_root),
            "oph",
            "compile",
            "--baseline",
            str(baseline_db),
        ],
        cwd=wt,
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, comp.stderr

    # Verify compiled web JSON always exposes failure status
    web_ref = json.loads((wt / "build" / "web" / "reference.json").read_text())
    assert web_ref["sources"]["hira"]["status"] == "upstream-failure"

    # Verify built Astro /sources/ renders visible failure status ("수집 실패" + "시도")
    if (repo_root / "web" / "node_modules").exists():
        shutil.copytree(
            repo_root / "web" / "node_modules",
            wt / "web" / "node_modules",
            symlinks=True,
        )
        built = subprocess.run(
            ["npm", "run", "build"],
            cwd=wt / "web",
            capture_output=True,
            text=True,
            check=False,
        )
        assert built.returncode == 0, built.stderr
        sources_html = (wt / "web" / "dist" / "sources" / "index.html").read_text(
            encoding="utf-8"
        )
        assert "수집 실패" in sources_html
        assert "시도" in sources_html
