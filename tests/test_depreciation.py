from datetime import date
from decimal import Decimal

import pytest

from tabula_rasa.depreciation import DepreciationError, straight_line_schedule


def test_quarterly_schedule_preserves_anchor_and_true_up() -> None:
    schedule = straight_line_schedule("100.00", "0", date(2026, 1, 31), 3)

    assert [item.scheduled_date for item in schedule] == [
        date(2026, 1, 31),
        date(2026, 4, 30),
        date(2026, 7, 31),
    ]
    assert [item.depreciation_amount for item in schedule] == [
        Decimal("33.33"),
        Decimal("33.33"),
        Decimal("33.34"),
    ]
    assert schedule[-1].cumulative_depreciation == Decimal("100.00")
    assert schedule[-1].remaining_book_value == Decimal("0.00")


def test_past_override_rebalances_future_quarters() -> None:
    schedule = straight_line_schedule(
        "110.00",
        "10.00",
        date(2025, 1, 15),
        4,
        overrides={2: {"amount": "10", "reason": "Prior schedule"}},
    )

    assert [item.depreciation_amount for item in schedule] == [
        Decimal("25.00"),
        Decimal("10.00"),
        Decimal("32.50"),
        Decimal("32.50"),
    ]
    assert schedule[1].is_override is True
    assert schedule[1].override_reason == "Prior schedule"
    assert schedule[-1].remaining_book_value == Decimal("10.00")


def test_later_override_preserves_all_earlier_schedule_results() -> None:
    schedule = straight_line_schedule(
        "100.00",
        "0.00",
        date(2025, 1, 15),
        4,
        overrides={
            1: {"amount": "10", "reason": "Opening balance"},
            3: {"amount": "10", "reason": "Corrected third quarter"},
        },
    )

    assert [item.depreciation_amount for item in schedule] == [
        Decimal("10.00"),
        Decimal("30.00"),
        Decimal("10.00"),
        Decimal("50.00"),
    ]
    assert schedule[-1].remaining_book_value == Decimal("0.00")


def test_retirement_stops_future_quarters_without_writeoff() -> None:
    schedule = straight_line_schedule(
        "100.00",
        "0.00",
        date(2026, 1, 1),
        4,
        retired_date=date(2026, 4, 1),
    )

    assert len(schedule) == 2
    assert schedule[-1].remaining_book_value == Decimal("50.00")


def test_full_life_overrides_must_reconcile_to_basis() -> None:
    with pytest.raises(DepreciationError, match="must total"):
        straight_line_schedule(
            "100",
            "0",
            date(2025, 1, 1),
            2,
            overrides={
                1: {"amount": "10", "reason": "Imported"},
                2: {"amount": "10", "reason": "Imported"},
            },
        )


@pytest.mark.parametrize(
    ("cost", "salvage", "quarters", "message"),
    [
        ("0", "0", 4, "greater than"),
        ("100", "100", 4, "less than cost"),
        ("100", "0", 0, "positive whole number"),
    ],
)
def test_invalid_schedule_terms_are_rejected(
    cost: str, salvage: str, quarters: int, message: str
) -> None:
    with pytest.raises(DepreciationError, match=message):
        straight_line_schedule(cost, salvage, date(2026, 1, 1), quarters)


@pytest.mark.parametrize(("convention", "service", "first", "final"), [
    ("mid_month", date(2024, 2, 24), "875", "125"),
    ("actual", date(2024, 4, 1), "750", "250"),
])
def test_annual_tax_schedule_rounds_each_year_and_reconciles_final_cents(convention, service, first, final):
    from tabula_rasa.annual_depreciation import annual_schedule

    periods = annual_schedule("3000.49", "0.49", service, "3", convention, {}, rounding="dollars")
    assert [p.generated_amount for p in periods] == list(map(Decimal, [first, "1000", "1000", final]))
    assert all(not p.is_short_year for p in periods)
    assert periods[0].tax_year_start == date(2024, 1, 1)
    assert periods[-1].remaining_book_value == Decimal("0.49")
    assert periods[-1].cumulative_depreciation == 3000


