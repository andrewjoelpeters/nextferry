# Can we give a reliable “room likely” answer earlier?

Take the 21-minute window plus a low-risk check into prospective evaluation. At the 15-minute decision cutoff, the latest archived space count often arrived several minutes earlier. Reconstructing the forecast at that receipt put the scheduled departure outside the current rule’s window. The current 15-minute rule almost always left those cases without a room call. Widening the window creates thousands of early calls, but 18 of 168 resolved summer calls later reported zero. Limiting the wider rule to a modeled zero risk of at most 5% reduced that figure to 1 of 126 while still providing substantially more answers.

## Fifteen minutes before schedule

| Holdout | Rule | Room calls / eligible | Resolved room calls | Later reported zero | Known-open cases with no room call |
|---|---|---:|---:|---:|---:|
| Jan 5–Mar 13 | Current | 13 / 5,634 | 4 | 0 | 1,237 |
| | Wider window | 4,967 / 5,634 | 1,247 | 43 | 37 |
| | Wider + at most 5% risk | 4,061 / 5,634 | 1,049 | 2 | 194 |
| Jun 19–Jul 3 | Current | 3 / 1,210 | 0 | — | 160 |
| | Wider window | 984 / 1,210 | 168 | 18 | 10 |
| | Wider + at most 5% risk | 723 / 1,210 | 126 | 1 | 35 |

“At most 5%” is an internal model threshold. These archives do not justify printing probability estimates to riders. Only about one quarter of the eligible winter sailings and one fifth of the eligible summer sailings had a resolved outcome. A later zero is observable immediately. An open outcome requires sufficiently frequent positive readings through departure. Most room calls remain unresolved, and the summer false-room result rests on one resolved miss. The highest summer miss rate without the guard was at Edmonds, where 10 of 47 resolved room calls reached zero. The guard issued room on 33 resolved cases there, with zero observed misses.

## Keep the current five-minute coverage

Five minutes before schedule, the 5% filter would have reduced misses from 25 to 0 in winter and from 5 to 1 in summer. The resolved room-call counts also fell, from 1,238 to 1,084 and from 156 to 137. The number of known-open sailings without a room call rose from 47 to 176 in winter and from 10 to 25 in summer. Keeping five-minute room coverage means leaving that policy in place and testing the earlier call separately.

## Test the exact public board at 15 minutes

