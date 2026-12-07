"""C1 — Client profile (CONCEPTION.md §4).

The profile only selects the calendars, the admissible income and the adapted path.
It NEVER gives or removes score points (principle P7).

Source: the free-text `BusinessProfile.sector` (editable by the client), normalised through
`sector_aliases`, then confirmed against observed flows from FinancialSummary.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from enum import Enum

from app.shared.contracts import FinancialSummary

from . import seasonal_calendar as sc


class ProfileType(str, Enum):
    MICRO_ENTREPRENEUR = "MICRO_ENTREPRENEUR"
    SALARIE = "SALARIE"
    ETUDIANT = "ETUDIANT"
    SANS_EMPLOI = "SANS_EMPLOI"


PROFILE_LABELS = {
    ProfileType.MICRO_ENTREPRENEUR: "Micro-entrepreneur",
    ProfileType.SALARIE: "Salarié",
    ProfileType.ETUDIANT: "Étudiant",
    ProfileType.SANS_EMPLOI: "Sans emploi",
}
DEFAULT_OCCUPATION = "commerce_general"
# Observed-flow thresholds used to confirm a declared profile.
MIN_TX_PER_MONTH_FOR_ACTIVITY = 2
SALARY_MIN_STABILITY = 0.6


@dataclass(frozen=True)
class ClientProfile:
    profile_type: ProfileType
    occupation: str | None  # calendar key for micro-entrepreneurs
    declared_sector: str | None
    calendar_key: str
    mismatch_reasons: list[str] = field(default_factory=list)
    switched_from: ProfileType | None = None

    @property
    def label(self) -> str:
        base = PROFILE_LABELS[self.profile_type]
        return f"{base} — {sc.label(self.occupation)}" if self.occupation else base

    @property
    def admissible_income(self) -> bool:
        """Social transfers or no income never count as repayment capacity (P8)."""
        return self.profile_type is not ProfileType.SANS_EMPLOI


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(text.lower().replace("_", " ").split())


def resolve_sector(sector: str | None) -> tuple[ProfileType | None, str | None]:
    """Map free text to (profile type, occupation calendar). Unknown text -> (None, None)."""
    if not sector:
        return None, None
    norm = _normalise(sector)
    aliases = sc.config()["sector_aliases"]
    target = aliases.get(norm)
    if target is None:
        # Longest alias contained in the text ("artisane potière" -> "artisane").
        hits = sorted((a for a in aliases if a in norm), key=len, reverse=True)
        target = aliases[hits[0]] if hits else None
    if target is None:
        return None, None
    if target in ProfileType.__members__:
        return ProfileType(target), None
    return ProfileType.MICRO_ENTREPRENEUR, target


def _has_activity(fs: FinancialSummary) -> bool:
    return bool(fs.monthly_income_millimes) and fs.transaction_count >= MIN_TX_PER_MONTH_FOR_ACTIVITY * fs.period_months


def detect_profile(financial: FinancialSummary, sector: str | None) -> ClientProfile:
    """Declared profile, confirmed (or corrected) by observed flows."""
    declared_type, occupation = resolve_sector(sector)
    reasons: list[str] = []
    switched_from = None

    if declared_type is None:
        # Nothing usable declared: infer from flows, never invent an occupation.
        declared_type = ProfileType.MICRO_ENTREPRENEUR if _has_activity(financial) else ProfileType.SANS_EMPLOI
        if sector:
            reasons.append(f"Secteur « {sector} » non reconnu : profil déduit des flux.")

    profile_type = declared_type
    if declared_type is ProfileType.SANS_EMPLOI and _has_activity(financial):
        switched_from, profile_type = declared_type, ProfileType.MICRO_ENTREPRENEUR
        reasons.append("Activité régulière détectée : bascule vers le profil micro-entrepreneur.")
    elif declared_type is ProfileType.SALARIE and (
        financial.income_stability is not None and financial.income_stability < SALARY_MIN_STABILITY
    ):
        reasons.append("Revenus trop irréguliers pour un salaire : profil à confirmer.")
    elif declared_type is ProfileType.MICRO_ENTREPRENEUR and not financial.monthly_income_millimes:
        reasons.append("Aucun revenu d'activité observé pour un micro-entrepreneur.")

    if profile_type is ProfileType.MICRO_ENTREPRENEUR:
        occupation = occupation or DEFAULT_OCCUPATION
        calendar_key = occupation
    else:
        occupation = None
        calendar_key = {
            ProfileType.SALARIE: "salarie",
            ProfileType.ETUDIANT: "etudiant",
            ProfileType.SANS_EMPLOI: "sans_emploi",
        }[profile_type]

    return ClientProfile(
        profile_type=profile_type,
        occupation=occupation,
        declared_sector=sector,
        calendar_key=calendar_key,
        mismatch_reasons=reasons,
        switched_from=switched_from,
    )
