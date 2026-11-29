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
