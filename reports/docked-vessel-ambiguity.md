# When two docked ferries leave the vessel assignment uncertain

This tests a signal available before the forecast. One in-service vessel is docked and assigned to an overdue sailing. A second in-service vessel on the same route is docked at the same terminal with no scheduled departure or arrival terminal. Require distinct, unique fleet reports, explicit source clocks no more than three minutes old, and both positions within 500 meters of the terminal. Evaluate one first qualifying receipt per vessel and scheduled slot at each threshold.

The August 8, 2025–March 13, 2026 Edmonds–Kingston archive supplied 3,528 candidate fleet receipts. Every flagged assignment was at Kingston, across 49 local schedule dates at the five-minute threshold. The cohorts overlap. The fleet index also shows Kaleetan in service on September 24–25. Neither date had a five-minute warning. Read the later VesselWatch export for the tracked vessels and pair it by direction and scheduled instant. Count one unique vessel and reported departure minute per slot. A shared or ambiguous minute, or a plausible export row with an incomplete departure clock, leaves the outcome unresolved. The reports compare the flag with the full minute so same-minute cases remain uncertain. AIS provides an independent movement check for the November 25 discovery case. [VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx) · [AIS case and sources](kingston-concurrent-vessels.md)

| Minimum overdue | Flagged | Unassigned vessel departed later | Listed vessel departed later | Departure minute already elapsed | Flag overlapped departure minute |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5 minutes | 78 | 42 | 11 | 21 | 4 |
| 10 minutes | 66 | 37 | 8 | 21 | 0 |
| 30 minutes | 28 | 7 | 1 | 20 | 0 |

At five minutes, 61 flags lacked an indexed departure; the later export supplied a unique vessel and minute for all 78. Four of the 17 indexed outcomes disagreed with the export. The age threshold changes the mixture. At 30 minutes, 20 of 28 first flags arrived after the reported minute had elapsed. The lower threshold catches both November 25 departures while the original vessel still appears on the slot. Earlier than five minutes is outside this experiment.

An automatic vessel swap would have corrected 42 of the 53 resolved future assignments at five minutes and broken 11. A reader could also see a stale scheduled trip that had already run. Use this as a candidate for an uncertain vessel identity and collect the exact forecast and fresh movement in shadow. Keep the departure choice until there is stronger evidence about the scheduled trip. The raw receipt and export can disagree, and the export covers a selected cohort. These figures measure exposure and later reported vessel identity, with no estimate of the effect on the full live board or of queue waiting time.

## Collector replay of the November 25 case

Two reconstructed inputs used the raw vessel frames at 10:13:51 p.m. and 11:19:01 p.m. The partial roster came from the archived vessel and terminal-space schedules. It kept the contemporaneous Puyallup label, omitted unavailable schedule metadata and provided no cancellation flags. The exact historical NextFerry board and its full dated timetable were unavailable. The staged collector put Puyallup first at each cut, with estimated departures at 10:13 p.m. and 11:19 p.m. WSF's later reported vessel was Spokane, with departure minutes 10:18 p.m. and 11:20 p.m. NOAA observed the crossings. The outcome sources did not feed the replay.

## Reproduce

Build the seasonal index from the raw WSDOT receipts. Download the dated VesselWatch exports for Puyallup, Spokane and `WallaWalla` from August 8 through March 13 in spans of at most three months. Include exports for other vessels covering the same route if available.

```sh
uv run python -m scripts.audit_docked_assignment /path/to/seasonal.db \
  /path/to/raw-receipts /path/to/vesselwatch-exports/*.csv \
  --start 2025-08-08 --through 2026-03-13
```
