"""Synthetic publisher responses. No live services, keys or original attachments."""

import json
import sys
from collections import Counter
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from oph_changelog import cli, signals
from oph_changelog.archive import collect
from oph_changelog.archive.boards import HIRA, MOHW, Feed, at, posting
from oph_changelog.archive.extract import chunks
from oph_changelog.archive.mfds import mfds_feeds, mfds_page
from oph_changelog.archive.services import law_document, service_feeds, service_page
from oph_changelog.archive.store import Entry, digest, open_archive, private_root
from oph_changelog.catalog import Catalog


@pytest.fixture
def invoke(monkeypatch, tmp_path, capsys):
    async def no_wait(_):
        return None

    monkeypatch.setattr(collect.asyncio, "sleep", no_wait)
    monkeypatch.setattr(collect.time, "sleep", lambda _: None)
    monkeypatch.setattr(collect, "landmarks", lambda _: ())

    def command(name, *args, rc=0):
        monkeypatch.setattr(sys, "argv", ["oph", name, "--archive-dir", str(tmp_path / "local"), *args])
        result = cli.main()
        output = capsys.readouterr()
        assert result == rc, output.err
        if "--manifest" in args:
            return [json.loads(line) for line in output.out.splitlines()]
        return json.loads(output.out) if output.out else output.err

    return command


def workbook(*values):
    book = Workbook()
    sheet = book.active
    sheet.title = "의원"
    sheet.append(values)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def bundle(rows, filename="수가.xlsx"):
    # Legacy archives store CP949 bytes without setting the UTF-8 flag.
    name = filename.encode("cp949")
    placeholder = b"X" * len(name)
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr(placeholder.decode(), workbook(*rows))
    return out.getvalue().replace(placeholder, name)


def pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(180, 180)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    body = DecodedStreamObject()
    body.set_data(b"BT /F1 12 Tf 10 80 Td (C05100 explanation) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(body)
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


def detail(title, stamp, body, link=""):
    return f"""<div class="viewCont"><p class="title">{title}</p>
      <ul class="writer"><li>제2026-279호</li><li>게시일 {stamp}</li></ul>
      <div class="view">{body}</div>{link}</div>""".encode()


def test_drg_aliases_crosswalk_and_new_bytes_resurface(invoke, monkeypatch, tmp_path):
    # January and October are snapshots. Their existence makes no new public event.
    annual = "(질병군) 일자별 수가표"
    postings = [
        (1352533, 6275, annual + "(2017.1.1. 기준)", "2016-12-29", "20170101"),
        (1356640, 6547, annual + "(2017.10.1.기준)", "2017-09-29", "20171001"),
        (1351578, 6205, annual + "(2016.11.1. 기준)", "2016-10-27", "20161101"),
        (1351635, 0, "고시 제2016-202호 정정", "2016-10-31", "correction"),
    ]
    legacy, modern = [], []
    media = """<ul class="file_ulist">
      <li><a onclick="goDown('동영상 합성 영상','/files/review.etc')">영상</a></li>
      <li><a onclick="goDown('drg','/files/drg.CAB')">설치 파일</a></li>
      <li><a onclick="goDown('drg2','/files/drg2.cab')">분할 설치 파일</a></li></ul>"""
    data = {}
    urls = {}
    for cms, bbs, title, posted, key in postings:
        legacy.append(f'this.addArticle("{cms}", "{title}", "{posted.replace("-", ".")}");')
        if bbs:
            modern.append(f"""<tr><td class="col-tit"><a href="?brdBltNo={bbs}">{title}</a></td>
              <td class="col-date">{posted}</td></tr>""")
        data[key] = bundle(("C05100", "총액", 100, "baseline") if bbs else ("C05100", "인공수정체 명칭"))
        for number in filter(bool, (cms, bbs)):
            urls[number] = detail(
                title,
                posted,
                "시행일 2016.11.1. 인공수정체 9종 정정"
                if not bbs
                else "소아부담 일부"
                if key == "20171001"
                else "",
                f"""<ul class="file_ulist"><li><a onclick="goDown('일자별수가({key})','/files/{key}-{number}.zip ')">파일</a></li></ul>"""
                + (media if not bbs else ""),
            )

    def fake_fetch(url, **_):
        calls.append(url)
        path = urlsplit(url).path
        if path.endswith("data.js"):
            return "".join(legacy).encode()
        if path.endswith("note.pdf"):
            return pdf()
        if path.endswith(".html"):
            return urls[int(Path(path).stem.split("_")[0])]
        if path.endswith("InsuAdtCrtrList.do"):
            assert parse_qs(urlsplit(url).query)["tabGbn"] == ["99"]
            return f"""<ul id="searchLy"><li class="on"><span>자료실</span>(0건)</li></ul>
              <p class="total-txt">전체 : <span>1</span>건</p><table><tr>
              <td class="col-tit"><a href="javascript:bbsView('HIRAA030069000410','555','1');">
              {postings[0][2]}</a></td><td class="col-date">2016-12-29</td></tr></table>""".encode()
        if path.endswith("bbsView.do"):
            assert parse_qs(urlsplit(url).query)["brdBltNo"] == ["555"]
            return urls[6275].replace(b"20170101-6275", b"20170101-555")
        if path.endswith("bbsDummy.do") and "brdBltNo" in url:
            return urls[int(parse_qs(urlsplit(url).query)["brdBltNo"][0])]
        if path.endswith(".zip"):
            return data[Path(path).stem.split("-")[0]]
        return ('<p class="total-txt">3건</p><table>' + "".join(modern) + "</table>").encode()

    calls = []
    monkeypatch.setattr(signals, "fetch_bytes", fake_fetch)
    monkeypatch.setattr(
        collect, "landmarks", lambda s: [Entry(s, HIRA + "/note.pdf", "2014.pdf", kind="explanation")]
    )
    gold = [
        Path("data/events/events.jsonl"),
        Path("data/events/artifacts.jsonl"),
        Path("data/fees/drg.csv"),
    ]
    before = [digest(path.read_bytes()) for path in gold]
    args = ("--source", "drg")
    receipt = invoke("archive", *args)
    assert receipt["outcome"] == "updated" and receipt["versions_added"] == 17
    assert receipt["sources"]["hira_drg"]["inventory"]["non_document"] == 3
    calls.clear()
    assert invoke("archive", *args)["outcome"] == "no_change"
    assert not calls
    report = invoke("audit-gaps", *args)
    assert report == invoke("audit-gaps", *args)
    years = {x["year"]: x for x in report["drg"]["years"]}
    assert years[2014]["archive_status"] == "unverified"
    assert len(years[2016]["zip_files"]) == 1
    assert [r["basis"] for r in years[2017]["zip_files"]] == ["2017-01-01", "2017-10-01"]
    assert [len(r["urls"]) for r in years[2017]["zip_files"]] == [3, 2]
    assert not any(r["gold_fee_artifacts"] for r in years[2017]["zip_files"])
    posts = [x for x in report["candidates"] if x["kind"] == "post"]
    assert len([x for x in posts if x["effective"] == "2016-11-01"]) == 2
    january = next(x for x in posts if "brdBltNo=6275&" in x["url"])
    assert len(january["aliases"]) == 2
    assert any("1352533_" in a["url"] for a in january["aliases"])
    assert any("brdBltNo=555" in a["url"] for a in january["aliases"])
    assert january["published"] == "2016-12-29" and not january["gold_event"]
    assert not any(p["gold_event"] for p in posts)
    hit = invoke("audit-gaps", *args, "--search", "explanation")["search_hits"][0]
    assert hit["locators"] == ["p.1"]
    key = january["id"]
    assert "reason" in invoke("audit-gaps", *args, "--drop", key, rc=1)

    def drop():
        return invoke("audit-gaps", *args, "--drop", key, "--reason", "reviewed snapshot")

    assert key not in {x["id"] for x in drop()["candidates"]}
    assert key not in {x["id"] for x in invoke("audit-gaps", *args)["candidates"]}
    assert key in {x["id"] for x in invoke("audit-gaps", *args, "--restore", key)["candidates"]}
    drop()
    original = digest(data["20170101"])
    data["20170101"] = bundle(("C05100", "총액", 101, "revised"))
    invoke("archive", *args, "--refresh")
    revised = invoke("audit-gaps", *args)
    assert key in {x["id"] for x in revised["candidates"]}
    editions = next(x["zip_files"] for x in revised["drg"]["years"] if x["year"] == 2017)
    january = {x["sha256"]: x for x in editions if x["basis"] == "2017-01-01"}
    assert set(january) == {original, digest(data["20170101"])}
    assert {s["status"] for s in january[original]["observations"]} == {"previous"}
    assert {s["status"] for s in january[digest(data["20170101"])]["observations"]} == {"ok"}
    old = invoke("audit-gaps", *args, "--search", "baseline")["search_hits"]
    assert any(x["status"] == "previous" and x["locators"] == ["수가.xlsx#의원!1:1"] for x in old)
    assert before == [digest(path.read_bytes()) for path in gold]
    with open_archive(tmp_path / "local") as store:
        assert (
            store.db.execute("SELECT count(*) FROM documents WHERE documents MATCH 'revised'").fetchone()[
                0
            ]
            == 1
        )


def test_mirror_search_and_gold_match_use_the_bytes_of_the_cited_address(invoke, tmp_path, monkeypatch):
    primary = HIRA + "/bbsDummy.do?brdBltNo=111"
    mirror = HIRA + "/cms/inform/01/222_27106.html"
    archived = {}
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        for url, text in [(primary, "요약"), (mirror, "미러본문")]:
            item = Entry("hira_drg", url, "일자별 수가표", "2016-12-29")
            store.register(item)
            sha = store.index(f"<html><body>{text}</body></html>".encode(), "html")
            store.version(item, sha, "network")
            archived[url] = sha
            file = Entry("hira_drg", HIRA + "/sample.pdf", "자료.pdf", kind="attachment", parent=item.id)
            store.register(file)
            store.version(file, store.index(b"shared", "txt"), "network")

    catalog = Catalog.read()
    artifact = next(a for a in catalog.artifacts.values() if a.source_id == "hira_drg")
    catalog.artifacts = {
        "mirror": artifact.model_copy(
            update={"artifact_id": "mirror", "source_url": mirror, "sha256": archived[mirror]}
        )
    }
    monkeypatch.setattr(Catalog, "read", lambda: catalog)
    args = ("--source", "drg")
    result = invoke("audit-gaps", *args)
    assert not result["gold"]["missing"]
    assert not any(r["kind"] == "post" for r in result["candidates"])
    assert sum(y.get("gold_artifacts", 0) for y in result["by_year"]) == 1
    (hit,) = invoke("audit-gaps", *args, "--search", "미러본문")["search_hits"]
    assert hit["url"] == primary and hit["gold_artifact"] == "mirror"
    assert hit["locators"] == hit["aliases"][0]["locators"] == ["html"]
    # A real hash on the wrong URL is still a mismatch.
    catalog.artifacts["mirror"] = artifact.model_copy(
        update={"artifact_id": "mirror", "source_url": mirror, "sha256": archived[primary]}
    )
    mismatch = invoke("audit-gaps", *args)
    assert mismatch["gold"]["missing"][0]["observations"][0]["sha256"] == archived[mirror]
    assert "url_digest_changed" in next(r for r in mismatch["candidates"] if r["url"] == primary)["flags"]


def ministry_list(*ids, total=None):
    rows = "".join(
        f"""<tr><td data-label="제목"><a href="?list_no={n}">치료재료 급여</a></td>
                  <td data-label="등록일">2018.11.29</td></tr>"""
        for n in ids
    )
    return (
        f'<div class="total">{len(ids) if total is None else total}건</div><table>{rows}</table>'.encode()
    )


def ministry_post(number, title, body):
    return f"""<div class="board_view"><p class="title">{title}</p><ul class="info">
    <li class="date">2018.11.29</li><li>발령번호<span>{number}호</span></li></ul>
    <div class="contents">{body}</div></div>""".encode()


def test_drg_zip_with_all_codes_can_lack_a_tier_in_one_schedule(invoke, tmp_path):
    # In one 2023 night schedule the general hospital tab starts at G09701.
    cache = tmp_path / "cache"
    cache.mkdir()
    path = cache / "일자별수가(2023.01.01).zip"
    path.with_name(path.name + ".url").write_text("https://www.hira.or.kr/cms/inform/01/demo.zip")
    with ZipFile(path, "w") as bundle_file:
        for name in ("day", "night"):
            book = Workbook()
            book.active.title = "의원"
            book.active.append(["C05100", "전체", 100])
            hospital = book.create_sheet("종합병원")
            hospital.append(["C05100" if name == "day" else "G09701", "전체", 150])
            out = BytesIO()
            book.save(out)
            bundle_file.writestr(name + ".xlsx", out.getvalue())
    invoke("archive", "--source", "drg", "--offline", "--cache-dir", str(cache))
    years = invoke("audit-gaps", "--source", "drg")["drg"]["years"]
    (edition,) = next(row["zip_files"] for row in years if row["year"] == 2023)
    assert edition["codes"] == ["C05100"]
    assert edition["sheets_with_rows"] == 3
    assert edition["codes_not_observed_by_sheet"] == {"night.xlsx#종합병원": ["C05100"]}


def test_drg_direct_workbook_month_only_and_broken_day_heading(invoke, tmp_path):
    # Early schedules were separate workbooks, and a later schedule has an
    # unreadable day label in F1 despite a full row of amounts.
    book = Workbook()
    sheet = book.active
    sheet.title = "병원"
    sheet.append(["DRG_NO", "구분", *(f"{n}일" for n in range(1, 31))])
    sheet["F1"] = "`"
    sheet.append(["C05100", "총액", *range(101, 131)])
    data = BytesIO()
    book.save(data)
    entry = Entry("hira_drg", HIRA + "/bbsDummy.do?brdBltNo=22", "DRG 일자별 수가표 (2011년7월 적용)")
    page = detail(
        entry.title,
        "2011-06-03",
        "",
        """<ul class="file_ulist"><li><a onclick="goDown('붙임','/files/example.xlsx')">파일</a></li></ul>""",
    )
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        store.register(entry)
        (child,) = collect.read_document(store, entry, page, "network")
        collect.read_document(store, child, data.getvalue(), "network")
    report = invoke("audit-gaps", "--source", "drg")
    year = next(y for y in report["drg"]["years"] if y["year"] == 2011)
    assert not year["zip_files"]
    (schedule,) = year["standalone_files"]
    assert schedule["basis"] == "2011-07" and schedule["codes"] == ["C05100"]
    assert schedule["day_header_gaps"] == {"병원!F1": 4}
    assert not next(x for x in report["candidates"] if x["kind"] == "post")["effective"]


def test_numeric_drg_tables_need_their_own_code_labels_and_stay_days(invoke, tmp_path):
    # Older spreadsheets store some leading zeroes as formatting only. An
    # insurer row need not be preceded by a total, or share the modern day range.
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        for n, title in enumerate(("DRG수가표(1999.09월부터 적용)", "DRG 수가표(2010년1월적용)")):
            entry = Entry("hira_drg", HIRA + f"/bbsDummy.do?brdBltNo={n}", title)
            page = detail(
                title,
                "2012-01-01",
                "",
                f"""<ul class="file_ulist"><li><a onclick="goDown('붙임','/files/{n}.xlsx')">표</a></li></ul>""",
            )
            store.register(entry)
            (child,) = collect.read_document(store, entry, page, "network")
            book = Workbook()
            sheet = book.active
            sheet.title = "의원"
            sheet.append(["DRG_NO", "구분", *(f"{d}일" for d in range(1, 101))])
            sheet.append([39100, "보험자", *range(101, 201)])
            if n:
                sheet["CN1"] = "80일"
                names = book.create_sheet("명칭")
                names.append(["DRG번호", "질병군"])
                names.append(["039100", "수정체 합성"])
            data = BytesIO()
            book.save(data)
            collect.read_document(store, child, data.getvalue(), "network")
    years = {y["year"]: y for y in invoke("audit-gaps", "--source", "drg")["drg"]["years"]}
    (unlabelled,) = years[1999]["numeric_files"]
    assert unlabelled["basis"] == "1999-09" and not unlabelled["lens_labels"]
    assert years[2001]["archive_status"] == "unverified"
    (legacy,) = years[2010]["numeric_files"]
    assert legacy["lens_labels"] == {"39100": {"code": "039100", "cell": "명칭!A2"}}
    assert legacy["day_header_gaps"] == {"의원!CN1": 90}
    assert not years[2010]["standalone_files"] and not years[2010]["gold"]


def test_legacy_drg_text_is_searchable_without_accepting_html_errors(invoke, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    table = cache / "기준수가.txt"
    table.write_bytes("기준수가표\r\n합성 수정체 자료".encode("cp949"))
    (cache / "기준수가.txt.url").write_text(HIRA + "/cms/inform/01/test.txt")
    assert invoke("archive", "--offline", "--cache-dir", str(cache))["versions_added"] == 1
    (hit,) = invoke("audit-gaps", "--search", "기준수가표")["search_hits"]
    assert hit["locators"] == ["txt"]
    with pytest.raises(ValueError, match="unexpected_attachment_body"):
        collect.file_type(b"<html>error</html>", "table.txt")


def test_number_is_evidence_not_an_event_key(invoke, monkeypatch):
    source = "mohw_notices"

    def page(n):
        return at(MOHW, act="view", list_no=n)

    def annex(n):
        return f"https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no={n}&seq=2"

    def file(n, title):
        return f'<a href="{annex(n)}" title="{title}">파일</a>'

    responses = {
        next(collect.feeds(source, "")).url(1): ministry_list(343072, 346779, 346823),
        page(343072): ministry_post(
            "20017-222", "합성 시험 고시", "제2017-222호" + file(343072, "(2017-222호) 시험.xlsx")
        ),
        page(346779): ministry_post("2018-248", "치료재료 개정", file(346779, "(2018-248) 별지.xlsx")),
        page(346823): ministry_post(
            "2018-256", "치료재료 정정", "제2018-249호" + file(346823, "정정 별지.xlsx")
        ),
        annex(343072): workbook("인공수정체"),
        annex(346779): workbook("PanOptix Toric", "BI020EB"),
        annex(346823): workbook("PanOptix Toric", "BI0200EB"),
    }
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: responses[url])
    invoke("archive", "--source", source)
    rows = invoke("audit-gaps", "--source", source)["candidates"]
    malformed = next(x for x in rows if x["issued_number"] == "20017-222호")
    assert malformed["flags"] == ["malformed_issued_number", "number_mismatch"]
    correction = next(x for x in rows if x["issued_number"] == "2018-256호")
    assert "correction_requires_annex_check" in correction["flags"]
    assert "2018-249" in correction["references"] and correction["gold_event"] is None

    def find(term):
        return invoke("audit-gaps", "--source", source, "--search", term)["search_hits"]

    assert {x["url"] for x in find("PanOptix Toric") if x["locators"]} == {annex(346779), annex(346823)}
    assert find("BI0200EB")[0]["parent"] == correction["id"]
    assert find("BI0200EB")[0]["cells"] == ["의원!B1"]
    assert len(find("2018-11-29")) == 6
    assert any(x["url"] == page(346779) for x in find("치료재료 개정"))


def test_changed_listing_rechecks_same_annex_url_and_preserves_history(invoke, monkeypatch, tmp_path):
    source = "mohw_notices"
    feed = next(collect.feeds(source, ""))
    post = at(MOHW, act="view", list_no=123)
    link = "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=123&seq=1"
    responses = {
        feed.url(1): ministry_list(123),
        post: ministry_post("2018-1", "치료재료", f'<a href="{link}" title="치료재료.xlsx">파일</a>'),
        link: workbook("인공수정체", "originalcode"),
    }
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: responses[url])
    args = ("--source", source)
    invoke("archive", *args)
    with open_archive(tmp_path / "local", write=True) as store:
        with store.db:
            store.db.execute("UPDATE scans SET checked_at='2019-01-01T00:00:00+00:00'")
        # Readers share a snapshot without taking the writer lock.
        before = invoke("audit-gaps", *args, "--manifest")
    responses[feed.url(1)] = responses[feed.url(1)].replace("급여".encode(), "급여 정정".encode())
    responses[link] = workbook("인공수정체", "replacementcode")
    assert invoke("archive", *args)["versions_added"] == 1
    assert [
        h["status"] for h in invoke("audit-gaps", *args, "--search", "originalcode")["search_hits"]
    ] == ["previous"]
    after = invoke("audit-gaps", *args, "--manifest")
    assert len([r for r in after if r["record"] == "page"]) == 2
    assert {r["page_sha256"] for r in after if r["record"] == "member"} == {
        r["sha256"] for r in after if r["record"] == "page"
    }
    assert all(r in after for r in before if r["record"] == "version")
    assert "originalcode" not in str(after)
    assert invoke("archive", *args)["requests"] == {}
    assert after == invoke("audit-gaps", *args, "--manifest")


