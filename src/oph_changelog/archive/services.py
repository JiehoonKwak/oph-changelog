"""Enumerate HIRA master partitions and both types of Korean law history."""

import re
from functools import cache
from string import ascii_uppercase, digits
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from ..catalog import Catalog, read_hira_fee_codes
from ..profiles import ADMIN_RULE_SPECS, STATUTE_SPECS
from ..signals import _HIRA_QUERIES, SOURCE_REGISTRY
from .boards import Feed, at, day, total
from .extract import clean, html, terms
from .store import Entry, canonical

LAW_SEARCH = SOURCE_REGISTRY["law_admrul_api"].url
LAW_SERVICE = LAW_SEARCH.replace("lawSearch.do", "lawService.do")
# Name searches expand to regulations and historical versions, including
# superseded names. This defines a reproducible search perimeter, not a census
# of all statutes that might ever be invoked in an ophthalmology dispute.
_BASE_STATUTES = (
    "국민건강보험법",
    "국민건강보험 요양급여",
    "의료급여법",
    "의료법",
    "의료기기법",
    "약사법",
    "장애인복지법",
    "신의료기술평가",
    "안과",
    "의료기사 등에 관한 법률",
    "인체조직",
    "장기등 이식",
    "실손의료보험",
    "의료분쟁",
    "응급의료에 관한 법률",
)
STATUTES = tuple(dict.fromkeys((*_BASE_STATUTES, *(spec.name_ko for spec in STATUTE_SPECS))))
_BASE_RULES = (
    "요양급여",
    "안과",
    "치료재료",
    "건강보험 행위",
    "약제 급여",
    "산정특례",
    "선별급여",
    "의료기기 허가",
    "의료기기 품목",
    "의료기기 부작용",
    "의약품의 품목허가",
    "의약품등 안전성",
    "비급여 진료비용",
    "장애인보조기기",
    "신의료기술",
    "질병군",
    "장애정도판정",
)
RULES = tuple(dict.fromkeys((*_BASE_RULES, *(spec.query for spec in ADMIN_RULE_SPECS))))
CODE_TAG = {
    "hira_drug_price_api": "mdsCd",
    "hira_fee_api": "mdfeeCd",
    "hira_material_api": "mcatCd",
}
# Orbital plates, surgical tools and eye dressings share classes with non-ocular products.
# Keep those complete responses, but require an ocular item or category match.
MIXED_MATERIALS = (
    "037029",
    "037092",
    "037093",
    "037094",
    "200007",
    "250211",
    "900117",
    "900176",
    "900195",
    "900232",
)


def master_queries(source):
    if source == "hira_material_api":
        # Material codes are exact-only. Enumerate the I0 and I1 subdivisions
        # plus selective, unlisted and cross-class items, including mixed groups.
        yield from dict.fromkeys(
            [
                *_HIRA_QUERIES[source],
                *(("mdivCd", f"090{x:03d}") for x in range(1, 45)),
                *(
                    ("mdivCd", x)
                    for x in (
                        "037032",
                        "037096",
                        "037098",
                        "250093",
                        "570001",
                        "579001",
                        "900040",
                        "900046",
                        "900208",
                        "900223",
                        *MIXED_MATERIALS,
                    )
                ),
            ]
        )
    else:
        # These endpoints silently return zero for an unconstrained request.
        # Scan complete code prefixes (including modifiers and withdrawn items).
        first = "6" if source == "hira_drug_price_api" else "SEFBD"
        for prefix in dict.fromkeys(first + digits + ascii_uppercase):
            yield CODE_TAG[source], prefix


def service_feeds(source):
    if source == "law_history":
        for term in STATUTES:
            yield Feed(
                source,
                term,
                LAW_SEARCH,
                100,
                {"target": "lsHistory", "type": "HTML", "query": term, "display": 100},
                "page",
                "MOLEG_OC",
            )
    elif source == "law_admrul_api":
        for term in RULES:
            for nw in (2, 1):
                yield Feed(
                    source,
                    f"{term}:{nw}",
                    LAW_SEARCH,
                    100,
                    {
                        "target": "admrul",
                        "type": "XML",
                        "query": term,
                        "display": 100,
                        "nw": nw,
                        "sort": "ddes",
                    },
                    "page",
                    "MOLEG_OC",
                )
    else:
        for field, term in master_queries(source):
            yield Feed(
                source,
                field + ":" + term,
                SOURCE_REGISTRY[source].url,
                999,
                {"numOfRows": 999, field: term},
                "pageNo",
                "DATA_GO_KR_KEY",
            )


