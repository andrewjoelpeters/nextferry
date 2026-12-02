# What the collector sees during a long berth delay

The earlier stress suite checks snapshots taken before a returning vessel reaches the terminal. The new replay follows the same boats through crossing, waiting for a berth, turnaround, and departure. It runs the live collector code on each frame, ranks the published rider cards, and checks that completed sailings drop out of the upcoming outlook. A four-hour hold can leave two different departure orders consistent with the first public snapshot.

## Synthetic replay results

Twenty seeds across four directions, five initial delays, and two berth arrangements produced 800 seeded worlds and 6,348 forecast decisions. The two berth arrangements allow the inbound vessel to land independently, or require it to wait for the outbound vessel to clear the slip.

| Berth arrangement and observed phase | Decisions with a next boat | Wrong next boat | More than ten minutes early |
|---|---:|---:|---:|
| Independent berths, crossing | 1,240 | 478 | 712 |
| Independent berths, turnaround | 1,234 | 500 | 370 |
| Independent berths, return underway | 186 | 0 | 160 |
| Independent berths, return already arrived | 160 | 0 | 0 |
| Shared berth, crossing | 1,072 | 0 | 558 |
| Shared berth, waiting for berth | 720 | 0 | 214 |
| Shared berth, turnaround | 928 | 0 | 0 |

The remaining 808 decisions came after both simulated departures. The upcoming outlook contained neither completed sailing on those polls. The collector issued a forecast on every decision with an upcoming sailing. In the independent-berth worlds it often kept the overdue boat first even after the other boat began turning around. In the shared worlds the biggest error came from estimating that the waiting boat could leave almost immediately during a hold that ultimately lasted four hours.

At the first poll for the Seattle-to-Bainbridge four-hour hold, both worlds show A at Seattle and B crossing toward Seattle with the same arrival estimate. With an independent berth B can dock and depart before A. With a shared berth B waits until A leaves. The fixture asserts that the public snapshots are identical and the hidden order differs. A production forecast needs a signal about loading, the berth, or service state to distinguish those worlds at that stage.

## Reproduction and limits

```sh
uv run python -m scripts.replay_berth_timeline --seeds 20
uv run pytest tests/test_replay_berth_timeline.py tests/test_route_stress.py
```

The JSON reports the direction, initiating delay and seed for the largest error in each slice. The fixture chooses poll times around modeled transitions, including just before and after departures, so these results measure behavior under stress. Multiple decisions share the same boats and outcome. The assumptions include a two-minute clearance after the occupied berth is freed and a reported dock arrival once the vessel has arrived. The replay does not supply a berth status field or future event time to the collector. It has no live drive-on reports. Preserve separate prospective rates for real sailings.
