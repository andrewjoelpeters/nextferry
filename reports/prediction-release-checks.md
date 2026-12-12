# Verify the prediction release

The production workflow activates the collector and checks the public metadata, outlook JSON and sailing board fragment before it publishes the Worker. For a new release, all three must identify the expected collector and have been generated after activation started. The final browser check verifies the Worker SHA and checks the outlook and the HTML fragment the homepage loads against the generation observed during preflight. Manual redeploys can use older release artifacts, so they retain the metadata check before publishing. Use [the workflow](../.github/workflows/test.yml) for deployment status.

The release recovers from extreme inbound ETAs, uses elapsed time across Pacific clock changes, and puts estimated departure next to projected fill. When the space feed explicitly cancels a sailing, the board leads with departures still expected to operate and shows the cancellation notices below them. The two prediction challengers collect comparison data in shadow.

## Check the rider board and space feed

Replay `schedule-reset` to check that Seattle’s 3:40 p.m. sailing appears before the three cancellations and that reminders are available on operating sailings. Replay `filling` to check the estimated departure and projected fill on the same chart.

During a transient space-feed failure, the collector can retry once. Search collector logs for `Retrying WSF terminal-space poll` and `WSF terminal-space poll recovered on retry` to distinguish attempts and recoveries. An exhausted request leaves current space unknown. A valid response with one missing count keeps the other sailings’ reported counts. Follow the exact board receipt data to see whether these recoveries preserve enough history for a room forecast.

## Measure when a forecast appears on the public endpoint

```sh
uv run python -m scripts.check_publication_timing \
  --url https://nextferry.nextferry-worker-deploy.workers.dev --polls 26 --every 5 \
  > /tmp/nextferry-public-publication-timing.ndjson
```

On a transition to a new issue, the probe uses the start of the last older outlook request and the receipt of the first new one to bracket visibility at this public client. It uses `generated_at` in the outlook when consistent with the whole-second issue key. Older outlooks use their whole-second generation interval. With synchronized clocks and a non-regressing endpoint, the bounds include sampling and request uncertainty. A changed ETag or fractional generation clock within one issue second is tracked as a replacement.

The `X-NextFerry-Uploaded-At` header reports R2's upload time for the returned outlook object. When its clock falls between outlook generation and the observer's receipt, the probe reports `generation_to_r2_seconds` and `r2_to_response_seconds` separately. The second number includes the sampling wait and HTTP request. It can be larger on later reads of the same issue. Compatible standalone metadata remains an approximate age check for older collectors. These are measurements from one observer. An individual rider may see a later refresh. [R2 object metadata](https://developers.cloudflare.com/r2/api/workers/workers-api-reference/#r2object-definition)

Use `terminal_space_status` to tell a failed terminal-space poll from a decoded response that omitted or withheld a particular count. On a decoded response, `terminal_space_to_generation_seconds` measures elapsed time from receipt to generation for the same issue. It does not measure how long ago WSF took the count. Older outlooks omit these fields. Count each distinct outlook issue once across repeated observations. A valid individual count can still lag the actual vessel departure.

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

Use the [gap-recovery scorer](space-poll-gap-benchmark.md#score-confirmed-failures-on-the-live-archive) to measure the candidate on issues after confirmed WSF poll failures. The result includes the number of recovered room calls and how many had resolved outcomes.

Use the [Kingston assignment shadow report](kingston-assignment-shadow.md) to check whether valid live issues expose uncertainty about the listed vessel.

The historical replay and deployment health checks cover different things. Judge live accuracy on matched future service days, with separate disruption slices, observed baseline misses, and at least baseline answer coverage. Keep experimental forecasts in shadow while the evidence is sparse.

## Verify that both timing shadows started recording

On a read-only collector export, use the exact activation time from the deployment. A healthy collection window can contain zero changed forecasts. This command checks archived issues and the two writers' evidence, then reports the number of comparisons separately.

```sh
uv run python -m scripts.check_shadow_collection /path/to/ferry.db \
  --since 2026-12-02T10:00:00-08:00 --check
```

The check requires a verified dock watcher and at least one fill-writer completion with a fresh terminal-space receipt. Unverified issue clocks, missing dock records failed fill writes, and malformed comparison payloads fail the check. Missing or stale space receipts are counted separately. Each comparison is matched to the saved issue generation, sailing, vessel and baseline estimate.

A replay export is tagged separately. Pass `--source replay` to rehearse the check. The 42-poll December 2 rehearsal passed with zero timing comparisons. The controlled rehearsal passed with one comparison for each shadow. Use the scorecards for forecast accuracy once real outcomes are available.

## Compare rider decisions after collecting outcomes

Use one original WSF capture for both release replays. The next-ferry and drive-on scorecards share its timetable and vessel receipts. Inspect unresolved departures and unverified or missing calls alongside the paired error metrics. The Kingston camera manifest measures visible queues separately from the terminal's reported drive-up count. See [next-ferry comparison](public-vessel-history.md#compare-two-replayed-forecasts-for-the-next-boat), [drive-on comparison](public-terminal-space-evidence.md#compare-two-releases-on-the-same-space-reports), and [camera evidence](kingston-camera-review.md).
