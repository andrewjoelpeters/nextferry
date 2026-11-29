# Using the inbound crossing to estimate an overdue departure

A docked ferry can be five minutes overdue because it arrived late, or because it has already spent a long time loading. The previous crossing helps distinguish those cases. On 822 summer Seattle–Bainbridge polls where the prior crossing and a consistent departure label were available, the existing overdue-clock baseline missed by an average of 7.44 minutes. The inbound estimate missed by 4.35 minutes. It also gave riders a departure time over two minutes too late on 76 polls, compared with one for the clock.

| Period and route | Eligible dock polls | With inbound evidence | Paired polls (sailings) | Mean absolute error in minutes, clock / fixed / inbound | Over 2 min late, clock / fixed / inbound | Over 10 min early, clock / inbound |
|---|---:|---:|---:|---|---|---|
| Jan–Mar, Seattle–Bainbridge | 2,909 | 2,659 | 2,579 (1,683) | 5.04 / 3.91 / 3.02 | 1 / 130 / 301 | 428 / 152 |
| Jan–Mar, Edmonds–Kingston | 2,270 | 1,826 | 1,784 (1,312) | 4.80 / 4.70 / 3.32 | 1 / 1,101 / 118 | 256 / 135 |
| Jun–Jul, Seattle–Bainbridge | 979 | 850 | 822 (383) | 7.44 / 5.97 / 4.35 | 1 / 23 / 76 | 242 / 97 |
| Jun–Jul, Edmonds–Kingston | 1,040 | 930 | 924 (403) | 8.27 / 5.59 / 5.07 | 0 / 262 / 45 | 310 / 156 |

For each eligible docked poll we look back at the latest strictly earlier underway receipt for that vessel. It must be traveling the reverse direction on a recent earlier assignment. Its actual departure gives two inputs available at forecast time: minutes elapsed since it left the other terminal and how late it left. The model looks up a conservative remaining-time estimate from similar observations. Sparse cells borrow from broader groups. The fixed comparator adds two minutes on Seattle–Bainbridge or five minutes on Edmonds–Kingston.

The table was fitted from pre–Dec 29, 2025 observations. The first evaluation block starts Jan 5, 2026. The eight-minute cap was selected after examining exploratory results, so these comparisons are retrospective model development. Across the two archives, neither the clock nor the capped candidate was over ten minutes late on these matched polls. Labels come from WSF departure reports and can disagree with position. Polls within a sailing share an outcome. The archive reconstructs the overdue clock and minimum turnaround; it does not contain every rider-visible prediction or cancellation. There are no conclusions here about multi-hour disruptions.

During continuous history collection, the app records eligible inbound estimates beside the published time and the fixed challenger, with no change to rider estimates. For a prospective decision, compare all three on identical resolved polls by direction, paying attention to two-minute late misses as well as ten-minute misses, issued coverage and unique sailings. An arrival recommendation requires a separate decision about how to weight missed boats.

Run `uv run python -m scripts.benchmark_inbound_dwell /path/to/seasonal.db`. Add `--test-index /path/to/june-july.db` for the second block. The printed offsets should match the frozen live shadow table. For a post-deployment export, use `uv run python -m scripts.backtest_overdue_dock /path/to/ferry.db --prospective`. The inbound version reports published, fixed and inbound results on the same cases.

## What if we penalize a forecast that could make someone miss the boat?

For a ferry still reported at dock past its departure time, adding even one minute can help a rider estimate their wait. It can also tell someone they have a minute they cannot afford. We tried selecting the offset from zero to eight minutes that minimized mean absolute error while adding zero training polls with a forecast more than two minutes after actual departure. Zero minutes was always an option. The grouping, sparse-cell fallback, pre–December 29 training cutoff, embargo and paired test samples follow the benchmark above.

| Period and route | Paired polls | Mean absolute error (minutes), clock / add one minute / constrained fit | Over two minutes late, same order |
|---|---:|---:|---:|
| Jan–Mar, Seattle–Bainbridge | 2,579 | 5.04 / 4.28 / 4.68 | 1 / 26 / 8 |
| Jan–Mar, Edmonds–Kingston | 1,784 | 4.80 / 4.07 / 4.58 | 1 / 11 / 2 |
| Jun–Jul, Seattle–Bainbridge | 822 | 7.44 / 6.58 / 6.94 | 1 / 3 / 1 |
| Jun–Jul, Edmonds–Kingston | 924 | 8.27 / 7.36 / 7.75 | 0 / 0 / 1 |

Repeated polls emphasize long waits. Counting just the first eligible, resolved poll with inbound evidence for each sailing, the constrained fit reduced average error in all four blocks. Winter Seattle–Bainbridge had two estimates more than two minutes late against one for the clock across 1,683 sailings. The other three blocks tied the clock on that threshold. This is a forecast-error threshold; the archive cannot tell whether someone missed a boat.

The added restriction reduced large late errors relative to the original inbound candidate on the two-minute metric, while sacrificing most of its average-error improvement. It failed to preserve the baseline’s late-call count across the later service dates. This retrospective sensitivity check reuses evaluation blocks already seen during development. Keep the alternative offline. A promotion decision needs fresh paired service days and a rider-facing distinction between estimated departure and how late someone can safely arrive.

Add `--tradeoff` to the benchmark commands above to reproduce the trained offsets, the three-way comparison and the first-poll-per-sailing results.

## Could we show a departure window instead?

The previous crossing narrowed the estimated window in every evaluation block. A shorter window sometimes excluded more departures. On winter Seattle–Bainbridge, its average width fell from 17.0 to 8.9 minutes while retaining 81.3% coverage. On summer Edmonds–Kingston, incorporating the inbound crossing improved coverage from 64.5% to 73.4%, still below the 80% target.

![Average departure window width and coverage across four evaluation blocks. The inbound window is narrower in all four. Only winter Seattle–Bainbridge reaches 80% coverage with inbound information.](overdue-departure-windows.svg)

| Period and route | Distinct sailings | Mean width, route only → inbound (min) | Coverage, route only → inbound | Departed before / after inbound window |
|---|---:|---:|---:|---:|
| Winter Seattle–Bainbridge | 1,683 | 16.97 → 8.88 | 82.5% → 81.3% | 195 / 119 |
| Winter Edmonds–Kingston | 1,312 | 11.03 → 6.67 | 77.4% → 77.1% | 196 / 104 |
| Summer Seattle–Bainbridge | 383 | 16.97 → 10.67 | 78.1% → 76.2% | 32 / 59 |
| Summer Edmonds–Kingston | 403 | 11.03 → 9.76 | 64.5% → 73.4% | 18 / 89 |

Both estimates use the first matched overdue forecast per sailing and learn the 10th and 90th percentiles of actual departure minus the reconstructed clock on earlier service dates. The inbound estimate uses the prior crossing’s age and delay, falling back to age or route for groups under 40 sailings. Results use unrounded bounds. The `--tradeoff` output includes average interval score in minutes, which adds ten minutes of penalty per minute that a departure falls outside an 80% window. The inbound estimate improved this score in each block. The 89 late departures in the summer Edmonds–Kingston sample show why a narrow range still needs prospective calibration before it earns a rider-facing probability label.
