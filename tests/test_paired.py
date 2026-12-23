"""Independent finite completions, clock checks and a synthetic end-to-end audit."""

import csv
import io
import runpy
import unittest
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from itertools import combinations_with_replacement, product
from pathlib import Path
from statistics import median

from indiaopts.paired import FIELDS, Bar, Leg, Support, _estimates, compare, read_legs

INF = Decimal("Infinity")
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "paired.py"


def leg(clock="15:15", price=1010, **changes):
    row = Leg(
        strategy="sample",
        stamp=datetime.fromisoformat(f"2030-04-02T{clock}:00+05:30"),
        expiry=date(2030, 4, 25),
        right="P",
        strike=50000,
        side=1,
        units=12,
        tick=5,
        daily_close=1000,
        daily_ok=True,
        minute_ok=True,
        preopen=True,
        bar=Bar(1000, 1050, 950, price, 12),
    )
    return replace(row, **changes)


def pooled(rows, cohort="ordinary", screen="close"):
    return next(
        r for r in compare(rows) if (r.strategy, r.cohort, r.screen) == (None, cohort, screen)
    )


class TestPairing(unittest.TestCase):
    def test_classroom_replay(self):
        data = runpy.run_path(str(EXAMPLE))["classroom_csv"]()
        legs = read_legs(io.StringIO(data))
        reports = compare(legs)
        self.assertEqual(len(reports), 18)
        self.assertEqual(reports, compare(reversed(legs)))
        close, bar, terms, size = reports[-6:-2]
        self.assertEqual((close.early.members, close.late.members), (8, 8))
        self.assertEqual(
            (close.paired.members, close.only_early, close.only_late, close.neither), (7, 1, 1, 1)
        )
        self.assertEqual(
            (size.paired.members, size.only_early, size.only_late, size.neither), (5, 2, 2, 1)
        )
        self.assertEqual(close.paired.median, Decimal("-0.425"))
        self.assertEqual(close.paired.lower, Decimal("-0.4"))
        self.assertEqual(close.paired.upper, Decimal("-0.4"))
        self.assertNotEqual(close.paired.median, close.late.median - close.early.median)
        self.assertEqual(bar.paired.lower, Decimal("-0.45"))
        self.assertEqual(bar.paired.upper, Decimal("0.2"))
        self.assertEqual(bar.early_support, Support(7, 1, 0))
        self.assertEqual((terms.paired.lower, terms.paired.upper), (-INF, INF))
        self.assertEqual(len(close.deletions), 6)
        omitted = close.deletions[date(2030, 4, 1)]
        self.assertEqual((omitted.members, omitted.sign), (5, "ambiguous"))
        self.assertEqual(sum(d.sign == "negative" for d in close.deletions.values()), 5)
        for r in reports:
            self.assertEqual(r.intents, r.paired.members + r.only_early + r.only_late + r.neither)

    def test_size_ties_and_no_pairs_after_deletion(self):
        early = leg()
        late = leg("15:20", 990, bar=Bar(1000, 1050, 950, 990, 11))
        ordinary = pooled([early, late])
        self.assertEqual(ordinary.paired.zero, 1)
        self.assertEqual(ordinary.paired.sign, "ambiguous")
        self.assertEqual(ordinary.deletions[early.stamp.date()].sign, "empty")
        size = pooled([early, late], "size")
        self.assertEqual((size.only_early, size.paired.sign, size.deletions), (1, "empty", {}))
        self.assertIsNone(size.paired.median)
        self.assertIsNone(size.paired.lower)
        self.assertIsNone(size.late.upper)

    def test_distinguish_rejection_from_uncertainty(self):
        rejected = leg("15:20", minute_ok=False, bar=None)
        report = pooled([leg(), rejected])
        self.assertEqual((report.only_early, report.paired.members), (1, 0))
        daily_rejected = [leg(t, daily_ok=False, daily_close=None) for t in ("15:15", "15:20")]
        self.assertEqual(pooled(daily_rejected).neither, 1)
        for a, b, lower, upper in (
            (1011, 1020, -INF, Decimal("0.2")),
            (1010, 1021, Decimal("-0.1"), INF),
            (1011, 1021, -INF, INF),
        ):
            p = pooled([leg(price=a), leg("15:20", b)]).paired
            self.assertEqual((p.lower, p.upper, p.trusted, p.members), (lower, upper, 0, 1))
            self.assertIsNone(p.median)

    def test_legs_before_netting(self):
        # Opposing off-grid closes cancel exactly. The net alone hides both flags.
        rows = [
            leg(t, 1011, side=side, strike=strike)
            for t in ("15:15", "15:20")
            for side, strike in ((1, 50000), (-1, 51000))
        ]
        self.assertEqual(pooled(rows).paired.trusted, 0)
        clean = [replace(row, bar=Bar(995, 1015, 995, 1010, 12)) for row in rows]
        self.assertEqual(pooled(clean).early.median, 0)
        self.assertEqual(pooled(clean).early_support, Support(1, 1, 1))
        clean[0] = replace(clean[0], bar=Bar(996, 1015, 995, 1010, 12))
        self.assertEqual(pooled(clean).paired.trusted, 1)
        self.assertEqual(pooled(clean, screen="bar").paired.trusted, 0)

    def test_bad_clocks_and_incomplete_evidence(self):
        for stamp in (
            "2030-04-02T15:15:01+05:30",
            "2030-04-02T15:15:00",
            "2030-04-02T15:15:00+00:00",
            "2030-04-02T15:16:00+05:30",
        ):
            with self.assertRaises(ValueError):
                leg(stamp=datetime.fromisoformat(stamp))
        for changes in (
            {"bar": None},
            {"bar": Bar(10, 10, 10, 10, 0)},
            {"daily_close": None},
            {"tick": 0},
            {"side": 0},
            {"units": True},
            {"expiry": date(2030, 4, 1)},
        ):
            with self.assertRaises(ValueError):
                leg(**changes)
        with self.assertRaises(ValueError):
            Bar(10, 10, 5, 11, 1)

    def test_mismatches_fail_closed(self):
        a, b = leg(), leg("15:20")
        for bad in (
            [],
            [a],
            [a, a, b],
            [a, replace(b, side=-1)],
            [a, replace(b, strike=50001)],
            [a, replace(b, units=13)],
            [a, replace(b, daily_close=999)],
            [a, replace(b, preopen=False)],
            [a, replace(b, daily_ok=False)],
            [a, b, leg(strategy="other", price=1020), leg("15:20", strategy="other")],
            [a, b, replace(a, strike=51000, minute_ok=False), replace(b, strike=51000)],
        ):
            with self.assertRaises(ValueError):
                compare(bad)

    def test_csv_rejects_ambiguous_inputs(self):
        data = runpy.run_path(str(EXAMPLE))["classroom_csv"]()
        row = list(csv.reader(io.StringIO(data)))[1]
        for key, value in (
            ("minute_ok", "yes"),
            ("open", ""),
            ("tick", "5.0"),
            ("high", "NaN"),
            ("daily_close", "20.00"),
        ):
            invalid = dict(zip(FIELDS, row))
            invalid[key] = value
            with self.assertRaisesRegex(ValueError, "Line 2"):
                read_legs(io.StringIO(",".join(FIELDS) + "\n" + ",".join(invalid.values())))
        with self.assertRaises(ValueError):
            read_legs(io.StringIO("strategy,stamp,stamp\n"))


