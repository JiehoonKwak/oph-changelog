"""Run the same assertions on synthetic CI fixtures and locally cached public pages."""

from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from oph_changelog.parsers.hira_html import (
    attachment_version,
    parse_dme_case,
    parse_mfds_review,
    parse_notice,
)

TESTS = Path(__file__).resolve().parents[1]
FIXTURES = TESTS / "fixtures/html"
PROBES = TESTS.parent / "synced/raw-cache/probes"


def pages(*names):
    return pytest.mark.parametrize(
        "folder",
        [FIXTURES]
        + ([PROBES] if all((PROBES / name).exists() for name in names) else []),
        ids=lambda folder: folder.name,
    )


DRG_NOTICE = "hira_2026_261_drg.html"
DRG_FILES = "hira_2026_12_28_drg_zip.html"
DRUG_NOTICE = "hira_2026_222_notice.html"
DRUG_POPUP = "hira_2026_222_popup.html"
REVISIONS = "hira_2024_235_notice.html"
CASE = "hira_2024_08_30_case.html"
MFDS = "mfds_eylea_8mg_rvo.html"


@pytest.mark.raw_cache
@pages(DRG_NOTICE, DRG_FILES)
def test_followup_does_not_change_the_issue_date(folder):
    notice = parse_notice((folder / DRG_NOTICE).read_bytes())
    fees = parse_notice((folder / DRG_FILES).read_bytes())
    assert notice.event_id == fees.event_id == "mohw-notice-2026-261"
    assert notice.issued_at == notice.posted_at == date(2026, 12, 17)
    assert fees.issued_at is None and fees.posted_at == date(2026, 12, 28)
    assert notice.effective_from == fees.effective_from == date(2027, 1, 1)
    (file,) = fees.attachments
    assert file.filename == "일자별수가(2027.01.01.기준).zip"
    assert file.url == (
        "https://www.hira.or.kr/bbs/bbsCDownLoad.do?"
        "apndNo=1&apndBrdBltNo=12448&apndBrdTyNo=2&apndBltNo=157"
    )


def test_conflicting_references_need_review():
    page = (
        (FIXTURES / DRG_FILES)
        .read_text()
        .replace("관련근거", "관련근거 고시 제2026-222호")
    )
    with pytest.raises(ValueError, match="unambiguous"):
        parse_notice(page)


@pytest.mark.raw_cache
@pages(DRUG_NOTICE, DRUG_POPUP)
def test_notice_and_popup_different_prior_references(folder):
    notice = parse_notice((folder / DRUG_NOTICE).read_bytes())
    popup = parse_notice((folder / DRUG_POPUP).read_bytes())
    assert notice.event_id == popup.event_id == "mohw-notice-2026-222"
    assert notice.issued_at == date(2026, 10, 29)
    assert notice.effective_from == popup.effective_from == date(2026, 11, 1)
    (file,) = popup.attachments
    assert parse_qs(urlsplit(file.url).query)["fnm"] == [
        "고시 제2026-222호 Aflibercept 주사제.hwp"
    ]


@pytest.mark.raw_cache
@pages(REVISIONS)
def test_revisions_are_per_attachment(folder):
    notice = parse_notice((folder / REVISIONS).read_bytes())
    assert notice.event_id == "mohw-notice-2024-235"
    assert notice.issued_at == date(2024, 11, 22)
    assert notice.posted_at == date(2024, 11, 25)
    assert notice.effective_from == date(2024, 12, 1)
    files = {
        parse_qs(urlsplit(a.url).query)["apndNo"][0]: a for a in notice.attachments
    }
    assert "히알루론산" in files["5"].filename
    assert [files[key].version for key in ("5", "11", "7")] == [1, 2, 3]
    assert attachment_version("별지. 신설 및 변경 급여기준(재재수정).hwpx") == 4
    assert attachment_version("일부개정(2022-41호)_목록표 정정.xlsx") == 2
    assert attachment_version("인공수정체 급여기준.hwpx") == 1


@pytest.mark.raw_cache
@pages(CASE)
def test_dme_case_specific_denials_and_dates(folder):
    review = parse_dme_case((folder / CASE).read_bytes())
    assert review.cited_event_id == "mohw-notice-2022-111"
    assert review.posted_at == date(2024, 8, 30)
    assert review.decided_at == date(2024, 7, 23)
    first, second = review.decisions
    assert first.claim_code == second.claim_code == "641105781"
    assert first.diagnoses == ("H3588", "E1433")
    assert second.diagnoses == ("H360", "E1432")
    assert first.treated_at == date(2022, 3, 31)
    assert review.cited_effective_from == date(2022, 5, 1)
    assert second.treated_at == date(2022, 8, 19)
    assert (review.threshold_um, first.crt_um, second.crt_um) == (300, 600, 725)
    assert first.outcome == second.outcome == "denied"
    assert (first.reason, first.hba1c_pct) == ("high_hba1c", 12.3)
    assert (second.reason, second.hba1c_pct) == ("severe_macular_atrophy", None)


@pytest.mark.raw_cache
@pages(MFDS)
def test_mfds_review_links_a_specific_product(folder):
    report = parse_mfds_review((folder / MFDS).read_bytes())
    assert report.event_id == "mfds-review-20260000172"
    assert "8밀리그램" in report.products["202502246"]
    assert "망막정맥폐쇄성" in report.filenames[0]
