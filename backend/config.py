# Approximate one-way crossing times in minutes.
# Used to estimate inbound-vessel arrival when WSDOT has not yet issued an ETA
# (e.g. vessel still at dock on the far side).
CROSSING_TIME_MINUTES = {
    "sea-bi": 35,
    "ed-king": 25,
}

ROUTES = [
    {
        "name": "Seattle - Bainbridge",  # The display name for the route in the app
        "terminals": [3, 7],  # the terminal ids from WSDOT
        "route_id": 5,  # the route id
        "route_name": "sea-bi",  # the OpRouteAbbrev name
    },
    {
        "name": "Kingston - Edmonds",
        "terminals": [12, 8],
        "route_id": 6,
        "route_name": "ed-king",
    },
]

TRACKED_DIRECTIONS = {(3, 7), (7, 3), (8, 12), (12, 8)}
