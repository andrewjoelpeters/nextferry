# An independent seasonal test of two forecast changes

The local historical WSDOT capture directory spans August 8, 2025 through March 13, 2026. Its 127,816 files are separate from the June–July 2026 SQLite data used to design the drive-on sensitivity warning and docked-departure challenger. The index uses the capture filename for Pacific receipt time, omits 48 ambiguous fall-clock files, keeps the four tracked directions, and resolves departure labels only when underway observations agree on the departure second. It includes 418,153 space observations, 212,454 vessel snapshots, and 18,967 consistent departure assignments. The maximum labeled delay was 88.7 minutes. The historical space collector selected the next two departures per direction; the 20,058 observed assignments measure feed coverage only among captured slots. This archive still cannot establish accuracy on multi-hour cancellations or unobserved sailings.

### Drive-on sensitivity

Five minutes before schedule, 4,360 of 20,058 assignments had resolved forecasts. The original trend rule gave an unconditional room call to 3,834 of them. Of those, 225 later reached zero (5.87%). The fixed five-minute sensitivity rule in PR #108 flagged 228 of those resolved calls. Of the flagged calls, 125 reached zero (54.8%); 103 retained space. The remaining unqualified room calls reached zero 100 times among 3,606 (2.77%). That is about a 2.1-fold reduction in the conditional error rate, with a narrower unconditional-room group. Total scored coverage is unchanged. Of 832 warnings issued, 604 had unresolved outcomes. At 15 and 30 minutes, only 774 and 562 assignments respectively received a scorable call. The archive substitutes schedule for the live departure estimate and lacks the upstream display flag.

### Docked departures

I froze the adjustments learned from June data: two minutes on Seattle–Bainbridge and five on Edmonds–Kingston. For every eligible overdue at-dock capture under the historical clock baseline, I added that route’s fixed offset and compared both times with the same actual departure. The seasonal data were outside the design sample.

| Route | Matched polls | Absolute error (min), original → adjusted | Predictions over 10 min later than actual | Predictions over 10 min earlier than actual |
|---|---:|---:|---:|---:|
| Seattle–Bainbridge | 11,239 | 6.51 → 5.20 | 2 → 3 | 2,702 → 2,092 |
| Edmonds–Kingston | 8,168 | 5.18 → 4.47 | 69 → 80 | 1,214 → 525 |

Both routes reduce average error while increasing costly late estimates. Keep paired live scoring before promotion. Polls within a sailing share an outcome. This is an out-of-period historical comparison; prospective performance remains open.

### Reproduction

From the repository, create a new offline database with `uv run python -m scripts.index_public_archive /path/to/captures /tmp/seasonal.db`. The index contains only offline fields for evaluation and is separate from the collector database. On PR #108 use `uv run python -m scripts.backtest_drive_on /tmp/seasonal.db --source archive --lead 5 15 30`. For docked departures, use PR #102's `scripts.backtest_overdue_dock.samples` to obtain clock and actual times, apply the fixed offsets above by route, and score signed differences in minutes. The fitted training split command would refit the offsets and answer a different question.
