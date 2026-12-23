# How much can a suspect minute bar change a paired price comparison?

The [example](../examples/paired.py) invents ten orders. Eight qualify at 15:15
and eight at 15:20, yet only **seven** qualify at both times. For those seven,
the later minute looks closer to the daily close under one quality check.
Screening the whole minute bar leaves the direction uncertain. All prices
and dates below are synthetic.

## Reproduce the example

Run from the repository root after installing the package. The commands work offline.

```sh
python examples/paired.py
python examples/paired.py --example-csv > classroom.csv
python examples/paired.py classroom.csv --json
python -m unittest discover -s tests -p 'test_paired.py'
```

The first command shows the pooled results. The second writes the **invented**
input in the exact format the loader expects. The third reads it back and
prints every strategy, the pool and every date deletion. The [tests](../tests/test_paired.py)
check these results, reject inconsistent records and compare the interval
calculation against enumerated finite replacements.

### What changes when the evidence gets weaker?

One point is 100 paise per unit. A negative difference means the later
minute reference was closer to the daily reference. The reported difference
says nothing about which time would have been cheaper to trade.

| Invented cohort | Check | Paired orders | Both trusted | Median among trusted pairs | Median bounds for all paired orders |
| --- | --- | ---: | ---: | ---: | ---: |
| Ordinary | Close | 7 | 6 | −0.425 | [−0.400, −0.400] |
| Ordinary | Full bar | 7 | 4 | −0.150 | [−0.450, +0.200] |
| Ordinary | Full bar and terms | 7 | 1 | +0.250 | [−∞, +∞] |
| Size | Close | 5 | 4 | −0.525 | [−0.400, −0.400] |
| Size | Full bar | 5 | 2 | −0.225 | [−0.700, +0.250] |
| Size | Full bar and terms | 5 | 1 | +0.250 | [−0.900, +∞] |

**Ordinary** includes each intent at a clock if its daily and minute reference
both passed the caller's original admission rules. The **size** cohort also
requires the recorded volume on every leg in that minute to cover the intended
units. Holding those memberships fixed, the three checks ask which gaps to trust.

1. **Close** requires every leg close to be a multiple of that leg's tick.
2. **Full bar** applies the same test to the open, high, low and close on every leg.
3. **Terms** also requires evidence that the exact contracts and their terms
   were verified before the session.

The daily reference stays fixed throughout. These checks are nested.
A suspect open can make a close uncertain under
the second check even when that close is on the grid. A failed check
withholds the observed gap. The code never rounds a price to pass.

## Reconstruct a result by hand

Calculate the net price first, adding long legs and subtracting short legs.
For each intent and clock, let `g` be the absolute difference between the
minute net close and the daily net close on those same legs. Pair the two
observations by strategy and date, then calculate
`d = g(15:20) − g(15:15)` in points. The statistic is the median of these
individual differences. Subtracting the two clock medians can give a
different answer, even with complete overlap.

On the first invented day the vertical's long leg is 100 paise above its
daily close at 15:15. Its short leg is 40 paise above. The net gap is
60 paise. At 15:20 the changes are 30 and 15, giving a gap of 15 paise.
This order contributes `(15 − 60) / 100 = −0.450` points.

Under the close check the six trusted differences, sorted in paise, are
`−70, −65, −45, −40, +15, +25`. Their median is −42.5 paise. The seventh
order has a trusted earlier gap of 20 paise and an untrusted later gap.
Any nonnegative later gap gives a difference of at least −20 paise.
Whatever its value, the fourth observation among the seven must therefore
be −40 paise. This explains why the trusted-only median can lie outside
the fixed-membership bounds.

### What do the bounds cover?

The [implementation](../src/indiaopts/paired.py) gives a trusted gap the interval
`[g, g]` and an untrusted gap `[0, +∞]`. Let `a` denote the earlier interval
and `b` the later one. Each paired difference lies between
`b.lower − a.upper` and `b.upper − a.lower`. Take the median of all lower
endpoints and the median of all upper endpoints. These bound the median
because raising any single value cannot lower a sample median. For even
samples the two middle values are averaged. This can yield half a paisa.

The bounds are conservative. Shared legs, tick restrictions and a revised
admission decision could constrain replacement values together. The interval
does not establish that every point inside it is attainable. Infinity means
the assumptions impose no finite limit. A bound touching zero leaves the
sign ambiguous. An empty sample has no median. A rejected or absent
observation contributes only to coverage at the clock where it is missing.

### How much depends on one date?

