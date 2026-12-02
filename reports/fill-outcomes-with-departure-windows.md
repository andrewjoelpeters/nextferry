# Which fill outcomes survive an uncertain departure time?

At the 15-minute cutoff, seven of 81 sailings with a [movement window and no indexed departure](missing-departure-windows.md) reached a reported zero before the earliest plausible departure. There were no confirmed positive outcomes. The other sailings stay out of the fill-error denominator. For these 81 sailings, treating the middle of each window as the departure resolved no additional cases.

| Minutes before scheduled departure | Any full-window outcome | Reported zero | Positive through the window | Could depend on departure time | Other unresolved or already zero |
|---|---:|---:|---:|---:|---:|
| 5 | 6 | 6 | 0 | 9 | 66 |
| 15 | 7 | 7 | 0 | 9 | 65 |
| 30 | 7 | 7 | 0 | 8 | 66 |

The reconstructed schedule-based trend called room at 15 minutes for Walla Walla's August 21, 2025 3:50 p.m. Bainbridge sailing. Its movement window puts departure between 4:42:30 and 4:47:24 p.m. The last observed count at the 3:35 p.m. cutoff was 96 spaces. The 3:52:38 p.m. poll reported zero. This is one historical false-room example using schedule as the departure estimate. The historical archive did not preserve the forecast the app published.

## How sensitive are existing outcomes to the recorded clock?

I applied the same test to the **8,222 indexed sailings whose recorded departure sits inside the position window**. This checks whether a label holds when the exact clock is withheld. It uses a selected set with usable position evidence from the same WSF feed.

| Minutes before schedule | Resolved using indexed clock | Resolved across the entire window | Positive outcomes requiring exact clock | Zero outcomes requiring exact clock |
|---|---:|---:|---:|---:|
| 5 | 1,214 | 109 | 1,014 | 91 |
| 15 | 1,276 | 206 | 982 | 88 |
| 30 | 1,302 | 281 | 932 | 89 |

All full-window labels agreed with their indexed-clock labels. At the 15-minute cutoff, 1,070 of the 1,276 exact-clock outcomes became unresolved. Almost all of those lost outcomes were positive readings whose freshness did not cover the entire departure window. Only three positive outcomes remained at that lead time. These counts show how the test set changes as timing evidence gets weaker. The selected cohort cannot estimate the app's current false-room rate.

## What counts as evidence

- Use the exact directional scheduled slot, vessel and deck capacity. Reconstruct the slope forecast at 5, 15 and 30 minutes before schedule using only earlier, valid counts. Require a count received within three minutes. A count already at zero has its own category.
- A valid zero strictly after the cutoff and received in full before the earliest plausible departure establishes a reported fill. A zero stamped in the cutoff second has ambiguous timing and stays unresolved. A missing count in between leaves the fill time uncertain. A vessel or deck change stops subsequent evidence for the original assignment.
- A positive call requires unbroken exact positive observations with gaps of at most seven minutes. A positive receipt can support the following 90 seconds. The resulting evidence must cover the whole departure window. Use the full second implied by each receipt filename to avoid treating a same-second response as certainly earlier. Empty terminal responses count as missing evidence.
- The archive kept up to two future space rows per direction and omitted the display and cancellation flags. These labels measure what the archived tollbooth count reported. They do not establish whether a driver in the upstream queue would get on. The audit writes no production labels.

## Reproduce

Build the position evidence with the [missing departure audit](missing-departure-windows.md) and the [movement cross-check](departure-movement.md). Use the same raw capture directory for the space observations.

```sh
uv run python -m scripts.audit_fill_with_departure_windows /path/to/captures \
  --windows /tmp/missing-departure-windows.json
uv run python -m scripts.audit_fill_with_departure_windows /path/to/captures \
  --movement /tmp/departure-movement.jsonl
```

For a live comparison, score one-minute and five-minute movement windows on the same forecasts with the exact published space samples. Count recovered positive labels as well as zeros. This checks whether the [minute-level vessel archive](https://github.com/andrewjoelpeters/nextferry/pull/158) recovers enough outcomes without relying on a single reported departure time.
