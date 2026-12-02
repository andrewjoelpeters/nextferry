# Minute-level vessel evidence for departure audits

The collector already requests vessel locations every minute while service is active. Its regular SQLite history normally keeps one sample every five minutes. A dock-to-underway transition can therefore happen four minutes before the next archived position, even though the live collector saw it sooner. The [historical departure audit](https://github.com/andrewjoelpeters/nextferry/pull/157) found 81 omitted assignments with conflicting departure clocks and movement windows with a median width of five minutes. Finer sampling gives future audits a better chance to separate two boats leaving minutes apart.

The new `departure_positions` table keeps the first in-service observation per vessel per UTC minute for Seattle–Bainbridge and Edmonds–Kingston. It retains the collector's receipt time, WSDOT's position timestamp, direction, scheduled departure, reported `LeftDock`, dock status and coordinates. An in-service vessel associated with either tracked route can appear while its direction or scheduled slot is missing. Timestamps are Unix seconds, including fractional seconds where reported. Missing source clocks are retained for coverage review. Identical duplicates in a vessel response collapse. Conflicting rows for one vessel produce an `ambiguous` marker with only vessel identity and receipt time. An audit should break the track there. Later receipts in the same minute cannot overwrite the first. The collector writes after a successful vessel response, before requesting schedules. Idle periods keep their existing poll cadence. A missing row is an observation gap. It cannot establish whether WSDOT removed a boat from service. [WSF vessel locations](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

The archive uses the current SQLite volume with a 90-day rolling window. A storage trial inserted 777,600 rows representing six vessels every minute for 90 days. The table occupied about 59 MiB after checkpoint. This is a storage estimate, not a measurement of production traffic or write-ahead log peaks. The collector adds no WSDOT calls. These observations are separate from the five-minute training history and the existing sailing-event extractor. Replay mode and `--no-history` skip the new archive.

## Verify collection on a live database export

Run this query read-only on a collector database after the feature has run during service. A recent row with no source clock still proves receipt, but contributes nothing to the fresh count.

```sql
SELECT origin, destination,
       COUNT(*) AS rows_last_hour,
       SUM(ambiguous) AS ambiguous_vessel_rows,
       SUM(CASE WHEN received_at - reported_at BETWEEN 0 AND 180 THEN 1 ELSE 0 END)
           AS fresh_source_rows,
       datetime(MAX(received_at), 'unixepoch') AS last_received_utc
FROM departure_positions
WHERE poll_minute >= unixepoch('now') / 60 - 60
GROUP BY origin, destination;
```

Rows with a fresh source clock and a recorded direction can be joined on vessel ID, direction and scheduled timestamp. Split or withhold an inferred departure when an assignment changes, reports conflict, or the observations leave an ambiguous gap. Compare bracket widths and resolved labels against the same service days with the five-minute sampling. The collector itself does not turn a position observation into a scored departure timestamp.
