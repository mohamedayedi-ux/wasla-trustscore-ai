"""C10 — Client / agent views (CONCEPTION.md §12.1).

- Client: score, band, reliability, reasons in words (no points), profile, ladder, notices,
  products, rights. Every client-facing ScoreResult is REDACTED (no contributions, no grid
  text, no W alerts, no orientation): the client understands without being able to game.
- Agent: everything (ScoreResult unredacted, capacity month by month, stress, alerts W1-W16).
  Exposed as a service function for OrderFund via module_gateway (partner sees submitted
  dossiers only — enforced by OrderFund), never as a public HTTP route here.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path
from datetime import date
from uuid import UUID

from app.core.database import SessionLocal, utcnow
from app.integrations import module_gateway as gateway
from app.shared.contracts import ScoreFactor, ScoreResult

from . import ai_engine, events, products, seasonal_capacity as cap
from .behaviour import load_history, summarise
from .profiles import detect_profile
from .schemas import (
    AgentView,
    AuditAlert,
    AuditCalendar,
    AuditHijri,
    AuditView,
    ClientPlan,
    ClientView,
    EventNotice,
    PlanMonth,
    ProductView,
)

CLIENT_ACTIONS = {events.FINANCING_WINDOW, events.SAVINGS_NUDGE, events.ADAPTED_PRODUCT, events.PROTECTION_ALERT}
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]
RIGHTS = [
    {"action": "CORRECT_DATA", "label": "Corriger mes données (journal Sawti Pay)", "target": "/wallet"},
    {"action": "ADD_EVIDENCE", "label": "Ajouter une preuve (attestation TrustCircle)", "target": "/trust"},
    {"action": "HUMAN_REVIEW", "label": "Demander une revue humaine de mon dossier", "target": "/funding"},
]
_GRID_TEXT = re.compile(r"\s*Grille : .*$")
_POINTS = re.compile(r"\s*\(−\d+ pts\)")


def _is_internal(factor: ScoreFactor) -> bool:
    return bool(re.match(r"^W\d+_", factor.name)) or factor.name.startswith("Orientation")


def redact(result: ScoreResult) -> ScoreResult:
    """Client-safe ScoreResult: same contract, no points / tranches / alerts / orientation."""
    factors = [
        f.model_copy(update={
            "contribution": None,
            "explanation": _POINTS.sub("", _GRID_TEXT.sub("", f.explanation)),
        })
        for f in result.factors
        if not _is_internal(f)
    ]
    return result.model_copy(update={"factors": factors})


def _reasons(result: ScoreResult, financial) -> tuple[list[str], list[str]]:
    """Strengths = best positive criteria; improvements = reason codes (largest gaps), in words."""
    scored = [f for f in result.factors if f.contribution is not None]
    strengths = [f.name for f in sorted(scored, key=lambda f: -f.contribution) if f.impact == "positive"][:3]
    improvements = [name for name, _gap in ai_engine.reason_codes(ai_engine.extract_features(financial))]
    return [s for s in strengths if s not in improvements], improvements


def _context(user_id: UUID, today: date):
    from . import service

    financial = gateway.get_financial_summary(user_id)
    with SessionLocal() as db:
        row = service._business_profile(db, user_id)
        sector = getattr(row, "sector", None)
    profile = detect_profile(financial, sector)
    history, history_is_mock = load_history(user_id)
    behaviour = summarise(history, profile, today, history_is_mock)
    triggers = events.triggers_for(profile, today)
    return financial, profile, behaviour, triggers


def client_view(user_id: UUID, today: date | None = None) -> ClientView:
    from . import service

    today = today or utcnow().date()
    score = service.get_or_create(user_id)  # full, stored
    financial, profile, behaviour, triggers = _context(user_id, today)
    assessment = cap.assess(financial, profile, behaviour.current_cap, 12, cap.sc.params()["default_annual_rate"], today)
    offers = products.recommend(financial, profile, behaviour, assessment, triggers, today)
    band = ai_engine.score_band(score.financial_score)
    strengths, improvements = _reasons(score, financial)
    return ClientView(
        user_id=user_id,
        financial_score=score.financial_score,
        band_code=band[0] if band else None,
        band_label=band[1] if band else "Données insuffisantes pour un score",
        data_confidence=score.data_confidence,
        confidence_level=ai_engine.confidence_level(score.data_confidence),
        strengths=strengths,
        improvements=improvements,
        profile_label=profile.label,
        favorable_start_months=[MONTHS[m - 1] for m in cap.favorable_start_months(profile, today.year)],
        ladder_cap_millimes=behaviour.current_cap,
        next_ladder_cap_millimes=behaviour.next_cap,
        notices=[
            EventNotice(event=t.event_label, action=t.action, start=t.start.isoformat(), end=t.end.isoformat(),
                        message=t.message, date_status=t.status)
            for t in triggers if t.action in CLIENT_ACTIONS
        ],
        products=[ProductView(code=o.code, label=o.label, eligible=o.eligible, cap_millimes=o.cap_millimes,
                              repayment=o.repayment) for o in offers],
        rights=RIGHTS,
        model_version=score.model_version,
        calculated_at=score.calculated_at.isoformat(),
        is_simulation=True,
        ladder_explanation=behaviour.reasons,
        is_mock=score.is_mock or financial.is_mock or (behaviour.is_mock and behaviour.history_available),
    )


def client_plan(user_id: UUID, data, today: date | None = None) -> ClientPlan:
    today = today or utcnow().date()
    financial, profile, behaviour, _ = _context(user_id, today)
    a = cap.assess(financial, profile, data.requested_funding_millimes, data.term_months, data.annual_rate,
                   today, data.plans_sheep_purchase, data.pupils)
    favorable = [MONTHS[m - 1] for m in cap.favorable_start_months(profile, today.year)]
    if a is None:
        return ClientPlan(
            user_id=user_id, profile_label=profile.label, level="UNKNOWN",
            requested_funding_millimes=data.requested_funding_millimes, term_months=data.term_months,
            annual_rate=data.annual_rate, annuity_millimes=None, total_due_millimes=None, schedule=[],
            favorable_start_months=favorable, ladder_cap_millimes=behaviour.current_cap,
            within_ladder=data.requested_funding_millimes <= behaviour.current_cap,
            explanations=["Plan indisponible : revenus, charges ou dettes inconnus. Aucune valeur n'est inventée."],
            is_simulation=True, is_mock=financial.is_mock,
        )
    return ClientPlan(
        user_id=user_id,
        profile_label=profile.label,
        level=a.level,
        requested_funding_millimes=data.requested_funding_millimes,
        term_months=data.term_months,
        annual_rate=data.annual_rate,
        annuity_millimes=a.annuity,
        total_due_millimes=a.total_due,
        schedule=[PlanMonth(label=m.label, installment_millimes=d) for m, d in zip(a.months, a.schedule.installments)],
        favorable_start_months=favorable,
        ladder_cap_millimes=behaviour.current_cap,
        within_ladder=data.requested_funding_millimes <= behaviour.current_cap,
        # First explanation carries internal capacity figures: agent only.
        explanations=a.explanations[1:],
        is_simulation=True,
        is_mock=financial.is_mock,
    )


def agent_view(user_id: UUID, today: date | None = None, request=None) -> AgentView:
    """Full detail for the partner's reviewer (to be read by OrderFund via module_gateway)."""
    from . import service

    today = today or utcnow().date()
    score = service.get_score_result(user_id)  # unredacted, read-only
    financial, profile, behaviour, triggers = _context(user_id, today)
    amount = getattr(request, "requested_funding_millimes", None) or behaviour.current_cap
    term = getattr(request, "term_months", 12)
    rate = getattr(request, "annual_rate", cap.sc.params()["default_annual_rate"])
    a = cap.assess(financial, profile, amount, term, rate, today,
                   getattr(request, "plans_sheep_purchase", False), getattr(request, "pupils", 0))
    favorable = cap.favorable_start_months(profile, today.year)
    stress_failed = bool(a) and not next(s.passed for s in a.stress if s.name.startswith("Saison ratée"))
    request_alerts = ai_engine.context_alerts(
        profile_mismatch=[], in_ramadan=False, protection_events=[],
        sector_stress_failed=stress_failed,
        requested_millimes=amount if request else None,
        ladder_cap_millimes=behaviour.current_cap,
        outside_window=bool(request) and profile.occupation is not None and today.month not in favorable,
    )
    return AgentView.model_validate({
        "score": score,
        "request_alerts": request_alerts,
        "profile": {"type": profile.profile_type.value, "label": profile.label, "calendar": profile.calendar_key,
                    "mismatch": profile.mismatch_reasons},
        "behaviour": asdict(behaviour),
        "triggers": [asdict(t) | {"start": t.start.isoformat(), "end": t.end.isoformat(),
                                  "event_start": t.event_start.isoformat()} for t in triggers],
        "capacity": None if a is None else {
            "level": a.level, "annuity": a.annuity, "total_due": a.total_due, "min_dscr": a.min_dscr,
            "max_amount": a.max_amount, "debt_ratio_after": a.debt_ratio_after,
            "months": [asdict(m) | {"label": m.label, "installment": d, "reserve": r, "uncovered": u}
                       for m, d, r, u in zip(a.months, a.schedule.installments, a.schedule.reserve_balance,
                                             a.schedule.uncovered)],
            "stress": [asdict(st) for st in a.stress],
            "explanations": a.explanations,
        },
        "favorable_start_months": favorable,
        "is_mock": score.is_mock or financial.is_mock or (behaviour.is_mock and behaviour.history_available),
    })