The December 2 public pilot covered four 7:55 a.m. Pacific sailings. The selected 7:39:47 board was received before the 7:40 decision. A missing space issue had reset all four loading histories to less than five minutes. The frozen earlier-room candidate added no calls on those published inputs. The first public board offering room on all four arrived at 7:41:17. [Public pilot evidence](https://github.com/andrewjoelpeters/nextferry/pull/201)

| Replay at the 15-minute cutoff | Room calls |
| --- | ---: |
| Published forecast | 0 of 4 |
| Earlier-room candidate using the published history | 0 of 4 |
| Restore the two missing reports and keep the published room window | 0 of 4 |
| Restore the reports and apply the frozen earlier-room candidate | 2 of 4 |

The diagnostic replay used raw WSF counts received before the missing issues at 7:19 and 7:34. It required the same direction, scheduled time, vessel and deck. It preserved the exact published departure estimate and allowed the 21-minute window only when the existing guarded candidate permitted room. The resulting additions were Seattle toward Bainbridge and Edmonds toward Kingston. This assumes those two collector gaps could have been recovered. [Space-feed retry experiment](https://github.com/andrewjoelpeters/nextferry/pull/202)

All four boats still had positive WSF space reports close to departure. This pilot measures coverage and the interaction between input continuity and the forecast window. It supplies no observed fills to test the reliability of the two additional calls.

To reproduce the diagnostic from the public capture, select the latest board received by 7:40 a.m. Pacific. Its issue time is 7:39:04. Use the first receipt of each earlier distinct issue and keep the points and gap markers that were visible by that cutoff.

1. For the missing issues at 7:19:06 and 7:34:03, take the latest valid terminal-space response received before the issue. The matching raw responses arrived at 7:18:47 and 7:33:47. Substitute the same-sailing, same-deck count at the original issue time. Remove the break at the next valid count only if its assignment and deck are still the same. Keep every other break.
2. Pass the retained segment to `forecast_with_evidence` with the original issue time and published departure estimate. Use the 15-minute window for the restore-only comparison and 21 minutes for the widened comparison when the 15-minute rule abstains outside its window.
3. Apply `earlier_room_model.json` without refitting. Use the selected board's count and capacity, the original schedule and the preceding-slot evidence available within the capture. Accept an added room call only when the widened rule offers room and the internal risk passes the frozen 5% gate.

## Collect live cases with a chance of reaching zero

Rank prospective capture windows by how often eligible sailings later showed a zero across two historical periods. Here an eligible sailing had a usable positive report at the 15-minute cutoff. The counts retain unresolved outcomes in the denominator. Use these windows to deliberately seek fill events and track those results separately from a representative service-day sample.

| Departure origin and scheduled time (Pacific) | Jan 5–Mar 13 observed zero / eligible | Jun 19–Jul 3 observed zero / eligible | Unresolved across both |
| --- | ---: | ---: | ---: |
| Edmonds, weekdays 3–6 p.m. | 23 / 186 on 16 days | 9 / 33 on 6 days | 158 |
| Kingston, weekends 9 a.m.–noon | 16 / 68 on 10 days | 7 / 14 on 3 days | 46 |
| Seattle, weekdays 3–6 p.m. | 17 / 177 on 11 days | 6 / 35 on 3 days | 150 |
| Kingston, weekends 3–6 p.m. | 14 / 65 on 9 days | 6 / 16 on 3 days | 51 |

Start with weekday afternoons at Edmonds for repeat observations across service days and weekend mornings at Kingston for a complementary direction and demand pattern. Begin the board and terminal-space [capture](https://github.com/andrewjoelpeters/nextferry/pull/201) before the first 30-minute cutoff and follow each selected sailing through its recorded departure. Reproduce the historical windows with either index and its matching start date.

```sh
uv run python -m scripts.summarize_fill_capture_windows /path/to/seasonal.db --start 2026-01-05
uv run python -m scripts.summarize_fill_capture_windows /path/to/june-july.db --start 2026-06-19
```

## Reproduce and validate

The archive selects one positive count per directional scheduled slot, at the last receipt no later than the forecast cutoff and at most six minutes earlier. The trend sees the same counts and the departure estimate is replaced with schedule. The experiment extends the room and timing-sensitivity windows from 15 to 21 minutes, retaining the five-minute delay buffer. It calls room only if the slope rule agrees and the frozen probability estimate is at or below the selected limit. The probability uses direction, remaining capacity, weekday/weekend, time of day, and the earlier sailing’s reported count when known.

For each lead, fit the calendar model on service dates before Dec 29, 2025. Both test blocks use the same fit. The frozen training sets contain 2,890 resolved examples at five minutes and 3,156 at fifteen minutes. The command reports those counts and rejects training without resolved outcomes. The report includes the 2.5%, 5%, 10% and 20% cutoffs and per-direction counts. The 5% choice is exploratory across these holdouts. Freeze it before testing fresh outlooks. A prospective comparison should use the actual saved departure estimate and the original space receipt and score by direction, week and disruption status.

```sh
uv run python -m scripts.benchmark_room_horizon /path/to/seasonal.db \
  --test-start 2026-01-05 \
  --holdout /path/to/june-july.db --holdout-start 2026-06-19
```

Build the seasonal database from local WSF captures using the [public archive index](seasonal-archive-validation.md).

## Score the candidate on saved outlooks

The frozen 15-minute model is `earlier-room-15m-v1`. The scorer pairs the published rule and an additive candidate on the same saved outlook. Existing room calls count for both. The candidate only adds a room call where the original forecast had no room call because the live departure estimate was outside the 15-minute window. It verifies that the saved loading segment reproduces the original trend, that the estimate is within 21 minutes, that the five-minute delay buffer still permits a room call, and that the retrospective model risk is at most 5%.

Use the latest complete outlook at or before the scheduled 15-minute cutoff, at most six minutes old. Omitted, ambiguous, cancelled, or invalid rows at that issue do not fall back to an earlier forecast. The scorer uses the actual saved departure estimate and finds the previous visible slot in the same direction from saved outlooks up to that issue. A latest previous-slot report that is invalid or too old leaves the previous-slot signal unknown. Reused public departure and space checks resolve later zeros and sufficiently observed open departures.

```sh
uv run python -m scripts.score_earlier_room /path/to/ferry.db --day 2026-12-01
```

The report includes published and guarded-policy totals, unguarded and guarded additions, resolved outcomes, later zeros, known-open outcomes with no room call, and missing evidence by direction. It also counts missing or truncated loading traces and sailings that had already departed at the cutoff. All four directions are present even on a day with zero eligible forecasts. Run it while the complete outlooks are retained. Record enough independent service days and busy-direction outcomes to measure the risk and coverage before promoting the candidate or changing the rider view.

For a June 20 smoke run, I reconstructed outlook-shaped rows from public space receipts using schedule in place of live estimates. Of 90 observed slots, 75 had eligible forecasts and 20 had resolved outcomes. The wider rule added 50 room calls and two misses among seven resolved calls. The guard added 32 calls with five resolved outcomes and zero observed misses. This checks the replay joins. A single real December 1 outlook covered nine scheduled slots, none with a current issue at the 15-minute cutoff. A separate 12:24 a.m. local capture from the public feeds contained no upcoming rows. Neither capture provided eligible prospective evidence.

Regenerate the frozen artifact from the same seasonal index with:

```sh
uv run python -m scripts.benchmark_room_horizon /path/to/seasonal.db \
  --test-start 2026-01-05 --write-model scripts/earlier_room_model.json
```

## Build a candidate archive for the paired scorecard

Create a new file from the reference collector’s saved outlooks.

```sh
uv run python -m scripts.replay_earlier_room_candidate /path/to/reference.db /path/to/candidate.db \
  --start 2026-12-01 --through 2026-12-07
```

The replay preserves every archived outlook issue and the received data. It applies the candidate only within 15–21 minutes of schedule for slots on the requested Pacific service dates. A guarded room call carries its model version, internal risk estimate and preceding-slot evidence. Conflicting assignments, already published room calls, and missing or incomplete traces are left as received. The command writes a separate file and refuses to replace an existing archive.

Use the same dates to compare the archives with the [paired scorecard in PR #140](https://github.com/andrewjoelpeters/nextferry/pull/140).

```sh
uv run python -m scripts.prediction_scorecard /path/to/reference.db /path/to/candidate.db \
  --start 2026-12-01 --through 2026-12-07
```

The June 20 reconstructed input produced 301 candidate outlooks at the original issue times. The replay added room calls in 33 of those outlooks, with 37 additions across issues. The scorecard chooses one issue per slot. It paired 83 of 90 slots, with zero room calls under the original rule and 32 under the candidate at the 15-minute cutoff. Five of the added calls resolved and none reached zero. The reconstruction used schedule in place of live departure estimates and lacked dated timetable snapshots. It verifies the two commands agree on the comparison and leaves prospective performance open.
