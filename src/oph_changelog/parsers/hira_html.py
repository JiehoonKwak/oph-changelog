"""Extract public notice metadata and case-level facts without copying page bodies."""

import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup, Tag


@dataclass(frozen=True)
class Attachment:
    filename: str
    url: str

    @property
    def version(self) -> int:
        return attachment_version(self.filename)


@dataclass(frozen=True)
class Notice:
    event_id: str
    posted_at: date
    issued_at: date | None
    effective_from: date | None
    attachments: tuple[Attachment, ...]


def attachment_version(filename: str) -> int:
    """A revision suffix belongs to one attachment, independent of the post title."""
    revision = re.search(r"(재*)(?:수정|정정)(?![가-힣])\s*(\d*)", filename)
    return 1 + int(revision[2] or (1 + len(revision[1]))) if revision else 1


def _required(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"Expected field missing: {pattern}")
    return match[1]


def _page(html: str | bytes) -> tuple[Tag, date, str]:
    page = BeautifulSoup(html, "html.parser").select_one(".viewCont")
    if not page or not (view := page.select_one(".view")):
        raise ValueError("Missing HIRA detail view")
    writer = " ".join(li.get_text(strip=True) for li in page.select(".writer li"))
    posted = date.fromisoformat(_required(r"(\d{4}-\d{2}-\d{2})", writer))
    # Hancom exports split individual words and dates across styled spans.
    return page, posted, re.sub(r"\s+", "", view.get_text())


_HIRA = "https://www.hira.or.kr"
_BBS_PARAMS = ("apndNo", "apndBrdBltNo", "apndBrdTyNo", "apndBltNo")


@dataclass(frozen=True)
class CaseRelease:
    posted_at: date
    title: str
    url: str


def parse_case_index(html: str, *, tab_name="심의사례공개") -> tuple[int, list[CaseRelease]]:
    """Read one insurance standards tab, before filtering by specialty."""
    soup = BeautifulSoup(html, "html.parser")
    tab = soup.select_one("#searchLy li.on")
    total = soup.select_one("p.total-txt")
    if not tab or tab_name != tab.get_text(strip=True).split("(")[0] or not total:
        raise ValueError("Missing HIRA case index")
    count = int(_required(r"([0-9,]+)건", total.get_text(strip=True)).replace(",", ""))
    releases = []
    for link in soup.select("td.col-tit a[onclick^=viewInsuAdtCrtr]"):
        day, sno, registration, _ = re.findall(r"'(\d+)'", link["onclick"])
        posted = link.find_parent("tr").select_one("td.col-date")
        title = " ".join(link.get_text(" ", strip=True).split())
        if not title or not posted or posted.get_text(strip=True).replace("-", "") != day:
            raise ValueError("Invalid HIRA case title or publication date")
        query = urlencode({"mtgHmeDd": day, "mtgMtrRegSno": registration, "sno": sno})
        url = f"{_HIRA}/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do?{query}"
        releases.append(CaseRelease(date.fromisoformat(day), title, url))
    return count, releases


def parse_attachment(link: Tag) -> Attachment:
    action = link["onclick"]
    if action.startswith("downLoadBbs("):
        params = dict(zip(_BBS_PARAMS, re.findall(r"'(\d+)'", action), strict=True))
        item = link.find_parent("li")
        filename = link.previous_sibling.strip().replace("+", " ")
        if ext := item.select_one(".obj-sr-only"):
            filename += "." + ext.get_text(strip=True)
        return Attachment(filename, f"{_HIRA}/bbs/bbsCDownLoad.do?{urlencode(params)}")
    # Some legacy filenames contain literal quotes around a drug or procedure.
    if match := re.match(r"Header\.goDown1\(\s*'([^']+)'\s*,\s*'(.+)'\s*\)", action):
        src, filename = match.groups()
        query = urlencode({"src": src, "fnm": filename})
        return Attachment(filename, f"{_HIRA}/download.do?{query}")
    raise ValueError("Unrecognized HIRA attachment link")


_NOTICE = r"고시제(\d{4}-\d+)호"
_DATE = r"(\d{4})[년.](\d{1,2})[월.](\d{1,2})[일.]?"


def _date(pattern: str, body: str) -> date | None:
    if match := re.search(pattern, body):
        return date(*map(int, match.groups()))
    return None