EVALUATION_DIR = Path(__file__).resolve().parents[3] / "ml" / "scoring" / "evaluation"


def _evaluation_summary() -> dict:
    """Key validation figures from the committed reports (synthetic data; None if absent)."""
    def load(name):
        path = EVALUATION_DIR / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    cross, panel = load("report.json"), load("seasonal_panel_report.json")
    return {
        "disclaimer": "Données synthétiques uniquement : la méthode est validée, pas la performance réelle.",
        "cross_section_auc": None if not cross else cross["models"]["rules_engine"]["auc"],
        "gender_disparate_impact": None if not cross else cross["fairness_rules_engine"]["gender"]["disparate_impact_ratio"],
        "out_of_time_auc": None if not panel else panel["out_of_time"]["auc_expert_grid_oot"],
        "psi_between_cohorts": None if not panel else next(
            i["value"] for i in panel["monitoring_train_vs_test"]["indicators"] if i["name"] == "score_psi"),
        "approved_portfolio_default": None if not panel else panel["approved_portfolio"],
    }


def audit_view() -> AuditView:
    """Regulator / auditor view (§12.1): method, parameters, provenance. No personal data."""
    from . import affordability, seasonal_calendar as cal

    cfg = cal.config()
    grid = {
        key: [{"bound": b, "points": pts, "tranche": lbl} for b, pts, lbl in table]
        for key, (_mode, table) in ai_engine.GRID.items()
    }
    grid["history_depth"] = (
        [{"bound": b, "points": pts, "tranche": lbl} for b, pts, lbl in ai_engine.HISTORY_MONTHS_GRID]
        + [{"bound": b, "points": pts, "tranche": lbl} for b, pts, lbl in ai_engine.HISTORY_TX_GRID]
    )
    hijri = []
    configured = {int(y) for y in cfg["hijri"]}
    # Configured years + the next two years, which use the computed (arithmetic) calendar.
    for year in sorted(configured | {max(configured) + 1, max(configured) + 2}):
        for event, w in cal.hijri_windows(year).items():
            hijri.append(AuditHijri(year=year, event=event, start=w.start.isoformat(), end=w.end.isoformat(),
                                    status=w.status))
    return AuditView(
        engine_version=ai_engine.MODEL_VERSION,
        affordability_version=affordability.VERSION,
        config_version=cfg["version"],
        weights=ai_engine.WEIGHTS,
        grid=grid,
        bands=[{"floor": f, "code": c, "label": lbl} for f, c, lbl in ai_engine.BANDS],
        confidence_levels=[{"floor": f, "label": lbl} for f, lbl in ai_engine.CONFIDENCE_LEVELS],
        orientation_matrix={
            "A/B + fiabilité élevée": "R1", "A/B + fiabilité moyenne": "R2", "C": "R2",
            "D, pas de score, fiabilité faible, sans revenu admissible, défaut récent": "R3",
            "Relèvement R1 → R2": ", ".join(ai_engine.ESCALATING_ALERTS),
        },
        alerts=[AuditAlert(code=c, title=t, condition=cond, escalates_orientation=c in ai_engine.ESCALATING_ALERTS)
                for c, t, cond in ai_engine.ALERT_CATALOGUE],
        params=cfg["params"],
        calendars=[
            AuditCalendar(
                key=key, label=c["label"], income=c["income"], business=c["business"],
                seasonal_schedule=c.get("seasonal_schedule", True),
                sums_ok=abs(sum(c["income"]) - 12) <= cal.SUM_TOLERANCE and abs(sum(c["business"]) - 12) <= cal.SUM_TOLERANCE,
                provenance=c.get("provenance", ""),
            )
            for key, c in cfg["calendars"].items()
        ],
        hijri=hijri,
        evaluation=_evaluation_summary(),
        principles=[
            "L'algorithme calcule, l'humain décide (aucun octroi automatique).",
            "Score stable (through-the-cycle) ; la saison et les événements ne changent jamais les points.",
            "Inconnu ≠ zéro ; la preuve va à la fiabilité, pas au score.",
            "Aucune donnée sensible (genre, âge, région, religion, réseau) dans le score.",
            "Le client voit ses motifs sans points ; l'agent voit tout ; l'auditeur voit la méthode.",
        ],
        documents=[
            "backend/ml/scoring/METHODOLOGIE.md", "backend/ml/scoring/CONCEPTION.md",
            "backend/ml/scoring/SCORING_CRITERIA.md", "backend/ml/scoring/MODEL_CARD.md",
            "backend/ml/scoring/evaluation/REPORT.md",
        ],
    )
