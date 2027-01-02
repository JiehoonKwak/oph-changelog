import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import get_args

from .catalog import Catalog
from .compile_db import DB, as_of, compile_db, delta, populate, readonly, workflow_as_of
from .freshness import SOURCES_PATH, check_sources
from .models import Actor, Specialty, Tier
from .personal_overlay import personal_query
from .signals import (
    DEFAULT_MAX_PAGES,
    DEFAULT_OVERLAP_DAYS,
    SOURCE_REGISTRY,
    diff_clauses,
    fetch_signals,
    parse_notice,
)
from .verify import (
    MAX_WRITES,
    check_cache,
    recheck_attachments,
    scan_tree,
    verify_snapshot,
)


def _parser():
    parser = argparse.ArgumentParser(prog="oph")
    commands = parser.add_subparsers(required=True)
    for name, handler in (("verify", _verify), ("compile", _compile)):
        cmd = commands.add_parser(name)
        cmd.set_defaults(func=handler)
        cmd.add_argument(
            "--previous",
            type=Path,
            help="D1 mirror from the previous successful sync (default: empty)",
        )
        cmd.add_argument(
            "--baseline",
            type=Path,
            help="Trusted last-published snapshot used to verify failed-source retention without changing d1.sql mode",
        )
        if name == "verify":
            cmd.add_argument(
                "--recheck",
                metavar="ARTIFACT_ID",
                action="extend",
                nargs="+",
                help="Check attachment SHA-256 and cited material-list XLSX cells (repeatable, default: offline)",
            )
    check = commands.add_parser("check-sources")
    check.set_defaults(func=_check_sources)
    check.add_argument(
        "--sources",
        nargs="+",
        help="Subset of source_ids to probe (default: all configured sources)",
    )
    check.add_argument("--timeout", type=float, default=20.0)
    check.add_argument("--dry-run", action="store_true")
    check.add_argument(
        "--fail-on-error",
        action="store_true",
        help="Return non-zero exit code if any probed source recorded upstream-failure",
    )
    sources_cmd = commands.add_parser("sources")
    sources_cmd.set_defaults(func=_sources)
    fetch = commands.add_parser("fetch-signals")
    fetch.set_defaults(func=_fetch_signals)
    fetch.add_argument(
        "--since",
        type=date.fromisoformat,
        help="Cutoff date YYYY-MM-DD (overrides per-source checkpoint when set; default: checkpoint - overlap or 14 days ago)",
    )
    fetch.add_argument(
        "--sources",
        nargs="+",
        help="Subset of signal source_ids to fetch (see `oph sources`)",
    )
    fetch.add_argument("--timeout", type=float, default=20.0)
    fetch.add_argument("--out", type=Path, help="Optional JSON output file path")
    fetch.add_argument(
        "--state",
        type=Path,
        help="Durable per-source checkpoint state JSON path (stored outside tracked Git)",
    )
    fetch.add_argument(
        "--receipt",
        type=Path,
        help="Compact machine-readable orchestration receipt JSON path",
    )
    fetch.add_argument(
        "--overlap-days",
        type=int,
        default=DEFAULT_OVERLAP_DAYS,
        help=f"Days of overlap before each source's last_success_at (default: {DEFAULT_OVERLAP_DAYS})",
    )
    fetch.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"Maximum pages per paginated board before reporting a coverage gap (default: {DEFAULT_MAX_PAGES})",
    )
    fetch.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry only failed sources or failed partitions recorded in --state",
    )
    fetch.add_argument(
        "--fail-on-error",
        action="store_true",
        help="Return non-zero exit code if any required source fails or has a coverage gap",
    )
    from .archive.collect import GROUPS, SOURCES

    for name, handler in (("archive", _archive), ("audit-gaps", _audit)):
        cmd = commands.add_parser(name)
        cmd.set_defaults(func=handler)
        cmd.add_argument("--archive-dir", required=True, type=Path)
        cmd.add_argument("--source", action="append", choices=(*GROUPS, *SOURCES))
        if name == "archive":
            cmd.add_argument("--cache-dir", type=Path)
            cmd.add_argument(
                "--offline",
                action="store_true",
                help="Check stored hashes, retry extraction and import any local cache without network access",
            )
            cmd.add_argument(
                "--max-pages", type=int, default=10000,
                help="Pages per partition, or 0 to drain the existing document queue only",
            )
            cmd.add_argument("--max-documents", type=int, default=100000, help="Per source in this run")
            cmd.add_argument(
                "--refresh", action="store_true", help="Start new scans and recheck original bytes"
            )
            cmd.add_argument("--fail-on-gap", action="store_true")
        else:
            action = cmd.add_mutually_exclusive_group()
            action.add_argument("--drop", metavar="ID")
            action.add_argument("--restore", metavar="ID")
            action.add_argument(
                "--manifest",
                action="store_true",
                help="Stream private inventory, versions and page receipts as JSON Lines",
            )
            action.add_argument("--search", metavar="TEXT")
            cmd.add_argument("--reason")
    parse_cmd = commands.add_parser("parse-notice")
    parse_cmd.set_defaults(func=_parse_notice)
    parse_cmd.add_argument("path", type=Path, help="Path to local cached HWP/ZIP/HTML")
    parse_cmd.add_argument(
        "--kind", choices=["auto", "hwp", "drg-zip", "drg-xlsx", "html"], default="auto"
    )
    parse_cmd.add_argument(
        "--undated-period",
        type=date.fromisoformat,
        nargs=2,
        metavar=("START", "END"),
        help="Inclusive dates from the notice for DRG sheets without date columns",
    )
    diff_cmd = commands.add_parser("diff-clauses")
    diff_cmd.set_defaults(func=_diff_clauses)
    diff_cmd.add_argument("old_path", type=Path)
    diff_cmd.add_argument("new_path", type=Path)
    public = commands.add_parser("query")
    public.set_defaults(func=_query)
    personal = commands.add_parser("personal-query")
    personal.set_defaults(func=_personal)
    personal.add_argument("--personal-dir", type=Path, required=True)
    for cmd in (public, personal):
        cmd.add_argument("--as-of", required=True, type=date.fromisoformat)
        cmd.add_argument(
            "--known-at",
            type=date.fromisoformat,
            help="Only show information published by this date",
        )
        entity = cmd.add_mutually_exclusive_group()
        entity.add_argument("--entity", "--entity-id", dest="entity_id")
        entity.add_argument("--code", help="DRG code, e.g. C05100")
        cmd.add_argument("--indication", help="Canonical disease ID")
        cmd.add_argument("--facility", choices=get_args(Tier))
        cmd.add_argument("--actor", choices=get_args(Actor))
        cmd.add_argument("--setting", help="Workflow setting filter")
        cmd.add_argument("--stay-days", type=int, default=1)
        cmd.add_argument("--copay", type=int, default=20)
        cmd.add_argument("--modifier", choices=["기본", "야간공휴"], default="기본")
    return parser