@pytest.mark.parametrize("replace_query", [False, True])
def test_paged_resume_and_failure_is_never_no_change(invoke, monkeypatch, replace_query):
    source = "mohw_notices"
    feed = Feed(source, "part", MOHW, 1, pagination="nPage")
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    calls = Counter()
    mode = "failure"

    def fetch(url, **_):
        calls[url] += 1
        if mode == "empty":
            return ministry_list()
        if url == feed.url(1):
            return ministry_list(100, total=2)
        if url == feed.url(2):
            if mode == "failure":
                raise signals._HttpFailure(22, 503, "sensitive upstream error")
            return ministry_list(101, total=2)
        return ministry_post("2018-1", "치료재료", "망막")

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", source, "--max-pages", "1")
    first = invoke("archive", *args)
    assert first["sources"][source]["partitions"][0]["error"] == "page_limit"
    failed = invoke("archive", *args, "--fail-on-gap", rc=1)
    assert failed["sources"][source]["partitions"][0]["error"] == "http_503"
    assert failed["sources"][source]["latest_listing"] == {"rows": 1, "unique_entries": 1}
    assert "sensitive" not in str(failed)
    assert calls[feed.url(1)] == 1 and calls[feed.url(2)] == 3
    mode = "resume"
    assert invoke("archive", *args)["outcome"] == "updated"
    assert calls[feed.url(1)] == 1 and invoke("archive", *args)["outcome"] == "no_change"
    mode = "empty"
    if replace_query:
        # Historic page memberships must not keep obsolete candidates current.
        replacement = Feed(source, "new", MOHW, 1, pagination="nPage")
        monkeypatch.setattr(collect, "feeds", lambda *_: [replacement])
        report = invoke("archive", *args)
        assert [s["partition"] for s in report["sources"][source]["partitions"]] == ["new"]
        scans = [r for r in invoke("audit-gaps", *args[:2], "--manifest") if r["record"] == "scan"]
        assert {r["partition"]: r["status"] for r in scans} == {"new": "complete", "part": "prior_only"}
    else:
        report = invoke("archive", *args, "--refresh")
    assert report["sources"][source]["inventory"] == {"prior_only": 2}
    assert report["sources"][source]["latest_listing"] == {"rows": 0, "unique_entries": 0}
    assert report["outcome"] == "updated"
    assert len(invoke("audit-gaps", "--source", source, "--search", "망막")["search_hits"]) == 2


def test_cache_import_lock_checksums_and_incomplete_members(invoke, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    path = cache / "synthetic.zip"
    raw = bundle(("S5070", "망막"))
    path.write_bytes(raw)
    path.with_name(path.name + ".url").write_text(
        "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=7&seq=2"
    )
    (cache / "unattributed.pdf").write_bytes(pdf())

    def no_network(*args, **kwargs):
        pytest.fail("offline import attempted a network request")

    monkeypatch.setattr(signals, "fetch_bytes", no_network)
    archive = tmp_path / "local"
    args = ("--source", "mohw_notices", "--offline", "--cache-dir", str(cache))
    first = invoke("archive", *args)
    assert first["cache_matches"] == first["versions_added"] == 1
    manifest = invoke("audit-gaps", "--manifest")
    assert invoke("archive", *args)["versions_added"] == 0
    assert manifest == invoke("audit-gaps", "--manifest")
    with open_archive(archive, write=True) as store:
        assert "writer" in invoke("archive", *args, rc=1)
        assert (
            store.db.execute("SELECT count(*) FROM documents WHERE documents MATCH 'S5070'").fetchone()[0]
            == 1
        )
        stored = store.path(digest(raw))
        assert stored.read_bytes() == raw
        stored.write_bytes(b"damage")
    bad = invoke("archive", "--offline", "--fail-on-gap", rc=1)
    assert bad["integrity"]["problems"] == [[digest(raw), "checksum_mismatch"]]
    assert invoke("archive", *args)["integrity"]["problems"] == []
    assert stored.read_bytes() == raw
    # A later listing can reuse the bytes even without the external cache.
    # No publisher retrieval timestamp was available for this sidecar.
    with open_archive(archive, write=True) as store, store.db:
        url = path.with_name(path.name + ".url").read_text()
        store.register(Entry("mohw_notices", url, "수가.zip", kind="attachment"))
    reused = invoke("archive", "--source", "mohw_notices", "--max-pages", "0")
    assert not reused["requests"] and reused["versions_added"] == 1
    versions = [r for r in invoke("audit-gaps", "--manifest") if r["record"] == "version"]
    assert len(versions) == 2 and {v["origin"] for v in versions} == {"local_import"}
    assert len({v["retrieved_at"] for v in versions}) == 1
    mixed = BytesIO()
    with ZipFile(mixed, "w") as zipped:
        zipped.writestr("nested.zip", raw)
        zipped.writestr("표/desktop.ini", b"[.ShellClassInfo]")
        zipped.writestr("bad.xlsx", b"broken")
    errors = []
    parts = list(chunks(mixed.getvalue(), "zip", errors))
    assert parts[0][0] == "nested.zip#수가.xlsx#의원!1:1"
    assert errors[0][0] == "bad.xlsx"
    for candidate in ("data/unsafe", "web/dist/unsafe", "build", "tests/not-ignored"):
        with pytest.raises(ValueError, match="external"):
            private_root(Path(candidate))


def test_hira_restricted_decisions_match_without_copying(invoke, monkeypatch, tmp_path):
    source = "hira_case_reviews"
    release = next(collect.feeds(source, "2026-12-31"))
    body = "synthetic-private-decision-contents"

    def fetch(url, **_):
        if url.startswith(release.endpoint):
            return b"""<div id="searchLy"><li class="on">TAB(1)</li></div>
            <p class="total-txt">1BOX</p>
            <table><tr><td class="col-tit">
            <a onclick="viewInsuAdtCrtr('20261201','2','0010','1')">decision</a></td>
            <td class="col-date">2026-12-01</td></tr></table>""".replace(
                b"TAB", "심의사례공개".encode()
            ).replace(b"BOX", "건".encode())
        if "/download.do" in url:
            assert parse_qs(urlsplit(url).query)["fnm"] == ["review 'quoted' example.xlsx"]
            return workbook("각막", body)
        return detail(
            "decision",
            "2026-12-01",
            "망막 종전 고시 시행일 : 2020.7.1. " + body,
            """<div class="fileBox"><button class="btn_file" onclick="Header.goDown1('src','review 'quoted' example.xlsx')"></button></div>""",
        )

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    result = invoke("archive", "--source", source)
    assert result["sources"][source]["inventory"] == {"metadata_only": 2}
    assert not (tmp_path / "local/objects").exists()
    assert body.encode() not in (tmp_path / "local/archive.db").read_bytes()
    catalog = Catalog.read()
    sample = next(a for a in catalog.artifacts.values() if a.artifact_role == "case_decision")
    url = HIRA + "/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do"
    # A bookmarked popup can omit the zero padding. Still require the
    # original digest for Gold, and never conflate adjacent registrations.
    catalog.artifacts = {
        reg: sample.model_copy(
            update={
                "artifact_id": reg,
                "source_url": at(
                    url, mtgHmeDd="20261201", sno=2, mtgMtrRegSno=reg, isPopupYn="Y", brdScnBltNo=4
                ),
                "sha256": digest(b"prior edition"),
            }
        )
        for reg in ("10", "11")
    }
    monkeypatch.setattr(Catalog, "read", lambda: catalog)
    report = invoke("audit-gaps", "--source", source)
    candidates = report["candidates"]
    post = next(row for row in candidates if row["kind"] == "post")
    assert post["same_url_artifacts"] == ["10"] and post["gold_artifact"] is None
    assert "url_digest_changed" in post["flags"]
    earlier, other = report["gold"]["missing"]
    assert earlier["observations"][0]["status"] == "metadata_only"
    assert earlier["observations"][0]["id"] == post["id"]
    assert not other["observations"]
    assert len(candidates) == 2 and any("각막" in x["signals"] for x in candidates)
    assert body not in str(candidates)
    assert all(not row["effective"] for row in candidates)


def test_cache_uses_the_observed_hira_board_even_for_a_scoped_replay(invoke, tmp_path):
    # Criteria and case decisions use the same popup route. A .url sidecar
    # alone cannot say which tab actually published the document.
    url = HIRA + "/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do?mtgHmeDd=20261201&mtgMtrRegSno=0001&sno=2"
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "old.html").write_bytes(detail("기준", "2026-12-01", "각막"))
    (cache / "old.html.url").write_text(url)
    args = ("--offline", "--cache-dir", str(cache))
    before = invoke("archive", *args, "--source", "hira_case_reviews")
    assert before["sources"]["hira_case_reviews"]["inventory"] == {"metadata_only": 1}
    with open_archive(tmp_path / "local", write=True) as store, store.db:
        store.register(Entry("hira_criteria", url, "기준"))
    scoped = invoke("archive", *args, "--source", "hira_case_reviews")
    assert not scoped["cache_matches"] and not scoped["versions_added"]
    result = invoke("archive", *args, "--source", "hira_criteria")
    assert result["sources"]["hira_criteria"]["inventory"] == {"ok": 1}
    replay = invoke("archive", *args)
    assert not replay["versions_added"]
    assert replay["sources"]["hira_case_reviews"]["inventory"] == {"prior_only": 1}


def test_missing_gold_digest_retains_observations_on_other_hira_tabs(invoke, tmp_path, monkeypatch):
    # Popup URLs identify the registration, but don't identify the listing tab.
    url = HIRA + "/rc/insu/insuadtcrtr/InsuAdtCrtrPopup.do?mtgHmeDd=20261201&mtgMtrRegSno=0001&sno=3"
    item = Entry("hira_guidelines", url, "합성 심사지침")
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        store.register(item)
        sha = store.index(b"<html><body>changed</body></html>", "html")
        store.version(item, sha, "network")
    catalog = Catalog.read()
    artifact = next(a for a in catalog.artifacts.values() if a.source_id == "hira_drg")
    catalog.artifacts = {
        "guideline": artifact.model_copy(
            update={"source_id": "hira", "source_url": url, "sha256": digest(b"published")}
        )
    }
    monkeypatch.setattr(Catalog, "read", lambda: catalog)
    (missing,) = invoke("audit-gaps", "--source", "hira")["gold"]["missing"]
    (seen,) = missing["observations"]
    assert seen["source"] == item.source and seen["id"] == item.id
    assert seen["sha256"] == sha and seen["status"] == "ok"


