# tiny-cron-parse

Parse five-field cron expressions and compute the next matching local time.

```python
from datetime import datetime
from tiny_cron_parse import CronExpression

expr = CronExpression("*/15 9-17 * * mon-fri")
print(expr.next_after(datetime(2024, 5, 6, 9, 7)))
# 2024-05-06 09:15:00

print(expr.next_runs(datetime(2024, 5, 6, 9, 7), 3))
# [datetime(2024, 5, 6, 9, 15), datetime(2024, 5, 6, 9, 30), datetime(2024, 5, 6, 9, 45)]
```

The module also exports `CronParseError` and a convenience function
`tiny_cron_parse.core.next_after(expression, after)`.

## Why this exists

Cron parsing is small enough to write from scratch, and the alternative is
pulling in a dependency for one function.  The trade-off I made is to keep
the schedule as a set of allowed integers per field and walk forward one
minute at a time.  That is slower than a field-skipping iterator, but it
keeps the day-of-month / day-of-week OR rule honest and makes the leap-year
cases fall out of the same loop.

## The awkward edge

Five-field cron has an ambiguity: when both day-of-month and day-of-week are
restricted, Vixie cron ORs them rather than ANDing.  So `0 0 13 * fri` runs
on the 13th *or* on Fridays, not on Friday the 13th.  This library follows
that rule.  If you want the intersection, restrict only one field and filter
the results yourself.

Expressions are evaluated in naive local time.  Convert with a timezone
before and after if you need one; the library does not guess.

Schedules that can never match (for example `0 0 31 2 *`) raise
`CronParseError` from `next_after` after a four-year search window.
