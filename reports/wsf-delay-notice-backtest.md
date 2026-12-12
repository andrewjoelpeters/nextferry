# Should WSF delay notices change a departure estimate?

Keep the WSF delay notice as attributed context. In these two archives, treating the notice as a per-sailing ETA increased the risk of telling a rider the boat would leave after it actually did. A 25% blend had mixed results. A vessel-specific upper cap moved one large late error into range in the seasonal archive and increased large early errors by six. Neither archive supports using these rules to change rider forecasts.

## Paired results at 15 minutes before schedule

| Policy | Aug–Mar mean absolute error | Aug–Mar >10 min late / early | June–July mean absolute error | June–July >10 min late / early |
|---|---:|---:|---:|---:|
| Reconstructed vessel estimate | 6.33 min | 9 / 46 | 8.51 min | 3 / 18 |
| WSF stated delay or midpoint | 8.01 min | 43 / 63 | 9.62 min | 6 / 17 |
| Quarter-weight blend with turnaround floor | 6.48 min | 13 / 49 | 8.38 min | 3 / 19 |
| Cap only for a named vessel | 6.53 min | 8 / 52 | 8.66 min | 3 / 18 |

All four policies are scored on the same 307 seasonal sailings and 60 summer sailings, with notices linked to 99 and 19 distinct bulletin IDs respectively. There were 322 and 64 issued estimates before matching outcomes. The seasonal sample includes 73 named-vessel and 234 route-wide notices. On the route-wide slice, replacing the vessel estimate with the stated midpoint increased large late errors from 6 to 37. On named-vessel notices it increased them from 3 to 6. In the summer archive there were 10 named-vessel and 50 route-wide sailings.

Disagreement was a weak potential confidence signal. When the midpoint and vessel estimate differed by more than 10 minutes, the vessel estimate missed by more than 10 minutes on 8 of 34 seasonal sailings and 6 of 15 summer sailings. When the two estimates agreed within 10 minutes, it missed on 47 of 273 and 15 of 45. These groups cover overlapping incidents. The point estimates are too sparse to calibrate a rider warning. The agency's stated number or range included the subsequent recorded delay on 56 of 307 and 15 of 60 sailings. The headline describes a current operating delay and carries no defined coverage target for future trips.

## Cohort and limits

We retrieved surviving public records from WSF’s account, then matched the repository URI and CID with the public index. The newest included route post with an index timestamp up to 45 minutes old is considered at each decision. A newer included recovery, unrecognized notice or nonmatching vessel prevents fallback to a prior notice. The only numeric forms used are explicit reports about both vessels or a named vessel. All posts known today are subject to deletion, filtering, and edits. Public index timestamps are the earliest assumed availability in this retrospective experiment. We have no evidence of earlier NextFerry receipt.

The latest archived fleet snapshot must predate the cutoff by at most six minutes. The slot must match a unique docked assignment or a recent, unique assignment in the latest terminal-space snapshot. The scorer selects the vessel before reading the outcome. Matching vessel state gives the turnaround floor or the preceding trip's departure carryover and crossing. The study reuses the app's ETA turnaround calculation, with typical crossing when the archive lacks the timetable's crossing. Intervening assignments block the immediate-return estimate. Recorded intervening movements and conflicting or missing outcome clocks leave the result unscored. Earlier archives lack a complete dated timetable, so the paired accuracy sample is conditional on an operated, resolved sailing. This does not estimate live accuracy, alert lead time, cancellations, or multi-hour holds. Repeat on fresh exact forecast/alert archives before changing the rider experience.

## Reproduce

Use the [indexed public vessel archive](seasonal-archive-validation.md) for the August–March database and the separate June database for the summer results. The post downloader accepts an inclusive UTC start date and an exclusive end. Preserve the input files when comparing a change. [Record identity and timestamp format](https://atproto.com/specs/tid) · [WSF communications channels](https://apps.wsdot.wa.gov/travel/washington-state-ferries/about-us)

```sh
uv run python -m scripts.fetch_wsf_delay_notices 2025-08-08 2025-10-01 > aug.jsonl
uv run python -m scripts.fetch_wsf_delay_notices 2025-10-01 2025-12-01 > oct.jsonl
uv run python -m scripts.fetch_wsf_delay_notices 2025-12-01 2026-02-01 > dec.jsonl
uv run python -m scripts.fetch_wsf_delay_notices 2026-02-01 2026-03-15 > feb.jsonl
uv run python -m scripts.backtest_wsf_delay_notices seasonal.db aug.jsonl oct.jsonl dec.jsonl feb.jsonl
uv run python -m scripts.fetch_wsf_delay_notices 2026-06-19 2026-07-04 > june.jsonl
uv run python -m scripts.backtest_wsf_delay_notices summer.db june.jsonl
```