def test_partial_restricted_casebook_keeps_the_hash_and_cues_without_copying(invoke, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    original = cache / "casebook.zip"
    private = "synthetic-restricted-body"
    with ZipFile(original, "w") as bundle_file:
        bundle_file.writestr("table.xlsx", workbook("각막", private))
        bundle_file.writestr("unreadable.bin", b"unknown")
    original.with_name("casebook.zip.url").write_text(HIRA + "/download.do?src=test&fnm=casebook.zip")
    args = ("--source", "hira_case_reviews")
    offline = ("--offline", "--cache-dir", str(cache))
    result = invoke("archive", *args, *offline)
    assert result["outcome"] == "coverage_gap"
    assert result["sources"]["hira_case_reviews"]["extraction_gaps"] == 1
    report = invoke("audit-gaps", *args)
    (item,) = report["candidates"]
    assert item["status"] == "metadata_only" and item["sha256"] == digest(original.read_bytes())
    assert "각막" in item["signals"] and report["problems"][0]["error"] == "unknown_format"
    assert not invoke("archive", *args, *offline)["versions_added"]
    assert not (tmp_path / "local/objects").exists()
    assert private.encode() not in (tmp_path / "local/archive.db").read_bytes()


def test_same_law_serial_two_effective_versions_no_credentials(invoke, tmp_path, monkeypatch):
    source = "law_history"
    f = next(service_feeds(source))
    token = "test-only-access-id"
    monkeypatch.setattr(signals, "_env", lambda _: token)
    monkeypatch.setattr(collect, "feeds", lambda *_: [f])

    def fetch(url, **_):
        assert parse_qs(urlsplit(url).query)["OC"] == [token]
        if "lawSearch" in url:
            rows = "".join(
                f"""<tr><td>1</td><td><a href="?MST=99&amp;OC={token}&amp;efYd={stamp}">예시법</a></td>
            <td>기관</td><td>일부</td><td>법률</td><td>제 11호</td><td>2025-03-21</td><td>{stamp}</td>
            <td>연혁</td></tr>"""
                for stamp in ("20250321", "20250501")
            )
            return f'<div class="num">총 2건</div><table><tbody>{rows}</tbody></table>'.encode()
        assert "target=eflaw" in url
        stamp = parse_qs(urlsplit(url).query)["efYd"][0]
        return f"""<법령><기본정보><공포일자>20250321</공포일자><공포번호>00011</공포번호>
        <법령명_한글>예시법</법령명_한글><시행일자>{stamp}</시행일자></기본정보><조문>안과</조문></법령>""".encode()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    report = invoke("archive", "--source", source)
    assert report["versions_added"] == 2
    hits = invoke("audit-gaps", "--source", source, "--search", "안과")["search_hits"]
    assert {x["effective"] for x in hits} == {"2025-03-21", "2025-05-01"}
    assert len({x["sha256"] for x in hits}) == 2
    assert token not in str(report) + str(hits)
    assert not any(
        token.encode() in p.read_bytes() for p in (tmp_path / "local").rglob("*") if p.is_file()
    )
    legal = Entry(
        "law_admrul_api",
        "https://www.law.go.kr/DRF/lawService.do?ID=9",
        "규칙",
        kind="law",
        meta={"serial": "9"},
    )
    xml = """<규칙><행정규칙기본정보><행정규칙일련번호>9</행정규칙일련번호></행정규칙기본정보>
        <첨부파일><첨부파일명>시험.hwp</첨부파일명>
        <첨부파일링크>http://law.go.kr/flDownload.do?flSeq=11</첨부파일링크></첨부파일></규칙>""".encode()
    (annex,) = law_document(legal, xml)
    assert annex.url == "https://www.law.go.kr/flDownload.do?flSeq=11" and annex.parent == legal.id
    with pytest.raises(ValueError, match="wrong_rule_version"):
        list(law_document(legal, xml.replace(b">9<", b">8<")))


@pytest.mark.parametrize("limited", [False, True])
def test_empty_statute_files_do_not_block_rule_history_but_rate_limits_do(
    invoke, tmp_path, monkeypatch, limited
):
    # Both services use the same portal. Some versions have a working HWP
    # but the paired PDF link consistently returns a zero-byte response.
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        for n in range(3):
            url = f"https://www.law.go.kr/LSW/flDownload.do?flSeq={n}"
            store.register(Entry("law_history", url, "별표.pdf", kind="attachment"))
    feed = next(service_feeds("law_admrul_api"))
    monkeypatch.setattr(collect, "feeds", lambda s, _: [feed] if s == feed.source else [])
    monkeypatch.setattr(signals, "_env", lambda _: "test-only-key")

    def fetch(url, **_):
        if "flDownload" in url:
            if limited:
                raise signals._HttpFailure(22, 429, "limited")
            return b""
        if "lawSearch" in url:
            return """<result><resultCode>00</resultCode><totalCnt>1</totalCnt><admrul>
              <행정규칙일련번호>81</행정규칙일련번호><행정규칙명>시력 기준</행정규칙명>
              <발령일자>20181201</발령일자><시행일자>20190101</시행일자>
              <발령번호>제11호</발령번호><현행연혁구분>연혁</현행연혁구분>
              </admrul></result>""".encode()
        assert parse_qs(urlsplit(url).query)["ID"] == ["81"]
        return """<규칙><행정규칙기본정보><행정규칙일련번호>81</행정규칙일련번호>
            </행정규칙기본정보></규칙>""".encode()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    result = invoke("archive", "--source", "law")
    assert result["outcome"] == "coverage_gap"
    rule = result["sources"][feed.source]
    if limited:
        assert result["requests_by_source"][feed.source] == 0
        assert rule["partitions"][0]["error"] == "source_paused"
    else:
        assert result["sources"]["law_history"]["failures"] == {"empty_response": 3}
        assert result["requests_by_source"][feed.source] == 2
        assert rule["complete"] and rule["inventory"] == {"ok": 1}
        assert rule["partitions"][0]["oldest"] == "2018-12-01"


def test_joint_ministerial_decree_requires_both_promulgation_numbers():
    decree = Entry(
        "law_history",
        "https://www.law.go.kr/DRF/lawService.do?MST=4",
        "합동 규칙",
        "2021-01-01",
        "2021-02-01",
        "law",
        meta={"number": "제 00009,00017호"},
    )
    raw = """<법령><기본정보><법령명_한글>합동 규칙</법령명_한글><공포번호>9</공포번호>
        <공포일자>20210101</공포일자><시행일자>20210201</시행일자>
        <공동부령정보><공동부령><공포번호>17</공포번호></공동부령></공동부령정보>
        </기본정보></법령>""".encode()
    assert list(law_document(decree, raw)) == []
    for mismatch in (raw.replace(b">17<", b">18<"), raw.replace("합동".encode(), "다른".encode())):
        with pytest.raises(ValueError, match="wrong_law_version"):
            list(law_document(decree, mismatch))


def test_law_annex_without_embedded_text_is_recovered_from_saved_xml(invoke, tmp_path, monkeypatch):
    law = Entry(
        "law_history",
        "https://www.law.go.kr/DRF/lawService.do?MST=11",
        "예시법",
        "2010-02-01",
        "2010-03-01",
        "law",
    )
    raw = """<법령><별표>
    <별표단위><별표제목>등록 대상</별표제목><별표번호>01</별표번호><별표내용/>
    <별표서식파일링크>/LSW/flDownload.do?flSeq=1</별표서식파일링크></별표단위>
    <별표단위><별표번호>02</별표번호><별표시행일자>20100501</별표시행일자>
    <별표내용>시력 검사</별표내용>
    <별표서식PDF파일링크>/LSW/flDownload.do?flSeq=2</별표서식PDF파일링크></별표단위>
    <별표단위><별표구분>서식</별표구분><별표내용>청사 방문 신청서</별표내용>
    <별표서식파일링크>/LSW/flDownload.do?flSeq=3</별표서식파일링크></별표단위>
    </별표></법령>""".encode()
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        store.register(law)
        store.version(law, store.index(raw, "xml"), "network")
    requested = []

    def fetch(url, **kwargs):
        requested.append(url)
        return workbook("망막") if url.endswith("=1") else pdf()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    monkeypatch.setattr(collect, "feeds", lambda *_: ())
    scope = ("--source", "law_history")
    for _ in range(2):
        assert invoke("archive", *scope, "--offline")["versions_added"] == 0
        invoke("archive", *scope)
    assert requested == [f"https://www.law.go.kr/LSW/flDownload.do?flSeq={n}" for n in (1, 2)]
    annexes = [
        x
        for x in invoke("audit-gaps", *scope, "--manifest")
        if x["record"] == "item" and x["parent"] == law.id
    ]
    assert sorted((a["url"][-1], a["status"], a["effective"]) for a in annexes) == [
        ("1", "ok", "2010-03-01"),
        ("2", "ok", "2010-05-01"),
        ("3", "listed", "2010-03-01"),
    ]
    assert any(
        h["parent"] == law.id for h in invoke("audit-gaps", *scope, "--search", "망막")["search_hits"]
    )


def test_master_rows_in_distinct_effective_periods_and_api_failure(invoke, monkeypatch):
    from oph_changelog.archive import services

    monkeypatch.setattr(services, "catalog_codes", lambda _: {"S5070", "S5070001"})
    source = "hira_fee_api"
    feed = next(service_feeds(source))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    monkeypatch.setattr(signals, "_env", lambda _: "test-only-api-key")

    def xml(items):
        return f"""<response><header><resultCode>00</resultCode></header>
         <body><totalCount>2</totalCount><items>{items}</items></body></response>""".encode()

    items = "".join(
        f"""<item><mdfeeCd>S5070</mdfeeCd><korNm>수정체 시험</korNm>
          <adtStaDd>{date}</adtStaDd><cvalPnt>1</cvalPnt></item>"""
        for date in ("20240101", "20250101")
    )
    payload = xml(items)

    def fetch(url, **_):
        assert "serviceKey=" in url
        return payload

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", source)
    result = invoke("archive", *args)
    assert result["versions_added"] == 2 and result["sources"][source]["complete"]
    hits = invoke("audit-gaps", *args, "--search", "S5070")["search_hits"]
    assert {x["effective"] for x in hits} == {"2024-01-01", "2025-01-01"}
    assert all(x["locators"] == ["row"] for x in hits)
    codes = invoke("audit-gaps", *args)["gold"]["codes"][source]
    assert codes == {"observed": 1, "catalog": 2, "matches": 1, "not_observed": ["S5070001"]}
    payload = xml(items.replace("2025", "2024"))
    repeated = invoke("archive", *args, "--refresh")
    assert repeated["sources"][source]["partitions"][0]["error"] == "duplicate_page"
    payload = b"<response><resultCode>99</resultCode></response>"
    busy = invoke("archive", *args)
    assert busy["outcome"] == "coverage_gap" and busy["requests"]["apis.data.go.kr"] == 3
    assert busy["requests_by_source"] == {source: 3}
    assert busy["sources"][source]["inventory"] == {"ok": 2}
    payload = b"<result>test-only-api-key</result>"
    failed = invoke("archive", *args)
    assert "test-only-api-key" not in str(failed)
    assert failed["sources"][source]["partitions"][0]["error"] == "credential_echo"
    for src, fields in (
        ("hira_material_api", "<mcatCd>M1</mcatCd><mdivCd>250098</mdivCd>"),
        ("hira_drug_price_api", "<mdsCd>600</mdsCd><meftDivNo>131</meftDivNo>"),
    ):
        f = next(service_feeds(src))
        _, rows = service_page(f, xml("<item>" + fields + "</item>"))
        assert rows[0].meta["ophthalmic"]
    mixed = next(f for f in service_feeds("hira_material_api") if f.part == "mdivCd:037029")
    payload = xml(
        "<item><mcatCd>M1</mcatCd><mdivCd>037029</mdivCd><itmNm>안와골절</itmNm></item>"
        "<item><mcatCd>M2</mcatCd><mdivCd>037029</mdivCd><itmNm>하악골절</itmNm></item>"
    )
    _, rows = service_page(mixed, payload)
    assert [r.meta["ophthalmic"] for r in rows] == [True, False]
    # A material can appear in both a class and a name search. Count
    # underlying rows before any specialty filter, without double counting IDs.
    second = Feed(
        mixed.source, "itmNm:골절", mixed.endpoint, 999, {"itmNm": "골절"}, "pageNo", mixed.credential
    )
    monkeypatch.setattr(collect, "feeds", lambda *_: [mixed, second])
    result = invoke("archive", "--source", mixed.source)["sources"][mixed.source]
    assert result["latest_listing"] == {"rows": 4, "unique_entries": 2}
    assert result["inventory"] == {"ok": 1}


def test_systemic_indication_finds_pack_codes_even_when_prices_arrive_first(invoke, monkeypatch):
    drugs, prices = "mfds_drugs", "hira_drug_price_api"
    drug_feed = next(f for f in mfds_feeds(drugs) if f.part == "eeDocData:포도막염")
    price_feed = next(service_feeds(prices))
    assert parse_qs(urlsplit(drug_feed.url(1)).query)["searchConEe"] == ["AND"]
    item = "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=123"
    listing = """<p class="sch_info">총 1건</p>
        <input name="eeDocData" value="포도막염"><input name="searchYn" value="true">
        <table><tbody><tr><td><a href="/pbp/CCBBB01/getItemDetail?itemSeq=123">합성 전신제</a></td>
        <td><span class="s-th">품목기준코드</span><span>123</span></td>
        <td><span class="s-th">취소/취하구분</span><span>정상</span></td>
        <td><span class="s-th">허가일</span><span>2022-03-15</span></td></tr></tbody></table>""".encode()
    with pytest.raises(ValueError, match="indication_filter_ignored"):
        mfds_page(drug_feed, listing.replace(b"true", b""))
    responses = {
        drug_feed.url(1): listing,
        item: """<div id="content"><table class="s-dr_table">
          <tr><th>제품명</th><td>합성 전신제</td></tr><tr><th>품목기준코드</th><td>123</td></tr>
          <tr><th>허가일</th><td>2022-03-15</td></tr><tr><th>보험약가</th>
          <td>600000001 (1원-2022.04.01~) ,600000002 (2원-2022.04.01~)</td></tr>
          <tr><th>참조</th><td>600000003 (비교)</td></tr></table></div>""".encode(),
        price_feed.url(1): b"""<response><resultCode>00</resultCode><totalCount>2</totalCount>
          <item><mdsCd>600000001</mdsCd></item><item><mdsCd>600000003</mdsCd></item></response>""",
    }
    monkeypatch.setattr(collect, "feeds", lambda s, _: [{drugs: drug_feed, prices: price_feed}[s]])
    monkeypatch.setattr(signals, "_env", lambda _: "test-only-api-key")
    monkeypatch.setattr(
        signals, "fetch_bytes", lambda url, **_: responses.pop(url.split("&serviceKey")[0])
    )
    args = ("--source", prices, "--source", drugs)
    assert invoke("archive", *args)["outcome"] == "updated"
    assert not responses
    report = invoke("audit-gaps", *args)
    assert report["permit_price_codes"] == {
        "mfds_permits_by_code": {"600000001": ["123"], "600000002": ["123"]},
        "matches": 1,
        "not_observed": ["600000002"],
    }
    assert [r["code"] for r in report["candidates"] if r["source"] == prices] == ["600000001"]
    assert invoke("archive", *args)["outcome"] == "no_change"
    assert invoke("archive", *args, "--offline")["versions_added"] == 0


def test_empty_attachments_do_not_start_every_resume_or_fail_an_unattempted_item(
    invoke, monkeypatch, tmp_path
):
    source = "mfds_drugs"
    prefix = "https://nedrug.mfds.go.kr/cmn/edms/down/"
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        for code in "1234":
            store.register(Entry(source, prefix + code, "허가서.pdf", kind="attachment"))
    seen = []

    def fetch(url, **_):
        seen.append(url[-1])
        return pdf() if url.endswith("4") else b""

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", source, "--max-pages", "0")
    first = invoke("archive", *args)["sources"][source]
    assert first["inventory"] == {"failed": 3, "queued": 1}
    assert first["failures"] == {"empty_response": 3}
    for code in "412":
        seen.clear()
        invoke("archive", *args, "--max-documents", "1")
        assert set(seen) == {code}


def test_mfds_pagination_and_embedded_history():
    device = next(mfds_feeds("mfds_devices"))
    second = parse_qs(urlsplit(device.url(2)).query, keep_blank_values=True)
    assert second["searchYn"] == [""] and second["nowPageNum"] == ["10"] and second["pageNum"] == ["2"]
    cols = [""] * 27
    cols[2], cols[3], cols[5], cols[10], cols[11] = "인공 수정체", "허가A", "취하", "2017-01-02", "500"
    cells = "".join(f"<td>{v}</td>" for v in cols)
    raw = '<p class="page">11건</p><table><tr id="itemTr_0" data-meddevseq="500"><td></td></tr></table>'
    raw = raw.replace(
        'data-meddevseq="500"><td></td>',
        ">" + cells.replace("인공 수정체", '<a data-meddevseq="500">인공 수정체</a>'),
    )
    _, permits = mfds_page(device, raw.encode())
    assert permits[0].meta["state"] == "취하" and permits[0].effective == "2017-01-02"
    drug = Entry("mfds_drugs", "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=123", "시험")
    permit = """<div id="content"><table class="s-dr_table"><tr><th>품목기준코드</th><td>123</td></tr>
      <tr><th>허가일</th><td>2020-02-03</td></tr><tr><th>제품명</th><td>점안 A</td></tr></table>
      <button onclick="getDocChangeDateList('123','EE','1')">변경이력</button>
      <button onclick="downEdmsFile('')">첨부문서다운로드</button></div>""".encode()
    (change,) = posting(drug, permit)
    assert change.kind == "label_history" and "docType=EE" in change.url
    assert drug.meta["missing_attachment_id"] is True
    doc = """<table id="hist_list"><tr><td><a data-docdata="&lt;DOC&gt;망막&lt;/DOC&gt;">2022-03-01</a>
         </td></tr></table>""".encode()
    assert ("2022-03-01", "망막") in list(chunks(doc, "html", []))
    with pytest.raises(ValueError, match="permit_id_mismatch"):
        list(posting(drug, permit.replace(b">123<", b">124<")))


def test_offline_label_history_reindexes_title_only_articles_and_same_day_versions(invoke, tmp_path):
    page = """<table id="hist_list"><tr><td>
      <a data-docdata='&lt;DOC&gt;&lt;SECTION title="각막"&gt;&lt;ARTICLE title="첫판"/&gt;&lt;/SECTION&gt;&lt;/DOC&gt;'>2022-05-02</a>
      <a data-docdata='&lt;DOC&gt;&lt;ARTICLE title="재수록"&gt;다른문장&lt;/ARTICLE&gt;&lt;/DOC&gt;'>2022-05-02</a>
      </td></tr></table>""".encode()
    source = "mfds_drugs"
    history = Entry(
        source,
        "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemChangeHistList?itemSeq=1&docType=EE&page=1",
        "변경이력",
        kind="label_history",
    )
    with open_archive(tmp_path / "local", create=True) as store, store.db:
        store.register(history)
        sha = store.index(page, "html")
        store.version(history, sha, "network")
        store.db.execute("DELETE FROM documents WHERE sha256=?", (sha,))
        store.db.execute("INSERT INTO documents VALUES(?, 'html', 'stale')", (sha,))
        store.db.execute("UPDATE objects SET indexed=1 WHERE sha256=?", (sha,))
    args = ("--source", source)
    for _ in range(2):
        replay = invoke("archive", *args, "--offline")
        assert not replay["versions_added"] and not replay["requests"]
    for query, locator in (("각막 첫판", "2022-05-02"), ("재수록 다른문장", "2022-05-02[2]")):
        (hit,) = invoke("audit-gaps", *args, "--search", query)["search_hits"]
        assert hit["locators"] == [locator] and hit["sha256"] == sha
    assert not invoke("audit-gaps", *args, "--search", "stale")["search_hits"]


@pytest.mark.parametrize("header", [b"\xd0\xcf\x11\xe0", b"HWP Document File V3.00 \x1a"])
def test_rhwp_body_and_tables_are_both_searchable(invoke, monkeypatch, tmp_path, header):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "test.hwp").write_bytes(header + b"synthetic")
    (cache / "test.hwp.url").write_text(
        "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=1&seq=2"
    )
    calls = []

    def export(args, **kwargs):
        tool, action, option, doc = args
        assert tool == "rhwp" and option == "--json" and doc.suffix == ".hwp"
        calls.append(action)
        if action == "export-text":
            return b'{"pages":[{"page":1,"text":"overview"}]}'
        return b'{"tables":[{"index":0,"cells":[{"row":2,"col":3,"text":"ocular"}]}]}'

    monkeypatch.setattr("oph_changelog.archive.extract.subprocess.check_output", export)
    for _ in range(2):
        invoke("archive", "--offline", "--cache-dir", str(cache))
    assert calls == ["export-text", "export-tables"]
    for query, loc in [("overview", "page[1]"), ("ocular", "table[0]")]:
        assert invoke("audit-gaps", "--search", query)["search_hits"][0]["locators"] == [loc]


