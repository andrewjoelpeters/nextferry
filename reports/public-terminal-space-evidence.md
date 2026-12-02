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