@cache
def catalog_codes(source):
    if source == "hira_fee_api":
        return read_hira_fee_codes()
    catalog = Catalog.read()
    field = "hira_product_code" if source == "hira_drug_price_api" else "hira_material_code"
    codes = {v for e in catalog.entities.values() if (v := e.external_ids.get(field))}
    if source == "hira_drug_price_api":
        codes.update(v for e in catalog.evidence.values() if (v := e.structured_payload.claim_code))
    return codes


@cache
def known_acts():
    return {x[:5] for x in catalog_codes("hira_fee_api")}


def ophthalmic_act(code):
    # Include the examination and surgery blocks with their billing modifiers.
    # Some entries (e.g. refraction and dark adaptation tests) don't
    # name the eye, and can be absent from the curated ledger.
    base = code[:5]
    return base in known_acts() or "E6660" <= base <= "E6899" or "S4880" <= base <= "S5542"


def master_row(feed, node):
    source = feed.source
    field, term = feed.part.split(":", 1)
    fields = {x.tag: (x.text or "").strip() for x in node}
    code = fields[CODE_TAG[source]]
    if not code:
        raise ValueError("missing_code")
    returned = fields[field]
    if not (
        returned.startswith(term)
        if field in ("mdfeeCd", "mdsCd")
        else term in returned
        if field == "itmNm"
        else returned == term
    ):
        raise ValueError("unexpected_code_partition")
    title = fields.get("korNm") or fields.get("itmNm") or code
    start = fields.get("adtStaDd")
    stamp = day(start) if start else ""
    relevant = bool(
        code in catalog_codes(source)
        or terms(title)
        or fields.get("meftDivNo", "").lstrip("0") == "131"
        or (source == "hira_fee_api" and ophthalmic_act(code))
        or (
            source == "hira_material_api"
            and (fields.get("mdivCd") not in MIXED_MATERIALS or terms(fields.get("mdivCdNm", "")))
        )
    )
    # The effective date, not the fetch date, separates code revisions.
    return Entry(
        source,
        at(feed.endpoint, **{CODE_TAG[source]: code}),
        title,
        effective=stamp,
        kind="row",
        meta={
            "key": code + "@" + stamp,
            "code": code,
            "fields": fields,
            "ophthalmic": relevant,
        },
    )


def service_page(feed, raw):
    source = feed.source
    rows = []
    if source == "law_history":
        # lsHistory returns HTML even if XML was requested. Its links echo OC.
        soup = html(raw)
        count = total(soup, ".num")
        for link in soup.select('tbody tr a[href*="MST="]'):
            cells = [clean(x) for x in link.find_parent("tr").select("td")]
            query = parse_qs(urlsplit(link["href"]).query)
            seq = query["MST"][0]
            effective = day(cells[7])
            if not seq.isdigit() or day(query["efYd"][0]) != effective:
                raise ValueError("invalid_law_identifier")
            # One promulgation can enter into force in multiple stages.
            # target=law silently ignores efYd and can return the first stage twice.
            url = at(LAW_SERVICE, target="eflaw", type="XML", MST=seq, efYd=query["efYd"][0])
            rows.append(
                Entry(
                    source,
                    url,
                    link.get_text().strip(),
                    day(cells[6]),
                    effective,
                    "law",
                    meta={"serial": seq, "number": cells[5], "lifecycle": cells[8]},
                )
            )
        return count, rows
    root = ET.fromstring(raw)
    code = root.findtext(".//resultCode")
    if code != "00":
        raise ValueError("api_" + (code if code and code.isdecimal() else "invalid_response"))
    if source == "law_admrul_api":
        count = int(root.findtext("totalCnt"))
        for el in root.findall("admrul"):
            seq = el.findtext("행정규칙일련번호") or ""
            if not seq.isdigit():
                raise ValueError("invalid_law_identifier")
            effective = el.findtext("시행일자")
            rows.append(
                Entry(
                    source,
                    at(LAW_SERVICE, target="admrul", type="XML", ID=seq),
                    el.findtext("행정규칙명"),
                    day(el.findtext("발령일자")),
                    day(effective) if effective and effective != "00000000" else "",
                    "law",
                    meta={
                        "serial": seq,
                        "issuer": el.findtext("소관부처명"),
                        "number": el.findtext("발령번호"),
                        "lifecycle": el.findtext("현행연혁구분"),
                    },
                )
            )
        return count, rows
    return int(root.findtext(".//totalCount")), [master_row(feed, x) for x in root.findall(".//item")]


