from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend.next_sailings import (
    _apply_chain_dwell_floor,
    get_directional_schedules,
    get_next_sailings_by_boat,
    get_route_schedule_by_boat,
    get_route_vessels,
    predict_eta_bounded_delay,
    propigate_delays,
)
from backend.serializers import (
    DirectionalSailing,
    RawDeparture,
    RawDirectionalSchedule,
    Vessel,
)

PT = ZoneInfo("America/Los_Angeles")


def _now():
    return datetime.now(PT)


def _dt_to_wsdot(dt):
    """Convert a datetime to WSDOT /Date(...)/ format for the Vessel validator."""
    if dt is None:
        return None
    ms = int(dt.timestamp() * 1000)
    return f"/Date({ms}-0800)/"


def _make_vessel(
    position_num=1,
    at_dock=True,
    scheduled_departure=None,
    route="sea-bi",
    name="Walla Walla",
):
    return Vessel(
        VesselID=1,
        VesselName=name,
        DepartingTerminalID=3,
        DepartingTerminalName="Seattle",
        DepartingTerminalAbbrev="SEA",
        ArrivingTerminalID=7,
        ArrivingTerminalName="Bainbridge Island",
        ArrivingTerminalAbbrev="BI",
        Latitude=47.6,
        Longitude=-122.3,
        Speed=0.0,
        Heading=0,
        InService=True,
        AtDock=at_dock,
        LeftDock=None,
        Eta=None,
        ScheduledDeparture=_dt_to_wsdot(scheduled_departure),
        TimeStamp=_dt_to_wsdot(_now()),
        OpRouteAbbrev=[route],
        VesselPositionNum=position_num,
    )


def _make_directional_sailing(minutes_from_now, position_num=1, vessel="Walla Walla"):
    return DirectionalSailing(
        departing_terminal_id=3,
        arriving_terminal_id=7,
        departing_terminal_name="Seattle",
        arriving_terminal_name="Bainbridge Island",
        scheduled_departure=_now() + timedelta(minutes=minutes_from_now),
        vessel_name=vessel,
        vessel_position_num=position_num,
    )