def test_mfds_device_permit_modal_and_public_viewer(invoke, monkeypatch):
    feed = next(mfds_feeds("mfds_devices"))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    cols = [""] * 27
    cols[2] = '<a data-meddevseq="9" data-typename="example">인공수정체</a>'
    cols[3], cols[5], cols[10], cols[11] = "허가1", "취하", "2017-01-02", "9"
    listing = (
        '<p class="page">1건</p><table><tr id="itemTr_1">'
        + "".join(f"<td>{c}</td>" for c in cols)
        + "</tr></table>"
    )
    sample = {
        "mebItemInfo": {
            "meddevItemSeq": "9",
            "meddevItemNo": "허가 1",
            "permitDate": "2017-01-02",
            "usePurpose": "ocular",
            "rprsvNm": "unindexedcontact",
        },
        "mebEdmsFileList": [
            {
                "OPEN_YN": "Y",
                "FILE_NAME": "주의사항",
                "FILE_SNO": 3,
                "FILE_MNG_NO": 2,
                "FILE_BASIS_NO": 1,
                "ATCH_FILE_CODE": "A08",
            },
            {"OPEN_YN": "N", "FILE_NAME": "private"},
        ],
    }
    requests = []

    def fetch(url, **kwargs):
        requests.append(url)
        if url == feed.url(1):
            return listing.encode()
        if url.endswith("/search/data/item"):
            assert kwargs["post_json"]["meddevItemSeq"] == "9"
            return json.dumps(sample).encode()
        assert "/item/t/1/2/3/" in url
        assert kwargs["referer"].endswith("?file=" + urlsplit(url).path)
        return pdf()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", feed.source)
    result = invoke("archive", *args)
    assert len(requests) == 3 and result["sources"][feed.source]["inventory"] == {"ok": 2}
    assert not invoke("audit-gaps", *args, "--search", "unindexedcontact")["search_hits"]
    hits = invoke("audit-gaps", *args, "--search", "ocular")["search_hits"]
    assert hits[0]["locators"] == ["mebItemInfo.usePurpose"]
    sample["mebItemInfo"]["meddevItemSeq"] = "10"
    assert invoke("archive", *args, "--refresh")["outcome"] == "coverage_gap"
    report = invoke("audit-gaps", *args)
    assert report["problems"][0]["error"] == "permit_id_mismatch"
    assert report["candidates"][0]["sha256"]


