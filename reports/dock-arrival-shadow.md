# Dock-arrival shadow forecasts

The collector compares the saved departure estimate with an estimate that accounts for a recent inbound position. It uses two consecutive WSF fleet polls for the same vessel, a fresh position outside the 500 m terminal area while crossing toward the terminal, and a fresh docked report inside that area. The candidate uses the existing fast turnaround allowance after the earliest possible arrival inferred from the position. It joins only to a unique, uncancelled outlook row backed by that exact live docked assignment. The published outlook, board, and reminder estimates retain their existing behavior.

The collector saves one private SQLite row per monitored archived outlook. An empty row records a monitored issue with no changed estimate. A changed row keeps the published and candidate times, its vessel ID, the inbound and dock position clocks and the inferred arrival floor. It shares the outlook archive's retention and uses the existing fleet polls. A fleet fetch failure clears the previous observation. A failed shadow write leaves the ordinary forecast archive available.

## Check after a completed Pacific service day

```sh
uv run python -m scripts.score_dock_arrival_shadow /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-02 --shadow-db /path/to/ferry.db \
  --output /tmp/prediction-health.html
```

The report counts monitored issues against all saved outlooks, with missing records and mismatches visible. A shadow issue must match both the exact fractional clock and the saved outlook payload. Changed forecasts are counted once per vessel and scheduled sailing, using the first matched issue in the selected range. Outcomes use the archived fleet's fresh underway reports up to the end of the day after the selected issue window. Vessel reports with duplicate raw IDs or names are ambiguous even when one record is inactive. Competing vessels, multiple clocks, conflicting positions and clocks shared by different slots are excluded from paired error. Already departed, unresolved and conflicting outcomes are counted separately. The reported MAE and late/early misses use the same paired departures for both estimates.

The shadow reproduced all 149 changed estimates in the archived comparison at their original fleet receipt times. The collector replay for Tacoma's January 22 Bainbridge departure saved the existing 1:33 a.m. estimate and the shadow 1:38 a.m. estimate in SQLite. The archived departure was 1:39:14 a.m. Prediction Health displayed paired errors of 6.2 and 1.2 minutes. The archived trial found one estimate more than five minutes late that the existing forecast avoided. Keep those errors visible when deciding whether to publish the new estimate. [Archived experiment](https://github.com/andrewjoelpeters/nextferry/pull/213)
