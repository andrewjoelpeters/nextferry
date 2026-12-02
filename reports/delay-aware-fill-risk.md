# Does the boat's current phase improve drive-on fill predictions?

Test the vessel-aware model in shadow at **15 minutes before schedule**. Its probability forecasts improved on both retrospective blocks. At equal room-call coverage in each direction, the three known misses from the calendar guard were absent from the vessel-aware calls. A fixed 5% cutoff added a known winter miss alongside coverage gains. That cutoff needs prospective calibration before it changes what riders see.

## Later test blocks

All models saw the same eligible positive readings. Lower Brier score means better probability estimates, measured on sailings with a resolved outcome. The last two columns match the calendar policy's total number of room calls **within each direction**, including unresolved calls in the coverage count.

| Held-out dates | Model | Brier score | Room calls | Reported zero among resolved room calls |
|---|---|---:|---:|---:|
| Jan 5–Mar 13 | Calendar and capacity guard | 0.0321 | 4,061 | 2 / 1,049 |
| | Recent space trend | 0.0244 | 4,061 | 2 / 1,043 |
| | Recent trend and vessel | **0.0207** | 4,061 | **0 / 1,087** |
| Jun 19–Jul 3 | Calendar and capacity guard | 0.0595 | 723 | 1 / 126 |
| | Recent space trend | 0.0518 | 723 | 0 / 126 |
| | Recent trend and vessel | **0.0448** | 723 | **0 / 137** |

Adding vessel context to the space model improved Brier score by 0.0037 in winter and 0.0070 in summer. Resampling paired service days gave approximate 95% intervals of 0.0011–0.0068 and 0.00003–0.0141, respectively. The vessel model also beat the calendar guard on 57 of 68 scored winter days and 11 of 15 summer days. The summer day-resampling interval against the calendar guard includes zero. These are two retrospective samples from the same routes and the same WSF feeds.

The matched comparison uses a budget set from each holdout's calendar calls and ranks both candidates by predicted risk. It measures discrimination at comparable coverage. A rider policy needs a threshold fixed in advance. At the existing numeric 5% threshold, the vessel-aware model issued 4,341 winter and 728 summer room calls, with **3 / 1,135** and **0 / 138** later zeros among resolved calls. The calendar guard had 2 / 1,049 and 1 / 126. Three baseline misses across the matched cohorts are too few to establish a tenfold reduction.

## An Edmonds trip

For Walla Walla's March 7, 2026 3:15 p.m. Edmonds-to-Kingston sailing, the 2:58:37 p.m. space response still reported 147 of 186 spaces. The latest strictly earlier vessel receipt showed Walla Walla still at Kingston on the preceding trip. The vessel feature gave about 23 extra minutes using the crossing duration and a typical fast turnaround. The schedule-based room guard scored this case at 2.4% risk. The model using vessel phase scored it at 10.4%. WSF first reported zero at 3:18:39 p.m. and the archive records departure at 3:45:18 p.m. These are model scores for a replay. Neither percentage has been validated for rider display.

## How the test works

- Start with the [earlier room benchmark](room-horizon.md). It reconstructs the slope at the last space receipt up to six minutes before the decision, using the schedule as the departure estimate. All room policies still require this slope to allow room in its widened window. The known outcome comes from later reported spaces and an indexed departure. Outcomes resolved for 1,444 of 5,634 winter cases and 258 of 1,210 summer cases.
- The first boosted model uses direction, fractional remaining room, weekend and time of day, the previous sailing's last known space state, minutes to schedule, sample count and depletion rate. The second adds the latest strictly earlier fleet receipt, up to six minutes old. An unambiguous vessel can be at the target dock, at the opposite dock, or inbound on the reverse leg with a plausible ETA or typical crossing. Multiple observations for the same vessel or an unsupported assignment leave its phase unknown. Historical source-clock and schedule context are incomplete. The feature estimates remaining operational time using a typical fast turn, not a guaranteed minimum.
- Both boosted models use the same fixed training settings and the same 3,156 resolved training cases, including 915 zeros, on service dates before December 29, 2025. Training labels use archive evidence available before January 5. Both models are frozen for the winter and summer test blocks. The 5% fixed policy is exploratory. The archive lacks exact historical published estimates and terminal display eligibility. Reported space measures the tollbooth count and leaves upstream queues outside the outcome.

```sh
uv run python -m scripts.benchmark_delay_aware_fill_risk /path/to/seasonal.db \
  --holdout /path/to/june-july.db
```

Build the seasonal database with the [public archive index](seasonal-archive-validation.md). Before promotion, run the frozen scores on exact saved outlooks and compare paired false-room counts and answer coverage at the 15-minute cutoff. Retain the vessel phase and elapsed-time calculation alongside the score so the reason for a changed call stays inspectable.