def test_delay_fallback_survives_a_missing_poll_but_not_a_relief_boat_or_new_service_day(
    monkeypatch,
):
    from backend import next_sailings

    now = datetime(2026, 7, 2, 23, 30, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr(next_sailings, "CACHED_DELAYS", {})
    vessel = _make_vessel(
        at_dock=False, scheduled_departure=now - timedelta(minutes=20)
    )
    vessel.left_dock = vessel.scheduled_departure + timedelta(minutes=10)
    monkeypatch.setattr(next_sailings, "get_vessel_positions", lambda: [vessel])
    assert next_sailings.get_vessels_with_delays()[0].delay == timedelta(minutes=10)

    vessel.left_dock = None
    vessel.scheduled_departure = None
    now = now.replace(day=3, hour=0)
    assert next_sailings.get_vessels_with_delays()[0].delay == timedelta(minutes=10)
    original = vessel
    vessel = vessel.model_copy(update={"vessel_id": 2, "vessel_name": "Spokane"})
    assert next_sailings.get_vessels_with_delays()[0].delay is None
    vessel = original
    now = now.replace(hour=2, minute=58)
    vessel.scheduled_departure = now + timedelta(minutes=12)
    assert next_sailings.get_vessels_with_delays()[0].delay is None
    now = now.replace(hour=3, minute=0)
    # An underway final crossing can still report its prior-day departure after 3am.
    vessel.scheduled_departure = now - timedelta(minutes=20)
    vessel.left_dock = now - timedelta(minutes=10)
    assert next_sailings.get_vessels_with_delays()[0].delay == timedelta(minutes=10)
    vessel.scheduled_departure = now + timedelta(minutes=30)
    vessel.left_dock = None
    vessel.at_dock = True
    assert next_sailings.get_vessels_with_delays()[0].delay is None


class TestGetRouteVessels:
    def test_filters_by_route(self):
        v1 = _make_vessel(route="sea-bi")
        v2 = _make_vessel(route="ed-king", position_num=2, name="Spokane")
        route_config = {"route_name": "sea-bi"}

        result = get_route_vessels([v1, v2], route_config)
        assert len(result) == 1
        assert result[0].vessel_name == "Walla Walla"


class TestGetRouteScheduleByBoat:
    def test_groups_by_vessel(self):
        schedules = [
            RawDirectionalSchedule(
                DepartingTerminalID=3,
                DepartingTerminalName="Seattle",
                ArrivingTerminalID=7,
                ArrivingTerminalName="Bainbridge Island",
                SailingNotes="",
                Times=[
                    RawDeparture(
                        DepartingTime=_dt_to_wsdot(_now() + timedelta(hours=1)),
                        VesselName="Walla Walla",
                        VesselPositionNum=1,
                    ),
                    RawDeparture(
                        DepartingTime=_dt_to_wsdot(_now() + timedelta(hours=3)),
                        VesselName="Walla Walla",
                        VesselPositionNum=1,
                    ),
                ],
            )
        ]
        result = get_route_schedule_by_boat(schedules)
        assert 1 in result
        assert len(result[1]) == 2

    def test_sorts_by_departure(self):
        later = _now() + timedelta(hours=5)
        earlier = _now() + timedelta(hours=1)
        schedules = [
            RawDirectionalSchedule(
                DepartingTerminalID=3,
                DepartingTerminalName="Seattle",
                ArrivingTerminalID=7,
                ArrivingTerminalName="Bainbridge Island",
                SailingNotes="",
                Times=[
                    RawDeparture(
                        DepartingTime=_dt_to_wsdot(later),
                        VesselName="Walla Walla",
                        VesselPositionNum=1,
                    ),
                    RawDeparture(
                        DepartingTime=_dt_to_wsdot(earlier),
                        VesselName="Walla Walla",
                        VesselPositionNum=1,
                    ),
                ],
            )
        ]
        result = get_route_schedule_by_boat(schedules)
        assert result[1][0].scheduled_departure < result[1][1].scheduled_departure


class TestGetNextSailingsByBoat:
    def test_no_vessel_info_filters_to_future(self):
        """When no vessel info is available, only future sailings are returned.

        Note: uses a vessel with no scheduled_departure to trigger the
        'no vessel info' branch while avoiding the None.delay bug when
        current_vessel is truly None.
        """
        vessel = _make_vessel(position_num=1, scheduled_departure=None)
        sailings = {
            1: [
                _make_directional_sailing(-30),  # past
                _make_directional_sailing(30),  # future
                _make_directional_sailing(60),  # future
            ]
        }
        result = get_next_sailings_by_boat(sailings, [vessel])
        assert len(result[1]) == 2

    def test_ambiguous_active_assignment_preserves_schedule_in_both_feed_orders(self):
        departure = (_now() + timedelta(minutes=20)).replace(second=0, microsecond=0)
        active = _make_vessel(scheduled_departure=departure)
        relief = _make_vessel(scheduled_departure=departure, name="Spokane")
        sailing = _make_directional_sailing(20)
        sailing.scheduled_departure = active.scheduled_departure
        for boats in ([active, relief], [relief, active]):
            [row] = get_next_sailings_by_boat({1: [sailing]}, boats)[1]
            assert row.scheduled_departure == departure
            assert row.vessel_at_dock is None and row.prediction_trace is None
        relief.in_service = False
        [row] = get_next_sailings_by_boat({1: [sailing]}, [active, relief])[1]
        assert row.vessel_at_dock is True

    def test_at_dock_includes_current(self):
        # Use a round timestamp so WSDOT parse round-trip is exact
        departure_time = _now().replace(second=0, microsecond=0) + timedelta(minutes=5)
        vessel = _make_vessel(at_dock=True, scheduled_departure=departure_time)
        # The vessel's scheduled_departure went through WSDOT date parsing,
        # so use the parsed value for the sailing to ensure exact match
        parsed_departure = vessel.scheduled_departure
        sailings = {
            1: [
                _make_directional_sailing(-30),
                DirectionalSailing(
                    departing_terminal_id=3,
                    arriving_terminal_id=7,
                    departing_terminal_name="Seattle",
                    arriving_terminal_name="Bainbridge Island",
                    scheduled_departure=parsed_departure,
                    vessel_name="Walla Walla",
                    vessel_position_num=1,
                ),
                _make_directional_sailing(60),
            ]
        }
        result = get_next_sailings_by_boat(sailings, [vessel])
        # Should include the current sailing (at dock) + future
        assert len(result[1]) == 2

    def test_en_route_excludes_current(self):
        departure_time = _now().replace(second=0, microsecond=0) - timedelta(minutes=5)
        vessel = _make_vessel(at_dock=False, scheduled_departure=departure_time)
        parsed_departure = vessel.scheduled_departure
        sailings = {
            1: [
                DirectionalSailing(
                    departing_terminal_id=3,
                    arriving_terminal_id=7,
                    departing_terminal_name="Seattle",
                    arriving_terminal_name="Bainbridge Island",
                    scheduled_departure=parsed_departure,
                    vessel_name="Walla Walla",
                    vessel_position_num=1,
                ),
                _make_directional_sailing(60),
            ]
        }
        result = get_next_sailings_by_boat(sailings, [vessel])
        # En route: includes the just-departed sailing (marked departed) + future
        assert len(result[1]) == 2
        assert result[1][0].departed is True
        assert result[1][1].departed is False

    def test_en_route_null_fields_no_en_route_annotation(self):
        """Vessel not at dock but with null LeftDock/ETA/ScheduledDeparture must not
        annotate a future sailing as en route (issue #81: 'Later Ferry Can't be En Route').

        A vessel with all timing fields null is on an untracked trip.  Matching its
        direction against a scheduled future sailing and marking that sailing 'en route'
        would be wrong: the vessel won't be at the departing terminal for that trip.
        """
        # Vessel is en route (not at dock, moving) but all timing fields are null,
        # simulating the WSDOT null-field edge case.
        vessel = Vessel(
            VesselID=32,
            VesselName="Tacoma",
            DepartingTerminalID=3,
            DepartingTerminalName="Seattle",
            DepartingTerminalAbbrev="SEA",
            ArrivingTerminalID=7,
            ArrivingTerminalName="Bainbridge Island",
            ArrivingTerminalAbbrev="BI",
            Latitude=47.60,
            Longitude=-122.46,
            Speed=18.0,
            Heading=270,
            InService=True,
            AtDock=False,
            LeftDock=None,
            Eta=None,
            ScheduledDeparture=None,
            TimeStamp=_dt_to_wsdot(_now()),
            OpRouteAbbrev=["sea-bi"],
            VesselPositionNum=1,
        )
        # Future sailing from the same terminal (Seattle) — this must NOT be marked
        # en route since the vessel has no timing data to confirm it's on this trip.
        sailings = {1: [_make_directional_sailing(10)]}
        result = get_next_sailings_by_boat(sailings, [vessel])
        first = result[1][0]
        assert first.vessel_at_dock is None, (
            "Future sailing must not be annotated en route when vessel has null timing data"
        )


class TestGetDirectionalSchedules:
    def test_groups_by_direction(self):
        sailings_by_boat = {
            1: [
                _make_directional_sailing(30, position_num=1),
                _make_directional_sailing(90, position_num=1),
            ]
        }
        result = get_directional_schedules(sailings_by_boat)
        assert len(result) == 1
        assert len(result[0].times) == 2

    def test_multiple_directions(self):
        s1 = _make_directional_sailing(30, position_num=1)
        s2 = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=_now() + timedelta(minutes=60),
            vessel_name="Spokane",
            vessel_position_num=2,
        )
        result = get_directional_schedules({1: [s1], 2: [s2]})
        assert len(result) == 2

    def test_times_sorted_by_departure(self):
        s1 = _make_directional_sailing(60, position_num=1)
        s2 = _make_directional_sailing(30, position_num=1, vessel="Spokane")
        result = get_directional_schedules({1: [s1, s2]})
        times = result[0].times
        assert times[0].scheduled_departure < times[1].scheduled_departure


