"""Public board inventories. A result row represents one posting, never a policy event."""

import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from ..catalog import Catalog
from ..parsers.hira_html import parse_attachment, parse_case_index
from ..signals import SOURCE_REGISTRY
from .cache import ministry_number
from .extract import clean, html, notice_numbers, terms
from .store import Entry, canonical

HIRA = "https://www.hira.or.kr"
MOHW = "https://www.mohw.go.kr/board.es?mid=a10409020000&bid=0026"
OPINION = SOURCE_REGISTRY["moleg_prenotice"].url
HEARINGS = "https://www.epeople.go.kr"
TABS = {
    "hira_case_reviews": ("10", "심의사례공개"),
    "hira_guidelines": ("09", "심사지침"),
    "hira_criteria": ("01", "고시"),
    "hira_interpretations": ("02", "행정해석"),
    "hira_review_guides": ("17", "심사사례지침"),
    "hira_cancer": ("19", "항암제공고"),
}
GENERAL = re.compile(
    r"급여|치료재료|상대가치|약제|약가|수가|질병군|심사기준|건강보험|의료기기|신의료기술|"
    r"본인(?:일부)?부담|산정특례|전문병원|장애정도|장애인|장애등급|희귀질환|의약품|"
    r"검진|건강진단|시각장애|보조기기|진료비|의료법|의료분쟁|실손|전문요양기관|의료행위"
)


@dataclass
class Feed:
    source: str
    part: str
    endpoint: str
    size: int
    params: dict = field(default_factory=dict)
    pagination: str = "pageIndex"
    credential: str = ""
    referer: str | None = None

    def url(self, page):
        if not self.pagination:
            return self.endpoint
        params = self.params | {self.pagination: page}
        if self.source == "mfds_devices" and page > 1:
            # With searchYn=true the portal repeats the first ten permits
            # even though the visible result numbers advance.
            params.update(searchYn="", nowPageNum=(page - 1) * self.size)
        return at(self.endpoint, **params)


def day(value: str) -> str:
    if found := re.search(
        r"(?<!\d)((?:19|20)\d\d)\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})(?!\d)",
        value,
    ):
        return date(*map(int, found.groups())).isoformat()
    if found := re.search(r"(?<!\d)(?:19|20)\d{6}(?!\d)", value):
        return date.fromisoformat(found[0]).isoformat()
    raise ValueError("missing_date")


def total(soup, selector):
    node = soup.select_one(selector)
    match = node and re.search(r"([\d,]+)\s*건", clean(node))
    if not match:
        raise ValueError("missing_total")
    return int(match[1].replace(",", ""))


def at(url, **fields):
    return url + ("&" if "?" in url else "?") + urlencode(fields)


def board_feeds(source, today):
    if source == "hira_drg":
        yield Feed(source, "legacy", HIRA + "/cms/inform/01/data.js", 0, pagination="")
        yield Feed(source, "board", SOURCE_REGISTRY["hira_notices"].url, 100, {"pageUnit": 100})
    if source in TABS or source == "hira_drg":
        # The insurance standards 자료실 has its own board and page counter.
        resources = source == "hira_drg"
        tab = "99" if resources else TABS[source][0]
        params = {
            "seqListYn": "N",
            "decIteTpCd": tab,
            "tabGbn": tab,
            "searchYn": "Y",
            "startDt": "1900-01-01",
            "startDate": "1900-01-01",
            "endDt": today,
            "endDate": today,
        }
        size = 100 if resources else 1000
        params.update(
            {"pageUnit": size} if resources else {"searchCondition": "TXT12", "recordCountPerPage": size}
        )
        yield Feed(
            source,
            "resources" if resources else tab,
            SOURCE_REGISTRY["hira_case_reviews"].url,
            size,
            params,
        )
    elif source == "mohw_notices":
        # The historical category filter omits misfiled notices. Traverse the whole board.
        yield Feed(source, "0026", MOHW, 10, {"act": "list"}, "nPage")
    elif source == "mohw_hearings":
        # The ministry embeds its registry. Without searchOptionClickYn the
        # server silently substitutes the last three years for the requested span.
        yield Feed(
            source,
            "행정예고",
            HEARINGS + "/frm/thk/elecPblntcList.npaid",
            50,
            {
                "frmMenuMngNo": "WBF-1003-000015",
                "mngInstCd": "1352000",
                "elphTyCd": "30050002",
                "recordCountPerPage": 50,
                "searchOptionClickYn": "Y",
                "searchDayType": "all",
                "orderType": "regDesc",
                "bltnBgnDt": "2000-01-01",
                "bltnFnshDt": today,
            },
            referer="https://www.mohw.go.kr/menu.es?mid=a10409030000",
        )
    elif source == "mohw_prenotices":
        yield Feed(
            source,
            "보건복지부",
            OPINION,
            20,
            {
                "stYd": "19000101",
                "edYd": today.replace("-", ""),
                "asndOfiNm": "보건복지부",
            },
        )


