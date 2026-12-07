"""Contrats de données partagés de la plateforme Wasla, en version minimale.

Dans la plateforme, ces contrats appartiennent au socle commun de l'équipe
FINBRIDGE AI. Ce dépôt n'en reprend que les classes utilisées par le module
TrustScore, pour que le moteur, ses tests purs et la validation ML tournent seuls.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Ratio = Annotated[float, Field(ge=0, le=1)]
Score = Annotated[float, Field(ge=0, le=100)]
Money = Annotated[int, Field(ge=0, strict=True)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class FinancialSummary(Contract):
    """Résumé financier mensuel transmis par le wallet (montants en millimes)."""

    user_id: UUID
    period_months: int = Field(ge=1)
    monthly_income_millimes: Money | None
    monthly_business_expenses_millimes: Money | None
    monthly_personal_expenses_millimes: Money | None
    existing_monthly_debt_millimes: Money | None
    savings_millimes: Money | None
    income_stability: Ratio | None
    payment_regularity: Ratio | None
    verified_transactions_ratio: Ratio | None
    transaction_count: int = Field(ge=0)
    calculated_at: datetime
    is_mock: bool


class TrustSummary(Contract):
    """Résumé des preuves confirmées transmis par TrustCircle."""

    user_id: UUID
    verified_evidence_count: int = Field(ge=0)
    pending_evidence_count: int = Field(ge=0)
    evidence_confidence: Ratio | None
    anomaly_flags: list[str]
    calculated_at: datetime
    is_mock: bool


class ScoreFactor(Contract):
    name: str
    impact: Literal["positive", "negative", "neutral"]
    contribution: float | None
    explanation: str


class ScoreResult(Contract):
    user_id: UUID
    score_id: UUID
    financial_score: Score | None
    data_confidence: Ratio
    available_monthly_cashflow_millimes: int | None
    estimated_default_probability: Ratio | None
    model_version: str
    factors: list[ScoreFactor]
    status: str
    calculated_at: datetime
    is_simulation: bool
    is_mock: bool
