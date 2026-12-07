# What the collector sees during a long berth delay

The earlier stress suite checks snapshots taken before a returning vessel reaches the terminal. The new replay follows the same boats through crossing, waiting for a berth, turnaround, and departure. It runs the live collector code on each frame, ranks the published rider cards, and checks that completed sailings drop out of the upcoming outlook. A four-hour hold can leave two different departure orders consistent with the first public snapshot.

## Synthetic replay results

Twenty seeds across four directions, five initial delays, and two berth arrangements produced 800 seeded worlds. Each world runs the collector every 15 minutes for five hours. It also checks decisions just before and after operations change. The two berth arrangements allow the inbound vessel to land independently, or require it to wait for the outbound vessel to clear the slip.

### Around transitions

The following counts use 6,348 event-adjacent probes. Some poll times occur in both samples. Each runs from a fresh collector state using only observations on its own schedule, so the two totals should be read independently.

| Berth arrangement and observed phase | Decisions with a next boat | Wrong next boat | More than ten minutes early |
|---|---:|---:|---:|
| Independent berths, crossing | 1,240 | 478 | 712 |
| Independent berths, turnaround | 1,234 | 500 | 370 |
| Independent berths, return underway | 186 | 0 | 160 |
| Independent berths, return already arrived | 160 | 0 | 0 |
| Shared berth, crossing | 1,072 | 0 | 558 |
| Shared berth, waiting for berth | 720 | 0 | 214 |
| Shared berth, turnaround | 928 | 0 | 0 |

The remaining 808 transition decisions came after both simulated departures. The upcoming outlook contained neither completed sailing on those polls. The collector issued a forecast on every transition decision with an upcoming sailing. In the independent-berth worlds it often kept the overdue boat first even after the other boat began turning around. In the shared worlds the biggest error came from showing boat A, still docked at the origin, one minute after its scheduled departure even though the actual hold lasted four hours.

### Every 15 minutes

| Berth arrangement | Polls | Decisions with a next boat | Wrong next boat | More than ten minutes early |
|---|---:|---:|---:|---:|
| Independent berths | 8,000 | 2,420 | 476 | 1,796 |
| Shared berth | 8,000 | 2,804 | 0 | 1,984 |

All 5,224 decisions with an upcoming boat received a forecast. Of the 1,800 shared-berth grid polls while B was waiting for the berth, 1,620 put the next departure more than ten minutes early. By the time B was observed turning around, none of the 404 grid estimates in the shared worlds were more than ten minutes early.

At the first poll for the Seattle-to-Bainbridge four-hour hold, both worlds show A at Seattle and B crossing toward Seattle with the same arrival estimate. With an independent berth B can dock and depart before A. With a shared berth B waits until A leaves. The fixture asserts that the public snapshots are identical and the hidden order differs. A production forecast needs a signal about loading, the berth, or service state to distinguish those worlds at that stage.

## Reproduction and limits

```sh
uv run python -m scripts.replay_berth_timeline --seeds 20
uv run pytest tests/test_replay_berth_timeline.py tests/test_route_stress.py
```

The JSON reports the direction, initiating delay and seed for the largest error in each slice. Fixed grid times are the same in every world, including during the long hold. Transition probes focus on the moments when reports change. Multiple decisions share the same boats and outcome. The assumptions include a two-minute clearance after the occupied berth is freed and a reported dock arrival once the vessel has arrived. The replay does not supply a berth status field or future event time to the collector. It has no live drive-on reports. Preserve separate prospective rates for real sailings.
