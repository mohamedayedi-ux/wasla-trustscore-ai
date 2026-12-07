"""C6 — Event engine: profile-specific triggers (CONCEPTION.md §8).

Each Tunisian event links beneficiary occupations and burdened profiles to an action fired
at a date relative to the event. Golden rule: a trigger opens a window or a protection;
it NEVER gives score points and NEVER grants anything (P1, P2, P4).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from . import seasonal_calendar as sc
from .profiles import ClientProfile, ProfileType

FINANCING_WINDOW = "FINANCING_WINDOW"
PROTECTION_ALERT = "PROTECTION_ALERT"
SAVINGS_NUDGE = "SAVINGS_NUDGE"
ADAPTED_PRODUCT = "ADAPTED_PRODUCT"
POST_EVENT_WATCH = "POST_EVENT_WATCH"


@dataclass(frozen=True)
class Occurrence:
    key: str
    label: str
    start: date
    end: date
    status: str  # official | astronomical | fixed | estimated


@dataclass(frozen=True)
class Trigger:
    event: str
    event_label: str
    action: str
    start: date
    end: date
    event_start: date
    message: str
    status: str

    def active_on(self, day: date) -> bool:
        return self.start <= day <= self.end


def _md(year: int, mmdd: str) -> date:
    month, day = (int(x) for x in mmdd.split("-"))
    return date(year, month, day)


def occurrences(year: int) -> list[Occurrence]:
    """All configured events whose start falls in `year`."""
    out: list[Occurrence] = []
    hijri = sc.hijri_windows(year)
    for key, ev in sc.config()["events"].items():
        if ev["kind"] == "hijri":
            w = hijri.get(key)
            if w:
                out.append(Occurrence(key, ev["label"], w.start, w.end, w.status))
        elif ev["kind"] == "fixed":
            start = _md(year, ev["start"])
            end = _md(year, ev["end"])
            if end < start:  # crosses the new year (olives, grippe)
                end = _md(year + 1, ev["end"])
            out.append(Occurrence(key, ev["label"], start, end, "fixed"))
        elif ev["kind"] == "dated":
            iso = ev["dates"].get(str(year))
            if iso:
                start = date.fromisoformat(iso)
                out.append(Occurrence(key, ev["label"], start, start + timedelta(days=ev["duration_days"] - 1), "estimated"))
    return out


def _financing_window(ev: dict, occ: Occurrence) -> tuple[date, date]:
    if "window" in ev:
        start = _md(occ.start.year, ev["window"][0])
        end = _md(occ.start.year, ev["window"][1])
        if start > occ.start:  # window belongs to the previous year (e.g. Oct for a Dec event)
            start, end = start.replace(year=start.year - 1), end.replace(year=end.year - 1)
        return start, end
    return occ.start - timedelta(days=ev["lead_days"]), occ.start - timedelta(days=1)


def _is_burdened(ev: dict, profile: ClientProfile) -> bool:
    if ev["kind"] == "hijri":
        # Household side: every profile that does not earn from the event.
        return profile.occupation not in ev["beneficiaries"]
    return profile.profile_type.value in ev.get("burdened_profiles", [])


def _adapted_product_message(event_key: str, profile: ClientProfile) -> str | None:
    if profile.profile_type is ProfileType.SALARIE and event_key in ("ramadan", "rentree"):
        return "Avance d'événement plafonnée, remboursée sur les 3 salaires suivants (DSCR ≥ 1,25)."
    if profile.profile_type is ProfileType.ETUDIANT and event_key == "rentree":
        return "Avance sur bourse : au plus 50 % de la tranche attendue, prélevée à son arrivée."
    return None


def triggers_for(profile: ClientProfile, today: date, horizon_days: int | None = None) -> list[Trigger]:
    """Triggers active today or starting within the horizon, sorted by start date."""
    p = sc.params()
    horizon = today + timedelta(days=horizon_days or p["event_horizon_days"])
    out: list[Trigger] = []
    for year in (today.year - 1, today.year, today.year + 1):
        for occ in occurrences(year):
            ev = sc.config()["events"][occ.key]
            candidates: list[Trigger] = []
            if profile.occupation in ev["beneficiaries"]:
                start, end = _financing_window(ev, occ)
                candidates.append(Trigger(
                    occ.key, occ.label, FINANCING_WINDOW, start, end, occ.start,
                    f"{occ.label} ({occ.start:%d/%m/%Y}) : fenêtre favorable pour financer votre activité "
                    "(stock, matières, cheptel) avant le pic.",
                    occ.status,
                ))
            elif _is_burdened(ev, profile):
                actions = ev.get("burdened_actions", [])
                if SAVINGS_NUDGE in actions:
                    candidates.append(Trigger(
                        occ.key, occ.label, SAVINGS_NUDGE,
                        occ.start - timedelta(days=p["savings_nudge_days"]), occ.start - timedelta(days=15), occ.start,
                        f"{occ.label} approche : mettre de côté un petit montant chaque mois évite d'emprunter.",
                        occ.status,
                    ))
                if PROTECTION_ALERT in actions:
                    candidates.append(Trigger(
                        occ.key, occ.label, PROTECTION_ALERT, occ.start - timedelta(days=14), occ.end, occ.start,
                        f"Période de dépenses élevées ({occ.label}) : aucune promotion du crédit de consommation.",
                        occ.status,
                    ))
                product = _adapted_product_message(occ.key, profile)
                if ADAPTED_PRODUCT in actions and product:
                    candidates.append(Trigger(
                        occ.key, occ.label, ADAPTED_PRODUCT, occ.start - timedelta(days=14), occ.end, occ.start,
                        product, occ.status,
                    ))
                if POST_EVENT_WATCH in actions:
                    candidates.append(Trigger(
                        occ.key, occ.label, POST_EVENT_WATCH,
                        occ.end + timedelta(days=1), occ.end + timedelta(days=p["post_event_watch_days"]), occ.start,
                        f"Après {occ.label} : surveillance renforcée des remboursements (risque de défaut accru).",
                        occ.status,
                    ))
            out += [t for t in candidates if t.end >= today and t.start <= horizon]
    return sorted(out, key=lambda t: (t.start, t.event, t.action))


def is_ramadan(day: date) -> bool:
    w = sc.hijri_windows(day.year).get("ramadan")
    return bool(w and w.start <= day <= w.end)
