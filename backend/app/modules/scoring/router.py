from uuid import UUID
from fastapi import APIRouter, Depends
from app.core.config import get_settings
from app.core.security import current_user, owner, partner
from app.modules.users.models import User
from app.shared.contracts import ScoreResult, ScoreFactor
from app.integrations import module_gateway as gateway
from .schemas import (
    AffordabilityInput,
    AffordabilityResult,
    AuditView,
    ClientCalendar,
    ClientPlan,
    ScoreHistoryItem,
    ClientView,
    PredictionInput,
    NarrativeExplanation,
    ScoreUnderstanding,
    SeasonalPlanInput,
    SimulationInput,
)
from .views import redact

router = APIRouter(prefix="/api/scoring", tags=["scoring"])


def _mock() -> bool:
    return get_settings().use_mock_scoring


@router.post("/predict", response_model=ScoreResult)
def predict(data: PredictionInput, user: User = Depends(current_user)):
    owner(data.user_id, user)
    if _mock():
        return redact(gateway.get_score_result(user.id))
    from . import service

    return redact(service.predict_and_store(user.id))


@router.post("/simulate", response_model=ScoreResult)
def simulate(data: SimulationInput, user: User = Depends(current_user)):
    owner(data.user_id, user)
    if _mock():
        return redact(gateway.get_score_result(user.id))
    from . import service

    return redact(service.simulate(user.id, data.requested_funding_millimes))


@router.post("/affordability", response_model=AffordabilityResult)
def affordability(data: AffordabilityInput, user: User = Depends(current_user)):
    """Repayment-capacity simulation from FinancialSummary (works in mock and real mode)."""
    owner(data.user_id, user)
    from . import affordability as engine

    return engine.assess(
        user.id,
        gateway.get_financial_summary(user.id),
        data.requested_funding_millimes,
        data.term_months,
        data.annual_rate,
    )


def _read(user_id: UUID) -> ScoreResult:
    if _mock():
        return gateway.get_score_result(user_id)
    from . import service

    return service.get_or_create(user_id)


@router.get("/audit", response_model=AuditView)
def audit(user: User = Depends(partner)):
    """Method, parameters and provenance for the lender's risk team / auditor (PARTNER, ADMIN).

    Contains no personal data. In production, restrict to a dedicated auditor role.
    """
    from . import views

    return views.audit_view()


@router.post("/seasonal-plan", response_model=ClientPlan)
def seasonal_plan(data: SeasonalPlanInput, user: User = Depends(current_user)):
    """Seasonal repayment plan proposal for the client (schedule only, never an offer)."""
    owner(data.user_id, user)
    from . import views

    return views.client_plan(user.id, data)


@router.get("/{user_id}", response_model=ScoreResult)
def get_score(user_id: UUID, user: User = Depends(current_user)):
    """Client-facing score: redacted (no points, tranches, alerts or orientation)."""
    owner(user_id, user)
    return redact(_read(user_id))


@router.get("/{user_id}/explanation", response_model=list[ScoreFactor])
def explanation(user_id: UUID, user: User = Depends(current_user)):
    owner(user_id, user)
    return redact(_read(user_id)).factors


@router.post("/{user_id}/explanation", response_model=NarrativeExplanation)
def narrative_explanation(user_id: UUID, user: User = Depends(current_user)):
    """Explicit, user-triggered AI wording of the LOCAL results ("Comprendre mon score").

    Never recalculates nor persists a score. Guardrails reject invented numbers, default
    probabilities and credit promises (502, no substitute). Provider errors propagate:
    501 not configured, 429 budget exhausted, 503 provider unavailable/timeout.
    """
    from . import understanding

    owner(user_id, user)
    return understanding.narrate(understanding.build_understanding(user_id))


@router.get("/{user_id}/understanding", response_model=ScoreUnderstanding)
def score_understanding(user_id: UUID, user: User = Depends(current_user)):
    """Deterministic, client-safe explanation: factors, missing data, reliability, capacity,
    actions. No AI call, no write."""
    from . import understanding

    owner(user_id, user)
    return understanding.build_understanding(user_id)


@router.get("/{user_id}/calendar", response_model=ClientCalendar)
def financial_calendar(user_id: UUID, user: User = Depends(current_user)):
    """Client-safe seasonal calendar: income pattern, periods, hypotheses and provenance."""
    from . import seasonal_view

    owner(user_id, user)
    return seasonal_view.client_calendar(user_id)


@router.get("/{user_id}/history", response_model=list[ScoreHistoryItem])
def score_history(user_id: UUID, user: User = Depends(current_user)):
    """Stored versions of the score (newest first): when and why it moved, for the client."""
    owner(user_id, user)
    from . import ai_engine, service

    return [
        ScoreHistoryItem(
            **{k: v for k, v in item.items() if k != "calculated_at"},
            calculated_at=item["calculated_at"].isoformat(),
            band_code=(ai_engine.score_band(item["financial_score"]) or (None,))[0],
        )
        for item in service.score_history(user_id)
        # Seeded / mock-engine rows are demo artefacts, not assessments of the client.
        if not item["model_version"].startswith("mock")
    ]


@router.get("/{user_id}/client-view", response_model=ClientView)
def client_view(user_id: UUID, user: User = Depends(current_user)):
    """Score, band, reasons in words, profile, ladder, notices, products and rights."""
    owner(user_id, user)
    if _mock():
        from fastapi import HTTPException

        raise HTTPException(501, "Client view requires the real scoring engine (USE_MOCK_SCORING=false)")
    from . import views

    return views.client_view(user_id)