def law_document(item, raw):
    root = ET.fromstring(raw)
    if item.source == "law_history":
        # A joint ministerial decree lists comma-separated numbers. XML
        # separates the issuing ministry from its co-issuers.
        expected = [int(n) for n in re.findall(r"\d+", item.meta["number"])]
        issued = root.findall("기본정보/공포번호") + root.findall(
            "기본정보/공동부령정보/공동부령/공포번호"
        )
        if (
            root.tag != "법령"
            or not expected
            or [int(n.text) for n in issued if n.text] != expected
            or root.findtext("기본정보/법령명_한글", "").split() != item.title.split()
            or day(root.findtext("기본정보/공포일자")) != item.published
            or day(root.findtext("기본정보/시행일자")) != item.effective
        ):
            raise ValueError("wrong_law_version")
    elif root.findtext("행정규칙기본정보/행정규칙일련번호") != item.meta["serial"]:
        raise ValueError("wrong_rule_version")
    yield from law_annexes(item, root)
    for section in root.iter("첨부파일"):
        for name, link in zip(
            section.findall("첨부파일명"), section.findall("첨부파일링크"), strict=True
        ):
            # The XML uses unencrypted legacy links. Only accept the law
            # service's file endpoint and retrieve from its HTTPS host.
            parsed = urlsplit(link.text.strip())
            if parsed.hostname not in ("law.go.kr", "www.law.go.kr") or parsed.path != "/flDownload.do":
                raise ValueError("unexpected_legal_attachment")
            url = canonical(parsed._replace(scheme="https", netloc="www.law.go.kr").geturl())
            yield Entry(
                item.source,
                url,
                name.text.strip(),
                item.published,
                item.effective,
                "attachment",
                item.id,
            )


def law_annexes(item, root):
    """A schedule is part of a particular legal version, separate from 첨부파일."""
    for section in root.iter("별표단위"):
        label = section.findtext("별표구분") or "별표"
        number = section.findtext("별표번호") or ""
        branch = section.findtext("별표가지번호") or ""
        heading = section.findtext("별표제목문자열") or section.findtext("별표제목") or ""
        name = f"{label} {number}" + (f"-{branch}" if branch.strip("0") else "")
        title = f"{name} {heading.strip()}".strip()
        date = section.findtext("별표시행일자")
        text = " ".join(t for node in section.findall("별표내용") for t in node.itertext()).strip()
        # Older rules can link to the entire schedule while returning no text.
        # Keep both original and PDF links. Only skip a separate rendition
        # of a statute form when its embedded text is present and unrelated.
        listed = item.source == "law_history" and bool(text) and not terms(title + " " + text)
        for tag in ("별표서식파일링크", "별표서식PDF파일링크"):
            link = (section.findtext(tag) or "").strip()
            if not link:
                continue
            if not re.fullmatch(r"/LSW/flDownload\.do\?flSeq=\d+", link):
                raise ValueError("unexpected_legal_attachment")
            yield Entry(
                item.source,
                "https://www.law.go.kr" + link,
                title + (" (PDF)" if tag == "별표서식PDF파일링크" else ""),
                item.published,
                day(date) if date and date != "00000000" else item.effective,
                "attachment",
                item.id,
                {"annex": tag, "listed_only": listed},
            )
