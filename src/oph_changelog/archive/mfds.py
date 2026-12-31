"""Official MFDS public permit, change-order and safety inventories."""

import json
import re
from collections import defaultdict
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from .boards import Feed, at, day, total
from .extract import DEVICE_TERMS, clean, html
from .store import Entry, canonical

DRUG = "https://nedrug.mfds.go.kr"
DEVICE = "https://emedi.mfds.go.kr"
DEVICE_ITEM = DEVICE + "/search/data/item"
MFDS = "https://www.mfds.go.kr/brd/"
# Systemic drugs with ocular indications are filed outside S01 and 01310.
# Search the approved indications field, excluding warnings and adverse events.
INDICATIONS = (
    "포도막염",
    "황반",
    "망막",
    "시신경",
    "안와",
    "안병증",
    "안검",
    "안구",
    "안과",
    "녹내장",
    "백내장",
    "각막",
    "결막",
    "공막염",
    "홍채염",
    "안내염",
    "유리체",
    "안압",
    "다래끼",
    "사시",
    "근시",
    "시력",
    "눈물",
    "눈꺼풀",
    "안질환",
)
# Device classes are distinct from indications. For strabismus use
# 의료용입체경 (A28050.01). A class search for 사시 matches 검사시약 and 검사시스템.
DEVICE_CLASSES = (
    "인공수정체",
    "녹내장",
    "안과",
    "망막",
    "유리체",
    "각막",
    "안구",
    "안내렌즈",
    "콘택트렌즈",
    "누관",
    "누점",
    "누도",
    "눈물",
    "황반",
    "굴절",
    "검안",
    "시력",
    "시야",
    "안압",
    "안저",
    "안검",
    "안와",
    "홍채",
    "동공",
    "결막",
    "공막",
    "약시",
    "시신경",
    "수정체",
    "시각장애",
    "세극등",
    "안광학",
    "안경렌즈",
    "광간섭",
    "안축장",
    "색각",
    "의안",
    *(name for name in DEVICE_TERMS if name != "시야계"),  # covered by 시야
)


def device_fields():
    # The public form requires the empty fields as well. Omitting them gives
    # an HTTP 500 even with a valid class and a nonempty result set.
    fields = dict.fromkeys(
        [
            "toggleBtnState",
            "tabGubun",
            "tcsbizRsmptSeCdNm",
            "indtyCdNm",
            "itemStateNm",
            "mnftrNtnCdNm",
            "tmpQrBarcode",
            "query2",
            "udidiCode",
            "itemNoFullname",
            "entpName",
            "mdentpPrmno",
            "mnfacrNm",
            "typeName",
            "brandName",
            "itemName",
            "query",
            "rcprslryCdInptvl",
            "mdClsfNo",
            "rcprslryTrgtYn",
            "traceManageTargetYn",
            "xprtppYn",
            "hmnbdTspnttyMdYn",
            "searchAfKey",
            "sort",
            "sortOrder",
            "ean13",
            "itemState",
            "tcsbizRsmptSeCd",
        ],
        "",
    )
    return fields | {
        "tabGubun": 1,
        "chkList": 1,
        "chkGroup": "GROUP_BY_FIELD_01",
        "grade": 0,
        "indtyCd": "1|2|21|22",
        "searchYn": "true",
        "searchOn": "Y",
        "nowPageNum": 1,
    }