Each strategy-date contributes one observation regardless of quantity. The
first date appears twice because two strategies use the same long leg.
The deletion check removes **all** references on one represented date at a
time. Removing the first date moves the ordinary close bounds to
`[−0.200, +0.150]`. Each of the other five deletions keeps the upper bound
negative. This is a sensitivity check. It assumes no independence of
strategies or dates and supplies no statistical confidence level.

### Why test both legs?

On the second invented day, the early long and short closes are each
20 paise above their own daily close. Their changes cancel. The daily net
price fits inside the minute spread range even though both daily leg
prices lie below their individual minute lows.

For a long in `[a, b]` and a short in `[c, d]`, the net range is
`[a − d, b − c]`. Each clock's support counts compare this net test
against requiring **every** daily price to fall in its own leg range.
Both checks use inclusive endpoints, screen the full bar at minimum,
and also require verified terms in the terms row. They use each clock's
own eligible sample, including one-clock orders.

Bars do not reveal whether extrema occurred together, which side traded,
the available bid or offer at a given instant, queue position or available
quantity at a price. A volume total may include many unrelated trades.
Neither test establishes an executable spread, a fill, a return or an
optimal entry time.

## Replay an authorized local file

Keep inputs and derived outputs outside the repository. Supply a UTF-8 CSV
for one underlying and one source convention per run. Normalize the minute
labels and volume units before loading. Establish the original admission
rules independently and retain failed attempts. This audit takes those
decisions as given. It cannot infer missing orders or verify the source.

```sh
python examples/paired.py path/to/legs.csv
python examples/paired.py path/to/legs.csv --json
```

Use the exact header and order below. Each row represents **one leg at one
clock**. Include every intended leg at both clocks, even after rejection.

```csv
strategy,stamp,expiry,right,strike,side,units,tick,daily_close,daily_ok,minute_ok,preopen,open,high,low,close,volume
```

| Column | Input contract |
| --- | --- |
| `strategy` | Nonempty research label. One intent per strategy and local session date. |
| `stamp` | ISO local minute label including seconds and explicit UTC offset, such as `2030-04-01T15:15:00+05:30`. Only 15:15 and 15:20 IST are accepted. Use the same bar convention at both clocks. |
| `expiry`, `right`, `strike` | ISO date on or after the session, `C` or `P`, and positive integer strike in paise. These three fields identify a contract within the single underlying. |
| `side`, `units` | `1` for long or `-1` for short. Positive integer intended units after converting lots. This example supports equal units across legs. |
| `tick` | Positive integer tick in paise for that contract and day. The example assumes five paise. |
| `daily_close` | Fixed daily reference in positive integer paise. May be empty if the daily attempt failed. |
| `daily_ok`, `minute_ok` | Original order-level admission flags, each `0` or `1`. Repeat the daily flag on all rows for an intent and the minute flag on every leg of that clock. |
| `preopen` | `1` only if the dated contract, tick and lot terms were verified before the session. Otherwise use `0`. |
| `open`, `high`, `low`, `close`, `volume` | Positive coherent integer prices in paise and nonnegative integer traded units. An accepted minute requires positive volume on each leg. For a missing bar leave all five fields empty and use `minute_ok=0`. |

The loader rejects malformed rows. Comparison rejects duplicate legs,
differences in contract sets or sides between clocks, inconsistent units,
and contradictory daily or minute data for contracts shared by strategies.
Resolve duplicate or conflicting source records before replay. An absent
clock row is an input error. An explicit rejected clock preserves the
intended denominator.

### Python and JSON results

```python
from indiaopts.paired import compare, read_legs

reports = compare(read_legs("classroom.csv"))
full = next(
    r for r in reports
    if r.strategy is None and r.cohort == "ordinary" and r.screen == "bar"
)
print(full.paired.lower, full.paired.upper, full.paired.sign)
for day, remaining in full.deletions.items():
    print(day, remaining.members, remaining.sign)
```

Each strategy and the pool (`strategy=None`) produce six reports.
`early`, `late` and `paired` contain the eligible member count,
negative, zero and positive counts among trusted observations, their
median and the lower and upper bounds. Only `paired` uses signed
differences. `early_support` and `late_support` count assessed orders,
net containment and all-leg containment. `deletions` maps each represented
date to the remaining paired estimate, including any empty result.

In JSON, point values are decimal strings including `"Infinity"` and
`"-Infinity"` for open limits. Missing estimates and the pooled strategy
use JSON `null`. The export includes `sign`, `trusted`, `only_early`,
`only_late` and `neither`. The number of orders that qualify at both
clocks is `paired.members`.
