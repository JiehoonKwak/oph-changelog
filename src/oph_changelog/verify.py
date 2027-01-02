"""Fail closed before a public snapshot replaces the last good one."""

import itertools
import re
import subprocess
from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import get_args
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from .catalog import Catalog
from .models import Specialty
from .parsers.hira_html import attachment_version
from .parsers.material_xlsx import check_material_cells
from .signals import fetch_bytes

MAX_WRITES = 50_000


def budget(count: int):
    if count > MAX_WRITES:
        raise ValueError(f"D1 budget exceeded: {count} > {MAX_WRITES}")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


_ATTACHMENTS = {".pdf", ".hwp", ".hwpx", ".xlsx", ".xls", ".zip"}
_BINARY = _ATTACHMENTS | {".db", ".sqlite", ".parquet"}
_RRN = re.compile(
    r"(?<!\d)\d{2}(?:0[1-9]|1[012])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6}(?!\d)"
)
_PRIVATE = re.compile(
    r"eyewiki(?:\.aao\.org|\.org)?|oph-personal|(?:^|[\s/'\"(])synced/|(?:환자명|환자등록번호|의무기록번호)\s*[:：]|(?:kogl[_ -]?4|공공누리\s*제?4유형).{0,30}(?:full[_ -]?text|전문|본문)",
    re.IGNORECASE | re.MULTILINE,
)
_LOCAL_WORKFLOW = re.compile(
    r"\.agents/interview/|~/\.agents/|\bm1pro\b|\bm3max\b|daily-interview|session\s+m[13](?:pro|max):",
    re.IGNORECASE,
)


def scan_file(path: Path, raw: bytes):
    _require(
        not {"synced", "oph-personal"}.intersection(path.parts)
        and not (len(path.parts) >= 2 and path.parts[:2] == (".agents", "interview")),
        f"private path: {path}",
    )
    _require(
        path.suffix.lower() not in _BINARY
        and not raw.startswith(
            (b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"SQLite format 3")
        ),
        f"raw binary: {path}",
    )
    if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".woff2", ".webp", ".ico"}:
        return
    body = raw.decode("utf-8")
    if path.parts[:2] == ("tests", "recall") and path.suffix == ".py":
        body = body.replace("synced/raw-cache", "")
    if path.as_posix() == "docs/personal-overlay.md":
        body = body.replace("`oph-personal`", "")
    # PyPI splits the content digest into 2/2/60 hex digits. A run of 13
    # digits inside that digest can resemble an identifier. Keep scanning the
    # wheel name, other hosts and all other fields, including the rest of the URL.
    identifiers = body
    if path == Path("uv.lock"):
        identifiers = re.sub(
            r'url = "https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/',
            "/",
            body,
        )
    _require(not _RRN.search(identifiers), f"RRN: {path}")
    if path.suffix == ".md":
        _require(
            not re.search(
                r"eyewiki[.](?:aao[.])?org|oph-personal[/\\]|(?:환자명|환자등록번호|의무기록번호)\s*[:：]",
                body,
                re.IGNORECASE,
            ),
            f"private or restricted text: {path}",
        )
    # The repository contract and verifier name the forbidden sources themselves.
    if path.as_posix() not in {
        "AGENTS.md",
        "VISION.md",
        ".gitignore",
        "src/oph_changelog/verify.py",
    }:
        _require(not _PRIVATE.search(body), f"private or restricted text: {path}")
    if path.as_posix() not in {
        ".gitignore",
        "src/oph_changelog/verify.py",
        "tests/invariants/test_contract.py",
    }:
        _require(
            not _LOCAL_WORKFLOW.search(body), f"local workflow reference in public file: {path}"
        )


def scan_tree(root: Path):
    def git(*args):
        return subprocess.check_output(["git", "-C", root, *args])

    def paths(*args):
        return [Path(p) for p in git(*args, "-z").decode().split("\0") if p]

    for path in paths("ls-files", "--cached", "--others", "--exclude-standard"):
        file = root / path
        _require(not file.is_symlink(), f"symlink in public tree: {path}")
        if file.is_file():
            scan_file(path, file.read_bytes())
    # A cleaned working file can still have a leaking version in the index.
    for path in paths("diff", "--cached", "--name-only", "--diff-filter=ACMR"):
        scan_file(path, git("show", ":" + path.as_posix()))


