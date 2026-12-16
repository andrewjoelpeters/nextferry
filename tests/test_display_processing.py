from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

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
    def test_departed_sailing_shows_timestamped_report(self, mock_get_space):
        mock_get_space.return_value = {
            "max_space_count": 200,
            "drive_up_space_count": 50,
            "observed": 0,
        }
        sailing = _make_sailing(-10)  # departed 10 min ago
        sailing.departed = True
        route = _make_route([sailing])
        result = process_routes_for_display([route])

        displayed = result[0]["schedules"][0]["sailings"][0]
        assert displayed["capacity"] is not None
        assert displayed["capacity"]["spaces"] == 50
        assert displayed["capacity"]["total"] == 200
        assert displayed["capacity"]["reported_at"] == "4:00 PM"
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


@patch("backend.display_processing.get_departed_sailing_space", return_value=None)
@pytest.mark.parametrize(
    "eta_minutes, credible", [(25, True), (-20, False), (None, False)]
)
def test_departed_events_only_show_credible_destination_eta(
    mock_space, eta_minutes, credible
):
    sailing = _make_sailing(-10)
    sailing.departed = True
    sailing.vessel_at_dock = False
    sailing.vessel_left_dock = sailing.scheduled_departure
    if eta_minutes is not None:
        sailing.vessel_eta = sailing.vessel_left_dock + timedelta(minutes=eta_minutes)
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert row["events"][0] == {
        "label": "Departed Seattle",
        "time": row["departed_display_time"],
        "kind": "observed",
    }
    assert [event["label"] for event in row["events"][1:]] == (
        ["Arrives Bainbridge"] if credible else []
    )
    if credible:
        assert row["events"][1]["source"] == "wsdot_eta"


def test_docked_future_eta_uses_previous_observation():
    sailing = _make_sailing(30)
    sailing.vessel_at_dock = True
    sailing.vessel_eta = sailing.scheduled_departure
    sailing.vessel_docked_since = sailing.scheduled_departure - timedelta(minutes=40)
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert row["events"][0]["label"] == "Docked Seattle"
    assert row["events"][0]["time"].startswith(
        sailing.vessel_docked_since.strftime("%-I:%M %p")
    )
    sailing.vessel_docked_since = None
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert [event["label"] for event in row["events"]] == ["Departs Seattle"]


def test_each_upcoming_sailing_offers_a_reminder_without_a_vessel_assignment():
    from backend.collector import _templates

    sailings = [_make_sailing(minutes) for minutes in (10, 30, 50)]
    sailings[0].vessel_at_dock = True
    sailings[-1].vessel_name = None
    routes = process_routes_for_display([_make_route(sailings)])
    html = _templates.get_template("next_sailings_fragment.html").render(routes=routes)
    assert html.count("openAlertPicker(this)") == 3


def test_schedule_only_requires_published_arrival_and_excludes_cancellations():
    from backend.collector import _templates

    sailing = _make_sailing(30)
    route = _make_route([sailing])
    template = _templates.get_template("next_sailings_fragment.html")

    def render(outlook=()):
        return template.render(
            routes=process_routes_for_display([route], outlook=outlook)
        )

    assert 'class="leg-timeline"' not in render()
    sailing.scheduled_arrival = sailing.scheduled_departure + timedelta(minutes=35)
    assert 'class="leg-timeline"' in render()
    assert "<dt>Arrives Bainbridge</dt><dd>Scheduled " in render()
    sailing.delay_in_minutes = 5
    assert 'class="leg-timeline"' not in render()
    html = render(
        [
            dict(
                origin=3,
                destination=7,
                scheduled=int(sailing.scheduled_departure.timestamp()),
                vessel=sailing.vessel_name,
                state="cancelled",
                remaining=None,
            )
        ]
    )
    assert 'class="leg-event' not in html and "Cancelled" in html
    assert "openAlertPicker(this)" not in html and "Est. " not in html
    assert "Report prediction issue" not in html
    assert "Scheduled " in html


