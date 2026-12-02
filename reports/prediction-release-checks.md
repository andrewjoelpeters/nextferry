# Verify the prediction release

The production workflow activates the collector, checks fresh publication to R2 and verifies the Worker against the release SHA. Use [the workflow](../.github/workflows/test.yml) for deployment status. This release recovers from extreme inbound ETAs and puts the accepted departure estimate next to projected fill. The two prediction challengers collect comparison data in shadow.

## Measure when a forecast appears on the public endpoint

```sh
uv run python -m scripts.check_publication_timing \
  --url https://nextferry.nextferry-worker-deploy.workers.dev --polls 26 --every 5 \
  > /tmp/nextferry-public-publication-timing.ndjson
```

On a transition to a new issue, the probe uses the start of the last older outlook request and the receipt of the first new one to bracket visibility at this public client. It accounts for the outlook's whole-second generation clock. With synchronized clocks and a non-regressing endpoint, the interval gives a lower and upper delay from generation to visibility. It includes sampling and request uncertainty. The probe tracks a changed ETag within one generation second separately. Compatible metadata supplies an approximate fractional age, since the two objects are served separately and their same-second match does not prove identical lineage. This measures public availability from one location. An individual rider may see a later refresh.

The exit status covers running the probe. Inspect the sample statuses for failed reads and require a nonempty `publication_delay_seconds_bounds` field to count a measured transition. A successful poll alone cannot measure publication delay.

The December 2 baseline spot check contained 26 successful paired reads across about two minutes. Two new generations were received by 5.58 and 3.59 seconds after their respective whole-second generation keys. Both lower bounds were zero. This verifies the probe on the pre-release collector from one client and supplies no delivery guarantee.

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
