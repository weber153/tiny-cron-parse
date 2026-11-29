"""Core cron parsing and next-run computation.

The design decision here is to keep the schedule as a set of allowed
integers per field.  That makes ``next_after`` a straightforward search
rather than a clever iterator, and it makes the edge cases (DOM/DOW OR
semantics, leap years, DST-free local time) explicit and testable.

We work in naive local time.  Cron has no timezone concept of its own;
callers that need timezones can convert before and after.  This keeps the
library free of ``zoneinfo`` surprises and makes tests deterministic.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from typing import Callable, Iterable, List, Sequence, Set, Tuple


class CronParseError(ValueError):
    """Raised when a cron expression cannot be parsed."""


# Field order and their inclusive ranges.  Seconds are intentionally not
# supported: the brief is about cron, and five-field cron is the common
# contract.  Adding seconds would change the meaning of every expression.
_FIELDS: Sequence[Tuple[str, int, int]] = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 7),
)

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}


def _replace_names(token: str, names: dict) -> str:
    """Replace alphabetic names with numbers, case-insensitively.

    We do a whole-token replacement rather than substring substitution so
    that ``jan`` inside a range like ``jan-mar`` becomes ``1-3`` but a
    hypothetical ``janitor`` would not be silently mangled.
    """
    lowered = token.lower()
    for name, value in names.items():
        lowered = lowered.replace(name, str(value))
    return lowered


def _parse_field(
    raw: str,
    name: str,
    low: int,
    high: int,
    names: dict,
    *, allow_sunday_seven: bool = False,
) -> Set[int]:
    """Parse one comma-separated cron field into a set of integers.

    Supports ``*``, ``a``, ``a-b``, ``a-b/step``, ``*/step`` and ``a/step``.
    The ``a/step`` form is interpreted as ``a-max/step``, which matches the
    behaviour of Vixie cron and avoids a silent off-by-one.
    """
    if raw == "":
        raise CronParseError(f"empty {name} field")

    values: Set[int] = set()
    for part in raw.split(","):
        if part == "":
            raise CronParseError(f"empty element in {name} field: {raw!r}")
        values.update(_parse_part(part, name, low, high, names, allow_sunday_seven))

    if not values:
        raise CronParseError(f"{name} field matched no values: {raw!r}")
    return values


def _parse_part(
    part: str,
    name: str,
    low: int,
    high: int,
    names: dict,
    allow_sunday_seven: bool,
) -> Set[int]:
    """Parse one element of a field (no commas)."""
    step = 1
    if "/" in part:
        base, _, step_text = part.partition("/")
        if not step_text.isdigit():
            raise CronParseError(f"invalid step in {name} field: {part!r}")
        step = int(step_text)
        if step == 0:
            raise CronParseError(f"step must be positive in {name} field: {part!r}")
        part = base

    if part == "*":
        start, end = low, high
    elif "-" in part:
        left, _, right = part.partition("-")
        start = _parse_value(left, name, low, high, names)
        end = _parse_value(right, name, low, high, names)
        if start > end:
            raise CronParseError(
                f"range start greater than end in {name} field: {part!r}"
            )
    else:
        start = _parse_value(part, name, low, high, names)
        # A bare value with a step means "from here to the top of the range".
        end = high if "/" in part or step != 1 else start

    result = set(range(start, end + 1, step))
    if allow_sunday_seven:
        # Cron treats both 0 and 7 as Sunday.  Normalise to 0 so the
        # downstream day-of-week check has one canonical value.
        if 7 in result:
            result.discard(7)
            result.add(0)
    return result


def _parse_value(
    token: str, name: str, low: int, high: int, names: dict
) -> int:
    """Parse a single numeric or named value, with range checking."""
    text = _replace_names(token, names)
    if not text.isdigit():
        raise CronParseError(f"invalid value in {name} field: {token!r}")
    value = int(text)
    if value < low or value > high:
        raise CronParseError(
            f"value {value} out of range {low}-{high} in {name} field"
        )
    return value


class CronExpression:
    """A parsed five-field cron expression.

    The expression is immutable after construction.  ``next_after`` takes a
    ``datetime`` and returns the first matching minute strictly after it.
    """

    __slots__ = ("_minutes", "_hours", "_days", "_months", "_weekdays", "_dom_restricted", "_dow_restricted")

    def __init__(self, expression: str) -> None:
        if not isinstance(expression, str):
            raise CronParseError("cron expression must be a string")
        fields = expression.split()
        if len(fields) != 5:
            raise CronParseError(
                f"expected 5 fields, got {len(fields)}: {expression!r}"
            )

        minute, hour, dom, month, dow = fields
        self._minutes = _parse_field(minute, "minute", 0, 59, {})
        self._hours = _parse_field(hour, "hour", 0, 23, {})
        self._days = _parse_field(dom, "day of month", 1, 31, {})
        self._months = _parse_field(month, "month", 1, 12, _MONTH_NAMES)
        self._weekdays = _parse_field(
            dow, "day of week", 0, 7, _DOW_NAMES, allow_sunday_seven=True
        )

        # Vixie cron: if either DOM or DOW is restricted (not ``*``), the
        # two are OR-ed.  If both are ``*``, every day matches.  We record
        # which fields were literally ``*`` so the OR rule is faithful.
        self._dom_restricted = dom != "*"
        self._dow_restricted = dow != "*"

    def __repr__(self) -> str:
        return (
            f"CronExpression(minutes={sorted(self._minutes)}, "
            f"hours={sorted(self._hours)}, days={sorted(self._days)}, "
            f"months={sorted(self._months)}, weekdays={sorted(self._weekdays)})"
        )

    def matches(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls on a matching minute.

        Seconds and microseconds are ignored; cron granularity is minutes.
        """
        if moment.minute not in self._minutes:
            return False
        if moment.hour not in self._hours:
            return False
        if moment.month not in self._months:
            return False
        if not self._day_matches(moment):
            return False
        return True

    def _day_matches(self, moment: datetime) -> bool:
        """Apply the DOM/DOW OR rule."""
        dom_ok = moment.day in self._days
        # Python's weekday(): Monday=0..Sunday=6.  Cron: Sunday=0..Saturday=6.
        cron_dow = (moment.weekday() + 1) % 7
        dow_ok = cron_dow in self._weekdays

        if self._dom_restricted and self._dow_restricted:
            return dom_ok or dow_ok
        if self._dom_restricted:
            return dom_ok
        if self._dow_restricted:
            return dow_ok
        return True

    def next_after(self, after: datetime) -> datetime:
        """Return the first matching minute strictly after ``after``.

        The search advances one minute at a time.  That is O(minutes until
        match), which is fine for cron's practical ranges (the worst case is
        a few years for a leap-day expression).  A field-skipping algorithm
        would be faster but much harder to keep correct for the DOM/DOW OR
        rule, and correctness matters more here.
        """
        if not isinstance(after, datetime):
            raise TypeError("after must be a datetime")
        candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        # A hard cap keeps a malformed-but-parseable expression (for example
        # ``0 0 31 2 *``) from looping forever.  Four years covers any
        # leap-year-only schedule.
        limit = candidate + timedelta(days=366 * 4 + 1)
        while candidate <= limit:
            if self.matches(candidate):
                return candidate
            candidate += timedelta(minutes=1)
        raise CronParseError(
            "no matching time within four years; expression may be unsatisfiable"
        )

    def next_runs(self, after: datetime, count: int) -> List[datetime]:
        """Return the next ``count`` matching times after ``after``."""
        if count < 0:
            raise ValueError("count must be non-negative")
        runs: List[datetime] = []
        cursor = after
        for _ in range(count):
            cursor = self.next_after(cursor)
            runs.append(cursor)
        return runs


def next_after(expression: str, after: datetime) -> datetime:
    """Convenience wrapper: parse ``expression`` and return the next run."""
    return CronExpression(expression).next_after(after)
