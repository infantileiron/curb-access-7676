from random import Random


def rows():
    rng = Random(5212)
    out = []
    sections = [
        ("north", 115, 115, 495, "curb"),
        ("north", 460, 365, 495, "tactile"),
        ("west", 195, 290, 555, "button"),
    ]
    for block, (district, x, y, start, asset) in enumerate(sections, 1):
        for i in range(10):
            out.append(_row(
                f"YH-{block}-{i:02d}", "history", district,
                x + rng.randint(-30, 32), y + rng.randint(-26, 27),
                start + rng.randint(-12, 15), start + 95 + rng.randint(-8, 17), asset,
            ))
    for i, (district, x, y, start, end, asset) in enumerate([
        ("north", 116, 110, 505, 565, "curb"),
        ("north", 132, 117, 510, 570, "button"),
        ("north", 448, 363, 505, 590, "tactile"),
        ("north", 466, 372, 515, 585, "curb"),
        ("north", 120, 122, 1060, 1130, "curb"),
        ("west", 189, 285, 560, 625, "button"),
        ("west", 685, 810, 565, 625, "tactile"),
        ("west", 201, 299, 562, 640, "curb"),
    ], 1):
        out.append(_row(f"YM-{i:02d}", "candidate", district, x, y, start, end, asset))
    return out


def _row(case_id, cohort, district, x, y, start, end, asset):
    return {
        "case_id": case_id, "cohort": cohort, "district": district, "x_m": x, "y_m": y,
        "access_from_minute": start, "access_until_minute": end, "asset_kind": asset,
    }