def test_explicit_short_tax_year_and_fractional_life():
    from tabula_rasa.annual_depreciation import annual_schedule

    start = date(2024, 3, 15)
    periods = annual_schedule("1800", "0", start, "1.5", "half_year", {start: date(2024, 12, 31)})
    assert [p.generated_amount for p in periods] == [500, 1200, 100]
    assert [p.is_short_year for p in periods] == [True, False, False]
    assert [p.remaining_book_value for p in periods] == [1300, 100, 0]
    assert annual_schedule("1800", "0", start, "1.5", "half_year", {})[0].generated_amount == 600


def test_annual_rounding_and_invalid_periods():
    from tabula_rasa.annual_depreciation import annual_schedule, short_years

    service = date(2024, 1, 1)
    periods = annual_schedule("201", "0", service, "2", "actual", {}, rounding="dollars")
    assert [p.generated_amount for p in periods] == [101, 100]
    with pytest.raises(DepreciationError, match="shorter"):
        short_years([{"start": "2024-01-01", "end": "2024-12-31"}])
    with pytest.raises(DepreciationError, match="immediately"):
        annual_schedule("201", "0", service, "2", "actual", {date(2025, 2, 1): date(2025, 5, 1)})
    with pytest.raises(DepreciationError, match="remaining"):
        annual_schedule("201", "0", service, "2", "actual", {}, overrides={2: {"amount": "200", "reason": "Test"}})


@pytest.mark.parametrize("convention", ["actual", "mid_month", "half_year"])
def test_short_year_must_not_consume_recovery_before_service(convention):
    from tabula_rasa.annual_depreciation import annual_schedule

    service = date(2024, 9, 1)
    with pytest.raises(DepreciationError, match="before the asset enters service"):
        annual_schedule("1200", "0", service, "1", convention, {date(2024, 1, 1): date(2024, 6, 30)})

    periods = annual_schedule("1200", "0", service, "1", convention, {date(2024, 7, 1): date(2024, 12, 31)})
    assert periods[0].scheduled_date == date(2024, 12, 31)
    assert sum(period.recovery_months for period in periods) == 12
    assert sum(period.depreciation_amount for period in periods) == 1200


@pytest.mark.parametrize("convention", ["actual", "mid_month", "half_year"])
def test_fiscal_year_starting_on_leap_day_keeps_february_month_end(convention):
    from tabula_rasa.annual_depreciation import annual_schedule, short_years

    windows = short_years([{"start": "2024-01-01", "end": "2024-02-28"}])
    periods = annual_schedule("3600", "0", date(2024, 1, 1), "3", convention, windows)
    assert periods[1].tax_year_start == date(2024, 2, 29)
    assert periods[1].scheduled_date == date(2025, 2, 28)
    assert periods[2].tax_year_start == date(2025, 3, 1)
    assert periods[2].scheduled_date == date(2026, 2, 28)
    assert [period.recovery_months for period in periods[1:3]] == [12, 12]
    assert [period.generated_amount for period in periods[1:3]] == [1200, 1200]
    assert periods[-1].remaining_book_value == 0
    with pytest.raises(DepreciationError, match="shorter"):
        short_years([{"start": "2024-02-29", "end": "2025-02-28"}])


def test_half_year_retirement_in_leap_day_fiscal_year():
    from tabula_rasa.annual_depreciation import annual_schedule

    start = date(2024, 1, 1)
    periods = annual_schedule("3600", "0", start, "3", "half_year",
                              {start: date(2024, 2, 28)}, retired=date(2024, 10, 1))
    assert periods[-1].recovery_months == 6
    assert periods[-1].generated_amount == 600


@pytest.mark.parametrize(("year", "last_day", "expected"), [
    (2023, 18, "32.14"),  # February 14 at noon, before the midpoint.
    (2023, 19, "17.86"),  # February 15 at midnight, exactly half of 28 days.
    (2024, 19, "34.48"),  # February 15 at midnight, before the leap-year midpoint.
    (2024, 20, "18.97"),  # February 15 at noon, exactly half of 29 days.
])
def test_half_year_rounds_back_to_the_preceding_february_boundary(year, last_day, expected):
    from tabula_rasa.annual_depreciation import annual_schedule

    start = date(year, 2, 10)
    windows = {start: date(year, 2, last_day)}
    periods = annual_schedule("1200", "0", start, "1", "half_year", windows)
    assert periods[0].generated_amount == Decimal(expected)
    assert sum(period.depreciation_amount for period in periods) == 1200
