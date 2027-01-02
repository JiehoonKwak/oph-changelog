"""Canonical records. Calendar ranges include both endpoints."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    computed_field,
    model_validator,
)

Text = Annotated[str, Field(min_length=1)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Specialty = Literal[
    "retina",
    "cataract_refractive",
    "glaucoma",
    "cornea_external",
    "pediatric_strabismus",
    "oculoplastics_orbit",
    "neuro_oph",
    "uveitis",
    "oncology_trauma",
]
Track = Literal[
    "clinical_evidence", "mfds_label", "hira_coverage", "real_world_practice"
]
Tier = Literal["상급종합", "종합병원", "병원", "의원", "요양·정신병원"]
Actor = Literal[
    "insurer",
    "provider",
    "patient",
    "relative",
    "agent",
    "intermediary",
    "government",
]
Change = Literal[
    "new", "substantive_change", "carry_forward", "editorial_wording", "rescinded"
]
DecisionImpact = Literal[
    "practice_or_billing_changing",
    "notable_update",
    "operational_clarification",
    "refresh_or_editorial",
    "no_change_verified",
]
LifecycleStage = Literal[
    "proposal_open",
    "approved_pending_effective",
    "effective_current",
    "superseded",
    "withdrawn",
]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False
    )


def _utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be UTC")
    return value


Timestamp = Annotated[AwareDatetime, AfterValidator(_utc)]


class Names(Record):
    ko: Text
    en: Text
    aliases_ko: list[Text] = []
    aliases_en: list[Text] = []


class MarketStatus(Record):
    is_marketed: bool | None
    verified_at: date
    source_id: Text


class Entity(Record):
    entity_id: Annotated[str, Field(pattern=r"^[a-z]+:[a-z0-9_]+$")]
    entity_type: Literal[
        "disease",
        "drug_ingredient",
        "drug_product",
        "procedure",
        "drg",
        "device",
        "trial",
        "guideline",
        "endpoint",
        "workflow",
    ]
    subspecialties: list[Specialty] = Field(min_length=1)
    names: Names
    external_ids: dict[Text, Text] = {}
    market_status_kr: MarketStatus | None = None
    parent_entity_id: Text | None = None

    @model_validator(mode="after")
    def prefix(self) -> Self:
        prefix = {
            "drug_ingredient": "drug",
            "drug_product": "drug",
            "procedure": "proc",
        }.get(self.entity_type, self.entity_type)
        if not self.entity_id.startswith(prefix + ":"):
            raise ValueError("entity type mismatch")
        return self


class Lifecycle(Record):
    proposed_at: date | None = None
    decided_at: date | None = None
    issued_at: date
    effective_from: date
    effective_from_precision: Literal["day", "month"] = "day"
    effective_to: date | None = None
    corrected_at: date | None = None

    @model_validator(mode="after")
    def order(self) -> Self:
        if self.effective_from_precision == "month" and self.effective_from.day != 1:
            raise ValueError("month precision requires day 1")
        dates = [
            x
            for x in (
                self.proposed_at,
                self.decided_at,
                self.issued_at,
                self.effective_from,
                self.effective_to,
            )
            if x
        ]
        if dates != sorted(dates) or (
            self.corrected_at and self.corrected_at < self.issued_at
        ):
            raise ValueError("inverted lifecycle dates")
        return self


class PolicyEvent(Record):
    event_id: Text
    event_type: Literal[
        "mohw_notice",
        "administrative_prenotice",
        "hira_guideline",
        "hira_case_review",
        "hira_off_label",
        "hira_drug_committee",
        "mohw_health_policy_committee",
        "hira_fee_material",
        "mohw_material_guidance",
        "mfds_approval",
        "mfds_safety",
        "neca_hta",
        "rare_disease_copay",
        "fss_indemnity_dispute",
        "kmedi_dispute",
        "kca_dispute",
        "law_revision",
        "court_ruling",
        "fda_ema_regulatory",
        "guideline_update",
        "pivotal_trial",
        "observational_study",
        "financial_regulatory_policy",
        "patient_safety_alert",
    ]
    notice_number: Annotated[str, Field(pattern=r"^\d{4}-\d+$")] | None = None
    proposal_notice_number: Text | None = None
    lifecycle_stage: LifecycleStage = "effective_current"
    decision_impact: DecisionImpact = "notable_update"
    before_vs_after_ko: Text | None = None
    lifecycle_dates: Lifecycle
    supersedes_event_id: Text | None = None


class Artifact(Record):
    artifact_id: Text
    event_id: Text
    source_id: Text
    artifact_role: Literal[
        "notice_text",
        "prenotice_draft",
        "amendment_table",
        "operational_fee_table",
        "drg_fee_lookup",
        "price_master",
        "material_list",
        "committee_minutes",
        "qa_doc",
        "transition_rule",
        "review_report",
        "safety_letter",
        "case_decision",
        "dispute_case",
        "guideline_summary",
        "paper_abstract",
        "trial_registry",
        "press_release",
        "statute_text",
        "regulatory_guidance",
    ]
    source_url: Annotated[str, Field(pattern=r"^https?://[^\s/]+/\S+$")]
    filename_raw: Text
    attachment_version: PositiveInt = 1
    sha256: Digest
    retrieved_at: Timestamp
    published_at: date
    license_class: Literal[
        "copyright_exempt_kr_law",
        "kogl_1",
        "kogl_4_link_only",
        "cc_by",
        "cc0",
        "proprietary_metadata_only",
    ]
    attribution: Text

    @computed_field
    @property
    def redistributable(self) -> bool:
        return self.license_class in {
            "copyright_exempt_kr_law",
            "kogl_1",
            "cc_by",
            "cc0",
        }


class Span(Record):
    locator: Text
    quote_or_value: Text | int | float
    artifact_sha256: Digest


AntiVegf = Literal[
    "aflibercept", "ranibizumab", "faricimab", "brolucizumab", "all_anti_vegf"
]


class Facts(Record):
    """Controlled facts, no free-form bodies from restricted artifacts."""

    scope: Literal[
        "brvo",
        "rvo",
        "namd_switch",
        "dme",
        "hyaluronate",
        "off_label",
        "product_listing",
        "biosimilar",
        "drg",
        "rvo_label",
        "device_use_snapshot",
        "device_model_snapshot",
        "denial",
        "clinical_evidence",
        "coverage",
        "label",
        "assessment",
        "prenotice",
        "fee_material",
        "safety",
        "rare_disease",
        "indemnity_dispute",
        "medical_dispute",
        "guideline",
        "workflow_rule",
    ]
    regulatory_finding: (
        Literal[
            "outside_indication",
            "indication_removed",
            "permit_withdrawn",
            "temporary_correction_only",
            "noncovered_listing",
            "noncovered_with_exceptions",
            "delisted",
            "coverage_suspended",
            "selective_benefit",
            "selective_for_excess",
            "focused_review",
        ]
        | None
    ) = None
    pmid: Annotated[str, Field(pattern=r"^[0-9]+$")] | None = None
    nct_id: Annotated[str, Field(pattern=r"^NCT[0-9]{8}$")] | None = None
    endpoint: Annotated[Text, Field(max_length=64)] | None = None
    population_n: PositiveInt | None = None
    drg_base_points: (
        dict[Annotated[str, Field(pattern=r"^C05\d{3}$")], dict[Tier, PositiveFloat]]
        | None
    ) = None
    dur_combination_number: PositiveInt | None = None
    drg_compensation_factor: Annotated[float, Field(gt=0, le=1)] | None = None
    per_surgery_max: PositiveInt | None = None
    iol_exclusion_krw: PositiveInt | None = None
    copay_rate_pct: Annotated[int, Field(ge=0, le=100)] | None = None
    per_eye_max: PositiveInt | None = None
    includes_ranibizumab: bool | None = None
    fellow_bcva_max: float | None = None
    fellow_bcva_min: float | None = None
    affected_bcva_max: float | None = None
    persistence_months: tuple[int, int] | None = None
    cmt_min_um: PositiveInt | None = None
    crt_min_um: PositiveInt | None = None
    hba1c_max_pct: float | None = None
    counted_agents: list[AntiVegf] = []
    switch_agents: list[AntiVegf] | None = None
    diagnosis_window_months: PositiveInt | None = None
    excludes_severe_macular_damage: bool | None = None
    hba1c_pct: float | None = None
    per_patient_max: PositiveInt | None = None
    inadequate_or_unusable_therapies_min: PositiveInt | None = None
    full_drug_cost_outside_criteria: bool | None = None
    tubes_per_day: PositiveInt | None = None
    initial_doses: PositiveInt | None = None
    switch_limit_nonresponders: PositiveInt | None = None
    outcome: Literal["approved", "partially_approved", "denied"] | None = None
    review_stage: Literal["prior_authorization", "appeal"] | None = None
    case_count: PositiveInt | None = None
    met_criterion_count: Annotated[int, Field(ge=0)] | None = None
    rationale: Literal[
        "severe_macular_atrophy",
        "glycemic_control",
        "field_test_exception_not_substantiated",
        "retinal_area_not_confirmed",
    ] | None = None
    crt_um: PositiveInt | None = None
    treatment_date: date | None = None
    review_date: date | None = None
    claim_code: Annotated[str, Field(pattern=r"^\d{9}$")] | None = None
    listed_ceiling_krw: PositiveInt | None = None
    interval_weeks: PositiveInt | None = None
    eligible_procedure_classes: list[
        Annotated[str, Field(pattern=r"^[가-힣]+[0-9]+(?:-[0-9]+)?$")]
    ] | None = None
    edi_act_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]{4}$")] | None = None
    # A fee code includes the calculation suffix. A five-character act code does not.
    edi_fee_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9]{7,8}$")] | None = None
    specialist_reading_pct: Annotated[int, Field(gt=0, le=100)] | None = None
    requires_specialist_report: bool | None = None
    relative_points: Annotated[float, Field(gt=0)] | None = None
    pediatric_add_on_table: Literal[12, 14] | None = None
    inpatient_age_add_on_pp: PositiveInt | None = None
    emergency_night_holiday_add_on_pct: PositiveInt | None = None
    primary_surgery_pct: Annotated[int, Field(gt=0, le=100)] | None = None
    additional_surgery_pct: Annotated[int, Field(gt=0, le=100)] | None = None
    additional_surgery_general_hospital_pct: Annotated[int, Field(gt=0, le=100)] | None = None
    weekly_max: PositiveInt | None = None
    annual_max: PositiveInt | None = None
    bilateral_claim_limit: PositiveInt | None = None
    minimum_duration_minutes: PositiveInt | None = None
    minimum_field_degrees: Annotated[int, Field(gt=0, le=360)] | None = None
    initial_diagnostic_max: PositiveInt | None = None
    limited_followup_max: PositiveInt | None = None
    same_episode_days: PositiveInt | None = None
    excludes_latent_tb_from_priority: bool | None = None
    standard_fee_max: PositiveInt | None = None
    repeat_copay_pct: Annotated[int, Field(ge=0, le=100)] | None = None
    actor: Actor | None = None
    authority_type: (
        Literal[
            "statute",
            "enforcement_decree",
            "enforcement_rule",
            "administrative_rule",
            "self_regulatory_standard",
            "operational_guidance",
            "court_ruling",
            "dispute_precedent",
        ]
        | None
    ) = None
    applicable_tiers: list[Tier] | None = None
    applicable_settings: list[Text] | None = None
    applies_to_ophthalmology: bool | None = None
    pilot_until: date | None = None
    deadline_days: PositiveInt | None = None
    penalty_kind: Literal["administrative_fine", "criminal_fine"] | None = None
    penalty_max_krw: PositiveInt | None = None

    @model_validator(mode="after")
    def penalty_pair(self) -> Self:
        if self.penalty_max_krw is not None and self.penalty_kind is None:
            raise ValueError("penalty_max_krw requires penalty_kind")
        return self


class EvidenceItem(Record):
    evidence_id: Text
    artifact_id: Text
    artifact_sha256: Digest
    layer: Literal[
        "clinical_evidence",
        "mfds_label",
        "hira_coverage",
        "hira_precedent",
        "fee_schedule",
        "safety",
        "legal",
        "indemnity_dispute",
        "medical_dispute",
        "regulatory_policy",
    ]
    entity_ids: list[Text] = Field(min_length=1)
    clause_path: Text
    change_kind: Change
    prior_evidence_id: Text | None = None
    claim_spans: list[Span] = Field(min_length=1)
    structured_payload: Facts

    @model_validator(mode="after")
    def provenance(self) -> Self:
        if any(s.artifact_sha256 != self.artifact_sha256 for s in self.claim_spans):
            raise ValueError("span digest mismatch")
        facts = self.structured_payload
        if self.layer == "hira_precedent" and facts.outcome not in ("approved", "denied"):
            raise ValueError("missing precedent outcome")
        if facts.review_stage and (self.layer != "hira_precedent" or not facts.case_count):
            raise ValueError("missing review outcome or case count")
        if facts.met_criterion_count is not None and (
            facts.scope != "assessment"
            or facts.outcome
            or not facts.case_count
            or facts.met_criterion_count > facts.case_count
        ):
            raise ValueError("invalid post-treatment assessment count")
        return self


class Assertion(Record):
    assertion_id: Text
    subject_entity_id: Text
    indication_entity_id: Text | None = None
    track: Track
    qualifiers: dict[Text, Text] = {}
    valid_from: date
    valid_from_precision: Literal["day", "month"] = "day"
    valid_to: date | None = None
    observed_at: date
    end_observed_at: date | None = None
    status: Literal["verified", "unverified_gap", "disputed", "institution_specific"]
    summary_ko: Text
    pitfall_warnings: list[Text] = []
    supporting_evidence_ids: list[Text] = []
    linked_precedent_ids: list[Text] = []
    checked_artifact_ids: list[Text] = []

    @model_validator(mode="after")
    def support(self) -> Self:
        if self.subject_entity_id.startswith("workflow:"):
            if not self.qualifiers.get("rule_key"):
                raise ValueError("workflow assertion requires qualifiers.rule_key")
        elif self.indication_entity_id is None:
            raise ValueError("non-workflow assertion requires indication_entity_id")
        if self.valid_from_precision == "month" and self.valid_from.day != 1:
            raise ValueError("month precision requires day 1")
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("inverted assertion dates")
        if self.end_observed_at and (
            not self.valid_to or self.end_observed_at < self.observed_at
        ):
            raise ValueError("invalid assertion end observation")
        if self.status == "unverified_gap":
            if not self.checked_artifact_ids:
                raise ValueError("unverified gap needs checked artifacts")
        elif not self.supporting_evidence_ids:
            raise ValueError("missing supporting evidence")
        return self

    def gap_flags(
        self, evidence: dict[str, EvidenceItem], peers: list[Self]
    ) -> list[str]:
        flags = []
        rules = [evidence[i].structured_payload for i in self.supporting_evidence_ids]
        if self.track == "hira_coverage":
            for key in self.linked_precedent_ids:
                case = evidence[key].structured_payload
                if case.outcome == "denied" and any(
                    rule.crt_min_um and case.crt_um and case.crt_um >= rule.crt_min_um
                    for rule in rules
                ):
                    flags.append("precedent_denial_despite_cutoff")
                    break
            for other in peers:
                if other.status != "verified" or (
                    other.subject_entity_id,
                    other.indication_entity_id,
                    other.qualifiers,
                ) != (
                    self.subject_entity_id,
                    self.indication_entity_id,
                    self.qualifiers,
                ):
                    continue
                if max(self.valid_from, other.valid_from) > min(
                    self.valid_to or date.max, other.valid_to or date.max
                ):
                    continue
                if (
                    other.track == "mfds_label"
                    and self.status == "unverified_gap"
                    and not any(
                        evidence[key].structured_payload.regulatory_finding
                        in {
                            "outside_indication",
                            "indication_removed",
                            "permit_withdrawn",
                            "temporary_correction_only",
                        }
                        for key in other.supporting_evidence_ids
                    )
                ):
                    flags.append("label_without_reimbursement")
                if other.track == "clinical_evidence":
                    for key in other.supporting_evidence_ids:
                        interval = evidence[key].structured_payload.interval_weeks
                        if interval and any(
                            r.interval_weeks and interval > r.interval_weeks
                            for r in rules
                        ):
                            flags.append("evidence_exceeds_coverage_interval")
        return sorted(set(flags))


class FeeRecord(Record):
    code: Text
    code_system: Literal["drg", "edi_act", "edi_drug"]
    facility_tier: Tier
    effective_from: date
    effective_to: date | None = None
    observed_at: date
    copay_rate_pct: Annotated[int, Field(ge=0, le=100)]
    time_modifier: Literal["기본", "야간공휴"]
    stay_days: PositiveInt
    total_krw: PositiveInt
    insurer_krw: Annotated[int, Field(ge=0)]
    patient_krw: Annotated[int, Field(ge=0)]
    base_points: Annotated[Decimal, Field(gt=0)] | None = None
    conversion_factor_krw: Annotated[Decimal, Field(gt=0)] | None = None
    points_locator: Text | None = None
    scheduled_to: date | None = None
    end_observed_at: date | None = None
    artifact_id: Text
    sheet_cell_locator: Text

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        if self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("inverted fee dates")
        if (self.scheduled_to or self.end_observed_at) and not (
            self.effective_to
            and self.scheduled_to
            and self.end_observed_at
            and self.effective_to < self.scheduled_to
            and self.observed_at <= self.end_observed_at
        ):
            raise ValueError("invalid fee end revision")
        if self.total_krw != self.insurer_krw + self.patient_krw:
            raise ValueError("payer split mismatch")
        fields = (self.base_points, self.conversion_factor_krw, self.points_locator)
        if fields.count(None) not in (0, len(fields)):
            raise ValueError("incomplete formula provenance")
        return self


class SourceFreshness(Record):
    source_id: Text
    last_success_at: Timestamp
    last_attempt_at: Timestamp
    status: Literal["ok", "upstream-failure"]

    @model_validator(mode="after")
    def chronological(self) -> Self:
        if (
            self.last_success_at > self.last_attempt_at
            or (self.status == "ok" and self.last_attempt_at != self.last_success_at)
            or (
                self.status == "upstream-failure"
                and self.last_attempt_at <= self.last_success_at
            )
        ):
            raise ValueError("inconsistent freshness")
        return self

    def after_attempt(self, at: datetime, *, status_code: int) -> Self:
        if at < self.last_attempt_at:
            raise ValueError("attempt time went backwards")
        ok = 200 <= status_code < 300 or status_code == 304
        return type(self)(
            source_id=self.source_id,
            last_success_at=at if ok else self.last_success_at,
            last_attempt_at=at,
            status="ok" if ok else "upstream-failure",
        )


class FormulaNotes(Record):
    formula: Text
    scope: Text
    exclusions: Text
