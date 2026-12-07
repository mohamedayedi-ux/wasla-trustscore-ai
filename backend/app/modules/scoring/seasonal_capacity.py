"""C5 — Seasonal repayment capacity (CONCEPTION.md §7).

Default happens in a given month, not on an annual average (law 1). Capacity is therefore
computed month by month on net cash flow, with the lender's DSCR norm:

    cash_m     = income × c_inc(m) − business × c_bus(m) − personal × c_hh(m) − debt − one_off_m
    capacity_m = max(0, cash_m) / DSCR_MIN

The score is never touched here (principle P2). All amounts are integer millimes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.shared.contracts import FinancialSummary

from . import seasonal_calendar as sc
from .affordability import installment as annuity_installment
from .profiles import ClientProfile, ProfileType

MONTH_LABELS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def _dt(millimes: int | float | None) -> str:
    return "indisponible" if millimes is None else f"{millimes / 1000:,.0f} DT".replace(",", " ")


def add_months(year: int, month: int, n: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + n
    return index // 12, index % 12 + 1


@dataclass
class MonthCash:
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

    @property
    def label(self) -> str:
        return f"{MONTH_LABELS[self.month - 1]} {self.year}"


def project(
    financial: FinancialSummary,
    profile: ClientProfile,
    start_year: int,
    start_month: int,
    months: int,
    plans_sheep_purchase: bool = False,
    pupils: int = 0,
) -> list[MonthCash] | None:
    """Monthly net cash flow from the start month. None if an input is unknown (P6)."""
    fs = financial
    if None in (
        fs.monthly_income_millimes,
        fs.monthly_business_expenses_millimes,
        fs.monthly_personal_expenses_millimes,
        fs.existing_monthly_debt_millimes,
    ):
        return None
    dscr = sc.params()["dscr_min"]
    income_avg = fs.monthly_income_millimes if profile.admissible_income else 0
    out: list[MonthCash] = []
    one_offs: dict[int, list[int]] = {}
    for i in range(months):
        y, m = add_months(start_year, start_month, i)
        if y not in one_offs:
            one_offs[y] = sc.one_off_expenses(y, plans_sheep_purchase, pupils)
        c_inc, c_bus, c_hh = sc.coefficients_for_month(profile.calendar_key, y, m)
        income = round(income_avg * c_inc)
        business = round(fs.monthly_business_expenses_millimes * c_bus)
        household = round(fs.monthly_personal_expenses_millimes * c_hh)
        debt = fs.existing_monthly_debt_millimes
        one_off = one_offs[y][m - 1]
        cash = income - business - household - debt - one_off
        out.append(
            MonthCash(y, m, income, business, household, debt, one_off, cash, int(max(0, cash) / dscr), c_inc)
        )
    return out


@dataclass
class ScheduleResult:
    installments: list[int]
    reserve_balance: list[int]
    uncovered: list[int]  # millimes not covered per month even with the smoothing reserve
    feasible: bool
    floor: int


def build_schedule(total: int, capacities: list[int], floor: int) -> ScheduleResult:
    """Seasonal schedule: proportional to monthly capacity, never below `floor` (§7.3)."""
    n = len(capacities)
    weight = sum(capacities)
    if weight <= 0:
        inst = [max(floor, -(-total // n))] * n
    else:
        inst = [max(floor, total * c / weight) for c in capacities]
        floored = [i for i, v in enumerate(inst) if v <= floor]
        others = [i for i in range(n) if i not in floored]
        rest = total - floor * len(floored)
        other_weight = sum(capacities[i] for i in others)
        for i in others:
            inst[i] = rest * capacities[i] / other_weight if other_weight else rest / max(1, len(others))
    # Integer millimes; put the rounding difference on the largest installment.
    ints = [int(round(v)) for v in inst]
    ints[max(range(n), key=lambda i: ints[i])] += total - sum(ints)
    # Smoothing reserve: a share of each month's spare capacity covers shortfalls.
    share = sc.params()["smoothing_reserve_share"]
    reserve, balances, uncovered = 0, [], []
    for cap, due in zip(capacities, ints):
        if due <= cap:
            reserve += int((cap - due) * share)
            uncovered.append(0)
        else:
            draw = min(reserve, due - cap)
            reserve -= draw
            uncovered.append(due - cap - draw)
        balances.append(reserve)
    return ScheduleResult(ints, balances, uncovered, feasible=not any(uncovered), floor=floor)


def capacity_cv(capacities: list[int]) -> float:
    n = len(capacities)
    mean = sum(capacities) / n if n else 0
    if mean <= 0:
        return 0.0
    return (sum((c - mean) ** 2 for c in capacities) / n) ** 0.5 / mean


def seasonal_schedule_allowed(calendar_key: str) -> bool:
    return sc.config()["calendars"][calendar_key].get("seasonal_schedule", True)


def schedule_for(total: int, capacities: list[int], floor: int, calendar_key: str | None = None) -> ScheduleResult:
    """Seasonal schedule only when capacity really varies; otherwise a classic fixed annuity.

    Product rule (validated on the synthetic panel): with weak seasonality the seasonal split
    adds noise without reducing risk.
    """
    allowed = calendar_key is None or seasonal_schedule_allowed(calendar_key)
    if allowed and capacity_cv(capacities) >= sc.params()["seasonal_schedule_min_cv"]:
        return build_schedule(total, capacities, floor)
    n = len(capacities)
    flat = [total // n] * n
    flat[-1] += total - sum(flat)
    return _flat_result(flat, capacities, floor)


def _flat_result(dues: list[int], capacities: list[int], floor: int) -> ScheduleResult:
    share = sc.params()["smoothing_reserve_share"]
    reserve, balances, uncovered = 0, [], []
    for cap_m, due in zip(capacities, dues):
        if due <= cap_m:
            reserve += int((cap_m - due) * share)
            uncovered.append(0)
        else:
            draw = min(reserve, due - cap_m)
            reserve -= draw
            uncovered.append(due - cap_m - draw)
        balances.append(reserve)
    return ScheduleResult(dues, balances, uncovered, feasible=not any(uncovered), floor=floor)


@dataclass
class StressResult:
    name: str
    passed: bool
    detail: str


def _cumulative_ok(cash: list[int], dues: list[int]) -> bool:
    return sum(cash) >= sum(dues)


@dataclass
class SeasonalAssessment:
    months: list[MonthCash]
    schedule: ScheduleResult
    annuity: int
    total_due: int
    min_dscr: float | None
    stress: list[StressResult]
    debt_ratio_after: float | None
    level: str
    max_amount: int
    favorable_start_months: list[int]
    explanations: list[str]


def favorable_start_months(profile: ClientProfile, year: int) -> list[int]:
    """Months where starting a loan puts the first 3 installments in the strongest season.

    Pre-peak financing (law: finance when the money produces) — CONCEPTION §6/§8.
    """
    cal = sc.year_calendar(profile.calendar_key, year)
    nxt = sc.year_calendar(profile.calendar_key, year + 1)
    seq = cal.income + nxt.income
    score = [sum(seq[m + 1 : m + 4]) / 3 for m in range(12)]
    return [m + 1 for m in range(12) if score[m] >= 1.10]


def max_seasonal_amount(capacities: list[int], term: int, annual_rate: float) -> int:
    """Largest principal whose seasonal schedule fits every month without the reserve."""
    floor_share = sc.params()["payment_floor_share"]
    lo, hi = 0, 10**9
    for _ in range(40):
        mid = (lo + hi) // 2
        ann = annuity_installment(mid, term, annual_rate) if mid else 0
        sched = build_schedule(ann * term, capacities, int(ann * floor_share))
        if mid and all(d <= c for d, c in zip(sched.installments, capacities)):
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1000:
            break
    return lo // 1000 * 1000


def assess(
    financial: FinancialSummary,
    profile: ClientProfile,
    amount: int,
    term_months: int,
    annual_rate: float,
    start: date,
    plans_sheep_purchase: bool = False,
    pupils: int = 0,
) -> SeasonalAssessment | None:
    """Full seasonal capacity assessment; the loan starts the month after `start`."""
    p = sc.params()
    y, m = add_months(start.year, start.month, 1)
    months = project(financial, profile, y, m, term_months, plans_sheep_purchase, pupils)
    if months is None:
        return None
    annuity = annuity_installment(amount, term_months, annual_rate)
    total = annuity * term_months
    floor = int(annuity * p["payment_floor_share"])
    capacities = [mc.capacity for mc in months]
    schedule = schedule_for(total, capacities, floor, profile.calendar_key)
    seasonal = seasonal_schedule_allowed(profile.calendar_key) and capacity_cv(capacities) >= p["seasonal_schedule_min_cv"]
    cash = [mc.cash for mc in months]
    dues = schedule.installments
    dscrs = [c / d for c, d in zip(cash, dues) if d > 0]
    min_dscr = round(min(dscrs), 2) if dscrs else None

    # Stress tests (§7.4)
    shock = p["income_shock"]
    shocked = [c - round(mc.income * shock) for c, mc in zip(cash, months)]
    sector = p["sector_shock_high_season"]
    sector_cash = [c - (round(mc.income * sector) if mc.income_coefficient > 1 else 0) for c, mc in zip(cash, months)]
    worst = min(range(len(months)), key=lambda i: capacities[i] - dues[i])
    income_avg = financial.monthly_income_millimes or 0
    debt_ratio = (
        None
        if not income_avg or not profile.admissible_income
        else round((financial.existing_monthly_debt_millimes + total / term_months) / income_avg, 4)
    )
    stress = [
        StressResult(
            "Mois le plus creux",
            schedule.uncovered[worst] == 0,
            f"{months[worst].label} : échéance {_dt(dues[worst])} pour une capacité de {_dt(capacities[worst])}"
            + (" (couverte par le compte de lissage)." if dues[worst] > capacities[worst] and schedule.uncovered[worst] == 0 else "."),
        ),
        StressResult(
            f"Revenus −{shock:.0%}",
            _cumulative_ok(shocked, dues),
            f"Trésorerie cumulée {_dt(sum(shocked))} pour {_dt(sum(dues))} d'échéances.",
        ),
        StressResult(
            f"Saison ratée (haute saison −{sector:.0%})",
            _cumulative_ok(sector_cash, dues),
            f"Trésorerie cumulée {_dt(sum(sector_cash))} pour {_dt(sum(dues))} d'échéances.",
        ),
        StressResult(
            f"Endettement total ≤ {p['max_debt_service_ratio']:.0%}",
            debt_ratio is not None and debt_ratio <= p["max_debt_service_ratio"],
            "Endettement indisponible." if debt_ratio is None else f"Endettement après financement : {debt_ratio:.0%} du revenu.",
        ),
    ]

    if profile.profile_type is ProfileType.SANS_EMPLOI:
        level = "NOT_ELIGIBLE"
    elif not schedule.feasible or not stress[3].passed:
        level = "UNAFFORDABLE"
    elif all(d <= c for d, c in zip(dues, capacities)) and all(s.passed for s in stress):
        level = "COMFORTABLE"
    else:
        level = "TIGHT"

    explanations = [
        f"Calendrier « {sc.label(profile.calendar_key)} » : capacité mensuelle de {_dt(min(capacities))} "
        f"à {_dt(max(capacities))} (DSCR {p['dscr_min']}).",
        (
            f"Échéancier saisonnier : de {_dt(min(dues))} à {_dt(max(dues))}, total {_dt(total)} "
            f"(identique à l'annuité de {_dt(annuity)} × {term_months}). Plancher {_dt(floor)}, jamais de mois à zéro."
            if seasonal
            else f"Saisonnalité faible : mensualité fixe de {_dt(annuity)} × {term_months} (total {_dt(total)})."
        ),
    ]
    if any(mc.one_off for mc in months):
        explanations.append("Dépenses ponctuelles intégrées : " + ", ".join(
            f"{mc.label} {_dt(mc.one_off)}" for mc in months if mc.one_off) + ".")
    if level == "NOT_ELIGIBLE":
        explanations.append("Aucun revenu admissible : parcours épargne d'abord, pas de crédit.")
    explanations.append("Simulation indicative : aucune offre ni décision de crédit.")

    return SeasonalAssessment(
        months=months,
        schedule=schedule,
        annuity=annuity,
        total_due=total,
        min_dscr=min_dscr,
        stress=stress,
        debt_ratio_after=debt_ratio,
        level=level,
        max_amount=0 if level == "NOT_ELIGIBLE" else max_seasonal_amount(capacities, term_months, annual_rate),
        favorable_start_months=favorable_start_months(profile, start.year),
        explanations=explanations,
    )