class TestMedianBounds(unittest.TestCase):
    def test_finite_completions_and_date_clusters(self):
        # Independent brute force over finite endpoints. The analysis uses
        # unbounded intervals, so each finite completion must fall inside.
        choices = [(-INF, INF), (-INF, 7), (-4, INF), (-3, -3), (0, 0), (2, 2)]
        for n in range(1, 6):
            for intervals in combinations_with_replacement(choices, n):
                rows = [
                    (date(2030, 4, 1 + i % 3), Decimal(a), Decimal(b))
                    for i, (a, b) in enumerate(intervals)
                ]
                result, deletions = _estimates(rows, by_day=True)
                for omit, estimate in [(None, result), *deletions.items()]:
                    keep = [(a, b) for d, a, b in rows if d != omit]
                    self.assertEqual(len(keep), estimate.members)
                    if not keep:
                        self.assertEqual(estimate.sign, "empty")
                        continue
                    exact = [a for a, b in keep if a == b]
                    self.assertEqual(estimate.median, median(exact) if exact else None)
                    self.assertEqual(estimate.trusted, len(exact))
                    self.assertEqual(estimate.lower, median(a for a, _ in keep))
                    self.assertEqual(estimate.upper, median(b for _, b in keep))
                    finite = [(max(Decimal(-50), a), min(Decimal(50), b)) for a, b in keep]
                    completions = [median(values) for values in product(*finite)]
                    self.assertLessEqual(estimate.lower, min(completions))
                    self.assertGreaterEqual(estimate.upper, max(completions))
                    self.assertEqual(estimate.sign == "negative", estimate.upper < 0)
                    self.assertEqual(estimate.sign == "positive", estimate.lower > 0)
