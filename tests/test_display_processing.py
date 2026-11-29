from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from backend.display_processing import process_routes_for_display
from backend.serializers import DirectionalSchedule, RouteSailing, RouteSchedule

PT = ZoneInfo("America/Los_Angeles")


def _make_sailing(minutes_from_now, vessel="TestVessel", delay=None):
    return RouteSailing(
        scheduled_departure=datetime.now(PT) + timedelta(minutes=minutes_from_now),
        vessel_name=vessel,
        vessel_position_num=1,
        delay_in_minutes=delay,
    )


def _make_route(sailings, departing="Seattle", arriving="Bainbridge"):
    return RouteSchedule(
        route_name=["Seattle - Bainbridge"],
        route_id=5,
        schedules=[
            DirectionalSchedule(
                departing_terminal_id=3,
                departing_terminal_name=departing,
                arriving_terminal_id=7,
                arriving_terminal_name=arriving,
                times=sailings,
            )
        ],
    )


class TestFormatVesselStatus:
    def test_docked_duration_shown_when_at_dock(self):
        """When a vessel is at dock, docked_duration should be computed from vessel_eta."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = datetime.now(PT) - timedelta(minutes=15)

        result = _format_vessel_status(sailing)
        assert result["vessel_status_key"] == "at_dock"
        assert result["docked_duration"] in ("14m", "15m", "16m")

    def test_docked_duration_hours(self):
        """Docked duration should show hours when >= 60 minutes."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = datetime.now(PT) - timedelta(minutes=75)

        result = _format_vessel_status(sailing)
        assert "1h" in result["docked_duration"]

    def test_no_docked_duration_without_eta_or_docked_since(self):
        """No docked_duration when both vessel_eta and vessel_docked_since are None."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = None
        sailing.vessel_docked_since = None

        result = _format_vessel_status(sailing)
        assert "docked_duration" not in result

    def test_docked_since_fallback_when_eta_is_null(self):
        """docked_duration computed from vessel_docked_since when eta is None."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = None
        sailing.vessel_docked_since = datetime.now(PT) - timedelta(minutes=20)

        result = _format_vessel_status(sailing)
        assert result["docked_duration"] in ("19m", "20m", "21m")
        assert "docked_at" in result

    def test_at_dock_null_eta_shows_scheduled_departure(self):
        """When at dock with null Eta and no docked_since, show scheduled departure."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = None
        sailing.vessel_docked_since = None

        result = _format_vessel_status(sailing)
        assert result["vessel_status_key"] == "at_dock"
        assert "docked_at" not in result
        # Should still show predicted_departure (falling back to scheduled time)
        assert "predicted_departure" in result

    def test_at_dock_null_eta_with_delay_shows_predicted_departure(self):
        """When at dock with null Eta but known delay, show adjusted departure."""
        from backend.display_processing import _format_vessel_status

        sailing = _make_sailing(30, delay=10)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = None
        sailing.vessel_docked_since = None

        result = _format_vessel_status(sailing)
        assert result["vessel_status_key"] == "at_dock"
        assert "predicted_departure" in result
        # predicted_departure should be scheduled_time + 10min, not scheduled_time
        scheduled_str = sailing.scheduled_departure.strftime("%I:%M %p").lstrip("0")
        assert result["predicted_departure"] != scheduled_str


class TestProcessRoutesForDisplay:
    def test_basic_processing(self):
        route = _make_route([_make_sailing(30)])
        result = process_routes_for_display([route])

        assert len(result) == 1
        assert result[0]["route_name"] == "Seattle - Bainbridge"
        assert len(result[0]["schedules"]) == 1

        sailings = result[0]["schedules"][0]["sailings"]
        assert len(sailings) == 1
        assert sailings[0]["time_until"] in ("29m", "30m")
        assert sailings[0]["status_class"] == "status-on-time"
        assert sailings[0]["vessel_name"] == "TestVessel"

    def test_limits_to_three_sailings(self):
        sailings = [_make_sailing(m) for m in [10, 20, 30, 40, 50]]
        route = _make_route(sailings)
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"]
        assert len(displayed) == 3

    def test_board_orders_by_expected_departure_before_selecting_three(self):
        route = _make_route(
            [
                _make_sailing(5, "Delayed", delay=45),
                _make_sailing(15, "First"),
                _make_sailing(25, "Second"),
                _make_sailing(35, "Third"),
            ]
        )
        displayed = process_routes_for_display([route])[0]["schedules"][0]["sailings"]
        assert [s["vessel_name"] for s in displayed] == ["First", "Second", "Third"]

    def test_delay_formatting(self):
        route = _make_route([_make_sailing(30, delay=5)])
        result = process_routes_for_display([route])

        sailing = result[0]["schedules"][0]["sailings"][0]
        assert sailing["has_delay"] is True
        assert sailing["delay_text"] == " (+5m)"
        assert sailing["status_class"] == "status-delayed"

    def test_no_delay(self):
        route = _make_route([_make_sailing(30)])
        result = process_routes_for_display([route])

        sailing = result[0]["schedules"][0]["sailings"][0]
        assert sailing["has_delay"] is False
        assert sailing["status_class"] == "status-on-time"

    def test_empty_schedules(self):
        route = _make_route([])
        result = process_routes_for_display([route])

        sailings = result[0]["schedules"][0]["sailings"]
        assert len(sailings) == 0

    def test_multiple_routes(self):
        route1 = _make_route([_make_sailing(10)])
        route2 = RouteSchedule(
            route_name=["Kingston - Edmonds"],
            route_id=6,
            schedules=[
                DirectionalSchedule(
                    departing_terminal_id=12,
                    departing_terminal_name="Kingston",
                    arriving_terminal_id=8,
                    arriving_terminal_name="Edmonds",
                    times=[_make_sailing(20)],
                )
            ],
        )
        result = process_routes_for_display([route1, route2])
        assert len(result) == 2

    @patch("backend.display_processing.get_departed_sailing_space")
    def test_departed_sailing_shows_actual_capacity(self, mock_get_space):
        mock_get_space.return_value = {
            "max_space_count": 200,
            "drive_up_space_count": 50,
        }
        sailing = _make_sailing(-10)  # departed 10 min ago
        sailing.departed = True
        route = _make_route([sailing])
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"][0]
        assert displayed["capacity"] is not None
        assert displayed["capacity"]["cars_on_board"] == 150
        assert displayed["capacity"]["total"] == 200
        assert displayed["capacity"]["percent"] == 75
        assert displayed["departed"] is True

    @patch("backend.display_processing.get_departed_sailing_space")
    def test_departed_sailing_prefers_actual_departure_time_for_main_text(
        self, mock_get_space
    ):
        mock_get_space.return_value = None
        sailing = _make_sailing(-10, delay=5)
        sailing.departed = True
        sailing.vessel_left_dock = sailing.scheduled_departure + timedelta(minutes=5)
        route = _make_route([sailing])
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"][0]
        actual_str = sailing.vessel_left_dock.strftime("%I:%M %p").lstrip("0")
        assert displayed["departed_display_time"] != displayed["scheduled_time"]
        assert displayed["departed_display_time"] == actual_str

    @patch("backend.display_processing.get_departed_sailing_space")
    def test_departed_sailing_no_snapshot_has_no_capacity(self, mock_get_space):
        mock_get_space.return_value = None
        sailing = _make_sailing(-10)
        sailing.departed = True
        route = _make_route([sailing])
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"][0]
        assert displayed["capacity"] is None

    @patch("backend.display_processing.get_departed_sailing_space")
    def test_departed_sailing_skips_fill_risk(self, mock_get_space):
        mock_get_space.return_value = {
            "max_space_count": 200,
            "drive_up_space_count": 50,
        }
        sailing = _make_sailing(-10)
        sailing.departed = True
        route = _make_route([sailing])
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"][0]
        assert displayed["fill_risk"] is None

    def test_inbound_at_dock_shows_predicted_departure_when_delayed(self):
        """When inbound vessel is at dock with a delay, the detail line should reflect
        the adjusted departure time (scheduled + delay)."""
        now = datetime.now(PT)
        inbound_sched = now + timedelta(minutes=5)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = inbound_sched
        sailing.inbound_vessel_delay_minutes = 15

        route = _make_route([sailing])
        result = process_routes_for_display([route])

        lines = result[0]["schedules"][0]["sailings"][0]["inbound_detail_lines"]
        assert len(lines) >= 1
        # Line 1: "Docked at Bainbridge Island. Departs · Est. HH:MM"
        expected_predicted = (
            (inbound_sched + timedelta(minutes=15)).strftime("%I:%M %p").lstrip("0")
        )
        assert "Bainbridge Island" in lines[0]["text"]
        assert expected_predicted in lines[0]["text"]

    def test_inbound_at_dock_no_delay_shows_scheduled_as_predicted(self):
        """When inbound vessel is at dock with no delay, the scheduled departure is
        shown directly in the detail line."""
        now = datetime.now(PT)
        inbound_sched = now + timedelta(minutes=10)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = inbound_sched

        route = _make_route([sailing])
        result = process_routes_for_display([route])

        lines = result[0]["schedules"][0]["sailings"][0]["inbound_detail_lines"]
        assert len(lines) >= 1
        expected_scheduled = inbound_sched.strftime("%I:%M %p").lstrip("0")
        assert "Bainbridge Island" in lines[0]["text"]
        assert expected_scheduled in lines[0]["text"]

    def test_inbound_at_dock_estimated_arrival_shown_in_detail_lines(self):
        """When an inbound at-dock vessel has an EtaBoundedTrace with estimated_crossing,
        inbound_detail_lines includes a second line with the estimate label."""
        from backend.serializers import EtaBoundedTrace

        now = datetime.now(PT)
        inbound_sched = now + timedelta(minutes=10)
        estimated_arr = now + timedelta(minutes=45)
        est_dep = now + timedelta(minutes=55)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = inbound_sched
        sailing.inbound_prediction_trace = EtaBoundedTrace(
            current_delay_minutes=0,
            predicted_arrival=estimated_arr,
            arrival_source="estimated_crossing",
            arriving_terminal_name="Seattle",
            turnaround_minutes=9.3,
            turnaround_source="p10_floor",
            predicted_departure=est_dep,
            delay_minutes=0,
        )

        route = _make_route([sailing])
        result = process_routes_for_display([route])

        lines = result[0]["schedules"][0]["sailings"][0]["inbound_detail_lines"]
        assert len(lines) == 2
        assert "Bainbridge Island" in lines[0]["text"]
        # Second line should include the local estimate from the trace and include the predicted departure time
        assert "Est." in lines[1]["text"] and "(WSDOT)" not in lines[1]["text"]
        est_dep_str = est_dep.strftime("%I:%M %p").lstrip("0")
        assert est_dep_str in lines[1]["text"]

    def test_inbound_at_dock_wsdot_eta_preferred_over_estimate(self):
        """When EtaBoundedTrace has arrival_source=wsdot_eta, the arrival identifies WSDOT as the source."""
        from backend.serializers import EtaBoundedTrace

        now = datetime.now(PT)
        inbound_sched = now + timedelta(minutes=10)
        wsdot_arrival = now + timedelta(minutes=40)
        est_dep = now + timedelta(minutes=50)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = inbound_sched
        sailing.inbound_prediction_trace = EtaBoundedTrace(
            current_delay_minutes=0,
            predicted_arrival=wsdot_arrival,
            arrival_source="wsdot_eta",
            arriving_terminal_name="Seattle",
            turnaround_minutes=9.3,
            turnaround_source="p10_floor",
            predicted_departure=est_dep,
            delay_minutes=0,
        )

        route = _make_route([sailing])
        result = process_routes_for_display([route])

        lines = result[0]["schedules"][0]["sailings"][0]["inbound_detail_lines"]
        assert len(lines) == 2
        # Identify WSDOT as the arrival estimate source
        assert "(WSDOT)" in lines[1]["text"]
        assert "Departs · Est." in lines[1]["text"]


class TestVesselEvents:
    def test_at_dock_pairs_events_and_times(self):
        from backend.display_processing import _vessel_events

        vessel_info = {
            "vessel_status_key": "at_dock",
            "docked_at": "9:55 AM",
            "docked_duration": "15m",
            "predicted_departure": "10:20 AM",
            "departure_time_label": "Est.",
        }
        lines = _vessel_events(vessel_info, "Seattle", "Bainbridge Island", False)
        assert lines == [
            ("Docked Seattle", "9:55 AM (15m ago)"),
            ("Departs Seattle", "Est. 10:20 AM"),
        ]

    def test_overdue_preserves_estimated_departure(self):
        from backend.display_processing import _vessel_events

        vessel_info = {
            "vessel_status_key": "at_dock",
            "docked_at": "9:55 AM",
            "docked_duration": "30m",
            "predicted_departure": "10:05 AM",
            "departure_time_label": "Est.",
            "overdue": True,
            "minutes_overdue": 20,
        }
        lines = _vessel_events(vessel_info, "Seattle", "Bainbridge Island", False)
        assert lines[-1] == ("Departs Seattle", "Est. 10:05 AM")

    def test_en_route_names_arriving_terminal(self):
        from backend.display_processing import _vessel_events

        vessel_info = {
            "vessel_status_key": "en_route",
            "left_dock": "9:30 AM",
            "departure_delay": "5 min late",
        }
        lines = _vessel_events(vessel_info, "Seattle", "Bainbridge Island", False)
        assert len(lines) == 1
        assert lines[0] == ("Departed Bainbridge Island", "9:30 AM (5 min late)")

    def test_empty_vessel_info_returns_no_lines(self):
        from backend.display_processing import _vessel_events

        lines = _vessel_events({}, "Seattle", "Bainbridge Island", False)
        assert lines == []


class TestBuildInboundDetailLines:
    def test_at_dock_no_trace_falls_back_to_bridge_line(self):
        from backend.display_processing import _build_inbound_detail_lines

        now = datetime.now(PT)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now + timedelta(minutes=5)

        lines = _build_inbound_detail_lines(sailing, "Seattle", "10:45 AM", False)
        assert len(lines) == 2
        assert "Bainbridge Island" in lines[0]["text"]
        # Fallback second line when no trace is available
        assert "Seattle" in lines[1]["text"]
        assert "10:45 AM" in lines[1]["text"]

    def test_at_dock_with_estimated_crossing_trace_shows_est(self):
        from backend.display_processing import _build_inbound_detail_lines
        from backend.serializers import EtaBoundedTrace

        now = datetime.now(PT)
        est_arrival = now + timedelta(minutes=40)
        est_dep = now + timedelta(minutes=50)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now + timedelta(minutes=5)
        sailing.inbound_prediction_trace = EtaBoundedTrace(
            current_delay_minutes=0,
            predicted_arrival=est_arrival,
            arrival_source="estimated_crossing",
            arriving_terminal_name="Seattle",
            turnaround_minutes=9.3,
            turnaround_source="p10_floor",
            predicted_departure=est_dep,
            delay_minutes=0,
        )

        lines = _build_inbound_detail_lines(sailing, "Seattle", "10:45 AM", False)
        assert len(lines) == 2
        assert "Est." in lines[1]["text"] and "(WSDOT)" not in lines[1]["text"]
        est_dep_str = est_dep.strftime("%I:%M %p").lstrip("0")
        assert est_dep_str in lines[1]["text"]

    def test_at_dock_with_wsdot_eta_trace_identifies_source(self):
        from backend.display_processing import _build_inbound_detail_lines
        from backend.serializers import EtaBoundedTrace

        now = datetime.now(PT)
        wsdot_arrival = now + timedelta(minutes=40)
        est_dep = now + timedelta(minutes=50)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now + timedelta(minutes=5)
        sailing.inbound_prediction_trace = EtaBoundedTrace(
            current_delay_minutes=0,
            predicted_arrival=wsdot_arrival,
            arrival_source="wsdot_eta",
            arriving_terminal_name="Seattle",
            turnaround_minutes=9.3,
            turnaround_source="p10_floor",
            predicted_departure=est_dep,
            delay_minutes=0,
        )

        lines = _build_inbound_detail_lines(sailing, "Seattle", "10:45 AM", False)
        assert len(lines) == 2
        assert "(WSDOT)" in lines[1]["text"]

    def test_en_route_uses_trace_predicted_arrival(self):
        from backend.display_processing import _build_inbound_detail_lines
        from backend.serializers import EtaBoundedTrace

        now = datetime.now(PT)
        left_time = now - timedelta(minutes=20)
        eta_time = now + timedelta(minutes=15)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = False
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_left_dock = left_time
        sailing.inbound_prediction_trace = EtaBoundedTrace(
            current_delay_minutes=5,
            predicted_arrival=eta_time,
            arrival_source="wsdot_eta",
            arriving_terminal_name="Seattle",
            turnaround_minutes=9.3,
            turnaround_source="p10_floor",
            predicted_departure=eta_time + timedelta(minutes=9),
            delay_minutes=5,
        )

        lines = _build_inbound_detail_lines(sailing, "Seattle", "10:45 AM", False)
        assert len(lines) == 1
        assert "Wenatchee" in lines[0]["text"]
        assert "Bainbridge Island" in lines[0]["text"]
        left_str = left_time.strftime("%I:%M %p").lstrip("0")
        assert left_str in lines[0]["text"]
        eta_str = eta_time.strftime("%I:%M %p").lstrip("0")
        assert eta_str in lines[0]["text"]
        assert "Seattle" in lines[0]["text"]


def test_drive_on_outlook_in_sailing_row():
    from backend.collector import _templates

    departure = datetime(2026, 6, 21, 15, tzinfo=PT)
    sailing = _make_sailing(30, delay=10)
    sailing.scheduled_departure = departure
    route = _make_route([sailing])
    stamp = int(departure.timestamp())
    signal = {
        "origin": 3,
        "destination": 7,
        "scheduled": stamp,
        "vessel": sailing.vessel_name,
        "remaining": 12,
        "capacity": 144,
        "state": "filling",
        "fill": stamp - 600,
        "points": [(stamp - 1200, 24), (stamp - 900, 12)],
    }
    template = _templates.get_template("next_sailings_fragment.html")

    def render():
        return template.render(
            routes=process_routes_for_display([route], outlook=[signal]),
            drive_on_enabled=True,
        )

    html = render()
    assert 'href="/drive-on?origin=3"' in html
    assert "12 car spaces" in html and "Est. full 2:50 PM" in html
    assert "Est. 3:10 PM" in html and "10 min late" in html
    assert "Report prediction issue" in html
    assert "WSDOT · 12 car spaces at 2:45 PM (24 at 2:40 PM)" in html

    signal.update(remaining=0, fill=None, state="full")
    summary = render().partition("</summary>")[0]
    assert 'aria-label="0 car spaces"' in summary and ">0</span>" in summary

    signal.update(remaining=None, fill=None, state="unknown")
    html = render()
    summary, _, expanded = html.partition("</summary>")
    assert 'class="deck-signal' not in summary
    assert ">Current car space unknown<" not in summary
    assert "Last reported:" not in summary
    assert "Last reported: 12 car spaces at 2:45 PM" in expanded
    assert '<div class="capacity-bar"' not in html and "Est. full" not in html

    signal["vessel"] = "Different vessel"
    assert "Last reported:" not in render()
    assert "Current car space unknown" in render()
