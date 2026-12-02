# Does a historical fare prior improve fill forecasts?

Keep the fare profile as a demand benchmark. Its large gains on fare-volume forecasts did not transfer into lower fill probability error at the 15-minute cutoff in these archives.

## A fare profile transferred across years

Download separate Edmonds and Kingston departure-terminal crosstabs using the [standard export steps](wsf-fare-demand.md). Use April 1–June 30, 2025 for the profile and July 1–September 30, 2026 for evaluation. The 2025 Edmonds export lacked the 50-foot-and-longer vehicle category on May 25. The importer verified the categories that were present and omitted that date from the demand profile.

| Departure terminal | 2026 test sailings | 2025 terminal median MAE | 2025 sailing time MAE | 2025 time and day-type MAE |
| --- | ---: | ---: | ---: | ---: |
| Edmonds | 2,114 | 48.71 | 25.83 | 25.27 |
| Kingston | 2,115 | 43.95 | 30.24 | 26.31 |

Errors are vehicle fare redemptions per sailing. The same sailing time and weekday/weekend group was available for 2,102 of the Edmonds sailings and 2,103 of the Kingston sailings. The remaining cases use the time-only or terminal profile.

## The fare prior increased probability error at 15 minutes

Both refits use the same live count, calendar, carryover, vessel phase and scheduled time inputs. Both use the same fixed training settings with 1,815 resolved cases before December 29, 2025. The only added input is the historical median fare count for the departure terminal, sailing time and weekday/weekend group. All fare profile dates precede the archived fit and test sailings. The public crosstabs were retrieved later. This is a retrospective feature test, with the issue-time requirement on live inputs enforced by the [archived case generator](https://github.com/andrewjoelpeters/nextferry/pull/162).

| Test block | Resolved sailings | Live-input Brier | Brier with fare prior |
| --- | ---: | ---: | ---: |
| January–March 2026 | 792 | 0.025103 | 0.026735 |
| June–July 2026 | 153 | 0.059953 | 0.061102 |

At the same fixed 5% room-call threshold, winter room calls fell from 2,377 to 2,366, with two subsequent reported zeros in each model's resolved room calls. Summer had 336 room calls and zero subsequent reported zeros for both. The room outcomes resolved for 615–617 winter calls and 63 summer calls. The small number of known misses limits the comparison.

## Reproduce

In a native Git worktree at the archived case generator commit `8269885`, export the 15-minute cases. Supply the winter and summer archives and `backend/delay_fill_model.json` from the release checkout as absolute paths. The timing priors in that file were fitted before the archived test blocks.

```sh
uv run python - /path/to/delay_fill_model.json /path/to/winter.db /path/to/summer.db > /tmp/fill-samples.ndjson <<'PY'
import json
import sys
from datetime import date
from math import isfinite
from pathlib import Path
from scripts.benchmark_delay_aware_fill_risk import read

timing = json.loads(Path(sys.argv[1]).read_text())["timing"]
for period, archive, start in (
    ("winter", sys.argv[2], date(2026, 1, 5)),
    ("summer", sys.argv[3], date(2026, 6, 19)),
):
    for row in read(Path(archive), start, timing):
        origin, _, scheduled = row.slot
        if origin not in (8, 12):
            continue
        print(json.dumps(dict(
            period=period, day=row.demand[0].isoformat(), origin=origin,
            scheduled=scheduled, filled=row.demand[-1], widened=row.widened,
            space=[value if isfinite(value) else None for value in row.space],
            vessel_context=[value if isfinite(value) else None for value in row.vessel_context],
        ), allow_nan=False))
PY
```

From this checkout, run the comparison on both sets of fare exports and the same cases.

```sh
uv run python -m scripts.benchmark_fare_fill_signal \
  --older-edmonds edmonds-q2-2025.csv --older-kingston kingston-q2-2025.csv \
  --later-edmonds edmonds-q3-2026.csv --later-kingston kingston-q3-2026.csv \
  /tmp/fill-samples.ndjson
```
