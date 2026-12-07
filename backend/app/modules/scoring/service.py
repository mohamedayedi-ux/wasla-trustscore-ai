"""Real TrustScore service (USE_MOCK_SCORING=false).

Inputs are read only through module_gateway, so each dependency independently
uses its mock or real implementation. Errors are never replaced by mock values.
"""

import hashlib
import json
from datetime import date
from uuid import UUID, uuid4

from app.core.database import SessionLocal, utcnow
from app.core.models import BusinessProfile
from app.integrations import module_gateway as gateway
from app.shared.contracts import ScoreFactor, ScoreResult

from . import ai_engine, events, repository
from .behaviour import blended_regularity, load_history, summarise
from .series import corrected_stability, load_income_series
from .profiles import detect_profile
from sqlalchemy import select


def _business_profile(db, user_id: UUID):
    return db.scalars(
        select(BusinessProfile).where(BusinessProfile.user_id == user_id)
    ).first()


def _orientation_factor(orientation: str, codes: list[str]) -> ScoreFactor:
    lifted = [c for c in codes if c in ai_engine.ESCALATING_ALERTS]
    reason = f" Relevée par : {', '.join(lifted)}." if lifted and orientation == "R2" else ""
    return ScoreFactor(
        name=f"Orientation · {orientation}",
        impact="neutral",
        contribution=None,
        explanation=(
            f"{ai_engine.ORIENTATIONS[orientation]} (bande × fiabilité × alertes).{reason} "
            "Orientation pour l'agent du partenaire, jamais une décision automatique."
        ),
    )


def _band_factor(score: float | None, confidence: float, reasons=()) -> ScoreFactor:
    level = ai_engine.confidence_level(confidence)
    band = ai_engine.score_band(score)
    if band is None:
        return ScoreFactor(
            name="Synthèse · Données insuffisantes",
            impact="neutral",
            contribution=None,
            explanation=(
                f"Pas assez de données pour calculer un score (fiabilité {level}). "
                "Compléter le journal Sawti Pay sur plusieurs mois."
            ),
        )
    code, label = band
    return ScoreFactor(
        name=f"Synthèse · Bande {code}",
        impact="neutral",
        contribution=None,
        explanation=(
            f"{label} — fiabilité des données {level}. Indication de profil, "
            "pas une décision de financement."
            + (
                " Principaux axes d'amélioration : "
                + ", ".join(f"{name} (−{gap} pts)" for name, gap in reasons)
                + "."
                if reasons
                else ""
            )
        ),
    )


def _trust_factor(trust) -> ScoreFactor | None:
    if trust.verified_evidence_count and not trust.anomaly_flags:
        return ScoreFactor(
            name="Preuves professionnelles",
            impact="neutral",
            contribution=None,
            explanation=(
                f"{trust.verified_evidence_count} attestation(s) confirmée(s), "
                f"{trust.pending_evidence_count} en attente. Elles renforcent la fiabilité "
                "des données, pas le score, et ne garantissent pas la solvabilité."
            ),
        )
    return None


def client_context(financial, profile_row, today: date, user_id: UUID | None = None):
    """Profile, triggers, repayment behaviour and context alerts (CONCEPTION §4, §8, §10, §11)."""
    client_profile = detect_profile(financial, getattr(profile_row, "sector", None))
    triggers = events.triggers_for(client_profile, today)
    history, history_is_mock = load_history(user_id) if user_id else ([], True)
    behaviour = summarise(history, client_profile, today, history_is_mock)
    protection = sorted({t.event_label for t in triggers if t.action == events.PROTECTION_ALERT and t.active_on(today)})
    alerts = ai_engine.context_alerts(
        profile_mismatch=client_profile.mismatch_reasons,
        in_ramadan=events.is_ramadan(today),
        protection_events=protection,
        recent_default=behaviour.recent_default,
        recent_late=behaviour.recent_late,
    )
    return client_profile, triggers, alerts, behaviour


def compute_score(user_id: UUID, db=None, today: date | None = None) -> ScoreResult:
    """Compute a fresh ScoreResult without persisting it."""
    today = today or utcnow().date()
    financial = gateway.get_financial_summary(user_id)
    trust = gateway.get_trust_summary(user_id)
    if db is None:
        with SessionLocal() as session:
            profile = _business_profile(session, user_id)
    else:
        profile = _business_profile(db, user_id)

    client_profile, _, extra_alerts, behaviour = client_context(financial, profile, today, user_id)
    income_series = load_income_series(user_id, financial, today)
    features = ai_engine.extract_features(
        financial, profile,
        seasonal_income_stability=corrected_stability(financial, income_series, client_profile.calendar_key),
        payment_regularity=blended_regularity(financial.payment_regularity, behaviour),
    )
    score = ai_engine.predict_credit_score(features)
    confidence = ai_engine.calculate_data_confidence(financial, trust, profile)
    # Result inherits mock status from its inputs.
    # An empty simulated history influences nothing: only a used simulated history counts.
    is_mock = (
        financial.is_mock
        or trust.is_mock
        or (behaviour.is_mock and behaviour.history_available)
        or (income_series is not None and income_series.is_mock)
    )

    alerts = ai_engine.build_alerts(features, confidence, trust, is_mock)
    # Keep W7 (mock input) last: context alerts go just before it.
    tail = [a for a in alerts if a.name.startswith("W7_")]
    alerts = [a for a in alerts if not a.name.startswith("W7_")] + extra_alerts + tail
    codes = [a.name.split(" · ")[0] for a in alerts]
    orientation = ai_engine.review_orientation(
        score, confidence, codes,
        no_admissible_income=not client_profile.admissible_income,
        recent_default=behaviour.recent_default,
    )

    # Order: synthesis, orientation, scored criteria (by |contribution|), evidence, alerts.
    factors = [
        _band_factor(score, confidence, ai_engine.reason_codes(features)),
        _orientation_factor(orientation, codes),
    ]
    if score is not None:
        factors += ai_engine.explain_prediction(features)
    extra = _trust_factor(trust)
    if extra is not None:
        factors.append(extra)
    factors += alerts

    return ScoreResult(
        user_id=user_id,
        score_id=uuid4(),
        financial_score=score,
        data_confidence=confidence,
        available_monthly_cashflow_millimes=features.available_monthly_cashflow_millimes,
        estimated_default_probability=ai_engine.default_probability(score),
        model_version=ai_engine.MODEL_VERSION,
        factors=factors,
        status="SIMULATED" if score is not None else "INSUFFICIENT_DATA",
        calculated_at=utcnow(),
        is_simulation=True,
        is_mock=is_mock,
    )


