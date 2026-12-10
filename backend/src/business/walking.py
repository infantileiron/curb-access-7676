from math import ceil, hypot

WALK_METERS_PER_MINUTE = 65
INSPECTION_MINUTES = 6


def _distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def position(row):
    return row["x_m"], row["y_m"]


def route(rows):
    """Nearest-next visit order; use the district coordinate origin as depot."""
    remaining = list(rows)
    cursor = (0, 0)
    elapsed = min(r["access_from_minute"] for r in rows)
    departed = elapsed
    meters_walked = 0.0
    stops = []
    while remaining:
        next_stop = min(remaining, key=lambda r: (_distance(cursor, position(r)), r["case_id"]))
        remaining.remove(next_stop)
        distance = _distance(cursor, position(next_stop))
        arrival = max(elapsed + ceil(distance / WALK_METERS_PER_MINUTE), next_stop["access_from_minute"])
        elapsed = arrival + INSPECTION_MINUTES
        if elapsed > next_stop["access_until_minute"]:
            return None
        stops.append((next_stop, arrival))
        meters_walked += distance
        cursor = position(next_stop)
    back = _distance(cursor, (0, 0))
    separate = 2 * sum(_distance(position(row), (0, 0)) for row in rows)
    return {
        "stops": stops, "departed": int(departed), "returned": int(elapsed + ceil(back / WALK_METERS_PER_MINUTE)),
        "meters": round(meters_walked + back, 1),
        "saved_meters": round(max(0, separate - meters_walked - back), 1),
    }
