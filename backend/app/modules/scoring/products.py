"""C7 — Adapted products per profile (CONCEPTION.md §9).

A need is answered with an adapted, capped product — never with more score (P4).
Every cap is the minimum of the ladder step and of a capacity rule (DSCR 1.25).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.shared.contracts import FinancialSummary

from . import seasonal_capacity as cap
from .behaviour import BehaviourSummary
from .events import ADAPTED_PRODUCT, Trigger
from .profiles import ClientProfile, ProfileType

# Bourse paid by instalments: one tranche ≈ 3 months of the observed monthly income (hypothesis).
BOURSE_TRANCHE_MONTHS = 3
BOURSE_ADVANCE_SHARE = 0.5
EVENT_ADVANCE_MONTHS = 3


@dataclass
class ProductOffer:
    code: str
    label: str
    eligible: bool
    cap_millimes: int | None
    repayment: str
    reasons: list[str] = field(default_factory=list)


def _dt(m: int | None) -> str:
    return "indisponible" if m is None else f"{m / 1000:,.0f} DT".replace(",", " ")


def event_advance_cap(financial: FinancialSummary, profile: ClientProfile, first_month: date) -> int | None:
    """Advance A repaid in 3 equal parts: A/3 ≤ capacity of each of the 3 following months."""
    months = cap.project(financial, profile, first_month.year, first_month.month, EVENT_ADVANCE_MONTHS)
    if months is None:
        return None
    return EVENT_ADVANCE_MONTHS * min(m.capacity for m in months) // 1000 * 1000


def recommend(
    financial: FinancialSummary,
    profile: ClientProfile,
    behaviour: BehaviourSummary,
    assessment: cap.SeasonalAssessment | None,
    triggers: list[Trigger],
    today: date,
) -> list[ProductOffer]:
    ladder = behaviour.current_cap
    capacity_cap = assessment.max_amount if assessment else None
    offers: list[ProductOffer] = []

    def capped(*values: int | None) -> int | None:
        known = [v for v in values if v is not None]
        return min(known) if known else None

    if profile.profile_type is ProfileType.MICRO_ENTREPRENEUR:
        amount = capped(ladder, capacity_cap)
        offers.append(ProductOffer(
            "SEASONAL_CREDIT", "Crédit saisonnier productif",
            eligible=bool(amount) and assessment is not None and assessment.level != "UNAFFORDABLE",
            cap_millimes=amount,
            repayment="Échéancier saisonnier : fort en haute saison, plancher en basse saison.",
            reasons=[f"Plafond = min(palier {_dt(ladder)}, capacité saisonnière {_dt(capacity_cap)})."],
        ))
    elif profile.profile_type is ProfileType.SALARIE:
        amount = capped(ladder, capacity_cap)
        offers.append(ProductOffer(
            "CLASSIC_LIGHT_CREDIT", "Crédit classique allégé",
            eligible=bool(amount) and assessment is not None and assessment.level != "UNAFFORDABLE",
            cap_millimes=amount,
            repayment="Mensualités réduites aux mois chargés (rentrée, fêtes), compensées les mois légers.",
            reasons=[f"Plafond = min(palier {_dt(ladder)}, capacité mensuelle {_dt(capacity_cap)})."],
        ))
        adapted = [t for t in triggers if t.action == ADAPTED_PRODUCT]
        if adapted:
            t = adapted[0]
            first = date(t.end.year + (t.end.month // 12), t.end.month % 12 + 1, 1)
            advance = event_advance_cap(financial, profile, first)
            amount = capped(ladder, advance)
            offers.append(ProductOffer(
                "EVENT_ADVANCE", f"Avance {t.event_label}",
                eligible=bool(amount),
                cap_millimes=amount,
                repayment=f"3 prélèvements sur les salaires à partir de {first:%m/%Y}.",
                reasons=[f"DSCR ≥ 1,25 sur les 3 mois qui suivent {t.event_label} : au plus {_dt(advance)}."],
            ))
    elif profile.profile_type is ProfileType.ETUDIANT:
        income = financial.monthly_income_millimes
        tranche = None if not income else income * BOURSE_TRANCHE_MONTHS
        advance = None if tranche is None else int(tranche * BOURSE_ADVANCE_SHARE) // 1000 * 1000
        amount = capped(ladder, advance)
        offers.append(ProductOffer(
            "BOURSE_ADVANCE", "Avance sur bourse",
            eligible=bool(amount),
            cap_millimes=amount,
            repayment="Prélèvement automatique à l'arrivée de la tranche de bourse.",
            reasons=[f"≤ 50 % de la tranche estimée ({_dt(tranche)}) et ≤ palier étudiant {_dt(ladder)}."],
        ))

    offers.append(ProductOffer(
        "SAVINGS_FIRST", "Épargne d'abord",
        eligible=True,
        cap_millimes=None,
        repayment="Objectif d'épargne lié au prochain événement ou au palier suivant.",
        reasons=(
            ["Aucun revenu admissible : seul parcours proposé (prêt responsable)."]
            if profile.profile_type is ProfileType.SANS_EMPLOI
            else ["Alternative au crédit, toujours proposée."]
        ),
    ))
    return offers
