"""Deterministic candidate signal fetcher, clause diff helper, and notice parser entrypoint.

Separates deterministic upstream retrieval/parsing from clinical editorial curation.
Never mirrors copyrighted or KOGL Type 4 source bodies into tracked Git; every signal carries its
upstream license policy and whether full-text archiving belongs in a separate private overlay.
"""

from __future__ import annotations

import difflib
import hashlib
import http.client
import json
import math
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from itertools import count
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .catalog import read_hira_fee_codes
from .parsers.hira_drg_xlsx import parse_drg_xlsx, parse_drg_zip
from .parsers.hira_html import parse_case_index, parse_dme_case, parse_mfds_review
from .parsers.hira_html import parse_notice as parse_hira_html_notice
from .parsers.hira_hwp import parse_drug_zip, parse_hwp

COLLECTOR_AGENT = "oph-changelog-collector/0.2"

OPHTHO_KO_KEYWORDS = (
    "안과",
    "망막",
    "황반",
    "맥락막",
    "유리체",
    "안구내",
    "백내장",
    "인공수정체",
    "수정체",
    "콘택트렌즈",
    "녹내장",
    "안압",
    "각막",
    "결막",
    "안구건조",
    "사시",
    "약시",
    "안검하수",
    "누낭세척",
    "포도막",
    "시신경",
    "애플리버셉트",
    "아플리버셉트",
    "라니비주맙",
    "파리시맙",
    "브롤루시주맙",
    "베바시주맙",
    "아일리아",
    "루센티스",
    "바비스모",
    "에이베리스",
    "타플루프로스트",
    "타프콤",
    "타플로탄",
    "오미데네팍",
    "네타르수딜",
    "로프레사",
    "테프로투무맙",
    "시력교정",
    "안내염",
    "S5070",
    "C05100",
    "C05101",
    "H00",
    "H35",
    "H40",
)

OPHTHO_EN_KEYWORDS = (
    "ophthalm",
    "intravitreal",
    "retina",
    "macula",
    "choroid",
    "glaucoma",
    "preserflo",
    "microshunt",
    "hydrus",
    "cataract",
    "intraocular",
    "cornea",
    "uveitis",
    "optic neuritis",
    "optic neuropath",
    "naion",
    "ocular",
    "eye condition",
    "eye drops",
    "eye ointment",
    "dry eye",
    "vision loss",
    "vitreous",
    "contact lens",
    "tafluprost",
    "omidenepag",
    "netarsudil",
    "aflibercept",
    "ranibizumab",
    "faricimab",
    "brolucizumab",
    "teprotumumab",
    "pegcetacoplan",
    "avacincaptad",
    "eylea",
    "vabysmo",
)

# High-signal Tier-1 PubMed query (explicitly excludes low-impact local journals such as KJO/JKOS)
PUBMED_TIER1_QUERY = (
    '('
    '("Ophthalmology"[ta] OR "JAMA Ophthalmol"[ta] OR "Am J Ophthalmol"[ta] OR '
    '"Retina"[ta] OR "Br J Ophthalmol"[ta] OR "Ophthalmol Retina"[ta] OR '
    '"Ophthalmol Glaucoma"[ta] OR "Prog Retin Eye Res"[ta] OR '
    '"J Cataract Refract Surg"[ta] OR "Cornea"[ta] OR "J AAPOS"[ta] OR '
    '"J Neuroophthalmol"[ta] OR "Ophthalmic Plast Reconstr Surg"[ta]) '
    'AND ("Practice Guideline"[pt] OR "Guideline"[pt] OR "Randomized Controlled Trial"[pt] '
    'OR "Meta-Analysis"[pt] OR "Preferred Practice Pattern"[ti] OR "guideline*"[ti] '
    'OR "consensus"[ti] OR "DRCR"[tiab] OR "PEDIG"[tiab] OR "EURETINA"[tiab] '
    'OR "ESCRS"[tiab] OR "TFOS"[tiab])'
    ') OR ('
    '("N Engl J Med"[ta] OR "Lancet"[ta] OR "JAMA"[ta] OR "BMJ"[ta] OR '
    '"Lancet Neurol"[ta] OR "Neurology"[ta] OR "J Neurol Neurosurg Psychiatry"[ta] OR '
    '"Ann Rheum Dis"[ta] OR "Arthritis Care Res"[ta] OR "ESMO Open"[ta] OR '
    '"Eur J Endocrinol"[ta] OR "Cochrane Database Syst Rev"[ta]) '
    'AND ("Eye Diseases"[MeSH] OR "Ophthalmologic Surgical Procedures"[MeSH] OR '
    '"Optic Nerve Diseases"[MeSH] OR "Graves Ophthalmopathy"[MeSH] OR '
    '"Uveal Neoplasms"[MeSH] OR "Retinoblastoma"[MeSH] OR "Pseudotumor Cerebri"[MeSH]) '
    'AND ("Practice Guideline"[pt] OR "Guideline"[pt] OR "Randomized Controlled Trial"[pt] '
    'OR "Systematic Review"[pt] OR "Meta-Analysis"[pt] OR "consensus"[ti] OR "guideline*"[ti])'
    ')'
)


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    name_ko: str
    category: str
    url: str
    license_class: str
    private_fulltext_only: bool
    requires_env: str | None = None
    notes: str = ""
    required: bool = True
    freshness_source_id: str | None = None


DEFAULT_OVERLAP_DAYS = 2
DEFAULT_MAX_PAGES = 10
RECEIPT_SCHEMA_VERSION = 1
KST = ZoneInfo("Asia/Seoul")
NHIS_COPAY_NOTICES_URL = "https://www.nhis.or.kr/nhis/together/wbhaea01000m01.do"
FDA_DEVICE_RECALLS_EARLY_ALERTS_URL = (
    "https://www.fda.gov/medical-devices/medical-device-safety/"
    "medical-device-recalls-and-early-alerts"
)
FDA_DEVICE_SAFETY_COMMUNICATIONS_URL = (
    "https://www.fda.gov/medical-devices/medical-device-safety/safety-communications"
)
FDA_DRUG_SAFETY_COMMUNICATIONS_URL = (
    "https://www.fda.gov/drugs/drug-safety-and-availability/drug-safety-communications"
)
FDA_MEDWATCH_RSS_URL = (
    "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/medwatch/rss.xml"
)
MFDS_DEVICE_RECALL_VIEW_URL = "https://emedi.mfds.go.kr/recall/view/MNU20278"
MFDS_DEVICE_RECALL_PAGE_SIZE = 500
MFDS_DEVICE_RECALL_MAX_PAGES = 40


SOURCE_REGISTRY: dict[str, SourceSpec] = {
    "hira_drug_price_api": SourceSpec(
        "hira_drug_price_api",
        "심평원 약제급여목록(약가기준정보 OpenAPI)",
        "kr_pricing",
        "https://apis.data.go.kr/B551182/dgamtCrtrInfoService1.2/getDgamtList",
        "kogl_1",
        False,
        "DATA_GO_KR_KEY",
        "망막 주사제와 녹내장 점안제의 적용 시작일, 급여·삭제 구분과 급여 품목의 공개 상한금액을 수집. 약가유연계약의 공개 표시가로 마진 추정 금지",
        required=True,
        freshness_source_id="hira",
    ),
    "hira_fee_api": SourceSpec(
        "hira_fee_api",
        "심평원 비포괄 행위수가(수가기준정보 OpenAPI)",
        "kr_fee",
        "https://apis.data.go.kr/B551182/mdfeeCrtrInfoService/getDiagnossMdfeeList",
        "kogl_1",
        False,
        "DATA_GO_KR_KEY",
        "망막 수술·레이저·눈물길 수술·OCT/FA·전기생리검사 등 기본코드와 항체검사 전문의 판독 수가코드의 적용 시작일과 급여 구분. API의 상대가치점수는 고시 및 수가파일과 대조할 후보값",
        required=True,
        freshness_source_id="hira",
    ),
    "hira_material_api": SourceSpec(
        "hira_material_api",
        "심평원 치료재료 상한금액표(치료재료정보 OpenAPI)",
        "kr_material",
        "https://apis.data.go.kr/B551182/mcatInfoService1.2/getPaymentNonPaymentList1.2",
        "kogl_1",
        False,
        "DATA_GO_KR_KEY",
        "인공수정체·녹내장 스텐트·누관스텐트·안구내 흡인용 소프트팁의 코드, 급여 구분과 급여 품목의 단위당 상한금액. 적용일 미제공",
        required=True,
        freshness_source_id="hira",
    ),
    "hira_drug_committee": SourceSpec(
        "hira_drug_committee",
        "심평원 약제급여평가위원회(약평위) 심의결과",
        "kr_pipeline",
        "https://www.hira.or.kr/bbsDummy.do?pgmid=HIRAA030014040000",
        "proprietary_metadata_only",
        True,
        None,
        "고시 전 급여적정성·조건부 약가 수용 여부 선행 신호",
        required=True,
        freshness_source_id="hira",
    ),
    "hira_case_reviews": SourceSpec(
        "hira_case_reviews",
        "심평원 심의사례공개",
        "kr_coverage",
        "https://www.hira.or.kr/rc/insu/insuadtcrtr/InsuAdtCrtrList.do?pgmid=HIRAA030069000410",
        "kogl_4_link_only",
        True,
        notes="공개일 기준 제목 검색. 인정 여부와 심의 사유는 원문에서 확인",
        required=True,
        freshness_source_id="hira",
    ),
    "hira_notices": SourceSpec(
        "hira_notices",
        "심평원 공지사항(수가파일·Q&A·선별집중심사)",
        "kr_coverage",
        "https://www.hira.or.kr/bbsDummy.do?pgmid=HIRAA020002000100",
        "copyright_exempt_kr_law",
        False,
        None,
        "DRG 일자별 수가 ZIP, 행위수가파일, 연말 선별집중심사 대상항목",
        required=True,
        freshness_source_id="hira",
    ),
    "mohw_health_policy_committee": SourceSpec(
        "mohw_health_policy_committee",
        "보건복지부 건강보험정책심의위원회(건정심) 의결",
        "kr_pipeline",
        "https://www.mohw.go.kr/board.es?act=list&bid=0045&cg_code=&list_depth=1&list_no=355787&mid=a10107010000&tag=",
        "kogl_4_link_only",
        True,
        None,
        "공공누리 제4유형 — 공개 저장소는 구조화 의결 사실·링크만, PDF 원문은 개인 오버레이",
        required=True,
        freshness_source_id="mohw",
    ),
    "moleg_prenotice": SourceSpec(
        "moleg_prenotice",
        "국민참여입법센터 부처 행정예고",
        "kr_prenotice",
        "https://opinion.lawmaking.go.kr/gcom/admpp",
        "copyright_exempt_kr_law",
        False,
        None,
        "공고번호 → 최종 고시번호 매핑 대상; 시행 전 변경 예고",
        required=True,
        freshness_source_id="mohw",
    ),
    "law_admrul_api": SourceSpec(
        "law_admrul_api",
        "법제처 국가법령정보 행정규칙 OpenAPI",
        "kr_law",
        "https://www.law.go.kr/DRF/lawSearch.do",
        "copyright_exempt_kr_law",
        False,
        "MOLEG_OC",
        "복지부·식약처 행정규칙(고시) 개정 이력 및 신구법 비교",
        required=True,
        freshness_source_id="law_go_kr",
    ),
    "law_prec_api": SourceSpec(
        "law_prec_api",
        "법제처 국가법령정보 판례 OpenAPI (대법원·주요 하급심)",
        "kr_court",
        "https://www.law.go.kr/DRF/lawSearch.do",
        "copyright_exempt_kr_law",
        False,
        "MOLEG_OC",
        "본문 검색(search=2)으로 안과 실손·의료과실·설명의무·행정처분·형사 판례를 수집하고 (법원명, 사건번호) 기준 중복 제거",
        required=True,
        freshness_source_id="law_go_kr",
    ),
    "scourt_major_rulings": SourceSpec(
        "scourt_major_rulings",
        "대한민국 법원 전국법원 주요판결 (고등·지방법원)",
        "kr_court",
        "https://www.scourt.go.kr/portal/dcboard/DcNewsListAction.work?gubun=44",
        "copyright_exempt_kr_law",
        False,
        None,
        "국가법령정보센터 미등재 하급심 민사·형사·행정 주요판결 보완 수집; (법원명, 사건번호) 기준 중복 제거",
        required=True,
        freshness_source_id="law_go_kr",
    ),
    "mfds_safety_api": SourceSpec(
        "mfds_safety_api",
        "식약처 의약품 안전성서한(OpenAPI/RSS)",
        "kr_safety",
        "https://apis.data.go.kr/1471000/DrugSafeLetterService02/getDrugSafeLetterList02",
        "cc0",
        False,
        "DATA_GO_KR_KEY",
        "미설정 시 MFDS 안전성서한 RSS 자동 폴백",
        required=True,
        freshness_source_id="mfds",
    ),
    "mfds_drug_recall_api": SourceSpec(
        "mfds_drug_recall_api",
        "식약처 의약품 회수·판매중지(OpenAPI)",
        "kr_safety",
        "https://apis.data.go.kr/1471000/MdcinRtrvlSleStpgeInfoService05/getMdcinRtrvlSleStpgeEtcItem05",
        "cc0",
        False,
        "DATA_GO_KR_KEY",
        "점안제·유리체강내 프리필드 시린지 오염·회수 감지",
        required=True,
        freshness_source_id="mfds",
    ),
    "mfds_device_recall_api": SourceSpec(
        "mfds_device_recall_api",
        "식약처 의료기기 회수·판매중지(품목 OpenAPI)",
        "kr_safety",
        "https://apis.data.go.kr/1471000/MdlpRtrvlSleStpgeInfoService04/getItemNameList04",
        "cc0",
        False,
        "DATA_GO_KR_KEY",
        "공공데이터포털 15056785(getItemNameList04) 전체 레지스트리 스캔(numOfRows=500)으로 신규 회수 및 과거 접수건 제자리 상태변경까지 수집; API 보고완료는 공고 종료와 다르며 getSerialNumList04는 dept_receipt_no 필터를 제공하지 않으므로 진행여부·제조번호(로트) 대조는 연결된 의료기기안심책방(emedi.mfds.go.kr) 상세 공고에서 확인",
        required=True,
        freshness_source_id="mfds",
    ),
    "neca_nhta": SourceSpec(
        "neca_nhta",
        "NECA 신의료기술·혁신의료기술 평가결과",
        "kr_device_hta",
        "https://nhta.neca.re.kr/nhta/notice/nhtaU0401L.ecg?boardno=all",
        "proprietary_metadata_only",
        True,
        None,
        "AI 안저 SaMD·소아근시 DTx·신장비 합법 비급여 vs 임의비급여 경계",
        required=False,
    ),
    "mfds_devices": SourceSpec(
        "mfds_devices",
        "식약처 의료기기안심책방 품목별 허가정보",
        "kr_device_approval",
        "https://emedi.mfds.go.kr/search/data/MNU20237",
        "proprietary_metadata_only",
        True,
        None,
        "품목허가번호·사용목적·취하 여부 대조",
        required=False,
        freshness_source_id="mfds_devices",
    ),
    "nhis_noncovered": SourceSpec(
        "nhis_noncovered",
        "건보공단 비급여 정보 포털 항목별 가격 정보",
        "kr_coverage",
        "https://www.nhis.or.kr/nbinfo/wbhfaa06200m28.do?articleNo=11013072&mode=view",
        "proprietary_metadata_only",
        True,
        None,
        "굴절교정렌즈 비급여 공개 코드와 제품명 대조",
        required=False,
        freshness_source_id="nhis_noncovered",
    ),
    "nhis_copay": SourceSpec(
        "nhis_copay",
        "건보공단 본인일부부담금 산정특례 기준(희귀안질환)",
        "kr_coverage",
        "https://www.nhis.or.kr/lm/lmxsrv/law/lawFullContent.do?SEQ=45",
        "copyright_exempt_kr_law",
        False,
        None,
        "희귀안질환 등록기준·필수검사조합 공고(건보공단 새소식) 및 산정특례 본인부담률 변동",
        required=True,
        freshness_source_id="nhis_copay",
    ),
    "fss_dispute": SourceSpec(
        "fss_dispute",
        "금융감독원 실손보험 분쟁조정사례",
        "kr_dispute",
        "https://fss.or.kr/fss/job/fncCnflCase/list.do?menuNo=200516",
        "proprietary_metadata_only",
        True,
        None,
        "다초점 IOL·비급여 시술 실손 불인정 기준; 원문 HWP는 개인 오버레이",
        required=True,
        freshness_source_id="fss_dispute",
    ),
    "kmedi_dispute": SourceSpec(
        "kmedi_dispute",
        "한국의료분쟁조정중재원 안과 조정·감정 사례",
        "kr_dispute",
        "https://www.k-medi.or.kr/web/lay1/program/S1T118C291/dispute/list.do",
        "proprietary_metadata_only",
        True,
        None,
        "안과는 웹 테이블 '기타 진료과'에 혼재하므로 안과 키워드 필터 필수",
        required=True,
        freshness_source_id="kmedi_dispute",
    ),
    "kca_dispute": SourceSpec(
        "kca_dispute",
        "한국소비자원 분쟁조정 결정 사례",
        "kr_dispute",
        "https://www.kca.go.kr/odr/cm/in/exmplBjItem.do",
        "proprietary_metadata_only",
        True,
        required=True,
        freshness_source_id="kca_dispute",
    ),
    "openfda_drugs": SourceSpec(
        "openfda_drugs",
        "FDA Drugs@FDA & Labeling (Ophthalmic/Intravitreal)",
        "intl_regulatory",
        "https://api.fda.gov/drug/drugsfda.json",
        "cc0",
        False,
        None,
        "미국 FDA 안과 신약·적응증·라벨 변경 일간 JSON",
        required=True,
    ),
    "fda_medwatch": SourceSpec(
        "fda_medwatch",
        "FDA 안전성 정보(의료기기 Early Alert·리콜·안전성 서한·MedWatch RSS)",
        "intl_safety",
        FDA_MEDWATCH_RSS_URL,
        "cc0",
        False,
        None,
        "의료기기 리콜·Early Alert 표와 의료기기·의약품 안전성 서한 표를 공식 기본 소스로 수집(Early Alert/Recall Confirmed 보존); MedWatch RSS(최근 ~20건)는 표 외 항목 탐색 보조 전용이며 전체 완전성을 보장하지 않음",
        required=True,
    ),
    "ema_medicines": SourceSpec(
        "ema_medicines",
        "EMA Centrally Authorised Medicines JSON (ATC S01)",
        "intl_regulatory",
        "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json",
        "cc_by",
        False,
        None,
        "유럽 EMA 안과용제(S01) 1일 2회 구조화 JSON (출처표시 필수)",
        required=True,
    ),
    "ajcc": SourceSpec(
        "ajcc",
        "AJCC 암 병기 체계 개정",
        "intl_evidence",
        "https://www.facs.org/quality-programs/cancer-programs/american-joint-committee-on-cancer/version-9/",
        "proprietary_metadata_only",
        True,
        required=False,
        freshness_source_id="ajcc",
    ),
    "uicc": SourceSpec(
        "uicc",
        "UICC TNM 병기 체계 개정",
        "intl_evidence",
        "https://www.uicc.org/resources/tnm/publications-resources",
        "proprietary_metadata_only",
        True,
        required=False,
        freshness_source_id="uicc",
    ),
    "pubmed_tier1": SourceSpec(
        "pubmed_tier1",
        "PubMed Tier-1 안과·종합의학·Cochrane 가이드라인/RCT",
        "intl_evidence",
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        "proprietary_metadata_only",
        True,
        None,
        "KJO/한안지 제외; 상위 안과·종합지 RCT/가이드라인/메타분석 메타데이터만",
        required=True,
        freshness_source_id="pubmed",
    ),
}


