"""C4 — Socio-economic calendar (CONCEPTION.md §6).

Two layers, both expressed as 12 monthly multiplicative coefficients of mean 1 (Σ = 12):
1. Base seasonality per profile (Gregorian), fixed-date events already included
   (rentrée, été, soldes, harvests).
2. Moving Hijri events (Ramadan, Aïd el-Fitr, Aïd el-Adha): each effect is spread over the
   months it touches *pro rata of days*, then the year is renormalised so that Σ = 12.
   Seasonality moves money within the year; it never creates or removes it.

One-off expenses (sheep for Aïd el-Adha, school start per pupil) are real extra cash-outs in
millimes and are NOT renormalised.
"""

from __future__ import annotations

import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "config" / "seasonal.json"
SUM_TOLERANCE = 0.01
SIDES = ("income", "business", "household")


class CalendarConfigError(ValueError):
    """The seasonal configuration violates an invariant (e.g. Σ ≠ 12)."""


@lru_cache
def config() -> dict:
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    validate(data)
    return data


def params() -> dict:
    return config()["params"]


def validate(data: dict) -> None:
    """Fail loudly on any calendar whose 12 coefficients do not average to 1."""
    def check(name: str, values: list[float]) -> None:
        if len(values) != 12:
            raise CalendarConfigError(f"{name}: 12 monthly values required, got {len(values)}")
        if any(v < 0 for v in values):
            raise CalendarConfigError(f"{name}: negative coefficient")
        if abs(sum(values) - 12) > SUM_TOLERANCE:
            raise CalendarConfigError(f"{name}: Σ = {sum(values):.3f}, expected 12")

    for key, cal in data["calendars"].items():
        for side in SIDES:
            if side in cal:
                check(f"{key}.{side}", cal[side])
    check("household", data["household"]["values"])
    for year, events in data["hijri"].items():
        r = events["ramadan"]
        if date.fromisoformat(r["end"]) < date.fromisoformat(r["start"]):
            raise CalendarConfigError(f"hijri {year}: Ramadan ends before it starts")


def calendar_keys() -> list[str]:
    return list(config()["calendars"])


def label(key: str) -> str:
    return config()["calendars"][key]["label"]


@dataclass(frozen=True)
class EventWindow:
    event: str
    start: date
    end: date  # inclusive
    status: str  # "official" | "astronomical" | "fixed"


# --- Arithmetic (tabular) Islamic calendar, used only for years absent from the config ---
# Accuracy ±1–2 days versus the Mufti's announcement (moon sighting). Status "computed".


def _gregorian_from_jdn(jdn: int) -> date:
    return date.fromordinal(jdn - 1721425)