@pytest.mark.parametrize(
    ("delay", "prefix", "outbound", "own"),
    [
        (0, "Scheduled", "2:00 PM", "3:15 PM"),
        (10, "Est.", "2:10 PM", "3:25 PM"),
    ],
)
def test_inbound_docked_events_use_card_departure_instead_of_trace_minimum(
    delay, prefix, outbound, own, monkeypatch
):
    from backend.serializers import EtaBoundedTrace

    scheduled = datetime(2026, 7, 2, 14, tzinfo=PT)
    monkeypatch.setattr("backend.display_processing.current_time", lambda: scheduled)
    sailing = _make_sailing(60, delay=delay)
    sailing.scheduled_departure = scheduled + timedelta(minutes=75)
    sailing.inbound_vessel_name = "Wenatchee"
    sailing.inbound_vessel_from_terminal = "Bainbridge Island"
    sailing.inbound_vessel_at_dock = True
    sailing.inbound_vessel_docked_at = scheduled - timedelta(minutes=15)
    sailing.inbound_vessel_scheduled_departure = scheduled
    sailing.inbound_vessel_delay_minutes = delay
    arrival = scheduled + timedelta(minutes=35 + delay)
    sailing.inbound_prediction_trace = EtaBoundedTrace(
        current_delay_minutes=delay,
        predicted_arrival=arrival,
        arrival_source="estimated_crossing",
        arriving_terminal_name="Seattle",
        turnaround_minutes=9.3,
        turnaround_source="p10_floor",
        predicted_departure=arrival + timedelta(minutes=10),
        delay_minutes=delay,
    )
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert row["estimated_departure"] == own
    assert row["events"] == [
        {
            "label": "Docked Bainbridge Island",
            "time": "1:45 PM (15m ago)",
            "kind": "observed",
        },
        {
            "label": "Departs Bainbridge Island",
            "time": f"{prefix} {outbound}",
            "kind": "",
        },
        {
            "label": "Arrives Seattle",
            "time": f"Est. {arrival:%-I:%M %p}",
            "kind": "",
            "source": "estimated_crossing",
        },
        {
            "label": "Departs Seattle",
            "time": f"{prefix} {own}",
            "kind": "departure-event",
        },
    ]


def test_inbound_docked_without_arrival_timestamp():
    sailing = _make_sailing(60)
    sailing.inbound_vessel_name = "Wenatchee"
    sailing.inbound_vessel_at_dock = True
    sailing.inbound_vessel_from_terminal = "Bainbridge Island"
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert row["events"] == [
        {"label": "Docked Bainbridge Island", "time": "", "kind": "observed"},
        {
            "label": "Departs Seattle",
            "time": f"Scheduled {row['scheduled_time']}",
            "kind": "departure-event",
        },
    ]


@pytest.mark.parametrize("has_eta", [True, False])
def test_underway_timeline_preserves_observed_departure_without_an_eta(
    has_eta, monkeypatch
):
    left = datetime(2026, 7, 2, 13, 15, tzinfo=PT)
    monkeypatch.setattr(
        "backend.display_processing.current_time", lambda: left + timedelta(minutes=5)
    )
    sailing = _make_sailing(60, delay=5)
    sailing.inbound_vessel_name = "Wenatchee"
    sailing.inbound_vessel_at_dock = False
    sailing.inbound_vessel_from_terminal = "Bainbridge Island"
    sailing.inbound_vessel_left_dock = left
    sailing.inbound_vessel_eta = left + timedelta(minutes=35) if has_eta else None
    row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    expected = [
        {"label": "Departed Bainbridge Island", "time": "1:15 PM", "kind": "observed"}
    ]
    if has_eta:
        expected.append(
            {
                "label": "Arrives Seattle",
                "time": "Est. 1:50 PM",
                "kind": "",
                "source": "wsdot_eta",
            }
        )
    expected.append(
        {
            "label": "Departs Seattle",
            "time": f"Est. {row['estimated_departure']}",
            "kind": "departure-event",
        }
    )
    assert row["events"] == expected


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
    assert "12 spaces left" in html and "Est. full 2:50 PM" in html
    assert "Est. 3:10 PM" in html and "10 min late" in html
    assert "Report prediction issue" in html
    assert "Reported at 2:45 PM" in html

    signal.update(remaining=0, fill=None, state="full")
    summary = render().partition("</summary>")[0]
    assert (
        'aria-label="0 spaces left"' in summary and ">0 spaces left</span>" in summary
    )

    signal.update(remaining=None, fill=None, state="unknown")
    html = render()
    summary, _, expanded = html.partition("</summary>")
    assert 'class="deck-signal' not in summary
    assert ">Current car space unknown<" not in summary
    assert "Last report ·" not in summary
    assert "Last report · 12 spaces at 2:45 PM" in expanded
    assert '<div class="capacity-bar"' not in html and "Est. full" not in html

    signal["vessel"] = "Different vessel"
    assert "Last report ·" not in render()
    assert "Current car space unknown" not in render()