def _ranges(rows):
    groups = defaultdict(list)
    for row in rows:
        if len(row) == 3:
            key, start, end = row
            precision = "day"
        else:
            key, start, end, precision = row
        groups[key].append((start, end, precision))
    for key, ranges in groups.items():
        ranges.sort(key=lambda r: (r[0], r[1] or date.max))
        for (prev_start, prev_end, _), (start, _, precision) in itertools.pairwise(
            ranges
        ):
            if prev_end is None and precision == "month" and prev_start < start:
                continue
            _require((prev_end or date.max) < start, f"overlapping ranges: {key}")


def _material_confirmations(c: Catalog) -> dict[str, str]:
    """A same-day HIRA list can confirm a ministry ceiling for the same product."""
    confirmations = {}
    for rule in c.assertions.values():
        code = rule.qualifiers.get("material_code")
        if not code:
            continue
        notices = {}
        lists = {}
        for key in rule.supporting_evidence_ids:
            item = c.evidence.get(key)
            if not item or not item.structured_payload.listed_ceiling_krw:
                continue
            file = c.artifacts.get(item.artifact_id)
            if not file or file.artifact_role != "material_list":
                continue
            if not any(span.quote_or_value == code for span in item.claim_spans):
                continue
            pair = (file.event_id, file.published_at)
            if file.source_id == "mohw":
                notices[pair] = key
            elif file.source_id == "hira":
                lists[pair] = key
        for pair in notices.keys() & lists.keys():
            confirmations[lists[pair]] = notices[pair]
    return confirmations


def _provenance(c):
    _require(
        {s for e in c.entities.values() for s in e.subspecialties}
        == set(get_args(Specialty)),
        "incomplete ontology",
    )
    for entity in c.entities.values():
        if entity.parent_entity_id:
            parent = c.entities.get(entity.parent_entity_id)
            _require(
                parent is not None
                and not parent.parent_entity_id
                and (entity.entity_type, parent.entity_type)
                in {("drug_product", "drug_ingredient"), ("device", "device")},
                f"invalid product group: {entity.entity_id}",
            )
        if entity.market_status_kr:
            _require(
                entity.market_status_kr.source_id in c.sources,
                "unattributed market status",
            )
    snapshot_day = (
        max(s.last_success_at for s in c.sources.values())
        .astimezone(ZoneInfo("Asia/Seoul"))
        .date()
    )
    for event in c.events.values():
        if event.lifecycle_stage == "effective_current":
            _require(
                event.lifecycle_dates.effective_from <= snapshot_day,
                f"not yet in force at snapshot: {event.event_id}",
            )
        if (
            event.event_type == "mohw_notice"
            or (
                event.notice_number
                and event.event_type != "financial_regulatory_policy"
            )
            or event.event_id.startswith("mohw-notice-")
        ):
            _require(
                event.notice_number
                and event.event_id == f"mohw-notice-{event.notice_number}",
                f"duplicate or miskeyed notice: {event.event_id}",
            )
        if event.supersedes_event_id:
            _require(
                event.supersedes_event_id in c.events
                and event.supersedes_event_id != event.event_id,
                "invalid predecessor",
            )
    seen = set()
    for a in c.artifacts.values():
        _require(
            a.event_id in c.events and a.source_id in c.sources,
            "missing event or freshness",
        )
        _require(a.sha256 not in seen, "duplicate artifact digest")
        seen.add(a.sha256)
        _require(
            a.attachment_version == attachment_version(a.filename_raw),
            "attachment version mismatch",
        )
        _require(
            a.retrieved_at <= c.sources[a.source_id].last_success_at,
            "artifact newer than successful fetch",
        )
        _require(
            a.published_at >= c.events[a.event_id].lifecycle_dates.issued_at,
            "artifact before notice",
        )
    confirmations = _material_confirmations(c)
    for e in c.evidence.values():
        _require(
            e.artifact_id in c.artifacts and set(e.entity_ids) <= c.entities.keys(),
            "missing evidence FK",
        )
        a = c.artifacts[e.artifact_id]
        _require(a.sha256 == e.artifact_sha256, "artifact digest mismatch")
        ceiling = e.structured_payload.listed_ceiling_krw
        if a.artifact_role == "material_list" and ceiling is not None:
            _require(
                any(span.quote_or_value == ceiling for span in e.claim_spans),
                f"{e.evidence_id}: missing material ceiling in source values",
            )
        if not a.redistributable:
            for span in e.claim_spans:
                _require(
                    re.fullmatch(r"[A-Za-z0-9_.%-]{1,48}", str(span.quote_or_value))
                    and len(span.locator) <= 180
                    and len(e.clause_path) <= 180,
                    "restricted full text",
                )
        notice = confirmations.get(e.evidence_id)
        if notice:
            _require(
                e.prior_evidence_id == notice and e.change_kind == "carry_forward",
                f"material confirmation must carry forward {notice}: {e.evidence_id}",
            )
        if e.prior_evidence_id:
            _require(e.prior_evidence_id in c.evidence, "missing prior evidence")
            previous = c.evidence[e.prior_evidence_id]
            _require(
                previous.layer == e.layer
                and previous.entity_ids[0] == e.entity_ids[0]
                and (
                    previous.evidence_id == notice
                    or c.artifacts[previous.artifact_id].published_at < a.published_at
                ),
                "unrelated prior evidence",
            )
            unchanged = previous.structured_payload == e.structured_payload
            _require(
                e.change_kind
                == ("carry_forward" if unchanged else "substantive_change"),
                f"clause diff mismatch: {e.evidence_id}",
            )
        else:
            _require(
                e.change_kind != "carry_forward", "carry-forward without prior clause"
            )


