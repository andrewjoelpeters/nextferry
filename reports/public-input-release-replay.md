# Compare two revisions on the same public WSF inputs

Use the clocked capture to record a current timetable once and collect point-in-time source responses through departure. An optional public board read preserves the different clock on which a rider could receive the existing forecast. It is useful as separate production evidence. The local replay uses the direct WSF input receipts for both candidate and baseline.

```sh
uv run python -m scripts.capture_scenario --polls 42 --every 30 \
  --board-url https://nextferry.nextferry-worker-deploy.workers.dev > /tmp/ferry-inputs.ndjson
```

The existing `--name` snapshot command still creates one scenario. Clocked capture sends two initial schedule requests and two WSF requests per poll. It saves request errors as missing observations and puts the key in the request parameters.

Run the same replay script through each checkout's collector. Set `PYTHONPATH` to that checkout and use its installed environment. For comparisons on the main release, obtain the baseline SHA from `/release.json`. Check that the two versions process the same supported input clocks. `--artifacts-dir` is optional and saves each generated forecast and board by issue.

```sh
PYTHONPATH=/path/to/baseline uv run python /path/to/review/scripts/replay_public_inputs.py \
  /tmp/ferry-inputs.ndjson --artifacts-dir /tmp/ferry-baseline > /tmp/ferry-baseline.ndjson
PYTHONPATH=/path/to/candidate uv run python /path/to/review/scripts/replay_public_inputs.py \
  /tmp/ferry-inputs.ndjson --artifacts-dir /tmp/ferry-candidate > /tmp/ferry-candidate.ndjson
```

The reconstructed issue uses the later of the fleet and terminal-space receipt clocks. Both ends of both schedule requests must be within the replayed Pacific service day and before the poll. In collectors with source receipt clocks, the harness passes through the fleet and terminal-space clocks separately from issue generation. Each run starts with an empty local database, records outlooks as the capture advances and persists history on the normal cadence using fleet request start as the cycle-start proxy. A failed history write stays due at the next poll. These are cold-start forecasts on shared public inputs. The production collector has its own accumulated history and receipt timing. A single capture uses one Pacific service day’s schedule. Foreground interruptions and lost responses can leave a sailing unresolved. When fleet data are missing, the replay leaves the board blank and retains any terminal-space observation for outcome scoring. Use a common recorded outcome stream for both variants. The [public terminal-space scorer](https://github.com/andrewjoelpeters/nextferry/pull/201) accepts the replay's NDJSON shape.

## Controlled release checks

The old board showed three cancellation cards in the schedule-reset case. The staged release showed the 3:40, 4:25 and 5:10 p.m. operating sailings before the notices. The forecasts in the two outlook JSON objects had the same slot states and point estimates, so the board matters for interpreting this change.

In a second controlled case, the inbound vessel feed supplied an ETA three hours ahead. The baseline moved a 2:20 p.m. return trip to 5:10 p.m. The staged release estimated 2:25 p.m. using the same receipts. This demonstrates the guard's behavior under the injected failure. Independent future outcomes are needed to quantify live error reduction.

## Verify the combined private collectors

On the combined checkout, add `--shadow-db` to exercise the same prediction archive writer used by the live collector. Use a new destination file. The replay publishes no artifacts or reminders, stamps history writes at reconstructed generation, retains the individual source receipts, and resets the previous vessel observation after a failed fleet request.

```sh
uv run python -m scripts.replay_public_inputs /tmp/ferry-inputs.ndjson \
  --shadow-db /tmp/replayed-ferry.db --artifacts-dir /tmp/replayed-board \
  > /tmp/replayed-outlooks.ndjson
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-02 --shadow-db /tmp/replayed-ferry.db \
  --vessel-fill-db /tmp/replayed-ferry.db --output /tmp/replayed-health.html
```

Use the capture's Pacific service date for the score window. The export contains replay evidence only. Both studies need prospective live outcomes. On the December 2 capture, all 42 paired public NDJSON outputs and all four artifacts per issue matched the staged checkout byte for byte. The private dock watcher monitored all 42 issues. Four successful history snapshots were due on the recorded request-start cadence. The capture contained no eligible dock-arrival changes or timed fill forecasts at the cutoff.

The controlled combined replay in `tests/test_replay_public_inputs.py` exercises both models in one process and exports one SQLite database. The dock comparison saved matched errors of seven minutes and two minutes. The fill comparison saved a changed time, and both point estimates fell inside its observed positive-to-zero interval. Prediction Health displayed both comparisons from that export.
