"""E1 — calendar invariants (CONCEPTION.md T1, T2)."""

import copy
from datetime import date

import pytest

from app.modules.scoring import seasonal_calendar as sc


def test_config_loads_and_every_base_calendar_sums_to_12():
    data = sc.config()
    for key, cal in data["calendars"].items():
        for side in sc.SIDES:
            if side in cal:
                assert sum(cal[side]) == pytest.approx(12, abs=sc.SUM_TOLERANCE), (key, side)
    assert sum(data["household"]["values"]) == pytest.approx(12, abs=sc.SUM_TOLERANCE)


@pytest.mark.parametrize("year", [2026, 2027, 2028, 2030])
@pytest.mark.parametrize("key", sc.calendar_keys())
def test_t1_year_calendars_sum_to_12_after_hijri_layer(key, year):
    cal = sc.year_calendar(key, year)
    for side in (cal.income, cal.business, cal.household):
        assert sum(side) == pytest.approx(12, abs=1e-9)
        assert all(v >= 0 for v in side)


def test_invalid_calendar_is_rejected():
    bad = copy.deepcopy(sc.config())
    bad["calendars"]["sante"]["income"][0] += 0.5
    with pytest.raises(sc.CalendarConfigError):
        sc.validate(bad)


def test_t2_event_spanning_two_months_is_split_pro_rata():
    # Ramadan 2026: 18 Feb -> 19 Mar = 11 days of February (28) + 19 days of March (31).
    shares = sc.month_day_shares(date(2026, 2, 18), date(2026, 3, 19), 2026)
    assert shares[1] == pytest.approx(11 / 28)
    assert shares[2] == pytest.approx(19 / 31)
    assert sum(1 for s in shares if s) == 2


def test_ramadan_raises_household_spending_in_ramadan_months_only():
    cal = sc.year_calendar("salarie", 2026)
    base = sc.config()["household"]["values"]
    # February and March gain weight relative to the base; the year stays balanced.
    assert cal.household[1] / base[1] > cal.household[5] / base[5]
    assert cal.household[2] / base[2] > cal.household[5] / base[5]


def test_hijri_layer_moves_with_the_year():
    # Ramadan is in Feb-Mar 2026 but Jan-Feb 2028: the pastry calendar peak moves.
    peak_2026 = max(range(12), key=lambda m: sc.year_calendar("alimentation_patisserie", 2026).income[m])
    peak_2028 = max(range(12), key=lambda m: sc.year_calendar("alimentation_patisserie", 2028).income[m])
    assert peak_2026 in (1, 2) and peak_2028 in (0, 1)
    assert peak_2026 != peak_2028 or sc.year_calendar("alimentation_patisserie", 2026).income != sc.year_calendar("alimentation_patisserie", 2028).income


def test_livestock_concentrates_around_aid_adha():
    cal = sc.year_calendar("elevage_ovin", 2026)  # Aïd el-Adha: 27 May 2026 (official)
    window = sc.month_day_shares(date(2026, 4, 15), date(2026, 5, 26), 2026)
    share_in_window = sum(c * w for c, w in zip(cal.income, window)) / 12
    assert 0.40 <= share_in_window <= 0.60


def test_unconfigured_year_uses_computed_hijri_dates():
    cal = sc.year_calendar("salarie", 2030)
    assert cal.hijri_configured is True
    w = sc.hijri_windows(2030)
    assert {v.status for v in w.values()} == {"computed"}
    assert w["ramadan"].start.month == 1  # Ramadan 1451 ≈ January 2030
    assert sum(cal.household) == pytest.approx(12, abs=1e-9)


@pytest.mark.parametrize("year", [2024, 2025, 2026, 2027, 2028])
def test_arithmetic_calendar_matches_announced_dates_within_one_day(year):
    computed, configured = sc.computed_hijri(year), sc.hijri_windows(year)
    for event in ("ramadan", "aid_fitr", "aid_adha"):
        assert abs((computed[event].start - configured[event].start).days) <= 1, (year, event)


def test_configured_dates_take_priority_over_computation():
    assert sc.hijri_windows(2026)["aid_adha"].start == date(2026, 5, 27)
    assert sc.hijri_windows(2026)["aid_adha"].status == "official"
    assert sc.hijri_windows(2025)["aid_fitr"].start == date(2025, 3, 31)  # Mufti, not the 30th


def test_hijri_events_drift_about_eleven_days_per_year():
    starts = [sc.hijri_windows(y)["ramadan"].start for y in (2031, 2032, 2033)]
    gaps = [(b - a).days for a, b in zip(starts, starts[1:])]
    assert all(353 <= g <= 356 for g in gaps)


def test_one_off_expenses():
    out = sc.one_off_expenses(2026, plans_sheep_purchase=True, pupils=2)
    assert out[4] == 1_500_000  # May 2026 (Aïd el-Adha 27 May)
    assert out[8] == 800_000  # September, 2 pupils x 400 DT
    assert sum(out) == 2_300_000
    computed = sc.one_off_expenses(2030, plans_sheep_purchase=True)
    assert computed[3] == 1_500_000  # Aïd el-Adha ≈ 14 April 2030 (computed)


def test_official_status_is_tracked():
    assert sc.hijri_windows(2026)["aid_adha"].status == "official"
    assert sc.hijri_windows(2026)["aid_adha"].start == date(2026, 5, 27)