class TestPredictEtaBoundedDelay:
    def test_low_delay_floor_only(self):
        """Delay ≤ threshold: floor clamp applies, no ceiling."""
        eta = datetime(2026, 4, 9, 15, 43, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # ETA + 9.3 min is 15:52:18. The first permissible minute is 15:53.
        trace = predict_eta_bounded_delay(2, eta, sched, "sea-bi")
        assert trace is not None
        assert trace.delay_minutes == 8
        assert trace.source == "eta_bounded"
        assert trace.turnaround_source == "p10_floor"
        assert trace.predicted_arrival == eta
        assert trace.arrival_source == "wsdot_eta"

    def test_high_delay_ceiling_fires(self):
        """Delay > threshold: ceiling caps the prediction."""
        eta = datetime(2026, 4, 9, 15, 40, 45, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # The p75 ceiling is 16:02:45. Rounding to 16:03 would exceed it.
        trace = predict_eta_bounded_delay(18, eta, sched, "sea-bi")
        assert trace is not None
        assert trace.delay_minutes == 17
        assert trace.turnaround_source == "p75_ceiling"

    def test_on_time_returns_zero(self):
        """On-time vessel with early ETA → 0 delay."""
        eta = datetime(2026, 4, 9, 15, 30, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # floor = (15:30 + 9.3 - 15:45) = -5.7 → clamped to 0
        # delay=0 ≤ 4 → result = max(0, 0) = 0
        trace = predict_eta_bounded_delay(0, eta, sched, "sea-bi")
        assert trace is not None
        assert trace.delay_minutes == 0
        assert trace.turnaround_source == "observed_delay"

    def test_unknown_route_returns_none(self):
        """Unknown route falls back gracefully."""
        eta = datetime(2026, 4, 9, 15, 43, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        trace = predict_eta_bounded_delay(5, eta, sched, "unknown-route")
        assert trace is None

    def test_floor_never_negative(self):
        """Very early ETA still produces non-negative floor."""
        eta = datetime(2026, 4, 9, 15, 0, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # floor = (15:00 + 9.3 - 15:45) = -35.7 → clamped to 0
        trace = predict_eta_bounded_delay(0, eta, sched, "sea-bi")
        assert trace is not None
        assert trace.delay_minutes == 0

    def test_edmonds_kingston_route(self):
        """Ed-King route uses different turnaround constants."""
        eta = datetime(2026, 4, 9, 15, 43, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # floor = (15:43 + 14.8 - 15:45) = 12.8 → round = 13
        # delay=3 ≤ 4 → result = max(3, 13) = 13
        trace = predict_eta_bounded_delay(3, eta, sched, "ed-king")
        assert trace is not None
        assert trace.delay_minutes == 13
        assert trace.turnaround_source == "p10_floor"

    def test_predicted_departure_set(self):
        """The diagnostic time matches the rider-facing whole-minute estimate."""
        from datetime import timedelta

        eta = datetime(2026, 4, 9, 15, 43, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        trace = predict_eta_bounded_delay(2, eta, sched, "sea-bi")
        assert trace is not None
        # p10 for sea-bi = 9.3 minutes
        assert trace.predicted_departure >= eta + timedelta(minutes=9.3)
        assert trace.predicted_departure == sched + timedelta(
            minutes=trace.delay_minutes
        )


class TestPropigateDelaysZeroDelay:
    """Verify timedelta(0) is treated as a real delay, not skipped."""

    def test_zero_delay_propagates(self):
        """timedelta(0) should set delay_in_minutes=0 on all sailings."""
        sailings = [
            _make_directional_sailing(10),
            _make_directional_sailing(40),
        ]
        result = propigate_delays(timedelta(0), sailings)
        assert all(s.delay_in_minutes == 0 for s in result)

    def test_none_delay_skips_propagation(self):
        """None delay should leave sailings untouched."""
        sailings = [_make_directional_sailing(10)]
        result = propigate_delays(None, sailings)
        assert result[0].delay_in_minutes is None

    def test_flat_propagation_attaches_trace(self):
        """Each sailing should have a flat_propagation trace."""
        sailings = [
            _make_directional_sailing(10),
            _make_directional_sailing(40),
        ]
        result = propigate_delays(timedelta(minutes=8), sailings)
        for s in result:
            assert s.prediction_trace is not None
            assert s.prediction_trace.source == "flat_propagation"
            assert s.prediction_trace.delay_minutes == 8
            assert s.prediction_trace.current_delay_minutes == 8
            assert s.prediction_trace.reason == "en_route_delay"
            assert "departed late" in s.prediction_trace.explanation

    def test_flat_propagation_at_dock_reason(self):
        """reason='at_dock_delay' is set when explicitly passed."""
        sailings = [_make_directional_sailing(10)]
        result = propigate_delays(
            timedelta(minutes=5), sailings, reason="at_dock_delay"
        )
        assert result[0].prediction_trace is not None
        assert result[0].prediction_trace.reason == "at_dock_delay"
        assert "dock" in result[0].prediction_trace.explanation

    def test_trace_predicted_departure_matches_delay(self):
        """predicted_departure in trace should equal scheduled + delay."""
        sailing = _make_directional_sailing(30)
        [result] = propigate_delays(timedelta(minutes=5), [sailing])
        assert result.prediction_trace is not None
        expected = sailing.scheduled_departure + timedelta(minutes=5)
        assert result.prediction_trace.predicted_departure == expected


class TestEtaBoundedTraces:
    """Verify that ETA-bounded predictions attach correct traces to all sailings."""

    def _make_en_route_vessel(self, delay_minutes: int, eta_offset_minutes: int):
        """Create an en-route vessel heading Seattle→Bainbridge."""
        now = _now().replace(second=0, microsecond=0)
        left_dock = now - timedelta(minutes=10)
        eta = now + timedelta(minutes=eta_offset_minutes)
        scheduled = left_dock - timedelta(minutes=delay_minutes)
        return Vessel(
            VesselID=42,
            VesselName="Tacoma",
            DepartingTerminalID=3,
            DepartingTerminalName="Seattle",
            DepartingTerminalAbbrev="SEA",
            ArrivingTerminalID=7,
            ArrivingTerminalName="Bainbridge Island",
            ArrivingTerminalAbbrev="BI",
            Latitude=47.6,
            Longitude=-122.4,
            Speed=12.0,
            Heading=270,
            InService=True,
            AtDock=False,
            LeftDock=_dt_to_wsdot(left_dock),
            Eta=_dt_to_wsdot(eta),
            ScheduledDeparture=_dt_to_wsdot(scheduled),
            TimeStamp=_dt_to_wsdot(_now()),
            OpRouteAbbrev=["sea-bi"],
            VesselPositionNum=1,
        )

    def _make_at_dock_vessel(self, delay_minutes: int):
        """Create an at-dock vessel at Seattle, waiting to depart."""
        now = _now().replace(second=0, microsecond=0)
        scheduled = now + timedelta(minutes=5)
        return Vessel(
            VesselID=99,
            VesselName="Tacoma",
            DepartingTerminalID=3,
            DepartingTerminalName="Seattle",
            DepartingTerminalAbbrev="SEA",
            ArrivingTerminalID=7,
            ArrivingTerminalName="Bainbridge Island",
            ArrivingTerminalAbbrev="BI",
            Latitude=47.6,
            Longitude=-122.3,
            Speed=0.0,
            Heading=0,
            InService=True,
            AtDock=True,
            LeftDock=None,
            Eta=None,
            ScheduledDeparture=_dt_to_wsdot(scheduled),
            TimeStamp=_dt_to_wsdot(_now()),
            OpRouteAbbrev=["sea-bi"],
            VesselPositionNum=1,
        )

    @pytest.fixture(autouse=True)
    def fixed_clock(self, monkeypatch):
        now = datetime(2026, 7, 2, 14, tzinfo=PT)
        monkeypatch.setattr("tests.test_next_sailings._now", lambda: now)
        monkeypatch.setattr("backend.next_sailings.current_time", lambda: now)

    def _future_trips(self, vessel, *following):
        current = _make_directional_sailing(0, vessel=vessel.vessel_name).model_copy(
            update={"scheduled_departure": vessel.scheduled_departure}
        )
        rows = get_next_sailings_by_boat({1: [current, *following]}, [vessel])[1]
        return [s for s in rows if s.scheduled_departure != current.scheduled_departure]

    def test_missing_current_assignment_does_not_inherit_live_data(self):
        vessel = self._make_en_route_vessel(delay_minutes=12, eta_offset_minutes=25)
        vessel.delay = timedelta(minutes=12)
        future = _make_directional_sailing(40, vessel="Tacoma").model_copy(
            update={"departing_terminal_id": 7, "arriving_terminal_id": 3}
        )
        [sailing] = get_next_sailings_by_boat({1: [future]}, [vessel])[1]
        assert sailing.prediction_trace is None
        assert sailing.inbound_vessel_name is None

    def test_late_arrival_constrains_only_its_immediate_return(self):
        """A missed schedule slot remains the next return, even before the ETA."""
        vessel = self._make_en_route_vessel(delay_minutes=10, eta_offset_minutes=30)
        vessel.delay = timedelta(minutes=10)

        now = _now().replace(second=0, microsecond=0)
        opposite_before_eta = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=now + timedelta(minutes=5),
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        same_terminal = DirectionalSailing(
            departing_terminal_id=3,
            arriving_terminal_id=7,
            departing_terminal_name="Seattle",
            arriving_terminal_name="Bainbridge Island",
            scheduled_departure=now + timedelta(minutes=60),
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        opposite_after_eta = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=now + timedelta(minutes=90),
            vessel_name="Tacoma",
            vessel_position_num=1,
        )

        sailings = self._future_trips(
            vessel, opposite_before_eta, same_terminal, opposite_after_eta
        )
        assert [s.delay_in_minutes for s in sailings] == [35, 35, 50]
        assert sailings[0].prediction_trace.turnaround_source == "p10_floor"
        assert all(s.inbound_prediction_trace is None for s in sailings[1:])

    def test_previous_crossings_eta_does_not_constrain_return(self):
        vessel = self._make_en_route_vessel(delay_minutes=5, eta_offset_minutes=20)
        vessel.delay = timedelta(minutes=5)
        vessel.eta = vessel.left_dock - timedelta(minutes=1)
        next_leg = _make_directional_sailing(20, vessel="Tacoma").model_copy(
            update={
                "departing_terminal_id": vessel.arriving_terminal_id,
                "arriving_terminal_id": vessel.departing_terminal_id,
                "departing_terminal_name": vessel.arriving_terminal_name,
                "arriving_terminal_name": vessel.departing_terminal_name,
            }
        )
        [returning] = self._future_trips(vessel, next_leg)
        assert returning.inbound_vessel_left_dock == vessel.left_dock
        assert returning.inbound_vessel_eta is None
        assert returning.inbound_prediction_trace is None
        assert returning.delay_in_minutes == 15

    def test_future_sailing_cannot_inherit_unrelated_leg_eta(self):
        vessel = self._make_en_route_vessel(delay_minutes=5, eta_offset_minutes=20)
        vessel.delay = timedelta(minutes=5)
        repeated_origin = _make_directional_sailing(20, vessel="Tacoma")
        swapped_return = repeated_origin.model_copy(
            update={
                "departing_terminal_id": 7,
                "arriving_terminal_id": 3,
                "vessel_name": "Spokane",
            }
        )
        for sailing in (repeated_origin, swapped_return):
            [future] = get_next_sailings_by_boat({1: [sailing]}, [vessel])[1]
            assert future.vessel_eta is None
            assert future.vessel_at_dock is None
            assert future.inbound_vessel_eta is None
            assert future.inbound_prediction_trace is None

    def test_inbound_prediction_trace_en_route(self):
        """En-route inbound vessel: inbound_prediction_trace is set from ETA computation."""
        vessel = self._make_en_route_vessel(delay_minutes=12, eta_offset_minutes=25)
        vessel.delay = timedelta(minutes=12)

        bi_sched = _now().replace(second=0, microsecond=0) + timedelta(minutes=40)
        bi_sailing = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=bi_sched,
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        [bi] = self._future_trips(vessel, bi_sailing)

        assert bi.inbound_prediction_trace is not None
        assert bi.inbound_prediction_trace.source == "eta_bounded"
        assert bi.inbound_prediction_trace.arrival_source == "wsdot_eta"
        assert bi.inbound_prediction_trace == bi.prediction_trace
        assert bi.delay_in_minutes == 7

    def test_inbound_prediction_trace_at_dock(self):
        """At-dock inbound vessel: inbound_prediction_trace uses estimated crossing."""
        vessel = self._make_at_dock_vessel(delay_minutes=0)
        vessel.delay = timedelta(minutes=0)

        bi_sched = _now().replace(second=0, microsecond=0) + timedelta(minutes=50)
        bi_sailing = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=bi_sched,
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        [bi] = self._future_trips(vessel, bi_sailing)

        assert bi.inbound_prediction_trace is not None
        assert bi.inbound_prediction_trace.source == "eta_bounded"
        assert bi.inbound_prediction_trace.arrival_source == "estimated_crossing"
        assert bi.inbound_prediction_trace.arriving_terminal_name == "Bainbridge Island"
        assert bi.inbound_prediction_trace.predicted_departure == bi_sched
        assert bi.inbound_prediction_trace.delay_minutes == 0
        earliest = bi.inbound_prediction_trace.predicted_arrival
        tight_slot = bi_sailing.model_copy(update={"scheduled_departure": earliest})
        [tight] = self._future_trips(vessel, tight_slot)
        assert tight.delay_in_minutes == 10
        assert (
            tight.inbound_prediction_trace.predicted_departure
            == earliest + timedelta(minutes=10)
        )
        assert "Est." in bi.inbound_prediction_trace.explanation


class TestChainDwellFloor:
    """Gated dwell-chain floor: only while the previous sailing is still docked."""

    def _sailing(self, sched, delay):
        s = DirectionalSailing(
            departing_terminal_id=8,
            arriving_terminal_id=12,
            departing_terminal_name="Edmonds",
            arriving_terminal_name="Kingston",
            scheduled_departure=sched,
            vessel_name="Spokane",
            vessel_position_num=1,
        )
        s.delay_in_minutes = delay
        return s

    def test_worked_example_spokane_dec7(self):
        """MV Spokane, Dec 7 2026: docked Edmonds 16:04 for the 15:55 sailing,
        still there at 16:10. Flat said 15m for the 16:40 sailing; actual was 30m.
        Chain: dep0 = max(15:55, 16:04+20.6m, 16:10) = 16:24.6;
        dep1 = max(16:40, 16:24.6+25m crossing+20.6m dwell) = 17:10.2 -> delay 30m."""
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        sched1 = datetime(2026, 12, 7, 16, 40, tzinfo=PT)
        docked = datetime(2026, 12, 7, 16, 4, tzinfo=PT)
        now = datetime(2026, 12, 7, 16, 10, tzinfo=PT)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.scheduled_departure = sched0
        sailings = [self._sailing(sched0, 15), self._sailing(sched1, 15)]
        _apply_chain_dwell_floor(sailings, vessel, "ed-king", docked, now=now)
        assert sailings[0].delay_in_minutes == 30
        assert sailings[1].delay_in_minutes == 30

    def test_en_route_vessel_untouched(self):
        """Gate: en-route vessels keep flat propagation."""
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        sched1 = datetime(2026, 12, 7, 16, 40, tzinfo=PT)
        vessel = _make_vessel(
            at_dock=False, scheduled_departure=sched0, route="ed-king"
        )
        vessel.scheduled_departure = sched0
        sailings = [self._sailing(sched0, 15), self._sailing(sched1, 15)]
        _apply_chain_dwell_floor(
            sailings, vessel, "ed-king", sched0, now=sched0 + timedelta(minutes=15)
        )
        assert [s.delay_in_minutes for s in sailings] == [15, 15]

    def test_chain_below_flat_unchanged(self):
        """Floor only raises: a chain estimate below flat leaves flat in place."""
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        sched1 = datetime(2026, 12, 7, 16, 40, tzinfo=PT)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.scheduled_departure = sched0
        # Docked 30m before schedule: dep0 = sched0 (dwell fits in slack) -> chain 0 < flat 5
        sailings = [self._sailing(sched0, 5), self._sailing(sched1, 5)]
        _apply_chain_dwell_floor(
            sailings,
            vessel,
            "ed-king",
            sched0 - timedelta(minutes=30),
            now=sched0 - timedelta(minutes=20),
        )
        assert [s.delay_in_minutes for s in sailings] == [5, 5]

    def test_unknown_route_and_missing_docked_since_noop(self):
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.scheduled_departure = sched0
        sailings = [self._sailing(sched0, 15)]
        _apply_chain_dwell_floor(sailings, vessel, "unknown", sched0, now=sched0)
        _apply_chain_dwell_floor(sailings, vessel, "ed-king", None, now=sched0)
        assert sailings[0].delay_in_minutes == 15

    def test_integration_raises_next_sailing_delay(self, monkeypatch):
        """Through get_next_sailings_by_boat: at-dock vessel with elapsed delay 15m
        gets its current and return sailings floored to the chain estimate."""
        now = _now().replace(second=0, microsecond=0)
        sched0 = now - timedelta(minutes=15)
        docked = sched0 + timedelta(minutes=9)
        # sea-bi defaults from _make_vessel: Seattle(3) -> Bainbridge Island(7)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="sea-bi")
        vessel.delay = timedelta(minutes=15)
        current = _make_directional_sailing(0, vessel=vessel.vessel_name).model_copy(
            update={"scheduled_departure": vessel.scheduled_departure}
        )
        returning = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=vessel.scheduled_departure + timedelta(minutes=45),
            vessel_name=vessel.vessel_name,
            vessel_position_num=1,
        )
        monkeypatch.setattr(
            "backend.next_sailings.get_docked_since", lambda vid, sched: docked
        )
        monkeypatch.setattr("backend.next_sailings.current_time", lambda: now)
        result = get_next_sailings_by_boat({1: [current, returning]}, [vessel])
        by_sched = {s.scheduled_departure: s for s in result[1]}
        # chain: dep0 = max(sched0, docked+16.4m, now) ~= sched0+25m -> delay 25
        assert by_sched[vessel.scheduled_departure].delay_in_minutes == 25
        # dep1 = max(sched1, dep0+35m crossing+16.4m dwell) -> delay ~28-30
        assert (
            by_sched[
                vessel.scheduled_departure + timedelta(minutes=45)
            ].delay_in_minutes
            >= 28
        )


def test_late_boat_recovers_across_linked_turns_and_midnight(monkeypatch):
    from backend import next_sailings

    now = datetime(2026, 7, 2, 22, 4, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    vessel = _make_vessel(
        at_dock=False, scheduled_departure=now - timedelta(minutes=40)
    )
    vessel.left_dock = vessel.scheduled_departure + timedelta(minutes=34)
    vessel.eta = now + timedelta(minutes=24)
    vessel.delay = timedelta(minutes=34)
    current = _make_directional_sailing(0).model_copy(
        update={"scheduled_departure": vessel.scheduled_departure}
    )
    trips = [current]
    for offset, reverse in [(8, True), (83, False), (165, True)]:
        dep = now + timedelta(minutes=offset)
        trips.append(
            current.model_copy(
                update={
                    "departing_terminal_id": 7 if reverse else 3,
                    "arriving_terminal_id": 3 if reverse else 7,
                    "scheduled_departure": dep,
                    "scheduled_arrival": dep + timedelta(minutes=35),
                }
            )
        )
    rows = get_next_sailings_by_boat({1: trips}, [vessel])[1]
    assert [s.delay_in_minutes for s in rows] == [34, 34, 16, 0]
    assert rows[1].inbound_vessel_name == vessel.vessel_name
    assert all(s.inbound_vessel_name is None for s in rows[2:])


@pytest.mark.parametrize("naive_feed_eta", [False, True])
def test_archived_walla_walla_eta_outlier_uses_the_crossing_estimate(
    monkeypatch, tmp_path, naive_feed_eta
):
    from contextlib import closing
    from types import SimpleNamespace

    from backend import next_sailings
    from backend.database import get_connection, init_db
    from backend.drive_on import build_outlook

    # WSF archived Walla Walla position received at 4:29:36 PM PST on November 4.
    now = datetime(2025, 11, 4, 16, 30, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "guarded.db")
    init_db()
    vessel = _make_vessel(
        at_dock=False, scheduled_departure=now - timedelta(minutes=40)
    )
    vessel.left_dock = now.replace(hour=16, minute=7, second=58)
    reported = (
        now + timedelta(hours=3)
        if naive_feed_eta
        else datetime(2025, 11, 6, 10, 58, tzinfo=PT)
    )
    vessel.eta = reported.replace(tzinfo=None) if naive_feed_eta else reported
    vessel.delay = vessel.left_dock - vessel.scheduled_departure
    current = _make_directional_sailing(0).model_copy(
        update={
            "scheduled_departure": vessel.scheduled_departure,
            "departing_terminal_name": "Bainbridge Island",
            "arriving_terminal_name": "Seattle",
        }
    )
    returning = current.model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "departing_terminal_name": "Seattle",
            "arriving_terminal_name": "Bainbridge Island",
            "scheduled_departure": now + timedelta(minutes=15),
        }
    )
    _, following = get_next_sailings_by_boat({1: [current, returning]}, [vessel])[1]
    trace = following.inbound_prediction_trace
    assert trace.arrival_source == "estimated_crossing"
    assert trace.predicted_arrival == now.replace(minute=48, second=58)
    assert trace.predicted_departure == now.replace(hour=17, minute=2)
    assert trace.rejected_wsdot_eta == reported
    assert following.inbound_vessel_eta is None
    assert "crossing estimate" in trace.explanation
    with closing(get_connection()) as db:
        rows = build_outlook(
            db,
            [
                SimpleNamespace(
                    schedules=[
                        SimpleNamespace(
                            departing_terminal_id=7,
                            arriving_terminal_id=3,
                            times=[following],
                        )
                    ]
                )
            ],
            [],
            int(now.timestamp()),
        )
    assert rows[0]["departure"] == int(trace.predicted_departure.timestamp())
    assert rows[0]["rejected_wsdot_eta"] == int(reported.timestamp())


@pytest.mark.parametrize(
    "position_age,receipt_age,publish_lag,expected_shadow",
    [(90, 85, 0, True), (181, 176, 0, False), (90, 95, 0, False), (90, 85, 91, False)],
)
def test_archived_tacoma_position_is_a_shadow_on_the_immediate_return(
    monkeypatch, tmp_path, position_age, receipt_age, publish_lag, expected_shadow
):
    from contextlib import closing
    from types import SimpleNamespace

    from backend import next_sailings
    from backend.database import get_connection, init_db
    from backend.drive_on import build_outlook

    now = datetime(2026, 1, 30, 17, 20, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "shadow.db")
    init_db()
    vessel = _make_vessel(
        at_dock=False,
        scheduled_departure=now - timedelta(minutes=35),
        name="Tacoma",
    )
    vessel.left_dock = now.replace(hour=16, minute=54, second=31)
    vessel.eta = now.replace(minute=51)
    vessel.delay = vessel.left_dock - vessel.scheduled_departure
    vessel.timestamp = now - timedelta(seconds=position_age)
    vessel.latitude, vessel.longitude, vessel.speed = 47.606548, -122.488743, 12.3
    vessel.departing_terminal_id, vessel.arriving_terminal_id = 7, 3
    current = _make_directional_sailing(0, vessel="Tacoma").model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "scheduled_departure": vessel.scheduled_departure,
        }
    )
    returning = current.model_copy(
        update={
            "departing_terminal_id": 3,
            "arriving_terminal_id": 7,
            "scheduled_departure": now.replace(minute=35),
        }
    )
    later = current.model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "scheduled_departure": now.replace(hour=19, minute=0),
        }
    )
    _, following, next_trip = get_next_sailings_by_boat(
        {1: [current, returning, later]},
        [vessel],
        vessel_received_at=now - timedelta(seconds=receipt_age),
    )[1]
    trace = following.inbound_prediction_trace
    assert trace.predicted_departure == now.replace(hour=18, minute=1)
    assert following.inbound_vessel_eta == vessel.eta
    assert next_trip.prediction_trace.position_eta_shadow is None
    with closing(get_connection()) as db:
        rows = build_outlook(
            db,
            [
                SimpleNamespace(
                    schedules=[
                        SimpleNamespace(
                            departing_terminal_id=3,
                            arriving_terminal_id=7,
                            times=[following],
                        )
                    ]
                )
            ],
            [],
            int(now.timestamp()) + publish_lag,
        )
    assert rows[0]["departure"] == int(trace.predicted_departure.timestamp())
    if not expected_shadow:
        assert "position_eta_shadow" not in rows[0]
    else:
        assert rows[0]["position_eta_shadow"]["departure"] == int(
            now.replace(minute=44).timestamp()
        )
        assert (
            rows[0]["position_eta_shadow"]["reported_at"]
            == vessel.timestamp.timestamp()
        )


def test_position_ceiling_rejects_implausible_speed_since_departure():
    from backend.inbound_position import TERMINALS, arrival_ceiling

    assert (
        arrival_ceiling((7, 3), TERMINALS[3], 15, 1001, 1000, 1001, 1001, 2100) is None
    )


def test_inbound_eta_guard_retains_utc_for_elapsed_archive_replay():
    from backend.next_sailings import _inbound_eta_fallback

    # The fallback falls in the second 1 a.m. hour in Pacific time.
    left = datetime(2026, 11, 1, 8, 30, tzinfo=UTC)
    fallback = _inbound_eta_fallback(
        left + timedelta(hours=3), left, left + timedelta(minutes=20), "sea-bi"
    )
    assert fallback.isoformat() == "2026-11-01T09:11:00+00:00"


def test_inbound_eta_guard_respects_plausible_remaining_crossing_time():
    from backend.next_sailings import _inbound_eta_fallback

    left = datetime(2026, 7, 2, 14, tzinfo=PT)
    eta = left + timedelta(minutes=70)
    now = left + timedelta(minutes=35)
    assert _inbound_eta_fallback(eta, left, now, "sea-bi") is None
    assert _inbound_eta_fallback(eta, None, now, "sea-bi") is None
    eta += timedelta(seconds=1)
    assert _inbound_eta_fallback(eta, left, now, "sea-bi") == left + timedelta(
        minutes=41
    )
    assert (
        _inbound_eta_fallback(eta, left, now + timedelta(seconds=1), "sea-bi") is None
    )


def test_extreme_eta_stays_rejected_as_spokane_passes_its_usual_crossing_time(
    monkeypatch,
):
    from backend import next_sailings

    first = datetime(2025, 12, 16, 16, 20, 18, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: _now)
    vessel = _make_vessel(
        at_dock=False,
        route="ed-king",
        name="Spokane",
        scheduled_departure=first.replace(hour=15, minute=55, second=0),
    )
    vessel.departing_terminal_id, vessel.arriving_terminal_id = 8, 12
    vessel.left_dock = first.replace(hour=15, minute=57, second=5)
    vessel.delay = vessel.left_dock - vessel.scheduled_departure
    current = _make_directional_sailing(0, vessel="Spokane").model_copy(
        update={
            "scheduled_departure": vessel.scheduled_departure,
            "departing_terminal_id": 8,
            "arriving_terminal_id": 12,
        }
    )
    returning = current.model_copy(
        update={
            "departing_terminal_id": 12,
            "arriving_terminal_id": 8,
            "scheduled_departure": first.replace(minute=40, second=0),
        }
    )
    for _now, raw, expected in (
        (first, first.replace(hour=17, minute=53, second=0), 43),
        (
            first.replace(minute=25),
            first.replace(hour=18, minute=0, second=0),
            47,
        ),
    ):
        vessel.eta = raw
        _, following = get_next_sailings_by_boat({1: [current, returning]}, [vessel])[1]
        trace = following.inbound_prediction_trace
        assert trace.rejected_wsdot_eta == raw
        assert trace.predicted_departure == first.replace(minute=expected, second=0)
        assert following.inbound_vessel_eta is None


def test_guard_and_board_use_elapsed_time_across_the_pacific_fold(monkeypatch):
    from backend import display_processing, next_sailings, utils
    from backend.serializers import DirectionalSchedule, RouteSchedule

    now = datetime(2026, 11, 1, 1, 50, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr(display_processing, "current_time", lambda: now)
    monkeypatch.setattr(utils, "current_time", lambda: now)
    vessel = _make_vessel(at_dock=False, scheduled_departure=now.replace(minute=10))
    vessel.left_dock = now.replace(minute=25)
    vessel.eta = now.replace(minute=40, fold=1)
    vessel.delay = timedelta(minutes=15)
    current = _make_directional_sailing(0).model_copy(
        update={"scheduled_departure": vessel.scheduled_departure}
    )
    returning = current.model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "scheduled_departure": now.replace(minute=55),
        }
    )
    _, following = get_next_sailings_by_boat({1: [current, returning]}, [vessel])[1]
    trace = following.inbound_prediction_trace
    assert trace.rejected_wsdot_eta == vessel.eta
    assert trace.predicted_arrival.isoformat() == "2026-11-01T01:06:00-08:00"
    assert trace.predicted_departure.isoformat() == "2026-11-01T01:16:00-08:00"
    schedule = DirectionalSchedule(
        departing_terminal_id=7,
        departing_terminal_name="Seattle",
        arriving_terminal_id=3,
        arriving_terminal_name="Bainbridge Island",
        times=[following.to_route_sailing()],
    )
    routes = display_processing.process_routes_for_display(
        [
            RouteSchedule(
                route_name=["Seattle - Bainbridge"], route_id=5, schedules=[schedule]
            )
        ]
    )
    card = routes[0]["schedules"][0]["sailings"][0]
    assert card["estimated_departure"] == "1:16 AM"
    assert card["time_until"] == "26m"
    assert card["alert_eta"] is None


