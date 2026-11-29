import unittest
from datetime import datetime

from tiny_cron_parse import CronExpression, CronParseError
from tiny_cron_parse.core import next_after


class ParseErrors(unittest.TestCase):
    def test_wrong_field_count(self):
        with self.assertRaises(CronParseError):
            CronExpression("* * * *")
        with self.assertRaises(CronParseError):
            CronExpression("* * * * * *")

    def test_out_of_range(self):
        for expr in ("60 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8"):
            with self.assertRaises(CronParseError, msg=expr):
                CronExpression(expr)

    def test_bad_step(self):
        for expr in ("*/0 * * * *", "*/x * * * *"):
            with self.assertRaises(CronParseError, msg=expr):
                CronExpression(expr)

    def test_reversed_range(self):
        with self.assertRaises(CronParseError):
            CronExpression("10-5 * * * *")

    def test_empty_element(self):
        with self.assertRaises(CronParseError):
            CronExpression("1,,2 * * * *")


class BasicMatching(unittest.TestCase):
    def test_every_minute(self):
        expr = CronExpression("* * * * *")
        start = datetime(2024, 1, 1, 0, 0, 30)
        self.assertEqual(expr.next_after(start), datetime(2024, 1, 1, 0, 1))

    def test_specific_minute_hour(self):
        expr = CronExpression("30 14 * * *")
        start = datetime(2024, 3, 10, 14, 0)
        self.assertEqual(expr.next_after(start), datetime(2024, 3, 10, 14, 30))
        # Already past today's run, so it rolls to tomorrow.
        start = datetime(2024, 3, 10, 14, 30)
        self.assertEqual(expr.next_after(start), datetime(2024, 3, 11, 14, 30))

    def test_step_over_minutes(self):
        expr = CronExpression("*/15 * * * *")
        start = datetime(2024, 1, 1, 0, 7)
        self.assertEqual(expr.next_after(start), datetime(2024, 1, 1, 0, 15))

    def test_range_with_step(self):
        expr = CronExpression("10-20/5 * * * *")
        start = datetime(2024, 1, 1, 0, 0)
        self.assertEqual(expr.next_after(start), datetime(2024, 1, 1, 0, 10))
        self.assertEqual(expr.next_after(datetime(2024, 1, 1, 0, 10)), datetime(2024, 1, 1, 0, 15))

    def test_bare_value_with_step_runs_to_end_of_range(self):
        # 10/20 means 10, 30, 50 -- not just 10.
        expr = CronExpression("10/20 * * * *")
        self.assertEqual(expr.next_after(datetime(2024, 1, 1, 0, 0)), datetime(2024, 1, 1, 0, 10))
        self.assertEqual(expr.next_after(datetime(2024, 1, 1, 0, 10)), datetime(2024, 1, 1, 0, 30))
        self.assertEqual(expr.next_after(datetime(2024, 1, 1, 0, 30)), datetime(2024, 1, 1, 0, 50))
        self.assertEqual(expr.next_after(datetime(2024, 1, 1, 0, 50)), datetime(2024, 1, 1, 1, 10))

    def test_names(self):
        expr = CronExpression("0 9 * jan mon")
        start = datetime(2024, 1, 1, 0, 0)  # Monday
        self.assertEqual(expr.next_after(start), datetime(2024, 1, 1, 9, 0))


class DayOfMonthDayOfWeekRule(unittest.TestCase):
    def test_both_restricted_is_or(self):
        # 13th OR Friday.  2024-09-13 is a Friday, so this is a nice check.
        expr = CronExpression("0 0 13 * fri")
        self.assertTrue(expr.matches(datetime(2024, 9, 13, 0, 0)))
        # 2024-09-06 is a Friday but not the 13th.
        self.assertTrue(expr.matches(datetime(2024, 9, 6, 0, 0)))
        # 2024-09-14 is the 14th and a Saturday.
        self.assertFalse(expr.matches(datetime(2024, 9, 14, 0, 0)))

    def test_only_dom_restricted(self):
        expr = CronExpression("0 0 1 * *")
        self.assertTrue(expr.matches(datetime(2024, 5, 1, 0, 0)))
        self.assertFalse(expr.matches(datetime(2024, 5, 2, 0, 0)))

    def test_only_dow_restricted(self):
        expr = CronExpression("0 0 * * mon")
        self.assertTrue(expr.matches(datetime(2024, 5, 6, 0, 0)))
        self.assertFalse(expr.matches(datetime(2024, 5, 7, 0, 0)))

    def test_sunday_as_seven(self):
        expr = CronExpression("0 0 * * 7")
        self.assertTrue(expr.matches(datetime(2024, 5, 5, 0, 0)))  # Sunday
        self.assertFalse(expr.matches(datetime(2024, 5, 6, 0, 0)))


class LeapAndMonthEdges(unittest.TestCase):
    def test_feb_29(self):
        expr = CronExpression("0 0 29 2 *")
        start = datetime(2024, 2, 29, 0, 0)
        self.assertEqual(expr.next_after(start), datetime(2028, 2, 29, 0, 0))

    def test_month_end_rollover(self):
        expr = CronExpression("0 0 31 * *")
        start = datetime(2024, 1, 31, 0, 0)
        # February has no 31st, so next is March 31.
        self.assertEqual(expr.next_after(start), datetime(2024, 3, 31, 0, 0))

    def test_unsatisfiable_expression_raises(self):
        expr = CronExpression("0 0 31 2 *")
        with self.assertRaises(CronParseError):
            expr.next_after(datetime(2024, 1, 1))


class NextRunsAndWrapper(unittest.TestCase):
    def test_next_runs(self):
        expr = CronExpression("0 * * * *")
        start = datetime(2024, 1, 1, 0, 0)
        runs = expr.next_runs(start, 3)
        self.assertEqual(
            runs,
            [
                datetime(2024, 1, 1, 1, 0),
                datetime(2024, 1, 1, 2, 0),
                datetime(2024, 1, 1, 3, 0),
            ],
        )

    def test_next_runs_zero(self):
        self.assertEqual(CronExpression("* * * * *").next_runs(datetime(2024, 1, 1), 0), [])

    def test_next_runs_negative(self):
        with self.assertRaises(ValueError):
            CronExpression("* * * * *").next_runs(datetime(2024, 1, 1), -1)

    def test_module_level_wrapper(self):
        got = next_after("0 12 * * *", datetime(2024, 1, 1, 11, 30))
        self.assertEqual(got, datetime(2024, 1, 1, 12, 0))

    def test_matches_ignores_seconds(self):
        expr = CronExpression("* * * * *")
        self.assertTrue(expr.matches(datetime(2024, 1, 1, 0, 0, 59)))


if __name__ == "__main__":
    unittest.main()