@pytest.mark.parametrize(
    ("now", "departure"),
    [
        (
            datetime(2026, 11, 1, 1, 50, tzinfo=PT),
            datetime(2026, 11, 1, 1, 16, tzinfo=PT, fold=1),
        ),
        (
            datetime(2026, 3, 8, 1, 50, tzinfo=PT),
            datetime(2026, 3, 8, 3, 16, tzinfo=PT),
        ),
    ],
)
def test_board_countdown_uses_elapsed_time_across_pacific_clock_change(
    monkeypatch, now, departure
):
    from backend import display_processing, utils

    monkeypatch.setattr(display_processing, "current_time", lambda: now)
    monkeypatch.setattr(utils, "current_time", lambda: now)
    sailing = _make_sailing(0).model_copy(update={"scheduled_departure": departure})

    card = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
        "sailings"
    ][0]
    assert card["time_until"] == "26m"


class TestDockedDurationNote:
    """Docked-for-X note + long-dock flag on the event-timeline display."""

    def _inbound_sailing(self, docked_minutes_ago, expected_dwell):
        now = datetime.now(PT)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now + timedelta(minutes=5)
        sailing.inbound_vessel_docked_at = now - timedelta(minutes=docked_minutes_ago)
        sailing.inbound_vessel_expected_dwell_minutes = expected_dwell
        return sailing

    def test_inbound_long_dock_flagged_in_event(self):
        """Docked 32m vs typical turn ~16m (sea-bi median) -> flag in Docked event."""
        sailing = self._inbound_sailing(32, 16)
        row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
            "sailings"
        ][0]
        docked_event = next(e for e in row["events"] if e["label"].startswith("Docked"))
        assert "32m" in docked_event["time"] or "31m" in docked_event["time"]
        assert "longer than a typical turn" in docked_event["time"]
        assert "~16m" in docked_event["time"]

    def test_inbound_typical_dock_not_flagged(self):
        sailing = self._inbound_sailing(12, 21)
        row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
            "sailings"
        ][0]
        docked_event = next(e for e in row["events"] if e["label"].startswith("Docked"))
        assert "longer than a typical turn" not in docked_event["time"]

    def test_own_sailing_overdue_by_dwell(self):
        """Docked 35m vs typical 16m flags overdue even though delay tracks elapsed."""
        from backend.display_processing import _format_vessel_status

        now = datetime.now(PT)
        sailing = _make_sailing(-15, delay=15)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = now - timedelta(minutes=35)
        sailing.vessel_expected_dwell_minutes = 16

        result = _format_vessel_status(sailing)
        assert result["overdue"] is True
        assert result["minutes_overdue"] in (18, 19, 20)
        assert result["expected_dwell_minutes"] == 16

    def test_own_sailing_legacy_overdue_without_expected_dwell(self):
        from backend.display_processing import _format_vessel_status

        now = datetime.now(PT)
        sailing = _make_sailing(-30, delay=5)
        sailing.vessel_at_dock = True
        sailing.vessel_eta = now - timedelta(minutes=40)
        sailing.vessel_expected_dwell_minutes = None

        result = _format_vessel_status(sailing)
        assert result["overdue"] is True
        assert result["minutes_overdue"] >= 10

    def test_confidence_range_line_shown_when_present(self):
        """Optional band: inbound low/high renders a typical-range suffix on the
        Docked event; headline expected departure stays a single time."""
        now = datetime.now(PT)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now - timedelta(minutes=15)
        sailing.inbound_vessel_docked_at = now - timedelta(minutes=10)
        sailing.inbound_vessel_expected_dwell_minutes = 16
        sailing.inbound_departure_confidence_low = now + timedelta(minutes=2)
        sailing.inbound_departure_confidence_high = now + timedelta(minutes=18)

        row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
            "sailings"
        ][0]
        docked_event = next(e for e in row["events"] if e["label"].startswith("Docked"))
        assert "typical range" in docked_event["time"]
        assert "earliest" in docked_event["time"] and "latest" in docked_event["time"]

    def test_no_confidence_range_line_when_absent(self):
        now = datetime.now(PT)
        sailing = _make_sailing(60)
        sailing.inbound_vessel_name = "Wenatchee"
        sailing.inbound_vessel_at_dock = True
        sailing.inbound_vessel_from_terminal = "Bainbridge Island"
        sailing.inbound_vessel_scheduled_departure = now - timedelta(minutes=15)
        sailing.inbound_vessel_docked_at = now - timedelta(minutes=10)
        sailing.inbound_vessel_expected_dwell_minutes = 16
        # confidence bounds left as None (default)

        row = process_routes_for_display([_make_route([sailing])])[0]["schedules"][0][
            "sailings"
        ][0]
        assert all("typical range" not in e["time"] for e in row["events"])
