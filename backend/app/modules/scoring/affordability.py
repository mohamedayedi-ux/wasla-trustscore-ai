"""Repayment-capacity engine (deterministic, integer millimes).

Answers: "if this person borrowed X DT over N months at rate r, could the
monthly installment be absorbed by observed cash flow, today and under stress?"
It informs a human reviewer; it never grants or refuses anything.

Rules (see backend/ml/scoring/SCORING_CRITERIA.md §13):
- Installment: constant annuity, rate/12 per month.
- Total debt-service ratio after the loan must stay <= 40 % of income.
- Comfortable if installment <= 50 % of available cash flow, tight if <= 100 %.
- Stress test: income -20 % (all outflows unchanged) must still cover the installment.
- Max affordable amount: largest principal whose installment respects both limits.
"""

from math import floor
from uuid import UUID

from app.shared.contracts import FinancialSummary

from .schemas import AffordabilityResult

VERSION = "affordability-v1"
MAX_DEBT_SERVICE_RATIO = 0.40
COMFORT_CASHFLOW_SHARE = 0.50
STRESS_INCOME_DROP = 0.20
CANDIDATE_TERMS = (3, 6, 9, 12, 18, 24, 36)


def installment(principal: int, months: int, annual_rate: float) -> int:
    """Constant monthly installment in millimes (rounded up: never understate)."""
    r = annual_rate / 12
    if r == 0:
        return -(-principal // months)
    value = principal * r / (1 - (1 + r) ** -months)
    return int(-(-value // 1))


def principal_for(payment: float, months: int, annual_rate: float) -> int:
    """Inverse annuity: largest principal (millimes) for a monthly payment."""
    if payment <= 0:
        return 0
    r = annual_rate / 12
    if r == 0:
        return floor(payment * months)
    return floor(payment * (1 - (1 + r) ** -months) / r)


def _monthly_limit(income: int, debt: int, cashflow: int) -> float:
    """Highest installment compatible with the DSR cap and the comfort buffer."""
    return min(MAX_DEBT_SERVICE_RATIO * income - debt, COMFORT_CASHFLOW_SHARE * cashflow)


def _dt(millimes: int | None) -> str:
    return "indisponible" if millimes is None else f"{millimes / 1000:,.0f} DT".replace(",", " ")


def assess(
    user_id: UUID,
    financial: FinancialSummary,
    requested: int,
    term_months: int,
    annual_rate: float,
) -> AffordabilityResult:
    pay = installment(requested, term_months, annual_rate)
    interest = pay * term_months - requested
    income = financial.monthly_income_millimes
    debt = financial.existing_monthly_debt_millimes
    business = financial.monthly_business_expenses_millimes
    personal = financial.monthly_personal_expenses_millimes

    base = dict(
        user_id=user_id,
        requested_funding_millimes=requested,
        term_months=term_months,
        annual_rate=annual_rate,
        monthly_installment_millimes=pay,
        total_interest_millimes=interest,
        model_version=VERSION,
        is_simulation=True,
        is_mock=financial.is_mock,
    )
    explanations = [
        f"Mensualité hypothétique : {_dt(pay)} sur {term_months} mois au taux annuel "
        f"de {annual_rate:.1%}, soit {_dt(interest)} d'intérêts au total.",
    ]

    if None in (income, debt, business, personal) or not income:
        explanations.append(
            "Capacité non évaluable : revenus, charges ou dettes inconnus. "
            "Aucune valeur n'est inventée."
        )
        return AffordabilityResult(
            **base,
            available_monthly_cashflow_millimes=None,
            installment_to_cashflow_ratio=None,
            debt_service_ratio_after=None,
            stressed_cashflow_millimes=None,
            passes_stress_test=None,
            max_affordable_amount_millimes=None,
            recommended_term_months=None,
            level="UNKNOWN",
            explanations=explanations,
        )

    cashflow = income - business - personal - debt
    stressed = cashflow - round(STRESS_INCOME_DROP * income)
    dsr_after = (debt + pay) / income
    share = pay / cashflow if cashflow > 0 else None

    if cashflow <= 0 or pay > cashflow or dsr_after > MAX_DEBT_SERVICE_RATIO:
        level = "UNAFFORDABLE"
    elif pay <= COMFORT_CASHFLOW_SHARE * cashflow:
        level = "COMFORTABLE"
    else:
        level = "TIGHT"

    limit = _monthly_limit(income, debt, cashflow)
    max_amount = principal_for(limit, term_months, annual_rate) if limit > 0 else 0
    recommended = next(
        (t for t in CANDIDATE_TERMS if installment(requested, t, annual_rate) <= limit),
        None,
    )

    explanations.append(
        f"Trésorerie disponible : {_dt(cashflow)} par mois"
        + (f" ; la mensualité en absorbe {share:.0%}." if share is not None else ".")
    )
    explanations.append(
        f"Endettement total après financement : {dsr_after:.0%} des revenus "
        f"(repère prudentiel {MAX_DEBT_SERVICE_RATIO:.0%})."
    )
    explanations.append(
        f"Stress test (revenus −{STRESS_INCOME_DROP:.0%}) : trésorerie {_dt(stressed)}, "
        + ("la mensualité reste couverte." if stressed >= pay else "la mensualité ne serait plus couverte.")
    )
    explanations.append(
        f"Montant maximal indicatif sur {term_months} mois : {_dt(max_amount)}."
        if max_amount > 0
        else "Aucun montant n'est compatible avec les repères de prudence."
    )
    if recommended is not None and recommended != term_months:
        explanations.append(f"Durée la plus courte respectant les repères : {recommended} mois.")
    explanations.append("Simulation indicative : aucune offre ni décision de crédit.")

    return AffordabilityResult(
        **base,
        available_monthly_cashflow_millimes=cashflow,
        installment_to_cashflow_ratio=None if share is None else round(share, 4),
        debt_service_ratio_after=round(dsr_after, 4),
        stressed_cashflow_millimes=stressed,
        passes_stress_test=stressed >= pay,
        max_affordable_amount_millimes=max_amount,
        recommended_term_months=recommended,
        level=level,
        explanations=explanations,
    )
