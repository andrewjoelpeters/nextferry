from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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
        # ETA + 9.3min floor = 15:52.3, sched = 15:45 → floor = 7.3 → round(7.3)=7
        # delay=2 < 4 → result = max(2, 7) = 7
        trace = predict_eta_bounded_delay(2, eta, sched, "sea-bi")
        assert trace is not None
        assert trace.delay_minutes == 7
        assert trace.source == "eta_bounded"
        assert trace.turnaround_source == "p10_floor"
        assert trace.predicted_arrival == eta
        assert trace.arrival_source == "wsdot_eta"

    def test_high_delay_ceiling_fires(self):
        """Delay > threshold: ceiling caps the prediction."""
        eta = datetime(2026, 4, 9, 15, 40, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        # floor = (15:40 + 9.3 - 15:45) = 4.3 min
        # ceiling = (15:40 + 22 - 15:45) = 17 min
        # delay=18 > 4 → result = max(4.3, min(18, 17)) = max(4.3, 17) = 17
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
        assert trace.turnaround_source == "p10_floor"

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
        """predicted_departure is ETA + turnaround constant."""
        from datetime import timedelta

        eta = datetime(2026, 4, 9, 15, 43, tzinfo=PT)
        sched = datetime(2026, 4, 9, 15, 45, tzinfo=PT)
        trace = predict_eta_bounded_delay(2, eta, sched, "sea-bi")
        assert trace is not None
        # p10 for sea-bi = 9.3 minutes
        expected = eta + timedelta(minutes=9.3)
        assert trace.predicted_departure == expected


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

    def test_flat_propagation_is_default_with_wsdot_note(self):
        """The first opposite-direction sailing stays flat_propagation but gets a wsdot_note."""
        vessel = self._make_en_route_vessel(delay_minutes=12, eta_offset_minutes=25)
        vessel.delay = timedelta(minutes=12)

        # Sailing at opposite terminal (Bainbridge departing)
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
        result = get_next_sailings_by_boat({1: [bi_sailing]}, [vessel])
        sailings = result[1]
        bi = next(s for s in sailings if not s.departed)
        # Prediction is still flat_propagation (not overridden by ETA)
        assert bi.prediction_trace is not None
        assert bi.prediction_trace.source == "flat_propagation"
        assert bi.delay_in_minutes == 12
        # WSDOT note is set when ETA predicts earlier departure
        assert bi.wsdot_note is not None
        assert "WSDOT" in bi.wsdot_note
        assert "min delay" in bi.wsdot_note
        # Inbound prediction trace still shows ETA-based reasoning
        assert bi.inbound_prediction_trace is not None
        assert bi.inbound_prediction_trace.source == "eta_bounded"

    def test_all_sailings_stay_flat_propagation(self):
        """All sailings remain flat_propagation; no re_propagated traces."""
        vessel = self._make_en_route_vessel(delay_minutes=12, eta_offset_minutes=25)
        vessel.delay = timedelta(minutes=12)

        now = _now().replace(second=0, microsecond=0)
        bi_first = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=now + timedelta(minutes=40),
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        bi_second = DirectionalSailing(
            departing_terminal_id=7,
            arriving_terminal_id=3,
            departing_terminal_name="Bainbridge Island",
            arriving_terminal_name="Seattle",
            scheduled_departure=now + timedelta(minutes=100),
            vessel_name="Tacoma",
            vessel_position_num=1,
        )
        result = get_next_sailings_by_boat({1: [bi_first, bi_second]}, [vessel])
        sailings = [s for s in result[1] if not s.departed]

        for s in sailings:
            assert s.prediction_trace is not None
            assert s.prediction_trace.source == "flat_propagation"
            assert s.delay_in_minutes == 12
        # No re_propagated traces
        for s in sailings:
            assert s.prediction_trace.source != "re_propagated"

    def test_opposite_departures_before_eta_no_note(self):
        """Opposite-terminal departures before vessel ETA skip the WSDOT note."""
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

        result = get_next_sailings_by_boat(
            {1: [opposite_before_eta, same_terminal, opposite_after_eta]}, [vessel]
        )
        sailings = [s for s in result[1] if not s.departed]

        # All sailings are flat_propagation
        for s in sailings:
            assert s.prediction_trace is not None
            assert s.prediction_trace.source == "flat_propagation"
            assert s.delay_in_minutes == 10

        # The one after ETA has a wsdot_note
        assert sailings[2].wsdot_note is not None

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
        result = get_next_sailings_by_boat({1: [bi_sailing]}, [vessel])
        bi = next(s for s in result[1] if not s.departed)

        assert bi.inbound_prediction_trace is not None
        assert bi.inbound_prediction_trace.source == "eta_bounded"
        assert bi.inbound_prediction_trace.arrival_source == "wsdot_eta"
        # inbound_prediction_trace is separate from prediction_trace now
        assert bi.inbound_prediction_trace is not bi.prediction_trace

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
        result = get_next_sailings_by_boat({1: [bi_sailing]}, [vessel])
        bi = next(s for s in result[1] if not s.departed)

        assert bi.inbound_prediction_trace is not None
        assert bi.inbound_prediction_trace.source == "eta_bounded"
        assert bi.inbound_prediction_trace.arrival_source == "estimated_crossing"
        assert bi.inbound_prediction_trace.arriving_terminal_name == "Bainbridge Island"
        assert "(est.)" in bi.inbound_prediction_trace.explanation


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
        gets its next sailing floored to the chain estimate (~30m)."""
        now = _now().replace(second=0, microsecond=0)
        sched0 = now - timedelta(minutes=15)
        docked = sched0 + timedelta(minutes=9)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.delay = timedelta(minutes=15)
        parsed0 = vessel.scheduled_departure
        sailings = {
            1: [
                DirectionalSailing(
                    departing_terminal_id=8,
                    arriving_terminal_id=12,
                    departing_terminal_name="Edmonds",
                    arriving_terminal_name="Kingston",
                    scheduled_departure=parsed0,
                    vessel_name="Walla Walla",
                    vessel_position_num=1,
                ),
                DirectionalSailing(
                    departing_terminal_id=12,
                    arriving_terminal_id=8,
                    departing_terminal_name="Kingston",
                    arriving_terminal_name="Edmonds",
                    scheduled_departure=parsed0 + timedelta(minutes=45),
                    vessel_name="Walla Walla",
                    vessel_position_num=1,
                ),
            ]
        }
        monkeypatch.setattr(
            "backend.next_sailings.get_docked_since", lambda vid, sched: docked
        )
        monkeypatch.setattr("backend.next_sailings.current_time", lambda: now)
        result = get_next_sailings_by_boat(sailings, [vessel])
        by_sched = {s.scheduled_departure: s for s in result[1]}
        assert by_sched[parsed0].delay_in_minutes == 30
        assert by_sched[parsed0 + timedelta(minutes=45)].delay_in_minutes == 30

    def test_confidence_band_set_and_ordered(self):
        """p10/p50/p90 band is stored alongside the single p50 departure."""
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        sched1 = datetime(2026, 12, 7, 16, 40, tzinfo=PT)
        docked = datetime(2026, 12, 7, 16, 4, tzinfo=PT)
        now = datetime(2026, 12, 7, 16, 10, tzinfo=PT)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.scheduled_departure = sched0
        sailings = [self._sailing(sched0, 15), self._sailing(sched1, 15)]
        _apply_chain_dwell_floor(sailings, vessel, "ed-king", docked, now=now)
        for s in sailings:
            assert s.departure_confidence_low is not None
            assert s.departure_confidence_high is not None
            assert s.departure_confidence_low <= s.departure_confidence_high
            # band brackets (or touches) the single predicted departure
            pred = s.scheduled_departure + timedelta(minutes=s.delay_in_minutes)
            assert s.departure_confidence_low <= pred <= s.departure_confidence_high

    def test_dwell_quantiles_override_constants(self):
        """Model quantiles replace route constants for the chain estimate."""
        sched0 = datetime(2026, 12, 7, 15, 55, tzinfo=PT)
        sched1 = datetime(2026, 12, 7, 16, 40, tzinfo=PT)
        vessel = _make_vessel(at_dock=True, scheduled_departure=sched0, route="ed-king")
        vessel.scheduled_departure = sched0
        sailings = [self._sailing(sched0, 0), self._sailing(sched1, 0)]
        _apply_chain_dwell_floor(
            sailings,
            vessel,
            "ed-king",
            sched0,
            now=sched0 + timedelta(minutes=10),
            dwell_quantiles={"p10": 10.0, "p50": 30.0, "p90": 40.0},
        )
        # dep0 = max(sched0, sched0+30m, now+10m) = sched0+30m -> delay 30
        assert sailings[0].delay_in_minutes == 30
        # dep1 = max(sched1, dep0+25m+30m) = sched0+85m -> delay vs sched1(+45m) = 40
        assert sailings[1].delay_in_minutes == 40
