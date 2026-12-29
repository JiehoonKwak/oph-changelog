"""Scheduled source-freshness probe updating only data/events/sources.jsonl."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .models import SourceFreshness
from .signals import COLLECTOR_AGENT, SOURCE_REGISTRY

SOURCES_PATH = Path("data/events/sources.jsonl")

PROBE_URLS: dict[str, str] = {
    **{k: spec.url for k, spec in SOURCE_REGISTRY.items() if not spec.requires_env},
    "hira": "https://www.hira.or.kr/rc/insu/insuadtcrtr/InsuAdtCrtrList.do?pgmid=HIRAA030069000000",
    "hira_drg": "https://www.hira.or.kr/bbsDummy.do?brdBltNo=12448&brdScnBltNo=4&pgmid=HIRAA020002000100",
    "mfds": "https://nedrug.mfds.go.kr/pbp/CCBAC02/getItem?jdgmnResultInfoSeq=20260000172",
    "mohw": "https://www.mohw.go.kr/board.es?mid=a10409020000&bid=0026",
    "pubmed": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=40876598&retmode=json",
    "pmc": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pmc&id=9727317&retmode=json",
    "law_go_kr": "https://www.law.go.kr/LSW/precInfoP.do?mode=0&precSeq=609435",
    "clinicaltrials": "https://clinicaltrials.gov/api/v2/studies/NCT04423718",
}


def http_status(url: str, *, timeout: float = 20.0) -> int:
    """Probe one authoritative source URL via curl with strict OS TLS verification (503 on transport failure)."""
    try:
        proc = subprocess.run(
            [
                "curl",
                "-sS",
                "-L",
                "--max-time",
                str(timeout),
                "-A",
                COLLECTOR_AGENT,
                "-H",
                "Accept-Language: ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
                "-o",
                os.devnull,
                "-w",
                "%{http_code}",
                url,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return 503
    if proc.returncode != 0:
        return 503
    code = proc.stdout.strip()
    return int(code) if code.isdigit() and int(code) > 0 else 503


def check_sources(
    path: Path = SOURCES_PATH,
    *,
    only: set[str] | None = None,
    timeout: float = 20.0,
    dry_run: bool = False,
    now: datetime | None = None,
    probe: Callable[[str], int] | None = None,
) -> list[SourceFreshness]:
    """Probe sources and persist updated SourceFreshness records without touching clinical data."""
    records = [
        SourceFreshness.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    known = {r.source_id for r in records}
    if only:
        unknown = sorted(only - known)
        if unknown:
            raise ValueError(f"unknown source_id: {', '.join(unknown)}")
    fetcher = probe or (lambda url: http_status(url, timeout=timeout))
    stamp = now or datetime.now(UTC)
    updated: list[SourceFreshness] = []
    for rec in records:
        if only and rec.source_id not in only:
            updated.append(rec)
            continue
        url = PROBE_URLS.get(rec.source_id)
        if not url:
            raise ValueError(f"no probe URL configured for {rec.source_id}")
        code = fetcher(url)
        updated.append(rec.after_attempt(stamp, status_code=code))
    if not dry_run:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            "\n".join(
                json.dumps(r.model_dump(mode="json"), ensure_ascii=False)
                for r in updated
            )
            + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
    return updated