def parse_notice(html: str | bytes) -> Notice:
    """One event per signed notice. Follow-up files have their own posting date."""
    page, posted, body = _page(html)
    heading = "".join(t.get_text(strip=True) for t in page.select(".title, .writer"))
    candidates = set(re.findall(_NOTICE, re.sub(r"\s+", "", heading)))
    # Operational postings cite the parent notice in the legal basis section.
    # Never search the whole page: it may cite prior notices or adjacent posts.
    if not candidates and "관련근거" in body:
        basis = body.split("관련근거", 1)[1].split("□", 1)[0]
        candidates = set(re.findall(_NOTICE, basis))
    if len(candidates) != 1:
        raise ValueError("Expected one unambiguous HIRA notice number")
    number = candidates.pop()
    issued = _date(_DATE + "보건복지부장관", body)
    effective = (
        _date("이고시는" + _DATE + "부터시행", body)
        or _date("시행일[:：]?" + _DATE, body)
        or _date(rf"고시제{number}호\(" + _DATE + r"\)", body)
    )
    files = tuple(parse_attachment(a) for a in page.select(".fileBox .btn_file"))
    return Notice(f"mohw-notice-{number}", posted, issued, effective, files)


@dataclass(frozen=True)
class DmeDecision:
    number: int
    claim_code: str
    diagnoses: tuple[str, ...]
    treated_at: date
    crt_um: int
    outcome: str
    reason: str
    hba1c_pct: float | None


@dataclass(frozen=True)
class DmeReview:
    posted_at: date
    decided_at: date
    cited_event_id: str
    cited_effective_from: date
    threshold_um: int
    decisions: tuple[DmeDecision, ...]


def _dme_decision(number: int, claim: str, decision: str) -> DmeDecision:
    """Limit causal interpretation to the committee's conclusion for this case."""
    treated = _date(r"투여\(" + _DATE, re.sub(r"[’'](\d{2})\.", r"20\1.", decision))
    conclusion = decision.partition("논의결과")[2]
    if not treated or "요양급여를인정하지아니함" not in conclusion:
        raise ValueError("Unrecognized DME treatment date or decision")
    hba1c = None
    if "황반부위축이심하여" in conclusion:
        reason = "severe_macular_atrophy"
    elif "HbA1c" in conclusion and "치료효과가제한적" in conclusion:
        reason = "high_hba1c"
        hba1c = float(_required(r"HbA1c\)([\d.]+)%", conclusion))
    else:
        raise ValueError("Unrecognized DME denial reason")
    return DmeDecision(
        number,
        _required(r"(\d{9})439", claim),
        tuple(re.findall(r"[주부]\)([A-Z]\d{3,4})", claim)),
        treated,
        int(_required(r"중심망막두께가?(\d+)(?:㎛|μm)", decision)),
        "denied",
        reason,
        hba1c,
    )


def parse_dme_case(html: str | bytes) -> DmeReview:
    """The 2024 DME review cites one notice. Its date does not cover both treatments."""
    page, posted, body = _page(html)
    if "당뇨병성황반부종" not in re.sub(
        r"\s+", "", page.select_one(".title").get_text()
    ):
        raise ValueError("Expected a DME review")
    claims, review = body.split("■심의내용및결과")
    analysis, decisions = review.split("-다음-")
    decisions, references = decisions.split("■참고")
    cited = _required(_NOTICE, references)
    effective = _date(rf"고시제{cited}호," + _DATE + "시행", references)
    decided = _date(_DATE + "중앙심사조정위원회", references)
    if not effective or not decided:
        raise ValueError("Missing DME review dates")
    sections = re.split(r"○사례(\d+)\(", claims)
    codes = dict(zip(sections[1::2], sections[2::2], strict=True))
    results = re.split(r"-사례(\d+)\(", decisions)
    if set(codes) != {"1", "2"} or results[1::2] != ["1", "2"]:
        raise ValueError("Expected two DME claims and decisions")
    return DmeReview(
        posted,
        decided,
        f"mohw-notice-{cited}",
        effective,
        int(_required(r"CRT\)(\d+)(?:㎛|μm)이상", analysis)),
        tuple(
            _dme_decision(int(key), codes[key], result)
            for key, result in zip(results[1::2], results[2::2], strict=True)
        ),
    )


@dataclass(frozen=True)
class MfdsReview:
    event_id: str
    products: dict[str, str]
    filenames: tuple[str, ...]


def parse_mfds_review(html: str | bytes) -> MfdsReview:
    """MFDS lists product IDs and reports. Approval dates require the report."""
    page = BeautifulSoup(html, "html.parser")
    seq = _required(
        r"jdgmnResultInfoSeq=(\d+)",
        str(page.select_one('a[onclick*="jdgmnResultInfoSeq="]')),
    )
    items = {
        parse_qs(urlsplit(a["href"]).query)["itemSeq"][0]: a.get_text(strip=True)
        for a in page.select('#itemTableTr a[href*="itemSeq="]')
    }
    files = tuple(
        s.get_text(strip=True) for s in page.select('#fileTableTr [id^="fileNameTd"]')
    )
    if not items or not files:
        raise ValueError("Missing MFDS products or reports")
    return MfdsReview(f"mfds-review-{seq}", items, files)