def _filters(args):
    return {
        "entity_id": "drg:" + args.code.lower() if args.code else args.entity_id,
        "indication": args.indication,
        "known_at": args.known_at,
        "facility": args.facility,
        "stay_days": args.stay_days,
        "copay": args.copay,
        "modifier": args.modifier,
    }


def _query(args):
    with closing(readonly(DB)) as db:
        if args.entity_id and args.entity_id.startswith("workflow:"):
            result = workflow_as_of(
                db,
                args.entity_id,
                args.as_of,
                known_at=args.known_at,
                actor=args.actor,
                facility_tier=args.facility,
                setting=args.setting,
            )
        else:
            if args.actor or args.setting:
                raise ValueError(
                    "--actor and --setting are only supported with workflow:* entities"
                )
            result = as_of(db, args.as_of, **_filters(args))
        print(json.dumps(result, ensure_ascii=False, indent=2))


def _personal(args):
    if args.entity_id and args.entity_id.startswith("workflow:"):
        overlay = personal_query(
            args.personal_dir, args.as_of, **(_filters(args) | {"facility": None})
        )
        with closing(readonly(DB)) as db:
            result = workflow_as_of(
                db,
                args.entity_id,
                args.as_of,
                known_at=args.known_at,
                actor=args.actor,
                facility_tier=args.facility,
                setting=args.setting,
            )
        result["notes"] = overlay["notes"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.actor or args.setting:
        raise ValueError(
            "--actor and --setting are only supported with workflow:* entities"
        )
    result = personal_query(args.personal_dir, args.as_of, **_filters(args))
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _catalog():
    scan_tree(Path.cwd())
    c = Catalog.read()
    check_cache(c, Path.cwd())
    for source in c.sources.values():
        print(
            source.source_id,
            source.status,
            "success",
            source.last_success_at.isoformat(),
            "attempt",
            source.last_attempt_at.isoformat(),
        )
    return c


def _compile(args):
    plan = compile_db(_catalog(), previous=args.previous, baseline=args.baseline)
    print(
        f"{DB} + {DB.parent}/parquet/*.parquet + {DB.parent}/web/*.json + {DB.parent}/d1*.sql"
    )
    _show_plan(plan)


def _verify(args):
    c = _catalog()
    verify_snapshot(DB)
    if args.recheck:
        recheck_attachments(c, args.recheck)
        print("Download SHA-256 verified:", *args.recheck)
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        populate(db, c)
        baseline = args.baseline or args.previous or (DB if DB.exists() else None)
        plan = delta(db, args.previous, retention_baseline=baseline)
    print(
        f"OK | 6 invariants | {len(get_args(Specialty))} subspecialties | {len(c.entities)} entities | {len(c.fees)} fees"
    )
    _show_plan(plan)


def _check_sources(args):
    selected = set(args.sources) if args.sources else None
    updated = check_sources(
        SOURCES_PATH,
        only=selected,
        timeout=args.timeout,
        dry_run=args.dry_run,
    )
    failed = []
    for source in updated:
        print(
            source.source_id,
            source.status,
            "success",
            source.last_success_at.isoformat(),
            "attempt",
            source.last_attempt_at.isoformat(),
        )
        if (selected is None or source.source_id in selected) and source.status != "ok":
            failed.append(source.source_id)
    if args.fail_on_error and failed:
        raise ValueError(f"upstream-failure recorded for: {', '.join(failed)}")


def _sources(_args):
    from dataclasses import asdict

    rows = [asdict(spec) for spec in SOURCE_REGISTRY.values()]
    print(json.dumps(rows, ensure_ascii=False, indent=2))


def _fetch_signals(args):
    result = fetch_signals(
        since=args.since,
        only=set(args.sources) if args.sources else None,
        timeout=args.timeout,
        state_path=args.state,
        receipt_path=args.receipt,
        overlap_days=args.overlap_days,
        max_pages=args.max_pages,
        retry_failed=args.retry_failed,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp.write_text(rendered + "\n", encoding="utf-8")
        tmp.replace(args.out)
    print(rendered)
    receipt = result.get("receipt") or {}
    if args.fail_on_error and not receipt.get("required_complete", True):
        failed = ", ".join(receipt.get("required_failures") or [])
        raise ValueError(f"required signal source failures or coverage gaps: {failed}")


def _archive(args):
    from .archive.collect import collect

    if args.max_pages < 0 or args.max_documents < 0:
        raise ValueError("max-pages and max-documents must be non-negative")
    if args.refresh and not args.max_pages:
        raise ValueError("--refresh requires a positive page limit")
    if args.offline and args.refresh:
        raise ValueError("--offline excludes --refresh")
    result = collect(
        args.archive_dir,
        args.source,
        max_pages=args.max_pages,
        max_documents=args.max_documents,
        cache_dir=args.cache_dir,
        offline=args.offline,
        refresh=args.refresh,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.fail_on_gap and result["outcome"] == "coverage_gap":
        raise ValueError("incomplete archive coverage")


def _audit(args):
    from .archive.audit import audit, manifest

    if args.reason and not args.drop:
        raise ValueError("--reason requires --drop")
    if args.manifest:
        for record in manifest(args.archive_dir, args.source):
            print(record)
        return
    result = audit(args.archive_dir, args.source, search=args.search, drop=args.drop,
                   restore=args.restore, reason=args.reason)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _parse_notice(args):
    result = parse_notice(
        args.path,
        kind=args.kind,
        undated_period=tuple(args.undated_period) if args.undated_period else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


def _diff_clauses(args):
    old_text = args.old_path.read_text(encoding="utf-8")
    new_text = args.new_path.read_text(encoding="utf-8")
    changes = diff_clauses(old_text, new_text)
    summary = {
        kind: sum(1 for c in changes if c["change_kind"] == kind)
        for kind in (
            "new",
            "substantive_change",
            "rescinded",
            "editorial_wording",
            "carry_forward",
        )
    }
    print(
        json.dumps(
            {"summary": summary, "changes": changes}, ensure_ascii=False, indent=2
        )
    )


def _show_plan(plan):
    print(
        f"D1 dry run | {len(plan.upserts)} upserts | {len(plan.deletes)} deletes | "
        f"{plan.total_writes}/{MAX_WRITES} estimated writes including indexes and schema"
    )


def main():
    args = _parser().parse_args()
    try:
        args.func(args)
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"oph: {exc}", file=sys.stderr)
        return 1
    return 0