@dataclass
class _SourceOutcome:
    mode: str = "page_links"
    pages_fetched: int = 1
    rows_scanned: int = 0
    oldest_seen_date: str | None = None
    newest_seen_date: str | None = None
    cursor_after: dict[str, Any] | None = None
    partitions_total: int = 1
    partitions_succeeded: int = 1
    succeeded_partitions: list[str] = field(default_factory=list)
    failed_partitions: list[str] = field(default_factory=list)
    partial_by_partition: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    fda_url_to_cid: dict[str, str] = field(default_factory=dict)
    fda_rss_updates: dict[str, dict[str, str]] = field(default_factory=dict)
    baseline_seen: dict[str, str] = field(default_factory=dict)
    coverage_complete: bool = True
    coverage_gap: str | None = None
    error: str | None = None


def _record_date_bounds(outcome: _SourceOutcome, d: date | None) -> None:
    if d is None:
        return
    iso = d.isoformat()
    if outcome.oldest_seen_date is None or iso < outcome.oldest_seen_date:
        outcome.oldest_seen_date = iso
    if outcome.newest_seen_date is None or iso > outcome.newest_seen_date:
        outcome.newest_seen_date = iso


_FLEX_DATE_RE = re.compile(r"(?<!\d)(20\d{2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})(?!\d)")


