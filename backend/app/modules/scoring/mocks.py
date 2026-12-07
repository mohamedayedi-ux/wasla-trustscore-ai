from uuid import uuid5, NAMESPACE_URL
from app.shared.contracts import ScoreResult, ScoreFactor
from app.shared.constants import BAYA_ID, SCORE_ID
from app.core.database import utcnow


def get_score_result(user_id):
    baya = user_id == BAYA_ID
    return ScoreResult(
        user_id=user_id,
        score_id=SCORE_ID if baya else uuid5(NAMESPACE_URL, str(user_id)),
        financial_score=72 if baya else None,
        data_confidence=0.78 if baya else 0,
        available_monthly_cashflow_millimes=850000 if baya else None,
        estimated_default_probability=None,
        model_version="mock-v1-unvalidated",
        factors=[
            ScoreFactor(
                name="Régularité des revenus",
                impact="positive",
                contribution=None,
                explanation="Illustration fictive, sans modèle validé.",
            )
        ]
        if baya
        else [],
        status="SIMULATED" if baya else "INSUFFICIENT_DATA",
        calculated_at=utcnow(),
        is_simulation=True,
        is_mock=True,
    )


def get_repayment_history(user_id):
    """Simulated repayment history until OrderFund / the lender exposes a real contract.

    Baya: one past micro-loan of 300 DT, 6 monthly installments, all paid on time (is_mock).
    """
    from datetime import date
    from .behaviour import Installment, LoanHistory

    if user_id != BAYA_ID:
        return []
    installments = [
        Installment(due=date(2026, m, 5), paid=date(2026, m, 3), amount=53_000) for m in range(4, 10)
    ]
    return [LoanHistory("DEMO-2026-001", 300_000, date(2026, 3, 10), installments)]


def get_seasonal_view(user_id, request=None):
    """No fictitious seasonal capacity: the view needs the real Scoring engine."""
    from app.core.exceptions import ModuleNotReady

    raise ModuleNotReady("vue saisonnière disponible uniquement avec le moteur TrustScore réel "
                         "(USE_MOCK_SCORING=false)")