def test_bounded_permit_run_reaches_myopia_control_and_diagnostics_before_spectacles(invoke, monkeypatch):
    feed = next(mfds_feeds("mfds_devices"))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    classes = [
        ("A77010.01", "안경렌즈"),
        ("A77010.03", "근시진행 억제용 안경렌즈"),
        ("A28010.01", "틈새등 현미경"),
    ]
    calls = []

    def fetch(url, **kwargs):
        if url == feed.url(1):
            rows = []
            for n, (code, label) in enumerate(classes, 1):
                cells = [""] * 27
                cells[2] = f'<a data-meddevseq="{n}">{label}</a>'
                cells[3], cells[7], cells[10], cells[11] = f"허가{n}", code, "2026-12-01", str(n)
                rows.append(f'<tr id="itemTr_{n}">' + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            return ('<p class="page">3건</p><table>' + "".join(rows) + "</table>").encode()
        seq = kwargs["post_json"]["meddevItemSeq"]
        calls.append(seq)
        return json.dumps(
            {
                "mebItemInfo": {
                    "meddevItemSeq": seq,
                    "meddevItemNo": "허가" + seq,
                    "permitDate": "2026-12-01",
                }
            }
        ).encode()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", feed.source, "--max-documents", "2")
    assert invoke("archive", *args)["sources"][feed.source]["inventory"] == {"ok": 2, "queued": 1}
    assert calls == ["2", "3"]
    assert invoke("archive", *args)["sources"][feed.source]["inventory"] == {"ok": 3}
    assert calls == ["2", "3", "1"]


def test_mfds_order_published_tabs_and_distinct_dates(invoke, monkeypatch):
    feed = next(mfds_feeds("mfds_changes"))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    listing = """<p class="board_count">1건</p><table><tbody><tr><td>1</td>
      <td><a href="/CCBAR01F012/getList/getItem?infoNo=5&amp;infoClassCode=4">점안액</a></td>
      <td>안전성</td><td>종결</td><td>2024-04-01</td><td>변경명령</td>
      <td>2024-03-01</td><td>2024-01-01</td></tr></tbody></table>"""
    active = "Y"

    def fetch(url, **kwargs):
        if url == feed.url(1):
            return listing.encode()
        if "/getItem?" in url:
            return (
                """<script>var basicInfo = {"tab2Flag":"N","tab3Flag":"KNOWN","tab4Flag":"Y"};</script>
            <div id="view"><button name="infoClass" value="2">의견조회</button>
            <button name="infoClass" value="3">사전예고</button>
            <button name="infoClass" value="4">변경명령</button></div>""".replace("KNOWN", active)
            ).encode()
        if "/getInfo?" in url:
            assert parse_qs(urlsplit(url).query)["infoClassCode"] == ["3"]
            return b"""<div id="view_info">proposal<button title="sample.pdf" onclick="downEdmsFile('one')">file</button></div>"""
        assert url.endswith("/cmn/edms/down/one")
        return pdf()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", feed.source)
    assert invoke("archive", *args)["versions_added"] == 3
    records = invoke("audit-gaps", *args, "--manifest")
    original = next(x for x in records if x.get("kind") == "post")
    assert original["published"] == "2024-01-01"
    assert (
        original["meta"]["stage_registered"] == "2024-03-01"
        and original["meta"]["reflection_date"] == "2024-04-01"
    )
    active = "N"
    result = invoke("archive", *args, "--refresh")
    assert result["sources"][feed.source]["inventory"] == {"ok": 1, "prior_only": 2}


def test_hearing_filter_and_transient_form_are_checked(invoke, monkeypatch, tmp_path):
    source = "mohw_hearings"
    feed = next(collect.feeds(source, "2026-12-31"))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    early = "2000-01-01"
    transient = "not-part-of-the-announcement"

    def fetch(url, **options):
        if "List.npaid" in url:
            assert options["referer"] == feed.referer
            assert parse_qs(urlsplit(url).query)["searchOptionClickYn"] == ["Y"]
            fields = feed.params | {"bltnBgnDt": early}
            inputs = "".join(f'<input name="{key}" value="{v}">' for key, v in fields.items())
            return f"""<form id="detailFrm">{inputs}<input type="hidden" value="{transient}"></form>
              <span class="total">총 1 건</span><table><tbody><tr>
              <td><a class="title" onclick="fn_elecPblntcDetailView('AAA-1')">치료재료 예고</a></td>
              <td>2020.02.01 ~ 2020.02.14</td></tr></tbody></table>""".encode()
        if "Detail.npaid" in url:
            return f"""<input name="ideaRegNo" value="AAA-1">
             <div id="modal_EleDetail"><dl><dt>구분</dt><dd>행정예고</dd><dt>예고일자</dt><dd>2020-02-01</dd></dl></div>
             <div class="board_view"><div class="b_content">녹내장</div>
             <div class="file_dw"><a onclick="fn_fileDownload('1','2')">별첨.xlsx</a></div></div>
             <p>{transient}</p>""".encode()
        assert "atchFileGrpId=2&atchFileId=1" in url
        return workbook("망막")

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", source)
    receipt = invoke("archive", *args)
    assert receipt["sources"][source]["inventory"] == {"metadata_only": 1, "ok": 1}
    found = invoke("audit-gaps", *args, "--search", "녹내장")["search_hits"]
    assert found[0]["stage"] == "administrative_prenotice" and not found[0]["effective"]
    assert not any(
        transient.encode() in p.read_bytes() for p in (tmp_path / "local").rglob("*") if p.is_file()
    )
    early = "2023-12-31"
    mismatch = invoke("archive", *args, "--refresh")
    assert mismatch["sources"][source]["partitions"][0]["error"] == "hearing_filter_ignored"


def test_device_viewer_repeats_the_unused_part_of_its_last_transfer_block():
    # The trailing % in the repeated buffer looks like a truncated second trailer.
    content = pdf().rstrip()
    prefix, trailer = content.split(b"startxref")
    previous = (prefix + b"%").ljust(8185, b"a") + b"\n%x\n%y%"
    final = b"\nstartxref" + trailer
    original = previous + final
    wire = original + previous[len(final) :]
    assert len(wire) == 16384 and digest(wire) != digest(original)
    assert "C05100" in dict(chunks(wire, "pdf", []))["p.1"]


def test_pdf_stream_failure_keeps_page_and_separate_ocr_provenance(monkeypatch):
    from pypdf.errors import PyPdfError

    from oph_changelog.archive import extract

    class Page(dict):
        def extract_text(self):
            raise PyPdfError("publisher stream exceeds reader limits")

    class Reader:
        def __init__(self, stream):
            self.pages = (Page(), Page({"/Resources": {"/XObject": True}}))

    raw = pdf()

    def poppler(command, *, input, **kwargs):
        assert input == raw and command[0] == "pdftotext"
        n = command[command.index("-f") + 1]
        assert n == command[command.index("-l") + 1]
        return b"FALLBACK\n\f" if n == "1" else b"\f"

    monkeypatch.setattr(extract, "PdfReader", Reader)
    monkeypatch.setattr(extract.subprocess, "check_output", poppler)
    monkeypatch.setattr(extract, "ocr_available", lambda: True)
    monkeypatch.setattr(extract, "_ocr", lambda blob, n: f"OCR{n}")
    errors = []
    found = [(where, text.strip()) for where, text in chunks(raw, "pdf", errors)]
    assert found == [("p.1", "FALLBACK"), ("ocr:p.2", "OCR2")]
    assert not errors


def test_unmapped_pdf_glyph_retains_the_rest_of_the_page_and_later_pages(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from oph_changelog.archive import extract

    pages = [Mock(), Mock(), Mock()]
    pages[0].extract_text.return_value = "수가\udfb3표"
    pages[1].extract_text.return_value = "C05100"
    pages[2].extract_text.return_value = "코드 \ud800"
    monkeypatch.setattr(extract, "_poppler_text", lambda _, n: "코드 42" if n == 3 else "\f")
    monkeypatch.setattr(extract, "PdfReader", lambda _: Mock(pages=pages))
    with open_archive(tmp_path, create=True) as store:
        sha = store.index(pdf(), "pdf")
        assert [tuple(row) for row in store.db.execute("SELECT locator,body FROM documents")] == [
            ("p.1", "수가\ufffd표"),
            ("p.2", "C05100"),
            ("p.3", "코드 42"),
        ]
        errors = store.db.execute("SELECT errors FROM objects WHERE sha256=?", (sha,)).fetchone()[0]
        assert json.loads(errors) == [["p.1", "unmapped_glyph"]]


def test_offline_recovers_silent_pdf_digit_loss_from_the_same_bytes(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from oph_changelog.archive import extract

    # KSCms-UHC can produce plausible Korean prose with all digits lost.
    page = Mock()
    page.extract_text.return_value = "코드 \ufffd\ufffd"
    monkeypatch.setattr(extract, "PdfReader", lambda _: Mock(pages=[page]))
    item = Entry(
        "mfds_drugs", "https://nedrug.mfds.go.kr/cmn/edms/down/X", "허가서.pdf", kind="attachment"
    )
    body = pdf()
    with open_archive(tmp_path, create=True) as store:
        with store.db:
            store.register(item)
            monkeypatch.setattr(extract.subprocess, "check_output", Mock(side_effect=FileNotFoundError))
            collect.read_document(store, item, body, "network")
            assert store.db.execute("SELECT body FROM documents").fetchone()[0] == "코드 \ufffd\ufffd"
            # Previous indexes did not report the reader's silent substitution.
            store.db.execute("UPDATE objects SET errors='[]'")
        reader = Mock(return_value="코드 42".encode())
        monkeypatch.setattr(extract.subprocess, "check_output", reader)
        for _ in range(2):
            store.retry_extraction(["mfds_drugs"])
        reader.assert_called_once()
        assert reader.call_args.kwargs["input"] == body
        assert [tuple(r) for r in store.db.execute("SELECT sha256,body FROM documents")] == [
            (digest(body), "코드 42")
        ]
        assert store.db.execute("SELECT errors FROM objects").fetchone()[0] == "[]"


def test_extensionless_word_document_does_not_go_to_the_hwp_reader(monkeypatch):
    from olefile import OleFileIO

    from oph_changelog.archive.extract import file_type

    monkeypatch.setattr(OleFileIO, "open", lambda *args, **kw: None)
    monkeypatch.setattr(OleFileIO, "exists", lambda self, key: key == "WordDocument")
    assert file_type(b"\xd0\xcf\x11\xe0synthetic", "자료실 첨부서식") == "doc"


def test_cache_never_picks_an_edition_by_filename_or_indexes_a_search_result(
    invoke, tmp_path, monkeypatch
):
    source = "mohw_notices"
    feed = next(collect.feeds(source, ""))
    document = at(MOHW, act="view", list_no=100)
    cache = tmp_path / "cache"
    cache.mkdir()

    def local(name, url, raw):
        (cache / name).write_bytes(raw)
        (cache / (name + ".url")).write_text(url)

    local("one.html", document, ministry_post("2018-1", "이전 고시", "이전판A"))
    local("two.html", document, ministry_post("2018-1", "다른 고시", "이전판B"))
    local("page.html", feed.url(1), ministry_list(100))
    current = ministry_post("2018-2", "치료재료", "망막")
    responses = {feed.url(1): ministry_list(100), document: current}
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: responses.pop(url))
    args = ("--source", source)
    invoke("archive", *args, "--max-documents", "0")
    offline = invoke("archive", *args, "--offline", "--cache-dir", str(cache))
    assert offline["cache_matches"] == 2
    assert offline["sources"][source]["inventory"] == {"ok": 2, "queued": 1}
    assert invoke("archive", *args)["requests"] == {"www.mohw.go.kr": 1}
    assert not responses
    hits = invoke("audit-gaps", *args, "--search", "망막")["search_hits"]
    assert hits[0]["sha256"] == digest(current)
    assert invoke("archive", *args, "--offline", "--cache-dir", str(cache))["versions_added"] == 0


def test_partial_transfer_is_a_failure_even_after_http_success(invoke, monkeypatch):
    source = "mohw_notices"
    feed = next(collect.feeds(source, ""))
    timeouts = []

    def fetch(url, **options):
        if url == feed.url(1):
            return ministry_list(100)
        timeouts.append(options["timeout"])
        raise signals._HttpFailure(28, 200, "incomplete transport body")

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    result = invoke("archive", "--source", source, "--fail-on-gap", rc=1)
    assert result["sources"][source]["failures"] == {"incomplete_transfer": 1}
    assert timeouts[1] > timeouts[0]
    assert result["outcome"] == "coverage_gap" and not result["versions_added"]


def test_offline_code_discovery_uses_current_raw_pages_and_their_own_timestamps(invoke, monkeypatch):
    from oph_changelog.archive import services

    src = "hira_fee_api"
    fee = next(x for x in service_feeds(src) if x.part == "mdfeeCd:E")
    monkeypatch.setattr(collect, "feeds", lambda *_: [fee])
    monkeypatch.setattr(signals, "_env", lambda _: "test-only-api-key")
    known = set()
    monkeypatch.setattr(services, "known_acts", lambda: known)
    args = ("--source", src)

    def response(*codes):
        items = "".join(
            f"<item><mdfeeCd>{code}</mdfeeCd><korNm>합성검사</korNm></item>" for code in codes
        )
        return f"<response><resultCode>00</resultCode><totalCount>{len(codes)}</totalCount>{items}</response>".encode()

    old = response("E9991")
    current = response("E9992", "E9993")
    responses = iter([old, current])
    monkeypatch.setattr(signals, "fetch_bytes", lambda *args, **kwargs: next(responses))
    invoke("archive", *args)
    invoke("archive", *args, "--refresh")
    known.update(("E9991", "E9992"))
    first = invoke("archive", *args, "--offline")
    assert not first["requests"] and first["versions_added"] == 1
    records = invoke("audit-gaps", *args, "--manifest")
    (version,) = [x for x in records if x["record"] == "version"]
    page = next(x for x in records if x["record"] == "page" and x["sha256"] == digest(current))
    assert version["retrieved_at"] == page["retrieved_at"] and version["origin"] == "index"
    assert version["metadata"]["meta"]["code"] == "E9992"
    assert invoke("audit-gaps", *args, "--search", "E9992")["search_hits"][0]["locators"] == ["row"]
    assert not invoke("archive", *args, "--offline")["versions_added"]
    assert records == invoke("audit-gaps", *args, "--manifest")

    # A corrected classifier removes a false positive without erasing its provenance.
    known.clear()
    invoke("archive", *args, "--offline")
    result = invoke("audit-gaps", *args)
    assert result["gold"]["codes"][src]["observed"] == 0
    assert not result["candidates"]
    known.add("E9992")
    assert not invoke("archive", *args, "--offline")["versions_added"]
    assert records == invoke("audit-gaps", *args, "--manifest")


def test_eye_exam_block_and_mixed_dressings_are_distinct_from_unrelated_items():
    def classified(src, part, key, name):
        f = next(x for x in service_feeds(src) if x.part == part)
        field, code = part.split(":")
        tags = (
            f"<mdfeeCd>{key}</mdfeeCd>"
            if src == "hira_fee_api"
            else f"<mcatCd>{key}</mcatCd><{field}>{code}</{field}>"
        )
        payload = f"<response><resultCode>00</resultCode><totalCount>1</totalCount><item>{tags}<itmNm>{name}</itmNm></item></response>".encode()
        return service_page(f, payload)[1][0].meta["ophthalmic"]

    assert classified("hira_fee_api", "mdfeeCd:E", "E6782", "합성검사")
    assert classified("hira_fee_api", "mdfeeCd:E", "E7980", "시광학 분석")
    assert not classified("hira_fee_api", "mdfeeCd:E", "E6642", "합성검사")
    assert classified("hira_material_api", "mdivCd:250211", "M1", "SYNTHETIC EYE OCCLUSOR")
    assert not classified("hira_material_api", "mdivCd:250211", "M2", "SYNTHETIC DRESSING")


def test_expanded_drg_selection_reuses_same_day_inventory(invoke, monkeypatch):
    src = "hira_drg"
    legacy = next(f for f in collect.feeds(src, "") if f.part == "legacy")
    monkeypatch.setattr(collect, "feeds", lambda *_: [legacy])
    index = 'this.addArticle("123", "백내장 수가 자료", "2012.06.08");'.encode()
    pages = {
        legacy.url(1): index,
        HIRA + "/cms/inform/01/123_27106.html": detail("백내장 수가 자료", "2012-06-08", "안내"),
    }
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: pages.pop(url))
    with monkeypatch.context() as previous:
        previous.setattr(collect, "priority", lambda _: False)
        assert invoke("archive", "--source", src)["sources"][src]["inventory"] == {"listed": 1}
    assert invoke("archive", "--source", src)["sources"][src]["inventory"] == {"ok": 1}
    assert not pages
    assert invoke("archive", "--source", src)["outcome"] == "no_change"


def test_known_notice_survives_a_nondescriptive_listing(invoke, monkeypatch):
    from oph_changelog.archive.boards import landmarks

    src = "mohw_notices"
    feed = next(collect.feeds(src, ""))
    landmark = Entry(src, at(MOHW, act="view", list_no=42), "42")
    catalog = Catalog.read()
    qa = next(iter(catalog.artifacts.values())).model_copy(
        update={
            "source_id": "mohw",
            "source_url": "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=42&seq=2",
        }
    )
    catalog.artifacts = {"qa": qa}
    monkeypatch.setattr(Catalog, "read", lambda: catalog)
    known = [entry for entry in landmarks(src) if entry.id == landmark.id]
    assert len(known) == 1
    monkeypatch.setattr(collect, "landmarks", lambda _: known)
    items = (
        ministry_list(42, 43)
        .decode()
        .replace("치료재료 급여", "구 고시", 1)
        .replace("치료재료 급여", "망막")
    )
    replies = {feed.url(1): items.encode(), landmark.url: ministry_post("2018-1", "구 고시", "각막")}
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: replies.pop(url))
    result = invoke("archive", "--source", src, "--max-documents", "1")
    assert not replies and result["sources"][src]["inventory"] == {"ok": 1, "queued": 1}


