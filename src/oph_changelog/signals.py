"""Deterministic candidate signal fetcher, clause diff helper, and notice parser entrypoint.

Separates deterministic upstream retrieval/parsing from clinical editorial curation.
Never mirrors copyrighted or KOGL Type 4 source bodies into tracked Git; every signal carries its
upstream license policy and whether full-text archiving belongs in a separate private overlay.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, Comment

from . import profiles
from .catalog import read_hira_fee_codes
from .parsers.hira_drg_xlsx import parse_drg_xlsx, parse_drg_zip
from .parsers.hira_html import parse_case_index, parse_dme_case, parse_mfds_review
from .parsers.hira_html import parse_notice as parse_hira_html_notice
from .parsers.hira_hwp import parse_drug_zip, parse_hwp
from .profiles import (
    ADMIN_RULE_SPECS,
    BOARD_ADAPTERS,
    OPHTHO_EN_KEYWORDS,
    OPHTHO_KO_KEYWORDS,
    STATUTE_SPECS,
    BoardAdapterSpec,
    classify_candidate,
    classify_cross_cutting,
    match_keywords,
)

COLLECTOR_AGENT = "oph-changelog-collector/0.2"

# Names in MFDS equipment classes that need not mention the eye or specialty.
MFDS_OPHTHO_DEVICE_TERMS = (
    "엔토프토스코프",
    "방어용안경",
    "틈새등",
    "의료용입체경",
    "검영기",
    "전안부",
    "시계조사레이저",
    "입체시측정",
    "광각검사기",
    "명암순응",
    "쉬머스트립",
    "시야계",
    "안진계",
    "대비감도",
    "초자체",
    "광응고기",
    "개안기",
    "안진용전극",
    "눈확장기",
    "후방렌즈",
    "시각훈련",
    "암슬러",
    "시축검사",
)

# MFDS device-class vocabulary shared with archive/mfds.py (excluding 사시, which hits 검사시약/검사시스템).
MFDS_OPHTHO_DEVICE_CLASSES = (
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
    *(name for name in MFDS_OPHTHO_DEVICE_TERMS if name != "시야계"),  # covered by 시야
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
NECA_NHTA_REPORTS_URL = (
    "https://hta.neca.re.kr/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpList.do"
)
MFDS_DEVICE_RECALL_VIEW_URL = "https://emedi.mfds.go.kr/recall/view/MNU20278"
MFDS_DEVICE_RECALL_PAGE_SIZE = 500
MFDS_DEVICE_RECALL_MAX_PAGES = 40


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
_FDA_SAFETY_TABLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "device_recalls_early_alerts",
        FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
        ("date", "issue", "product area", "status"),
    ),
    (
        "device_safety_communications",
        FDA_DEVICE_SAFETY_COMMUNICATIONS_URL,
        ("date", "issue", "product area"),
    ),
    (
        "drug_safety_communications",
        FDA_DRUG_SAFETY_COMMUNICATIONS_URL,
        ("date", "title"),
    ),
)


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
    "law_statute_api": SourceSpec(
        "law_statute_api",
        "법제처 국가법령정보 법령(법률·시행령·시행규칙) OpenAPI",
        "kr_law",
        "https://www.law.go.kr/DRF/lawSearch.do",
        "copyright_exempt_kr_law",
        False,
        "MOLEG_OC",
        "의료법·보험업법·국민건강보험법·환자안전법·장애인복지법 등 핵심 법령 현행·시행예정 버전 추적 (MOLEG_OC 미설정/거부 시 법령페이지 폴백 + coverage_gap 기록)",
        required=True,
        freshness_source_id="law_go_kr",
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
        NECA_NHTA_REPORTS_URL,
        "proprietary_metadata_only",
        True,
        None,
        "AI 안저 SaMD·소아근시 DTx·신장비 합법 비급여 vs 임의비급여 경계 (hta.neca.re.kr 이관 주소; 직접 HTTP 400 시 공인 브라우저 agent-browser 사용, 미설치/오류 시 선택 실패 보고)",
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
    "fss_press": SourceSpec(
        "fss_press",
        "금융감독원 보도자료(실손보험·의료자문·표준약관)",
        "kr_dispute",
        BOARD_ADAPTERS["fss_press"].list_url,
        "proprietary_metadata_only",
        True,
        None,
        "실손보험 의료자문 표준내부통제기준·보험업감독업무시행세칙 개정 보도자료; 원문 첨부는 개인 오버레이",
        required=True,
        freshness_source_id="fss_press",
    ),
    "fsc_press": SourceSpec(
        "fsc_press",
        "금융위원회 보도자료(보험업법·보험업감독규정·실손청구 전산화)",
        "kr_dispute",
        BOARD_ADAPTERS["fsc_press"].list_url,
        "kogl_4_link_only",
        True,
        None,
        "공공누리 제4유형 — 실손보험 개혁·청구 전산화·보험업감독규정 개정 메타데이터·링크만 공개",
        required=True,
        freshness_source_id="fsc_press",
    ),
    "fss_dispute": SourceSpec(
        "fss_dispute",
        "금융감독원 실손보험 분쟁조정사례",
        "kr_dispute",
        BOARD_ADAPTERS["fss_dispute"].list_url,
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
    "kops_safety_alerts": SourceSpec(
        "kops_safety_alerts",
        "환자안전 보고학습시스템(KOPS) 주의경보",
        "kr_dispute",
        BOARD_ADAPTERS["kops_safety_alerts"].list_url,
        "proprietary_metadata_only",
        True,
        None,
        "수술 부위 착오·안내염·포도막염·투약 오류 환자안전 주의경보; 원문 PDF는 개인 오버레이",
        required=False,
        freshness_source_id="kops_safety_alerts",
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
        "FDA Safety Alerts & Recalls (Device Recalls/Early Alerts, Device & Drug Safety Communications)",
        "intl_safety",
        FDA_DEVICE_RECALLS_EARLY_ALERTS_URL,
        "cc0",
        False,
        None,
        "미국 FDA 공식 안전성 경고 HTML 아카이브 테이블 3종(의료기기 리콜·조기경보, 의료기기 안전성 서한, 의약품 안전성 서한) 직접 수집; 기본 curl에서 HTTP 404를 반환하는 MedWatch RSS 대신 stdlib HTTPS urllib으로 정적 테이블 수집",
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


_NECA_BROWSER_SESSION: ContextVar[dict[str, str] | None] = ContextVar(
    "_neca_browser_session", default=None
)


def _close_agent_browser_session(agent_browser: str, session: str) -> None:
    try:
        subprocess.run(
            [agent_browser, "--session", session, "close"],
            capture_output=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _fetch_bytes_agent_browser(
    url: str, *, agent_browser: str, timeout: float = 20.0
) -> bytes:
    """Fetch a public HTTPS page via authorized headless agent-browser when curl gets WAF 400."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise _HttpFailure(1, 0, "")
    expected_host = parsed.hostname.lower()
    holder = _NECA_BROWSER_SESSION.get()
    if holder is not None:
        session = holder.setdefault("session", f"oph-neca-{uuid.uuid4().hex[:12]}")
        holder.setdefault("bin", agent_browser)
    else:
        session = f"oph-neca-{uuid.uuid4().hex[:12]}"
    cmd_timeout = max(float(timeout), 1.0)
    try:
        opened = subprocess.run(
            [agent_browser, "--session", session, "open", url],
            capture_output=True,
            text=True,
            timeout=cmd_timeout,
            check=False,
        )
        if opened.returncode != 0:
            raise _HttpFailure(56, 0, "")
        evaluated = subprocess.run(
            [
                agent_browser,
                "--session",
                session,
                "eval",
                (
                    "JSON.stringify({url: location.href, "
                    "status: performance.getEntriesByType('navigation')[0]?.responseStatus ?? null, "
                    "html: document.documentElement.outerHTML})"
                ),
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=cmd_timeout,
            check=False,
        )
        if evaluated.returncode != 0:
            raise _HttpFailure(56, 0, "")
    except subprocess.TimeoutExpired:
        raise _HttpFailure(28, 0, "") from None
    except OSError:
        raise _HttpFailure(56, 0, "") from None
    finally:
        if holder is None:
            _close_agent_browser_session(agent_browser, session)

    try:
        envelope = json.loads(evaluated.stdout)
        if not isinstance(envelope, dict) or not envelope.get("success"):
            raise _HttpFailure(56, 0, "")
        data_obj = envelope.get("data")
        if not isinstance(data_obj, dict):
            raise _HttpFailure(56, 0, "")
        raw_result = data_obj.get("result")
        payload = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
        if not isinstance(payload, dict):
            raise _HttpFailure(56, 0, "")
    except (json.JSONDecodeError, TypeError):
        raise _HttpFailure(56, 0, "") from None

    final_url = str(payload.get("url") or "")
    final_parsed = urllib.parse.urlsplit(final_url)
    if (
        final_parsed.scheme.lower() != "https"
        or (final_parsed.hostname or "").lower() != expected_host
    ):
        raise _HttpFailure(1, 0, "")
    nav_status = payload.get("status")
    if not isinstance(nav_status, int) or isinstance(nav_status, bool):
        raise _HttpFailure(56, 0, "")
    if nav_status >= 400:
        raise _HttpFailure(22, nav_status, "")
    if not (200 <= nav_status < 300):
        raise _HttpFailure(56, nav_status, "")
    html = payload.get("html")
    if not isinstance(html, str) or not html.strip():
        raise _HttpFailure(56, 0, "")
    return html.encode("utf-8")


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTPS-to-HTTP downgrades and off-domain redirects for www.fda.gov."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlsplit(resolved)
        host = (parsed.hostname or "").lower()
        if parsed.scheme.lower() != "https" or (
            host != "fda.gov" and not host.endswith(".fda.gov")
        ):
            raise urllib.error.URLError(
                "HTTPS-only FDA redirect policy rejected redirect target"
            )
        return super().redirect_request(req, fp, code, msg, headers, resolved)


_FDA_HTTPS_OPENER = urllib.request.build_opener(_HttpsOnlyRedirectHandler)


def _fetch_bytes_urllib(url: str, *, timeout: float = 20.0) -> bytes:
    """Fetch a public HTTPS resource on www.fda.gov via stdlib urllib with strict HTTPS redirects."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": COLLECTOR_AGENT,
            "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with _FDA_HTTPS_OPENER.open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            err_body = ""
        raise _HttpFailure(22, int(exc.code or 0), err_body) from None
    except TimeoutError:
        raise _HttpFailure(28, 0, "") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _HttpFailure(28, 0, "") from None
        raise _HttpFailure(56, 0, "") from None
    except OSError:
        raise _HttpFailure(56, 0, "") from None


def fetch_bytes(
    url: str,
    *,
    timeout: float = 20.0,
    post_json: dict | None = None,
    referer: str | None = None,
) -> bytes:
    """Use system TLS trust and preserve the original bytes for attachment digests."""
    parsed_req = urllib.parse.urlsplit(url)
    if (
        post_json is None
        and referer is None
        and parsed_req.scheme.lower() == "https"
        and (parsed_req.hostname or "").lower() == "www.fda.gov"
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
        status_code = int(status or 0)
        curl_failure = _HttpFailure(
            proc.returncode, status_code, body.decode(errors="replace")
        )
        parsed = urllib.parse.urlsplit(url)
        if (
            post_json is None
            and referer is None
            and status_code == 400
            and parsed.scheme == "https"
            and (parsed.hostname or "").lower() == "hta.neca.re.kr"
            and (agent_browser := shutil.which("agent-browser"))
        ):
            try:
                return _fetch_bytes_agent_browser(
                    url, agent_browser=agent_browser, timeout=timeout
                )
            except _HttpFailure:
                raise curl_failure from None
        raise curl_failure
    return body


def _http_get(url: str, *, timeout: float = 20.0, encoding: str = "utf-8") -> str:
    return (
        fetch_bytes(url, timeout=timeout)
        .decode(encoding, errors="replace" if encoding != "utf-8" else "strict")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def _matches(text: str, keywords: tuple[str, ...]) -> list[str]:
    return match_keywords(text, keywords)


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


def _parse_fda_table_date(raw: str) -> date | None:
    text = (raw or "").strip()
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m-%d-%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_fda_url(href: str) -> str | None:
    raw = (href or "").strip()
    if not raw:
        return None
    joined = urllib.parse.urljoin("https://www.fda.gov/", raw)
    parsed = urllib.parse.urlsplit(joined)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if host not in {"www.fda.gov", "fda.gov"}:
        return None
    path = parsed.path.rstrip("/")
    if not path:
        return None
    return urllib.parse.urlunsplit(("https", "www.fda.gov", path, "", ""))


def _fda_status_rank(status: str) -> int:
    low = (status or "").lower()
    if "recall confirmed" in low:
        return 3
    if "update" in low or "expansion" in low:
        return 2
    if "early alert" in low:
        return 1
    return 0


def _fda_table_headers(table: Any) -> tuple[str, ...]:
    thead = table.find("thead")
    header_row = thead.find("tr") if thead is not None else table.find("tr")
    if header_row is None:
        return ()
    return tuple(
        " ".join(th.get_text(" ", strip=True).split()).lower()
        for th in header_row.find_all("th")
    )


def _parse_fda_safety_table(
    html_text: str,
    *,
    table_name: str,
    expected_headers: tuple[str, ...],
) -> tuple[list[tuple[date, dict[str, Any]]], date | None, int, bool]:
    """Parse one official FDA static HTML safety table matching expected headers.

    Returns (valid_rows, oldest_date, malformed_row_count, matched_schema).
    """
    soup = BeautifulSoup(html_text, "html.parser")
    table = next(
        (tbl for tbl in soup.find_all("table") if _fda_table_headers(tbl) == expected_headers),
        None,
    )
    if table is None:
        return [], None, 0, False
    min_cols = len(expected_headers)
    tbody = table.find("tbody")
    raw_rows = tbody.find_all("tr") if tbody is not None else table.find_all("tr")

    parsed_rows: list[tuple[date, dict[str, Any]]] = []
    oldest_date: date | None = None
    malformed = 0

    for tr in raw_rows:
        tds = tr.find_all("td")
        if not tds:
            if tbody is None and tr.find("th") is not None:
                continue
            malformed += 1
            continue
        if len(tds) < min_cols:
            malformed += 1
            continue

        pub_date = _parse_fda_table_date(" ".join(tds[0].get_text(" ", strip=True).split()))
        anchors = tds[1].find_all("a", href=True)
        anchor = anchors[0] if anchors else None
        canonical_url = (
            _normalize_fda_url(str(anchor.get("href") or ""))
            if anchor is not None
            else None
        )
        title = (
            " ".join(
                part
                for link in anchors
                if _normalize_fda_url(str(link.get("href") or "")) == canonical_url
                and (part := " ".join(link.get_text(" ", strip=True).split()))
            )
            if canonical_url is not None
            else ""
        )
        entity_uuid = (
            str(anchor.get("data-entity-uuid") or "").strip().lower()
            if anchor is not None
            else ""
        )
        product_area = (
            " ".join(tds[2].get_text(" ", strip=True).split()) if min_cols >= 3 else ""
        )
        status = (
            " ".join(tds[3].get_text(" ", strip=True).split()) if min_cols >= 4 else ""
        )

        if (
            pub_date is None
            or canonical_url is None
            or not title
            or (min_cols >= 3 and not product_area)
            or (min_cols >= 4 and not status)
        ):
            malformed += 1
            continue

        if oldest_date is None or pub_date < oldest_date:
            oldest_date = pub_date

        cc_match = classify_candidate(
            "fda_medwatch",
            title,
            context_text=product_area,
            ophtho_keywords=OPHTHO_EN_KEYWORDS,
        )
        hits = list(cc_match.matched_keywords[:5])
        row: dict[str, Any] = {
            "source_id": "fda_medwatch",
            "title": title,
            "published_at": pub_date.isoformat(),
            "url": canonical_url,
            "fda_table": table_name,
            "matched_keywords": hits,
        }
        if cc_match.matched:
            row["match_channel"] = cc_match.channel
            row["matched_workflows"] = list(cc_match.matched_workflows)
        if entity_uuid:
            row["fda_entity_uuid"] = entity_uuid
        if product_area:
            row["product_area"] = product_area
        if status:
            row["status"] = status
        parsed_rows.append((pub_date, row))

    return parsed_rows, oldest_date, malformed, True


def _fetch_fda_medwatch(
    timeout: float,
    *,
    since: date,
    prev_seen: dict[str, str] | None = None,
    has_full_scan_baseline: bool = False,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "full_scan"
    meta.pages_fetched = 0
    meta.partitions_total = 1
    meta.partitions_succeeded = 1
    meta.rows_scanned = 0

    seen_map = prev_seen or {}
    gaps: list[str] = []
    deduped_by_cid: dict[str, tuple[date, dict[str, Any]]] = {}

    for table_name, table_url, expected_headers in _FDA_SAFETY_TABLES:
        html_text = _http_get(table_url, timeout=timeout)
        meta.pages_fetched += 1
        table_rows, table_oldest, malformed, matched_schema = _parse_fda_safety_table(
            html_text, table_name=table_name, expected_headers=expected_headers
        )
        meta.rows_scanned += len(table_rows)
        if not matched_schema:
            gaps.append(
                f"fda_medwatch {table_name} missing expected table headers "
                f"{list(expected_headers)}"
            )
            continue
        if not table_rows:
            gaps.append(f"fda_medwatch {table_name} returned 0 valid rows")
            continue
        if malformed:
            gaps.append(
                f"fda_medwatch {table_name} encountered {malformed} malformed row(s)"
            )
        if table_oldest is not None and since < table_oldest:
            gaps.append(
                f"fda_medwatch {table_name} archive starts at {table_oldest.isoformat()}, "
                f"after requested since={since.isoformat()}"
            )
        for pub_date, row in table_rows:
            _record_date_bounds(meta, pub_date)
            cid = _candidate_identity(row)
            existing = deduped_by_cid.get(cid)
            rank_key = (
                pub_date.isoformat(),
                _fda_status_rank(str(row.get("status") or "")),
                str(row.get("title") or ""),
            )
            if existing is None or rank_key > (
                existing[0].isoformat(),
                _fda_status_rank(str(existing[1].get("status") or "")),
                str(existing[1].get("title") or ""),
            ):
                deduped_by_cid[cid] = (pub_date, row)

    out: list[dict[str, Any]] = []
    for cid, (pub_date, row) in deduped_by_cid.items():
        if not row.get("matched_keywords") and cid not in seen_map:
            continue
        fp = _candidate_fingerprint(row)
        if pub_date >= since:
            out.append(row)
        elif cid in seen_map:
            if seen_map[cid] != fp:
                out.append(row)
        elif has_full_scan_baseline:
            # After initial full-scan enrollment, any newly unseen ophthalmic identity
            # (backdated addition, renamed URL-only alert, or title newly naming an
            # ophthalmic product/condition) MUST surface as 'new'.
            out.append(row)
        else:
            meta.baseline_seen[cid] = fp

    if gaps:
        meta.coverage_complete = False
        meta.coverage_gap = "; ".join(gaps[:3])
    else:
        meta.cursor_after = {"full_scan_enrolled": True}
    return out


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
        is_s01 = atc.startswith("S01")
        title = f"{item.get('name_of_medicine', '')} ({item.get('active_substance', '')}) [{atc}]"
        wf_ids, cc_hits = classify_cross_cutting("ema_medicines", title)
        if not is_s01 and not wf_ids:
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
        channel = (
            "both"
            if (is_s01 and wf_ids)
            else ("ophtho_specific" if is_s01 else "cross_cutting")
        )
        row: dict[str, Any] = {
            "source_id": "ema_medicines",
            "title": title,
            "published_at": updated[:10],
            "status": item.get("medicine_status", ""),
            "url": item.get("medicine_url", ""),
            "match_channel": channel,
            "matched_workflows": list(wf_ids),
        }
        if cc_hits:
            row["matched_keywords"] = list(cc_hits[:5])
        out.append(row)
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
        cc_match = classify_candidate(source_id, title, context_text=desc)
        if cc_match.matched:
            out.append(
                {
                    "source_id": source_id,
                    "title": title,
                    "published_at": pub,
                    "url": (item.findtext("link") or "").strip(),
                    "matched_keywords": list(cc_match.matched_keywords[:5]),
                    "match_channel": cc_match.channel,
                    "matched_workflows": list(cc_match.matched_workflows),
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
            title = next(
                ((item.findtext(t) or "").strip() for t in title_tags if item.findtext(t)),
                blob[:120],
            )
            cc_match = classify_candidate(source_id, title, context_text=blob)
            if not cc_match.matched:
                continue
            if (title, pub) in seen:
                continue
            seen.add((title, pub))
            out.append(
                {
                    "source_id": source_id,
                    "title": title,
                    "published_at": pub,
                    "url": endpoint,
                    "matched_keywords": list(cc_match.matched_keywords[:5]),
                    "match_channel": cc_match.channel,
                    "matched_workflows": list(cc_match.matched_workflows),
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
    device_fields_blob = " ".join(
        (item.findtext(tag) or "").strip()
        for tag in ("ITEM_NAME", "PRDUCT", "MEA_CLASS_NAME", "MODEL_NAME")
        if item.findtext(tag)
    )
    hits = list(
        dict.fromkeys(
            _matches(blob, OPHTHO_KO_KEYWORDS)
            + _matches(device_fields_blob, MFDS_OPHTHO_DEVICE_CLASSES)
        )
    )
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
    has_full_scan_baseline: bool = False,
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
                elif has_full_scan_baseline:
                    # After initial full-scan enrollment, any newly unseen ophthalmic identity
                    # (e.g. an extra item added to an older receipt or a corrected description)
                    # MUST surface as 'new'.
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
    else:
        meta.cursor_after = {"full_scan_enrolled": True}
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
                cc_wf, _ = classify_cross_cutting("law_prec_api", title)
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
                    "match_channel": "both" if cc_wf else "ophtho_specific",
                    "matched_workflows": list(cc_wf),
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
        cc_wf, _ = classify_cross_cutting("scourt_major_rulings", full_title)
        record = {
            "source_id": "scourt_major_rulings",
            "case_key": case_key,
            "court": court,
            "case_number": docket or "",
            "title": full_title[:240],
            "published_at": posted.isoformat() if posted else "",
            "url": detail_url,
            "matched_keywords": item["matched_keywords"],
            "match_channel": "both" if cc_wf else "ophtho_specific",
            "matched_workflows": list(cc_wf),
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


_SECRET_QUERY_PARAMS = frozenset({"oc", "servicekey", "apikey"})


def _strip_secret_query_params(url: str) -> str:
    parsed = urllib.parse.urlsplit(url or "")
    if not parsed.scheme and not parsed.netloc:
        return url
    scheme = "https" if parsed.scheme.lower() == "http" and (parsed.hostname or "").lower() in {"law.go.kr", "www.law.go.kr"} else parsed.scheme
    netloc = "www.law.go.kr" if (parsed.hostname or "").lower() == "law.go.kr" else parsed.netloc
    filtered = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _SECRET_QUERY_PARAMS
    ]
    return urllib.parse.urlunsplit(
        (scheme, netloc, parsed.path, urllib.parse.urlencode(filtered), "")
    )


class _MolegAuthRejectionError(RuntimeError):
    """Raised when MOLEG DRF returns a non-search auth/IP rejection XML envelope."""


def _validate_moleg_xml(
    root: ET.Element,
    expected_roots: set[str],
    source_id: str,
    item_tag: str,
) -> tuple[int, list[ET.Element]]:
    """Fail closed on MOLEG DRF auth/IP envelopes, error nodes, invalid totalCnt, or structural mismatches."""
    if root.tag not in expected_roots:
        raise _MolegAuthRejectionError(
            f"{source_id}: MOLEG DRF returned unexpected root <{root.tag}> "
            "(auth/IP error or upstream failure)"
        )
    code = (root.findtext(".//resultCode") or "").strip()
    if code and code != "00":
        raise RuntimeError(
            f"{source_id}: MOLEG DRF error code {code if code.isdecimal() else 'unknown'}"
        )
    for err_tag in ("msg", "result"):
        if root.find(f".//{err_tag}") is not None:
            raise RuntimeError(
                f"{source_id}: MOLEG DRF returned <{err_tag}> error node"
            )
    total_node = root.find("totalCnt")
    if total_node is None:
        total_node = root.find(".//totalCnt")
    total_raw = (total_node.text or "").strip() if total_node is not None else ""
    if not (total_raw.isascii() and total_raw.isdigit()):
        raise RuntimeError(
            f"{source_id}: MOLEG DRF missing or non-numeric <totalCnt>"
        )
    total_cnt = int(total_raw)
    items = root.findall(f".//{item_tag}")
    if total_cnt < len(items) or (total_cnt > 0 and len(items) == 0):
        raise RuntimeError(
            f"{source_id}: MOLEG DRF structural mismatch "
            f"(totalCnt={total_cnt} vs {len(items)} <{item_tag}> elements)"
        )
    return total_cnt, items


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
    out: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    display = 50
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    truncated_queries: list[str] = []
    for rule_spec in ADMIN_RULE_SPECS:
        query = rule_spec.query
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
        total_cnt, items = _validate_moleg_xml(
            root, {"AdmRulSearch"}, "law_admrul_api", "admrul"
        )
        meta.pages_fetched += 1
        meta.rows_scanned += len(items)
        for item in items:
            issued_raw = (item.findtext("발령일자") or "").strip()
            created_raw = (item.findtext("생성일자") or "").strip()
            effective_raw = (item.findtext("시행일자") or "").strip()
            issued = _parse_kr_date(issued_raw)
            created = _parse_kr_date(created_raw)
            effective = _parse_kr_date(effective_raw)
            relevant_dates = [d for d in (issued, created, effective) if d is not None]
            for d in relevant_dates:
                _record_date_bounds(meta, d)
            name = (item.findtext("행정규칙명") or "").strip()
            ministry = (item.findtext("소관부처명") or "").strip()
            if not any(allowed in ministry for allowed in rule_spec.allowed_issuers):
                continue
            if since and relevant_dates and max(relevant_dates) < since:
                continue
            raw_link = (item.findtext("행정규칙상세링크") or "").strip()
            seq = (item.findtext("행정규칙일련번호") or "").strip()
            if seq:
                detail_url = (
                    f"https://www.law.go.kr/LSW/admRulInfoR.do?"
                    f"admRulSeq={seq}&chrClsCd=010201&urlMode=admRulR"
                )
            elif raw_link and "/drf/" not in raw_link.lower():
                detail_url = _strip_secret_query_params(
                    urllib.parse.urljoin("https://www.law.go.kr", raw_link)
                )
            else:
                detail_url = "https://www.law.go.kr/LSW/admRulInfoP.do"
            if detail_url in seen_urls:
                continue
            seen_urls.add(detail_url)
            cc_match = classify_candidate(
                "law_admrul_api",
                name,
                context_text=f"{ministry} {query}",
            )
            ophtho_hits = match_keywords(f"{name} {ministry}", OPHTHO_KO_KEYWORDS)
            merged_workflows = sorted(
                set(cc_match.matched_workflows) | set(rule_spec.workflows)
            )
            if ophtho_hits and merged_workflows:
                channel = "both"
            elif ophtho_hits:
                channel = "ophtho_specific"
            elif merged_workflows:
                channel = "cross_cutting"
            else:
                channel = "ophtho_specific"
            merged_kw = list(dict.fromkeys([*cc_match.matched_keywords, query]))[:8]
            out.append(
                {
                    "source_id": "law_admrul_api",
                    "title": f"{name} ({ministry} {item.findtext('발령번호') or ''})".strip(),
                    "published_at": issued.isoformat() if issued else issued_raw,
                    "url": detail_url,
                    "matched_keywords": merged_kw,
                    "match_channel": channel,
                    "matched_workflows": merged_workflows,
                }
            )
        if total_cnt > len(items):
            truncated_queries.append(f"{query}({len(items)}/{total_cnt})")
    if truncated_queries:
        meta.coverage_complete = False
        meta.coverage_gap = f"law_admrul_api truncated pagination: {', '.join(truncated_queries)}"
    return out


def _extract_input_val(soup: BeautifulSoup, elem_id: str) -> str:
    el = soup.select_one(f"#{elem_id}") or soup.find("input", attrs={"name": elem_id})
    if el is not None:
        val = str(el.get("value") or "").strip()
        if val:
            return val
    return ""


def _statute_public_url(lsi_seq: str, ef_yd: str) -> str:
    if ef_yd:
        return f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={lsi_seq}&efYd={ef_yd}"
    return f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={lsi_seq}"


def _fetch_law_statute(
    since: date,
    timeout: float,
    *,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Track core Korean statutes via MOLEG DRF (eflaw) with an explicit coverage-gap public-page fallback."""
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "date_range"
    meta.pages_fetched = 0
    meta.rows_scanned = 0

    oc = _env("MOLEG_OC")
    out: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    fallback_specs = list(STATUTE_SPECS) if not oc else []

    if oc:
        drf_rejected = False
        truncated_statutes: list[str] = []
        empty_statutes: list[str] = []
        for idx, statute in enumerate(STATUTE_SPECS):
            url = "https://www.law.go.kr/DRF/lawSearch.do?" + urllib.parse.urlencode(
                {
                    "OC": oc,
                    "target": "eflaw",
                    "LID": statute.law_id,
                    "nw": "2,3",
                    "type": "XML",
                    "display": 20,
                    "sort": "ddes",
                }
            )
            try:
                root = ET.fromstring(_http_get(url, timeout=timeout))
                total_cnt, items = _validate_moleg_xml(
                    root, {"LawSearch"}, "law_statute_api", "law"
                )
            except (_MolegAuthRejectionError, ET.ParseError):
                drf_rejected = True
                fallback_specs = list(STATUTE_SPECS[idx:])
                break
            meta.pages_fetched += 1
            meta.rows_scanned += len(items)
            if not items:
                empty_statutes.append(statute.name_ko)
            for el in items:
                lsi_seq = (el.findtext("법령일련번호") or "").strip()
                law_name = (el.findtext("법령명한글") or "").strip()
                if not lsi_seq or not law_name:
                    raise RuntimeError(
                        f"law_statute_api: missing required <law> field "
                        f"(법령일련번호/법령명한글) for {statute.name_ko}"
                    )
                ef_yd = (el.findtext("시행일자") or "").strip()
                anc_yd = (el.findtext("공포일자") or "").strip()
                status_label = (el.findtext("현행연혁코드") or "").strip()
                anc_no = (el.findtext("공포번호") or "").strip()
                ministry = (el.findtext("소관부처명") or "").strip()
                ef_date = _parse_kr_date(ef_yd)
                anc_date = _parse_kr_date(anc_yd)
                _record_date_bounds(meta, anc_date or ef_date)
                is_pending = "예정" in status_label
                if (
                    not is_pending
                    and anc_date is not None
                    and anc_date < since
                    and (ef_date is None or ef_date < since)
                ):
                    continue
                dedup_key = (lsi_seq, ef_yd)
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                cc_match = classify_candidate(
                    "law_statute_api",
                    law_name,
                    context_text=f"{ministry} {status_label}",
                )
                ophtho_hits = match_keywords(f"{law_name} {ministry}", OPHTHO_KO_KEYWORDS)
                workflows = sorted(set(cc_match.matched_workflows) | set(statute.workflows))
                channel = "both" if (ophtho_hits and workflows) else "cross_cutting"
                suffix = " ".join(part for part in (status_label, anc_no) if part)
                title = f"{law_name} ({suffix})" if suffix else law_name
                row: dict[str, Any] = {
                    "source_id": "law_statute_api",
                    "law_id": statute.law_id,
                    "lsi_seq": lsi_seq,
                    "title": title,
                    "published_at": anc_date.isoformat() if anc_date else anc_yd,
                    "url": _statute_public_url(lsi_seq, ef_yd),
                    "matched_keywords": list(dict.fromkeys([*cc_match.matched_keywords, statute.name_ko]))[:8],
                    "match_channel": channel,
                    "matched_workflows": workflows,
                }
                if ef_date is not None:
                    row["effective_from"] = ef_date.isoformat()
                if status_label:
                    row["status"] = status_label
                out.append(row)
            if total_cnt > len(items):
                truncated_statutes.append(f"{statute.name_ko}({len(items)}/{total_cnt})")
        if drf_rejected:
            meta.coverage_complete = False
            gap = (
                "MOLEG_OC unavailable or rejected; checked current statute pages only, "
                "historical/pending versions unenumerated"
            )
            if truncated_statutes:
                gap += f"; truncated statute pagination: {', '.join(truncated_statutes)}"
            if empty_statutes:
                gap += f"; empty statute responses: {', '.join(empty_statutes)}"
            meta.coverage_gap = gap
        elif truncated_statutes or empty_statutes:
            meta.coverage_complete = False
            gap_parts: list[str] = []
            if truncated_statutes:
                gap_parts.append(
                    f"truncated statute pagination: {', '.join(truncated_statutes)}"
                )
            if empty_statutes:
                gap_parts.append(
                    f"empty statute responses (0 rows): {', '.join(empty_statutes)}"
                )
            meta.coverage_gap = f"law_statute_api {'; '.join(gap_parts)}"

    if fallback_specs:
        meta.mode = "statute_page_fallback"
        meta.coverage_complete = False
        if not meta.coverage_gap:
            meta.coverage_gap = (
                "MOLEG_OC unavailable or rejected; checked current statute pages only, "
                "historical/pending versions unenumerated"
            )
        for statute in fallback_specs:
            encoded_path = urllib.parse.quote(f"/법령/{statute.name_ko}")
            page_url = f"https://www.law.go.kr{encoded_path}"
            html_text = _http_get(page_url, timeout=timeout)
            meta.pages_fetched += 1
            soup = BeautifulSoup(html_text, "html.parser")
            lsi_seq = _extract_input_val(soup, "lsiSeq")
            ls_id = _extract_input_val(soup, "lsId") or statute.law_id
            anc_yd = _extract_input_val(soup, "ancYd")
            ef_yd = _extract_input_val(soup, "frm_efYd") or _extract_input_val(soup, "efYd")
            if not lsi_seq:
                continue
            meta.rows_scanned += 1
            anc_date = _parse_kr_date(anc_yd)
            ef_date = _parse_kr_date(ef_yd)
            _record_date_bounds(meta, anc_date or ef_date)
            if (
                anc_date is not None
                and anc_date < since
                and (ef_date is None or ef_date < since)
            ):
                continue
            dedup_key = (lsi_seq, ef_yd)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            cc_match = classify_candidate("law_statute_api", statute.name_ko)
            ophtho_hits = match_keywords(statute.name_ko, OPHTHO_KO_KEYWORDS)
            workflows = sorted(set(cc_match.matched_workflows) | set(statute.workflows))
            channel = "both" if (ophtho_hits and workflows) else "cross_cutting"
            row = {
                "source_id": "law_statute_api",
                "law_id": ls_id,
                "lsi_seq": lsi_seq,
                "title": f"{statute.name_ko} (현행)",
                "published_at": anc_date.isoformat() if anc_date else anc_yd,
                "url": _statute_public_url(lsi_seq, ef_yd),
                "status": "현행",
                "matched_keywords": list(dict.fromkeys([*cc_match.matched_keywords, statute.name_ko]))[:8],
                "match_channel": channel,
                "matched_workflows": workflows,
            }
            if ef_date is not None:
                row["effective_from"] = ef_date.isoformat()
            out.append(row)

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
_HIRA_NOTICE_TERMS = (
    "질병군",
    "허가초과",
    "선별집중심사",
    "산정특례",
    "청구방법",
    "명세서",
    "특정내역",
    "심사불능",
    "보완청구",
    "이의신청",
    "비급여",
    "관리급여",
)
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
                cc_match = classify_candidate("hira_notices", title)
                if not hits and not cc_match.matched:
                    continue
                merged_kw = list(dict.fromkeys([*hits, *cc_match.matched_keywords]))
                item: dict[str, Any] = {
                    "source_id": "hira_notices",
                    "title": title[:200],
                    "url": href,
                    "matched_keywords": merged_kw[:8],
                    "match_channel": cc_match.channel or "cross_cutting",
                    "matched_workflows": list(cc_match.matched_workflows),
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
                cc_match = classify_candidate("hira_notices", title)
                if not hits and not cc_match.matched:
                    continue
                merged_kw = list(dict.fromkeys([*hits, *cc_match.matched_keywords]))
                out.append(
                    {
                        "source_id": "hira_notices",
                        "title": title[:200],
                        "url": href,
                        "matched_keywords": merged_kw[:8],
                        "match_channel": cc_match.channel or "cross_cutting",
                        "matched_workflows": list(cc_match.matched_workflows),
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
            cc_match = classify_candidate("moleg_prenotice", title, context_text=row_blob)
            if not hits and not cc_match.matched:
                continue
            merged_kw = list(dict.fromkeys([*hits, *cc_match.matched_keywords]))
            item = {
                "source_id": "moleg_prenotice",
                "title": title[:200],
                "url": href,
                "matched_keywords": merged_kw[:8],
                "match_channel": cc_match.channel or "cross_cutting",
                "matched_workflows": list(cc_match.matched_workflows),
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


_NECA_REPORT_ID_RE = re.compile(r"\b(?:HTA|RR|PV)-(20\d{2})-(\d+)\b", re.IGNORECASE)
_NECA_EXACT_DATE_RE = re.compile(r"^\s*20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}\s*$")
_NECA_REPORT_PATH_PREFIX = "/publicationservice/pblcnmdltchevl/"
_NECA_DETAIL_PATH = "/publicationservice/pblcnmdltchevl/pblcNmdltchEvlRptpDetail.do"
_NECA_ANNOUNCEMENT_PATH_PREFIXES: tuple[str, ...] = ("/alarmservice/",)
_NECA_GOTO_DETAIL_RE = re.compile(
    r"\bgoToDetail\(\s*(?:['\"]([A-Za-z0-9_-]+)['\"]|(\d+))\s*\)"
)
_NECA_DOWNLOAD_FN_RE = re.compile(r"\bdownloadFile\s*\(")
_NECA_DETAIL_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_NECA_DETAIL_ENDPOINT_PARAMS: dict[str, str] = {
    "/publicationservice/pblcnmdltchevl/pblcnmdltchevlrptpdetail.do": "pblctnSeq",
    "/publicationservice/pblcnmdltchevl/pblcnmdltchevlrptpview.do": "seq",
}
_NECA_ANNOUNCEMENT_ID_KEYS = frozenset({"seq", "nttid", "bbsseq", "noticeseq", "boardseq"})
_NECA_OPHTHO_KEYWORDS = OPHTHO_KO_KEYWORDS + (
    "슈렘관",
    "안저",
    "안질환",
    "눈물길",
    "눈꺼풀",
    "시력",
)
_NECA_DOWNLOAD_EXTS: tuple[str, ...] = (
    ".pdf",
    ".hwp",
    ".hwpx",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
)
_NECA_HARD_BLOCK_MARKERS: tuple[str, ...] = (
    "access denied",
    "request blocked",
    "400 bad request",
    "403 forbidden",
    "404 not found",
    "503 service unavailable",
    "service unavailable",
    "page not found",
    "error 404",
    "http 404",
    "웹방화벽",
    "접근이 차단",
    "접근이 거부",
    "페이지를 찾을 수 없",
    "요청하신 페이지",
)
_NECA_MAINTENANCE_MARKERS: tuple[str, ...] = (
    "서비스 점검",
    "시스템 점검",
)


def _is_neca_download_link(anchor: Any, path_low: str) -> bool:
    if anchor.has_attr("download"):
        return True
    if any(tok in path_low for tok in ("download", "filedown", "attach", "fileview")):
        return True
    return path_low.endswith(_NECA_DOWNLOAD_EXTS)


def _has_neca_detail_identity(parsed: urllib.parse.SplitResult) -> bool:
    """Validate that a NECA report detail link carries the exact non-empty ID required by its endpoint."""
    path_low = parsed.path.rstrip("/").lower()
    expected_param = _NECA_DETAIL_ENDPOINT_PARAMS.get(path_low)
    if expected_param is None:
        return False
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    return any(_NECA_DETAIL_ID_RE.match(v.strip()) for v in qs.get(expected_param, ()))


def _is_neca_announcement_detail(parsed: urllib.parse.SplitResult) -> bool:
    """Match only identifiable announcement detail links under /alarmservice/, never board listings."""
    path_low = parsed.path.rstrip("/").lower()
    if not path_low.startswith(_NECA_ANNOUNCEMENT_PATH_PREFIXES):
        return False
    if not path_low.endswith(("view.do", "detail.do")):
        return False
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    return any(
        k.lower() in _NECA_ANNOUNCEMENT_ID_KEYS
        and any(_NECA_DETAIL_ID_RE.match(v.strip()) for v in vals)
        for k, vals in qs.items()
    )


def _classify_neca_anchor(
    anchor: Any, *, base_url: str, listing_host: str, listing_path: str
) -> tuple[str, str | None, bool]:
    """Classify an anchor on a NECA listing page.

    Returns `(kind, canonical_url, in_report_path)` where `kind` is one of:
    `report_detail`, `download`, `unrelated_announcement`, `self`, `broken`, `other`.
    """
    raw_href = anchor.get("href")
    href_str = str(raw_href).strip() if raw_href is not None else ""
    low_href = href_str.lower()
    onclick_str = str(anchor.get("onclick") or "")
    if (
        not href_str
        or href_str.startswith("#")
        or low_href.startswith(("javascript:", "mailto:", "tel:"))
    ):
        if m := _NECA_GOTO_DETAIL_RE.search(onclick_str):
            seq = m.group(1) or m.group(2)
            detail_url = urllib.parse.urlunsplit(
                ("https", listing_host, _NECA_DETAIL_PATH, f"pblctnSeq={seq}", "")
            )
            return "report_detail", detail_url, True
        if _NECA_DOWNLOAD_FN_RE.search(onclick_str):
            return "download", None, False
        return "broken", None, False

    resolved = urllib.parse.urljoin(base_url, href_str)
    parsed = urllib.parse.urlsplit(resolved)
    if parsed.scheme.lower() not in {"http", "https"}:
        return "other", None, False
    host = parsed.netloc.lower()
    path_low = parsed.path.lower()
    in_report_path = host == listing_host and path_low.startswith(_NECA_REPORT_PATH_PREFIX)
    path_trimmed = parsed.path.rstrip("/").lower()
    if in_report_path and path_trimmed in {listing_path, _NECA_REPORT_PATH_PREFIX.rstrip("/")}:
        return "self", None, True
    if _is_neca_download_link(anchor, path_low):
        return "download", None, in_report_path
    if in_report_path:
        if not _has_neca_detail_identity(parsed):
            return "broken", None, True
        norm_url = urllib.parse.urlunsplit(("https", host, parsed.path, parsed.query, ""))
        return "report_detail", norm_url, True
    if host == listing_host and _is_neca_announcement_detail(parsed):
        return "unrelated_announcement", None, False
    return "other", None, False


def _neca_cell_text(td: Any) -> str:
    parts = [
        str(node).strip()
        for node in td.find_all(string=True)
        if not isinstance(node, Comment)
        and (
            node.parent is None
            or (
                node.parent.name not in {"script", "style"}
                and "hiddenTitle" not in (node.parent.get("class") or [])
            )
        )
    ]
    return " ".join(" ".join(parts).split())


def _extract_neca_row_date(tds: list[Any], detail_td: Any | None) -> date | None:
    """Extract the publication date from row cells without letting dates in the title override it."""
    non_title_tds = [td for td in tds if td is not detail_td] if len(tds) > 1 else tds
    # Prefer a dedicated date-only cell (right-to-left), then any non-title cell containing a date.
    for td in reversed(non_title_tds):
        cell_text = _neca_cell_text(td)
        if _NECA_EXACT_DATE_RE.match(cell_text) and (dt := _extract_first_date(cell_text)):
            return dt
    for td in reversed(non_title_tds):
        cell_text = _neca_cell_text(td)
        if dt := _extract_first_date(cell_text):
            return dt
    return None


def _neca_page_url(base_url: str, page: int) -> str:
    if page <= 1:
        return base_url
    parsed = urllib.parse.urlsplit(base_url)
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k != "pageIndex"
    ]
    params.append(("pageIndex", str(page)))
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(params), "")
    )


def _has_neca_page_link(soup: BeautifulSoup, next_page: int) -> bool:
    fn_re = re.compile(rf"\bfnLinkPage\(\s*['\"]?{next_page}['\"]?\s*\)")
    href_re = re.compile(rf"(?:^|[?&])pageIndex={next_page}(?:&|$)")
    for el in soup.find_all(["button", "a"]):
        if fn_re.search(str(el.get("onclick") or "")):
            return True
        href = str(el.get("href") or "")
        if href and href_re.search(href):
            return True
    return False


def _fetch_neca_nhta(
    url: str,
    since: date,
    timeout: float,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Single-pass row-level validation and extraction for NECA HTA report listings.

    Validation and extraction share the same per-row contract: a row is accepted only when it has both
    a parseable publication date (outside the title cell) and a usable detail link under
    /publicationservice/pblcnmdltchevl/ (either direct href or live NECA goToDetail('<seq>'),
    excluding listing, directory, and download/file links).
    Recognized HTA rows, unlinked table/chrome maintenance banners, or dated interactive/download-only
    rows without an extractable detail link fail closed as a coverage_gap so the checkpoint watermark
    never advances over unreadable content, while linked unrelated announcement notices remain excluded.
    """
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "page_links"
    meta.pages_fetched = 0
    meta.rows_scanned = 0

    listing_parsed = urllib.parse.urlsplit(url)
    listing_host = listing_parsed.netloc.lower()
    listing_path = listing_parsed.path.rstrip("/").lower()
    limit_pages = max(1, max_pages)
    # The live NECA listing interleaves HTA, RR, and PV report series by (report_year DESC, seq DESC),
    # not publication date, and late-year reports can publish in early January of the following year.
    # Safe early stop requires crossing completely past both `since.year` and `since.year - 1`.
    min_report_year = since.year - 1

    recognized_rows = 0
    malformed_report_rows = 0
    seen_recognized_urls: set[str] = set()
    seen_emitted_urls: set[str] = set()
    oldest_seen: date | None = None
    stopped_cleanly = False
    empty_page = False
    stalled_page: int | None = None
    out: list[dict[str, Any]] = []

    session_holder: dict[str, str] = {}
    session_token = _NECA_BROWSER_SESSION.set(session_holder)
    try:
        for page in range(1, limit_pages + 1):
            page_url = _neca_page_url(url, page)
            html = _http_get(page_url, timeout=timeout)
            meta.pages_fetched += 1
            soup = BeautifulSoup(html, "html.parser")

            # Hard HTTP/WAF error banners fail closed anywhere in visible document text.
            # Maintenance phrases fail closed everywhere EXCEPT inside a linked /alarmservice/
            # announcement anchor within a table <td>, so unlinked table banners, captions,
            # headers, and homepage links fail closed while mixed-board notices stay excluded.
            table_unrelated_anchor_ids: set[int] = set()
            for a in soup.select("table tr td a"):
                kind, _detail_url, _in_report = _classify_neca_anchor(
                    a,
                    base_url=page_url,
                    listing_host=listing_host,
                    listing_path=listing_path,
                )
                if kind == "unrelated_announcement":
                    table_unrelated_anchor_ids.add(id(a))

            doc_parts: list[str] = []
            maint_parts: list[str] = []
            for node in soup.find_all(string=True):
                if isinstance(node, Comment):
                    continue
                parent = node.parent
                if parent is not None and parent.name in {"script", "style"}:
                    continue
                text = str(node).strip()
                if not text:
                    continue
                doc_parts.append(text)
                anchor = (
                    parent
                    if parent is not None and parent.name == "a"
                    else (parent.find_parent("a") if parent is not None else None)
                )
                if anchor is not None and id(anchor) in table_unrelated_anchor_ids:
                    continue
                maint_parts.append(text)

            doc_text = " ".join(" ".join(doc_parts).split()).lower()
            maint_text = " ".join(" ".join(maint_parts).split()).lower()
            if any(marker in doc_text for marker in _NECA_HARD_BLOCK_MARKERS) or any(
                marker in maint_text for marker in _NECA_MAINTENANCE_MARKERS
            ):
                meta.rows_scanned = recognized_rows
                meta.coverage_complete = False
                meta.coverage_gap = "neca_nhta returned HTTP 200 block, error, or maintenance page"
                return []

            page_recognized = 0
            page_malformed = 0
            page_new_recognized = 0
            page_newest_date: date | None = None
            page_report_years: list[int] = []

            for tr in soup.select("table tr"):
                if tr.find("tr") is not None:
                    continue
                tds = tr.find_all("td", recursive=False)
                if not tds:
                    continue

                row_text = " ".join(tr.get_text(" ", strip=True).split())
                report_match = _NECA_REPORT_ID_RE.search(row_text)
                has_report_id = report_match is not None

                qualifying_links: list[tuple[str, str, Any]] = []
                unrelated_page_anchor_ids: set[int] = set()
                download_anchor_ids: set[int] = set()
                has_report_path_link = False
                has_download_link = False
                has_broken_link = False

                for a in tr.find_all("a"):
                    kind, canonical_url, in_report_path = _classify_neca_anchor(
                        a,
                        base_url=page_url,
                        listing_host=listing_host,
                        listing_path=listing_path,
                    )
                    if kind == "report_detail" and canonical_url:
                        has_report_path_link = True
                        title = _clean_board_title(a.get_text(" ", strip=True))
                        if len(title) >= 2:
                            qualifying_links.append((canonical_url, title, a.find_parent("td")))
                    elif kind == "download":
                        has_download_link = True
                        download_anchor_ids.add(id(a))
                        if in_report_path:
                            has_report_path_link = True
                    elif kind == "broken":
                        has_broken_link = True
                        if in_report_path:
                            has_report_path_link = True
                    elif kind == "unrelated_announcement":
                        unrelated_page_anchor_ids.add(id(a))

                ignored_onclick_ids = unrelated_page_anchor_ids | download_anchor_ids
                has_report_interactive_trigger = (
                    tr.has_attr("onclick")
                    or tr.find("button") is not None
                    or any(
                        id(el) not in ignored_onclick_ids
                        for el in tr.find_all(attrs={"onclick": True})
                    )
                )

                if qualifying_links:
                    qualifying_links.sort(key=lambda item: -len(item[1]))
                    detail_url, title, detail_td = qualifying_links[0]
                    row_date = _extract_neca_row_date(tds, detail_td)
                    if row_date is None:
                        page_malformed += 1
                        continue
                    page_recognized += 1
                    if report_match is not None:
                        page_report_years.append(int(report_match.group(1)))
                    if detail_url not in seen_recognized_urls:
                        seen_recognized_urls.add(detail_url)
                        page_new_recognized += 1
                    _record_date_bounds(meta, row_date)
                    if page_newest_date is None or row_date > page_newest_date:
                        page_newest_date = row_date
                    if oldest_seen is None or row_date < oldest_seen:
                        oldest_seen = row_date
                    if row_date < since or detail_url in seen_emitted_urls:
                        continue
                    hits = _matches(f"{title} {row_text}", _NECA_OPHTHO_KEYWORDS)
                    if not hits:
                        continue
                    seen_emitted_urls.add(detail_url)
                    item: dict[str, Any] = {
                        "source_id": "neca_nhta",
                        "title": title[:200],
                        "url": detail_url,
                        "published_at": row_date.isoformat(),
                        "matched_keywords": hits[:5],
                    }
                    if report_match is not None:
                        item["report_no"] = report_match.group(0).upper()
                    out.append(item)
                else:
                    row_date = _extract_neca_row_date(tds, None)
                    if (
                        has_report_id
                        or has_report_path_link
                        or (
                            row_date is not None
                            and (
                                has_report_interactive_trigger
                                or has_broken_link
                                or (has_download_link and not unrelated_page_anchor_ids)
                            )
                        )
                    ):
                        page_malformed += 1

            recognized_rows += page_recognized
            malformed_report_rows += page_malformed
            if page_malformed:
                break
            if page_recognized == 0:
                empty_page = True
                break
            page_crossed_year_boundary = (
                len(page_report_years) == page_recognized
                and max(page_report_years) < min_report_year
                and page_newest_date is not None
                and page_newest_date < since
            )
            if page > 1 and page_new_recognized == 0:
                if page_crossed_year_boundary:
                    stopped_cleanly = True
                else:
                    stalled_page = page
                break
            if page_crossed_year_boundary:
                stopped_cleanly = True
                break
            if not _has_neca_page_link(soup, page + 1):
                stopped_cleanly = True
                break
    finally:
        _NECA_BROWSER_SESSION.reset(session_token)
        if "session" in session_holder and "bin" in session_holder:
            _close_agent_browser_session(session_holder["bin"], session_holder["session"])

    meta.rows_scanned = recognized_rows
    if malformed_report_rows:
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"neca_nhta had {malformed_report_rows} recognized report row(s) with unextractable "
            "link, title, or date"
        )
    elif empty_page or recognized_rows == 0:
        meta.coverage_complete = False
        meta.coverage_gap = (
            "neca_nhta returned 0 recognized report rows (changed markup, unrelated board, or blocked response)"
        )
    elif stalled_page is not None:
        meta.coverage_complete = False
        meta.coverage_gap = (
            f"neca_nhta pagination stalled on page {stalled_page} before reaching safe report-year "
            f"boundary (< {min_report_year}) for cutoff {since.isoformat()}"
        )
    elif not stopped_cleanly:
        meta.coverage_complete = False
        oldest_str = oldest_seen.isoformat() if oldest_seen is not None else "unknown"
        meta.coverage_gap = (
            f"neca_nhta hit max_pages={limit_pages} before reaching safe report-year boundary "
            f"(< {min_report_year}) for cutoff {since.isoformat()} (oldest_seen={oldest_str})"
        )
    return out


_BOARD_TRANSIENT_PARAMS = frozenset(
    {
        "pageindex",
        "pageindex2",
        "curpage",
        "npage",
        "pageunit",
        "article.offset",
        "articlelimit",
        "oc",
        "servicekey",
        "apikey",
    }
)

_BOARD_BLOCK_MARKERS: tuple[str, ...] = (
    "access denied",
    "request blocked",
    "400 bad request",
    "403 forbidden",
    "404 not found",
    "503 service unavailable",
    "service unavailable",
    "page not found",
    "웹방화벽",
    "접근이 차단",
    "접근이 거부",
    "페이지를 찾을 수 없",
    "요청하신 페이지",
    "서비스 점검",
    "시스템 점검",
    "attention required",
    "bot detection",
)

_BOARD_EMPTY_MARKERS: tuple[str, ...] = (
    "검색된 결과가 없습니다",
    "등록된 게시물이 없습니다",
    "등록된 게시글이 없습니다",
    "게시물이 없습니다",
    "게시글이 없습니다",
    "자료가 없습니다",
    "조회된 결과가 없습니다",
    "조회된 데이터가 없습니다",
    "등록된 글이 없습니다",
    "등록된 데이터가 존재하지 않습니다",
    "데이터가 존재하지 않습니다",
    "데이터가 없습니다",
    "결과가 없습니다",
    "no data",
    "no results",
)

_BOARD_TOTAL_PAGE_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:총|전체)\s*([\d,]+)\s*페이지"),
    re.compile(r"(?:페이지|page)\s*[\d,]+\s*/\s*([\d,]+)", re.IGNORECASE),
    re.compile(r"\b[\d,]+\s*/\s*([\d,]+)\s*(?:페이지|pages?)\b", re.IGNORECASE),
)

_BOARD_PAGINATION_SELECTORS: tuple[str, ...] = (
    ".pagination",
    ".paging",
    ".paginate",
    ".page-navi",
    ".page_navi",
    ".board-paging",
    '[class*="paging"]',
    '[class*="pagination"]',
    'nav[aria-label*="page" i]',
    'nav[aria-label*="페이지"]',
)


_NEXT_PAGE_TOKENS: tuple[str, ...] = (
    "next",
    "last",
    "end",
    "다음",
    "마지막",
    "끝",
    "›",
    "»",
    ">",
)


def _inspect_board_pagination(
    soup: BeautifulSoup, page_param: str
) -> tuple[list[int], list[int], bool]:
    """Single source of truth for board pagination controls across all nav containers.

    Returns (all_visible_page_nums, actionable_target_nums, has_actionable_next_token).
    """
    param_re = re.compile(rf"(?:^|[?&]){re.escape(page_param)}=(\d+)", re.IGNORECASE)
    onclick_re = re.compile(r"\(\s*['\"]?(\d+)['\"]?\s*\)")
    visible_nums: list[int] = []
    actionable_nums: list[int] = []
    has_next_token = False
    seen_navs: set[int] = set()
    for selector in _BOARD_PAGINATION_SELECTORS:
        for nav in soup.select(selector):
            nav_id = id(nav)
            if nav_id in seen_navs:
                continue
            seen_navs.add(nav_id)
            for el in nav.find_all(["a", "strong", "em", "span", "button"]):
                text = " ".join(el.get_text(" ", strip=True).split())
                cls_text = " ".join(el.get("class") or []).lower()
                aria_label = str(el.get("aria-label") or "").strip().lower()
                title_attr = str(el.get("title") or "").strip().lower()
                href = str(el.get("href") or "").strip()
                onclick = str(el.get("onclick") or "").strip()
                is_disabled = (
                    "disabled" in cls_text
                    or el.has_attr("disabled")
                    or str(el.get("aria-disabled") or "").lower() == "true"
                )
                is_actionable = (
                    el.name in {"a", "button"}
                    and not is_disabled
                    and (
                        el.name == "button"
                        or bool(onclick)
                        or (href and href not in {"#", "#none", "javascript:void(0)"})
                    )
                )
                candidates: list[int] = []
                m_href = param_re.search(href)
                if m_href and int(m_href.group(1)) >= 1:
                    candidates.append(int(m_href.group(1)))
                if onclick:
                    m_on = onclick_re.search(onclick)
                    if m_on and int(m_on.group(1)) >= 1:
                        candidates.append(int(m_on.group(1)))
                if not is_disabled:
                    for attr_name in ("value", "data-page"):
                        attr_val = str(el.get(attr_name) or "").strip()
                        if attr_val.isdigit() and int(attr_val) >= 1:
                            candidates.append(int(attr_val))
                if text.isdigit() and int(text) >= 1:
                    candidates.append(int(text))
                if candidates:
                    visible_nums.extend(candidates)
                    if is_actionable:
                        actionable_nums.extend(candidates)
                if is_actionable and not candidates:
                    label_blob = f"{cls_text} {text.lower()} {aria_label} {title_attr}"
                    if any(tok in label_blob for tok in _NEXT_PAGE_TOKENS):
                        has_next_token = True
    return visible_nums, actionable_nums, has_next_token


_BOARD_SCRIPT_TOTAL_PAGE_RE = re.compile(
    r"\btotalPage\s*=\s*Number\(\s*['\"]?(\d+)['\"]?\s*\)", re.IGNORECASE
)


def _extract_board_total_pages(soup: BeautifulSoup, page_param: str) -> int | None:
    """Return explicit total page count from board pagination text, script, or controls when determinable."""
    doc_text = _visible_text_lower(soup)
    for pat in _BOARD_TOTAL_PAGE_RES:
        m = pat.search(doc_text)
        if m:
            raw = m.group(1).replace(",", "")
            if raw.isdigit() and int(raw) >= 1:
                return int(raw)

    for script in soup.find_all("script"):
        m_script = _BOARD_SCRIPT_TOTAL_PAGE_RE.search(script.get_text())
        if m_script and int(m_script.group(1)) >= 1:
            return int(m_script.group(1))

    visible_nums, _, has_next_token = _inspect_board_pagination(soup, page_param)
    if visible_nums and not has_next_token:
        return max(visible_nums)
    return None


def _board_has_next_page(
    soup: BeautifulSoup,
    page_param: str,
    page_idx: int,
    known_total_pages: int | None,
) -> bool:
    """Return True if pagination controls indicate a page beyond `page_idx`."""
    if known_total_pages is not None and page_idx < known_total_pages:
        return True
    _, actionable_nums, has_next_token = _inspect_board_pagination(soup, page_param)
    if any(n > page_idx for n in actionable_nums):
        return True
    return has_next_token


def _canonicalize_board_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url or "")
    host = (parsed.hostname or "").lower()
    netloc = "www.fss.or.kr" if host == "fss.or.kr" else parsed.netloc
    scheme = (
        "https"
        if parsed.scheme.lower() == "http" and host in {"fss.or.kr", "www.fss.or.kr", "law.go.kr", "www.law.go.kr"}
        else parsed.scheme
    )
    filtered = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _BOARD_TRANSIENT_PARAMS and not k.lower().startswith("srch")
    ]
    return urllib.parse.urlunsplit(
        (scheme, netloc, parsed.path, urllib.parse.urlencode(filtered), "")
    )


def _build_board_page_url(board_spec: BoardAdapterSpec, page_idx: int) -> str:
    parsed = urllib.parse.urlsplit(board_spec.list_url)
    extra_keys = {k.lower() for k in board_spec.extra_params}
    page_key = board_spec.page_param.lower()
    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() != page_key and k.lower() not in extra_keys
    ]
    for k, v in board_spec.extra_params.items():
        params.append((k, v))
    if page_idx > 1:
        params.append((board_spec.page_param, str(page_idx)))
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(params), "")
    )


def _visible_text_lower(soup: BeautifulSoup) -> str:
    parts = [
        str(node).strip()
        for node in soup.find_all(string=True)
        if not isinstance(node, Comment)
        and (node.parent is None or node.parent.name not in {"script", "style"})
    ]
    return " ".join(" ".join(parts).split()).lower()


def _fetch_board(
    spec: SourceSpec,
    board_spec: BoardAdapterSpec,
    since: date,
    timeout: float,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    outcome: _SourceOutcome | None = None,
) -> list[dict[str, Any]]:
    """Generic resilient paginated collector for server-rendered Korean regulatory/dispute boards."""
    meta = outcome if outcome is not None else _SourceOutcome()
    meta.mode = "board_pages"
    limit_pages = max(1, max_pages)
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    meta.pages_fetched = 0
    meta.rows_scanned = 0
    id_re = re.compile(board_spec.id_regex)
    oldest_regular: date | None = None
    unparsed_regular_dates = 0
    malformed_rows = 0
    max_article_id: int | None = None
    prev_page_ids: set[str] | None = None
    known_total_pages: int | None = None
    max_advertised_page = 1
    stopped_cleanly = False

    for page_idx in range(1, limit_pages + 1):
        page_url = _build_board_page_url(board_spec, page_idx)
        html_text = _http_get(page_url, timeout=timeout)
        meta.pages_fetched += 1
        soup = BeautifulSoup(html_text, "html.parser")
        container = soup.select_one(board_spec.container_selector)

        if container is None:
            doc_text = _visible_text_lower(soup)
            anchors = soup.find_all("a", href=True)
            is_blocked_or_full_doc = (
                any(marker in doc_text for marker in _BOARD_BLOCK_MARKERS)
                or not anchors
                or soup.find("html") is not None
                or soup.find("body") is not None
            )
            if page_idx > 1 or is_blocked_or_full_doc:
                raise RuntimeError(
                    f"{spec.source_id}: expected board structure missing "
                    f"({board_spec.container_selector})"
                )
            # Minimal anchor-only fragment (no full HTML document or error markers):
            # extract matching links but fail closed on coverage_complete.
            meta.rows_scanned = len(anchors)
            for a in anchors:
                title = _clean_board_title(a.get_text(" ", strip=True))
                if len(title) < 2:
                    continue
                cc_match = classify_candidate(spec.source_id, title)
                if not cc_match.matched:
                    continue
                canonical_url = _canonicalize_board_url(
                    urllib.parse.urljoin(page_url, str(a["href"]).strip())
                )
                if canonical_url in seen_keys:
                    continue
                seen_keys.add(canonical_url)
                out.append(
                    {
                        "source_id": spec.source_id,
                        "title": title[:200],
                        "url": canonical_url,
                        "matched_keywords": list(cc_match.matched_keywords[:8]),
                        "match_channel": cc_match.channel,
                        "matched_workflows": list(cc_match.matched_workflows),
                    }
                )
            meta.coverage_complete = False
            meta.coverage_gap = (
                f"{spec.source_id}: expected board container missing "
                f"({board_spec.container_selector}); fell back to anchor scan"
            )
            return out

        rows = soup.select(board_spec.row_selector)
        page_article_ids: set[str] = set()
        page_new_keys = 0
        page_oldest_regular: date | None = None

        for row in rows:
            a = row.select_one(board_spec.link_selector)
            if a is None:
                row_lower = " ".join(row.get_text(" ", strip=True).split()).lower()
                is_header_row = (
                    row.find("th") is not None and row.find("td") is None
                )
                is_empty_placeholder = not row_lower or any(
                    marker in row_lower for marker in _BOARD_EMPTY_MARKERS
                )
                if is_header_row or is_empty_placeholder:
                    continue
                if board_spec.empty_row_skip_without_link:
                    # FSC wraps non-article spacer <li> nodes alongside article <li> rows.
                    # Only skip rows lacking article content/date metadata; fail closed on
                    # actual article rows whose expected link disappeared.
                    has_article_signal = (
                        row.select_one(".cont, .subject, .day") is not None
                        or _extract_first_date(row_lower) is not None
                        or len(row_lower) >= 6
                    )
                    if not has_article_signal:
                        continue
                malformed_rows += 1
                continue
            raw_href = str(a.get("href") or "").strip()
            if board_spec.id_attr and board_spec.detail_url_template:
                attr_id = str(a.get(board_spec.id_attr) or "").strip()
                if not attr_id.isdigit():
                    malformed_rows += 1
                    continue
                article_id: str | None = attr_id
                canonical_url = _canonicalize_board_url(
                    board_spec.detail_url_template.format(id=attr_id)
                )
            else:
                canonical_url = _canonicalize_board_url(
                    urllib.parse.urljoin(page_url, raw_href)
                )
                if (
                    not raw_href
                    or raw_href.startswith("#")
                    or raw_href.lower().startswith("javascript:")
                    or canonical_url == _canonicalize_board_url(page_url)
                ):
                    malformed_rows += 1
                    continue
                id_match = id_re.search(canonical_url) or id_re.search(raw_href)
                article_id = id_match.group(1) if id_match else None
            meta.rows_scanned += 1
            if article_id and article_id.isdigit():
                art_int = int(article_id)
                if max_article_id is None or art_int > max_article_id:
                    max_article_id = art_int
            row_key = f"{spec.source_id}:{article_id}" if article_id else canonical_url
            page_article_ids.add(row_key)

            tds = [" ".join(td.get_text(" ", strip=True).split()) for td in row.find_all("td")]
            is_pinned = bool(
                tds
                and len(tds) >= 3
                and not re.fullmatch(r"\d+", tds[0].replace(",", ""))
                and any(tok in tds[0] for tok in ("공지", "중요", "알림"))
            )

            row_date: date | None = None
            if board_spec.has_date:
                if board_spec.date_selector:
                    date_el = row.select_one(board_spec.date_selector)
                    if date_el is not None:
                        row_date = _extract_first_date(date_el.get_text(" ", strip=True))
                if row_date is None and tds:
                    row_date = next(
                        (d for cell in reversed(tds) if (d := _extract_first_date(cell))),
                        None,
                    )
                if row_date is None:
                    row_date = _extract_first_date(row.get_text(" ", strip=True))
                if row_date is not None and not is_pinned:
                    _record_date_bounds(meta, row_date)
                    if page_oldest_regular is None or row_date < page_oldest_regular:
                        page_oldest_regular = row_date
                    if oldest_regular is None or row_date < oldest_regular:
                        oldest_regular = row_date
                elif row_date is None and not is_pinned:
                    unparsed_regular_dates += 1

            if row_key in seen_keys:
                continue
            seen_keys.add(row_key)
            page_new_keys += 1

            # Rollup boards (e.g. MOHW 건강보험정책심의위원회) update yearly rollup posts
            # in-place while retaining the initial creation date; never drop page-1 rows by old date.
            if (
                board_spec.has_date
                and not (board_spec.rollup_board and page_idx == 1)
                and row_date is not None
                and row_date < since
            ):
                continue

            title = _clean_board_title(a.get_text(" ", strip=True))
            if len(title) < 2:
                malformed_rows += 1
                continue

            attachments: list[str] = []
            att_labels: list[str] = []
            if board_spec.attachment_selector:
                seen_att: set[str] = set()
                for att in row.select(board_spec.attachment_selector):
                    att_href = str(att.get("href") or "").strip()
                    att_url = (
                        _canonicalize_board_url(urllib.parse.urljoin(page_url, att_href))
                        if att_href
                        else ""
                    )
                    att_label = _clean_board_title(
                        str(att.get("title") or "") or att.get_text(" ", strip=True)
                    )
                    if att_label:
                        att_labels.append(att_label)
                    entry = (
                        f"{att_label} ({att_url})"
                        if att_label and att_url
                        else (att_url or att_label)
                    )
                    if entry and entry not in seen_att:
                        seen_att.add(entry)
                        attachments.append(entry)

            row_text = " ".join(tds) if tds else " ".join(row.get_text(" ", strip=True).split())
            cc_match = classify_candidate(
                spec.source_id,
                title,
                context_text=row_text,
                attachments=" ".join(att_labels),
            )
            if not cc_match.matched:
                continue

            item: dict[str, Any] = {
                "source_id": spec.source_id,
                "title": title[:200],
                "url": canonical_url,
                "matched_keywords": list(cc_match.matched_keywords[:8]),
                "match_channel": cc_match.channel,
                "matched_workflows": list(cc_match.matched_workflows),
            }
            if row_date is not None:
                item["published_at"] = row_date.isoformat()
            if article_id:
                item["board_article_id"] = article_id
            if attachments:
                item["attachments"] = attachments
            out.append(item)

        if not page_article_ids:
            if page_idx == 1:
                meta.coverage_complete = False
                meta.coverage_gap = f"{spec.source_id}: 0 rows found on page 1"
            else:
                doc_text = _visible_text_lower(soup)
                has_empty_marker = any(
                    marker in doc_text for marker in _BOARD_EMPTY_MARKERS
                ) and not any(marker in doc_text for marker in _BOARD_BLOCK_MARKERS)
                beyond_advertised = page_idx > max_advertised_page
                beyond_total_pages = (
                    known_total_pages is not None and page_idx > known_total_pages
                )
                if beyond_advertised and (has_empty_marker or beyond_total_pages):
                    stopped_cleanly = True
                else:
                    meta.coverage_complete = False
                    meta.coverage_gap = (
                        f"{spec.source_id} unexpected empty page {page_idx}"
                    )
            break

        # Only extract pagination bounds from non-empty pages so an unexplained
        # empty follow-up page can never self-justify its own exhaustion.
        page_total = _extract_board_total_pages(soup, board_spec.page_param)
        if page_total is not None:
            known_total_pages = (
                page_total
                if known_total_pages is None
                else max(known_total_pages, page_total)
            )
            max_advertised_page = max(max_advertised_page, page_total)
        vis_nums, act_nums, has_next_tok = _inspect_board_pagination(
            soup, board_spec.page_param
        )
        if vis_nums or act_nums:
            max_advertised_page = max(max_advertised_page, *vis_nums, *act_nums)
        if has_next_tok:
            max_advertised_page = max(max_advertised_page, page_idx + 1)

        if page_idx > 1 and (
            (prev_page_ids is not None and page_article_ids == prev_page_ids)
            or page_new_keys == 0
        ):
            meta.coverage_complete = False
            meta.coverage_gap = f"{spec.source_id}: repeated_page on page {page_idx}"
            break
        prev_page_ids = page_article_ids

        if board_spec.has_date and page_oldest_regular is not None and page_oldest_regular < since:
            stopped_cleanly = True
            break
        if not board_spec.has_date:
            expected_page_size = int(board_spec.extra_params.get("pageUnit", "100"))
            has_next = (
                page_idx < max_advertised_page
                or _board_has_next_page(
                    soup, board_spec.page_param, page_idx, known_total_pages
                )
            )
            if not has_next and (
                (known_total_pages is not None and page_idx >= known_total_pages)
                or len(page_article_ids) < expected_page_size
            ):
                stopped_cleanly = True
                break

    if max_article_id is not None:
        meta.cursor_after = {"max_article_id": max_article_id}
    if malformed_rows > 0:
        meta.coverage_complete = False
        malformed_msg = (
            f"{spec.source_id} skipped {malformed_rows} malformed row(s) "
            f"missing link ({board_spec.link_selector})"
        )
        if not meta.coverage_gap:
            meta.coverage_gap = malformed_msg
        else:
            meta.coverage_gap = f"{malformed_msg} ({meta.coverage_gap})"
    if (
        board_spec.has_date
        and not board_spec.rollup_board
        and meta.rows_scanned > 0
        and (oldest_regular is None or unparsed_regular_dates > 0)
    ):
        meta.coverage_complete = False
        date_msg = (
            f"{spec.source_id} failed to parse dates on dated board"
            if oldest_regular is None
            else f"{spec.source_id} failed to parse dates on {unparsed_regular_dates} regular row(s)"
        )
        if not meta.coverage_gap:
            meta.coverage_gap = date_msg
        elif "failed to parse dates" not in meta.coverage_gap:
            meta.coverage_gap = f"{date_msg} ({meta.coverage_gap})"
    if not stopped_cleanly and meta.coverage_complete:
        if board_spec.has_date and oldest_regular is not None and oldest_regular >= since:
            meta.coverage_complete = False
            meta.coverage_gap = (
                f"{spec.source_id} hit max_pages={limit_pages} before reaching cutoff "
                f"{since.isoformat()} (oldest_seen={oldest_regular.isoformat()})"
            )
        elif not board_spec.has_date:
            meta.coverage_complete = False
            meta.coverage_gap = (
                f"{spec.source_id} hit max_pages={limit_pages} without reaching end of undated board"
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
    has_full_scan_baseline: bool = False,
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
                timeout,
                since=cutoff,
                prev_seen=prev_seen,
                has_full_scan_baseline=has_full_scan_baseline,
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
                has_full_scan_baseline=has_full_scan_baseline,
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
        elif sid == "law_statute_api":
            items = _fetch_law_statute(cutoff, timeout, outcome=meta)
        elif sid == "law_admrul_api":
            items = _fetch_law_admrul(timeout, since=cutoff, outcome=meta)
        elif sid in BOARD_ADAPTERS:
            items = _fetch_board(
                spec,
                BOARD_ADAPTERS[sid],
                cutoff,
                timeout,
                max_pages=max_pages,
                outcome=meta,
            )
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
        elif sid == "neca_nhta":
            items = _fetch_neca_nhta(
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
    return _canonicalize_board_url(url)


def _candidate_identity(item: dict[str, Any]) -> str:
    sid = str(item.get("source_id") or "")
    if sid in {"law_prec_api", "scourt_major_rulings"} and item.get("case_key"):
        return f"court:{item['case_key']}"
    if sid == "law_statute_api" and item.get("lsi_seq"):
        eff = item.get("effective_from") or ""
        return f"law_statute_api:{item['lsi_seq']}:{eff}" if eff else f"law_statute_api:{item['lsi_seq']}"
    if sid == "pubmed_tier1" and item.get("pmid"):
        return f"pubmed_tier1:{item['pmid']}"
    if sid in {"hira_fee_api", "hira_drug_price_api", "hira_material_api"} and item.get("code"):
        eff = item.get("effective_from") or ""
        return f"{sid}:{item['code']}:{eff}" if eff else f"{sid}:{item['code']}"
    if sid in BOARD_ADAPTERS and item.get("board_article_id"):
        return f"{sid}:id:{item['board_article_id']}"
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
        if item.get("fda_entity_uuid"):
            return f"fda_medwatch:uuid:{item['fda_entity_uuid']}"
        if item.get("url"):
            return f"fda_medwatch:{_canonical_url_for_id(str(item['url']))}"
    if sid == "mfds_device_recall_api" and item.get("dept_receipt_no") and item.get("recall_item_seq"):
        return f"mfds_device_recall_api:{item['dept_receipt_no']}:{item['recall_item_seq']}"
    if sid in {"mfds_safety_api", "mfds_drug_recall_api", "mfds_device_recall_api"}:
        pub = str(item.get("published_at") or "")
        return f"{sid}:{_canonical_url_for_id(str(item.get('url') or ''))}:{pub}:{item.get('title', '')[:120]}"
    return f"{sid}:{_canonical_url_for_id(str(item.get('url') or ''))}:{item.get('title', '')[:80]}"


def _candidate_fingerprint(item: dict[str, Any]) -> str:
    payload: dict[str, Any] = {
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
    if item.get("match_channel"):
        payload["match_channel"] = item["match_channel"]
    if item.get("matched_workflows"):
        payload["matched_workflows"] = sorted(item["matched_workflows"])
    if item.get("source_id") == "fda_medwatch":
        payload["url"] = item.get("url", "")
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
            if kws:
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
    current_profile_version = profiles.PROFILE_REGISTRY_VERSION

    plan: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []
    for sid in selected:
        prev = state_sources.get(sid) or {}
        # Never seed enumeration watermarks from HTTP probe timestamps in sources.jsonl.
        prev_success = prev.get("last_success_at")
        prev_profile_version = prev.get("profile_registry_version")
        has_cc_profiles = profiles.source_has_cross_cutting_profiles(sid)
        profile_updated = (
            state_path is not None
            and prev_success is not None
            and has_cc_profiles
            and prev_profile_version != current_profile_version
        )

        pending = prev.get("pending_retry") if isinstance(prev.get("pending_retry"), dict) else None
        pending_window_since: date | None = None
        if pending and pending.get("window_since"):
            try:
                pending_window_since = date.fromisoformat(str(pending["window_since"]))
            except ValueError:
                pending_window_since = None
        pending_version = (
            pending.get("profile_registry_version")
            if isinstance(pending, dict) and pending.get("profile_registry_version") is not None
            else prev_profile_version
        )
        pending_profile_stale = (
            state_path is not None
            and has_cc_profiles
            and pending is not None
            and pending_version != current_profile_version
        )
        if pending_profile_stale:
            # Invalidate cached partial partitions from a prior profile version so
            # retry_failed re-evaluates every partition under the updated profiles,
            # while preserving the earlier retry window below.
            pending = None
            profile_updated = True
        prev_status = prev.get("last_status")
        if retry_failed and prev_status == "ok" and not pending and not profile_updated:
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
                "reclassified_for_profile_update": False,
            }
            continue

        only_partitions: set[str] | None = None
        reclassified = False
        if retry_failed and pending and pending.get("failed_partitions"):
            only_partitions = set(pending["failed_partitions"])
            source_cutoff = (
                date.fromisoformat(pending["window_since"])
                if pending.get("window_since")
                else default_cutoff
            )
            window_basis = "retry_failed_partitions"
            reclassified = profile_updated
        elif retry_failed and since is None and prev.get("last_window_since") and not profile_updated:
            source_cutoff = date.fromisoformat(prev["last_window_since"])
            window_basis = "retry_failed_window"
        elif since is not None:
            source_cutoff = since
            window_basis = "explicit_since"
            reclassified = profile_updated
        elif prev_success is not None and state_path is not None:
            prev_day = _parse_iso_to_kst_date(prev_success)
            if prev_day is not None:
                checkpoint_cutoff = prev_day - timedelta(days=overlap_days)
                if profile_updated:
                    source_cutoff = min(checkpoint_cutoff, default_cutoff)
                    window_basis = "profile_update_reclassification"
                    reclassified = True
                else:
                    source_cutoff = checkpoint_cutoff
                    window_basis = "state_checkpoint"
            else:
                source_cutoff = default_cutoff
                window_basis = "default_lookback"
                reclassified = profile_updated
        else:
            source_cutoff = default_cutoff
            window_basis = (
                "profile_update_reclassification"
                if profile_updated
                else "default_lookback"
            )
            reclassified = profile_updated

        if pending_window_since is not None and source_cutoff > pending_window_since:
            source_cutoff = pending_window_since
        if (
            retry_failed
            and since is None
            and prev_status != "ok"
            and prev.get("last_window_since")
        ):
            failed_window_since = date.fromisoformat(str(prev["last_window_since"]))
            source_cutoff = min(source_cutoff, failed_window_since)

        plan[sid] = {
            "action": "fetch",
            "prev": prev,
            "prev_success": prev_success,
            "cutoff": source_cutoff,
            "basis": window_basis,
            "only_partitions": only_partitions,
            "pending": pending if retry_failed else None,
            "reclassified_for_profile_update": reclassified,
        }
        to_fetch.append(sid)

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
        prev_cursor = cfg["prev"].get("cursor") if isinstance(cfg["prev"], dict) else None
        has_full_scan_baseline = isinstance(prev_cursor, dict) and bool(
            prev_cursor.get("full_scan_enrolled")
        )
        if _fetch_one_source is _DEFAULT_FETCH_ONE_SOURCE:
            items, local_errors = _fetch_one_source(
                sid,
                spec,
                cfg["cutoff"],
                timeout,
                max_pages=max_pages,
                only_partitions=cfg["only_partitions"],
                prev_seen=prev_seen_map,
                has_full_scan_baseline=has_full_scan_baseline,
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

        annotated_items: list[dict[str, Any]] = []
        new_seen_map: dict[str, str] = {}
        new_or_changed_count = 0
        for row in items:
            enriched = dict(row)
            cid = _candidate_identity(enriched)
            fp = _candidate_fingerprint(enriched)
            enriched["candidate_id"] = cid
            enriched["fingerprint"] = fp
            if state_path is None or cid not in prev_seen:
                change_status = "new"
            elif prev_seen[cid] != fp:
                change_status = "changed"
            else:
                change_status = "unchanged"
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
            "reclassified_for_profile_update": bool(cfg["reclassified_for_profile_update"]),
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
                "profile_registry_version": (
                    current_profile_version
                    if is_complete_ok
                    else prev.get("profile_registry_version")
                ),
                "cursor": meta.cursor_after if is_complete_ok else prev.get("cursor"),
                "seen": (meta.baseline_seen | prev_seen | new_seen_map)
                if is_complete_ok
                else prev_seen,
                "last_signals": annotated_items if is_complete_ok else [],
                "last_receipt": src_receipt,
            }
            if not is_complete_ok and meta.partitions_total > 1 and meta.failed_partitions:
                updated_entry["pending_retry"] = {
                    "attempt_started_at": pending_started_at or run_iso,
                    "run_date_kst": run_date_kst.isoformat(),
                    "window_since": cfg["cutoff"].isoformat(),
                    "profile_registry_version": current_profile_version,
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
