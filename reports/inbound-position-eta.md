# Can vessel progress catch an unusually late arrival estimate?

Collect the position estimate alongside the current prediction. At 15 minutes before schedule, it corrected six of 48 forecasts more than ten minutes late against the recorded departure clocks in the December and January–March validation blocks. Only two corrections had corroborating departure windows, and neither held throughout its window. It added no forecasts more than five minutes early against the recorded winter clocks. In the smaller June–July block it corrected no large late forecasts and added one forecast more than five minutes early. The movement estimate needs live paired scoring before it can set a rider's departure time.

| At 15 minutes before schedule | Issued in both | Resolved in both | Changed among resolved | Over 10 min late | Over 10 min early | New over 5 min early |
|---|---:|---:|---:|---:|---:|---:|
| Aug–Nov 2025, development | 3,134 | 3,053 | 7 | 49 → 45 | 121 → 121 | 0 |
| December 2025 | 709 | 668 | 5 | 11 → 8 | 14 → 14 | 0 |
| January–March 2026 | 1,488 | 1,431 | 6 | 37 → 34 | 32 → 32 | 0 |
| June–July 2026, receipt-time sensitivity | 458 | 453 | 3 | 7 → 7 | 20 → 20 | 1 |

At 10 minutes, the December and January–March blocks combined fell from 49 to 45 large late estimates across 912 outcomes. At 5 minutes, they fell from 26 to 24 across 520. The largest early-error counts stayed the same, and each cutoff introduced one new estimate more than five minutes early in those two blocks. Results from different cutoffs can reuse the same sailing.

## One replay

At the January 30 cutoff of 5:20 p.m., Tacoma was nearing Bainbridge from Seattle. The vessel source clock was 5:18:30 and the archived receipt was 5:18:35. WSF's arrival estimate of 5:51 led to a 6:01 p.m. estimate for the scheduled 5:35 return. The vessel's position put the buffered arrival ceiling at about 5:34. The existing turnaround model then estimated a 5:44 departure. WSF recorded 5:46:23. A collector replay retained 6:01 on the board and preserved the 5:51 agency arrival for reminders, with 5:44 recorded in the saved shadow row.

## Inputs and limits

- Consider only a boat underway on the exact preceding assignment with an accepted WSF ETA. Require an explicit vessel clock from the last three minutes, no earlier than the reported dock departure and no later than the fleet receipt. Reject speeds outside 8–29 knots and positions outside the route corridor, within 800 meters of the origin, or too far from the origin for the elapsed time at 18 meters per second with a 500-meter allowance. Check age again at outlook generation, and omit cancelled or ambiguously assigned sailings.
- Scale the normal crossing time by straight-line distance remaining. Reserve five minutes for terminal approach and allow five minutes beyond the position estimate before suggesting a change. These constants are development choices from the earlier archive. Apply the same turnaround model as the existing estimate. Save an alternate only if the resulting departure estimate is earlier. The live estimate, arrival reminder and drive-on forecast use the current departure logic.
- Reconstruct the forecast at the cutoff using the latest eligible public vessel and space receipts, require the same unique vessel assignment and use the same subsequent WSF departure for both variants. The historical replay uses the normal crossing when timetable details are unavailable. The legacy summer archive has location and speed but no original position clock. The summer check uses receipt time as a proxy and reports separately. WSF positions and departure records can disagree, and the available disruptions do not establish behavior during genuine multi-hour crossings. [WSF vessel locations](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html) · [WSDOT terminal coordinates](https://wsdot.wa.gov/publications/manuals/fulltext/M3082/AppendixX.pdf)

## Reproduce the archive test

Use the public archives and the same #146 archive reader checkout as the [ETA guard](inbound-eta-guard.md).

```sh
uv run python -m scripts.replay_inbound_position /path/to/seasonal.db /path/to/summer.db /path/to/captures \
  --reader-worktree /tmp/nextferry-archive-reader --lead 15
```

Run with `--lead 10` and `--lead 5` for the other cutoffs.

Add `--departure-movement /path/to/movement.jsonl` with the [public movement audit](https://github.com/andrewjoelpeters/nextferry/pull/151) for the same archive. The sensitivity report keeps the vessel and scheduled assignment fixed. It varies the departure time between the last docked and first confirmed outbound observation when that entire window follows the forecast cutoff. A possible change occurs at some time in the window. A certain change holds throughout it.

| 15-minute validation | Shared scored | With supported window | Recorded late corrections with / without window | Possible / certain late corrections | Possible / certain new >5-minute early misses |
|---|---:|---:|---:|---:|---:|
| December | 668 | 283 | 1 / 2 | 1 / 0 | 1 / 0 |
| January–March | 1,431 | 644 | 1 / 2 | 1 / 0 | 0 / 0 |

The position evidence leaves four of the six recorded-clock gains without a tested window and the other two sensitive to the clock. One supported window also allows a new early miss. The June–July replay had no overlapping audited windows. These counts support continuing the prospective shadow, with exact departures and movement checked alongside the existing forecast.

## Score saved forecasts

Run directly against a read-only collector export from this release after a Pacific service day has completed.

```sh
uv run python -m scripts.score_position_eta_shadow /path/to/collector.db \
  --start 2026-12-01 --through 2026-12-01 --check
```

The scorer uses the most recent outlook generated at or before the scheduled 15-minute cutoff, up to six minutes old. It uses fractional generation clocks and declines to score issues without them. The saved estimate and position candidate share one archived row, one exact vessel assignment and one recorded departure. A missing position candidate keeps the saved estimate in both policies. Check `scored_changed` to see how many of the shared outcomes actually tested the challenger. The counts distinguish estimates over ten minutes late, estimates over five minutes early, wrong vessels and unsupported slots. The slot inventory comes from the retained outlooks and timetable attachments. `--check` requires a resolved departure on the final service day. Zero changed forecasts can still be a healthy collection day.

This comparison measures the position challenger against the guarded forecast. It needs prospective changes across multiple service days before it can support a rider release. For a next-boat order comparison, materialize the alternate archive as follows.

Once the shadow collector has run, materialize a departure-only comparison archive. The command preserves the original issue times and other fields and rejects an outlook whose payload clock disagrees with its archive key. Evaluate departure changes separately from drive-on outcomes because the copied drive-on forecasts were computed against the original departure estimates.

```sh
uv run python -m scripts.materialize_position_eta_shadow /path/to/reference.db /path/to/candidate.db
```

Use the [paired scorecard](https://github.com/andrewjoelpeters/nextferry/pull/140) or [next-departure scorer](https://github.com/andrewjoelpeters/nextferry/pull/143) to compare the two archives. Review new early and late errors, unresolved forecasts, and the number of distinct sailings changed. The paired 15-minute scorecard is the promotion gate for the primary late-departure metric.