def mfds_feeds(source):
    if source == "mfds_drugs":
        for field, term in (
            ("sClassNo", "01310"),
            ("atcCodeName", "S01"),
            ("itemName", "점안"),
            ("itemName", "안연고"),
            ("itemName", "아일리아"),
            ("itemName", "바비스모"),
            ("itemName", "럭스터나"),
            *(("eeDocData", indication) for indication in INDICATIONS),
        ):
            params = {"searchDivision": "detail", field: term}
            if field == "eeDocData":
                # Without the operator the portal echoes the query but returns
                # the entire registry, including unrelated products.
                params.update(searchConEe="AND", searchYn="true")
            yield Feed(
                source,
                field + ":" + term,
                DRUG + "/searchDrug",
                15,
                params,
                "page",
            )
    elif source == "mfds_devices":
        for term in DEVICE_CLASSES:
            yield Feed(
                source,
                term,
                DEVICE + "/search/data/list",
                10,
                device_fields() | {"itemName": term},
                "pageNum",
            )
    elif source == "mfds_changes":
        for label, path in [
            ("orders", "/CCBAR01F012/getList"),
            ("legacy", "/pbp/CCBAQ03"),
        ]:
            yield Feed(source, label, DRUG + path, 50, {"limit": 50}, "page")
    elif source == "mfds_safety_api":
        # The public board carries the same safeLetterNo and the original files.
        yield Feed(source, "letters", DRUG + "/pbp/CCBAC01", 50, {"limit": 50}, "page")
    elif source == "mfds_device_changes":
        for board in ("m_76", "m_74"):
            for term in (
                "의료기기",
                "변경명령",
                "변경지시",
                "렌즈",
                "인공수정체",
                "안과",
                "녹내장",
                "망막",
                "각막",
            ):
                yield Feed(
                    source,
                    board if term == "의료기기" else board + ":" + term,
                    MFDS + board + "/list.do",
                    10,
                    {"srchWord": term, "srchTp": 0},
                    "page",
                )
    elif source == "mfds_device_safety":
        yield Feed(source, "m_550", MFDS + "m_550/list.do", 10, {}, "page")
        for label, path in (
            ("letters", "/safeLet/safetyLttr/list/MNU20261"),
            ("notices", "/safeLet/list/MNU20259"),
        ):
            yield Feed(source, label, DEVICE + path, 10, {"searchYn": "true"}, "pageNum")


def mfds_page(feed, raw):
    s = html(raw)
    source = feed.source
    entries = []
    if feed.endpoint.startswith(MFDS):
        count = total(s, ".bbs_data_info")
        for a in s.select('.bbs_list01 a.title[href*="view.do"]'):
            if not clean(a.find_parent("li").select_one(".num")).isdigit():
                continue  # pinned posts are outside the numbered result set
            seq = parse_qs(urlsplit(a["href"]).query)["seq"][0]
            url = at(urljoin(feed.endpoint, "view.do"), seq=seq)
            entries.append(
                Entry(
                    source,
                    url,
                    clean(a),
                    day(clean(a.find_parent("li").select_one(".right_column"))),
                )
            )
        return count, entries
    if source == "mfds_devices":
        count = total(s, "p.page")
        for tr in s.select('tr[id^="itemTr_"]'):
            cols = [" ".join(x.get_text(strip=True).split()) for x in tr.select("td")]
            link = tr.select_one("[data-meddevseq]")
            seq = link["data-meddevseq"]
            if seq != cols[11] or not seq:
                raise ValueError("permit_id_mismatch")
            url = at(DEVICE + "/search/data/MNU20237", itemNoFullname=cols[3])
            entries.append(
                Entry(
                    source,
                    url,
                    " ".join(filter(None, (cols[2], cols[8], cols[9]))),
                    effective=day(cols[10]),
                    kind="permit",
                    meta={
                        "key": seq,
                        "ophthalmic": True,
                        "permit": cols[3],
                        "state": cols[5],
                        "ended": cols[6],
                        "class": cols[7],
                        "edi": cols[17],
                        "english": cols[26],
                        "request_url": DEVICE_ITEM,
                        "request_body": {
                            "chkGroup1": "GROUP_BY_FIELD_01",
                            "meddevItemSeq": seq,
                            "typeName": quote(link.get("data-typename", ""), safe="~()*!.'-_"),
                            "isUdiCodeSearch": "N",
                            "udidiCode": "",
                            "udiIsFirst": "",
                            "searchUdiCode": "",
                            "seq": link.get("data-seq"),
                            "seqGroup": link.get("data-seqgroup"),
                        },
                    },
                )
            )
        return count, entries
    if source == "mfds_device_safety":
        count = total(s, "p.page")
        for a in s.select('tbody tr a[href*="/view/"]'):
            url = canonical(urljoin(DEVICE, a["href"]))
            entries.append(
                Entry(
                    source,
                    url,
                    clean(a),
                    day(clean(a.find_parent("tr").select("td")[3])),
                )
            )
        return count, entries
    if source == "mfds_drugs":
        if "eeDocData" in feed.params:
            field = s.select_one("input[name=eeDocData]")
            if (
                not field
                or field.get("value") != feed.params["eeDocData"]
                or not s.select_one("input[name=searchYn][value=true]")
            ):
                raise ValueError("indication_filter_ignored")
        count = total(s, ".sch_info")
        for a in s.select('tbody tr a[href*="getItemDetail?itemSeq="]'):
            fields = {
                clean(tag): clean(tag.find_next_sibling("span"))
                for tag in a.find_parent("tr").select("td .s-th")
                if tag.find_next_sibling("span")
            }
            seq = parse_qs(urlsplit(a["href"]).query)["itemSeq"][0]
            if seq != fields["품목기준코드"]:
                raise ValueError("permit_id_mismatch")
            entries.append(
                Entry(
                    source,
                    urljoin(DRUG, a["href"]),
                    clean(a),
                    effective=day(fields["허가일"]),
                    meta={
                        "permit": seq,
                        "state": fields["취소/취하구분"],
                        "ended": fields.get("취소/취하일자", ""),
                        "ingredient": fields.get("주성분", ""),
                        "atc": fields.get("ATC코드", ""),
                    },
                )
            )
        return count, entries
    count = total(s, ".board_count")
    for a in s.select('tbody tr a[href*="/getItem?"]'):
        cells = [clean(x) for x in a.find_parent("tr").select("td")]
        url = urlsplit(a["href"])
        params = {
            k: v[0]
            for k, v in parse_qs(url.query).items()
            if k not in ("limit", "page", "searchYn", "sort", "sortOrder")
        }
        if not set(params) & {"infoNo", "bbscttNo", "orderNo", "safeLetterNo"}:
            raise ValueError("missing_post_id")
        item = Entry(source, at(urljoin(DRUG, url.path), **params), clean(a), day(cells[-1]))
        if feed.part == "orders":
            item.meta = {
                "stage": cells[5],
                "state": cells[3],
                "reflection_date": cells[4],
                "stage_registered": cells[6],
            }
        entries.append(item)
    return count, entries


