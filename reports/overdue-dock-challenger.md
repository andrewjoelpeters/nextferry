# When a docked boat is already late

On the June 19–July 3 local archive, I compared leaving in the current minute with a small allowance for remaining dwell. I used snapshots from the two active routes with matching vessel, schedule and terminal direction, while the vessel was still reported at dock after schedule and its ETA turnaround floor had elapsed or was unavailable. The target is the recorded actual departure. A stale report received after departure still counts against the forecast. Archived observations are roughly five minutes apart. Long delays contribute more observations.

Using service dates before June 26, the lower third of remaining time rounded to five minutes on Edmonds–Kingston and two on Seattle–Bainbridge. This quantile weights estimates after the actual departure twice as heavily as equally early estimates. On the later service dates:

| Route | Test polls / sailings | MAE, clock → candidate | More than 10 minutes late | More than 10 minutes early |
|---|---:|---:|---:|---:|
| Edmonds–Kingston | 346 / 212 | 5.36 → 3.69 min | 1 → 3 | 53 → 17 |
| Seattle–Bainbridge | 473 / 208 | 8.12 → 6.68 min | 6 → 6 | 149 → 114 |

The training and evaluation cover a short period and the historical baseline reconstructs only the overdue-clock branch. Reproduce with `python -m scripts.backtest_overdue_dock data/ferry.db --split 2026-06-26`. The day split uses the Pacific 3 AM boundary. The results are exploratory.

The collector records both the current published estimate and a prospective challenger for explicitly docked overdue assignments when the baseline is in the current minute. Both estimates refer to the same issue time and eventual departure. The rider still sees the published estimate. Run `python -m scripts.backtest_overdue_dock data/ferry.db --prospective` on a collector database. Check each direction's issued and resolved counts, distinct sailings, error and costly late calls. Reports after the true departure indicate stale dock observations. A candidate needs to improve on independently collected service days at comparable coverage without increasing costly late calls before promotion.
