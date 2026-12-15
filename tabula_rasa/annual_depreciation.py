"""Annual straight-line schedules with explicit tax-year boundaries."""

from calendar import monthrange
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from tabula_rasa.depreciation import (
    CURRENCY_QUANTUM,
    DepreciationError,
    DepreciationPeriod,
    currency_decimal,
)

CONVENTIONS = ("actual", "mid_month", "half_year")
DAY = timedelta(days=1)
HALF = Decimal("0.5")


def normalize_years(value):
    try:
        years = Decimal(str(value))
    except InvalidOperation:
        raise DepreciationError("Useful life must be a number of years") from None
    if not years.is_finite() or not 0 < years <= 100 or years.normalize().as_tuple().exponent < -6:
        raise DepreciationError("Useful life must be greater than zero and at most 100 years, with up to six decimals")
    return format(years.normalize(), "f")


def _anniversary(start):
    year = start.year + 1
    if start.month == 2 and start.day == 29:
        return date(year, 3, 1)
    return start.replace(year=year)


def short_years(value):
    if not isinstance(value, list) or len(value) > 100:
        raise DepreciationError("Short tax years must be a list of date intervals")
    windows = {}
    try:
        for row in value:
            start, end = (date.fromisoformat(row[key]) for key in ("start", "end"))
            if start in windows or not start <= end < _anniversary(start) - DAY:
                raise DepreciationError("Each short tax year needs unique boundaries and must be shorter than a full year")
            windows[start] = end
    except (KeyError, ValueError, TypeError, OverflowError) as error:
        if isinstance(error, DepreciationError):
            raise
        raise DepreciationError("Short tax year dates are invalid") from None
    ordered = sorted(windows)
    if any(windows[left] >= right for left, right in zip(ordered, ordered[1:])):
        raise DepreciationError("Short tax years cannot overlap")
    return windows


def _month_position(day):
    return Decimal(day.year * 12 + day.month - 1) + Decimal(day.day - 1) / monthrange(day.year, day.month)[1]


def _months(start, stop, entered, retired, convention):
    # stop is exclusive. Actual dates are measured in fractions of each month.
    # A full fiscal year recovers twelve months even when its boundary
    # falls in February and the two Februaries have different lengths.
    if stop == _anniversary(start):
        if not entered and not retired:
            return Decimal(12)
        if convention == "half_year":
            return Decimal(0) if entered and retired else Decimal(6)
    lower, upper = _month_position(start), _month_position(stop)
    if convention == "half_year":
        # A short year with one month-aligned boundary counts the whole
        # partial month when finding the half-year midpoint.
        if not entered and not retired:
            return upper - lower
        if start.day == 1 or stop.day == 1:
            lower = Decimal(int(lower))
            upper = Decimal(int(upper)) + (stop.day != 1)
            midpoint = (lower + upper) / 2
        else:
            # Compare in half-days so an odd-length interval retains its noon midpoint.
            days, half_day = divmod((stop - start).days, 2)
            middle = start + timedelta(days=days)
            elapsed_half_days = 2 * (middle.day - 1) + half_day
            month_days = monthrange(middle.year, middle.month)[1]
            midpoint = _month_position(middle.replace(day=1))
            if elapsed_half_days >= month_days:
                midpoint += HALF
            midpoint = max(lower, midpoint)
        return (midpoint if retired else upper) - (midpoint if entered else lower)
    if convention == "mid_month":
        if entered:
            lower = max(lower, int(_month_position(entered)) + HALF)
        if retired:
            upper = min(upper, int(_month_position(retired)) + HALF)
    else:
        if entered:
            lower = _month_position(entered)
        if retired:
            upper = _month_position(retired + DAY)
    return max(Decimal(0), upper - lower)


def annual_schedule(cost_basis, salvage_value, in_service, years, convention, windows, *, retired=None, overrides=None, rounding="cents"):
    if rounding not in {"cents", "dollars"}:
        raise DepreciationError("Choose cents or dollars for rounding")
    quantum = CURRENCY_QUANTUM if rounding == "cents" else Decimal(1)
    if in_service.year > 9897:
        raise DepreciationError("Service date is too late for an annual schedule")
    if convention not in CONVENTIONS:
        raise DepreciationError("Choose a supported annual depreciation convention")
    basis = currency_decimal(cost_basis, "Cost basis")
    salvage = currency_decimal(salvage_value, "Salvage value")
    if not 0 <= salvage < basis:
        raise DepreciationError("Salvage value must be at least zero and less than cost basis")
    life = Decimal(normalize_years(years)) * 12
    depreciable = basis - salvage
    start = date(in_service.year, 1, 1)
    if retired and retired < in_service:
        raise DepreciationError("Retirement precedes the service date")
    if windows:
        first = min(windows)
        if windows[first] < in_service:
            raise DepreciationError("A short tax year cannot end before the asset enters service")
        if first <= in_service:
            start = first
    remaining_windows = dict(windows)
    remaining_months = life
    periods = []
    cumulative = Decimal(0)
    while remaining_months > 0 and (not retired or start <= retired):
        end = remaining_windows.pop(start, None)
        if end is None:
            end = _anniversary(start) - DAY
        if any(window <= end for window in remaining_windows):
            raise DepreciationError("A short tax year must begin immediately after the previous tax year")
        entered = in_service if start <= in_service <= end else None
        disposed = retired if retired and start <= retired <= end else None
        months = min(remaining_months, _months(start, end + DAY, entered, disposed, convention))
        unrounded = depreciable * months / life
        finishes = months == remaining_months
        amount = depreciable - cumulative if finishes else min(
            depreciable - cumulative, unrounded.quantize(quantum, rounding=ROUND_HALF_UP)
        )
        cumulative += amount
        periods.append(DepreciationPeriod(
            sequence=len(periods) + 1,
            scheduled_date=disposed or end,
            depreciation_amount=amount,
            cumulative_depreciation=cumulative,
            remaining_book_value=basis - cumulative,
            tax_year_start=start,
            tax_year_end=end,
            is_short_year=end < _anniversary(start) - DAY,
            recovery_months=months,
            unrounded_amount=unrounded,
            generated_amount=amount,
        ))
        remaining_months -= months
        start = end + DAY
    if remaining_windows:
        raise DepreciationError("Short tax year boundaries must fall within the asset schedule")
    overrides = overrides or {}
    if not set(overrides) <= {period.sequence for period in periods}:
        raise DepreciationError("An override is outside the asset schedule")
    if not overrides:
        return periods

    cumulative = Decimal(0)
    remaining_months = life
    first_override = min(overrides)
    rate = depreciable / life
    for index, period in enumerate(periods):
        details = overrides.get(period.sequence)
        months = period.recovery_months
        available = depreciable - cumulative
        if details is not None:
            amount = currency_decimal(details["amount"], "Override amount")
            if not 0 <= amount <= available:
                raise DepreciationError("Override amount must be between zero and the remaining depreciable basis")
        elif period.sequence < first_override:
            amount = period.generated_amount
        elif months == remaining_months:
            amount = available
        else:
            amount = min(available, (rate * months).quantize(quantum, rounding=ROUND_HALF_UP))
        remaining_months -= months
        cumulative += amount
        if details is not None and remaining_months:
            rate = (depreciable - cumulative) / remaining_months
        periods[index] = replace(
            period, depreciation_amount=amount, cumulative_depreciation=cumulative,
            remaining_book_value=basis - cumulative, is_override=details is not None,
            override_reason=details["reason"] if details else "",
            override_editor=details.get("editor", "") if details else "",
            override_timestamp=details.get("timestamp", "") if details else "",
        )
    return periods