def test_relief_assignment_breaks_prediction_chain(monkeypatch):
    from backend import next_sailings

    now = datetime(2026, 7, 2, 14, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    vessel = _make_vessel(at_dock=True, scheduled_departure=now - timedelta(minutes=34))
    vessel.delay = timedelta(minutes=34)
    current = _make_directional_sailing(0).model_copy(
        update={"scheduled_departure": vessel.scheduled_departure}
    )
    relief = current.model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "scheduled_departure": now + timedelta(minutes=20),
            "vessel_name": "Spokane",
        }
    )
    returns = relief.model_copy(
        update={
            "vessel_name": vessel.vessel_name,
            "scheduled_departure": now + timedelta(minutes=95),
        }
    )
    rows = get_next_sailings_by_boat({1: [current, relief, returns]}, [vessel])[1]
    assert rows[0].delay_in_minutes == 34
    assert all(
        s.delay_in_minutes is None and s.inbound_vessel_name is None for s in rows[1:]
    )


def test_docked_boat_uses_reported_docking_instead_of_previous_legs_delay(monkeypatch):
    from backend import next_sailings

    now = datetime(2026, 7, 2, 15, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr(next_sailings, "CACHED_DELAYS", {})
    vessel = _make_vessel(
        at_dock=False, scheduled_departure=now - timedelta(minutes=85)
    )
    vessel.left_dock = vessel.scheduled_departure + timedelta(minutes=34)
    monkeypatch.setattr(next_sailings, "get_vessel_positions", lambda: [vessel])
    assert next_sailings.get_vessels_with_delays()[0].delay == timedelta(minutes=34)
    vessel.scheduled_departure = now + timedelta(minutes=2)
    vessel.at_dock = True
    vessel.eta = now - timedelta(minutes=2)
    # WSDOT can retain the prior crossing's LeftDock at the terminal.
    assert next_sailings.get_vessels_with_delays()[0].delay == timedelta(minutes=6)
    vessel.eta = now - timedelta(minutes=30)
    assert next_sailings.get_vessels_with_delays()[0].delay is None


def test_overlapping_published_assignments_cannot_create_live_return(monkeypatch):
    from backend import next_sailings

    now = datetime(2026, 7, 2, 14, tzinfo=PT)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    vessel = _make_vessel(at_dock=True, scheduled_departure=now)
    vessel.eta = now - timedelta(minutes=20)
    current = _make_directional_sailing(0).model_copy(
        update={
            "scheduled_departure": now,
            "scheduled_arrival": now + timedelta(minutes=40),
        }
    )
    overlap = current.model_copy(
        update={
            "departing_terminal_id": 7,
            "arriving_terminal_id": 3,
            "scheduled_departure": now + timedelta(minutes=35),
        }
    )
    _, returning = get_next_sailings_by_boat({1: [current, overlap]}, [vessel])[1]
    assert returning.prediction_trace is None
    assert returning.inbound_vessel_name is None


def test_repeated_pacific_hour_keeps_the_two_sailing_assignments_distinct(monkeypatch):
    from backend import next_sailings

    first = datetime(2026, 11, 1, 1, 20, tzinfo=PT)
    second = first.replace(fold=1)
    now = second.replace(minute=15)
    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr(next_sailings, "get_docked_since", lambda *args: None)
    sailings = [
        _make_directional_sailing(0).model_copy(update={"scheduled_departure": stamp})
        for stamp in (first, second)
    ]
    vessel = _make_vessel(scheduled_departure=second)

    for positions in ([], [vessel]):
        board = get_next_sailings_by_boat({1: sailings}, positions)[1]
        assert [trip.scheduled_departure.isoformat() for trip in board] == [
            second.isoformat()
        ]
        assert board[0].vessel_at_dock is (True if positions else None)


@pytest.mark.parametrize("fixed_offset", [False, True])
@pytest.mark.parametrize(
    ("scheduled", "now"),
    [
        (
            datetime(2026, 11, 1, 1, 55, tzinfo=PT),
            datetime(2026, 11, 1, 1, 5, tzinfo=PT, fold=1),
        ),
        (
            datetime(2026, 3, 8, 1, 55, tzinfo=PT),
            datetime(2026, 3, 8, 3, 5, tzinfo=PT),
        ),
    ],
)
def test_dock_departure_forecast_uses_elapsed_minutes_across_pacific_clock_change(
    monkeypatch, scheduled, now, fixed_offset
):
    from backend import next_sailings
    from backend.display_processing import _departure_estimate
    from backend.live_data import build_ferry_data

    monkeypatch.setattr(next_sailings, "current_time", lambda: now)
    monkeypatch.setattr(next_sailings, "get_docked_since", lambda *args: None)
    monkeypatch.setattr(next_sailings, "CACHED_DELAYS", {})
    vessel = _make_vessel(scheduled_departure=scheduled)
    vessel.eta = scheduled.replace(minute=50)
    if fixed_offset:
        scheduled = datetime.fromisoformat(scheduled.isoformat())
        vessel.scheduled_departure = scheduled
    trip = _make_directional_sailing(0).model_copy(
        update={"scheduled_departure": scheduled}
    )

    monkeypatch.setattr(next_sailings, "get_vessel_positions", lambda: [vessel])
    next_sailings.get_vessels_with_delays()
    assert vessel.delay == timedelta(minutes=10)
    board = get_next_sailings_by_boat({1: [trip]}, [vessel])[1][0]
    expected = now.isoformat()
    assert board.prediction_trace.predicted_departure.isoformat() == expected
    assert _departure_estimate(board).isoformat() == expected
    assert build_ferry_data([vessel])[0]["PredictedDeparture"] == expected
