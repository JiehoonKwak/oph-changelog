import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import get_args

from .catalog import Catalog
from .compile_db import DB, as_of, compile_db, delta, populate, readonly
from .freshness import SOURCES_PATH, check_sources
from .models import Specialty, Tier
from .personal_overlay import personal_query
from .verify import check_cache, scan_tree, verify_snapshot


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
        print(
            json.dumps(
                as_of(db, args.as_of, **_filters(args)), ensure_ascii=False, indent=2
            )
        )


def _personal(args):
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


def _show_plan(plan):
    print(
        f"D1 dry run | {len(plan.upserts)} upserts | {len(plan.deletes)} deletes | {plan.count}/50000 rows"
    )


def main():
    args = _parser().parse_args()
    try:
        args.func(args)
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"oph: {exc}", file=sys.stderr)
        return 1
    return 0
