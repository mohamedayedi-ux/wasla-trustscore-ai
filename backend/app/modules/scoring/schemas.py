from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from app.shared.contracts import ScoreResult, ScoreFactor


class NarrativeExplanation(BaseModel):
    """AI wording of LOCAL results. Additive fields have defaults (backward compatible)."""

    explanation: str
    model: str
    is_mock: bool
    is_simulation: bool = True
    score_id: UUID | None = None
    model_version: str | None = None
    calculated_at: str | None = None
    cached: bool = False
    guardrails: list[str] = []

__all__ = [
    "PredictionInput",
    "SimulationInput",
    "AffordabilityInput",
    "AffordabilityResult",
    "ScoreResult",
    "ScoreFactor",
    "SeasonalPlanInput",
    "ClientPlan",
    "ClientView",
    "AgentView",
    "AuditView",
]


class PredictionInput(BaseModel):
    user_id: UUID


class SimulationInput(PredictionInput):
    requested_funding_millimes: int = Field(gt=0, strict=True)


class AffordabilityInput(PredictionInput):
    """Repayment-capacity simulation. Rates are hypotheses, never an offer."""

    requested_funding_millimes: int = Field(gt=0, le=10**9, strict=True)
    term_months: int = Field(default=12, ge=1, le=60)
    # Default: average effective rate of Tunisian microfinance (TEG 25,7 %, ACM 2025).
    annual_rate: float = Field(default=0.257, ge=0, le=1)


AffordabilityLevel = Literal["COMFORTABLE", "TIGHT", "UNAFFORDABLE", "UNKNOWN"]


class AffordabilityResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    requested_funding_millimes: int
    term_months: int
    annual_rate: float
    monthly_installment_millimes: int
    total_interest_millimes: int
    available_monthly_cashflow_millimes: int | None
    installment_to_cashflow_ratio: float | None
    debt_service_ratio_after: float | None
    stressed_cashflow_millimes: int | None
    passes_stress_test: bool | None
    max_affordable_amount_millimes: int | None
    recommended_term_months: int | None
    level: AffordabilityLevel
    explanations: list[str]
    model_version: str
    is_simulation: bool
    is_mock: bool


class SeasonalPlanInput(PredictionInput):
    """Seasonal repayment plan request (CONCEPTION.md §7.3). Never an offer."""

    requested_funding_millimes: int = Field(gt=0, le=10**9, strict=True)
    term_months: int = Field(default=12, ge=3, le=36)
    annual_rate: float = Field(default=0.257, ge=0, le=1)
    plans_sheep_purchase: bool = False
    pupils: int = Field(default=0, ge=0, le=10)


class PlanMonth(BaseModel):
    label: str
    installment_millimes: int


class ProductView(BaseModel):
    code: str
    label: str
    eligible: bool
    cap_millimes: int | None
    repayment: str


class ClientPlan(BaseModel):
    """Client-safe plan: proposed schedule only, no internal capacity figures (§12.1)."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    profile_label: str
    level: Literal["COMFORTABLE", "TIGHT", "UNAFFORDABLE", "NOT_ELIGIBLE", "UNKNOWN"]
    requested_funding_millimes: int
    term_months: int
    annual_rate: float
    annuity_millimes: int | None
    total_due_millimes: int | None
    schedule: list[PlanMonth]
    favorable_start_months: list[str]
    ladder_cap_millimes: int
    within_ladder: bool
    explanations: list[str]
    is_simulation: bool
    is_mock: bool


class EventNotice(BaseModel):
    event: str
    action: str
    start: str
    end: str
    message: str
    date_status: str


class ClientView(BaseModel):
    """What the client sees (§12.1): score, band, reliability, reasons in words, rights."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    financial_score: float | None
    band_code: str | None
    band_label: str
    data_confidence: float
    confidence_level: str
    strengths: list[str]
    improvements: list[str]
    profile_label: str
    favorable_start_months: list[str]
    ladder_cap_millimes: int
    next_ladder_cap_millimes: int | None
    ladder_explanation: list[str]
    notices: list[EventNotice]
    products: list[ProductView]
    rights: list[dict[str, str]]
    model_version: str
    calculated_at: str
    is_simulation: bool
    is_mock: bool