def _assertions(c):
    _ranges(
        (
            (
                a.subject_entity_id,
                a.indication_entity_id,
                a.track,
                tuple(sorted(a.qualifiers.items())),
            ),
            a.valid_from,
            a.valid_to,
            a.valid_from_precision,
        )
        for a in c.assertions.values()
    )
    linked = set()
    for a in c.assertions.values():
        _require(
            a.indication_entity_id is not None
            or a.subject_entity_id.startswith("workflow:"),
            f"indication required for non-workflow assertion: {a.assertion_id}",
        )
        pair = {a.subject_entity_id} | (
            {a.indication_entity_id} if a.indication_entity_id else set()
        )
        _require(
            pair <= c.entities.keys()
            and set(a.checked_artifact_ids) <= c.artifacts.keys(),
            "missing assertion FK",
        )
        support_dates = []
        for id_ in a.supporting_evidence_ids + a.linked_precedent_ids:
            _require(
                id_ in c.evidence and pair <= set(c.evidence[id_].entity_ids),
                "wrong strength or indication",
            )
            e = c.evidence[id_]
            if id_ in a.linked_precedent_ids:
                _require(
                    e.layer == "hira_precedent" and a.track == "hira_coverage",
                    "invalid precedent",
                )
                treatment = e.structured_payload.treatment_date
                if treatment and a.valid_from <= treatment <= (a.valid_to or date.max):
                    linked.add(id_)
                if e.structured_payload.outcome == "denied":
                    _require(
                        not re.search(r"급여\s*가능|무조건\s*인정", a.summary_ko),
                        "unconditional coverage",
                    )
            else:
                _require(
                    e.layer == a.track
                    or (a.track == "hira_coverage" and e.layer == "fee_schedule")
                    or (
                        a.track == "real_world_practice"
                        and e.layer in {
                            "legal",
                            "clinical_evidence",
                            "indemnity_dispute",
                            "medical_dispute",
                            "regulatory_policy",
                            "safety",
                        }
                    ),
                    "incorrect support layer",
                )
                artifact = c.artifacts[e.artifact_id]
                event = c.events[artifact.event_id]
                available = artifact.published_at
                if e.structured_payload.scope in {"device_use_snapshot", "device_model_snapshot"}:
                    # A permit date does not establish when an undated model list or use took effect.
                    available = artifact.retrieved_at.astimezone(ZoneInfo("Asia/Seoul")).date()
                    _require(
                        artifact.source_id == "mfds_devices"
                        and a.track == "mfds_label"
                        and a.observed_at == a.valid_from == available,
                        "undated device details must start at their registry snapshot",
                    )
                support_dates.append(available)
                _require(
                    a.observed_at >= event.lifecycle_dates.issued_at
                    and a.valid_from >= event.lifecycle_dates.effective_from,
                    "assertion predates notice",
                )
                if a.valid_from_precision == "month":
                    _require(
                        event.lifecycle_dates.effective_from_precision == "month"
                        or a.valid_from >= event.lifecycle_dates.effective_from,
                        "month-precision assertion predates event effective_from",
                    )
        if support_dates:
            _require(
                any(d <= a.observed_at for d in support_dates),
                "missing published support at observation",
            )
            _require(
                a.observed_at <= max(support_dates),
                f"assertion observed_at postdates all supporting publications: {a.assertion_id}",
            )
            if a.subject_entity_id.startswith("workflow:"):
                _require(
                    a.observed_at >= max(support_dates),
                    f"workflow assertion observed_at predates latest supporting publication: {a.assertion_id}",
                )
    for e in c.evidence.values():
        if e.layer == "hira_precedent" and e.structured_payload.treatment_date:
            _require(e.evidence_id in linked, "precedent missing treatment-date rule")


