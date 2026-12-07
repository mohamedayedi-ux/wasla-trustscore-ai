"""V2 — Seasonal financial calendar: read-only views for the client and for OrderFund.

Both views are pure reads: no score is persisted, nothing is written. They state, for every
number, whether it is observed (wallet), declared, or a sector / configuration hypothesis.

Exported (signatures documented in ml/scoring/HANDOFF_V2.md §5):

    seasonal_financing_view(user_id, *, requested_funding_millimes=None, term_months=12,
                            annual_rate=None, today=None) -> SeasonalFinancingView
    client_calendar(user_id, *, today=None) -> ClientCalendar
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from app.core.database import SessionLocal, utcnow
from app.integrations import module_gateway as gateway
from app.shared.contracts import FinancialSummary

from . import ai_engine, seasonal_calendar as sc, seasonal_capacity as cap
from .behaviour import BehaviourSummary, load_history, summarise
from .income_pattern import IncomePattern, classify
from .profiles import ClientProfile, detect_profile
from .schemas import (
    AgentStress,
    CalendarMonth,
    ClientCalendar,
    FundingCalendarMonth,
    FundingSchedule,
    Hypothesis,
    IncomePatternView,
    SeasonalFinancingView,
    SeriesInfo,
)
from .series import IncomeSeries, corrected_stability, diagnostics, load_income_series

MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]
HORIZON = 12


@dataclass
class _Inputs:
    financial: FinancialSummary
    profile: ClientProfile
    behaviour: BehaviourSummary
    series: IncomeSeries | None
    stability: float | None
    pattern: IncomePattern


def _inputs(user_id: UUID, today: date) -> _Inputs:
    from . import service

    financial = gateway.get_financial_summary(user_id)
    with SessionLocal() as db:
        row = service._business_profile(db, user_id)
        sector = getattr(row, "sector", None)
    profile = detect_profile(financial, sector)
    history, history_is_mock = load_history(user_id)
    behaviour = summarise(history, profile, today, history_is_mock)
    series = load_income_series(user_id, financial, today)
    stability = corrected_stability(financial, series, profile.calendar_key)
    if stability is None:
        stability = financial.income_stability
    pattern = classify(financial, profile, series, stability, today.year)
    return _Inputs(financial, profile, behaviour, series, stability, pattern)


def _pattern_view(p: IncomePattern) -> IncomePatternView:
    return IncomePatternView(code=p.code, label=p.label, basis=p.basis, low_months=p.low_months,
                             strong_months=p.strong_months, low_months_basis=p.low_months_basis,
                             reasons=p.reasons)


def _series_info(series: IncomeSeries | None) -> SeriesInfo:
    d = diagnostics(series)
    return SeriesInfo(available=d.available, complete_months=d.complete_months, used_months=d.used_months,
                      excluded_in_progress=d.excluded_in_progress, gaps=d.gaps, zero_months=d.zero_months,
                      is_mock=d.is_mock, notes=d.notes)


def _data_status(i: _Inputs, projected: bool) -> str:
    if i.pattern.code == "INSUFFICIENT_DATA" or not projected:
        return "INSUFFICIENT"
    if i.series is None or len(i.series.values) < 12 or i.stability is None:
        return "PARTIAL"
    return "SUFFICIENT"


def _observed_by_month(series: IncomeSeries | None) -> dict[int, tuple[str, int]]:
    """Most recent observed value per calendar month (last 12 used months at most)."""
    if series is None:
        return {}
    out: dict[int, tuple[str, int]] = {}
    for (y, m), v in list(zip(series.months, series.values))[-12:]:
        out[m] = (f"{y}-{m:02d}", v)
    return out


def _period(month: int, p: IncomePattern) -> str:
    if month in p.strong_months:
        return "FAVORABLE"
    if month in p.low_months:
        return "DIFFICULT"
    return "NORMAL"


def _hypotheses(i: _Inputs, annual_rate: float | None, agent: bool = True) -> list[Hypothesis]:
    fs, prm = i.financial, sc.params()
    shape_source = "OBSERVED" if i.pattern.low_months_basis == "OBSERVED_SERIES" else "SECTOR_HYPOTHESIS"
    out = [
        Hypothesis(
            code="AVERAGE_INCOME",
            text=(f"Revenu moyen observé sur {fs.period_months} mois dans le journal Sawti Pay"
                  + (" (données fictives)." if fs.is_mock else ".")) if fs.monthly_income_millimes is not None
            else "Revenu moyen inconnu : aucune projection n'est calculée.",
            source="OBSERVED" if fs.monthly_income_millimes is not None else "UNKNOWN",
        ),
        Hypothesis(
            code="SEASONAL_SHAPE",
            text=("Répartition mois par mois mesurée sur vos propres revenus (12 mois ou plus)."
                  if shape_source == "OBSERVED" else
                  f"Répartition mois par mois supposée d'après le calendrier « {sc.label(i.profile.calendar_key)} » : "
                  "hypothèse sectorielle, pas une observation de vos revenus."),
            source=shape_source,
        ),
        Hypothesis(code="HOUSEHOLD_EVENTS",
                   text="Dépenses du foyer plus hautes autour de Ramadan, des Aïds et de la rentrée (calendrier configuré).",
                   source="CONFIG_HYPOTHESIS"),
        Hypothesis(
            code="EXISTING_DEBT",
            text="Dettes mensuelles existantes déclarées." if fs.existing_monthly_debt_millimes is not None
            else "Dettes existantes inconnues : capacité non calculée (jamais supposées nulles).",
            source="DECLARED" if fs.existing_monthly_debt_millimes is not None else "UNKNOWN",
        ),
    ]
    if agent:  # internal capacity rule: agent / Funding only
        out.append(Hypothesis(code="DSCR",
                              text=f"Marge de sécurité : la mensualité ne dépasse pas la trésorerie du mois divisée par {prm['dscr_min']}.",
                              source="PARAMETER"))
    if annual_rate is not None:
        out.append(Hypothesis(code="RATE", text=f"Taux annuel hypothétique {annual_rate:.1%} (moyenne microfinance, pas une offre).",
                              source="PARAMETER"))
    return out


def _warnings(i: _Inputs) -> list[str]:
    fs = i.financial
    out = list(diagnostics(i.series).notes)
    for label, value in (("revenus", fs.monthly_income_millimes), ("charges professionnelles", fs.monthly_business_expenses_millimes),
                         ("dépenses personnelles", fs.monthly_personal_expenses_millimes),
                         ("dettes existantes", fs.existing_monthly_debt_millimes)):
        if value is None:
            out.append(f"Donnée manquante : {label}. Projection de trésorerie indisponible (jamais remplacée par zéro).")
    if fs.is_mock or (i.series is not None and i.series.is_mock):
        out.append("Données d'entrée fictives (démonstration).")
    if i.behaviour.is_mock and i.behaviour.history_available:
        out.append("Historique de remboursement simulé (démonstration).")
    out.extend(i.pattern.reasons if i.pattern.code == "INSUFFICIENT_DATA" else [])
    return out


def _calendar_rows(i: _Inputs, today: date, cash_months: list[cap.MonthCash] | None) -> list[dict]:
    observed = _observed_by_month(i.series)
    avg = i.financial.monthly_income_millimes if i.profile.admissible_income else None
    y, m = cap.add_months(today.year, today.month, 1)
    rows = []
    for k in range(HORIZON):
        yy, mm = cap.add_months(y, m, k)
        c_inc = sc.coefficients_for_month(i.profile.calendar_key, yy, mm)[0]
        obs = observed.get(mm)
        rows.append({
            "year": yy, "month": mm, "label": f"{cap.MONTH_LABELS[mm - 1]} {yy}",
            "period": _period(mm, i.pattern),
            "income_coefficient": round(c_inc, 3),
            "expected_income_millimes": None if avg is None else round(avg * c_inc),
            "observed_income_millimes": None if obs is None else obs[1],
            "observed_month": None if obs is None else obs[0],
            "one_off_millimes": cash_months[k].one_off if cash_months else sc.one_off_expenses(yy)[mm - 1],
        })
    return rows


def client_calendar(user_id: UUID, *, today: date | None = None) -> ClientCalendar:
    """Client-safe financial calendar (no capacity / DSCR figures). Read-only."""
    today = today or utcnow().date()
    i = _inputs(user_id, today)
    # The client calendar only needs the income average (capacity, which needs debts, is agent-only).
    projected = i.financial.monthly_income_millimes is not None and i.profile.admissible_income
    rows = _calendar_rows(i, today, None)
    favorable = cap.favorable_start_months(i.profile, today.year) if i.pattern.code != "INSUFFICIENT_DATA" else []
    return ClientCalendar(
        user_id=user_id,
        generated_at=utcnow().isoformat(),
        profile_label=i.profile.label,
        data_status=_data_status(i, projected),
        income_pattern=_pattern_view(i.pattern),
        series=_series_info(i.series),
        average_monthly_income_millimes=i.financial.monthly_income_millimes,
        months=[CalendarMonth(**r) for r in rows],
        favorable_start_months=[MONTHS[x - 1] for x in favorable],
        difficult_months=[MONTHS[x - 1] for x in i.pattern.low_months],
        hypotheses=_hypotheses(i, None, agent=False),
        warnings=_warnings(i),
        is_mock=i.financial.is_mock or (i.series is not None and i.series.is_mock)
        or (i.behaviour.is_mock and i.behaviour.history_available),
    )


def seasonal_financing_view(
    user_id: UUID,
    *,
    requested_funding_millimes: int | None = None,
    term_months: int = 12,
    annual_rate: float | None = None,
    today: date | None = None,
) -> SeasonalFinancingView:
    """Read-only seasonal view for OrderFund. Indicative schedule and stress tests, no decision.

    `requested_funding_millimes=None` uses the client's current ladder cap. Raises ValueError on
    invalid arguments; upstream errors (wallet, trust, repayment source) propagate unchanged.
    """
    if requested_funding_millimes is not None and not 0 < requested_funding_millimes <= 10**9:
        raise ValueError("requested_funding_millimes must be in ]0, 10^9]")
    if not 1 <= term_months <= 36:
        raise ValueError("term_months must be between 1 and 36")
    today = today or utcnow().date()
    rate = sc.params()["default_annual_rate"] if annual_rate is None else annual_rate
    if not 0 <= rate <= 1:
        raise ValueError("annual_rate must be a ratio between 0 and 1")
    i = _inputs(user_id, today)
    amount = requested_funding_millimes or i.behaviour.current_cap
    a = None if i.pattern.code == "INSUFFICIENT_DATA" else cap.assess(i.financial, i.profile, amount, term_months, rate, today)
    rows = _calendar_rows(i, today, a.months if a else None)
    months = []
    for k, r in enumerate(rows):
        within = a is not None and k < len(a.months)
        months.append(FundingCalendarMonth(
            **r,
            cash_millimes=a.months[k].cash if within else None,
            capacity_millimes=a.months[k].capacity if within else None,
            installment_millimes=a.schedule.installments[k] if within else None,
            uncovered_millimes=a.schedule.uncovered[k] if within else None,
        ))
    schedule = None
    if a is not None:
        caps = [mc.capacity for mc in a.months]
        seasonal = (cap.seasonal_schedule_allowed(i.profile.calendar_key)
                    and cap.capacity_cv(caps) >= sc.params()["seasonal_schedule_min_cv"])
        schedule = FundingSchedule(
            requested_funding_millimes=amount, term_months=term_months, annual_rate=rate,
            schedule_type="SEASONAL" if seasonal else "FIXED", level=a.level,
            annuity_millimes=a.annuity, total_due_millimes=a.total_due, min_dscr=a.min_dscr,
            max_amount_millimes=a.max_amount, debt_ratio_after=a.debt_ratio_after,
            within_ladder=amount <= i.behaviour.current_cap, ladder_cap_millimes=i.behaviour.current_cap,
            stress=[AgentStress(name=s.name, passed=s.passed, detail=s.detail) for s in a.stress],
            explanations=a.explanations,
        )
    favorable = cap.favorable_start_months(i.profile, today.year) if a is not None else []
    return SeasonalFinancingView(
        user_id=user_id,
        generated_at=utcnow().isoformat(),
        engine_version=ai_engine.MODEL_VERSION,
        config_version=sc.config()["version"],
        profile_label=i.profile.label,
        calendar_key=i.profile.calendar_key,
        data_status=_data_status(i, a is not None),
        income_pattern=_pattern_view(i.pattern),
        series=_series_info(i.series),
        months=months,
        favorable_start_months=favorable,
        difficult_months=i.pattern.low_months,
        schedule=schedule,
        hypotheses=_hypotheses(i, rate),
        warnings=_warnings(i),
        is_mock=i.financial.is_mock or (i.series is not None and i.series.is_mock)
        or (i.behaviour.is_mock and i.behaviour.history_available),
    )
