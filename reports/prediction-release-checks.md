# Verify the prediction release

The production workflow activates the collector, checks fresh publication to R2 and verifies the Worker against the release SHA. The final public check requires the outlook itself to carry that SHA and to be newer than the snapshot observed during activation. Use [the workflow](../.github/workflows/test.yml) for deployment status. This release recovers from extreme inbound ETAs and puts the accepted departure estimate next to projected fill. The two prediction challengers collect comparison data in shadow.

## Measure when a forecast appears on the public endpoint

```sh
uv run python -m scripts.check_publication_timing \
  --url https://nextferry.nextferry-worker-deploy.workers.dev --polls 26 --every 5 \
  > /tmp/nextferry-public-publication-timing.ndjson
```

On a transition to a new issue, the probe uses the start of the last older outlook request and the receipt of the first new one to bracket visibility at this public client. It uses `generated_at` in the outlook when consistent with the whole-second issue key. Older outlooks use their whole-second generation interval. With synchronized clocks and a non-regressing endpoint, the bounds include sampling and request uncertainty. A changed ETag or fractional generation clock within one issue second is tracked as a replacement.

The `X-NextFerry-Uploaded-At` header reports R2's upload time for the returned outlook object. When its clock falls between outlook generation and the observer's receipt, the probe reports `generation_to_r2_seconds` and `r2_to_response_seconds` separately. The second number includes the sampling wait and HTTP request. It can be larger on later reads of the same issue. Compatible standalone metadata remains an approximate age check for older collectors. These are measurements from one observer. An individual rider may see a later refresh. [R2 object metadata](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/#r2object-definition)

The exit status covers running the probe. Inspect the sample statuses for failed reads and require a nonempty `publication_delay_seconds_bounds` field to count a measured transition. A successful poll alone cannot measure publication delay.

The December 2 baseline spot check contained 26 successful paired reads across about two minutes. Two new generations were received by 5.58 and 3.59 seconds after their respective whole-second generation keys. Both lower bounds were zero. This verifies the probe on the pre-release collector from one client and supplies no delivery guarantee.

## Save what an outside client received

```sh
uv run python -m scripts.capture_public_predictions \
  --url https://nextferry.nextferry-worker-deploy.workers.dev --polls 60 \
  > /tmp/nextferry-public-observer.ndjson
```

This public client saves one JSON line per poll with the outlook and vessel responses. Each response keeps its own request and receipt time, body, ETag when present, and HTTP status or error. It needs no WSDOT key or collector access. Failed requests and repeated responses stay in the archive to show coverage gaps and the information an outside client could see. The default cadence is one minute. Use bounded runs and keep the outcome period after the forecast cutoff.

Use the public receipt time to decide whether a forecast was available by a cutoff. Pair a later underway departure by direction, scheduled time, and vessel. Check disagreements and stale or conflicting telemetry before treating a fleet departure clock as a label. The two files are fetched separately and can come from different generations. A reported zero visible before a verified departure is available as a fill observation. A missing reading or positive count without verified continuity through departure leaves the outcome unknown. The private scorecards include raw receipt and assignment evidence when available.

```sh
uv run python -m scripts.score_public_predictions /tmp/nextferry-public-observer.ndjson \
  --lead 15 > /tmp/nextferry-public-observer-score.json
```

The scorecard counts slots in the captured timetables whose decision cutoff falls inside the attempted observation window. It selects the latest board received by cutoff and requires its forecast to be fresh and the slot to appear in that board's timetable. The WSF position timestamp must be within three minutes of its public receipt. Multiple vessel assignments or conflicting WSF departure clocks remain unresolved. The app forecast and schedule baseline use the same resolved departures, and the primary count measures estimates more than ten minutes after the recorded departure. Later boards can supply a new zero only when observed before the recorded departure on the same assignment. The fill totals show observations and remaining unknowns among resolved departures. They cannot estimate the false-room rate without stronger positive labels. This is a scheduled-sailing scorecard. It does not check which sailing actually left next or establish that the public capture spans an entire service day.

## Score which ferry leaves next

```sh
uv run python -m scripts.score_public_next_departure /tmp/nextferry-public-observer.ndjson \
  > /tmp/nextferry-public-next-score.json
```

This scorecard uses wall-clock decisions every five minutes for all four directions during the captured window. It ranks the same active outlook rows by predicted departure and by schedule time. Schedule ordering uses the app's active roster and therefore isolates the effect of ETA ordering. The app can still show a previously scheduled sailing when it has yet to depart.

The label is the first eligible WSF-recorded departure after the decision, within four hours. A plausible earlier competitor with unresolved evidence, a tie or clock conflict, or a gap over three minutes between fresh route fleet receipts keeps the order unresolved. The competitor check includes the cutoff timetable and fresh underway reports even when the forecast omits the sailing. For a rival with no departure clock, an underway report can come after the rival left. Use its last fresh docked position to bound how early it might have left. Successful responses for the other route cannot fill a gap. The output counts wrong boats and sailing slots, sums absolute timing errors, and counts the distinct departures underlying the paired decisions. Repeated decisions about one departure are correlated. The public feed can omit departures even when refreshing, so this measures observed order on decisions with usable evidence.

## Check the first completed Pacific service day

On a read-only export, check that [minute-level vessel evidence](minute-departure-positions.md), [exact outlook clocks and fill scores](vessel-aware-fill-shadow.md), and official WSF service-post polling are advancing. The service-post command shows attempted and successful receipts separately. Repeated posts add no new revision.

```sh
uv run python -m scripts.replay_service_posts /path/to/wsf-service-posts.db \
  --since 2026-12-02T03:00:00-08:00 --at 2026-12-03T03:00:00-08:00
```

Use the same collector export for both scorers. Replace `2026-12-02` with a completed Pacific service date. Each service day starts at 3 a.m.

```sh
uv run python -m scripts.score_position_eta_shadow /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02 --check > /tmp/nextferry-departure-shadow.json
uv run python -m scripts.score_vessel_fill_shadow /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02 --check > /tmp/nextferry-fill-shadow.json
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-02 --vessel-fill-db /path/to/ferry.db \
  --output /tmp/nextferry-prediction-health.html
```

These readiness checks require at least one resolved comparison on the final requested day. For the departure candidate, inspect `scored_changed` separately. A healthy day can have no changes. For drive-on, read the issued room-call counts, supported outcomes and saved room calls missing a shadow pair alongside the rate. Follow the [departure replay](inbound-position-eta.md) and [fill scorecard](vessel-aware-fill-scorecard.md) for scoring definitions and failure examples.

The historical replay and deployment health checks cover different things. Judge live accuracy on matched future service days, with separate disruption slices, observed baseline misses, and at least baseline answer coverage. Keep experimental forecasts in shadow while the evidence is sparse.