def test_outline_pdf_without_embedded_images_has_a_visible_ocr_gap(monkeypatch):
    from oph_changelog.archive import extract

    writer = PdfWriter()
    page = writer.add_blank_page(120, 120)
    strokes = DecodedStreamObject()
    strokes.set_data(b"20 20 m 25 30 l 30 20 l 20 20 l S")
    page[NameObject("/Contents")] = writer._add_object(strokes)
    writer.add_blank_page(120, 120)
    out = BytesIO()
    writer.write(out)
    raw = out.getvalue()
    errors = []
    monkeypatch.setattr(extract, "ocr_available", lambda: False)
    assert not list(chunks(raw, "pdf", errors))
    assert errors == [["p.1", "image_only"]]
    monkeypatch.setattr(extract, "ocr_available", lambda: True)
    monkeypatch.setattr(extract, "_ocr", lambda _, n: f"outline {n}")
    assert list(chunks(raw, "pdf", [])) == [("ocr:p.1", "outline 1")]


def test_only_unmapped_pdf_characters_are_not_searchable_text(monkeypatch):
    from unittest.mock import Mock

    from oph_changelog.archive import extract

    # Some pages draw all Korean text as outlines and return replacement
    # characters separated by whitespace from a fallback font.
    page = Mock()
    page.extract_text.return_value = "\ufffd \n\ufffd"
    monkeypatch.setattr(extract, "PdfReader", lambda _: Mock(pages=[page]))
    monkeypatch.setattr(extract, "_poppler_text", lambda *_: "\f")
    monkeypatch.setattr(extract, "ocr_available", lambda: True)
    monkeypatch.setattr(extract, "_ocr", lambda *_: "수정체")
    assert list(chunks(pdf(), "pdf", [])) == [("ocr:p.1", "수정체")]


def test_offline_ocr_keeps_native_text_and_resumes_only_the_missing_pages(tmp_path, monkeypatch):
    from subprocess import TimeoutExpired
    from unittest.mock import Mock

    from oph_changelog.archive import extract, store

    class Page(dict):
        def extract_text(self):
            return self.get("body", "")

    pages = [Page(body="기준 제2024-1호"), *[Page({"/Resources": {"/XObject": True}}) for _ in range(3)]]
    monkeypatch.setattr(extract, "PdfReader", lambda _: Mock(pages=pages))
    monkeypatch.setattr(extract, "ocr_available", lambda: False)
    item = Entry("hira_drg", HIRA + "/guide.pdf", "첨부", kind="attachment")
    raw = pdf()
    with open_archive(tmp_path, create=True) as archive:
        with archive.db:
            archive.register(item)
            collect.read_document(archive, item, raw, "network")
        seen = []

        def recognize(body, page):
            assert body == raw
            seen.append(page)
            if page == 3 and seen.count(3) == 1:
                raise TimeoutExpired("tesseract", 90)
            return f"각막 제2025-{page}호" if page != 4 else " "

        monkeypatch.setattr(store, "ocr_available", lambda: True)
        monkeypatch.setattr(extract, "ocr_available", lambda: True)
        monkeypatch.setattr(extract, "_ocr", recognize)
        for _ in range(3):
            archive.retry_extraction(["hira_drg"])
        assert sorted(seen) == [2, 3, 3, 4]
        row = archive.db.execute("SELECT * FROM objects").fetchone()
        assert row["indexed"] == 3 and json.loads(row["numbers"]) == ["2024-1"]
        assert "ocr_unverified" in json.loads(row["matches"])
        assert json.loads(row["errors"]) == [["p.4", "ocr_no_text"]]
        assert sorted(x[0] for x in archive.db.execute("SELECT locator FROM documents")) == [
            "ocr:p.2",
            "ocr:p.3",
            "p.1",
        ]