def landmarks(source):
    # Direct entries survive a broken search index. The historical CMS correction
    # lacks 질병군 in its title, and the ministry's issued-number field has a typo.
    if source == "hira_drg":
        for n in (1352533, 1356640, 1351578, 1351635):
            yield Entry(source, f"{HIRA}/cms/inform/01/{n}_27106.html", str(n))
        for n in (6275, 6547, 6205, 6210):
            yield Entry(
                source,
                f"{HIRA}/bbsDummy.do?brdBltNo={n}&brdScnBltNo=4&pgmid=HIRAA020002000100",
                str(n),
            )
        yield Entry(
            source,
            HIRA + "/cms/participation/05/01/01/__icsFiles/afieldfile/2014/06/10/b.pdf",
            "질병군 설명 자료.pdf",
            kind="explanation",
            meta={"locator": "p.10"},
        )
    if source == "mohw_notices":
        # A Q&A cited in Gold can sit behind a generic listing with no eye terms.
        numbers = {"343072", "346779", "346823"}
        for artifact in Catalog.read().artifacts.values():
            if number := ministry_number(urlsplit(artifact.source_url)):
                numbers.add(number)
        for number in sorted(numbers):
            yield Entry(source, at(MOHW, act="view", list_no=number), number)
    if source == "mfds_drugs":
        # Systemic agents can have an ocular indication outside ATC S01.
        for artifact in Catalog.read().artifacts.values():
            parsed = urlsplit(artifact.source_url)
            if parsed.hostname == "nedrug.mfds.go.kr" and parsed.path == "/pbp/CCBBB01/getItemDetail":
                yield Entry(source, artifact.source_url, parse_qs(parsed.query)["itemSeq"][0])


