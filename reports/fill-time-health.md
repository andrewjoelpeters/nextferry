# How closely can we time a reported full boat?

At five minutes before scheduled departure, 387 of 512 scorable seasonal fill-time forecasts landed between the last positive count and the first reported zero. The typical interval between those observations was five minutes. On 39 occasions the first zero was already visible before the forecast said the boat would fill. Estimates at or before the last positive count were early on 86 occasions.

| Archive | Lead (min) | Timed forecasts issued | Bracketed | Early | Late | Median interval width (min) | Median minimum error (min) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Aug 2025–Mar 2026 | 5 | 849 | 512 | 86 | 39 | 5.0 | 0.0 |
| Aug 2025–Mar 2026 | 15 | 1,228 | 718 | 272 | 115 | 5.0 | 0.4 |
| Aug 2025–Mar 2026 | 30 | 792 | 516 | 194 | 145 | 5.0 | 2.2 |
| Jun–Jul 2026 | 5 | 83 | 35 | 4 | 3 | 5.1 | 0.0 |
| Jun–Jul 2026 | 15 | 133 | 66 | 16 | 8 | 5.1 | 0.0 |
| Jun–Jul 2026 | 30 | 89 | 43 | 11 | 11 | 5.0 | 0.3 |

Each row measures forecasts issued as “filling” with a projected time. Conditional delay warnings are scored separately. The algorithm times the observed positive-to-zero transition by the vessel’s recorded departure. It requires a positive count at issue, the same assignment and deck, and usable readings at most seven minutes apart up to the first zero. An early forecast is at or before the last positive observation. A late one is after the first zero. The minimum error is the distance outside those bounds. Zero minutes means compatible with the observed interval. A transient zero and reopening between polls can go unseen.

Bracketing is conditional on later observing a zero. Unresolved trips, confirmed open departures and gaps contribute to the difference between issued and bracketed. Forecasts at different leads can refer to the same sailing. The unfiltered historical capture uses schedule in place of a live departure estimate and lacks the display flag for drive-up space. These are retrospective replay results. Individual boarding time is outside this measurement.

Run `uv run python -m scripts.backtest_drive_on /path/to/ferry.db --source archive --lead 5 15 30` on the seasonal index and the June–July database. New daily reports include these measures for the published forecast; the health dashboard shows coverage, bracket width and directional misses.