def test_hwpml_named_hwp_and_old_slides_in_a_mixed_bundle(monkeypatch):
    from oph_changelog.archive import extract

    raw = BytesIO()
    slides = b"\xd0\xcf\x11\xe0synthetic"
    with ZipFile(raw, "w") as bundle:
        bundle.writestr(
            "notice.hwp",
            """<?xml version="1.0"?><HWPML Version="2.1">
            <BODY><SECTION><P><TEXT><CHAR>수가표</CHAR></TEXT></P></SECTION></BODY>
            <TAIL><BINDATA>encoded payload</BINDATA></TAIL></HWPML>""",
        )
        bundle.writestr("slides.ppt", slides)

    def read_slide(args, **kwargs):
        assert args[0] == "tika" and kwargs["input"] == slides
        return "질병군".encode()

    monkeypatch.setattr(extract.subprocess, "check_output", read_slide)
    errors = []
    assert list(chunks(raw.getvalue(), "zip", errors)) == [
        ("notice.hwp#section[1]", "수가표"),
        ("slides.ppt#ppt", "질병군"),
    ]
    assert not errors


def test_removed_notices_do_not_block_the_remaining_attachment_checks(invoke, monkeypatch):
    src = "hira_review_guides"
    feed = next(collect.feeds(src, ""))
    listing = "".join(
        f"""<tr><td class="col-tit">
        <a onclick="viewInsuAdtCrtr('20240201','1','{i:04d}','1')">guide</a></td>
        <td class="col-date">2024-02-01</td></tr>"""
        for i in range(1, 5)
    )
    protected = b"<DOCUMENTSAFER_0>synthetic"

    def get(url, **_):
        if url.startswith(feed.endpoint):
            return f"""<div id="searchLy"><li class="on">심사사례지침(4)</li></div>
            <p class="total-txt">4건</p><table>{listing}</table>""".encode()
        if "/download.do" in url:
            return protected
        if "mtgMtrRegSno=0004" not in url:
            raise signals._HttpFailure(22, 410, "Gone")
        return detail(
            "guide",
            "2024-02-01",
            "망막",
            """<div class="fileBox"><a class="btn_file" onclick="Header.goDown1('id','guide.hwp')"></a></div>""",
        )

    monkeypatch.setattr(signals, "fetch_bytes", get)
    args = ("--source", src)
    source = invoke("archive", *args)["sources"][src]
    assert source["inventory"] == {"failed": 3, "metadata_only": 2}
    assert source["failures"] == {"http_410": 3} and source["extraction_gaps"] == 1
    manifest = invoke("audit-gaps", *args, "--manifest")
    (receipt,) = [v for v in manifest if v["record"] == "version" and v["sha256"] == digest(protected)]
    assert not receipt["stored"]
    assert "protected_document" in {r["error"] for r in invoke("audit-gaps", *args)["problems"]}


def test_mislabeled_bitmap_and_protected_download_keep_distinct_evidence():
    from oph_changelog.archive import extract

    bmp = b"BM" + (60).to_bytes(4, "little") + bytes(54)
    assert extract.file_type(bmp, "scan.jpg") == "image"
    raw = b"<DOCUMENTSAFER_0>synthetic"
    errors = []
    assert not list(chunks(raw, extract.file_type(raw, "notice.pdf"), errors))
    assert errors == [["documentsafer", "protected_document"]]
    with pytest.raises(ValueError, match="unexpected_attachment_body"):
        extract.file_type(b"<html>blocked</html>", "notice.pdf")


def test_protected_hwpx_is_not_reported_as_a_missing_reader(monkeypatch):
    from oph_changelog.archive import extract

    raw = BytesIO()
    with ZipFile(raw, "w") as bundle:
        bundle.writestr("Contents/section0.xml", "opaque")
        bundle.writestr(
            "META-INF/manifest.xml",
            """
          <manifest><file-entry full-path="Contents/section0.xml">
          <encryption-data/></file-entry></manifest>""",
        )
    monkeypatch.setattr(
        extract.subprocess, "check_output", lambda *_args, **_kwargs: pytest.fail("protected document")
    )
    errors = []
    assert not list(chunks(raw.getvalue(), "hwpx", errors))
    assert errors == [["hwpx", "encrypted_document"]]


def test_device_class_names_in_permit_searches_and_spaced_annexes():
    from oph_changelog.archive.extract import terms

    names = (
        "의료용 입체경",
        "검영기",
        "쉬머 스트립",
        "틈새등 현미경",
        "암슬러 격자 검사 소프트웨어",
        "초자체 흡인 절단기",
    )
    queries = [
        parse_qs(urlsplit(feed.url(1)).query)["itemName"][0] for feed in mfds_feeds("mfds_devices")
    ]
    for name in names:
        assert any(term in name.replace(" ", "") for term in queries)
        assert terms(name)
    assert not terms("임상화학 검사시약")
    for unrelated in ("감염체검사시약", "후두성능검사시스템"):
        assert not any(term in unrelated for term in queries)
    assert any(f.params.get("eeDocData") == "사시" for f in mfds_feeds("mfds_drugs"))


def test_korean_homographs_in_billing_codes_and_regulations():
    from oph_changelog.archive.extract import terms

    assert not terms(
        "육안검사 투약시 계약시 제약시메티딘 에파비렌즈 사시투주맙 수산동물 일산동구 시체검안서 보안검색"
    )
    assert set(terms("안검하수 굴절부등약시 무산동 촬영 사시수술 콘택트렌즈 검안경")) >= {
        "안검",
        "약시",
        "산동",
        "사시",
        "렌즈",
        "검안",
    }
    assert "안검" in terms("육안검사 및 안검 병변")


def test_changed_clinical_terms_reuse_indexed_cells_without_rewriting_evidence(invoke, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "test.xlsx").write_bytes(workbook("육안검사"))
    (cache / "test.xlsx.url").write_text(
        "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=1&seq=1"
    )
    args = ("--offline", "--source", "mohw_notices")
    invoke("archive", *args, "--cache-dir", str(cache))
    with open_archive(tmp_path / "local", write=True) as store, store.db:
        store.db.execute("""UPDATE objects SET matches='["안검"]',term_revision='previous'""")
        # A posting also records the original detector result in its metadata.
        store.db.execute(
            """UPDATE inventory SET meta='{"matches":["안검"],"preview_matches":["안검"]}'"""
        )
    first = invoke("audit-gaps", "--manifest")
    assert invoke("audit-gaps")["candidates"]
    replay = invoke("archive", *args)
    assert not replay["requests"] and not replay["versions_added"]
    assert not invoke("audit-gaps")["candidates"]
    assert invoke("audit-gaps", "--manifest") == first
    assert invoke("audit-gaps", "--search", "육안검사")["search_hits"][0]["cells"] == ["의원!A1"]


def test_ministry_signal_only_in_an_unlabeled_annex(invoke, monkeypatch):
    src = "mohw_notices"
    feed = next(collect.feeds(src, ""))
    first, second = (at(MOHW, act="view", list_no=n) for n in (12, 13))
    file = "https://www.mohw.go.kr/boardDownload.es?bid=0026&list_no=12&seq=1"
    pages = {
        feed.url(1): ministry_list(12, 13).decode().replace("치료재료 급여", "운영지침 개정", 1).encode(),
        first: ministry_post("2020-10", "운영지침 개정", f'<a href="{file}">별첨.xlsx</a>'),
        second: ministry_post("2020-11", "치료재료 급여", "합성"),
        file: workbook("합성", "녹내장"),
    }
    monkeypatch.setattr(signals, "fetch_bytes", lambda url, **_: pages.pop(url))
    args = ("--source", src)
    first_run = invoke("archive", *args, "--max-documents", "1")
    assert second not in pages and first in pages and first_run["outcome"] == "coverage_gap"
    assert invoke("archive", *args)["outcome"] == "updated"
    assert not pages
    assert {x["url"] for x in invoke("audit-gaps", *args)["candidates"]} == {first, file}


def test_small_batches_reach_other_permits_before_supplemental_files(invoke, monkeypatch, tmp_path):
    src = "mfds_devices"
    feed = next(mfds_feeds(src))
    monkeypatch.setattr(collect, "feeds", lambda *_: [feed])
    rows = []
    for seq in ("90", "91", "92"):
        cols = [""] * 27
        cols[2] = f'<a data-meddevseq="{seq}" data-typename="ocular">안과</a>'
        cols[3], cols[10], cols[11] = f"허가{seq}", "2020-03-01", seq
        if seq == "90":
            cols[5], cols[7] = "정상", "A77010.01"
        rows.append(f'<tr id="itemTr_{seq}">' + "".join(f"<td>{c}</td>" for c in cols) + "</tr>")
    seen = []

    def fetch(url, **kw):
        if url == feed.url(1):
            return ('<p class="page">3건</p><table>' + "".join(rows) + "</table>").encode()
        if url.endswith("/search/data/item"):
            seq = kw["post_json"]["meddevItemSeq"]
            seen.append(seq)
            return json.dumps(
                {
                    "mebItemInfo": {
                        "meddevItemSeq": seq,
                        "meddevItemNo": f"허가{seq}",
                        "permitDate": "2020-03-01",
                    },
                    "mebEdmsFileList": [
                        {
                            "OPEN_YN": "Y",
                            "FILE_NAME": "설명",
                            "FILE_BASIS_NO": seq,
                            "FILE_MNG_NO": 1,
                            "FILE_SNO": 1,
                            "ATCH_FILE_CODE": "A08" if seq == "91" else "A05",
                        }
                    ],
                }
            ).encode()
        seen.append("file")
        return pdf()

    monkeypatch.setattr(signals, "fetch_bytes", fetch)
    args = ("--source", src, "--max-documents", "1")
    assert invoke("archive", *args)["outcome"] == "coverage_gap"
    # The remaining queue can take several days. Continuing today's download
    # must not claim to have rechecked the registry after the date changes.
    yesterday = "2024-01-01T05:00:00+00:00"
    with open_archive(tmp_path / "local", write=True) as store, store.db:
        store.db.execute("UPDATE scans SET checked_at=?", (yesterday,))
    for outcome in ["coverage_gap"] * 4 + ["queue_only"]:
        result = invoke("archive", *args, "--max-pages", "0")
        assert result["outcome"] == outcome and sum(result["requests"].values()) == 1
        assert result["sources"][src]["partitions"][0]["checked_at"] == yesterday
    # Clinical permits, warnings and use instructions precede routine eyewear.
    assert seen == ["91", "92", "file", "file", "90", "file"]
    assert invoke("archive", *args, "--max-pages", "0")["requests"] == {}
    assert invoke("archive", *args)["outcome"] == "no_change"


def test_hira_fee_and_criteria_books_are_reconcilable_without_mirroring_casebooks():
    from oph_changelog.archive.cache import source_for

    url = HIRA + "/ebooksc/example.pdf"
    name = Path("book.pdf")
    for role in ("operational_fee_table", "guideline_summary"):
        assert source_for(url, {"artifact_role": role}, name) == "hira_criteria"
    assert source_for(url, {"artifact_role": "case_decision"}, name) in collect.RESTRICTED
    assert source_for(url, {"license_class": "kogl_4_link_only"}, name) in collect.RESTRICTED
    assert source_for(url, {}, name) is None