def board_page(feed, raw):
    source = feed.source
    rows = []
    if feed.part == "legacy":
        js = raw.decode("utf-8-sig")
        for n, title, when in re.findall(
            r'this\.addArticle\("(\d+)",\s*"(.*?)",\s*"(\d{4}\.\d+\.\d+)"\);', js
        ):
            rows.append(Entry(source, f"{HIRA}/cms/inform/01/{n}_27106.html", title, day(when)))
        if not rows or len(rows) != js.count('this.addArticle("'):
            raise ValueError("incomplete_legacy_index")
        return len(rows), rows
    if source in TABS:
        count, releases = parse_case_index(raw.decode(), tab_name=TABS[source][1])
        return count, [
            Entry(
                source, r.url, r.title, "" if r.posted_at == date(1900, 1, 1) else r.posted_at.isoformat()
            )
            for r in releases
        ]
    soup = html(raw)
    if feed.part == "resources":
        tab = soup.select_one("#searchLy li.on span")
        if not tab or clean(tab) != "자료실":
            raise ValueError("wrong_resource_tab")
        # The tab badge excludes some rows that the paginated list returns.
        count = total(soup, "p.total-txt")
        for a in soup.select('td.col-tit a[href^="javascript:bbsView"]'):
            menu, number, _ = re.findall(r"'([A-Za-z0-9]+)'", a["href"])
            url = at(
                HIRA + "/rc/drug/insuadtcrtr/bbsView.do",
                pgmid=menu,
                brdScnBltNo=4,
                brdBltNo=number,
                isPopupYn="Y",
            )
            rows.append(
                Entry(source, url, clean(a), day(clean(a.find_parent("tr").select_one("td.col-date"))))
            )
    elif source == "hira_drg":
        count = total(soup, ".total-txt")
        for a in soup.select("td.col-tit a[href]"):
            tr = a.find_parent("tr")
            q = parse_qs(urlsplit(a["href"]).query)
            url = at(
                HIRA + "/bbsDummy.do",
                brdBltNo=q["brdBltNo"][0],
                brdScnBltNo=4,
                pgmid="HIRAA020002000100",
            )
            dept = tr.select_one("td.col-depart")
            rows.append(
                Entry(
                    source,
                    url,
                    clean(a),
                    day(clean(tr.select_one("td.col-date"))),
                    meta={"department": clean(dept) if dept else ""},
                )
            )
    elif source == "mohw_notices":
        count = total(soup, ".total")
        for a in soup.select('td[data-label="제목"] a[href*="list_no="]'):
            tr = a.find_parent("tr")
            n = parse_qs(urlsplit(a["href"]).query)["list_no"][0]
            preview = soup.select_one("#preView" + n)
            number = tr.select_one('[data-label="발령번호"]')
            rows.append(
                Entry(
                    source,
                    at(MOHW, act="view", list_no=n),
                    clean(a).removeprefix("새글 "),
                    day(clean(tr.select_one('[data-label="등록일"]'))),
                    meta={
                        "issued_number": clean(number) if number else "",
                        "preview_matches": terms(clean(preview)) if preview else [],
                        "regulatory_preview": bool(preview and GENERAL.search(clean(preview))),
                    },
                )
            )
    elif source == "mohw_hearings":
        for key in ("mngInstCd", "bltnBgnDt", "bltnFnshDt", "elphTyCd"):
            tag = soup.select_one(f'#detailFrm input[name="{key}"]')
            if not tag or tag.get("value") != feed.params[key]:
                raise ValueError("hearing_filter_ignored")
        count = total(soup, "span.total")
        for a in soup.select('tbody tr a.title[onclick*="fn_elecPblntcDetailView"]'):
            seq = re.search(r"\('([A-Za-z0-9-]+)'\)", a["onclick"])[1]
            start, end = clean(a.find_parent("tr").select("td")[-1]).split("~")
            url = at(HEARINGS + "/nep/thk/elecPbl/elecPblntcDetail.npaid", ideaRegNo=seq)
            rows.append(
                Entry(
                    source,
                    url,
                    clean(a),
                    day(start),
                    meta={"stage": "administrative_prenotice", "comment_until": day(end)},
                )
            )
    else:
        count = total(soup, ".numBuild")
        for a in soup.select('td.subject a[href*="/admpp/"]'):
            tr = a.find_parent("tr")
            q = urlsplit(a["href"])
            # The ministry filter also includes its subordinate agencies.
            if parse_qs(q.query).get("asndOfiNm") != ["보건복지부"]:
                raise ValueError("ministry_filter_ignored")
            issuer = clean(tr.select_one('[data-th*="기관"] p'))
            keep = {
                k: v[0] for k, v in parse_qs(q.query).items() if k in ("announceType", "mappingAdmRulSeq")
            }
            period = tr.select('[data-th*="접수기간"] p')
            rows.append(
                Entry(
                    source,
                    at(urljoin(OPINION, q.path), **keep),
                    clean(a).removeprefix("진행 "),
                    day(clean(period[0])),
                    meta={
                        "stage": "administrative_prenotice",
                        "issuer": issuer,
                        "comment_until": day(clean(period[-1])) if len(period) > 1 else "",
                    },
                )
            )
    return count, rows


def priority(entry):
    if entry.source == "hira_drg":
        return bool(
            re.search(
                r"질병군|포괄수가|\bDRG|일자별\s*수가|백내장|2016-202호",
                entry.title + " " + entry.meta.get("department", ""),
                re.IGNORECASE,
            )
        )
    if entry.source == "mohw_notices":
        return bool(
            terms(entry.title)
            or GENERAL.search(entry.title)
            or entry.meta.get("preview_matches")
            or entry.meta.get("regulatory_preview")
        )
    return True