def _fees(c):
    _ranges(
        (
            (
                f.code_system,
                f.code,
                f.facility_tier,
                f.copay_rate_pct,
                f.time_modifier,
                f.stay_days,
            ),
            f.effective_from,
            f.effective_to,
        )
        for f in c.fees
    )
    for f in c.fees:
        _require(f.artifact_id in c.artifacts, "fee artifact missing")
        artifact = c.artifacts[f.artifact_id]
        _require(
            f.code_system == "drg"
            and re.fullmatch(r"C05\d{3}", f.code)
            and "drg:" + f.code.lower() in c.entities,
            "outside ophthalmology DRG catalog",
        )
        _require(
            f.observed_at >= artifact.published_at
            and f.effective_from
            >= c.events[artifact.event_id].lifecycle_dates.effective_from,
            "fee predates publication",
        )
        _require(f"#{f.facility_tier}!" in f.sheet_cell_locator, "fee locator mismatch")
        if artifact.artifact_role == "drg_fee_lookup":
            # Calculator responses have a generation date, not the workbook release date.
            query = parse_qs(urlsplit(artifact.source_url).query)
            generated = artifact.retrieved_at.astimezone(ZoneInfo("Asia/Seoul")).date()
            _require(
                f.observed_at == artifact.published_at == generated
                and query.get("drgNo") == [f.code[:5]]
                and query.get("ipatDdcnt") == [str(f.stay_days)]
                and query.get("ngtHolYn") == ["Y" if f.time_modifier == "야간공휴" else "N"]
                and query.get("qlfCrtrCd") == ["4"] and f.copay_rate_pct == 20
                and f.effective_from <= date.fromisoformat(query["adpDt"][0]) <= f.effective_to,
                "DRG lookup does not match its date or conditions",
            )


