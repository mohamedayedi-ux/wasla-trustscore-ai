"""Persistence of ScoreResult in financial_scores + score_explanations.

The initial migration has no columns for status / cashflow / flags, so they are
stored with the factors in ``score_explanations.factors`` (JSON) to avoid a schema
change. ``score_id`` is ``financial_scores.id`` and ``calculated_at`` its created_at.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.contracts import ScoreFactor, ScoreResult

from .models import FinancialScore, ScoreExplanation


def save(db: Session, result: ScoreResult, fingerprint: str | None = None, config_version: str | None = None) -> ScoreResult:
    row = FinancialScore(
        user_id=result.user_id,
        financial_score=result.financial_score,
        data_confidence=result.data_confidence,
        model_version=result.model_version,
        created_at=result.calculated_at,
    )
    row.explanations.append(
        ScoreExplanation(
            factors={
                "factors": [f.model_dump() for f in result.factors],
                "status": result.status,
                "available_monthly_cashflow_millimes": result.available_monthly_cashflow_millimes,
                "is_simulation": result.is_simulation,
                "is_mock": result.is_mock,
                "fingerprint": fingerprint,
                "config_version": config_version,
            }
        )
    )
    db.add(row)
    db.commit()
    return result.model_copy(update={"score_id": row.id})


def get_latest(db: Session, user_id: UUID) -> ScoreResult | None:
    record = get_latest_record(db, user_id)
    return None if record is None else record[0]


def get_latest_record(db: Session, user_id: UUID) -> tuple[ScoreResult, dict] | None:
    """Latest stored score and its stored metadata (fingerprint, config_version)."""
    row = db.scalars(
        select(FinancialScore)
        .where(FinancialScore.user_id == user_id)
        .order_by(FinancialScore.created_at.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    payload = row.explanations[0].factors if row.explanations else {}
    if not isinstance(payload, dict):  # legacy/seeded rows: plain factor list
        payload = {"factors": payload}
    return _to_result(row, payload), payload


def _to_result(row: FinancialScore, payload: dict) -> ScoreResult:
    return ScoreResult(
        user_id=row.user_id,
        score_id=row.id,
        financial_score=row.financial_score,
        data_confidence=row.data_confidence,
        available_monthly_cashflow_millimes=payload.get(
            "available_monthly_cashflow_millimes"
        ),
        estimated_default_probability=None,
        model_version=row.model_version,
        factors=[ScoreFactor.model_validate(f) for f in payload.get("factors", [])],
        status=payload.get("status", "SIMULATED"),
        calculated_at=row.created_at,
        is_simulation=payload.get("is_simulation", True),
        is_mock=payload.get("is_mock", True),
    )


def history(db: Session, user_id: UUID, limit: int = 24) -> list[dict]:
    """Score history (newest first): audit trail for the client, the agent and the auditor."""
    rows = db.scalars(
        select(FinancialScore)
        .where(FinancialScore.user_id == user_id)
        .order_by(FinancialScore.created_at.desc())
        .limit(limit)
    ).all()
    out = []
    for row in rows:
        payload = row.explanations[0].factors if row.explanations else {}
        if not isinstance(payload, dict):
            payload = {}
        out.append({
            "score_id": row.id,
            "calculated_at": row.created_at,
            "financial_score": row.financial_score,
            "data_confidence": row.data_confidence,
            "model_version": row.model_version,
            "config_version": payload.get("config_version"),
            "status": payload.get("status", "SIMULATED"),
            "is_mock": payload.get("is_mock", True),
        })
    return out

