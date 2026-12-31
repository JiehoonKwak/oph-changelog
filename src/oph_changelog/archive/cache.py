"""Match only attributed local originals and authoritative public catalog URLs."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .extract import FORMATS
from .store import Entry, canonical, digest, encode


def ministry_number(parsed):
    if parsed.hostname == "www.mohw.go.kr" and parsed.path in ("/boardDownload.es", "/board.es"):
        params = parse_qs(parsed.query)
        if params.get("bid") == ["0026"] and "list_no" in params:
            return params["list_no"][0]


def source_for(url, record, path):
    parsed = urlsplit(url)
    if ministry_number(parsed):
        source = "mohw_notices"
    elif parsed.hostname == "www.hira.or.kr" and (
        record.get("license_class") == "kogl_4_link_only"
        or record.get("artifact_role") == "case_decision"
        or (not record and ("InsuAdtCrtrPopup" in url or parsed.path == "/download.do"))
    ):
        source = "hira_case_reviews"
    elif parsed.hostname == "www.hira.or.kr" and (
        record.get("source_id") == "hira_drg"
        or parsed.path.startswith("/cms/inform/01/")
        or parsed.path.startswith("/rb/drg/")
        or ("일자별수가" in path.stem.replace(" ", "") and path.suffix.lower() == ".zip")
    ):
        source = "hira_drg"
    elif (
        (
            parsed.hostname == "www.hira.or.kr"
            and parsed.path.startswith("/ebooksc/")
            and record.get("artifact_role") in ("operational_fee_table", "guideline_summary")
        )
        or parsed.hostname == "www.hira.or.kr"
        and parsed.path
        in (
            "/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do",
            "/bbs/bbsCDownLoad.do",
            "/download.do",
            "/bbsDummy.do",
            "/rc/drug/insuadtcrtr/bbsView.do",
        )
    ):
        source = "hira_criteria"
    elif parsed.hostname == "nedrug.mfds.go.kr":
        source = (
            "mfds_changes"
            if "CCBAQ03" in url or "CCBAR01" in url
            else "mfds_safety_api"
            if "CCBAC01" in url
            else "mfds_drugs"
        )
    elif parsed.hostname == "emedi.mfds.go.kr":
        source = "mfds_device_safety" if parsed.path.startswith("/safeLet/") else "mfds_devices"
    elif parsed.hostname == "www.mfds.go.kr" and parsed.path.startswith("/brd/"):
        source = "mfds_device_safety" if "/m_550/" in url else "mfds_device_changes"
    elif parsed.hostname == "opinion.lawmaking.go.kr":
        source = "mohw_prenotices"
    elif parsed.hostname == "www.law.go.kr" and parsed.path in ("/LSW/flDownload.do", "/flDownload.do"):
        source = "law_admrul_api"
    elif parsed.hostname == "www.law.go.kr" and parsed.path == "/DRF/lawService.do":
        source = "law_admrul_api" if parse_qs(parsed.query).get("target") == ["admrul"] else "law_history"
    else:
        return None
    return source


def cache_files(root, selected, known=None):
    if not root:
        return
    if not root.is_dir():
        raise ValueError("cache directory not found")
    catalog = {
        a["sha256"]: a
        for a in map(json.loads, Path("data/events/artifacts.jsonl").read_text().splitlines())
    }
    for path in sorted(root.rglob("*")):
        if (
            path.is_symlink()
            or not path.is_file()
            or (path.suffix and path.suffix.lower().lstrip(".") not in FORMATS)
        ):
            continue
        sha = digest(path.read_bytes())
        record = catalog.get(sha)
        sidecar = path.with_name(path.name + ".url")
        if record:
            url = record["source_url"]
        elif path.suffix.lower() not in ("", ".json") and sidecar.is_file() and not sidecar.is_symlink():
            url = sidecar.read_text().strip()
        else:
            continue
        source = source_for(url, record or {}, path)
        try:
            address = canonical(url)
        except ValueError:
            continue
        # HIRA shares its popup and download routes across all standards
        # tabs. Resolve unlabelled sidecars before applying the source filter.
        # An explicit catalog rights classification always takes precedence.
        if not record and source == "hira_case_reviews" and known and address in known:
            source = known[address]["source"]
        if source not in selected:
            continue
        meta = record or {}
        name = meta.get("filename_raw") or path.name
        yield (
            Entry(
                source,
                url,
                name,
                meta.get("published_at") or "",
                kind="cached",
                meta={"key": "cache:" + address + "#" + sha},
            ),
            path,
            sha,
            meta.get("retrieved_at"),
        )


def cached_originals(store, selected):
    # An offline import may predate discovery of the parent posting.
    rows = store.db.execute(
        """SELECT url,sha256,checked_at,EXISTS (
          SELECT 1 FROM versions v WHERE v.id=i.id AND v.sha256=i.sha256
            AND v.retrieved_at=i.checked_at AND v.origin='local_import'
        ) FROM inventory i
        WHERE kind IN ('cached','attachment') AND status='ok'
        AND source IN (SELECT value FROM json_each(?)) ORDER BY checked_at,id""",
        (encode(selected),),
    )
    for url, sha, at_time, imported in rows:
        if store.path(sha).is_file():
            yield canonical(url), (store.path(sha), sha, at_time, "local_import" if imported else "cache")