def _hijri_to_gregorian(h_year: int, h_month: int, h_day: int) -> date:
    jdn = (
        h_day
        + -(-59 * (h_month - 1) // 2)  # ceil(29.5 × (month − 1))
        + (h_year - 1) * 354
        + (3 + 11 * h_year) // 30
        + 1948440
        - 1
    )
    return _gregorian_from_jdn(jdn)


def computed_hijri(year: int) -> dict[str, EventWindow]:
    """Ramadan, Aïd el-Fitr and Aïd el-Adha whose start falls in Gregorian `year`."""
    out: dict[str, EventWindow] = {}
    approx = int((year - 622) * 33 / 32)  # Hijri year near the start of `year`
    for h in range(approx - 1, approx + 3):
        ramadan_start = _hijri_to_gregorian(h, 9, 1)
        fitr = _hijri_to_gregorian(h, 10, 1)
        adha = _hijri_to_gregorian(h, 12, 10)
        if ramadan_start.year == year and "ramadan" not in out:
            out["ramadan"] = EventWindow("ramadan", ramadan_start, fitr - timedelta(days=1), "computed")
            out["aid_fitr"] = EventWindow("aid_fitr", fitr, fitr, "computed")
        if adha.year == year and "aid_adha" not in out:
            out["aid_adha"] = EventWindow("aid_adha", adha, adha, "computed")
    return out


def hijri_windows(year: int) -> dict[str, EventWindow]:
    """Ramadan and the two Aïds for a Gregorian year.

    Configured dates (official Mufti announcements or astronomical forecasts) take priority;
    other years use the arithmetic Islamic calendar (status "computed", ±2 days).
    """
    events = config()["hijri"].get(str(year))
    if events is None:
        return computed_hijri(year)
    r = events["ramadan"]
    out = {
        "ramadan": EventWindow("ramadan", date.fromisoformat(r["start"]), date.fromisoformat(r["end"]), r["status"]),
    }
    for name in ("aid_fitr", "aid_adha"):
        d = date.fromisoformat(events[name]["date"])
        out[name] = EventWindow(name, d, d, events[name]["status"])
    return out


def _effect_span(effect: dict, windows: dict[str, EventWindow]) -> tuple[date, date] | None:
    window = windows.get(effect["event"])
    if window is None:
        return None
    if effect["window"] == "during":
        return window.start, window.end
    if effect["window"] == "before":
        return window.start - timedelta(days=effect["days"]), window.start - timedelta(days=1)
    raise CalendarConfigError(f"unknown effect window {effect['window']}")


def month_day_shares(start: date, end: date, year: int) -> list[float]:
    """Share of each month of `year` covered by [start, end] (days covered / days in month)."""
    shares = []
    for month in range(1, 13):
        first = date(year, month, 1)
        last = date(year, month, monthrange(year, month)[1])
        lo, hi = max(first, start), min(last, end)
        covered = (hi - lo).days + 1 if hi >= lo else 0
        shares.append(covered / monthrange(year, month)[1])
    return shares


def _renormalise(values: list[float]) -> list[float]:
    total = sum(values)
    return [v * 12 / total for v in values]


def _applies(effect: dict, key: str) -> bool:
    return "*" in effect["applies_to"] or key in effect["applies_to"]


@dataclass(frozen=True)
class YearCalendar:
    key: str
    year: int
    income: list[float]
    business: list[float]
    household: list[float]
    hijri_configured: bool


@lru_cache
def year_calendar(key: str, year: int) -> YearCalendar:
    """Base coefficients of `key` combined with the Hijri layer of `year`, Σ = 12 per side."""
    data = config()
    cal = data["calendars"][key]
    base = {
        "income": list(cal["income"]),
        "business": list(cal["business"]),
        "household": list(cal.get("household", data["household"]["values"])),
    }
    windows = hijri_windows(year)
    for effect in data["hijri_effects"]:
        side = effect["side"]
        if not _applies(effect, key) or side not in base:
            continue
        span = _effect_span(effect, windows)
        if span is None:
            continue
        shares = month_day_shares(span[0], span[1], year)
        base[side] = [v * (1 + (effect["multiplier"] - 1) * s) for v, s in zip(base[side], shares)]
    return YearCalendar(
        key=key,
        year=year,
        income=_renormalise(base["income"]),
        business=_renormalise(base["business"]),
        household=_renormalise(base["household"]),
        hijri_configured=bool(windows),
    )


def one_off_expenses(
    year: int,
    plans_sheep_purchase: bool = False,
    pupils: int = 0,
) -> list[int]:
    """Extra cash-outs per month (millimes): Aïd el-Adha sheep, school start per pupil."""
    data = config()["one_off_expenses"]
    out = [0] * 12
    windows = hijri_windows(year)
    if plans_sheep_purchase and "aid_adha" in windows:
        out[windows["aid_adha"].start.month - 1] += data["aid_adha_sheep_millimes"]
    if pupils > 0:
        out[8] += pupils * data["school_start_per_pupil_millimes"]  # September
    return out


def coefficients_for_month(key: str, year: int, month: int) -> tuple[float, float, float]:
    cal = year_calendar(key, year)
    return cal.income[month - 1], cal.business[month - 1], cal.household[month - 1]
