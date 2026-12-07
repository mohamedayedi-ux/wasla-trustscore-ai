"""Income pattern of a client: regular, seasonal, agricultural, irregular or insufficient data.

The pattern never changes score points (principle P2/P7). It only selects how the financial
calendar, the schedule and the explanations are presented, and states on WHAT it rests:

- OBSERVED_SERIES: at least 12 consecutive complete months observed in the wallet;
- OBSERVED_SUMMARY: averages and stability observed over the wallet period, shape from the sector;
- SECTOR_HYPOTHESIS: only the declared sector calendar (a hypothesis, never individual data).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.shared.contracts import FinancialSummary

from . import seasonal_calendar as sc
from .profiles import ClientProfile, ProfileType
from .series import IncomeSeries

PatternCode = Literal["REGULAR", "SEASONAL", "AGRICULTURAL", "IRREGULAR", "INSUFFICIENT_DATA"]
Basis = Literal["OBSERVED_SERIES", "OBSERVED_SUMMARY", "SECTOR_HYPOTHESIS", "NONE"]

AGRICULTURAL_CALENDARS = {"oleiculture", "phoeniciculture", "elevage_ovin"}
# Calendar coefficient spread above which a calendar is considered seasonal.
SEASONAL_SPREAD = 0.5
IRREGULAR_STABILITY = 0.5
LOW_MONTH_RATIO = 0.8   # month below 80 % of the yearly average = low-income period
HIGH_MONTH_RATIO = 1.2  # month above 120 % = strong period
MIN_OBSERVED_MONTHS_FOR_SHAPE = 12
MIN_TRANSACTIONS = 6

LABELS = {
    "REGULAR": "Revenus réguliers",
    "SEASONAL": "Activité saisonnière",
    "AGRICULTURAL": "Activité agricole (récolte)",
    "IRREGULAR": "Revenus irréguliers",
    "INSUFFICIENT_DATA": "Données insuffisantes",
}


@dataclass(frozen=True)
class IncomePattern:
    code: PatternCode
    label: str
    basis: Basis
    low_months: list[int] = field(default_factory=list)      # 1-12
    strong_months: list[int] = field(default_factory=list)   # 1-12
    low_months_basis: Basis = "NONE"
    reasons: list[str] = field(default_factory=list)


def _calendar_spread(calendar_key: str) -> float:
    income = sc.config()["calendars"][calendar_key]["income"]
    return max(income) - min(income)


def insufficient(financial: FinancialSummary) -> list[str]:
    """Reasons why the observed data cannot support a pattern (empty list = enough)."""
    reasons = []
    if financial.monthly_income_millimes is None:
        reasons.append("Revenu mensuel inconnu.")
    if financial.transaction_count < MIN_TRANSACTIONS:
        reasons.append(f"Moins de {MIN_TRANSACTIONS} opérations enregistrées.")
    return reasons


def _observed_shape(series: IncomeSeries) -> tuple[list[int], list[int]] | None:
    """Low and strong calendar months from >= 12 observed months (averaged per calendar month)."""
    if len(series.values) < MIN_OBSERVED_MONTHS_FOR_SHAPE:
        return None
    by_month: dict[int, list[int]] = {}
    for (_, month), value in zip(series.months, series.values):
        by_month.setdefault(month, []).append(value)
    means = {m: sum(v) / len(v) for m, v in by_month.items()}
    overall = sum(means.values()) / len(means)
    if overall <= 0:
        return None
    low = sorted(m for m, v in means.items() if v < LOW_MONTH_RATIO * overall)
    strong = sorted(m for m, v in means.items() if v > HIGH_MONTH_RATIO * overall)
    return low, strong


def _calendar_shape(calendar_key: str, year: int) -> tuple[list[int], list[int]]:
    income = sc.year_calendar(calendar_key, year).income
    low = [m + 1 for m, c in enumerate(income) if c < LOW_MONTH_RATIO]
    strong = [m + 1 for m, c in enumerate(income) if c > HIGH_MONTH_RATIO]
    return low, strong


def classify(
    financial: FinancialSummary,
    profile: ClientProfile,
    series: IncomeSeries | None,
    stability: float | None,
    year: int,
) -> IncomePattern:
    """Classify the income pattern; `stability` is the (seasonal-corrected) stability used by the score."""
    missing = insufficient(financial)
    if missing or profile.profile_type is ProfileType.SANS_EMPLOI and not financial.monthly_income_millimes:
        return IncomePattern("INSUFFICIENT_DATA", LABELS["INSUFFICIENT_DATA"], "NONE",
                             reasons=missing or ["Aucun revenu d'activité observé."])

    observed = _observed_shape(series) if series is not None else None
    if observed is not None:
        low, strong = observed
        shape_basis: Basis = "OBSERVED_SERIES"
    else:
        low, strong = _calendar_shape(profile.calendar_key, year)
        shape_basis = "SECTOR_HYPOTHESIS"
    basis: Basis = "OBSERVED_SERIES" if observed is not None else (
        "OBSERVED_SUMMARY" if financial.income_stability is not None else "SECTOR_HYPOTHESIS")

    reasons: list[str] = []
    if stability is not None and stability < IRREGULAR_STABILITY:
        code: PatternCode = "IRREGULAR"
        reasons.append(f"Stabilité observée de {stability:.0%}, même en tenant compte de la saison.")
    elif profile.calendar_key in AGRICULTURAL_CALENDARS:
        code = "AGRICULTURAL"
        reasons.append(f"Secteur déclaré « {sc.label(profile.calendar_key)} » : revenus concentrés sur la récolte.")
    elif (observed is not None and (low or strong)) or (observed is None and _calendar_spread(profile.calendar_key) >= SEASONAL_SPREAD):
        code = "SEASONAL"
        reasons.append("Saisons fortes et creuses " + (
            "observées dans vos revenus." if observed is not None else
            f"supposées d'après le secteur « {sc.label(profile.calendar_key)} » (hypothèse sectorielle)."))
    else:
        code = "REGULAR"
        reasons.append("Revenus proches d'un mois à l'autre" + (
            " (observé)." if basis != "SECTOR_HYPOTHESIS" else " (hypothèse sectorielle)."))
    if stability is None:
        reasons.append("Stabilité non mesurable : pas assez de mois observés.")
    return IncomePattern(code, LABELS[code], basis, low, strong, shape_basis, reasons)
