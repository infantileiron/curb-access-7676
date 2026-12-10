from math import ceil, hypot

WALK_METERS_PER_MINUTE = 65
INSPECTION_MINUTES = 6
# Scheduled minute labels are whole minutes.  A tiny tolerance keeps exact
# integer-minute arithmetic from being rounded up by floating-point noise.
_MINUTE_EPSILON = 1e-9


def _distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def _whole_minute(value):
    """Return the next whole-minute handoff label for a continuous minute."""
    return int(ceil(float(value) - _MINUTE_EPSILON))


def position(row):
    return row["x_m"], row["y_m"]


def route(rows, departure_minute=None):
    """Nearest-next visit order; use the district coordinate origin as depot.

    Travel time is derived from the complete ordered path at the stated walking
    speed.  Rounding every short segment independently would add up to one
    phantom minute per segment (for example, eight legs of 8.125 m would be
    counted as eight walking minutes although the whole 65 m corridor takes one
    minute).  Arrival labels remain whole minutes for the paper handoff.
    """
    remaining = list(rows)
    cursor = (0, 0)
    if departure_minute is None:
        clock = float(min(r["access_from_minute"] for r in rows))
        departed = int(clock)
    else:
        departed = int(departure_minute)
        clock = float(departed)
    meters_walked = 0.0
    stops = []
    while remaining:
        next_stop = min(remaining, key=lambda r: (_distance(cursor, position(r)), r["case_id"]))
        remaining.remove(next_stop)
        distance = _distance(cursor, position(next_stop))
        arrival_clock = max(clock + distance / WALK_METERS_PER_MINUTE,
                            float(next_stop["access_from_minute"]))
        finish_clock = arrival_clock + INSPECTION_MINUTES
        if finish_clock > float(next_stop["access_until_minute"]) + _MINUTE_EPSILON:
            return None
        stops.append((next_stop, _whole_minute(arrival_clock)))
        clock = finish_clock
        meters_walked += distance
        cursor = position(next_stop)
    back = _distance(cursor, (0, 0))
    route_meters = meters_walked + back
    return_clock = clock + back / WALK_METERS_PER_MINUTE
    separate = 2 * sum(_distance(position(row), (0, 0)) for row in rows)
    return {
        "stops": stops,
        "departed": departed,
        "returned": _whole_minute(return_clock),
        "meters": round(route_meters, 1),
        "travel_minutes": round(route_meters / WALK_METERS_PER_MINUTE, 3),
        "inspection_minutes": INSPECTION_MINUTES * len(rows),
        "saved_meters": round(max(0, separate - route_meters), 1),
    }