class ScoreHistoryItem(BaseModel):
    """One stored version of a client's score (no factors: client-safe and audit-friendly)."""

    score_id: UUID
    calculated_at: str
    financial_score: float | None
    band_code: str | None
    data_confidence: float
    model_version: str
    config_version: str | None
    status: str
    is_mock: bool


class AgentProfile(BaseModel):
    type: str
    label: str
    calendar: str
    mismatch: list[str]


class AgentMonth(BaseModel):
    label: str
    year: int
    month: int
    income: int
    business: int
    household: int
    debt: int
    one_off: int
    cash: int
    capacity: int
    income_coefficient: float
    installment: int
    reserve: int
    uncovered: int


class AgentStress(BaseModel):
    name: str
    passed: bool
    detail: str


class AgentCapacity(BaseModel):
    level: str
    annuity: int
    total_due: int
    min_dscr: float | None
    max_amount: int
    debt_ratio_after: float | None
    months: list[AgentMonth]
    stress: list[AgentStress]
    explanations: list[str]


class AgentTrigger(BaseModel):
    event: str
    event_label: str
    action: str
    start: str
    end: str
    event_start: str
    message: str
    status: str


class AgentView(BaseModel):
    """Full reviewer view for the partner's agent (§12.1). Read by OrderFund via module_gateway;
    never exposed on a public route (the partner sees submitted dossiers only)."""

    model_config = ConfigDict(extra="forbid")
    score: ScoreResult
    request_alerts: list[ScoreFactor]
    profile: AgentProfile
    behaviour: dict
    triggers: list[AgentTrigger]
    capacity: AgentCapacity | None
    favorable_start_months: list[int]
    is_mock: bool


class AuditCalendar(BaseModel):
    key: str
    label: str
    income: list[float]
    business: list[float]
    seasonal_schedule: bool
    sums_ok: bool
    provenance: str


class AuditHijri(BaseModel):
    year: int
    event: str
    start: str
    end: str
    status: str


class AuditAlert(BaseModel):
    code: str
    title: str
    condition: str
    escalates_orientation: bool


class AuditView(BaseModel):
    """Regulator / auditor view: method, parameters and provenance. No personal data."""

    model_config = ConfigDict(extra="forbid")
    engine_version: str
    affordability_version: str
    config_version: str
    weights: dict[str, float]
    grid: dict[str, list[dict]]
    bands: list[dict]
    confidence_levels: list[dict]
    orientation_matrix: dict[str, str]
    alerts: list[AuditAlert]
    params: dict
    calendars: list[AuditCalendar]
    hijri: list[AuditHijri]
    evaluation: dict
    principles: list[str]
    documents: list[str]


# --- V2: seasonal financing view (Funding), client calendar, understanding ------------------

HypothesisSource = Literal["OBSERVED", "DECLARED", "SECTOR_HYPOTHESIS", "CONFIG_HYPOTHESIS", "PARAMETER", "UNKNOWN"]
DataStatus = Literal["SUFFICIENT", "PARTIAL", "INSUFFICIENT"]
PeriodKind = Literal["FAVORABLE", "DIFFICULT", "NORMAL"]


class Hypothesis(BaseModel):
    """One assumption behind a projection, with where it comes from (observed ≠ sector hypothesis)."""

    code: str
    text: str
    source: HypothesisSource


class IncomePatternView(BaseModel):
    code: Literal["REGULAR", "SEASONAL", "AGRICULTURAL", "IRREGULAR", "INSUFFICIENT_DATA"]
    label: str
    basis: Literal["OBSERVED_SERIES", "OBSERVED_SUMMARY", "SECTOR_HYPOTHESIS", "NONE"]
    low_months: list[int]
    strong_months: list[int]
    low_months_basis: Literal["OBSERVED_SERIES", "OBSERVED_SUMMARY", "SECTOR_HYPOTHESIS", "NONE"]
    reasons: list[str]