def predict_and_store(user_id: UUID) -> ScoreResult:
    """Explicit recompute (POST /predict): same rule as reads, a new version only on change."""
    return refresh(user_id)[0]


# --- C11: updates (CONCEPTION §12.2) --------------------------------------------------
# Other modules cannot notify scoring (no cross-module hooks), so freshness is "pull-based":
# every read recomputes (pure, deterministic, cheap), compares a fingerprint of the result with
# the stored one, and persists a new version only when something changed — a new operation,
# evidence, repayment, an event window, a new engine or configuration version — or when the
# stored score is older than SNAPSHOT_MAX_AGE_DAYS (monthly audit snapshot).
SNAPSHOT_MAX_AGE_DAYS = 31


def config_version() -> str:
    from . import seasonal_calendar as sc

    return sc.config()["version"]


def fingerprint(result: ScoreResult) -> str:
    """Hash of everything that matters in a result (not its id nor its timestamp)."""
    content = {
        "score": result.financial_score,
        "confidence": result.data_confidence,
        "cashflow": result.available_monthly_cashflow_millimes,
        "status": result.status,
        "is_mock": result.is_mock,
        "model": result.model_version,
        "config": config_version(),
        "factors": [[f.name, f.impact, f.contribution, f.explanation] for f in result.factors],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _latest_record(user_id: UUID):
    with SessionLocal() as db:
        record = repository.get_latest_record(db, user_id)
    if record is None or record[0].model_version != ai_engine.MODEL_VERSION:
        return None  # other engine versions (e.g. the seeded mock) are never reused
    return record


def _is_current(record, fresh: ScoreResult, today: date) -> bool:
    stored, meta = record
    age = (today - stored.calculated_at.date()).days
    return meta.get("fingerprint") == fingerprint(fresh) and age < SNAPSHOT_MAX_AGE_DAYS


def refresh(user_id: UUID, today: date | None = None) -> tuple[ScoreResult, str]:
    """Recompute; persist only if changed or stale. Returns (result, created|updated|unchanged)."""
    today = today or utcnow().date()
    fresh = compute_score(user_id, today=today)
    record = _latest_record(user_id)
    if record is not None and _is_current(record, fresh, today):
        return record[0], "unchanged"
    with SessionLocal() as db:
        saved = repository.save(db, fresh, fingerprint(fresh), config_version())
    return saved, "created" if record is None else "updated"


def get_score_result(user_id: UUID) -> ScoreResult:
    """Gateway entry point for other modules: read-only, never writes, always fresh.

    Other modules call this inside their own DB transaction; writing here from a second
    session would deadlock (SQLite) or couple transactions. The stored version is returned
    when it is still current (stable score_id), otherwise the fresh computation.
    """
    fresh = compute_score(user_id)
    record = _latest_record(user_id)
    if record is not None and _is_current(record, fresh, utcnow().date()):
        return record[0]
    return fresh


def get_or_create(user_id: UUID) -> ScoreResult:
    """GET /api/scoring/{user_id}: always fresh; a new version is stored only on change."""
    return refresh(user_id)[0]


def score_history(user_id: UUID, limit: int = 24) -> list[dict]:
    with SessionLocal() as db:
        return repository.history(db, user_id, limit)


def simulate(user_id: UUID, requested_funding_millimes: int) -> ScoreResult:
    """Score + indicative repayment-capacity factor. Not persisted, not a decision."""
    result = compute_score(user_id)
    cashflow = result.available_monthly_cashflow_millimes
    if cashflow is None:
        text = "Capacité indisponible : revenus ou charges inconnus."
    elif cashflow <= 0:
        text = "Aucune trésorerie mensuelle disponible selon les données déclarées."
    else:
        months = requested_funding_millimes / cashflow
        text = (
            f"Le montant demandé ({requested_funding_millimes / 1000:,.0f} DT) représente "
            f"{months:.1f} mois de trésorerie disponible, hors frais. Indication seulement."
        ).replace(",", " ")
    factor = ScoreFactor(
        name="Capacité indicative sur le montant demandé",
        impact="neutral",
        contribution=None,
        explanation=text,
    )
    return result.model_copy(update={"factors": [*result.factors, factor]})


def get_seasonal_view(user_id: UUID, request=None):
    """Read-only seasonal view for OrderFund (module_gateway.get_seasonal_view).

    Technical-lead integration: delegates to the existing `views.agent_view`, whose shape
    `funding.seasonal.coerce_view` adapts without recomputing. Never writes, never calls
    Funding (no cycle), never uses the synthetic repayment dataset."""
    from .views import agent_view

    return agent_view(user_id, request=request)