def permit_claims(db):
    """Exact codes displayed on archived permit pages, never an entitlement."""
    result = defaultdict(set)
    for permit, body in db.execute(
        """SELECT json_extract(i.meta,'$.permit'),d.body
           FROM documents d JOIN inventory i USING(sha256)
           WHERE documents MATCH '보험약가' AND d.locator='html'
             AND i.source='mfds_drugs' AND i.kind='post' AND i.status='ok'"""
    ):
        # A pack can have its own code. Stop at the end of the price list,
        # before other nine-digit identifiers in the administrative history.
        for receipt in re.findall(r"\b보험약가\s+((?:[A-Z0-9]{9}\s*\([^)]*\)\s*,?\s*)+)", body):
            for code in re.findall(r"([A-Z0-9]{9})\s*\(", receipt):
                result[code].add(permit)
    return {code: sorted(ids) for code, ids in sorted(result.items())}


def device_detail(item, raw):
    """The public product modal returns JSON and exposes PDF renditions separately."""
    data = json.loads(raw)
    record = data.get("mebItemInfo") or {}
    if (
        str(record.get("meddevItemSeq")) != item.meta["key"]
        or re.sub(r"\s+", "", record.get("meddevItemNo") or "") != re.sub(r"\s+", "", item.meta["permit"])
        or day(record.get("permitDate") or "") != item.effective
    ):
        raise ValueError("permit_id_mismatch")
    item.meta["state_detail"] = data.get("mebItemStatus", "")
    item.meta["model_count"] = data.get("modelCnt")
    for doc in data.get("mebEdmsFileList") or []:
        if doc.get("OPEN_YN") != "Y":
            continue
        name = doc["FILE_NAME"]
        path = "/".join(
            quote(str(doc[k]), safe="") for k in ("FILE_BASIS_NO", "FILE_MNG_NO", "FILE_SNO", "FILE_NAME")
        )
        url = DEVICE_ITEM + "/t/" + path
        viewer = DEVICE + "/frontend/common/pdfjs/web/viewer.html?file=" + urlsplit(url).path
        yield Entry(
            item.source,
            url,
            name,
            kind="attachment",
            parent=item.id,
            meta={"rendition": "viewer", "category": doc["ATCH_FILE_CODE"], "viewer_url": viewer},
        )


