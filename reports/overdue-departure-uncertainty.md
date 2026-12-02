# What to show when the next ferry is hours overdue

A vessel can still report docked while a berth hold continues. The forecast often moves its departure to the current minute. We tested whether the board would help riders by withholding that countdown or by promoting the other boat.

The candidate triggers when the saved board's first upcoming sailing is reported docked, is at least 30, 60, or 120 minutes past schedule, and has an estimate from now through two minutes out. The candidate would replace just the point estimate with an unconfirmed departure status. Its sailing card and any alternative would remain visible. A second policy tests automatically preferring the next visible alternative on the same inputs. Neither policy sees the simulator's schedule of actual departures, the berth arrangement, or the hidden release time.

## Simulation results

All 800 worlds from the [berth timeline](berth-timeline-replay.md) go through the collector. The regular grid describes forecasts sampled every 15 minutes. The transition sample concentrates on periods when crossing, berth arrival or departure can change the answer. Counts are decisions, with repeated observations of the same sailing.

| Sampling | Minimum overdue | Countdown withheld | Withheld estimate over 10 min early | Withheld correct next boat within 10 min |
| --- | ---: | ---: | ---: | ---: |
| Every 15 minutes | 30 min | 3,496 | 3,232 | 136 |
| Every 15 minutes | 60 min | 2,696 | 2,560 | 136 |
| Every 15 minutes | 120 min | 1,348 | 1,280 | 68 |
| Around transitions | 30 min | 1,674 | 708 | 784 |
| Around transitions | 60 min | 480 | 0 | 480 |
| Around transitions | 120 min | 240 | 0 | 240 |

On the 15-minute grid, the 60-minute rule withholds 2,696 of 5,224 available point forecasts. It removes 2,560 of the baseline's 3,780 estimates over ten minutes early by withholding the time. Around transitions, the same rule withholds 480 accurate next-boat decisions and removes none of the baseline's 2,014 estimates over ten minutes early. A correct decision can be off by up to ten minutes in the last column. Other withheld decisions have either the wrong boat, timing outside that window, or both.

The 60-minute rule encounters an alternative in 1,280 grid decisions and 160 transition decisions. Preferring that alternative makes the next-boat identity wrong in every one of those decisions. These are the simulated shared-berth cases. At 30 minutes on the regular grid, preferring the alternative corrects 298 identities and breaks 1,740. The test conditions generate genuine holds and model two berth arrangements. These figures measure the behavior of the policies in those worlds.

## Public archive evidence

The archive selects one observation per vessel, direction and scheduled sailing at each threshold. Use the first retained dock report on or after the threshold. Comparisons preserve fractional receipt and departure times. A competing clock or an ambiguous report for a plausible matching assignment leaves the departure unresolved. The table is an exposure check. The archive lacks exact historical board order and cancellation evidence for these polls, so it cannot score either proposed rider policy.

| Minimum overdue | Docked assignments | Unique departure clock at or before that dock report | Unique clock within the next 10 min | Unique clock later | No unique clock |
| --- | ---: | ---: | ---: | ---: | ---: |
| 30 min | 707 | 25 | 294 | 197 | 191 |
| 60 min | 55 | 6 | 4 | 0 | 45 |
| 120 min | 2 | 0 | 0 | 0 | 2 |

Both two-hour cases are Wenatchee at Bainbridge. An earlier NOAA AIS audit shows the vessel had travelled to Seattle and returned while WSDOT still reported the previous scheduled assignment. The movements corroborate a stale assignment. The operating status of the old scheduled trip remains uncertain. [Independent audit](https://github.com/andrewjoelpeters/nextferry/pull/178)

Keep both age-only rules offline. A rider-facing warning needs a signal that distinguishes an ongoing hold from a release or stale assignment. Test exact-slot service alerts and corroborated movement on saved public forecasts. Measure the fraction of estimates withheld, the number of misleading countdowns prevented, and how often the app withholds the next boat and time that it otherwise got right.

## Reproduce

```sh
uv run python -m scripts.score_overdue_departure_uncertainty \
  --seeds 20 --index /path/to/seasonal.db
```