class SeriesInfo(BaseModel):
    available: bool
    complete_months: int
    used_months: int
    excluded_in_progress: int
    gaps: int
    zero_months: int
    is_mock: bool
    notes: list[str]


class CalendarMonth(BaseModel):
    """Projected month (client-safe part). Expected income = observed average × coefficient."""

    year: int
    month: int
    label: str
    period: PeriodKind
    income_coefficient: float
    expected_income_millimes: int | None
    observed_income_millimes: int | None
    observed_month: str | None
    one_off_millimes: int


class FundingCalendarMonth(CalendarMonth):
    """Agent/Funding detail: net cash, capacity (DSCR) and the indicative installment."""

    cash_millimes: int | None
    capacity_millimes: int | None
    installment_millimes: int | None
    uncovered_millimes: int | None


class FundingSchedule(BaseModel):
    requested_funding_millimes: int
    term_months: int
    annual_rate: float
    schedule_type: Literal["SEASONAL", "FIXED"]
    level: Literal["COMFORTABLE", "TIGHT", "UNAFFORDABLE", "NOT_ELIGIBLE"]
    annuity_millimes: int
    total_due_millimes: int
    min_dscr: float | None
    max_amount_millimes: int
    debt_ratio_after: float | None
    within_ladder: bool
    ladder_cap_millimes: int
    stress: list[AgentStress]
    explanations: list[str]


class SeasonalFinancingView(BaseModel):
    """Read-only seasonal view for OrderFund (member 4). Indicative, never a decision."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    generated_at: str
    engine_version: str
    config_version: str
    profile_label: str
    calendar_key: str
    data_status: DataStatus
    income_pattern: IncomePatternView
    series: SeriesInfo
    months: list[FundingCalendarMonth]
    favorable_start_months: list[int]
    difficult_months: list[int]
    schedule: FundingSchedule | None
    hypotheses: list[Hypothesis]
    warnings: list[str]
    is_simulation: bool = True
    is_mock: bool


class ClientCalendar(BaseModel):
    """Client-safe calendar: income shape, periods, hypotheses. No capacity or DSCR figures."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    generated_at: str
    profile_label: str
    data_status: DataStatus
    income_pattern: IncomePatternView
    series: SeriesInfo
    average_monthly_income_millimes: int | None
    months: list[CalendarMonth]
    favorable_start_months: list[str]
    difficult_months: list[str]
    hypotheses: list[Hypothesis]
    warnings: list[str]
    is_simulation: bool = True
    is_mock: bool


class MissingData(BaseModel):
    code: str
    label: str
    effect: str
    target: str | None


class ImprovementAction(BaseModel):
    """A concrete action derived from an observed gap in the file (never generic advice)."""

    code: str
    label: str
    reason: str
    target: str | None
    effect: Literal["SCORE", "RELIABILITY", "BOTH"]


class ExplainedFactor(BaseModel):
    name: str
    explanation: str


class DataSource(BaseModel):
    name: str
    available: bool
    is_mock: bool


class ScoreUnderstanding(BaseModel):
    """Deterministic, client-safe explanation computed locally (no AI, no points)."""

    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    score_id: UUID
    financial_score: float | None
    band_code: str | None
    band_label: str
    status: str
    data_confidence: float
    confidence_level: str
    reliability_explanation: str
    favorable: list[ExplainedFactor]
    unfavorable: list[ExplainedFactor]
    missing_data: list[MissingData]
    available_monthly_cashflow_millimes: int | None
    capacity_explanation: str
    actions: list[ImprovementAction]
    sources: list[DataSource]
    model_version: str
    calculated_at: str
    estimated_default_probability: None = None
    is_simulation: bool = True
    is_mock: bool
