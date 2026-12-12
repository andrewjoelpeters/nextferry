from datetime import UTC, date, datetime

from scripts.audit_docked_assignment import (
    compare_export,
    export_outcomes,
    unassigned_witness,
)


def test_both_vessels_must_be_fresh_and_physically_at_the_same_terminal():
    def iso(stamp):
        return datetime.fromtimestamp(stamp, UTC).isoformat()

    scheduled = 1796220000
    issued = scheduled + 300
    docked = dict(
        DepartingTerminalID=12,
        AtDock=True,
        InService=True,
        OpRouteAbbrev=["ed-king"],
        Latitude=47.7951,
        Longitude=-122.4949,
        TimeStamp=iso(issued - 30),
    )
    assigned = dict(
        docked,
        VesselID=25,
        VesselName="Puyallup",
        ArrivingTerminalID=8,
        ScheduledDeparture=iso(scheduled),
    )
    other = dict(
        docked,
        VesselID=30,
        VesselName="Spokane",
        ArrivingTerminalID=None,
        ScheduledDeparture=None,
    )
    assert (
        unassigned_witness([assigned, other], 12, 8, scheduled, 25, "Puyallup", issued)
        == "Spokane"
    )
    assert (
        unassigned_witness(
            [assigned, other, other], 12, 8, scheduled, 25, "Puyallup", issued
        )
        is None
    )
    for field in ("ScheduledDeparture", "ArrivingTerminalID"):
        incomplete = {key: value for key, value in other.items() if key != field}
        assert (
            unassigned_witness(
                [assigned, incomplete], 12, 8, scheduled, 25, "Puyallup", issued
            )
            is None
        )
    assert (
        unassigned_witness([assigned, other], 12, 8, scheduled, 25, "Tacoma", issued)
        is None
    )
    other["TimeStamp"] = iso(issued + 1)
    assert (
        unassigned_witness([assigned, other], 12, 8, scheduled, 25, "Puyallup", issued)
        is None
    )


def test_reported_minute_keeps_already_departed_and_concurrent_signals_distinct():
    result = {("spokane", 1800)}
    assert compare_export(result, (), "Puyallup", "Spokane", 1799.9) == (
        "unassigned_later",
        "missing",
    )
    assert compare_export(result, (), "Puyallup", "Spokane", 1800) == (
        "unassigned_minute_overlap",
        "missing",
    )
    assert compare_export(result, (), "Puyallup", "Spokane", 1860) == (
        "unassigned_earlier",
        "missing",
    )
    assert compare_export({("puyallup", 1800)}, (), "Puyallup", "Spokane", 1700) == (
        "assigned_later",
        "missing",
    )


def test_export_finds_third_vessels_and_neighboring_days_can_share_a_minute(tmp_path):
    watch = tmp_path / "watch.csv"
    watch.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Tacoma,Kingston,Edmonds,23:55,00:10,11/25/2025\n"
        "Tacoma,Kingston,Edmonds,00:05,00:10,11/26/2025\n"
    )
    outcomes, shared = export_outcomes([watch], date(2025, 11, 26), date(2025, 11, 26))
    [slot] = outcomes
    assert {name for name, _ in outcomes[slot]} == {"tacoma"}
    assert shared == {slot}


def test_export_keeps_an_identifiable_slot_with_blank_actual_time(tmp_path):
    watch = tmp_path / "watch.csv"
    watch.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Puyallup,Kingston,Edmonds,21:40,,11/25/2025\n"
        "Spokane,Kingston,Edmonds,21:40,22:18,11/25/2025\n"
    )
    outcomes, _ = export_outcomes([watch], date(2025, 11, 25), date(2025, 11, 25))
    [matches] = outcomes.values()
    assert ("puyallup", None) in matches
    assert (
        compare_export(matches, (), "Puyallup", "Spokane", 0)[0] == "unresolved_export"
    )
