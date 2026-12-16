# Rider-facing sailing copy

The sailing board and timetable use the same wording for the same observation. Use a Pacific clock time with AM or PM.

| Reading | Display | Placement |
| --- | --- | --- |
| Current drive-on count | **1 space left**, **12 spaces left**, **0 spaces left** | Once in the sailing summary, beside the car icon. Use the same text for its accessible name. |
| Observation time | **Reported at 2:45 PM** | In the expanded sailing. Omit the timestamp when its source is unknown. |
| Last known count | **Last report · 12 spaces at 2:45 PM** | Historical text, without the current-count icon. Use this for departed sailings or when a current reading is unavailable. |
| Current forecast | **Est. full 2:50 PM** or **Room likely** | Beside the current count when the live-data model supports the forecast. |
| No reading | Omit the count, icon, and forecast. | Reserve zero for a reported zero. |
| Sailing time | **Scheduled 2:50 PM**, **Est. 2:55 PM**, **Departed 2:56 PM** | Identify a published, predicted, or observed event. Keep lateness separate from the clock time. |

A capacity denominator describes the vessel, while the rider needs the available spots. Give the remaining count in the summary and use the detail view for the time and trend. When reporting stops, preserve the last reading as history. Avoid deriving a passenger or vehicle manifest from space counts.

Use **Little room for delay** when the recent depletion rate would reach zero within five minutes after estimated departure. The expanded chart marks departure and shows the later point at which space would run out if the boat were still loading. This sensitivity scenario assumes the recent rate continues; it supplies no probability for a departure delay.