def _extract_first_date(text: str) -> date | None:
    m = _FLEX_DATE_RE.search(text or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _env(name: str) -> str | None:
    """Resolve optional API key from process env, falling back to ~/.env without printing values."""
    if val := os.environ.get(name, "").strip():
        return val
    dotenv = Path.home() / ".env"
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == name and v.strip():
                    return v.strip().strip('"').strip("'")
    return None


class _HttpFailure(RuntimeError):
    def __init__(self, rc: int, status: int, body: str):
        # Curl diagnostics and error bodies can contain API keys. Report codes only.
        super().__init__(f"HTTP fetch failed (rc={rc}, status={status})")
        self.status = status
        self.body = body


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise _HttpFailure(1, 0, "")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and req.get_method() == "HEAD":
            redirected.method = "HEAD"
        return redirected


_FDA_HTTPS_OPENER = urllib.request.build_opener(_HttpsOnlyRedirectHandler)


def _fetch_bytes_urllib(url: str, *, timeout: float = 20.0) -> bytes:
    """Fetch HTTPS bytes with Python OpenSSL + honest collector headers (needed for www.fda.gov Akamai)."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise _HttpFailure(1, 0, "")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": COLLECTOR_AGENT,
            "Accept": "*/*",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    )
    try:
        with _FDA_HTTPS_OPENER.open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            body = ""
        raise _HttpFailure(22, int(exc.code or 0), body) from None
    except TimeoutError:
        raise _HttpFailure(28, 0, "") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _HttpFailure(28, 0, "") from None
        raise _HttpFailure(56, 0, "") from None
    except (http.client.HTTPException, OSError):
        raise _HttpFailure(56, 0, "") from None


def fetch_bytes(
    url: str,
    *,
    timeout: float = 20.0,
    post_json: dict | None = None,
    referer: str | None = None,
) -> bytes:
    """Use system TLS trust and preserve the original bytes for attachment digests."""
    if (
        post_json is None
        and referer is None
        and urllib.parse.urlsplit(url).hostname == "www.fda.gov"
    ):
        return _fetch_bytes_urllib(url, timeout=timeout)
    config = f"url = {json.dumps(url, ensure_ascii=False)}\n"
    if post_json is not None:
        config += f"json = {json.dumps(json.dumps(post_json))}\n"
    if referer:
        config += f"referer = {json.dumps(referer, ensure_ascii=False)}\n"
    proc = subprocess.run(
        [
            "curl",
            "-q",
            "-g",
            "-sS",
            "-L",
            "--proto",
            "=https",
            "--fail-with-body",
            "--write-out",
            "\n%{http_code}",
            "--connect-timeout",
            "20",
            "--max-time",
            str(timeout),
            "-A",
            COLLECTOR_AGENT,
            "-H",
            "Accept-Language: ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
            "--config",
            "-",
        ],
        # Pass URLs on stdin so credentials stay out of process listings.
        input=config.encode(),
        capture_output=True,
        check=False,
    )
    body, _, status = proc.stdout.rpartition(b"\n")
    if proc.returncode:
        raise _HttpFailure(
            proc.returncode, int(status or 0), body.decode(errors="replace")
        )
    return body


def _http_get(url: str, *, timeout: float = 20.0, encoding: str = "utf-8") -> str:
    return (
        fetch_bytes(url, timeout=timeout)
        .decode(encoding, errors="replace" if encoding != "utf-8" else "strict")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def _resolve_fda_redirect_url(url: str, *, timeout: float = 20.0) -> str | None:
    """Resolve an HTTPS-only redirect on www.fda.gov (e.g. Early Alert -> Confirmed Recall slug rename).

    Returns the normalized destination URL on redirect, None when the URL resolves cleanly without
    redirecting (or is outside www.fda.gov HTTPS), and raises _HttpFailure on any HTTP, transport,
    timeout, or HTTPS-downgrade error so callers fail closed instead of dropping tracked updates.
    """
    norm = _normalize_fda_url(url)
    parsed = urllib.parse.urlsplit(norm)
    if parsed.scheme != "https" or parsed.netloc != "www.fda.gov":
        return None
    req = urllib.request.Request(
        norm,
        method="HEAD",
        headers={"User-Agent": COLLECTOR_AGENT, "Accept": "*/*"},
    )
    try:
        with _FDA_HTTPS_OPENER.open(req, timeout=min(timeout, 10.0)) as resp:
            final = _normalize_fda_url(resp.geturl())
            return final if final and final != norm else None
    except _HttpFailure:
        raise
    except urllib.error.HTTPError as exc:
        raise _HttpFailure(22, int(exc.code or 0), "") from None
    except TimeoutError:
        raise _HttpFailure(28, 0, "") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _HttpFailure(28, 0, "") from None
        raise _HttpFailure(56, 0, "") from None
    except (http.client.HTTPException, OSError):
        raise _HttpFailure(56, 0, "") from None


def _matches(text: str, keywords: tuple[str, ...]) -> list[str]:
    # Adjacent syllables in credentials (회계사시험), reagents/timing (검사시약, 검사시),
    # and policy/proposal nouns (사안과, 법안과, 제1안과) are not ophthalmic terms.
    # Require no space before 시약/시 so phrases like '검사 시신경' / '검사 시력교정' remain intact.
    low = re.sub(
        r"사\s*시험|(?:검사|조사|심사)시약|(?:검사|조사|심사)시(?=\s|$|[,.()·])|(?:제?\d+|사|법|방|제|초|대|현|개정|수정)안과",
        "",
        text.lower(),
    )
    return [kw for kw in keywords if kw.lower() in low]


def _fetch_pubmed_tier1(
    since: date,
    timeout: float,
    *,
    outcome: _SourceOutcome | None = None,
    retmax: int = 100,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    mindate = since.strftime("%Y/%m/%d")
    maxdate = datetime.now(KST).date().strftime("%Y/%m/%d")
    esearch_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
        + urllib.parse.urlencode(
            {
                "db": "pubmed",
                "term": PUBMED_TIER1_QUERY,
                "datetype": "edat",
                "mindate": mindate,
                "maxdate": maxdate,
                "retmax": retmax,
                "sort": "pub_date",
                "retmode": "json",
            }
        )
    )
    esearch = json.loads(_http_get(esearch_url, timeout=timeout)).get("esearchresult", {})
    ids = esearch.get("idlist", [])
    total_str = str(esearch.get("count") or len(ids))
    total = int(total_str) if total_str.isdigit() else len(ids)
    meta.rows_scanned = len(ids)
    if total > len(ids):
        meta.coverage_complete = False
        meta.coverage_gap = f"pubmed_tier1 returned {len(ids)}/{total} records (retmax={retmax})"
    if not ids:
        return []
    esum_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?"
        + urllib.parse.urlencode({"db": "pubmed", "id": ",".join(ids), "retmode": "json"})
    )
    summary = json.loads(_http_get(esum_url, timeout=timeout)).get("result", {})
    out = []
    for pmid in ids:
        item = summary.get(pmid) or {}
        pub = item.get("pubdate", "")
        _record_date_bounds(meta, _extract_first_date(pub))
        out.append(
            {
                "source_id": "pubmed_tier1",
                "title": item.get("title", "").strip(),
                "journal": item.get("source", ""),
                "published_at": pub,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "pmid": pmid,
            }
        )
    return out


_FDA_MDY_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[/\-]\s*(\d{1,2})\s*[/\-]\s*(\d{2}|\d{4})(?!\d)")


def _parse_fda_date(raw: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    if iso := _extract_first_date(text):
        return iso
    if m := _FDA_MDY_RE.search(text):
        year_raw = m.group(3)
        year = int(year_raw) + 2000 if len(year_raw) == 2 else int(year_raw)
        try:
            return date(year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    try:
        return parsedate_to_datetime(text).date()
    except (TypeError, ValueError):
        return None


def _classify_fda_lifecycle(status: str, title: str = "") -> str:
    low = (status or "").lower()
    if "early alert" in low:
        return "early_alert"
    if "recall confirmed" in low:
        return "recall_confirmed"
    if "correction" in low:
        return "correction"
    if "safety communication" in low:
        return "safety_communication"
    title_low = (title or "").lower()
    if "early alert" in title_low:
        return "early_alert"
    if "safety communication" in title_low:
        return "safety_communication"
    return ""


def _normalize_fda_url(url: str) -> str:
    parsed = urllib.parse.urlsplit((url or "").strip())
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    if netloc == "www.fda.gov" and scheme == "http":
        scheme = "https"
    path = parsed.path.rstrip("/") or parsed.path
    return urllib.parse.urlunsplit((scheme, netloc, path, parsed.query, ""))


def _parse_fda_table_rows(
    html: str,
    *,
    base_url: str,
    alert_kind: str,
    min_cols: int,
    require_status: bool,
) -> tuple[list[dict[str, Any]], int]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict[str, Any]] = []
    malformed = 0
    base_norm = _normalize_fda_url(base_url)
    for tr in soup.select("table tbody tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        if len(tds) < min_cols:
            malformed += 1
            continue
        a = tds[1].find("a", href=True) or tr.find("a", href=True)
        if a is None:
            malformed += 1
            continue
        raw_href = str(a.get("href") or "").strip()
        if not raw_href or raw_href.startswith("#") or raw_href.lower().startswith("javascript:"):
            malformed += 1
            continue
        resolved_url = _normalize_fda_url(urllib.parse.urljoin(base_url, raw_href))
        if not resolved_url or resolved_url == base_norm:
            malformed += 1
            continue
        date_raw = " ".join(tds[0].get_text(" ", strip=True).split())
        parsed_dt = _parse_fda_date(date_raw)
        title = " ".join(a.get_text(" ", strip=True).split())
        if not title:
            malformed += 1
            continue
        product_area = " ".join(tds[2].get_text(" ", strip=True).split()) if len(tds) >= 3 else ""
        if min_cols >= 3 and not product_area:
            malformed += 1
            continue
        entity_uuid = str(a.get("data-entity-uuid") or "").strip()
        if require_status:
            status = " ".join(tds[3].get_text(" ", strip=True).split())
            if not status:
                malformed += 1
                continue
            row: dict[str, Any] = {
                "source_id": "fda_medwatch",
                "alert_kind": alert_kind,
                "title": title,
                "published_at": parsed_dt.isoformat() if parsed_dt else date_raw,
                "url": resolved_url,
                "product_area": product_area,
                "status": status,
                "lifecycle_stage": _classify_fda_lifecycle(status, title),
            }
        else:
            row = {
                "source_id": "fda_medwatch",
                "alert_kind": alert_kind,
                "title": title,
                "published_at": parsed_dt.isoformat() if parsed_dt else date_raw,
                "url": resolved_url,
                "status": "FDA Safety Communication",
                "lifecycle_stage": "safety_communication",
            }
            if product_area:
                row["product_area"] = product_area
        if entity_uuid:
            row["fda_entity_uuid"] = entity_uuid
        out.append(row)
    return out, malformed


def _parse_fda_medwatch_rss_checked(xml_text: str) -> tuple[list[dict[str, Any]], int]:
    root = ET.fromstring(xml_text)
    out: list[dict[str, Any]] = []
    malformed = 0
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = _normalize_fda_url(item.findtext("link") or "")
        if not title or not link:
            malformed += 1
            continue
        desc = (item.findtext("description") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        parsed_dt = _parse_fda_date(pub_raw)
        lifecycle = _classify_fda_lifecycle("", title)
        row: dict[str, Any] = {
            "source_id": "fda_medwatch",
            "alert_kind": "medwatch_rss",
            "title": title,
            "published_at": parsed_dt.isoformat() if parsed_dt else pub_raw,
            "url": link,
            "_description": desc,
        }
        if lifecycle:
            row["lifecycle_stage"] = lifecycle
            row["status"] = "Early Alert" if lifecycle == "early_alert" else "FDA Safety Communication"
        out.append(row)
    return out, malformed


_FDA_STREAMS: tuple[tuple[str, str, bool], ...] = (
    ("device_recalls_early_alerts", FDA_DEVICE_RECALLS_EARLY_ALERTS_URL, True),
    ("device_safety_communications", FDA_DEVICE_SAFETY_COMMUNICATIONS_URL, True),
    ("drug_safety_communications", FDA_DRUG_SAFETY_COMMUNICATIONS_URL, True),
    ("medwatch_rss", FDA_MEDWATCH_RSS_URL, False),
)


def _fetch_fda_medwatch(
    since: date,
    timeout: float,
    *,
    prev_seen: dict[str, str] | None = None,
    prev_url_to_cid: dict[str, str] | None = None,
    prev_rss_updates: dict[str, dict[str, str]] | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Atomically fetch all 4 correlated FDA streams (3 official tables + MedWatch RSS discovery feed).

    Because RSS descriptions and publication dates correlate with generic-title table rows by canonical URL
    or Drupal entity UUID, all 4 streams are fetched together as a single atomic unit so retries and URL
    slug renames never lose correlation context or emit duplicate stale RSS candidates. Older relevant rows
    below `since` are baselined in `meta.baseline_seen` so future in-place status transitions surface.
    """
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    meta.partitions_total = 1
    meta.partitions_succeeded = 1
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    seen_map = prev_seen or {}

    parsed_by_part: list[tuple[str, bool, list[dict[str, Any]], int]] = []
    url_to_cid: dict[str, str] = {
        _canonical_url_for_id(str(k)): str(v).strip()
        for k, v in (prev_url_to_cid or {}).items()
        if str(k).strip() and str(v).strip()
    }
    table_title_cids: list[tuple[str, str]] = []
    active_table_urls: set[str] = set()
    active_table_cids: set[str] = set()
    rss_titles_by_url: dict[str, set[str]] = {}
    rss_all_urls: set[str] = set()
    failures: list[str] = []
    first_exc: Exception | None = None
    gaps: list[str] = []

    for part_id, url, is_primary_table in _FDA_STREAMS:
        try:
            body = _http_get(url, timeout=timeout)
            meta.pages_fetched += 1
            if part_id == "device_recalls_early_alerts":
                parsed, malformed = _parse_fda_table_rows(
                    body,
                    base_url=url,
                    alert_kind="device_recall_or_early_alert",
                    min_cols=4,
                    require_status=True,
                )
            elif part_id == "device_safety_communications":
                parsed, malformed = _parse_fda_table_rows(
                    body,
                    base_url=url,
                    alert_kind="device_safety_communication",
                    min_cols=3,
                    require_status=False,
                )
            elif part_id == "drug_safety_communications":
                parsed, malformed = _parse_fda_table_rows(
                    body,
                    base_url=url,
                    alert_kind="drug_safety_communication",
                    min_cols=2,
                    require_status=False,
                )
            else:
                parsed, malformed = _parse_fda_medwatch_rss_checked(body)
        except Exception as exc:  # noqa: BLE001 — isolate per-stream failure
            if first_exc is None:
                first_exc = exc
            failures.append(f"{part_id}: {exc}")
            continue

        parsed_by_part.append((part_id, is_primary_table, parsed, malformed))
        for raw_row in parsed:
            canon = _canonical_url_for_id(str(raw_row.get("url") or ""))
            if not canon:
                continue
            title_str = str(raw_row.get("title") or "").strip()
            if part_id == "medwatch_rss":
                rss_all_urls.add(canon)
                if title_str:
                    rss_titles_by_url.setdefault(canon, set()).add(title_str)
            else:
                active_table_urls.add(canon)
                entity_uuid = str(raw_row.get("fda_entity_uuid") or "").strip()
                existing_mapped = url_to_cid.get(canon, "")
                if entity_uuid:
                    row_cid = f"fda_medwatch:uuid:{entity_uuid}"
                elif existing_mapped.startswith("fda_medwatch:uuid:"):
                    row_cid = existing_mapped
                else:
                    row_cid = f"fda_medwatch:{canon}"
                active_table_cids.add(row_cid)
                url_to_cid[canon] = row_cid
                if title_str:
                    table_title_cids.append((" ".join(title_str.lower().split()), row_cid))

    if failures:
        if not parsed_by_part and first_exc is not None:
            raise first_exc
        raise RuntimeError("; ".join(failures[:3]))

    def _resolve_mapped_cid(start_url: str) -> str | None:
        visited: set[str] = set()
        cur = start_url
        while cur not in visited:
            visited.add(cur)
            target = url_to_cid.get(cur)
            if not target:
                return None
            if target.startswith("fda_medwatch:uuid:"):
                return target
            next_url = _canonical_url_for_id(target.removeprefix("fda_medwatch:"))
            if next_url == cur or next_url not in url_to_cid:
                return target
            cur = next_url
        return url_to_cid.get(start_url)

    # Reconcile tracked URL-backed checkpoints and ALL unmapped RSS links (including generic-title
    # entries that may supply the only in-window date for an ophthalmic table row) to current table
    # identities (UUID-backed or URL-only) via HTTPS redirect first, then unambiguous title match.
    tracked_legacy_urls: set[str] = set()
    legacy_titles_by_url: dict[str, set[str]] = {}
    for key in seen_map:
        if key.startswith("fda_medwatch:uuid:"):
            continue
        if parsed_leg := _parse_fda_legacy_key(key):
            old_url, title_prefix = parsed_leg
            tracked_legacy_urls.add(old_url)
            if title_prefix:
                legacy_titles_by_url.setdefault(old_url, set()).add(title_prefix)

    for old_url in sorted(tracked_legacy_urls | rss_all_urls):
        if old_url in active_table_urls:
            continue
        mapped = _resolve_mapped_cid(old_url)
        if mapped and (mapped.startswith("fda_medwatch:uuid:") or mapped in active_table_cids):
            url_to_cid[old_url] = mapped
            continue
        try:
            resolved = _resolve_fda_redirect_url(old_url, timeout=timeout)
        except _HttpFailure as exc:
            resolved = None
            gaps.append(f"redirect lookup failed for {old_url} ({exc})")
        if resolved:
            resolved_canon = _canonical_url_for_id(resolved)
            if resolved_canon in url_to_cid:
                url_to_cid[old_url] = (
                    _resolve_mapped_cid(resolved_canon) or url_to_cid[resolved_canon]
                )
                continue
        candidate_titles = legacy_titles_by_url.get(old_url, set()) | rss_titles_by_url.get(
            old_url, set()
        )
        matched_cids: set[str] = set()
        for raw_t in candidate_titles:
            norm_t = " ".join(raw_t.lower().split())
            if len(norm_t) < 15:
                continue
            for tbl_norm_t, tbl_cid in table_title_cids:
                if tbl_norm_t == norm_t or tbl_norm_t.startswith(norm_t):
                    matched_cids.add(tbl_cid)
        if len(matched_cids) == 1:
            url_to_cid[old_url] = next(iter(matched_cids))

    for mapped_url in list(url_to_cid):
        if collapsed := _resolve_mapped_cid(mapped_url):
            url_to_cid[mapped_url] = collapsed

    meta.fda_url_to_cid = {
        u: cid for u, cid in url_to_cid.items() if cid != f"fda_medwatch:{u}"
    }

    prior_legacy_fps_by_cid: dict[str, set[str]] = {}
    for key, fp in seen_map.items():
        if parsed_leg := _parse_fda_legacy_key(key):
            old_url, _ = parsed_leg
            prior_legacy_fps_by_cid.setdefault(f"fda_medwatch:{old_url}", set()).add(fp)
            if mapped_cid := url_to_cid.get(old_url):
                prior_legacy_fps_by_cid.setdefault(mapped_cid, set()).add(fp)

    rss_context_by_key: dict[str, str] = {}
    rss_date_by_key: dict[str, date] = {}
    rss_latest_by_key: dict[str, tuple[str, str]] = {}
    table_context_by_key: dict[str, str] = {}
    table_date_by_key: dict[str, date] = {}
    for part_id, _is_primary_table, parsed, _malformed in parsed_by_part:
        for raw_row in parsed:
            canon = _canonical_url_for_id(str(raw_row.get("url") or ""))
            if not canon:
                continue
            entity_uuid = str(raw_row.get("fda_entity_uuid") or "").strip()
            entity_key = (
                f"fda_medwatch:uuid:{entity_uuid}"
                if entity_uuid
                else url_to_cid.get(canon, f"fda_medwatch:{canon}")
            )
            ctx = " ".join(
                str(raw_row.get(k) or "") for k in ("title", "product_area", "_description")
            )
            dt_val = _parse_fda_date(str(raw_row.get("published_at") or ""))
            if part_id == "medwatch_rss":
                rss_context_by_key[entity_key] = (
                    f"{rss_context_by_key[entity_key]} {ctx}"
                    if entity_key in rss_context_by_key
                    else ctx
                )
                if dt_val is not None and (
                    entity_key not in rss_date_by_key or dt_val > rss_date_by_key[entity_key]
                ):
                    rss_date_by_key[entity_key] = dt_val
                rss_iso = (
                    dt_val.isoformat()
                    if dt_val is not None
                    else str(raw_row.get("published_at") or "").strip()
                )
                rss_title = str(raw_row.get("title") or "").strip()
                candidate_rss = (rss_iso, rss_title)
                if (
                    entity_key not in rss_latest_by_key
                    or candidate_rss > rss_latest_by_key[entity_key]
                ):
                    rss_latest_by_key[entity_key] = candidate_rss
            else:
                table_context_by_key[entity_key] = (
                    f"{table_context_by_key[entity_key]} {ctx}"
                    if entity_key in table_context_by_key
                    else ctx
                )
                if dt_val is not None and (
                    entity_key not in table_date_by_key or dt_val > table_date_by_key[entity_key]
                ):
                    table_date_by_key[entity_key] = dt_val

    relevant_rows: list[dict[str, Any]] = []
    effective_dt_by_cid: dict[str, date] = {}
    for part_id, is_primary_table, parsed, malformed in parsed_by_part:
        meta.rows_scanned += len(parsed)
        if not parsed:
            gaps.append(f"{part_id} parsed 0 rows (changed markup or blocked response)")
            continue

        dated_rows = 0
        table_oldest: date | None = None

        for raw_row in parsed:
            row_dt = _parse_fda_date(str(raw_row.get("published_at") or ""))
            if row_dt is not None:
                dated_rows += 1
                _record_date_bounds(meta, row_dt)
                if table_oldest is None or row_dt < table_oldest:
                    table_oldest = row_dt

            emitted = {k: v for k, v in raw_row.items() if not k.startswith("_") and v != ""}
            canon = _canonical_url_for_id(str(raw_row.get("url") or ""))
            entity_uuid = str(raw_row.get("fda_entity_uuid") or "").strip()
            mapped_cid = url_to_cid.get(canon, "")
            if not entity_uuid and mapped_cid.startswith("fda_medwatch:uuid:"):
                entity_uuid = mapped_cid.removeprefix("fda_medwatch:uuid:")
            if entity_uuid:
                emitted["fda_entity_uuid"] = entity_uuid
            elif part_id == "medwatch_rss" and mapped_cid.startswith("fda_medwatch:"):
                emitted["url"] = mapped_cid.removeprefix("fda_medwatch:")
            cid = _candidate_identity(emitted)
            already_tracked = (cid in seen_map) or (cid in prior_legacy_fps_by_cid)

            blob_parts = [
                str(raw_row.get(k) or "") for k in ("title", "product_area", "_description")
            ]
            if cid in rss_context_by_key:
                blob_parts.append(rss_context_by_key[cid])
            if cid in table_context_by_key:
                blob_parts.append(table_context_by_key[cid])
            hits = _matches(" ".join(blob_parts), OPHTHO_EN_KEYWORDS)
            # Check previously tracked candidates before keyword/cutoff filtering so lifecycle transitions
            # remain visible even after RSS rollover, URL slug renames, or outside overlap_days.
            if not hits and not already_tracked:
                continue

            dates = [
                d
                for d in (row_dt, rss_date_by_key.get(cid), table_date_by_key.get(cid))
                if d is not None
            ]
            effective_dt = max(dates) if dates else None
            if effective_dt is not None and (
                cid not in effective_dt_by_cid or effective_dt > effective_dt_by_cid[cid]
            ):
                effective_dt_by_cid[cid] = effective_dt
            if hits:
                emitted["matched_keywords"] = hits[:5]
            relevant_rows.append(emitted)

        if malformed:
            gaps.append(f"{part_id} had {malformed} malformed row(s)")
        if dated_rows < len(parsed):
            gaps.append(f"{part_id} unparseable dates ({dated_rows}/{len(parsed)} valid)")
        if is_primary_table and table_oldest is not None and since < table_oldest:
            gaps.append(
                f"{part_id} oldest active row {table_oldest.isoformat()} > cutoff {since.isoformat()}"
            )

    prev_rss_by_cid: dict[str, tuple[str, str]] = {}
    for raw_cid, raw_entry in (prev_rss_updates or {}).items():
        if not isinstance(raw_entry, dict):
            continue
        pair = (
            str(raw_entry.get("published_at") or "").strip(),
            str(raw_entry.get("title") or "").strip(),
        )
        if not pair[0] and not pair[1]:
            continue
        targets = {str(raw_cid)}
        if (parsed_leg := _parse_fda_legacy_key(str(raw_cid))) and (
            mapped_cid := url_to_cid.get(parsed_leg[0])
        ):
            targets.add(mapped_cid)
        for target_cid in targets:
            if target_cid not in prev_rss_by_cid or pair > prev_rss_by_cid[target_cid]:
                prev_rss_by_cid[target_cid] = pair

    deduped = _deduplicate_partition_rows(relevant_rows)
    emitted_rows: list[dict[str, Any]] = []
    for row in deduped:
        cid = _candidate_identity(row)
        if row.get("alert_kind") != "medwatch_rss":
            cur_rss = rss_latest_by_key.get(cid)
            prev_rss = prev_rss_by_cid.get(cid)
            if cur_rss is None:
                effective_rss = prev_rss
            elif (
                prev_rss is None
                or cur_rss[0] > prev_rss[0]
                or (cur_rss[0] == prev_rss[0] and cur_rss[1] != prev_rss[1])
            ):
                effective_rss = cur_rss
            else:
                effective_rss = prev_rss
            if effective_rss is not None:
                meta.fda_rss_updates[cid] = {
                    "published_at": effective_rss[0],
                    "title": effective_rss[1],
                }
                if effective_rss[0]:
                    row["rss_updated_at"] = effective_rss[0]
                if effective_rss[1]:
                    row["rss_update_title"] = effective_rss[1]
        fp = _candidate_fingerprint(row)
        eff_dt = effective_dt_by_cid.get(cid)
        if eff_dt is None or eff_dt >= since:
            emitted_rows.append(row)
            continue
        prior_fp = seen_map.get(cid)
        if prior_fp is not None:
            if prior_fp != fp:
                emitted_rows.append(row)
        elif legacy_fps := prior_legacy_fps_by_cid.get(cid):
            if fp not in legacy_fps:
                emitted_rows.append(row)
            else:
                meta.baseline_seen[cid] = fp
        else:
            meta.baseline_seen[cid] = fp

    if gaps:
        meta.coverage_complete = False
        meta.coverage_gap = "fda_medwatch coverage/schema gap: " + "; ".join(gaps)
    return emitted_rows


def _fetch_openfda_drugs(
    since: date,
    timeout: float,
    *,
    outcome: _SourceOutcome | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    since_str = since.strftime("%Y%m%d")
    today_str = datetime.now(KST).date().strftime("%Y%m%d")
    search = f'(products.route:"OPHTHALMIC"+OR+products.route:"INTRAVITREAL")+AND+submissions.submission_status_date:[{since_str}+TO+{today_str}]'
    url = f"https://api.fda.gov/drug/drugsfda.json?search={search}&limit={limit}"
    try:
        data = json.loads(_http_get(url, timeout=timeout))
    except _HttpFailure as exc:
        if exc.status == 404:
            try:
                error = json.loads(exc.body).get("error", {})
            except json.JSONDecodeError:
                raise exc from None
            if (
                error.get("code") == "NOT_FOUND"
                and error.get("message") == "No matches found!"
            ):
                return []
        raise
    results = data.get("results", [])
    total = int(((data.get("meta") or {}).get("results") or {}).get("total") or len(results))
    meta.rows_scanned = len(results)
    if total > len(results):
        meta.coverage_complete = False
        meta.coverage_gap = f"openfda_drugs returned {len(results)}/{total} records (limit={limit})"
    out = []
    for row in results:
        products = row.get("products") or []
        names = sorted({p.get("brand_name", "") for p in products if p.get("brand_name")})
        latest_sub = max(
            row.get("submissions") or [{}],
            key=lambda s: s.get("submission_status_date", ""),
        )
        sub_date = latest_sub.get("submission_status_date", "")
        _record_date_bounds(meta, _parse_kr_date(sub_date))
        out.append(
            {
                "source_id": "openfda_drugs",
                "title": f"{', '.join(names[:3])} ({row.get('application_number', '')}) — {latest_sub.get('submission_type', '')} {latest_sub.get('submission_status', '')}",
                "published_at": sub_date,
                "url": f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo={re.sub(r'^[A-Za-z]+', '', str(row.get('application_number', '')))}",
            }
        )
    return out


def _fetch_ema_medicines(
    since: date, timeout: float, *, outcome: _SourceOutcome | None = None
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    raw = json.loads(_http_get(SOURCE_REGISTRY["ema_medicines"].url, timeout=max(timeout, 30.0)))
    since_iso = since.isoformat()
    out = []
    scanned = 0
    for item in raw if isinstance(raw, list) else []:
        atc = str(item.get("atc_code_human") or "")
        if not atc.startswith("S01"):
            continue
        scanned += 1
        updated = str(
            item.get("last_updated_date")
            or item.get("revision_date")
            or item.get("marketing_authorisation_date")
            or ""
        )
        if updated:
            _record_date_bounds(meta, _extract_first_date(updated[:10]))
        if updated and updated[:10] < since_iso:
            continue
        out.append(
            {
                "source_id": "ema_medicines",
                "title": f"{item.get('name_of_medicine', '')} ({item.get('active_substance', '')}) [{atc}]",
                "published_at": updated[:10],
                "status": item.get("medicine_status", ""),
                "url": item.get("medicine_url", ""),
            }
        )
    meta.rows_scanned = scanned
    return out


def _fetch_mfds_rss(
    source_id: str,
    brd_id: str,
    timeout: float,
    *,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "rss"
    xml_text = _http_get(
        f"https://www.mfds.go.kr/www/rss/brd.do?brdId={brd_id}", timeout=timeout
    )
    root = ET.fromstring(xml_text)
    entries = root.findall(".//item")[:40]
    meta.rows_scanned = len(entries)
    out = []
    for item in entries:
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        _record_date_bounds(meta, _extract_first_date(pub))
        hits = _matches(f"{title} {desc}", OPHTHO_KO_KEYWORDS)
        if hits:
            out.append(
                {
                    "source_id": source_id,
                    "title": title,
                    "published_at": pub,
                    "url": (item.findtext("link") or "").strip(),
                    "matched_keywords": hits[:5],
                }
            )
    return out


def _data_go_kr_items_tracked(
    endpoint: str,
    key: str,
    timeout: float,
    query: dict[str, str],
    max_pages: int = 3,
    stats: dict[str, Any] | None = None,
) -> Iterator[ET.Element]:
    rows = 100
    pages_fetched = 0
    rows_scanned = 0
    truncated = False
    total_count: int | None = None
    for page in range(1, max_pages + 1):
        params = urllib.parse.urlencode(
            {"serviceKey": urllib.parse.unquote(key), "numOfRows": rows, "pageNo": page, **query}
        )
        root = ET.fromstring(_http_get(f"{endpoint}?{params}", timeout=timeout))
        pages_fetched += 1
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
        if code and code != "00":
            # Do not relay upstream messages which may echo request credentials.
            raise RuntimeError(f"data.go.kr error {code if code.isdecimal() else 'unknown'}")
        items = root.findall(".//item")
        rows_scanned += len(items)
        yield from items
        total = (root.findtext(".//totalCount") or "").strip()
        if total.isdigit():
            total_count = int(total)
        if len(items) < rows or (total_count is not None and page * rows >= total_count):
            break
        if page == max_pages:
            truncated = True
    if stats is not None:
        stats["pages_fetched"] = pages_fetched
        stats["rows_scanned"] = rows_scanned
        stats["truncated"] = truncated
        stats["total_count"] = total_count


def _data_go_kr_items(
    endpoint: str,
    key: str,
    timeout: float,
    query: dict[str, str],
    max_pages: int = 3,
) -> Iterator[ET.Element]:
    yield from _data_go_kr_items_tracked(endpoint, key, timeout, query, max_pages=max_pages)


_DEFAULT_DATA_GO_KR_ITEMS = _data_go_kr_items


def _fetch_mfds_xml(
    source_id: str,
    endpoint: str,
    title_tags: tuple[str, ...],
    date_tags: tuple[str, ...],
    timeout: float,
    *,
    since: date | None = None,
    max_pages: int = 5,
    fallback_rss: str | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    key = _env("DATA_GO_KR_KEY")
    if not key:
        if fallback_rss:
            return _fetch_mfds_rss(source_id, fallback_rss, timeout, outcome=meta)
        raise RuntimeError("DATA_GO_KR_KEY not set in environment or ~/.env")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    stats: dict[str, Any] = {}
    oldest_item_date: date | None = None
    try:
        iterator = (
            _data_go_kr_items_tracked(endpoint, key, timeout, {}, max_pages=max_pages, stats=stats)
            if _data_go_kr_items is _DEFAULT_DATA_GO_KR_ITEMS
            else _data_go_kr_items(endpoint, key, timeout, {}, max_pages=max_pages)
        )
        for item in iterator:
            pub = next(
                ((item.findtext(t) or "").strip() for t in date_tags if item.findtext(t)),
                "",
            )
            parsed_pub = _parse_kr_date(pub) or _extract_first_date(pub)
            if parsed_pub:
                _record_date_bounds(meta, parsed_pub)
                if oldest_item_date is None or parsed_pub < oldest_item_date:
                    oldest_item_date = parsed_pub
            blob = " ".join((el.text or "").strip() for el in item)
            hits = _matches(blob, OPHTHO_KO_KEYWORDS)
            if not hits:
                continue
            title = next(
                ((item.findtext(t) or "").strip() for t in title_tags if item.findtext(t)),
                blob[:120],
            )
            if (title, pub) in seen:
                continue
            seen.add((title, pub))
            out.append(
                {
                    "source_id": source_id,
                    "title": title,
                    "published_at": pub,
                    "url": endpoint,
                    "matched_keywords": hits[:5],
                }
            )
    except (RuntimeError, ET.ParseError):
        if fallback_rss and not out:
            return _fetch_mfds_rss(source_id, fallback_rss, timeout, outcome=meta)
        raise
    meta.pages_fetched = int(stats.get("pages_fetched") or 1)
    meta.rows_scanned = int(stats.get("rows_scanned") or len(out))
    if stats.get("truncated") and (since is None or oldest_item_date is None or oldest_item_date >= since):
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"{source_id} hit max_pages={max_pages} "
            f"(scanned={meta.rows_scanned}, total={stats.get('total_count')})"
        )
    return out


def _parse_mfds_date(raw: str) -> date | None:
    cleaned = re.sub(r"[^0-9]", "", raw or "")
    if len(cleaned) >= 8 and (parsed := _parse_kr_date(cleaned[:8])):
        return parsed
    return _extract_first_date(raw)


def _fetch_data_go_kr_page(
    endpoint: str,
    key: str,
    timeout: float,
    query: dict[str, str],
    *,
    page: int,
    rows: int = 100,
) -> tuple[int, list[ET.Element]]:
    params = urllib.parse.urlencode(
        {"serviceKey": urllib.parse.unquote(key), "numOfRows": rows, "pageNo": page, **query}
    )
    root = ET.fromstring(_http_get(f"{endpoint}?{params}", timeout=timeout))
    code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
    if code and code != "00":
        raise RuntimeError(f"data.go.kr error {code if code.isdecimal() else 'unknown'}")
    items = root.findall(".//item")
    total_text = (root.findtext(".//totalCount") or "").strip()
    total = int(total_text) if total_text.isdigit() else 0
    return total, items


def _parse_mfds_device_item(
    item: ET.Element, endpoint: str, *, seen_ids: set[str] | None = None
) -> tuple[date | None, dict[str, Any] | None]:
    pub_raw = next(
        (
            (item.findtext(tag) or "").strip()
            for tag in ("REPORT_SUBMIT_DATE", "RECALL_COMMAND_DATE", "COMMAND_DATE")
            if item.findtext(tag)
        ),
        "",
    )
    parsed_pub = _parse_mfds_date(pub_raw)
    dept_receipt_no = (item.findtext("DEPT_RECEIPT_NO") or "").strip()
    recall_item_seq = (item.findtext("RECALL_ITEM_SEQ") or "").strip()
    tracked_cid = (
        f"mfds_device_recall_api:{dept_receipt_no}:{recall_item_seq}"
        if dept_receipt_no and recall_item_seq
        else ""
    )
    already_tracked = bool(seen_ids and tracked_cid and tracked_cid in seen_ids)

    blob = " ".join((el.text or "").strip() for el in item)
    hits = _matches(blob, OPHTHO_KO_KEYWORDS)
    if not hits and not already_tracked:
        return parsed_pub, None

    title = next(
        (
            (item.findtext(tag) or "").strip()
            for tag in ("ITEM_NAME", "PRDUCT", "MEA_CLASS_NAME", "MODEL_NAME", "RTRVL_RESN_CN")
            if item.findtext(tag)
        ),
        blob[:120],
    )
    recall_report_code = (item.findtext("RECALL_REPORT_CODE") or "").strip()
    recall_report_name = (item.findtext("RECALL_REPORT_NAME") or "").strip()
    report_state_code = (item.findtext("REPORT_STATE_CODE") or "").strip()
    report_state_name = (item.findtext("REPORT_STATE_NAME") or "").strip()
    # API report workflow state is distinct from public recall termination on emedi.mfds.go.kr:
    # e.g. 종료보고 + 보고완료 means submitter filed a closure report not yet approved by MFDS (public status: 진행중).
    is_closure_report = recall_report_name == "종료보고" or recall_report_code == "20"
    api_closure_approved = is_closure_report and (
        report_state_name == "승인" or report_state_code == "3"
    )
    report_label = (
        f"{recall_report_name}({recall_report_code})"
        if recall_report_name and recall_report_code
        else (recall_report_name or recall_report_code)
    )
    state_label = (
        f"{report_state_name}({report_state_code})"
        if report_state_name and report_state_code
        else (report_state_name or report_state_code)
    )
    status = " / ".join(
        part
        for part in (
            f"보고:{report_label}" if report_label else "",
            f"상태:{state_label}" if state_label else "",
        )
        if part
    )
    if is_closure_report and not api_closure_approved and status:
        status += " (식약처 미승인·공고 진행여부 확인)"

    row: dict[str, Any] = {
        "source_id": "mfds_device_recall_api",
        "title": title,
        "published_at": parsed_pub.isoformat() if parsed_pub else pub_raw,
        "url": (
            f"{MFDS_DEVICE_RECALL_VIEW_URL}?deptReceiptNo={dept_receipt_no}"
            if dept_receipt_no
            else endpoint
        ),
    }
    if hits:
        row["matched_keywords"] = hits[:5]
    if dept_receipt_no and recall_item_seq:
        row["dept_receipt_no"] = dept_receipt_no
        row["recall_item_seq"] = recall_item_seq
    if status:
        row["status"] = status
    if recall_report_name or report_state_name or recall_report_code or report_state_code:
        row["api_closure_approved"] = api_closure_approved
    for field_name, tag in (
        ("mea_class_no", "MEA_CLASS_NO"),
        ("mea_class_name", "MEA_CLASS_NAME"),
        ("grade", "GRADE"),
        ("recall_report_code", "RECALL_REPORT_CODE"),
        ("recall_report_name", "RECALL_REPORT_NAME"),
        ("report_state_code", "REPORT_STATE_CODE"),
        ("report_state_name", "REPORT_STATE_NAME"),
        ("report_kind_name", "REPORT_KIND_NAME"),
        ("meddev_item_seq", "MEDDEV_ITEM_SEQ"),
        ("meddev_entp_seq", "MEDDEV_ENTP_SEQ"),
    ):
        val = (item.findtext(tag) or "").strip()
        if val:
            row[field_name] = val
    return parsed_pub, row


def _fetch_mfds_device_recalls(
    endpoint: str,
    timeout: float,
    *,
    since: date,
    prev_seen: dict[str, str] | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Full single-path scan of MFDS device recall API 15056785 (getItemNameList04) at numOfRows=500.

    MdlpRtrvlSleStpgeInfoService04 is ordered ascending by DEPT_RECEIPT_NO without date/sort filters,
    and updates REPORT_SUBMIT_DATE or workflow state in-place on older receipts back to 2010. Scanning
    all ~7,171 rows at the verified 500-row ceiling (~15 sequential requests) baselines older ophthalmic
    receipts in `meta.baseline_seen` and guarantees complete coverage of both new filings and in-place
    state transitions on older receipts without heuristic partitions, failing closed on any drift/mismatch.
    Note: getSerialNumList04 does not expose a dept_receipt_no query filter, so lot-level serial
    lookup remains on the linked emedi.mfds.go.kr recall detail page.
    """
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "full_scan"
    key = _env("DATA_GO_KR_KEY")
    if not key:
        raise RuntimeError("DATA_GO_KR_KEY not set in environment or ~/.env")

    page_size = max(1, MFDS_DEVICE_RECALL_PAGE_SIZE)
    limit_pages = max(1, MFDS_DEVICE_RECALL_MAX_PAGES)
    seen_map = prev_seen or {}
    seen_ids = set(seen_map.keys())
    meta.partitions_total = 1
    meta.partitions_succeeded = 1
    meta.pages_fetched = 0
    meta.rows_scanned = 0

    total_count, first_items = _fetch_data_go_kr_page(
        endpoint, key, timeout, {}, page=1, rows=page_size
    )
    meta.pages_fetched = 1
    if total_count <= 0 or not first_items:
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"mfds_device_recall_api page 1 returned totalCount={total_count}, items={len(first_items)}"
        )
        return []

    expected_pages = math.ceil(total_count / page_size)
    gaps: list[str] = []
    if expected_pages > limit_pages:
        gaps.append(
            f"mfds_device_recall_api requires {expected_pages} pages "
            f"(totalCount={total_count}, page_size={page_size}) exceeding max_pages={limit_pages}"
        )

    rows: list[dict[str, Any]] = []
    seen_item_keys: set[tuple[str, str]] = set()
    missing_identity_keys = 0

    def _consume(page_idx: int, page_items: list[ET.Element]) -> None:
        nonlocal missing_identity_keys
        expected_len = (
            page_size
            if page_idx < expected_pages
            else total_count - (expected_pages - 1) * page_size
        )
        if len(page_items) != expected_len:
            gaps.append(
                f"mfds_device_recall_api page {page_idx}/{expected_pages} returned "
                f"{len(page_items)} items (expected {expected_len})"
            )
        meta.rows_scanned += len(page_items)
        for item in page_items:
            rec_no = (item.findtext("DEPT_RECEIPT_NO") or "").strip()
            seq = (item.findtext("RECALL_ITEM_SEQ") or "").strip()
            if rec_no and seq:
                seen_item_keys.add((rec_no, seq))
            else:
                missing_identity_keys += 1
            parsed_pub, row = _parse_mfds_device_item(item, endpoint, seen_ids=seen_ids)
            if parsed_pub is not None:
                _record_date_bounds(meta, parsed_pub)
            if row is not None:
                cid = _candidate_identity(row)
                fp = _candidate_fingerprint(row)
                if parsed_pub is None or parsed_pub >= since:
                    rows.append(row)
                elif cid in seen_map:
                    if seen_map[cid] != fp:
                        rows.append(row)
                else:
                    meta.baseline_seen[cid] = fp

    _consume(1, first_items)
    for page_idx in range(2, min(expected_pages, limit_pages) + 1):
        page_total, page_items = _fetch_data_go_kr_page(
            endpoint, key, timeout, {}, page=page_idx, rows=page_size
        )
        meta.pages_fetched += 1
        if page_total != total_count:
            gaps.append(
                f"mfds_device_recall_api totalCount drifted mid-scan "
                f"({total_count} -> {page_total} on page {page_idx}/{expected_pages})"
            )
            break
        if not page_items:
            gaps.append(
                f"mfds_device_recall_api page {page_idx}/{expected_pages} returned 0 items "
                f"(scanned={meta.rows_scanned}/{total_count})"
            )
            break
        _consume(page_idx, page_items)

    if meta.rows_scanned != total_count:
        gaps.append(
            f"mfds_device_recall_api scanned {meta.rows_scanned}/{total_count} rows "
            f"across {meta.pages_fetched} pages"
        )
    if missing_identity_keys:
        gaps.append(
            f"mfds_device_recall_api missing DEPT_RECEIPT_NO/RECALL_ITEM_SEQ on "
            f"{missing_identity_keys}/{meta.rows_scanned} rows"
        )
    if len(seen_item_keys) != meta.rows_scanned or len(seen_item_keys) != total_count:
        gaps.append(
            f"mfds_device_recall_api distinct keys {len(seen_item_keys)} != "
            f"scanned {meta.rows_scanned} / totalCount {total_count}"
        )

    if gaps:
        meta.coverage_complete = False
        meta.coverage_gap = "; ".join(gaps[:3])
    return _deduplicate_partition_rows(rows)


# The HIRA API returns gnlNmCd but accepts product names as the search filter.
_DORZOLAMIDE_TIMOLOL = {
    "538300COS", "538400COS", "541500COS", "541600COS", "541700COS", "541900COS",
}

# HIRA master lists are snapshots, not publication feeds. Query ophthalmic
# subcategories directly: imported products often lack a Korean name.
_HIRA_QUERIES = {
    # Keep original brand queries for records without an ingredient in itmNm.
    "hira_drug_price_api": tuple(
        ("itmNm", name)
        for name in (
            "아일리아", "바비스모", "루센티스", "오미데네팍", "네타르수딜",
            "애플리버셉트", "라니비주맙", "브롤루시주맙",
            "타플루프로스트", "타프콤", "타플로탄",
            "솝", "도티몰", "로이옵", "바티도르", "듀얼콥", "글라졸에스", "루체디티", "코도르에스",
        )
    ),
    "hira_material_api": (
        ("mdivCd", "250098"),  # 슈렘관 스텐트
        ("mdivCd", "250177"),  # 결막하 스텐트
        ("mdivCd", "090009"),  # 누관스텐트삽입술용 재료
        ("mdivCd", "090016"),  # 분리형 각막이식술용 재료
        ("mdivCd", "090017"),  # 녹내장수술용
        ("mdivCd", "090018"),  # 녹내장수술용(VALVE형)
        ("mdivCd", "090019"),  # 수정체낭 고정용
        ("mdivCd", "090032"),  # 안구내 흡인용 SOFT TIP
        ("mdivCd", "090042"),  # 녹내장 방수유출관 삽입술용
        ("mdivCd", "090044"),  # 결막이완증 수술용 전극
        ("mdivCd", "091001"),  # 경성 인공수정체
        ("mdivCd", "091002"),  # 연성 인공수정체
        ("mdivCd", "091003"),  # 비구면 인공수정체
        ("mdivCd", "250277"),  # 펄스 전낭절개용
        ("mdivCd", "250601"),  # 백내장용 조명 초퍼
        ("mdivCd", "900001"),  # 각막교차결합술용
        ("mdivCd", "900004"),  # 원추각막용 각막내 링
        ("mdivCd", "900114"),  # 조절성 인공수정체
        # Class 900212 includes unrelated craniofacial implants.
        ("mcatCd", "BC8002QH"),  # PRIMARY-O
        ("itmNm", "인공수정체"),
        ("itmNm", "녹내장"),
    ),
}


def _master_amounts(source_id: str, item: ET.Element) -> dict[str, Any]:
    if source_id == "hira_fee_api":
        points = float(item.findtext("cvalPnt") or 0)
        return {"api_relative_points": points} if points > 0 else {}

    drug = source_id == "hira_drug_price_api"
    ceiling = int(item.findtext("mxCprc" if drug else "mxUnprc") or 0)
    if ceiling <= 0:
        return {}
    amounts: dict[str, Any] = {"listed_ceiling_krw": ceiling}
    unit = item.findtext("unit")
    # For a drug, HIRA splits the priced package between nomNm and unit.
    # Material units are already complete (e.g. 1EA), even for 전규격.
    if unit and not drug:
        amounts["unit"] = unit
    elif unit and (size := item.findtext("nomNm")):
        amounts["unit"] = size + unit
    return amounts


def _fetch_hira_master(
    spec: SourceSpec,
    timeout: float,
    errors: dict[str, str],
    *,
    only_partitions: set[str] | None = None,
    outcome: _SourceOutcome | None = None,
    max_pages: int = 5,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "snapshot"
    key = _env("DATA_GO_KR_KEY")
    if not key:
        raise RuntimeError("DATA_GO_KR_KEY not set in environment or ~/.env")
    out: dict[tuple[str, str], dict[str, Any]] = {}
    failures: list[str] = []
    # HIRA searches prefixes. Only accept exact codes from the same catalog snapshot,
    # including priced readings but excluding other modifiers in the response.
    if spec.source_id == "hira_fee_api":
        codes = read_hira_fee_codes()
        all_queries = tuple(("mdfeeCd", prefix) for prefix in sorted({c[:5] for c in codes}))
    else:
        codes = ()
        all_queries = _HIRA_QUERIES[spec.source_id]
    queries = (
        tuple((f, t) for f, t in all_queries if f"{f}:{t}" in only_partitions)
        if only_partitions is not None
        else all_queries
    )
    meta.partitions_total = len(all_queries)
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    consecutive_transport_failures = 0
    total_transport_failures = 0
    truncated_partitions: list[str] = []
    for idx, (field_name, term) in enumerate(queries):
        part_id = f"{field_name}:{term}"
        part_rows: dict[tuple[str, str], dict[str, Any]] = {}
        stats: dict[str, Any] = {}
        try:
            iterator = (
                _data_go_kr_items_tracked(
                    spec.url, key, timeout, {field_name: term}, max_pages=max_pages, stats=stats
                )
                if _data_go_kr_items is _DEFAULT_DATA_GO_KR_ITEMS
                else _data_go_kr_items(spec.url, key, timeout, {field_name: term}, max_pages=2)
            )
            for item in iterator:
                match = (item.findtext(field_name) or "").strip()
                if field_name == "mdfeeCd":
                    matches = match.startswith(term) and match in codes
                else:
                    matches = term in match if field_name == "itmNm" else term == match
                if not matches:
                    continue
                # The aflibercept search also returns oncology products (421).
                if term == "애플리버셉트" and item.findtext("meftDivNo") != "439":
                    continue
                # 솝 also matches Trusopt and verapamil. Keep legacy Cosopt codes.
                if (
                    term == "솝"
                    and not match.startswith("코솝")
                    and item.findtext("gnlNmCd") not in _DORZOLAMIDE_TIMOLOL
                ):
                    continue
                code = item.findtext("mdfeeCd") or item.findtext("mcatCd") or item.findtext("mdsCd")
                if not code:
                    raise RuntimeError("HIRA item code missing")
                start = item.findtext("adtStaDd") or ""
                row = {
                    "source_id": spec.source_id,
                    "code": code,
                    "title": item.findtext("korNm") or item.findtext("itmNm") or code,
                    "pay_type": item.findtext("payTpCd") or item.findtext("payTpNm") or "",
                    "url": spec.url,
                    "matched_keywords": [term],
                }
                if start:
                    row["effective_from"] = date.fromisoformat(start).isoformat()
                # Suspended materials can retain their former price in the API.
                if row["pay_type"] == "급여":
                    row.update(_master_amounts(spec.source_id, item))
                part_rows.setdefault((code, start), row)
                out.setdefault((code, start), row)
            meta.pages_fetched += int(stats.get("pages_fetched") or 1)
            meta.rows_scanned += int(stats.get("rows_scanned") or len(part_rows))
            if stats.get("truncated"):
                truncated_partitions.append(part_id)
                meta.failed_partitions.append(part_id)
            else:
                meta.succeeded_partitions.append(part_id)
                meta.partial_by_partition[part_id] = list(part_rows.values())
            consecutive_transport_failures = 0
        except (RuntimeError, ET.ParseError, ValueError) as exc:
            failures.append(f"{term} ({exc})")
            meta.failed_partitions.append(part_id)
            if isinstance(exc, _HttpFailure) and exc.status == 0:
                consecutive_transport_failures += 1
                total_transport_failures += 1
                remaining = len(queries) - idx - 1
                if (consecutive_transport_failures >= 2 or total_transport_failures >= 4) and remaining > 0:
                    for rem_field, rem_term in queries[idx + 1 :]:
                        meta.failed_partitions.append(f"{rem_field}:{rem_term}")
                    failures.append(f"aborted {remaining} remaining queries after transport timeouts")
                    break
            else:
                consecutive_transport_failures = 0
    meta.partitions_succeeded = len(meta.succeeded_partitions)
    if truncated_partitions:
        meta.coverage_complete = False
        meta.coverage_gap = f"truncated partitions at max_pages={max_pages}: {', '.join(truncated_partitions)}"
    if failures:
        errors[spec.source_id] = ", ".join(failures)
        meta.coverage_complete = False
    return list(out.values())


_COURT_PREC_QUERIES = (
    "백내장",
    "인공수정체",
    "녹내장",
    "망막박리",
    "황반원공",
    "황반변성",
    "안내염",
    "라식",
    "라섹",
    "시력교정",
    "안검하수",
    "사시수술",
    "각막이식",
    "안구내주사",
    "아바스틴",
    "아일리아",
    "안과의사",
    "안과의원",
    "안과병원",
)

# law.go.kr tokenizes compound queries containing 안과, so hits matched only via these terms need body verification.
_AMBIGUOUS_COURT_QUERIES = frozenset({"안과의사", "안과의원", "안과병원"})

_SCOURT_MAJOR_QUERIES = (
    "백내장",
    "인공수정체",
    "녹내장",
    "망막",
    "안내염",
    "라식",
    "라섹",
    "시력교정",
    "안검하수",
    "각막",
    "사시수술",
    "안과의사",
    "안과의원",
)

_COURT_INCLUDE_TITLE_TERMS = (
    "손해배상",
    "보험금",
    "채무부존재",
    "의료법",
    "업무상과실",
    "업무정지",
    "과징금",
    "부당이득",
    "요양급여",
    "의료기술",
    "시행중단",
    "약정금",
    "구상금",
    "사기",
    "면허",
    "자격정지",
    "시정명령",
    "신의료기술",
)

_COURT_EXCLUDE_KINDS = {"세무", "가사", "특허"}

_COURT_EXCLUDE_TITLE_TERMS = (
    "국가유공자",
    "고엽제",
    "상이등급",
    "장해급여",
    "장해등급",
    "유족급여",
    "공무상요양",
    "공무상 재해",
    "요양불승인",
    "국민연금",
    "산재",
    "퇴직금",
    "근로자지위",
    "임료",
    "대여금",
    "주주총회",
    "공직선거",
    "소득세",
    "법인세",
    "취득세",
    "부가가치세",
    "조세범",
    "도로점용",
    "임시이사",
    "민간특례",
    "설계보상비",
    "위험운전치상",
    "음주운전",
    "직권남용",
    "뇌물",
    "특수공무집행방해",
    "영업비밀",
    "회사에관한소송",
    "피켓팅",
    "중고거래",
    "성매매",
)

_DOCKET_RE = re.compile(r"(?<!\d)(\d{4})\s*-?\s*([가-힣]{1,3})\s*-?\s*(\d+)(?!\d)")
_COURT_IN_TEXT_RE = re.compile(
    r"(대법원|[가-힣]+(?:고등법원|지방법원|행정법원|가정법원|고법|지법)(?:\([가-힣]+\))?)"
)
_SCOURT_VIEW_RE = re.compile(r"fn_view\(\s*'([^']+)'\s*,\s*'([^']*)'\s*\)")


def _parse_kr_date(raw: str) -> date | None:
    cleaned = re.sub(r"[^0-9]", "", raw or "")
    if len(cleaned) != 8:
        return None
    try:
        parsed = date(int(cleaned[:4]), int(cleaned[4:6]), int(cleaned[6:8]))
    except ValueError:
        return None
    return parsed if parsed.year >= 1900 else None


def _normalize_court_name(court: str) -> str:
    name = re.sub(r"\s+", "", court or "")
    if not name:
        return ""
    for suffix, full in (
        ("고법", "고등법원"),
        ("지법", "지방법원"),
        ("행법", "행정법원"),
        ("가법", "가정법원"),
    ):
        if name.endswith(suffix):
            return name[: -len(suffix)] + full
        if f"{suffix}(" in name:
            return name.replace(f"{suffix}(", f"{full}(", 1)
    return name


def extract_docket_number(text: str) -> str | None:
    m = _DOCKET_RE.search(text or "")
    return f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else None


def normalize_case_key(court: str, case_number_or_text: str) -> str | None:
    """Build a canonical 'court:docket' key to deduplicate rulings across law.go.kr and scourt.go.kr."""
    docket = extract_docket_number(case_number_or_text)
    if not docket:
        return None
    norm_court = _normalize_court_name(court)
    if not norm_court:
        m = _COURT_IN_TEXT_RE.search(case_number_or_text or "")
        norm_court = _normalize_court_name(m.group(1)) if m else ""
    return f"{norm_court}:{docket}" if norm_court else None


def _is_relevant_court_case(
    case_kind: str, title: str, *, require_legal_title_term: bool = True
) -> bool:
    if case_kind in _COURT_EXCLUDE_KINDS:
        return False
    if any(term in title for term in _COURT_EXCLUDE_TITLE_TERMS):
        return False
    if not require_legal_title_term:
        return True
    return any(term in title for term in _COURT_INCLUDE_TITLE_TERMS)


def _verify_law_prec_ophthalmic(oc: str, prec_seq: str, timeout: float) -> bool:
    url = "https://www.law.go.kr/DRF/lawService.do?" + urllib.parse.urlencode(
        {"OC": oc, "target": "prec", "type": "XML", "ID": prec_seq}
    )
    root = ET.fromstring(_http_get(url, timeout=timeout))
    blob = " ".join(
        (root.findtext(tag) or "")
        for tag in ("사건명", "판시사항", "판결요지", "판례내용")
    )
    return bool(_matches(blob, _COURT_PREC_QUERIES + OPHTHO_KO_KEYWORDS))


def _fetch_law_prec(
    since: date,
    timeout: float,
    errors: dict[str, str],
    *,
    only_partitions: set[str] | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    oc = _env("MOLEG_OC")
    if not oc:
        raise RuntimeError("MOLEG_OC not set in environment or ~/.env")
    by_key: dict[str, dict[str, Any]] = {}
    per_term: dict[str, list[dict[str, Any]]] = {}
    failures: list[str] = []
    page_size = 100
    all_partitions = [f"query:{t}" for t in _COURT_PREC_QUERIES]
    meta.partitions_total = len(all_partitions)
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    terms = [
        t for t in _COURT_PREC_QUERIES
        if only_partitions is None or f"query:{t}" in only_partitions
    ]
    for term in terms:
        part_id = f"query:{term}"
        term_failed = False
        term_records: dict[str, dict[str, Any]] = {}
        for page in count(1):
            url = "https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(
                {
                    "OC": oc,
                    "target": "prec",
                    "type": "XML",
                    "search": 2,
                    "query": term,
                    "display": page_size,
                    "page": page,
                    "sort": "ddes",
                }
            )
            try:
                root = ET.fromstring(_http_get(url, timeout=timeout))
            except (RuntimeError, ET.ParseError) as exc:
                failures.append(f"{term}:p{page} ({exc})")
                term_failed = True
                break
            meta.pages_fetched += 1
            items = root.findall(".//prec")
            if not items:
                break
            meta.rows_scanned += len(items)
            oldest_valid: date | None = None
            for item in items:
                seq = (item.findtext("판례일련번호") or "").strip()
                court = _normalize_court_name(item.findtext("법원명") or "")
                raw_docket = (item.findtext("사건번호") or "").strip()
                kind = (item.findtext("사건종류명") or "").strip()
                title = " ".join((item.findtext("사건명") or "").split())
                decided = _parse_kr_date(item.findtext("선고일자") or "")
                if decided:
                    _record_date_bounds(meta, decided)
                    if oldest_valid is None or decided < oldest_valid:
                        oldest_valid = decided
                if not seq or not decided or decided < since:
                    continue
                if not _is_relevant_court_case(kind, title, require_legal_title_term=True):
                    continue
                docket = extract_docket_number(raw_docket) or raw_docket
                case_key = normalize_case_key(court, docket) or f"law_prec:{seq}"
                candidate = {
                    "source_id": "law_prec_api",
                    "case_key": case_key,
                    "court": court,
                    "case_number": docket,
                    "case_kind": kind,
                    "prec_seq": seq,
                    "title": f"{court} {docket} {title}".strip(),
                    "published_at": decided.isoformat(),
                    "url": f"https://www.law.go.kr/LSW/precInfoP.do?mode=0&precSeq={seq}",
                    "matched_keywords": [term],
                }
                term_records.setdefault(case_key, candidate)
                existing = by_key.get(case_key)
                if existing is None:
                    by_key[case_key] = candidate
                else:
                    # law.go.kr can return duplicate precSeq rows for one case (e.g. 612965 and 614529).
                    if seq.isdigit() and existing["prec_seq"].isdigit() and int(seq) < int(existing["prec_seq"]):
                        merged_kw = sorted(set(existing["matched_keywords"]) | {term})
                        candidate["matched_keywords"] = merged_kw
                        by_key[case_key] = candidate
                    elif term not in existing["matched_keywords"]:
                        existing["matched_keywords"].append(term)
            total_text = (root.findtext("totalCnt") or "").strip()
            reached_cutoff = oldest_valid is not None and oldest_valid < since
            reached_end = len(items) < page_size or (
                total_text.isdigit() and page * page_size >= int(total_text)
            )
            if reached_cutoff or reached_end:
                break
        if term_failed:
            meta.failed_partitions.append(part_id)
        else:
            per_term[part_id] = list(term_records.values())

    verified_keys: set[str] = set()
    detail_failed_terms: set[str] = set()
    verified: list[dict[str, Any]] = []
    for record in by_key.values():
        if set(record["matched_keywords"]) <= _AMBIGUOUS_COURT_QUERIES:
            try:
                if not _verify_law_prec_ophthalmic(oc, record["prec_seq"], timeout):
                    continue
            except (RuntimeError, ET.ParseError) as exc:
                failures.append(f"detail:{record['prec_seq']} ({exc})")
                for kw in record["matched_keywords"]:
                    detail_failed_terms.add(f"query:{kw}")
                continue
        verified.append(record)
        verified_keys.add(record["case_key"])

    for part_id, recs in per_term.items():
        if part_id in detail_failed_terms:
            if part_id not in meta.failed_partitions:
                meta.failed_partitions.append(part_id)
        else:
            meta.succeeded_partitions.append(part_id)
            meta.partial_by_partition[part_id] = [
                by_key[r["case_key"]] for r in recs if r["case_key"] in verified_keys
            ]

    meta.partitions_succeeded = len(meta.succeeded_partitions)
    if failures:
        errors["law_prec_api"] = ", ".join(failures)
        meta.coverage_complete = False
    return sorted(
        verified,
        key=lambda r: (r["published_at"], r["case_key"]),
        reverse=True,
    )


def _parse_scourt_detail(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    fields: dict[str, str] = {}
    for th in soup.select("table th"):
        label = th.get_text(" ", strip=True)
        td = th.find_next_sibling("td")
        if label and td is not None:
            fields[label] = " ".join(td.get_text(" ", strip=True).split())
    return fields


def _parse_scourt_court_codes(soup: BeautifulSoup) -> dict[str, str]:
    codes: dict[str, str] = {}
    for opt in soup.select("select[name=searchOption] option"):
        code = str(opt.get("value") or "").strip()
        name = _normalize_court_name(opt.get_text(" ", strip=True))
        if code and name:
            codes[code] = name
    return codes


def _fetch_scourt_major_rulings(
    since: date,
    timeout: float,
    errors: dict[str, str],
    *,
    only_partitions: set[str] | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    base_list = "https://www.scourt.go.kr/portal/dcboard/DcNewsListAction.work"
    base_view = "https://www.scourt.go.kr/portal/dcboard/DcNewsViewAction.work"
    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    court_codes: dict[str, str] = {}
    failures: list[str] = []
    meta.partitions_total = len(_SCOURT_MAJOR_QUERIES)
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    terms = [
        t for t in _SCOURT_MAJOR_QUERIES
        if only_partitions is None or f"query:{t}" in only_partitions
    ]
    failed_terms: set[str] = set()
    for term in terms:
        encoded = urllib.parse.quote(term.encode("euc-kr"))
        url = f"{base_list}?gubun=44&searchOption=&searchWord={encoded}"
        try:
            html = _http_get(url, timeout=timeout, encoding="euc-kr")
        except RuntimeError as exc:
            failures.append(f"{term} ({exc})")
            failed_terms.add(f"query:{term}")
            continue
        meta.pages_fetched += 1
        soup = BeautifulSoup(html, "html.parser")
        if not court_codes:
            court_codes = _parse_scourt_court_codes(soup)
        rows = soup.select("table tbody tr")
        meta.rows_scanned += len(rows)
        for tr in rows:
            a = tr.find("a")
            if a is None:
                continue
            onclick = str(a.get("onclick") or "")
            m = _SCOURT_VIEW_RE.search(onclick)
            if not m:
                continue
            seqnum, cbub_code = m.group(1), m.group(2)
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            summary_title = tds[1] if len(tds) > 1 else a.get_text(" ", strip=True)
            court = _normalize_court_name(
                (tds[2] if len(tds) > 2 else "") or court_codes.get(cbub_code, "")
            )
            if not _is_relevant_court_case("", summary_title, require_legal_title_term=False):
                continue
            row = candidates.setdefault(
                (seqnum, cbub_code),
                {
                    "seqnum": seqnum,
                    "cbub_code": cbub_code,
                    "summary_title": summary_title,
                    "court": court,
                    "matched_keywords": [],
                },
            )
            if term not in row["matched_keywords"]:
                row["matched_keywords"].append(term)

    by_key: dict[str, dict[str, Any]] = {}
    for (seqnum, cbub_code), item in candidates.items():
        detail_url = f"{base_view}?gubun=44&seqnum={seqnum}&cbub_code={cbub_code}"
        try:
            fields = _parse_scourt_detail(
                _http_get(detail_url, timeout=timeout, encoding="euc-kr")
            )
        except RuntimeError as exc:
            failures.append(f"detail:{seqnum} ({exc})")
            for kw in item["matched_keywords"]:
                failed_terms.add(f"query:{kw}")
            continue
        full_title = fields.get("제목") or item["summary_title"]
        attachment = fields.get("첨부파일") or ""
        court = _normalize_court_name(
            fields.get("작성자") or item["court"] or court_codes.get(cbub_code, "")
        )
        posted = _parse_kr_date(fields.get("작성일") or "")
        _record_date_bounds(meta, posted)
        if posted and posted < since:
            continue
        if not _is_relevant_court_case("", full_title, require_legal_title_term=False):
            continue
        if not _matches(full_title, _SCOURT_MAJOR_QUERIES + OPHTHO_KO_KEYWORDS):
            continue
        docket_source = f"{full_title} {attachment}"
        docket = extract_docket_number(docket_source)
        case_key = normalize_case_key(court, docket_source) or f"scourt:{seqnum}"
        record = {
            "source_id": "scourt_major_rulings",
            "case_key": case_key,
            "court": court,
            "case_number": docket or "",
            "title": full_title[:240],
            "published_at": posted.isoformat() if posted else "",
            "url": detail_url,
            "matched_keywords": item["matched_keywords"],
        }
        existing = by_key.get(case_key)
        if existing is None:
            by_key[case_key] = record
        else:
            existing["matched_keywords"] = sorted(
                set(existing["matched_keywords"]) | set(record["matched_keywords"])
            )

    for term in terms:
        part_id = f"query:{term}"
        if part_id in failed_terms:
            meta.failed_partitions.append(part_id)
        else:
            meta.succeeded_partitions.append(part_id)
            meta.partial_by_partition[part_id] = [
                rec for rec in by_key.values() if term in rec.get("matched_keywords", [])
            ]
    meta.partitions_succeeded = len(meta.succeeded_partitions)
    if failures:
        errors["scourt_major_rulings"] = ", ".join(failures)
        meta.coverage_complete = False
    return sorted(
        by_key.values(),
        key=lambda r: (r["published_at"], r["case_key"]),
        reverse=True,
    )


def _deduplicate_court_signals(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge scourt summaries into canonical law_prec_api rows sharing the same case_key."""
    out: list[dict[str, Any]] = []
    law_by_key: dict[str, dict[str, Any]] = {}
    for item in signals:
        sid = item.get("source_id")
        key = item.get("case_key")
        if sid == "law_prec_api" and key:
            row = dict(item)
            law_by_key[key] = row
            out.append(row)
            continue
        if sid == "scourt_major_rulings" and key and key in law_by_key:
            primary = law_by_key[key]
            primary["matched_keywords"] = sorted(
                set(primary.get("matched_keywords") or [])
                | set(item.get("matched_keywords") or [])
            )
            primary["alternate_urls"] = sorted(
                set(primary.get("alternate_urls") or []) | {item["url"]}
            )
            primary["also_seen_in"] = sorted(
                set(primary.get("also_seen_in") or []) | {"scourt_major_rulings"}
            )
            if item.get("change_status") in {"new", "changed"}:
                if primary.get("change_status") == "unchanged":
                    primary["change_status"] = "changed"
                if item.get("title"):
                    primary["alternate_title"] = item["title"]
            continue
        out.append(item)
    return out


def _fetch_law_admrul(
    timeout: float,
    *,
    since: date | None = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    oc = _env("MOLEG_OC")
    if not oc:
        raise RuntimeError("MOLEG_OC not set in environment or ~/.env")
    out = []
    seen_urls: set[str] = set()
    display = 50
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    truncated_queries: list[str] = []
    for query in ("요양급여", "안과"):
        url = "https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(
            {
                "OC": oc,
                "target": "admrul",
                "type": "XML",
                "query": query,
                "display": display,
                "sort": "ddes",
            }
        )
        root = ET.fromstring(_http_get(url, timeout=timeout))
        meta.pages_fetched += 1
        items = root.findall(".//admrul")
        meta.rows_scanned += len(items)
        oldest_q: date | None = None
        for item in items:
            issued_raw = (item.findtext("발령일자") or "").strip()
            issued = _parse_kr_date(issued_raw)
            if issued:
                _record_date_bounds(meta, issued)
                if oldest_q is None or issued < oldest_q:
                    oldest_q = issued
            name = (item.findtext("행정규칙명") or "").strip()
            ministry = (item.findtext("소관부처명") or "").strip()
            if "보건복지부" not in ministry and "식품의약품안전처" not in ministry:
                continue
            if since and issued and issued < since:
                continue
            detail_url = "https://www.law.go.kr" + (item.findtext("행정규칙상세링크") or "").strip()
            if detail_url in seen_urls:
                continue
            seen_urls.add(detail_url)
            out.append(
                {
                    "source_id": "law_admrul_api",
                    "title": f"{name} ({ministry} {item.findtext('발령번호') or ''})".strip(),
                    "published_at": issued.isoformat() if issued else issued_raw,
                    "url": detail_url,
                }
            )
        total_text = (root.findtext("totalCnt") or "").strip()
        if (
            total_text.isdigit()
            and int(total_text) > len(items)
            and since is not None
            and (oldest_q is None or oldest_q >= since)
        ):
            truncated_queries.append(f"{query}({len(items)}/{total_text})")
    if truncated_queries:
        meta.coverage_complete = False
        meta.coverage_gap = f"law_admrul_api truncated before cutoff: {', '.join(truncated_queries)}"
    return out


def _fetch_hira_reviews(
    spec: SourceSpec,
    since: date,
    timeout: float,
    *,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    today = datetime.now(KST).date()
    # Blank TXT_KWD drops releases without keywords, even though HIRA counts them.
    page_size = 1000
    params = {
        "seqListYn": "N", "decIteTpCd": 10, "tabGbn": 10,
        "searchYn": "Y", "searchCondition": "TXT12", "recordCountPerPage": page_size,
        "startDt": since, "startDate": since, "endDt": today, "endDate": today,
    }
    seen = set()
    signals = []
    keywords = OPHTHO_KO_KEYWORDS + OPHTHO_EN_KEYWORDS + (
        "시기능", "시야검사", "안저", "안와", "럭스터나", "RPE65", "voretigene",
        "아멜리부", "비오뷰", "VEGF", "아필리부", "아이덴젤트", "루센비에스",
    )
    meta.pages_fetched = 0
    for page in count(1):
        query = urllib.parse.urlencode(params | {"pageIndex": page})
        total, releases = parse_case_index(_http_get(f"{spec.url}&{query}", timeout=timeout))
        meta.pages_fetched += 1
        if len(releases) != min(page_size, total - len(seen)):
            raise ValueError(f"Incomplete HIRA case index: {len(seen) + len(releases)}/{total}")
        for release in releases:
            if release.url in seen or not since <= release.posted_at <= today:
                raise ValueError("Duplicate or out-of-range HIRA case release")
            seen.add(release.url)
            _record_date_bounds(meta, release.posted_at)
            if hits := _matches(release.title, keywords):
                signals.append({
                    "source_id": spec.source_id,
                    "title": release.title,
                    "published_at": release.posted_at.isoformat(),
                    "url": release.url,
                    "matched_keywords": hits,
                })
        if len(seen) == total:
            break
    meta.rows_scanned = len(seen)
    return signals


_HIRA_NOTICE_NUMBER_RE = re.compile(r"제\s*\d{4}\s*[-–]\s*\d+호")
_HIRA_NOTICE_TERMS = ("질병군", "허가초과", "선별집중심사", "산정특례")
_MOLEG_PRENOTICE_TERMS = (
    "보건복지부",
    "식품의약품안전처",
    "요양급여",
    "안과",
    "의료기기",
    "산정특례",
    "질병군",
    "상대가치",
)
_NHIS_COPAY_TERMS = OPHTHO_KO_KEYWORDS + (
    "산정특례",
    "희귀질환",
    "극희귀",
    "중증난치",
    "필수검사항목",
    "등록기준",
)


def _matches_hira_notice(text: str) -> list[str]:
    hits = _matches(text, OPHTHO_KO_KEYWORDS + _HIRA_NOTICE_TERMS)
    for m in _HIRA_NOTICE_NUMBER_RE.findall(text):
        norm = re.sub(r"\s+", "", m)
        if norm not in hits:
            hits.append(norm)
    return hits


def _clean_board_title(text: str) -> str:
    cleaned = " ".join(text.split())
    cleaned = cleaned.replace("\ufeff", "").strip()
    return re.sub(r"(?:\s*새글)+$", "", cleaned).strip()


def _fetch_html_links(
    source_id: str,
    url: str,
    timeout: float,
    *,
    keywords: tuple[str, ...] = OPHTHO_KO_KEYWORDS,
    matcher: Any = None,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "page_links"
    html = _http_get(url, timeout=timeout)
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    out = []
    match_fn = matcher or (lambda text: _matches(text, keywords))
    rows = soup.select("table tbody tr")
    if rows:
        meta.rows_scanned = len(rows)
        for tr in rows:
            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
            row_date = next((d for cell in reversed(tds) if (d := _extract_first_date(cell))), None)
            _record_date_bounds(meta, row_date)
    anchors = soup.find_all("a", href=True)
    if not rows:
        meta.rows_scanned = len(anchors)
    for a in anchors:
        text = _clean_board_title(a.get_text(" ", strip=True))
        if len(text) < 4:
            continue
        hits = match_fn(text)
        if not hits:
            continue
        href = urllib.parse.urljoin(url, str(a["href"]))
        if href in seen:
            continue
        seen.add(href)
        item: dict[str, Any] = {
            "source_id": source_id,
            "title": text[:200],
            "url": href,
            "matched_keywords": hits[:5],
        }
        tr = a.find_parent("tr")
        if tr is not None:
            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
            row_date = next((d for cell in reversed(tds) if (d := _extract_first_date(cell))), None)
            if row_date:
                item["published_at"] = row_date.isoformat()
        out.append(item)
    return out


def _fetch_hira_notices(
    url: str,
    timeout: float,
    *,
    since: date | None = None,
    pages: int | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Fetch HIRA notice board pages until crossing `since` (bounded by `max_pages`) and report gaps."""
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "board_pages"
    limit_pages = pages if pages is not None else max(1, max_pages)
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    sep = "&" if "?" in url else "?"
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    oldest_regular: date | None = None
    max_blt_no: int | None = None
    stopped_cleanly = False

    for page_idx in range(1, limit_pages + 1):
        page_url = url if page_idx == 1 else f"{url}{sep}pageIndex={page_idx}"
        html = _http_get(page_url, timeout=timeout)
        meta.pages_fetched += 1
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("table tbody tr")
        page_new_keys = 0
        page_oldest_regular: date | None = None
        page_has_dates = False

        if rows:
            meta.rows_scanned += len(rows)
            for tr in rows:
                a = tr.find("a", href=True)
                if a is None:
                    continue
                tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
                is_pinned = len(tds) >= 4 and not re.fullmatch(r"\d+", tds[0].replace(",", ""))
                row_date = next((d for cell in reversed(tds) if (d := _extract_first_date(cell))), None)
                if row_date is not None:
                    page_has_dates = True
                    if not is_pinned:
                        _record_date_bounds(meta, row_date)
                        if page_oldest_regular is None or row_date < page_oldest_regular:
                            page_oldest_regular = row_date
                        if oldest_regular is None or row_date < oldest_regular:
                            oldest_regular = row_date
                href = urllib.parse.urljoin(page_url, str(a["href"]))
                parsed = urllib.parse.urlparse(href)
                blt_no = urllib.parse.parse_qs(parsed.query).get("brdBltNo", [None])[0]
                if blt_no and blt_no.isdigit():
                    blt_int = int(blt_no)
                    if max_blt_no is None or blt_int > max_blt_no:
                        max_blt_no = blt_int
                key = f"brdBltNo:{blt_no}" if blt_no else href
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                page_new_keys += 1
                title = _clean_board_title(a.get_text(" ", strip=True))
                if len(title) < 4:
                    continue
                if since is not None and row_date is not None and row_date < since:
                    continue
                hits = _matches_hira_notice(title)
                if not hits:
                    continue
                item: dict[str, Any] = {
                    "source_id": "hira_notices",
                    "title": title[:200],
                    "url": href,
                    "matched_keywords": hits[:5],
                }
                if row_date is not None:
                    item["published_at"] = row_date.isoformat()
                if blt_no:
                    item["board_article_id"] = blt_no
                out.append(item)
        else:
            for a in soup.find_all("a", href=True):
                href = urllib.parse.urljoin(page_url, str(a["href"]))
                parsed = urllib.parse.urlparse(href)
                blt_no = urllib.parse.parse_qs(parsed.query).get("brdBltNo", [None])[0]
                key = f"brdBltNo:{blt_no}" if blt_no else href
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                page_new_keys += 1
                title = _clean_board_title(a.get_text(" ", strip=True))
                if len(title) < 4:
                    continue
                hits = _matches_hira_notice(title)
                if not hits:
                    continue
                out.append(
                    {
                        "source_id": "hira_notices",
                        "title": title[:200],
                        "url": href,
                        "matched_keywords": hits[:5],
                    }
                )

        if page_new_keys == 0:
            stopped_cleanly = True
            break
        if since is not None and page_oldest_regular is not None and page_oldest_regular < since:
            stopped_cleanly = True
            break
        if not page_has_dates and page_idx >= 2 and pages is not None:
            stopped_cleanly = True
            break

    if max_blt_no is not None:
        meta.cursor_after = {"max_brd_blt_no": max_blt_no}
    if (
        not stopped_cleanly
        and since is not None
        and oldest_regular is not None
        and oldest_regular >= since
    ):
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"hira_notices hit max_pages={limit_pages} before reaching cutoff "
            f"{since.isoformat()} (oldest_seen={oldest_regular.isoformat()})"
        )
    return out


def _fetch_moleg_prenotice(
    url: str,
    since: date,
    timeout: float,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Paginate 국민참여입법센터 행정예고 until crossing `since`, reporting bounded gaps."""
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "board_pages"
    limit_pages = max(1, max_pages)
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    sep = "&" if "?" in url else "?"
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    oldest_seen: date | None = None
    stopped_cleanly = False

    for page_idx in range(1, limit_pages + 1):
        page_url = url if page_idx == 1 else f"{url}{sep}pageIndex={page_idx}"
        html = _http_get(page_url, timeout=timeout)
        meta.pages_fetched += 1
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("table tbody tr")
        page_new_keys = 0
        page_oldest: date | None = None

        if not rows:
            for item in _fetch_html_links(
                "moleg_prenotice", page_url, timeout, keywords=_MOLEG_PRENOTICE_TERMS
            ):
                if item["url"] not in seen_keys:
                    seen_keys.add(item["url"])
                    page_new_keys += 1
                    out.append(item)
            stopped_cleanly = True
            break

        meta.rows_scanned += len(rows)
        for tr in rows:
            a = tr.find("a", href=True)
            if a is None:
                continue
            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
            row_date = next((d for cell in tds if (d := _extract_first_date(cell))), None)
            if row_date is not None:
                _record_date_bounds(meta, row_date)
                if page_oldest is None or row_date < page_oldest:
                    page_oldest = row_date
                if oldest_seen is None or row_date < oldest_seen:
                    oldest_seen = row_date
            href = urllib.parse.urljoin(page_url, str(a["href"]))
            if href in seen_keys:
                continue
            seen_keys.add(href)
            page_new_keys += 1
            if row_date is not None and row_date < since:
                continue
            row_blob = " ".join(tds)
            title = _clean_board_title(a.get_text(" ", strip=True))
            if len(title) < 4:
                continue
            hits = _matches(row_blob, _MOLEG_PRENOTICE_TERMS)
            if not hits:
                continue
            item = {
                "source_id": "moleg_prenotice",
                "title": title[:200],
                "url": href,
                "matched_keywords": hits[:5],
            }
            if row_date is not None:
                item["published_at"] = row_date.isoformat()
            out.append(item)

        if page_new_keys == 0:
            stopped_cleanly = True
            break
        if page_oldest is not None and page_oldest < since:
            stopped_cleanly = True
            break

    if not stopped_cleanly and oldest_seen is not None and oldest_seen >= since:
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"moleg_prenotice hit max_pages={limit_pages} before reaching cutoff "
            f"{since.isoformat()} (oldest_seen={oldest_seen.isoformat()})"
        )
    return out


def _fetch_nhis_copay(
    url: str,
    since: date,
    timeout: float,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Scan NHIS 새소식/공지사항 for rare-disease registration workbook announcements beyond page 1."""
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "board_pages"
    limit_pages = max(1, min(max_pages, 10))
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    oldest_regular: date | None = None
    max_article_no: int | None = None
    stopped_cleanly = False
    page_size = 10

    for page_idx in range(limit_pages):
        offset = page_idx * page_size
        page_url = (
            NHIS_COPAY_NOTICES_URL
            if offset == 0
            else f"{NHIS_COPAY_NOTICES_URL}?article.offset={offset}&articleLimit={page_size}"
        )
        html = _http_get(page_url, timeout=timeout)
        meta.pages_fetched += 1
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.select("table tbody tr")
        page_new_keys = 0
        page_oldest_regular: date | None = None

        if not rows:
            for a in soup.find_all("a", href=True):
                title = _clean_board_title(a.get_text(" ", strip=True))
                if len(title) < 4:
                    continue
                hits = _matches(title, _NHIS_COPAY_TERMS)
                if not hits:
                    continue
                href = urllib.parse.urljoin(page_url, str(a["href"]))
                if href in seen_keys:
                    continue
                seen_keys.add(href)
                out.append(
                    {
                        "source_id": "nhis_copay",
                        "title": title[:200],
                        "url": href,
                        "matched_keywords": hits[:5],
                    }
                )
            stopped_cleanly = True
            break

        meta.rows_scanned += len(rows)
        for tr in rows:
            a = tr.find("a", href=True)
            if a is None:
                continue
            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
            is_pinned = len(tds) >= 4 and not re.fullmatch(r"\d+", tds[0].replace(",", ""))
            row_date = next((d for cell in reversed(tds) if (d := _extract_first_date(cell))), None)
            if row_date is not None and not is_pinned:
                _record_date_bounds(meta, row_date)
                if page_oldest_regular is None or row_date < page_oldest_regular:
                    page_oldest_regular = row_date
                if oldest_regular is None or row_date < oldest_regular:
                    oldest_regular = row_date
            href = urllib.parse.urljoin(NHIS_COPAY_NOTICES_URL, str(a["href"]))
            parsed = urllib.parse.urlparse(href)
            article_no = urllib.parse.parse_qs(parsed.query).get("articleNo", [None])[0]
            if article_no and article_no.isdigit():
                art_int = int(article_no)
                if max_article_no is None or art_int > max_article_no:
                    max_article_no = art_int
            canonical_url = (
                f"{NHIS_COPAY_NOTICES_URL}?mode=view&articleNo={article_no}"
                if article_no
                else href
            )
            key = f"articleNo:{article_no}" if article_no else canonical_url
            if key in seen_keys:
                continue
            seen_keys.add(key)
            page_new_keys += 1
            if row_date is not None and row_date < since:
                continue
            title = _clean_board_title(a.get_text(" ", strip=True))
            if len(title) < 4:
                continue
            attachments_text = tds[2] if len(tds) >= 3 else ""
            hits = _matches(f"{title} {attachments_text}", _NHIS_COPAY_TERMS)
            if not hits:
                continue
            item: dict[str, Any] = {
                "source_id": "nhis_copay",
                "title": title[:200],
                "url": canonical_url,
                "matched_keywords": hits[:5],
            }
            if row_date is not None:
                item["published_at"] = row_date.isoformat()
            if article_no:
                item["board_article_id"] = article_no
            if attachments_text:
                item["attachments"] = attachments_text[:200]
            out.append(item)

        if page_new_keys == 0:
            stopped_cleanly = True
            break
        if page_oldest_regular is not None and page_oldest_regular < since:
            stopped_cleanly = True
            break

    if max_article_no is not None:
        meta.cursor_after = {"max_article_no": max_article_no}
    if not stopped_cleanly and oldest_regular is not None and oldest_regular >= since:
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"nhis_copay hit max_pages={limit_pages} before reaching cutoff "
            f"{since.isoformat()} (oldest_seen={oldest_regular.isoformat()})"
        )
    return out


def _fetch_one_source(
    sid: str,
    spec: SourceSpec,
    cutoff: date,
    timeout: float,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    only_partitions: set[str] | None = None,
    prev_seen: dict[str, str] | None = None,
    prev_url_to_cid: dict[str, str] | None = None,
    prev_rss_updates: dict[str, dict[str, str]] | None = None,
    outcome: _SourceOutcome | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Fetch a single source independently so callers can parallelize safely."""
    meta = outcome if outcome is not None else _SourceOutcome()
    local_errors: dict[str, str] = {}
    try:
        if sid == "pubmed_tier1":
            items = _fetch_pubmed_tier1(cutoff, timeout, outcome=meta)
        elif sid == "fda_medwatch":
            items = _fetch_fda_medwatch(
                cutoff,
                timeout,
                prev_seen=prev_seen,
                prev_url_to_cid=prev_url_to_cid,
                prev_rss_updates=prev_rss_updates,
                outcome=meta,
            )
        elif sid == "openfda_drugs":
            items = _fetch_openfda_drugs(cutoff, timeout, outcome=meta)
        elif sid == "ema_medicines":
            items = _fetch_ema_medicines(cutoff, timeout, outcome=meta)
        elif sid == "mfds_safety_api":
            items = _fetch_mfds_xml(
                sid,
                spec.url,
                ("SJ", "TITLE", "ITEM_NAME"),
                ("WRITNG_DT", "NOTICE_DT"),
                timeout,
                since=cutoff,
                max_pages=min(max_pages, 5),
                fallback_rss="seohan001",
                outcome=meta,
            )
        elif sid == "mfds_drug_recall_api":
            items = _fetch_mfds_xml(
                sid,
                spec.url,
                ("PRDUCT", "RTRVL_RESN"),
                ("RECALL_COMMAND_DATE", "OPEN_END_DT"),
                timeout,
                since=cutoff,
                max_pages=min(max_pages, 5),
                outcome=meta,
            )
        elif sid == "mfds_device_recall_api":
            items = _fetch_mfds_device_recalls(
                spec.url,
                timeout,
                since=cutoff,
                prev_seen=prev_seen,
                outcome=meta,
            )
        elif sid == "hira_case_reviews":
            items = _fetch_hira_reviews(spec, cutoff, timeout, outcome=meta)
        elif sid == "hira_notices":
            items = _fetch_hira_notices(
                spec.url, timeout, since=cutoff, max_pages=max_pages, outcome=meta
            )
        elif sid == "hira_fee_api" or sid in _HIRA_QUERIES:
            items = _fetch_hira_master(
                spec,
                timeout,
                local_errors,
                only_partitions=only_partitions,
                outcome=meta,
                max_pages=min(max_pages, 5),
            )
        elif sid == "law_admrul_api":
            items = _fetch_law_admrul(timeout, since=cutoff, outcome=meta)
        elif sid == "law_prec_api":
            items = _fetch_law_prec(
                cutoff,
                timeout,
                local_errors,
                only_partitions=only_partitions,
                outcome=meta,
            )
        elif sid == "scourt_major_rulings":
            items = _fetch_scourt_major_rulings(
                cutoff,
                timeout,
                local_errors,
                only_partitions=only_partitions,
                outcome=meta,
            )
        elif sid == "nhis_copay":
            items = _fetch_nhis_copay(
                spec.url, cutoff, timeout, max_pages=max_pages, outcome=meta
            )
        elif sid in {"ajcc", "uicc"}:
            items = _fetch_html_links(
                sid,
                spec.url,
                timeout,
                keywords=("version 9", "tnm", "conjunctiva", "lacrimal", "uveal", "ocular"),
                outcome=meta,
            )
        elif sid == "moleg_prenotice":
            items = _fetch_moleg_prenotice(
                spec.url, cutoff, timeout, max_pages=max_pages, outcome=meta
            )
        else:
            items = _fetch_html_links(sid, spec.url, timeout, outcome=meta)
        for item in items:
            item.setdefault("license_class", spec.license_class)
            item.setdefault("private_fulltext_only", spec.private_fulltext_only)
        if sid in local_errors:
            meta.error = local_errors[sid]
            meta.coverage_complete = False
        return items, local_errors
    except Exception as exc:  # noqa: BLE001 — isolate per-source upstream faults
        err = str(exc)[:240]
        local_errors[sid] = err
        meta.error = err
        meta.coverage_complete = False
        meta.partitions_succeeded = 0
        return [], local_errors


_DEFAULT_FETCH_ONE_SOURCE = _fetch_one_source


def _canonical_url_for_id(url: str) -> str:
    parsed = urllib.parse.urlsplit(url or "")
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path
    if netloc == "www.fda.gov":
        if scheme == "http":
            scheme = "https"
        path = path.rstrip("/") or path
    if not parsed.query:
        return urllib.parse.urlunsplit((scheme, netloc, path, "", "")) if netloc == "www.fda.gov" else url
    filtered = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k not in {"pageIndex", "pageIndex2", "article.offset", "articleLimit"}
    ]
    return urllib.parse.urlunsplit(
        (scheme, netloc, path, urllib.parse.urlencode(filtered), "")
    )


_FDA_LEGACY_KEY_RE = re.compile(r"^fda_medwatch:(https?://[^:]+)(?::(.*))?$")


def _parse_fda_legacy_key(seen_key: str) -> tuple[str, str] | None:
    m = _FDA_LEGACY_KEY_RE.match(seen_key)
    if not m:
        return None
    return _canonical_url_for_id(m.group(1)), (m.group(2) or "").strip()


def _candidate_identity(item: dict[str, Any]) -> str:
    sid = str(item.get("source_id") or "")
    if sid in {"law_prec_api", "scourt_major_rulings"} and item.get("case_key"):
        return f"court:{item['case_key']}"
    if sid == "pubmed_tier1" and item.get("pmid"):
        return f"pubmed_tier1:{item['pmid']}"
    if sid in {"hira_fee_api", "hira_drug_price_api", "hira_material_api"} and item.get("code"):
        eff = item.get("effective_from") or ""
        return f"{sid}:{item['code']}:{eff}" if eff else f"{sid}:{item['code']}"
    if sid == "hira_notices":
        blt = item.get("board_article_id")
        if not blt:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(str(item.get("url") or "")).query)
            blt = qs.get("brdBltNo", [None])[0]
        if blt:
            return f"hira_notices:brdBltNo:{blt}"
    if sid == "nhis_copay":
        art = item.get("board_article_id")
        if not art:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(str(item.get("url") or "")).query)
            art = qs.get("articleNo", [None])[0]
        if art:
            return f"nhis_copay:articleNo:{art}"
    if sid == "fda_medwatch":
        if entity_uuid := str(item.get("fda_entity_uuid") or "").strip():
            return f"fda_medwatch:uuid:{entity_uuid}"
        if item.get("url"):
            return f"fda_medwatch:{_canonical_url_for_id(str(item['url']))}"
    if sid == "mfds_device_recall_api" and item.get("dept_receipt_no"):
        return f"mfds_device_recall_api:{item['dept_receipt_no']}:{item.get('recall_item_seq') or '1'}"
    if sid in {"mfds_safety_api", "mfds_drug_recall_api", "mfds_device_recall_api"}:
        pub = str(item.get("published_at") or "")
        return f"{sid}:{_canonical_url_for_id(str(item.get('url') or ''))}:{pub}:{item.get('title', '')[:120]}"
    return f"{sid}:{_canonical_url_for_id(str(item.get('url') or ''))}:{item.get('title', '')[:80]}"


def _candidate_fingerprint(item: dict[str, Any]) -> str:
    payload = {
        "title": item.get("title", ""),
        "published_at": item.get("published_at", ""),
        "effective_from": item.get("effective_from", ""),
        "pay_type": item.get("pay_type", ""),
        "listed_ceiling_krw": item.get("listed_ceiling_krw"),
        "unit": item.get("unit", ""),
        "api_relative_points": item.get("api_relative_points"),
        "status": item.get("status", ""),
        "prec_seq": item.get("prec_seq", ""),
        "attachments": item.get("attachments", ""),
    }
    if item.get("rss_updated_at") or item.get("rss_update_title"):
        payload["rss_updated_at"] = item.get("rss_updated_at", "")
        payload["rss_update_title"] = item.get("rss_update_title", "")
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _load_state(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {"schema_version": RECEIPT_SCHEMA_VERSION, "sources": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
        raise TypeError(f"invalid signal state file: {path}")
    return data


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _format_utc(dt_obj: datetime) -> str:
    return dt_obj.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_iso_to_kst_date(ts: str | None) -> date | None:
    if not ts:
        return None
    try:
        dt_obj = datetime.fromisoformat(ts)
        if dt_obj.tzinfo is None:
            dt_obj = dt_obj.replace(tzinfo=UTC)
        return dt_obj.astimezone(KST).date()
    except ValueError:
        return None


def _deduplicate_partition_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        cid = _candidate_identity(row)
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = dict(row)
        else:
            kws = sorted(
                set(existing.get("matched_keywords") or [])
                | set(row.get("matched_keywords") or [])
            )
            # When duplicate RSS-only entries share an identity, keep the newer-dated RSS entry.
            replace = False
            if (
                existing.get("alert_kind") == "medwatch_rss"
                and row.get("alert_kind") == "medwatch_rss"
            ):
                old_dt = _parse_fda_date(str(existing.get("published_at") or ""))
                new_dt = _parse_fda_date(str(row.get("published_at") or ""))
                if new_dt is not None and (old_dt is None or new_dt > old_dt):
                    replace = True
            if replace:
                upgraded = dict(row)
                if kws:
                    upgraded["matched_keywords"] = kws
                by_id[cid] = upgraded
            elif kws:
                existing["matched_keywords"] = kws
    return list(by_id.values())


def _classify_source_status(meta: _SourceOutcome) -> str:
    if meta.error and meta.partitions_total > 1 and meta.partitions_succeeded > 0:
        return "partial_failure"
    if meta.error:
        return "failed"
    if not meta.coverage_complete or meta.coverage_gap:
        return "coverage_gap"
    return "ok"


def fetch_signals(
    *,
    since: date | None = None,
    only: set[str] | None = None,
    timeout: float = 20.0,
    state_path: Path | None = None,
    receipt_path: Path | None = None,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
    max_pages: int = DEFAULT_MAX_PAGES,
    retry_failed: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Deterministically collect candidate signals with per-source checkpoints, overlap, and durable receipts."""
    if overlap_days < 0:
        raise ValueError("overlap_days must be >= 0")
    if max_pages < 1:
        raise ValueError("max_pages must be >= 1")
    if retry_failed and state_path is None:
        raise ValueError("--retry-failed requires --state")

    run_dt = (now or datetime.now(UTC)).astimezone(UTC)
    run_iso = _format_utc(run_dt)
    run_date_kst = run_dt.astimezone(KST).date()
    default_cutoff = since or (run_date_kst - timedelta(days=14))

    selected = sorted(only) if only else sorted(SOURCE_REGISTRY.keys())
    unknown = set(selected) - set(SOURCE_REGISTRY.keys())
    if unknown:
        raise ValueError(f"unknown signal source_id: {', '.join(sorted(unknown))}")

    state = _load_state(state_path)
    state_sources: dict[str, dict[str, Any]] = state.setdefault("sources", {})

    plan: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []
    for sid in selected:
        prev = state_sources.get(sid) or {}
        # Never seed enumeration watermarks from HTTP probe timestamps in sources.jsonl.
        prev_success = prev.get("last_success_at")

        pending = prev.get("pending_retry") if isinstance(prev.get("pending_retry"), dict) else None
        prev_status = prev.get("last_status")
        if retry_failed and prev_status == "ok" and not pending:
            plan[sid] = {
                "action": "reuse",
                "prev": prev,
                "prev_success": prev_success,
                "cutoff": date.fromisoformat(prev["last_window_since"])
                if prev.get("last_window_since")
                else default_cutoff,
                "basis": "retry_reused",
                "only_partitions": None,
                "pending": None,
            }
            continue

        only_partitions: set[str] | None = None
        if retry_failed and pending and pending.get("failed_partitions"):
            only_partitions = set(pending["failed_partitions"])
            source_cutoff = (
                date.fromisoformat(pending["window_since"])
                if pending.get("window_since")
                else default_cutoff
            )
            window_basis = "retry_failed_partitions"
        elif retry_failed and since is None and prev.get("last_window_since"):
            source_cutoff = date.fromisoformat(prev["last_window_since"])
            window_basis = "retry_failed_window"
        elif since is not None:
            source_cutoff = since
            window_basis = "explicit_since"
        elif prev_success is not None and state_path is not None:
            prev_day = _parse_iso_to_kst_date(prev_success)
            if prev_day is not None:
                source_cutoff = prev_day - timedelta(days=overlap_days)
                window_basis = "state_checkpoint"
            else:
                source_cutoff = default_cutoff
                window_basis = "default_lookback"
        else:
            source_cutoff = default_cutoff
            window_basis = "default_lookback"

        plan[sid] = {
            "action": "fetch",
            "prev": prev,
            "prev_success": prev_success,
            "cutoff": source_cutoff,
            "basis": window_basis,
            "only_partitions": only_partitions,
            "pending": pending if retry_failed else None,
        }
        to_fetch.append(sid)

    def _prev_fda_url_map(prev_entry: dict[str, Any] | None) -> dict[str, str]:
        if not isinstance(prev_entry, dict):
            return {}
        raw_map = prev_entry.get("fda_url_to_cid")
        if not isinstance(raw_map, dict):
            return {}
        return {
            _canonical_url_for_id(str(k)): str(v).strip()
            for k, v in raw_map.items()
            if str(k).strip() and str(v).strip()
        }

    def _prev_fda_rss_updates(
        prev_entry: dict[str, Any] | None,
    ) -> dict[str, dict[str, str]]:
        if not isinstance(prev_entry, dict):
            return {}
        raw_map = prev_entry.get("fda_rss_updates")
        if not isinstance(raw_map, dict):
            return {}
        return {
            str(k): {
                "published_at": str(v.get("published_at") or "").strip(),
                "title": str(v.get("title") or "").strip(),
            }
            for k, v in raw_map.items()
            if str(k).strip() and isinstance(v, dict)
        }

    def _run_source(sid: str) -> tuple[list[dict[str, Any]], dict[str, str], _SourceOutcome]:
        spec = SOURCE_REGISTRY[sid]
        cfg = plan[sid]
        meta = _SourceOutcome()
        raw_prev_seen = cfg["prev"].get("seen") if isinstance(cfg["prev"], dict) else None
        prev_seen_map = (
            {str(k): str(v) for k, v in raw_prev_seen.items()}
            if isinstance(raw_prev_seen, dict)
            else {}
        )
        prev_url_to_cid = _prev_fda_url_map(cfg["prev"]) if sid == "fda_medwatch" else None
        prev_rss_updates = _prev_fda_rss_updates(cfg["prev"]) if sid == "fda_medwatch" else None
        if _fetch_one_source is _DEFAULT_FETCH_ONE_SOURCE:
            items, local_errors = _fetch_one_source(
                sid,
                spec,
                cfg["cutoff"],
                timeout,
                max_pages=max_pages,
                only_partitions=cfg["only_partitions"],
                prev_seen=prev_seen_map,
                prev_url_to_cid=prev_url_to_cid,
                prev_rss_updates=prev_rss_updates,
                outcome=meta,
            )
        else:
            items, local_errors = _fetch_one_source(sid, spec, cfg["cutoff"], timeout)
            if sid in local_errors:
                meta.error = local_errors[sid]
                meta.coverage_complete = False
                meta.partitions_succeeded = 0
            else:
                meta.rows_scanned = len(items)
        return items, local_errors, meta

    fetched: dict[str, tuple[list[dict[str, Any]], dict[str, str], _SourceOutcome]] = {}
    if len(to_fetch) == 1:
        sid = to_fetch[0]
        fetched[sid] = _run_source(sid)
    elif len(to_fetch) > 1:
        max_workers = min(len(to_fetch), 8)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {sid: pool.submit(_run_source, sid) for sid in to_fetch}
            fetched = {sid: fut.result() for sid, fut in futures.items()}

    all_signals: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    source_receipts: dict[str, dict[str, Any]] = {}
    required_failures: list[str] = []
    optional_failures: list[str] = []
    coverage_gap_sources: list[str] = []
    retry_sources: list[str] = []
    sources_ok = 0
    sources_reused = 0
    sources_failed = 0

    for sid in selected:
        spec = SOURCE_REGISTRY[sid]
        cfg = plan[sid]
        prev = cfg["prev"]
        prev_success = cfg["prev_success"]
        prev_seen: dict[str, str] = (
            dict(prev.get("seen")) if isinstance(prev.get("seen"), dict) else {}
        )

        if cfg["action"] == "reuse":
            sources_reused += 1
            sources_ok += 1
            reused_items = list(prev.get("last_signals") or [])
            reused_new_count = sum(
                1 for row in reused_items if row.get("change_status") in {"new", "changed"}
            )
            all_signals.extend(reused_items)
            prev_receipt = prev.get("last_receipt") if isinstance(prev.get("last_receipt"), dict) else {}
            source_receipts[sid] = {
                **prev_receipt,
                "source_id": sid,
                "required": spec.required,
                "freshness_source_id": spec.freshness_source_id,
                "status": "ok",
                "reused_from_state": True,
                "previous_last_success_at": prev_success,
                "last_success_at": prev_success,
                "last_attempt_at": prev.get("last_attempt_at") or prev_success,
                "candidate_count": len(reused_items),
                "new_or_changed_count": reused_new_count,
                "error": None,
                "coverage_gap": None,
            }
            continue

        items, local_errors, meta = fetched[sid]
        pending = cfg["pending"]
        reused_cached_partitions = False
        pending_started_at: str | None = None
        if pending and cfg["only_partitions"] is not None:
            prior_succeeded = list(pending.get("succeeded_partitions") or [])
            reused_cached_partitions = bool(prior_succeeded)
            pending_started_at = pending.get("attempt_started_at")
            merged_by_part: dict[str, list[dict[str, Any]]] = dict(
                pending.get("partial_by_partition") or {}
            )
            merged_by_part.update(meta.partial_by_partition)
            merged_succeeded = sorted(
                set(prior_succeeded) | set(meta.succeeded_partitions)
            )
            still_failed = sorted(
                (set(pending.get("failed_partitions") or []) - set(meta.succeeded_partitions))
                | set(meta.failed_partitions)
            )
            meta.succeeded_partitions = merged_succeeded
            meta.failed_partitions = still_failed
            meta.partitions_succeeded = len(merged_succeeded)
            meta.partitions_total = max(
                meta.partitions_total, len(merged_succeeded) + len(still_failed)
            )
            meta.partial_by_partition = merged_by_part
            merged_rows: list[dict[str, Any]] = []
            for part_rows in merged_by_part.values():
                merged_rows.extend(part_rows)
            merged_rows.extend(items)
            items = _deduplicate_partition_rows(merged_rows)
            for item in items:
                item.setdefault("license_class", spec.license_class)
                item.setdefault("private_fulltext_only", spec.private_fulltext_only)
            if not still_failed and not meta.coverage_gap:
                meta.error = None
                meta.coverage_complete = True
                local_errors.pop(sid, None)
            elif still_failed:
                meta.coverage_complete = False

        if local_errors:
            errors.update(local_errors)

        status = _classify_source_status(meta)
        is_complete_ok = status == "ok" and meta.coverage_complete

        prev_url_to_cid = _prev_fda_url_map(prev) if sid == "fda_medwatch" else {}
        reconciled_url_to_cid = (
            prev_url_to_cid | meta.fda_url_to_cid if sid == "fda_medwatch" else {}
        )
        legacy_fda_fps: dict[str, set[str]] = {}
        if sid == "fda_medwatch":
            for k, v in prev_seen.items():
                if parsed_leg := _parse_fda_legacy_key(k):
                    old_url, _ = parsed_leg
                    legacy_fda_fps.setdefault(f"fda_medwatch:{old_url}", set()).add(v)
                    if mapped_cid := reconciled_url_to_cid.get(old_url):
                        legacy_fda_fps.setdefault(mapped_cid, set()).add(v)

        annotated_items: list[dict[str, Any]] = []
        new_seen_map: dict[str, str] = {}
        new_or_changed_count = 0
        for row in items:
            enriched = dict(row)
            cid = _candidate_identity(enriched)
            fp = _candidate_fingerprint(enriched)
            enriched["candidate_id"] = cid
            enriched["fingerprint"] = fp
            prior_fp = prev_seen.get(cid)
            legacy_fps: set[str] | None = None
            if prior_fp is None and sid == "fda_medwatch":
                legacy_fps = legacy_fda_fps.get(cid)
                if not legacy_fps and enriched.get("url"):
                    legacy_fps = legacy_fda_fps.get(
                        f"fda_medwatch:{_canonical_url_for_id(str(enriched['url']))}"
                    )
            if state_path is None or (prior_fp is None and not legacy_fps):
                change_status = "new"
            elif prior_fp is not None:
                change_status = "changed" if prior_fp != fp else "unchanged"
            else:
                change_status = "unchanged" if fp in (legacy_fps or set()) else "changed"
            enriched["change_status"] = change_status
            if change_status in {"new", "changed"}:
                new_or_changed_count += 1
            new_seen_map[cid] = fp
            annotated_items.append(enriched)

        all_signals.extend(annotated_items)

        if is_complete_ok:
            # When merging cached partitions from an earlier partial attempt, keep that
            # earlier attempt's timestamp as the safe source-wide coverage boundary.
            new_last_success = (
                pending_started_at
                if reused_cached_partitions and pending_started_at
                else run_iso
            )
        else:
            new_last_success = prev_success
        if is_complete_ok:
            sources_ok += 1
        else:
            sources_failed += 1
            retry_sources.append(sid)
            if spec.required:
                required_failures.append(sid)
            else:
                optional_failures.append(sid)
            if meta.coverage_gap or not meta.coverage_complete:
                coverage_gap_sources.append(sid)

        src_receipt = {
            "source_id": sid,
            "required": spec.required,
            "freshness_source_id": spec.freshness_source_id,
            "status": status,
            "reused_from_state": False,
            "previous_last_success_at": prev_success,
            "last_success_at": new_last_success,
            "last_attempt_at": run_iso,
            "window": {
                "since": cfg["cutoff"].isoformat(),
                "until": run_date_kst.isoformat(),
                "overlap_days": overlap_days,
                "basis": cfg["basis"],
                "mode": meta.mode,
            },
            "enumeration": {
                "pages_fetched": meta.pages_fetched,
                "rows_scanned": meta.rows_scanned,
                "oldest_seen_date": meta.oldest_seen_date,
                "newest_seen_date": meta.newest_seen_date,
                "cursor_before": prev.get("cursor"),
                "cursor_after": meta.cursor_after if is_complete_ok else prev.get("cursor"),
                "partitions_total": meta.partitions_total,
                "partitions_succeeded": meta.partitions_succeeded,
                "failed_partitions": sorted(meta.failed_partitions),
                "coverage_complete": is_complete_ok,
            },
            "candidate_count": len(annotated_items),
            "new_or_changed_count": new_or_changed_count,
            "error": meta.error,
            "coverage_gap": meta.coverage_gap,
        }
        source_receipts[sid] = src_receipt

        if state_path is not None:
            updated_entry: dict[str, Any] = {
                "last_success_at": new_last_success,
                "last_attempt_at": run_iso,
                "last_status": status,
                "last_window_since": cfg["cutoff"].isoformat(),
                "cursor": meta.cursor_after if is_complete_ok else prev.get("cursor"),
                "seen": (meta.baseline_seen | prev_seen | new_seen_map)
                if is_complete_ok
                else prev_seen,
                "last_signals": annotated_items if is_complete_ok else [],
                "last_receipt": src_receipt,
            }
            if sid == "fda_medwatch":
                merged_url_map = reconciled_url_to_cid if is_complete_ok else prev_url_to_cid
                if merged_url_map:
                    updated_entry["fda_url_to_cid"] = merged_url_map
                prev_rss_map = _prev_fda_rss_updates(prev)
                merged_rss_map = (
                    (prev_rss_map | meta.fda_rss_updates) if is_complete_ok else prev_rss_map
                )
                if merged_rss_map:
                    updated_entry["fda_rss_updates"] = merged_rss_map
            if not is_complete_ok and meta.partitions_total > 1 and meta.failed_partitions:
                updated_entry["pending_retry"] = {
                    "attempt_started_at": pending_started_at or run_iso,
                    "run_date_kst": run_date_kst.isoformat(),
                    "window_since": cfg["cutoff"].isoformat(),
                    "succeeded_partitions": sorted(meta.succeeded_partitions),
                    "failed_partitions": sorted(meta.failed_partitions),
                    "partial_by_partition": meta.partial_by_partition,
                }
            state_sources[sid] = updated_entry

    all_signals = _deduplicate_court_signals(all_signals)
    new_or_changed_signals = [
        row for row in all_signals if row.get("change_status") in {"new", "changed"}
    ]
    new_or_changed_total = len(new_or_changed_signals)

    required_complete = len(required_failures) == 0
    all_complete = len(required_failures) == 0 and len(optional_failures) == 0
    if not required_complete:
        outcome_label = (
            "candidates_found_with_gaps" if new_or_changed_total > 0 else "failed"
        )
    elif new_or_changed_total > 0:
        outcome_label = "candidates_found"
    elif not all_complete:
        outcome_label = "no_change_with_optional_gaps"
    else:
        outcome_label = "no_change"

    is_clean_no_op = outcome_label == "no_change"
    if retry_failed:
        run_basis = "retry_failed"
    elif since is not None:
        run_basis = "explicit_since"
    elif state_path is not None:
        run_basis = "state_checkpoint"
    else:
        run_basis = "default_lookback"

    receipt = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "run_at": run_iso,
        "run_date_kst": run_date_kst.isoformat(),
        "basis": run_basis,
        "overlap_days": overlap_days,
        "max_pages": max_pages,
        "retry_mode": retry_failed,
        "outcome": outcome_label,
        "is_clean_no_op": is_clean_no_op,
        "required_complete": required_complete,
        "all_complete": all_complete,
        "counts": {
            "sources_total": len(selected),
            "sources_ok": sources_ok,
            "sources_reused": sources_reused,
            "sources_failed": sources_failed,
            "required_failures": len(required_failures),
            "optional_failures": len(optional_failures),
            "coverage_gaps": len(coverage_gap_sources),
            "candidates_total": len(all_signals),
            "candidates_new_or_changed": new_or_changed_total,
        },
        "required_failures": required_failures,
        "optional_failures": optional_failures,
        "coverage_gaps": coverage_gap_sources,
        "retry_sources": retry_sources,
        "sources": source_receipts,
    }

    if state_path is not None:
        state["schema_version"] = RECEIPT_SCHEMA_VERSION
        state["updated_at"] = run_iso
        state["last_run_date_kst"] = run_date_kst.isoformat()
        state["last_outcome"] = outcome_label
        _write_json_atomic(state_path, state)
    if receipt_path is not None:
        _write_json_atomic(receipt_path, receipt)

    return {
        "since": default_cutoff.isoformat(),
        "sources_checked": selected,
        "signal_count": len(all_signals),
        "new_or_changed_count": new_or_changed_total,
        "signals": all_signals,
        "new_or_changed_signals": new_or_changed_signals,
        "errors": errors,
        "receipt": receipt,
    }


def _normalize_clause(text: str) -> str:
    """Normalize cosmetic whitespace/punctuation while preserving numeric decimals and range hyphens."""
    # Remove spaces and non-numeric punctuation, but keep `.` and `-`/`–`/`—`/`~` between digits (e.g. 1.0 mg, 1-2주).
    cleaned = re.sub(r"\s+", "", text)
    cleaned = re.sub(r"[·•ㆍ(),]+", "", cleaned)
    cleaned = re.sub(r"(?<!\d)[.\-–—]+|[.\-–—]+(?!\d)", "", cleaned)
    return cleaned.strip()


_CLAUSE_MARKER = re.compile(r"^([가-힣]|[0-9]+|[①-⑳]|[a-zA-Z])[.)]\s*")


def _clause_marker(text: str) -> str | None:
    m = _CLAUSE_MARKER.match(text.strip())
    return m.group(1) if m else None


def diff_clauses(old_text: str, new_text: str) -> list[dict[str, str]]:
    """Classify line/clause changes into new, rescinded, carry_forward, editorial_wording, or substantive_change."""
    old_lines = [ln.strip() for ln in old_text.splitlines() if ln.strip()]
    new_lines = [ln.strip() for ln in new_text.splitlines() if ln.strip()]
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    changes: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for ln in new_lines[j1:j2]:
                changes.append({"change_kind": "carry_forward", "before": ln, "after": ln})
        elif tag == "insert":
            for ln in new_lines[j1:j2]:
                changes.append({"change_kind": "new", "before": "", "after": ln})
        elif tag == "delete":
            for ln in old_lines[i1:i2]:
                changes.append({"change_kind": "rescinded", "before": ln, "after": ""})
        elif tag == "replace":
            old_chunk = old_lines[i1:i2]
            new_chunk = new_lines[j1:j2]
            paired = min(len(old_chunk), len(new_chunk))
            for idx in range(paired):
                before, after = old_chunk[idx], new_chunk[idx]
                m_old, m_new = _clause_marker(before), _clause_marker(after)
                if m_old and m_new and m_old != m_new:
                    changes.append({"change_kind": "rescinded", "before": before, "after": ""})
                    changes.append({"change_kind": "new", "before": "", "after": after})
                else:
                    kind = (
                        "editorial_wording"
                        if _normalize_clause(before) == _normalize_clause(after)
                        else "substantive_change"
                    )
                    changes.append({"change_kind": kind, "before": before, "after": after})
            for ln in old_chunk[paired:]:
                changes.append({"change_kind": "rescinded", "before": ln, "after": ""})
            for ln in new_chunk[paired:]:
                changes.append({"change_kind": "new", "before": "", "after": ln})
    return changes


def parse_notice(
    path: Path,
    *,
    kind: str = "auto",
    undated_period: tuple[date, date] | None = None,
) -> dict[str, Any]:
    """Read a drug notice, DRG schedule, or HTML notice or case from the cache."""
    resolved = path.resolve(strict=True)
    suffix = resolved.suffix.lower()
    mode = kind
    annex = None
    if mode == "auto":
        if suffix in {".hwp", ".hwpx"}:
            mode = "hwp"
        elif suffix == ".zip":
            annex = parse_drug_zip(resolved)
            mode = "hwp" if annex is not None else "drg-zip"
        elif suffix == ".xlsx":
            mode = "drg-xlsx"
        elif suffix in {".html", ".htm"}:
            mode = "html"
        else:
            raise ValueError(f"cannot infer notice kind from extension: {suffix}")

    if mode == "hwp":
        rows = annex if annex is not None else parse_hwp(resolved)
        return {
            "kind": "hwp",
            "path": str(resolved),
            "clause_count": len(rows),
            "clauses": [asdict(r) for r in rows],
        }
    if mode == "drg-zip":
        rows = parse_drg_zip(resolved, undated_period=undated_period)
        return {
            "kind": "drg-zip",
            "path": str(resolved),
            "row_count": len(rows),
            "sample": [asdict(r) for r in rows[:10]],
        }
    if mode == "drg-xlsx":
        rows = parse_drg_xlsx(resolved, undated_period=undated_period)
        return {
            "kind": "drg-xlsx",
            "path": str(resolved),
            "row_count": len(rows),
            "sample": [asdict(r) for r in rows[:10]],
        }
    if mode == "html":
        html = resolved.read_text(encoding="utf-8", errors="replace")
        if "공개심의사례" in html or "심의내용" in html:
            parsed = parse_dme_case(html)
            return {
                "kind": "hira_case_html",
                "path": str(resolved),
                "case": asdict(parsed),
            }
        if "의약품안전나라" in html or "심사결과" in html:
            parsed = parse_mfds_review(html)
            return {
                "kind": "mfds_review_html",
                "path": str(resolved),
                "review": asdict(parsed),
            }
        parsed = parse_hira_html_notice(html)
        return {
            "kind": "hira_notice_html",
            "path": str(resolved),
            "notice": asdict(parsed),
        }
    raise ValueError(f"unsupported notice kind: {mode}")