def recall(c: Catalog):
    """Independent sentinel facts, also enforced without pytest or raw downloads."""

    def expect(condition, case):
        _require(condition, f"recall failure: {case}")

    rules = c.assertions
    evidence = c.evidence

    def flags(id_):
        return rules[id_].gap_flags(evidence, list(rules.values()))

    rvo = evidence["rvo-2026"]
    p = rvo.structured_payload
    expect(
        rvo.change_kind == "substantive_change"
        and p.scope == "rvo"
        and "disease:crvo" in rvo.entity_ids
        and (
            p.per_eye_max,
            p.includes_ranibizumab,
            p.cmt_min_um,
            p.fellow_bcva_max,
            p.fellow_bcva_min,
            p.affected_bcva_max,
            p.persistence_months,
        )
        == (5, True, 300, 0.3, 0.4, 0.5, (2, 3))
        and evidence["namd-2026"].change_kind == "carry_forward",
        "RVO/nAMD",
    )
    expect(
        rules["rvo-2024"].valid_to == date(2026, 10, 31)
        and rules["rvo-2026"].valid_from == date(2026, 11, 1)
        and evidence["rvo-2024"].structured_payload.scope == "brvo",
        "RVO dates",
    )
    expect(
        rules["hira-8"].status == "unverified_gap"
        and "label_without_reimbursement" in flags("hira-8")
        and rules["avastin"].status == "institution_specific",
        "product scope",
    )
    expect(
        {2, 3}
        <= {
            a.attachment_version
            for a in c.artifacts.values()
            if a.event_id == "mohw-notice-2024-235"
        }
        and evidence["ha"].structured_payload.tubes_per_day == 6
        and "cornea_external"
        in c.entities[rules["ha-dry-eye"].subject_entity_id].subspecialties,
        "revisions",
    )
    expect(
        evidence["denial-atrophy"].structured_payload.rationale
        == "severe_macular_atrophy"
        and all(
            "precedent_denial_despite_cutoff" in flags("dme-" + y)
            for y in ["2022", "2024", "2026"]
        ),
        "denial",
    )
    expect(
        all(
            "denial-atrophy" in a.linked_precedent_ids
            for a in rules.values()
            if a.indication_entity_id == "disease:dme"
            and a.subject_entity_id == "drug:aflibercept_2mg"
            and a.track == "hira_coverage"
        ),
        "DME history",
    )
    expect(
        all(
            c.artifacts[key].event_id == "mohw-notice-2026-261"
            for key in ["hira-12423", "hira-12448", "hira-bbs-12448-drg-zip"]
        ),
        "DRG event",
    )
    clinic = next(
        (
            f
            for f in c.fees
            if (
                f.code,
                f.facility_tier,
                f.time_modifier,
                f.copay_rate_pct,
                f.stay_days,
                f.effective_from,
            )
            == ("C05100", "의원", "기본", 20, 1, date(2027, 1, 1))
        ),
        None,
    )
    expect(
        clinic
        and clinic.points_locator
        and clinic.base_points == Decimal("10754.2")
        and clinic.conversion_factor_krw == Decimal("96.5"),
        "baseline formula",
    )
    amounts = {
        (f.code, f.facility_tier): f.total_krw
        for f in c.fees
        if f.stay_days == 1
        and f.time_modifier == "기본"
        and f.copay_rate_pct == 20
        and f.effective_from == date(2027, 1, 1)
    }
    for code, values in [
        ("C05100", [1272400, 1129910, 1055930, 1037190, 1063410]),
        ("C05101", [1435820, 1285460, 1144280, 1131980, 1152390]),
    ]:
        expect(
            [
                amounts.get((code, tier))
                for tier in ["상급종합", "종합병원", "병원", "의원", "요양·정신병원"]
            ]
            == values,
            code,
        )


def validate(c: Catalog):
    _provenance(c)
    _assertions(c)
    _fees(c)
    recall(c)


def recheck_attachments(c: Catalog, artifact_ids: list[str]):
    """Compare selected downloads with pinned digests and material-list cells in memory."""
    failures = []
    for key in dict.fromkeys(artifact_ids):
        a = c.artifacts.get(key)
        if not a:
            failures.append(f"{key}: unknown artifact")
            continue
        extension = Path(a.filename_raw).suffix.lower()
        if extension not in _ATTACHMENTS:
            failures.append(f"{key}: expected a direct attachment")
            continue
        try:
            # A national fee workbook can exceed 80 MiB and take several minutes.
            raw = fetch_bytes(a.source_url, timeout=300.0)
            digest = sha256(raw).hexdigest()
        except (RuntimeError, OSError) as exc:
            failures.append(f"{key}: {exc}")
            continue
        if digest != a.sha256:
            failures.append(
                f"{key}: download digest mismatch (got {digest}, expected {a.sha256})"
            )
        elif a.artifact_role == "material_list" and extension == ".xlsx":
            items = [e for e in c.evidence.values() if e.artifact_id == key]
            try:
                check_material_cells(raw, a, items)
            except ValueError as exc:
                failures.append(f"{key}: {exc}")
    if failures:
        raise ValueError("\n".join(failures))


def check_cache(c: Catalog, root: Path):
    import json

    cache = root / "synced" / "raw-cache"
    if not cache.exists():
        return
    manifest = json.loads((root / "tests/fixtures/provenance.json").read_text())
    for relative, key in manifest.items():
        path = cache / relative
        if path.is_file():
            _require(
                sha256(path.read_bytes()).hexdigest() == c.artifacts[key].sha256,
                f"probe digest mismatch: {key}",
            )


def verify_snapshot(path: Path):
    if path.exists():
        _require(
            path.with_suffix(".sha256").read_text().strip()
            == sha256(path.read_bytes()).hexdigest(),
            "public snapshot modified",
        )
