# Fill evidence from the public WSF terminal feed

The public observer can now capture the raw WSF terminal-space feed alongside the board and fleet responses. Each request keeps its own start and receipt time. The WSF endpoint provides a drive-up count, a display flag, vessel identity and capacity for selected sailings. Its access code is available from WSDOT registration. [WSF terminal-space API](https://www.wsdot.wa.gov/ferries/api/terminals/documentation/rest.html#terminalsailingspace)

```sh
uv run python -m scripts.capture_public_predictions --url "$NEXTFERRY_URL" \
  --terminal-space --polls 120 --every 30 > public-space.ndjson
uv run python -m scripts.score_public_terminal_space public-space.ndjson --lead 15
```

The report compares the public board at 5, 15 or 30 minutes before schedule to subsequent raw reports through the verified departure of that exact sailing. The scheduled time, direction, vessel ID, vessel name and reported deck capacity must match. Reassignment, a cancelled space record, conflicting reports or a capacity change leave the outcome unresolved. Failed polls, omitted slots, withheld counts and cached responses break the coverage needed to bracket the first zero. An omitted or null count leaves that sailing's count withheld and preserves observations for the other sailings in the response. A later independently received zero can still document zero on the same deck. A positive count after zero is recorded separately.

| Evidence | What the report can measure |
| --- | --- |
| Positive raw receipt followed by zero | An observed transition interval. A public fill point can fall before, within, or after it. |
| Zero without a preceding usable positive | A zero was visible before departure. The left end of the transition is unknown. |
| Selected public board already shows zero | The zero was already visible at the rider cutoff. |
| Positive counts across the capture, including a read near departure | WSF still reported room close to departure. The latest positive count and receipt are retained. |
| Fleet capture ends before the scheduled time without a departure clock | Follow-up ended before schedule and the outcome is still pending in this capture. |
| Gaps, inconsistent assignment, or no eligible departure | Unresolved coverage, retained in the denominator. |

The positive-coverage status requires usable reads from the cutoff through the last pre-departure positive, with no observed gap over two minutes. The intervals bound changes in observed API responses. The terminal-space records lack a per-sailing measurement timestamp, and the feed can miss changes between polls. A positive count close to departure leaves boarding eligibility and the count at actual departure unresolved.

## December 2, 2026 field test

The pilot collected 94 usable public boards, fleet responses and raw terminal-space responses, plus 62 direct vessel responses. The public board issued room forecasts for all four 7:55 a.m. Pacific sailings at the five-minute cutoff and gave no room forecast for any of the four at 15 or 30 minutes. The direct WSF vessel feed and NextFerry's public fleet response agreed on the vessel and recorded departure in each direction. Both reads originate from the same agency telemetry. [WSF vessel-location fields](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html#vessellocations)

| Direction | Recorded departure (Pacific) | Last spaces reported | Seconds before departure |
| --- | --- | ---: | ---: |
| Seattle → Bainbridge | 7:57:29 a.m. | 135 | 11 |
| Bainbridge → Seattle | 7:57:15 a.m. | 44 | 27 |
| Edmonds → Kingston | 7:56:35 a.m. | 105 | 17 |
| Kingston → Edmonds | 7:56:54 a.m. | 48 | 6 |

Across these same four sailings, mean absolute departure error was 86 seconds at the 30-minute cutoff, 101 seconds at the 15-minute cutoff and 123 seconds at the five-minute cutoff. The schedule-only error averaged 123 seconds. No zero was observed for these four sailings. This cycle verifies the joins and shows when the published board began answering the room question. Measuring missed fills requires cycles with observed zeros, and comparing model accuracy requires more service days and shared outcomes.

### A reported count can outlive its sailing

On the later Kingston → Edmonds cycle, Spokane was scheduled for 8:40 a.m. and WSF vessel telemetry recorded it leaving at **8:42:07 a.m. Pacific**. The last public outlook with a room forecast was received at 8:39:53. The next outlook, received at 8:40:23, updated the reported count from 72 to 59 and withheld the room forecast because its estimated departure had elapsed.

The raw terminal feed returned 59 spaces at 8:41:53, then again on four reads after the recorded departure. The last was at **8:43:53**, 106.6 seconds after Spokane left. The sailing was absent on the next raw read at 8:44:23. The capture began after all three decision cutoffs for this sailing. This is a feed diagnostic. Reads received at or after departure are ineligible as fill outcomes. This is a concrete reason to use the vessel departure clock when interpreting the space feed and to avoid treating a newly received count as a current boarding estimate.

## Compare two releases on the same space reports

Replay two revisions against the same [clocked WSF capture](https://github.com/andrewjoelpeters/nextferry/pull/217). Supply both replay outputs and the original capture.

```sh
uv run python -m scripts.score_paired_public_drive_on /tmp/reference.ndjson \
  --candidate /tmp/candidate.ndjson --wsf-inputs /tmp/ferry-inputs.ndjson \
  --lead 5 15 30 > /tmp/paired-drive-on.json
```

Each dated timetable slot in the capture gets a row at each requested scheduled lead. The raw fleet observations identify the vessel and departure. The terminal-space receipts supply one shared deck outcome, even if either board omits the sailing or withholds a forecast. Reports for a different vessel or deck capacity and conflicting reports leave the outcome unresolved. A usable zero at the decision or before confirmed departure can resolve a room call. A positive result requires a fresh reading at the cutoff and uninterrupted evidence through a later positive reading no more than two minutes before departure. A gap can leave the outcome unresolved. The test concerns WSF's reported drive-up space. The road queue and individual boarding outcomes are outside these observations.

Compare room calls issued and room calls resolved on a matching deck. Review zeros already reported at cutoff and zeros reported later. A call with both counts once in the combined total. Coverage also shows calls without a board timetable match and calls still shown after the observed departure. The overlap count shows how many resolutions the two models share. Also check possible excess warnings and early, inside or late fill times against observed positive-to-zero receipt intervals. A zero count on zero resolved calls supplies no rate.

The December 2 morning capture had 42 usable raw terminal-space polls. Both versions had one resolved room call at five minutes, with WSF still reporting space near departure. At 15 minutes the same sailing had a supported positive outcome and both versions withheld an answer. At 30 minutes the two eligible timetable slots had no captured departure. This window has no observed zero with which to compare fill times.
