# WSF alert evidence at the rider’s decision cutoff

Capture the published NextFerry board and vessel feed with their independent receipt clocks. Add `--bulletins` to poll the public WSF Schedule Alerts API from the same observer. The archive records successful snapshots, revisions and failed polls. The WSF API requires an access code available through free registration. [WSF Schedule API](https://www.wsdot.wa.gov/ferries/api/schedule/documentation/rest.html#alerts)

```sh
uv run python -m scripts.capture_public_predictions --url "$NEXTFERRY_URL" \
  --polls 90 --every 30 --bulletins wsf-bulletins.db > public-board.ndjson
uv run python -m scripts.join_public_forecast_alerts public-board.ndjson \
  wsf-bulletins.db --lead 15 > public-board-alerts.json
```

At 5, 15 or 30 minutes before each named sailing, the report uses the latest eligible board received by the observer. It retains the forecast and its departure and drive-on evidence together with the route's visible bulletins. It distinguishes no successful poll, stale coverage, a fresh snapshot with no applicable bulletin, and a fresh snapshot with applicable bulletins. An applicable bulletin can be route-wide or system-wide and can describe unrelated service information.

The report also tracks observed route bulletin changes between receipt of the selected board and the decision cutoff, including additions, revisions and removals. It requires a successful WSF poll within ten minutes at both points for a paired comparison. Receipt buckets that could overlap a cutoff are excluded from the cutoff snapshot. A bulletin poll sharing the selected board's receipt millisecond leaves their order unresolved. A failed poll preserves the previous successful snapshot and marks the latest attempt as failed. If an older archive contains a snapshot with conflicting copies of the same bulletin ID, the report marks the affected comparison unresolved. Each response uses its own receipt clock for the join.

An observed revision identifies an opportunity to check the exact notice against an exact displayed forecast. The report retains the notice text, route and receipt for that review. It leaves the effect on a rider’s decision and the status of any named cancellation unresolved until corroborating evidence is available.
