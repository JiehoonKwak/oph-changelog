"""Deterministic candidate signal fetcher, clause diff helper, and notice parser entrypoint.

Separates deterministic upstream retrieval/parsing from clinical editorial curation.
Never mirrors copyrighted or KOGL Type 4 source bodies into tracked Git; every signal carries its
upstream license policy and whether full-text archiving belongs in a separate private overlay.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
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
    ),
    "hira_case_reviews": SourceSpec(
        "hira_case_reviews",
        "심평원 심의사례공개",
        "kr_coverage",
        "https://www.hira.or.kr/rc/insu/insuadtcrtr/InsuAdtCrtrList.do?pgmid=HIRAA030069000410",
        "kogl_4_link_only",
        True,
        notes="공개일 기준 제목 검색. 인정 여부와 심의 사유는 원문에서 확인",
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
    ),
    "mfds_device_recall_api": SourceSpec(
        "mfds_device_recall_api",
        "식약처 의료기기 회수·판매중지(OpenAPI/RSS)",
        "kr_safety",
        "https://apis.data.go.kr/1471000/MdlpRtrvlSleStpgeInfoService04/getCompanyNameList04",
        "cc0",
        False,
        "DATA_GO_KR_KEY",
        "인공수정체·점탄물질·수술팩 제조번호 단위 리콜; 미설정 시 RSS 폴백",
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
    ),
    "nhis_copay": SourceSpec(
        "nhis_copay",
        "건보공단 본인일부부담금 산정특례 기준(희귀안질환)",
        "kr_coverage",
        "https://www.nhis.or.kr/lm/lmxsrv/law/lawFullContent.do?SEQ=45",
        "copyright_exempt_kr_law",
        False,
        None,
        "희귀안질환 필수검사조합 및 산정특례 본인부담률 변동",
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
    ),
    "kca_dispute": SourceSpec(
        "kca_dispute",
        "한국소비자원 분쟁조정 결정 사례",
        "kr_dispute",
        "https://www.kca.go.kr/odr/cm/in/exmplBjItem.do",
        "proprietary_metadata_only",
        True,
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
    ),
    "fda_medwatch": SourceSpec(
        "fda_medwatch",
        "FDA MedWatch Safety Alerts RSS",
        "intl_safety",
        "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/medwatch/rss.xml",
        "cc0",
        False,
        None,
        "안과 안전성 경고·리콜 실시간 RSS",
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
    ),
    "ajcc": SourceSpec(
        "ajcc",
        "AJCC 암 병기 체계 개정",
        "intl_evidence",
        "https://www.facs.org/quality-programs/cancer-programs/american-joint-committee-on-cancer/version-9/",
        "proprietary_metadata_only",
        True,
    ),
    "uicc": SourceSpec(
        "uicc",
        "UICC TNM 병기 체계 개정",
        "intl_evidence",
        "https://www.uicc.org/resources/tnm/publications-resources",
        "proprietary_metadata_only",
        True,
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
    ),
}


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


def fetch_bytes(url: str, *, timeout: float = 20.0) -> bytes:
    """Use system TLS trust and preserve the original bytes for attachment digests."""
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
        input=f"url = {json.dumps(url, ensure_ascii=False)}\n".encode(),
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


def _matches(text: str, keywords: tuple[str, ...]) -> list[str]:
    # Adjacent syllables in credentials (회계사시험) and policy/proposal nouns (사안과, 법안과, 제1안과) are not ophthalmic terms.
    low = re.sub(r"사\s*시험|(?:제?\d+|사|법|방|제|초|대|현|개정|수정)안과", "", text.lower())
    return [kw for kw in keywords if kw.lower() in low]


def _fetch_pubmed_tier1(since: date, timeout: float) -> list[dict[str, Any]]:
    mindate = since.strftime("%Y/%m/%d")
    maxdate = date.today().strftime("%Y/%m/%d")
    esearch_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
        + urllib.parse.urlencode(
            {
                "db": "pubmed",
                "term": PUBMED_TIER1_QUERY,
                "datetype": "edat",
                "mindate": mindate,
                "maxdate": maxdate,
                "retmax": 25,
                "sort": "pub_date",
                "retmode": "json",
            }
        )
    )
    ids = json.loads(_http_get(esearch_url, timeout=timeout)).get("esearchresult", {}).get("idlist", [])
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
        out.append(
            {
                "source_id": "pubmed_tier1",
                "title": item.get("title", "").strip(),
                "journal": item.get("source", ""),
                "published_at": item.get("pubdate", ""),
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "pmid": pmid,
            }
        )
    return out


def _fetch_fda_medwatch(timeout: float) -> list[dict[str, Any]]:
    xml_text = _http_get(SOURCE_REGISTRY["fda_medwatch"].url, timeout=timeout)
    root = ET.fromstring(xml_text)
    out = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        hits = _matches(f"{title} {desc}", OPHTHO_EN_KEYWORDS)
        if hits:
            out.append(
                {
                    "source_id": "fda_medwatch",
                    "title": title,
                    "published_at": (item.findtext("pubDate") or "").strip(),
                    "url": (item.findtext("link") or "").strip(),
                    "matched_keywords": hits[:5],
                }
            )
    return out


def _fetch_openfda_drugs(since: date, timeout: float) -> list[dict[str, Any]]:
    since_str = since.strftime("%Y%m%d")
    today_str = date.today().strftime("%Y%m%d")
    search = f'(products.route:"OPHTHALMIC"+OR+products.route:"INTRAVITREAL")+AND+submissions.submission_status_date:[{since_str}+TO+{today_str}]'
    url = f"https://api.fda.gov/drug/drugsfda.json?search={search}&limit=20"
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
    out = []
    for row in data.get("results", []):
        products = row.get("products") or []
        names = sorted({p.get("brand_name", "") for p in products if p.get("brand_name")})
        latest_sub = max(
            row.get("submissions") or [{}],
            key=lambda s: s.get("submission_status_date", ""),
        )
        out.append(
            {
                "source_id": "openfda_drugs",
                "title": f"{', '.join(names[:3])} ({row.get('application_number', '')}) — {latest_sub.get('submission_type', '')} {latest_sub.get('submission_status', '')}",
                "published_at": latest_sub.get("submission_status_date", ""),
                "url": f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo={re.sub(r'^[A-Za-z]+', '', str(row.get('application_number', '')))}",
            }
        )
    return out


def _fetch_ema_medicines(since: date, timeout: float) -> list[dict[str, Any]]:
    raw = json.loads(_http_get(SOURCE_REGISTRY["ema_medicines"].url, timeout=max(timeout, 30.0)))
    since_iso = since.isoformat()
    out = []
    for item in raw if isinstance(raw, list) else []:
        atc = str(item.get("atc_code_human") or "")
        if not atc.startswith("S01"):
            continue
        updated = str(
            item.get("last_updated_date")
            or item.get("revision_date")
            or item.get("marketing_authorisation_date")
            or ""
        )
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
    return out


def _fetch_mfds_rss(source_id: str, brd_id: str, timeout: float) -> list[dict[str, Any]]:
    xml_text = _http_get(
        f"https://www.mfds.go.kr/www/rss/brd.do?brdId={brd_id}", timeout=timeout
    )
    root = ET.fromstring(xml_text)
    out = []
    for item in root.findall(".//item")[:40]:
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        hits = _matches(f"{title} {desc}", OPHTHO_KO_KEYWORDS)
        if hits:
            out.append(
                {
                    "source_id": source_id,
                    "title": title,
                    "published_at": (item.findtext("pubDate") or "").strip(),
                    "url": (item.findtext("link") or "").strip(),
                    "matched_keywords": hits[:5],
                }
            )
    return out


def _data_go_kr_items(
    endpoint: str,
    key: str,
    timeout: float,
    query: dict[str, str],
    max_pages: int = 3,
) -> Iterator[ET.Element]:
    rows = 100
    for page in range(1, max_pages + 1):
        params = urllib.parse.urlencode(
            {"serviceKey": urllib.parse.unquote(key), "numOfRows": rows, "pageNo": page, **query}
        )
        root = ET.fromstring(_http_get(f"{endpoint}?{params}", timeout=timeout))
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
        if code and code != "00":
            # Do not relay upstream messages which may echo request credentials.
            raise RuntimeError(f"data.go.kr error {code if code.isdecimal() else 'unknown'}")
        items = root.findall(".//item")
        yield from items
        total = (root.findtext(".//totalCount") or "").strip()
        if len(items) < rows or (total.isdigit() and page * rows >= int(total)):
            break


def _fetch_mfds_xml(
    source_id: str,
    endpoint: str,
    title_tags: tuple[str, ...],
    date_tags: tuple[str, ...],
    timeout: float,
    *,
    fallback_rss: str | None = None,
) -> list[dict[str, Any]]:
    key = _env("DATA_GO_KR_KEY")
    if not key:
        if fallback_rss:
            return _fetch_mfds_rss(source_id, fallback_rss, timeout)
        raise RuntimeError("DATA_GO_KR_KEY not set in environment or ~/.env")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    try:
        for item in _data_go_kr_items(endpoint, key, timeout, {}):
            blob = " ".join((el.text or "").strip() for el in item)
            hits = _matches(blob, OPHTHO_KO_KEYWORDS)
            if not hits:
                continue
            title = next(
                ((item.findtext(t) or "").strip() for t in title_tags if item.findtext(t)),
                blob[:120],
            )
            pub = next(
                ((item.findtext(t) or "").strip() for t in date_tags if item.findtext(t)),
                "",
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
            return _fetch_mfds_rss(source_id, fallback_rss, timeout)
        raise
    return out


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
    spec: SourceSpec, timeout: float, errors: dict[str, str]
) -> list[dict[str, Any]]:
    key = _env("DATA_GO_KR_KEY")
    if not key:
        raise RuntimeError("DATA_GO_KR_KEY not set in environment or ~/.env")
    out: dict[tuple[str, str], dict[str, Any]] = {}
    failures: list[str] = []
    # HIRA searches prefixes. Only accept exact codes from the same catalog snapshot,
    # including priced readings but excluding other modifiers in the response.
    if spec.source_id == "hira_fee_api":
        codes = read_hira_fee_codes()
        queries = tuple(("mdfeeCd", prefix) for prefix in sorted({c[:5] for c in codes}))
    else:
        queries = _HIRA_QUERIES[spec.source_id]
    consecutive_transport_failures = 0
    total_transport_failures = 0
    for idx, (field, term) in enumerate(queries):
        try:
            for item in _data_go_kr_items(spec.url, key, timeout, {field: term}, max_pages=2):
                match = (item.findtext(field) or "").strip()
                if field == "mdfeeCd":
                    matches = match.startswith(term) and match in codes
                else:
                    matches = term in match if field == "itmNm" else term == match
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
                out.setdefault((code, start), row)
            consecutive_transport_failures = 0
        except (RuntimeError, ET.ParseError, ValueError) as exc:
            failures.append(f"{term} ({exc})")
            if isinstance(exc, _HttpFailure) and exc.status == 0:
                consecutive_transport_failures += 1
                total_transport_failures += 1
                remaining = len(queries) - idx - 1
                if (consecutive_transport_failures >= 2 or total_transport_failures >= 4) and remaining > 0:
                    failures.append(f"aborted {remaining} remaining queries after transport timeouts")
                    break
            else:
                consecutive_transport_failures = 0
    if failures:
        errors[spec.source_id] = ", ".join(failures)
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
    since: date, timeout: float, errors: dict[str, str]
) -> list[dict[str, Any]]:
    oc = _env("MOLEG_OC")
    if not oc:
        raise RuntimeError("MOLEG_OC not set in environment or ~/.env")
    by_key: dict[str, dict[str, Any]] = {}
    failures: list[str] = []
    page_size = 100
    for term in _COURT_PREC_QUERIES:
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
                break
            items = root.findall(".//prec")
            if not items:
                break
            oldest_valid: date | None = None
            for item in items:
                seq = (item.findtext("판례일련번호") or "").strip()
                court = _normalize_court_name(item.findtext("법원명") or "")
                raw_docket = (item.findtext("사건번호") or "").strip()
                kind = (item.findtext("사건종류명") or "").strip()
                title = " ".join((item.findtext("사건명") or "").split())
                decided = _parse_kr_date(item.findtext("선고일자") or "")
                if decided and (oldest_valid is None or decided < oldest_valid):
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

    verified: list[dict[str, Any]] = []
    for record in by_key.values():
        if set(record["matched_keywords"]) <= _AMBIGUOUS_COURT_QUERIES:
            try:
                if not _verify_law_prec_ophthalmic(oc, record["prec_seq"], timeout):
                    continue
            except (RuntimeError, ET.ParseError) as exc:
                failures.append(f"detail:{record['prec_seq']} ({exc})")
                continue
        verified.append(record)
    if failures:
        errors["law_prec_api"] = ", ".join(failures)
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
    since: date, timeout: float, errors: dict[str, str]
) -> list[dict[str, Any]]:
    base_list = "https://www.scourt.go.kr/portal/dcboard/DcNewsListAction.work"
    base_view = "https://www.scourt.go.kr/portal/dcboard/DcNewsViewAction.work"
    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    court_codes: dict[str, str] = {}
    failures: list[str] = []
    for term in _SCOURT_MAJOR_QUERIES:
        encoded = urllib.parse.quote(term.encode("euc-kr"))
        url = f"{base_list}?gubun=44&searchOption=&searchWord={encoded}"
        try:
            html = _http_get(url, timeout=timeout, encoding="euc-kr")
        except RuntimeError as exc:
            failures.append(f"{term} ({exc})")
            continue
        soup = BeautifulSoup(html, "html.parser")
        if not court_codes:
            court_codes = _parse_scourt_court_codes(soup)
        for tr in soup.select("table tbody tr"):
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
            continue
        full_title = fields.get("제목") or item["summary_title"]
        attachment = fields.get("첨부파일") or ""
        court = _normalize_court_name(
            fields.get("작성자") or item["court"] or court_codes.get(cbub_code, "")
        )
        posted = _parse_kr_date(fields.get("작성일") or "")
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
    if failures:
        errors["scourt_major_rulings"] = ", ".join(failures)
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
            primary["alternate_urls"] = [item["url"]]
            primary["also_seen_in"] = ["scourt_major_rulings"]
            continue
        out.append(item)
    return out


def _fetch_law_admrul(timeout: float) -> list[dict[str, Any]]:
    oc = _env("MOLEG_OC")
    if not oc:
        raise RuntimeError("MOLEG_OC not set in environment or ~/.env")
    out = []
    for query in ("요양급여", "안과"):
        url = "https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(
            {"OC": oc, "target": "admrul", "type": "XML", "query": query, "display": 15}
        )
        root = ET.fromstring(_http_get(url, timeout=timeout))
        for item in root.findall(".//admrul"):
            name = (item.findtext("행정규칙명") or "").strip()
            ministry = (item.findtext("소관부처명") or "").strip()
            if "보건복지부" not in ministry and "식품의약품안전처" not in ministry:
                continue
            out.append(
                {
                    "source_id": "law_admrul_api",
                    "title": f"{name} ({ministry} {item.findtext('발령번호') or ''})".strip(),
                    "published_at": (item.findtext("발령일자") or "").strip(),
                    "url": "https://www.law.go.kr"
                    + (item.findtext("행정규칙상세링크") or "").strip(),
                }
            )
    return out


def _fetch_hira_reviews(spec: SourceSpec, since: date, timeout: float) -> list[dict[str, Any]]:
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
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
    for page in count(1):
        query = urllib.parse.urlencode(params | {"pageIndex": page})
        total, releases = parse_case_index(_http_get(f"{spec.url}&{query}", timeout=timeout))
        if len(releases) != min(page_size, total - len(seen)):
            raise ValueError(f"Incomplete HIRA case index: {len(seen) + len(releases)}/{total}")
        for release in releases:
            if release.url in seen or not since <= release.posted_at <= today:
                raise ValueError("Duplicate or out-of-range HIRA case release")
            seen.add(release.url)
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
    return signals


_HIRA_NOTICE_NUMBER_RE = re.compile(r"제\s*\d{4}\s*[-–]\s*\d+호")
_HIRA_NOTICE_TERMS = ("질병군", "허가초과", "선별집중심사", "산정특례")


def _matches_hira_notice(text: str) -> list[str]:
    hits = _matches(text, OPHTHO_KO_KEYWORDS + _HIRA_NOTICE_TERMS)
    for m in _HIRA_NOTICE_NUMBER_RE.findall(text):
        norm = re.sub(r"\s+", "", m)
        if norm not in hits:
            hits.append(norm)
    return hits


def _fetch_html_links(
    source_id: str,
    url: str,
    timeout: float,
    *,
    keywords: tuple[str, ...] = OPHTHO_KO_KEYWORDS,
    matcher: Any = None,
) -> list[dict[str, Any]]:
    html = _http_get(url, timeout=timeout)
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    out = []
    match_fn = matcher or (lambda text: _matches(text, keywords))
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ", strip=True).split())
        if len(text) < 4:
            continue
        hits = match_fn(text)
        if not hits:
            continue
        href = urllib.parse.urljoin(url, str(a["href"]))
        if href in seen:
            continue
        seen.add(href)
        out.append(
            {
                "source_id": source_id,
                "title": text[:200],
                "url": href,
                "matched_keywords": hits[:5],
            }
        )
    return out


def _fetch_hira_notices(url: str, timeout: float, *, pages: int = 2) -> list[dict[str, Any]]:
    """Fetch recent HIRA notice board pages and deduplicate posts by board article ID."""
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    sep = "&" if "?" in url else "?"
    for page_idx in range(1, pages + 1):
        page_url = url if page_idx == 1 else f"{url}{sep}pageIndex={page_idx}"
        for item in _fetch_html_links(
            "hira_notices", page_url, timeout, matcher=_matches_hira_notice
        ):
            parsed = urllib.parse.urlparse(item["url"])
            blt_no = urllib.parse.parse_qs(parsed.query).get("brdBltNo", [None])[0]
            key = f"brdBltNo:{blt_no}" if blt_no else item["url"]
            if key in seen_keys:
                continue
            seen_keys.add(key)
            out.append(item)
    return out


def _fetch_one_source(
    sid: str, spec: SourceSpec, cutoff: date, timeout: float
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Fetch a single source independently so callers can parallelize safely."""
    local_errors: dict[str, str] = {}
    try:
        if sid == "pubmed_tier1":
            items = _fetch_pubmed_tier1(cutoff, timeout)
        elif sid == "fda_medwatch":
            items = _fetch_fda_medwatch(timeout)
        elif sid == "openfda_drugs":
            items = _fetch_openfda_drugs(cutoff, timeout)
        elif sid == "ema_medicines":
            items = _fetch_ema_medicines(cutoff, timeout)
        elif sid == "mfds_safety_api":
            items = _fetch_mfds_xml(
                sid,
                spec.url,
                ("SJ", "TITLE", "ITEM_NAME"),
                ("WRITNG_DT", "NOTICE_DT"),
                timeout,
                fallback_rss="seohan001",
            )
        elif sid == "mfds_drug_recall_api":
            items = _fetch_mfds_xml(
                sid,
                spec.url,
                ("PRDUCT", "RTRVL_RESN"),
                ("RECALL_COMMAND_DATE", "OPEN_END_DT"),
                timeout,
            )
        elif sid == "mfds_device_recall_api":
            items = _fetch_mfds_xml(
                sid,
                spec.url,
                ("PRDUCT", "MODEL_NAME", "RTRVL_RESN"),
                ("RECALL_COMMAND_DATE", "COMMAND_DATE"),
                timeout,
                fallback_rss="plc0139",
            )
        elif sid == "hira_case_reviews":
            items = _fetch_hira_reviews(spec, cutoff, timeout)
        elif sid == "hira_notices":
            items = _fetch_hira_notices(spec.url, timeout)
        elif sid == "hira_fee_api" or sid in _HIRA_QUERIES:
            items = _fetch_hira_master(spec, timeout, local_errors)
        elif sid == "law_admrul_api":
            items = _fetch_law_admrul(timeout)
        elif sid == "law_prec_api":
            items = _fetch_law_prec(cutoff, timeout, local_errors)
        elif sid == "scourt_major_rulings":
            items = _fetch_scourt_major_rulings(cutoff, timeout, local_errors)
        elif sid in {"ajcc", "uicc"}:
            items = _fetch_html_links(
                sid,
                spec.url,
                timeout,
                keywords=("version 9", "tnm", "conjunctiva", "lacrimal", "uveal", "ocular"),
            )
        elif sid == "moleg_prenotice":
            items = _fetch_html_links(
                sid,
                spec.url,
                timeout,
                keywords=("보건복지부", "식품의약품안전처", "요양급여", "안과", "의료기기"),
            )
        else:
            items = _fetch_html_links(sid, spec.url, timeout)
        for item in items:
            item.setdefault("license_class", spec.license_class)
            item.setdefault("private_fulltext_only", spec.private_fulltext_only)
        return items, local_errors
    except Exception as exc:  # noqa: BLE001 — isolate per-source upstream faults
        local_errors[sid] = str(exc)[:240]
        return [], local_errors


def fetch_signals(
    *,
    since: date | None = None,
    only: set[str] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Use since for date-filtered feeds. HIRA masters are undated snapshots."""
    cutoff = since or (date.today() - timedelta(days=14))
    selected = sorted(only) if only else sorted(SOURCE_REGISTRY.keys())
    unknown = set(selected) - set(SOURCE_REGISTRY.keys())
    if unknown:
        raise ValueError(f"unknown signal source_id: {', '.join(sorted(unknown))}")

    signals: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    if len(selected) <= 1:
        results = {
            sid: _fetch_one_source(sid, SOURCE_REGISTRY[sid], cutoff, timeout)
            for sid in selected
        }
    else:
        max_workers = min(len(selected), 8)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                sid: pool.submit(_fetch_one_source, sid, SOURCE_REGISTRY[sid], cutoff, timeout)
                for sid in selected
            }
            results = {sid: fut.result() for sid, fut in futures.items()}

    for sid in selected:
        items, local_errors = results[sid]
        signals.extend(items)
        errors.update(local_errors)

    signals = _deduplicate_court_signals(signals)

    return {
        "since": cutoff.isoformat(),
        "sources_checked": selected,
        "signal_count": len(signals),
        "signals": signals,
        "errors": errors,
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
