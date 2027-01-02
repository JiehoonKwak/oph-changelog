"""Declarative 2-channel signal & archive profile registry.

Single source of truth for:
- Channel 1 (`ophtho_specific`): unpolluted ophthalmic vocabulary and boundary-safe matcher.
- Channel 2 (`cross_cutting`): precision multi-term workflow profiles for eye-keyword-free
  regulatory, statutory, reimbursement, indemnity, and systemic ocular-toxicity signals.
- Statute (`LID`), administrative rule (`admrul`), and server-rendered Korean board adapters.

Consumed by both `signals.py` and `archive/` (`services.py`, `audit.py`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from types import MappingProxyType
from typing import Any

# Channel 1: Ophthalmic-specific Korean vocabulary (never polluted with generic insurance/legal words).
OPHTHO_KO_KEYWORDS: tuple[str, ...] = (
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

OPHTHO_EN_KEYWORDS: tuple[str, ...] = (
    "ophthalm",
    "ocular",
    "intravitreal",
    "vitreous",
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
    "eye condition",
    "eye drops",
    "eye ointment",
    "eye injection",
    "eye infection",
    "eyewash",
    "dry eye",
    "vision loss",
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

_BOUNDARY_NOISE_RE = re.compile(
    r"사\s*시험|(?:검사|조사|심사)시(?:약|스템)|"
    r"(?:검사|조사|심사)시(?:에(?:는|도|서)?|의|로|와|과|까지|부터|마다)?(?=\s|$|[,.()·])|"
    r"(?:제?\d+|사|법|방|제|초|대|현|개정|수정)안과"
)


def match_keywords(text: str, keywords: tuple[str, ...]) -> list[str]:
    """Boundary-safe substring matcher that excludes non-ophthalmic Korean homographs."""
    low = _BOUNDARY_NOISE_RE.sub("", (text or "").lower())
    return [kw for kw in keywords if kw.lower() in low]


@dataclass(frozen=True)
class CrossCuttingProfile:
    workflow_id: str
    name_ko: str
    sources: tuple[str, ...]
    required_terms: tuple[str, ...]
    context_terms: tuple[str, ...] = ()
    exclude_terms: tuple[str, ...] = ()
    instruments: tuple[str, ...] = ()
    issuers: tuple[str, ...] = ()


@dataclass(frozen=True)
class StatuteSpec:
    name_ko: str
    law_id: str
    issuers: tuple[str, ...]
    workflows: tuple[str, ...]


@dataclass(frozen=True)
class AdminRuleSpec:
    query: str
    allowed_issuers: tuple[str, ...]
    workflows: tuple[str, ...] = ()


@dataclass(frozen=True)
class BoardAdapterSpec:
    source_id: str
    list_url: str
    page_param: str
    container_selector: str
    row_selector: str
    link_selector: str
    id_regex: str
    date_selector: str | None = None
    attachment_selector: str | None = None
    extra_params: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    empty_row_skip_without_link: bool = False
    has_date: bool = True
    rollup_board: bool = False
    id_attr: str | None = None
    detail_url_template: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.extra_params, MappingProxyType):
            object.__setattr__(self, "extra_params", MappingProxyType(dict(self.extra_params)))


@dataclass(frozen=True)
class MatchResult:
    matched: bool
    channel: str | None
    matched_workflows: tuple[str, ...]
    matched_keywords: tuple[str, ...]


STATUTE_SPECS: tuple[StatuteSpec, ...] = (
    StatuteSpec(
        "의료법",
        "001788",
        ("보건복지부",),
        (
            "workflow:records_release",
            "workflow:noncovered_reporting",
            "workflow:legal_duties_consent",
        ),
    ),
    StatuteSpec(
        "의료법 시행규칙",
        "007863",
        ("보건복지부",),
        ("workflow:records_release", "workflow:noncovered_reporting"),
    ),
    StatuteSpec(
        "의료법 시행령",
        "004482",
        ("보건복지부",),
        (
            "workflow:records_release",
            "workflow:noncovered_reporting",
            "workflow:legal_duties_consent",
        ),
    ),
    StatuteSpec(
        "보험업법",
        "001532",
        ("금융위원회",),
        ("workflow:indemnity_medical_consultation", "workflow:records_release"),
    ),
    StatuteSpec(
        "보험업법 시행령",
        "003654",
        ("금융위원회",),
        ("workflow:indemnity_medical_consultation", "workflow:records_release"),
    ),
    StatuteSpec(
        "국민건강보험법",
        "001971",
        ("보건복지부",),
        ("workflow:claims_mechanics", "workflow:noncovered_reporting"),
    ),
    StatuteSpec(
        "국민건강보험법 시행령",
        "002813",
        ("보건복지부",),
        ("workflow:claims_mechanics", "workflow:noncovered_reporting"),
    ),
    StatuteSpec(
        "국민건강보험법 시행규칙",
        "006696",
        ("보건복지부",),
        ("workflow:claims_mechanics", "workflow:visual_disability"),
    ),
    StatuteSpec(
        "환자안전법",
        "012242",
        ("보건복지부",),
        ("workflow:patient_safety_kops",),
    ),
    StatuteSpec(
        "환자안전법 시행령",
        "012578",
        ("보건복지부",),
        ("workflow:patient_safety_kops",),
    ),
    StatuteSpec(
        "환자안전법 시행규칙",
        "012635",
        ("보건복지부",),
        ("workflow:patient_safety_kops",),
    ),
    StatuteSpec(
        "의료기기법",
        "009514",
        ("식품의약품안전처",),
        ("workflow:patient_safety_kops",),
    ),
    StatuteSpec(
        "약사법",
        "001783",
        ("보건복지부", "식품의약품안전처"),
        ("workflow:systemic_ocular_toxicity", "workflow:claims_mechanics"),
    ),
    StatuteSpec(
        "의료기사 등에 관한 법률",
        "001785",
        ("보건복지부",),
        ("workflow:records_release",),
    ),
    StatuteSpec(
        "장애인복지법",
        "000187",
        ("보건복지부",),
        ("workflow:visual_disability",),
    ),
    StatuteSpec(
        "장애인복지법 시행규칙",
        "007972",
        ("보건복지부",),
        ("workflow:visual_disability", "workflow:legal_duties_consent"),
    ),
    StatuteSpec(
        "의료사고 피해구제 및 의료분쟁 조정 등에 관한 법률",
        "011374",
        ("보건복지부",),
        ("workflow:legal_duties_consent",),
    ),
    StatuteSpec(
        "의료사고 피해구제 및 의료분쟁 조정 등에 관한 법률 시행령",
        "011585",
        ("보건복지부",),
        ("workflow:legal_duties_consent",),
    ),
)

ADMIN_RULE_SPECS: tuple[AdminRuleSpec, ...] = (
    AdminRuleSpec("요양급여", ("보건복지부",), ("workflow:claims_mechanics",)),
    AdminRuleSpec(
        "심사·지급업무 처리기준", ("보건복지부",), ("workflow:claims_mechanics",)
    ),
    AdminRuleSpec("안과", ("보건복지부", "식품의약품안전처"), ()),
    AdminRuleSpec("비급여 진료비용", ("보건복지부",), ("workflow:noncovered_reporting",)),
    AdminRuleSpec(
        "선별급여",
        ("보건복지부",),
        ("workflow:noncovered_reporting", "workflow:claims_mechanics"),
    ),
    AdminRuleSpec("장애정도판정", ("보건복지부",), ("workflow:visual_disability",)),
    AdminRuleSpec("장애정도심사규정", ("보건복지부",), ("workflow:visual_disability",)),
    AdminRuleSpec("장애인보조기기", ("보건복지부",), ("workflow:visual_disability",)),
    AdminRuleSpec(
        "보험업감독규정",
        ("금융위원회",),
        ("workflow:indemnity_medical_consultation", "workflow:records_release"),
    ),
    AdminRuleSpec(
        "보험업감독업무시행세칙",
        ("금융감독원",),
        ("workflow:indemnity_medical_consultation",),
    ),
)

BOARD_ADAPTERS: Mapping[str, BoardAdapterSpec] = MappingProxyType(
    {
        "fss_press": BoardAdapterSpec(
            source_id="fss_press",
            list_url="https://www.fss.or.kr/fss/bbs/B0000188/list.do?menuNo=200218",
            page_param="pageIndex",
            container_selector="table.list-data",
            row_selector="table.list-data tbody tr",
            link_selector="td:nth-child(2) a[href]",
            id_regex=r"nttId=(\d+)",
            attachment_selector='a[href*="fileDown.do"]',
            has_date=True,
        ),
        "fss_dispute": BoardAdapterSpec(
            source_id="fss_dispute",
            list_url="https://www.fss.or.kr/fss/job/fncCnflCase/list.do?menuNo=200516",
            page_param="pageIndex",
            container_selector="table.list-data",
            row_selector="table.list-data tbody tr",
            link_selector="td:nth-child(4) a[href]",
            id_regex=r"caseSlno=(\d+)",
            attachment_selector='a[href*="fileDown.do"]',
            has_date=True,
        ),
        "fsc_press": BoardAdapterSpec(
            source_id="fsc_press",
            list_url="https://www.fsc.go.kr/no010101",
            page_param="curPage",
            container_selector=".board-list-wrap",
            row_selector=".board-list-wrap ul > li",
            link_selector=".cont .subject a[href]",
            id_regex=r"/no010101/(\d+)",
            date_selector=".day",
            attachment_selector='a[href*="/comm/getFile"]',
            empty_row_skip_without_link=True,
            has_date=True,
        ),
        "mohw_health_policy_committee": BoardAdapterSpec(
            source_id="mohw_health_policy_committee",
            list_url="https://www.mohw.go.kr/board.es?act=list&bid=0045&cg_code=&list_depth=1&list_no=355787&mid=a10107010000&tag=",
            page_param="nPage",
            container_selector="table.tstyle_list",
            row_selector="table.tstyle_list tbody tr",
            link_selector="a.txt_title[href], td:nth-child(2) a[href]",
            id_regex=r"list_no=(\d+)",
            has_date=True,
            rollup_board=True,
        ),
        "hira_drug_committee": BoardAdapterSpec(
            source_id="hira_drug_committee",
            list_url="https://www.hira.or.kr/bbsDummy.do?pgmid=HIRAA030014040000",
            page_param="pageIndex",
            extra_params={"pageUnit": "100"},
            container_selector="table",
            row_selector="table tbody tr",
            link_selector="td.col-tit a[href], td:nth-child(2) a[href]",
            id_regex=r"brdBltNo=(\d+)",
            has_date=False,
        ),
        "kops_safety_alerts": BoardAdapterSpec(
            source_id="kops_safety_alerts",
            list_url="https://www.kops.or.kr/portal/aam/atent/atentAlarmCntrmsrList.do",
            page_param="page",
            container_selector=".tbl_list",
            row_selector=".tbl_list table tbody tr",
            link_selector="td.txt_info a.fnMoveDetail",
            id_regex=r"atentAlarmNo=(\d+)",
            has_date=True,
            id_attr="data-atentalarmno",
            detail_url_template="https://www.kops.or.kr/portal/aam/atent/atentAlarmCntrmsrDetail.do?atentAlarmNo={id}",
        ),
    }
)

CROSS_CUTTING_PROFILES: tuple[CrossCuttingProfile, ...] = (
    CrossCuttingProfile(
        workflow_id="workflow:indemnity_medical_consultation",
        name_ko="실손의료보험·의료자문·보험금 지급기준",
        sources=("fss_press", "fsc_press", "fss_dispute", "law_admrul_api"),
        required_terms=(
            "의료자문",
            "실손보험",
            "실손의료보험",
            "실손의료",
            "보험업감독규정",
            "보험업감독업무시행세칙",
            "의료자문 표준내부통제기준",
            "제3의료기관",
            "입원의료비",
            "통원의료비",
            "비급여 과잉",
            "보험금 지급기준",
        ),
        context_terms=(
            "의료자문",
            "비급여",
            "의료기관",
            "진료비",
            "입원",
            "통원",
            "지급기준",
            "표준내부통제기준",
            "표준약관",
            "감독규정",
            "시행세칙",
            "분쟁조정",
            "5세대",
            "개정",
            "심사",
            "면책",
        ),
        exclude_terms=(
            "자동차보험",
            "자배법",
            "퇴직연금",
            "예대금리차",
            "가계대출",
            "주가조작",
            "불공정거래",
            "가상자산",
            "정기인사",
            "채용",
            "보험료 절감",
            "보험료 할인",
        ),
        instruments=(
            "보험업법",
            "보험업법 시행령",
            "보험업감독규정",
            "보험업감독업무시행세칙",
        ),
        issuers=("금융감독원", "금융위원회"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:records_release",
        name_ko="진료기록 사본발급·실손청구 전산화·환자 본인확인",
        sources=("law_statute_api", "law_admrul_api", "fsc_press", "fss_press", "moleg_prenotice"),
        required_terms=(
            "진료기록",
            "의무기록",
            "사본발급",
            "사본 발급",
            "실손보험 청구 전산화",
            "실손청구 전산화",
            "청구전산화",
            "실손24",
            "요양기관 본인확인",
            "진료기록부",
            "의료법 시행규칙",
            "의료법 시행령",
            "의료법",
        ),
        context_terms=(
            "발급",
            "열람",
            "사본",
            "전산화",
            "청구",
            "본인확인",
            "서식",
            "기록",
            "시행",
            "개정",
            "의료법",
            "보험업법",
        ),
        exclude_terms=(
            "채용",
            "국정감사",
            "예대금리차",
            "불공정거래",
            "가상자산",
            "수의사",
            "동물병원",
        ),
        instruments=(
            "의료법",
            "의료법 시행령",
            "의료법 시행규칙",
            "보험업법",
            "보험업법 시행령",
            "의료기사 등에 관한 법률",
        ),
        issuers=("보건복지부", "금융위원회", "금융감독원"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:noncovered_reporting",
        name_ko="비급여 보고·진료비용 공개·관리급여·선별급여",
        sources=(
            "law_statute_api",
            "law_admrul_api",
            "hira_notices",
            "moleg_prenotice",
            "mohw_health_policy_committee",
            "nhis_noncovered",
        ),
        required_terms=(
            "비급여 보고",
            "비급여보고",
            "비급여 진료비용",
            "비급여진료비용",
            "관리급여",
            "선별급여",
            "임의비급여",
            "비급여 공개",
            "비급여 고지",
            "비급여 관리",
            "건강보험정책심의위원회",
            "건정심",
        ),
        context_terms=(
            "비급여",
            "관리급여",
            "선별급여",
            "진료비용",
            "보고",
            "공개",
            "항목",
            "고시",
            "개정",
            "의결",
            "건정심",
        ),
        exclude_terms=(
            "정기 직원 채용",
            "채용 안내",
            "홈페이지 시스템 점검",
        ),
        instruments=(
            "의료법",
            "의료법 시행규칙",
            "국민건강보험법",
            "비급여 진료비용 등의 보고 및 공개에 관한 기준",
            "선별급여 지정 및 실시 등에 관한 기준",
        ),
        issuers=("보건복지부", "건강보험심사평가원", "국민건강보험공단"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:claims_mechanics",
        name_ko="요양급여 청구방법·명세서·특정내역·심사·이의신청",
        sources=("hira_notices", "law_admrul_api", "moleg_prenotice"),
        required_terms=(
            "청구방법",
            "명세서",
            "특정내역",
            "심사불능",
            "보완청구",
            "이의신청",
            "선별집중심사",
            "요양급여비용 청구",
            "요양급여의 적용기준",
            "질병군",
            "허가초과",
        ),
        context_terms=(
            "청구",
            "명세서",
            "특정내역",
            "심사",
            "이의신청",
            "요양급여",
            "수가",
            "고시",
            "개정",
            "질병군",
            "허가초과",
            "안내",
            "사례",
            "코드",
            "목록",
            "항목",
        ),
        exclude_terms=(
            "정기 직원 채용",
            "채용 안내",
            "홈페이지 시스템 점검",
        ),
        instruments=(
            "국민건강보험법",
            "국민건강보험법 시행령",
            "요양급여비용 청구방법, 심사청구서·명세서서식 및 작성요령",
        ),
        issuers=("보건복지부", "건강보험심사평가원"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:legal_duties_consent",
        name_ko="설명의무·임의비급여·입원필요성·의료분쟁조정",
        sources=("law_statute_api", "law_prec_api", "scourt_major_rulings"),
        required_terms=(
            "설명의무",
            "수술동의서",
            "수술 동의서",
            "임의비급여",
            "입원 필요성",
            "입원치료",
            "의료사고 피해구제",
            "의료분쟁 조정",
            "의료분쟁조정",
            "조정절차 자동개시",
        ),
        context_terms=(
            "설명",
            "동의",
            "의료사고",
            "의료분쟁",
            "의료법",
            "판결",
            "손해배상",
            "시행",
            "개정",
            "비급여",
            "입원",
        ),
        exclude_terms=(
            "교통사고",
            "음주운전",
            "산업재해",
            "채용",
        ),
        instruments=(
            "의료법",
            "의료법 시행령",
            "의료사고 피해구제 및 의료분쟁 조정 등에 관한 법률",
            "의료사고 피해구제 및 의료분쟁 조정 등에 관한 법률 시행령",
        ),
        issuers=("보건복지부", "대법원"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:patient_safety_kops",
        name_ko="환자안전법 보고·전담인력·KOPS 주의경보",
        sources=(
            "law_statute_api",
            "kops_safety_alerts",
            "mfds_safety_api",
            "mfds_device_recall_api",
        ),
        required_terms=(
            "환자안전법",
            "환자안전사고",
            "환자안전위원회",
            "전담인력",
            "의무보고",
            "자율보고",
            "주의경보",
            "수술 부위",
            "다른 부위 수술",
            "안전 체크리스트",
            "타임아웃",
            "안내염",
            "인공수정체",
            "포도막염",
        ),
        context_terms=(
            "환자안전",
            "보고",
            "수술",
            "시술",
            "의약품",
            "의료기기",
            "투여",
            "표시",
            "확인",
            "시행",
            "개정",
            "안과",
            "안구",
        ),
        exclude_terms=(
            "교통사고",
            "음주운전",
            "산업재해",
            "채용",
        ),
        instruments=(
            "환자안전법",
            "환자안전법 시행령",
            "환자안전법 시행규칙",
            "의료기기법",
        ),
        issuers=("보건복지부", "의료기관평가인증원", "식품의약품안전처"),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:visual_disability",
        name_ko="시각장애 정도 판정·장애인보조기기",
        sources=("law_statute_api", "law_admrul_api", "moleg_prenotice"),
        required_terms=(
            "장애정도판정",
            "장애정도 판정",
            "장애인복지법",
            "시각장애",
            "장애인보조기기",
            "저시력보조안경",
            "의안",
        ),
        context_terms=(
            "장애",
            "시각",
            "시력",
            "시야",
            "판정",
            "기준",
            "고시",
            "개정",
            "시행",
            "보조기기",
        ),
        exclude_terms=(
            "발달장애",
            "지적장애",
            "채용",
        ),
        instruments=("장애인복지법", "장애정도판정기준"),
        issuers=("보건복지부",),
    ),
    CrossCuttingProfile(
        workflow_id="workflow:systemic_ocular_toxicity",
        name_ko="전신약제 안독성(NAION·망막독성·시신경병증)",
        sources=("mfds_safety_api", "fda_medwatch", "ema_medicines"),
        required_terms=(
            "NAION",
            "non-arteritic anterior ischemic optic neuropathy",
            "semaglutide",
            "세마글루타이드",
            "오젬픽",
            "위고비",
            "리벨서스",
            "허혈시신경병증",
            "비동맥염성 앞허혈시신경병증",
            "망막독성",
            "에탐부톨",
            "ethambutol",
            "히드록시클로로퀸",
            "hydroxychloroquine",
            "펜토산",
            "pentosan",
            "엘미론",
            "비가바트린",
            "vigabatrin",
            "retinal toxicity",
            "maculopathy",
        ),
        context_terms=(),
        exclude_terms=("채용",),
        instruments=("약사법",),
        issuers=("식품의약품안전처", "FDA", "EMA"),
    ),
)


def _serialize_registry() -> dict[str, Any]:
    return {
        "cross_cutting_profiles": [asdict(p) for p in CROSS_CUTTING_PROFILES],
        "statute_specs": [asdict(s) for s in STATUTE_SPECS],
        "admin_rule_specs": [asdict(r) for r in ADMIN_RULE_SPECS],
        "board_adapters": {
            k: {
                "source_id": v.source_id,
                "list_url": v.list_url,
                "page_param": v.page_param,
                "container_selector": v.container_selector,
                "row_selector": v.row_selector,
                "link_selector": v.link_selector,
                "id_regex": v.id_regex,
                "date_selector": v.date_selector,
                "attachment_selector": v.attachment_selector,
                "extra_params": dict(v.extra_params),
                "empty_row_skip_without_link": v.empty_row_skip_without_link,
                "has_date": v.has_date,
                "rollup_board": v.rollup_board,
                "id_attr": v.id_attr,
                "detail_url_template": v.detail_url_template,
            }
            for k, v in sorted(BOARD_ADAPTERS.items())
        },
    }


def compute_profile_registry_version() -> str:
    """Compute a deterministic short SHA-256 digest of all declarative profile definitions."""
    raw = json.dumps(_serialize_registry(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


PROFILE_REGISTRY_VERSION: str = compute_profile_registry_version()


def source_has_cross_cutting_profiles(source_id: str) -> bool:
    """Return True if at least one cross-cutting profile targets `source_id`."""
    return any(
        "*" in profile.sources or source_id in profile.sources
        for profile in CROSS_CUTTING_PROFILES
    )


def classify_cross_cutting(
    source_id: str | None,
    title: str,
    *,
    context_text: str = "",
    attachments: str = "",
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Match a document against cross-cutting workflow profiles for `source_id` (None = wildcard)."""
    combined = " ".join(part for part in (title, context_text, attachments) if part)
    low = combined.lower()
    if not low.strip():
        return (), ()

    workflows: list[str] = []
    matched_terms: list[str] = []
    for profile in CROSS_CUTTING_PROFILES:
        if source_id is not None and "*" not in profile.sources and source_id not in profile.sources:
            continue
        if any(ex.lower() in low for ex in profile.exclude_terms):
            continue
        req_hits = [term for term in profile.required_terms if term.lower() in low]
        if not req_hits:
            continue
        if profile.context_terms and not any(ctx.lower() in low for ctx in profile.context_terms):
            continue
        workflows.append(profile.workflow_id)
        for hit in req_hits:
            if hit not in matched_terms:
                matched_terms.append(hit)
    return tuple(workflows), tuple(matched_terms)


def classify_candidate(
    source_id: str,
    title: str,
    *,
    context_text: str = "",
    attachments: str = "",
    ophtho_keywords: tuple[str, ...] | None = None,
) -> MatchResult:
    """Evaluate a candidate against both ophtho-specific and cross-cutting channels."""
    combined = " ".join(part for part in (title, context_text, attachments) if part)
    keywords = OPHTHO_KO_KEYWORDS if ophtho_keywords is None else ophtho_keywords
    ophtho_hits = match_keywords(combined, keywords)
    wf_ids, cc_hits = classify_cross_cutting(
        source_id,
        title,
        context_text=context_text,
        attachments=attachments,
    )
    if ophtho_hits and wf_ids:
        channel: str | None = "both"
    elif ophtho_hits:
        channel = "ophtho_specific"
    elif wf_ids:
        channel = "cross_cutting"
    else:
        channel = None

    merged_keywords = tuple(dict.fromkeys((*ophtho_hits, *cc_hits)))
    return MatchResult(
        matched=channel is not None,
        channel=channel,
        matched_workflows=wf_ids,
        matched_keywords=merged_keywords,
    )
