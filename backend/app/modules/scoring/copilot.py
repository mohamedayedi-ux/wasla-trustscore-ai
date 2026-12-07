"""V2 — Read-only scoring services for the global Copilot (member 3 / Technical Lead).

Every function takes the authenticated ``viewer`` (the User of the request) and the target
``user_id``; only the owner may read their own scoring (same rule as the HTTP routes). The
partner's reviewer reads a client's file through OrderFund (``views.agent_view`` /
``seasonal_view.seasonal_financing_view``), never through these functions.

Nothing here writes to the database, calls an AI provider or changes a score. Results are
client-safe (redacted: no points, no internal alerts, no orientation).

Signatures (also in ml/scoring/HANDOFF_V2.md §5):

    latest_authorized_score(viewer, user_id) -> ScoreResult
    explanatory_factors(viewer, user_id) -> list[ScoreFactor]
    missing_data(viewer, user_id) -> list[MissingData]
    recommendations(viewer, user_id) -> list[ImprovementAction]
    financial_calendar(viewer, user_id, today=None) -> ClientCalendar
    indicative_capacity(viewer, user_id) -> IndicativeCapacity
    copilot_context(viewer, user_id) -> ScoreUnderstanding
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from pydantic import BaseModel

from app.integrations import module_gateway as gateway
from app.shared.contracts import ScoreFactor, ScoreResult

from .schemas import ClientCalendar, ImprovementAction, MissingData, ScoreUnderstanding


class ScoringAccessDenied(PermissionError):
    """The viewer is not the owner of the requested scoring data."""


class IndicativeCapacity(BaseModel):
    user_id: UUID
    available_monthly_cashflow_millimes: int | None
    explanation: str
    is_simulation: bool = True
    is_mock: bool


def _authorize(viewer, user_id: UUID) -> None:
    if viewer is None or getattr(viewer, "id", None) != user_id:
        raise ScoringAccessDenied("Scoring data belongs to another user")


def latest_authorized_score(viewer, user_id: UUID) -> ScoreResult:
    """Current client-safe ScoreResult (stored version when unchanged). Never persists."""
    from .views import redact

    _authorize(viewer, user_id)
    return redact(gateway.get_score_result(user_id))


def copilot_context(viewer, user_id: UUID) -> ScoreUnderstanding:
    from .understanding import build_understanding

    _authorize(viewer, user_id)
    return build_understanding(user_id)


def explanatory_factors(viewer, user_id: UUID) -> list[ScoreFactor]:
    return latest_authorized_score(viewer, user_id).factors


def missing_data(viewer, user_id: UUID) -> list[MissingData]:
    return copilot_context(viewer, user_id).missing_data


def recommendations(viewer, user_id: UUID) -> list[ImprovementAction]:
    return copilot_context(viewer, user_id).actions


def financial_calendar(viewer, user_id: UUID, today: date | None = None) -> ClientCalendar:
    from .seasonal_view import client_calendar

    _authorize(viewer, user_id)
    return client_calendar(user_id, today=today)


def indicative_capacity(viewer, user_id: UUID) -> IndicativeCapacity:
    u = copilot_context(viewer, user_id)
    return IndicativeCapacity(
        user_id=user_id,
        available_monthly_cashflow_millimes=u.available_monthly_cashflow_millimes,
        explanation=u.capacity_explanation,
        is_mock=u.is_mock,
    )