def drug_or_device(item, soup):
    item.meta.pop("missing_attachment_id", None)
    files = []
    if item.source == "mfds_device_safety" and not item.url.startswith(MFDS):
        view = soup.select_one(".board_view")
        if view:
            files = [(clean(a), urljoin(DEVICE, a["href"])) for a in view.select('a[href*="/fileDown/"]')]
    elif item.url.startswith(MFDS):
        view = soup.select_one(".bbs_view01")
        if view:
            files = [
                (
                    clean(a.find_parent("li").select_one("strong")),
                    urljoin(item.url, a["href"]),
                )
                for a in view.select("a.bbs_icon_filedown[href]")
            ]
    else:
        if item.kind == "order_stage":
            view = soup.select_one("#view_info")
        else:
            view = soup.select_one("#content" if item.source == "mfds_drugs" else "#view")
        if item.source == "mfds_drugs" and (not view or not view.select_one("table.s-dr_table")):
            raise ValueError("missing_permit")
        if item.source == "mfds_drugs":
            fields = {
                clean(th): clean(td)
                for th in view.select("table.s-dr_table th")
                if (td := th.find_next_sibling("td"))
            }
            permit = parse_qs(urlsplit(item.url).query)["itemSeq"][0]
            if fields.get("품목기준코드") != permit:
                raise ValueError("permit_id_mismatch")
            item.effective = day(fields["허가일"])
            item.title = fields["제품명"]
            item.meta["permit"] = permit
            for button in view.select('[onclick*="getDocChangeDateList"]'):
                seq, doc, changes = re.findall(r"'([\w]+)'", button["onclick"])
                if seq != permit:
                    raise ValueError("permit_id_mismatch")
                if int(changes) > 0:
                    files.append(
                        (
                            f"{item.title} {doc} 변경이력.html",
                            at(
                                DRUG + "/pbp/CCBBB01/getItemChangeHistList",
                                itemSeq=seq,
                                docType=doc,
                                page=1,
                            ),
                        )
                    )
        if view:
            for button in view.select('[onclick^="downEdmsFile("]'):
                # Some published permits have a download button with an empty identifier.
                match = re.search(r"'([\w-]+)'", button["onclick"])
                if not match:
                    item.meta["missing_attachment_id"] = True
                    continue
                code = match[1]
                files.append(
                    (
                        button.get("title") or clean(button.find_parent("tr") or button),
                        DRUG + "/cmn/edms/down/" + code,
                    )
                )
    if not view or not clean(view):
        raise ValueError("missing_mfds_detail")
    return clean(view), files


def order_stages(item, soup):
    """Only published tabs. A disabled button can still advertise a stage."""
    if "/CCBAR01F012/getList/getItem" not in item.url:
        return
    params = parse_qs(urlsplit(item.url).query)
    other = soup.select('#view button[name="infoClass"]')
    if not other:
        return
    script = next((s.get_text() for s in soup.select("script") if "var basicInfo" in s.get_text()), "")
    match = re.search(r"var basicInfo\s*=\s*(\{.*?\});", script)
    if not match:
        raise ValueError("missing_order_stages")
    state = json.loads(match[1])
    for button in other:
        code = button["value"]
        if state.get(f"tab{code}Flag") == "Y" and params["infoClassCode"] != [code]:
            url = at(
                DRUG + "/CCBAR01F012/getList/getInfo", infoClassCode=code, infoNo=params["infoNo"][0]
            )
            yield Entry(
                item.source,
                url,
                item.title + " " + clean(button),
                kind="order_stage",
                parent=item.id,
                meta={"stage": clean(button)},
            )
