# When a ferry appears to jump back across the Sound

At 9:20 a.m. Pacific on December 17, 2025, the reconstructed forecasts put Tacoma's next Seattle departure at 10:10 and Spokane's next Edmonds departure at 10:05. Both still carried their inbound WSDOT assignments. In each case the newest position had jumped farther than the vessel could physically travel from the previous fix. Earlier fixes agreed the vessel was approaching its next departure terminal. Independent NOAA AIS shows both boats leaving those terminal areas around 9:38 a.m. The candidate puts both at 9:35 a.m. [NOAA AIS archive](https://www.fisheries.noaa.gov/inport/item/77594) · [WSF vessel fields](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

## Replay result

The candidate checks consecutive WSDOT receipts. It requires the same preceding assignment, an implausible jump in the latest position, and two earlier compatible observations near or approaching the departure terminal. Missing, duplicate, or reassigned observations interrupt the sequence. It skips one isolated bad fix only when both adjacent hops are impossible and the observations on either side agree. Each position must have a source clock no more than three minutes before receipt. The candidate estimates the arrival from those earlier positions and applies the existing turnaround model. The comparison uses the guarded replay baseline, substitutes typical crossings for unpublished historical timetable details, and retains a replacement only if it moves the forecast earlier. It uses only positions received by the cutoff.

| Fifteen minutes before schedule | Inbound estimates | Moved earlier | WSF outcome available | WSF errors over 10 min late removed | New WSF errors over 10 min early |
|---|---:|---:|---:|---:|---:|
| August–November 2025 | 4,577 | 7 | 7 of 7 | 6 | 4 |
| December 2025 | 1,093 | 7 | 4 of 7 | 4 | 1 |
| January–March 2026 | 2,267 | 2 | 2 of 2 | 2 | 0 |
| Total | 7,937 | 16 | 13 of 16 | 12 | 5 |

Across the 7,578 inbound forecasts with WSF outcomes at 15 minutes, estimates over ten minutes late fell from 157 to 145 and estimates over ten minutes early rose from 295 to 300. Five of the resolved changes have a qualifying WSDOT movement bracket. All five remove an estimate over ten minutes late throughout the bracket, and two add an estimate more than five minutes early throughout it. Those brackets share the WSDOT data source. At the ten-minute cutoff there were two changes and one with a WSF outcome. That change removed a greater-than-ten-minute late miss and added a greater-than-ten-minute early miss under the WSF clock. At five minutes there were three changes and one with a WSF outcome, with neither threshold crossed. Cutoffs may share sailings. Adding ten minutes to the earlier estimate, capped by the original forecast, removed the same 12 WSF-labeled late misses at 15 minutes and added zero early misses at the ten-minute threshold. That offset awaits validation on future data.

## Independent movement

We sought independent movement for the two December 17 discovery cases and all five apparent greater-than-ten-minute early regressions at the 15-minute cutoff. NOAA supports the earlier forecast as closer in six cases. Four of the five apparent regressions have usable AIS, and each earlier forecast is within five minutes of the entire terminal-exit bracket. Spokane on November 26 has insufficient AIS coverage. These cases were selected for diagnosis and leave ten changed forecasts without an independent window.

Times are Pacific. AIS brackets run from the last point within 500 metres of the origin to the first outside it, followed by arrival at the other terminal. The analysis uses the recorded MMSI for each vessel and excludes an exit if another known schedule slot could claim it. The brackets measure vessel movement and cannot establish the exact instant the vessel left the berth or whether passengers were on board.

| Date and sailing | Earlier forecast | Guarded baseline | WSF departure clock | NOAA terminal-exit bracket |
|---|---:|---:|---:|---:|
| Oct 14 Wenatchee, Bainbridge → Seattle | 16:47 | 16:58 | 17:01:46 | 16:47:11–16:48:15 |
| Oct 14 Walla Walla, Edmonds → Kingston | 16:45 | 17:15 | 17:04:41 | 16:48:20–16:49:25 |
| Nov 25 Spokane, Kingston → Edmonds | 16:40 | 17:04 | 16:53:46 | 16:42:39–16:43:40 |
| Dec 11 Spokane, Edmonds → Kingston | 17:25 | 17:55 | 17:43:47 | 17:28:44–17:29:49 |
| Dec 17 Tacoma, Seattle → Bainbridge | 09:35 | 10:10 | 09:37:20 | 09:37:49–09:38:58 |
| Dec 17 Spokane, Edmonds → Kingston | 09:35 | 10:05 | 09:37:07 | 09:37:45–09:38:50 |

Keep the candidate offline until a forward comparison measures both kinds of misses on exact published forecasts, with movement validation for changed cases and genuine holds. A rider explanation can then say what changed in the observation, such as “The last ferry position conflicts with its recent route,” and show how uncertain the departure has become. The replay changes a small fraction of estimates and yields no overall accuracy claim.

## Reproduce

Use the raw vessel captures, the [seasonal index](seasonal-archive-validation.md), the [guard's archive reader](inbound-eta-guard.md), and the [movement-window sidecar](inbound-position-eta.md). To repeat with an updated movement audit, pass its sidecar in the same format.

```sh
uv run python -m scripts.replay_position_disagreement /path/to/seasonal.db /path/to/captures \
  --reader-worktree /path/to/reader --movement-windows /path/to/movement.jsonl \
  --lead 15 10 5 > /tmp/position-disagreement.json
```

NOAA daily files use UTC. Retain only the identified ferry MMSIs to avoid namesake vessels. Run with Bash or Zsh and pipeline failure propagation enabled. [NOAA daily file index](https://noaaocm.blob.core.windows.net/ais/csv2/csv2025/index.html)

```sh
set -o pipefail
for day in 10-14 10-15 11-26 12-12 12-17; do
  case "$day" in
    10-14|10-15) ferries='366749710|366772780' ;;
    11-26) ferries='366759130|366709780' ;;
    12-12) ferries='366709780' ;;
    12-17) ferries='366772760|366709780' ;;
  esac
  curl -fsS "https://noaaocm.blob.core.windows.net/ais/csv2/csv2025/ais-2025-${day}.csv.zst" \
    | zstd -dc | awk -F, -v ferries="$ferries" 'NR==1 || $1 ~ ("^(" ferries ")$")' \
    > "/tmp/position-disagreement-2025-${day}.csv"
done
uv run python -m scripts.audit_position_disagreement_ais /tmp/position-disagreement.json \
  --index /path/to/seasonal.db /tmp/position-disagreement-2025-*.csv
```
