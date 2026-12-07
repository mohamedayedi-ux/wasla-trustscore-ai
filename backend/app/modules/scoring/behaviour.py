"""C8 — Behavioural score and progressive credit ladder (CONCEPTION.md §10).

Exposure (EAD) is limited while information is thin: lend little, observe, then lend more
("dynamic incentives" of microfinance). Default = 30 days past due or more (PAR30).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import seasonal_calendar as sc
from .profiles import ClientProfile, ProfileType


@dataclass(frozen=True)
class Installment:
    due: date
    paid: date | None
    amount: int  # millimes

    def days_past_due(self, today: date) -> int:
        end = self.paid or today
        return max(0, (end - self.due).days) if (self.paid or self.due < today) else 0


@dataclass(frozen=True)
class LoanHistory:
    loan_id: str
    principal: int
    opened: date
    installments: list[Installment]

    def repaid(self) -> bool:
        return bool(self.installments) and all(i.paid for i in self.installments)


RECENT_DAYS = 365
MIN_INSTALLMENTS_FOR_REGULARITY = 3


@dataclass
class BehaviourSummary:
    installments_due: int
    on_time_ratio: float | None
    max_days_past_due: int
    late_over_tolerance: int
    defaulted: bool
    level: int
    current_cap: int
    next_cap: int | None
    history_available: bool
    reasons: list[str] = field(default_factory=list)
    recent_default: bool = False
    recent_late: int = 0
    repayment_regularity: float | None = None  # share of installments paid within tolerance
    is_mock: bool = True


def ladder_for(profile: ClientProfile) -> list[int]:
    p = sc.params()
    steps = p["student_ladder_dt"] if profile.profile_type is ProfileType.ETUDIANT else p["ladder_dt"]
    return [dt * 1000 for dt in steps]


def summarise(
    history: list[LoanHistory], profile: ClientProfile, today: date, is_mock: bool = True
) -> BehaviourSummary:
    p = sc.params()
    tolerance, default_days = p["ladder_tolerance_days"], p["default_days"]
    ladder = ladder_for(profile)
    due = [i for loan in history for i in loan.installments if i.due <= today]
    dpd = [i.days_past_due(today) for i in due]
    level, reasons = 0, []
    for loan in sorted(history, key=lambda l: l.opened):
        loan_dpd = [i.days_past_due(today) for i in loan.installments if i.due <= today]
        if loan_dpd and max(loan_dpd) >= default_days:
            if level > 0:
                reasons.append(f"Retard de {max(loan_dpd)} jours sur {loan.loan_id} : palier abaissé.")
            level = max(0, level - 1)
        elif loan.repaid() and (not loan_dpd or max(loan_dpd) <= tolerance):
            if level < len(ladder) - 1:
                reasons.append(f"Prêt {loan.loan_id} soldé sans retard de plus de {tolerance} jours : palier suivant.")
            level = min(len(ladder) - 1, level + 1)
    recent = [i.days_past_due(today) for i in due if (today - i.due).days <= RECENT_DAYS]
    return BehaviourSummary(
        installments_due=len(due),
        on_time_ratio=None if not due else round(sum(d == 0 for d in dpd) / len(due), 4),
        max_days_past_due=max(dpd, default=0),
        late_over_tolerance=sum(d > tolerance for d in dpd),
        defaulted=any(d >= default_days for d in dpd),
        level=level,
        current_cap=ladder[level],
        next_cap=ladder[level + 1] if level + 1 < len(ladder) else None,
        history_available=bool(history),
        reasons=reasons or (["Aucun historique de remboursement : premier palier."] if not history else []),
        recent_default=any(d >= default_days for d in recent),
        recent_late=sum(d > tolerance for d in recent),
        repayment_regularity=(
            round(sum(d <= tolerance for d in dpd) / len(dpd), 4)
            if len(dpd) >= MIN_INSTALLMENTS_FOR_REGULARITY
            else None
        ),
        is_mock=is_mock,
    )


def blended_regularity(wallet_regularity: float | None, summary: BehaviourSummary) -> float | None:
    """Payment regularity fed by real repayments (CONCEPTION §10): 50 % wallet, 50 % loans.

    Without enough repayment history the wallet value is kept; the reverse also holds.
    """
    history = summary.repayment_regularity
    if history is None:
        return wallet_regularity
    if wallet_regularity is None:
        return history
    return round(0.5 * wallet_regularity + 0.5 * history, 4)


def _parse(loans: list[dict]) -> list[LoanHistory]:
    """Contract RepaymentHistory (HANDOFF §6): dates ISO 8601, amounts in millimes."""
    out = []
    for loan in loans:
        out.append(LoanHistory(
            loan_id=str(loan["loan_id"]),
            principal=int(loan["principal_millimes"]),
            opened=date.fromisoformat(loan["opened_on"]),
            installments=[
                Installment(
                    due=date.fromisoformat(i["due_on"]),
                    paid=date.fromisoformat(i["paid_on"]) if i.get("paid_on") else None,
                    amount=int(i["amount_millimes"]),
                )
                for i in loan["installments"]
            ],
        ))
    return out


def load_history(user_id) -> tuple[list[LoanHistory], bool]:
    """(history, is_mock). Real source = module_gateway.get_repayment_history once OrderFund
    exposes it; until then the module's simulated history. A real error is never replaced by
    the simulation (it propagates)."""
    from app.integrations import module_gateway as gateway

    real = getattr(gateway, "get_repayment_history", None)
    if real is not None:
        payload = real(user_id)
        return _parse(payload["loans"]), bool(payload.get("is_mock", False))
    from .mocks import get_repayment_history

    return get_repayment_history(user_id), True
