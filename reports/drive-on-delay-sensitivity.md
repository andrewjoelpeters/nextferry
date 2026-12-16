# Drive-on space when departure slips

The binary outlook had a sharp boundary: a projected zero just before departure meant “Est. full,” while one just after meant “Room likely.” For a room forecast inside the existing 15-minute horizon, the new conditional state asks what would happen if departure slipped up to five minutes at the recent depletion rate. A zero inside that additional window yields “Little room for delay.” Observed counts and the estimated departure remain separate.

Run the following on the pre-upgrade local June 19–July 3 archive, then compare with the same command on the parent revision.

```sh
uv run python -m scripts.backtest_drive_on data/ferry.db --source archive --lead 5
```

Of 1,356 sailing assignments, 211 had scorable calls. Previously 17 of 174 room calls eventually reached a reported zero. In this replay the unconditional room group has 5 such misses among 156 calls. The new conditional group accounts for the other 18 calls: 12 reached zero and 6 had observed space through departure. The 37 projected-full calls still include two false-full calls. Strict room accuracy has a different denominator, so show all three groups when comparing versions. In the June 26 onward slice (`--since 2026-06-26`), six of ten conditional calls reached zero; 0 of the 75 remaining room calls did.

Across all eligible observed assignments, the candidate issued 76 conditional calls. Outcomes resolved for 18 and remained unknown for 58. Every resolved conditional sailing left after schedule. Of ten that stayed until the projected zero time, nine reached zero. Of eight that left before the projected zero time, three reached zero. Three of the twelve observed zeros occurred by schedule, so the case marks vulnerability to timing or faster depletion. This sample cannot validate the outcome under an on-time counterfactual.

This is retrospective sensitivity analysis on data used during design. Archive mode uses scheduled departure in place of the published estimate and lacks the historical WSF display flag. The outcome measures reported spaces, not individual boarding. Verify the same counts prospectively by lead and direction.
