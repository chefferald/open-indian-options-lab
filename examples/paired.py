"""Run the matched minute audit on invented data or a normalized local CSV."""

import argparse
import csv
import io
import json
import sys
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from indiaopts.paired import CLOCKS, FIELDS, Estimate, Report, compare, read_legs


def classroom_csv() -> str:
    """Invent ten decisions. The first two reuse the same long leg and date."""
    # Day of the artificial month, long close changes, optional short changes.
    # Each tuple gives the early and late changes in paise from a daily close.
    cases = (
        (1, (100, 30), None),
        (1, (100, 30), (40, 15)),
        (2, (20, 35), (20, 20)),
        (3, (90, 25), (0, 0)),
        (4, (60, 20), None),
        (5, (20, 36), None),
        (8, (15, 40), None),
        (9, (10, None), None),
        (10, (None, 30), None),
        (11, (None, None), None),
    )
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(FIELDS)
    for day, long, short in cases:
        strategy = "vertical" if short else "outright"
        legs = [(1, 90000, 2000, long)]
        if short:
            legs.append((-1, 95000, 1250, short))
        for i, clock in enumerate(CLOCKS):
            stamp = f"2030-04-{day:02}T{clock}:00+05:30"
            for side, strike, daily, changes in legs:
                offset = changes[i]
                bar = [None] * 5
                if offset is not None:
                    close = daily + offset
                    opening = close
                    if (day, i, side) in {(3, 1, 1), (4, 0, 1)}:
                        opening += 1  # Off-grid open despite an on-grid close.
                    if (day, i) == (5, 1):
                        opening = daily + 35  # Only the close is off-grid.
                    volume = 10 if (day, i, side) in {(1, 0, -1), (2, 1, 1)} else 60
                    bar = [opening, opening + 5, opening - 5, close, volume]
                writer.writerow(
                    [
                        strategy,
                        stamp,
                        "2030-04-25",
                        "C",
                        strike,
                        side,
                        20,
                        5,
                        daily,
                        1,
                        int(offset is not None),
                        int(day not in (1, 2, 4)),
                        *bar,
                    ]
                )
    return out.getvalue()


def show(x: Decimal | None) -> str:
    if x is None:
        return "—"
    if x.is_infinite():
        return "-inf" if x < 0 else "+inf"
    return f"{x:+.3f}"


def json_row(report: Report) -> dict:
    def estimate(item: Estimate) -> dict:
        return {**asdict(item), "trusted": item.trusted, "sign": item.sign}

    return {
        "strategy": report.strategy,
        "cohort": report.cohort,
        "screen": report.screen,
        "intents": report.intents,
        "only_early": report.only_early,
        "only_late": report.only_late,
        "neither": report.neither,
        "early": estimate(report.early),
        "late": estimate(report.late),
        "paired": estimate(report.paired),
        "early_support": asdict(report.early_support),
        "late_support": asdict(report.late_support),
        "deletions": {d.isoformat(): estimate(v) for d, v in report.deletions.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, nargs="?", help="authorized local input")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--example-csv", action="store_true", help="emit the synthetic input")
    mode.add_argument("--json", action="store_true", help="emit all reports and deletions")
    args = parser.parse_args()
    if args.example_csv:
        if args.csv:
            parser.error("--example-csv takes no input file")
        sys.stdout.write(classroom_csv())
        return

    reports = compare(read_legs(args.csv or io.StringIO(classroom_csv())))
    source = "local" if args.csv else "synthetic"
    if args.json:
        rows = [json_row(report) for report in reports]
        print(json.dumps({"source": source, "reports": rows}, default=str, indent=2))
        return

    print(f"Pooled {source} comparisons in points, later distance minus earlier distance")
    for r in reports:
        if r.strategy is not None:
            continue
        p = r.paired
        if r.screen == "close":
            print(
                f"\n{r.cohort} | {r.intents} intents | {p.members} paired | "
                f"{r.only_early} early only | {r.only_late} late only | {r.neither} neither"
            )
        dropped = Counter(d.sign for d in r.deletions.values())
        print(
            f"  {r.screen:<6} trusted {p.trusted:>3}  median {show(p.median):>7}  "
            f"bounds [{show(p.lower)}, {show(p.upper)}]  {p.sign}"
        )
        print(
            "         omit one date  "
            + (", ".join(f"{k} {v}" for k, v in sorted(dropped.items())) or "no paired dates")
        )
        if r.screen == "bar":
            for label, s in zip(CLOCKS, (r.early_support, r.late_support)):
                print(
                    f"         {label}  {s.assessed} orders assessed, "
                    f"net inside {s.net_inside}, all legs inside {s.legs_inside}"
                )
    print("\nThese are reference distances. The data cannot establish fills or returns.")


if __name__ == "__main__":
    main()