def posting(entry, raw):
    """Keep issued metadata apart from numbers merely cited in the body."""
    soup = html(raw)
    files = []
    if entry.source.startswith("hira_"):
        main = soup.select_one(".viewCont, table.tbl_view")
        if not main or not main.select_one(".view"):
            raise ValueError("missing_hira_detail")
        entry.title = clean(main.select_one(".title, .sbj"))
        entry.published = day(
            clean(main.select_one(".writer, thead tr:nth-of-type(2)")).split("게시일")[-1]
        )
        for a in main.select(".fileBox .btn_file"):
            attachment = parse_attachment(a)
            files.append((attachment.filename, attachment.url))
        for a in main.select(".file_ulist a[onclick^=goDown]"):
            name, path = re.findall(r"'([^']+)'", a["onclick"])
            path = path.strip()
            files.append((name.strip() + "." + path.rsplit(".", 1)[-1], urljoin(HIRA, path)))
        body = clean(main.select_one(".view"))
        # Review decisions and guidelines often reproduce the commencement
        # dates of several older provisions. None is the decision's own date.
        entry.effective = ""
        if entry.source == "hira_drg":
            if "일자별" in entry.title and (
                m := re.search(r"(20\d\d\.\s*\d+\.\s*\d+)\.?\s*(?:기준|적용)", entry.title)
            ):
                entry.effective = day(m[1])
            else:
                dates = re.findall(r"시행(?:일)?\s*[:：]?\s*(20\d\d[.년-]\s*\d+\s*[.월-]\s*\d+)", body)
                if len(set(dates)) == 1:
                    entry.effective = day(dates[0])
    elif entry.source == "mohw_notices":
        main = soup.select_one(".board_view")
        if not main:
            raise ValueError("missing_ministry_detail")
        entry.title = clean(main.select_one(".title"))
        entry.published = day(clean(main.select_one(".info .date")))
        for node in main.select(".info li"):
            if "발령번호" in clean(node):
                entry.meta["issued_number"] = clean(node.select_one("span"))
        files = [
            (a.get("title") or clean(a), urljoin(MOHW, a["href"]))
            for a in main.select('a[href*="boardDownload.es"]')
        ]
        body = clean(main.select_one(".contents"))
    elif entry.source == "mohw_hearings":
        seq = parse_qs(urlsplit(entry.url).query)["ideaRegNo"][0]
        if not soup.select_one(f'input[name="ideaRegNo"][value="{seq}"]'):
            raise ValueError("wrong_hearing")
        fields = {clean(t): clean(t.find_next_sibling("dd")) for t in soup.select("#modal_EleDetail dt")}
        if fields.get("구분") != "행정예고" or day(fields["예고일자"]) != entry.published:
            raise ValueError("wrong_hearing_date_or_stage")
        entry.meta["announcement"] = fields.get("공고번호", "")
        body = clean(soup.select_one(".board_view .b_content"))
        for a in soup.select('.board_view .file_dw a[onclick*="fn_fileDownload"]'):
            file_id, group = re.findall(r"'(\d+)'", a["onclick"])
            files.append(
                (
                    clean(a),
                    at(
                        HEARINGS + "/paid/syscmmn/fileDwld.npaid", atchFileGrpId=group, atchFileId=file_id
                    ),
                )
            )
    elif entry.source == "mohw_prenotices":
        main = soup.select_one("#ptcpAdmPpVo")
        if not main:
            raise ValueError("missing_proposal_detail")
        for a in soup.select("[onclick^=fnDownload]"):
            seq, ref = re.findall(r"'([^']+)'", a["onclick"])
            files.append((clean(a), f"https://opinion.lawmaking.go.kr/file/download/{seq}/{ref}"))
        body = clean(main)
    else:
        from .mfds import drug_or_device, order_stages

        body, files = drug_or_device(entry, soup)
        yield from order_stages(entry, soup)
    entry.meta["references"] = notice_numbers(body)
    entry.meta["matches"] = terms(body)
    entry.meta["correction"] = bool(re.search(r"정정|수정고시", body + entry.title))
    for name, url in dict.fromkeys(files):
        canonical(url)
        kind = "label_history" if urlsplit(url).path.endswith("/getItemChangeHistList") else "attachment"
        meta = {"viewer_url": entry.url} if entry.source == "mohw_hearings" else {}
        yield Entry(entry.source, url, name, entry.published, entry.effective, kind, entry.id, meta)
