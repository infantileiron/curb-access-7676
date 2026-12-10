import sys
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business.handoff import plan_handoff
from src.business.model import calculate
from src.business.walking import route


def market_rows(positions=None):
    if positions is None:
        # Eight stops distributed over the 0-65 m straight lane; the ordered
        # outward path is 65 m and the return is another 65 m.
        positions = [3, 10, 18, 26, 34, 42, 50, 65]
    return [
        {
            "case_id": f"MKT-{index:02d}",
            "cohort": "candidate",
            "district": "lane-market",
            "x_m": x,
            "y_m": 0,
            "access_from_minute": 480,
            "access_until_minute": 600,
            "asset_kind": "curb",
        }
        for index, x in enumerate(positions, 1)
    ]


def school_rows():
    return [
        {
            "case_id": f"SCH-{index:02d}",
            "cohort": "candidate",
            "district": "gate-school",
            "x_m": 65,
            "y_m": 0,
            "access_from_minute": 480,
            "access_until_minute": 520,
            "asset_kind": "curb",
        }
        for index in range(1, 5)
    ]


def test_all_eight_at_lane_end_returns_at_0850():
    rows = market_rows([65] * 8)
    plan = route(rows)
    assert plan["meters"] == 130.0
    assert plan["travel_minutes"] == 2.0
    assert plan["inspection_minutes"] == 48
    assert plan["returned"] == 530  # 08:50


def test_distributed_eight_stops_have_same_actual_return():
    plan = route(market_rows())
    assert plan["meters"] == 130.0
    assert plan["travel_minutes"] == 2.0
    assert plan["returned"] == 530  # not the per-segment rounding result 537 (08:57)
    assert [arrival for _, arrival in plan["stops"]] == [
        481, 487, 493, 499, 505, 511, 517, 523
    ]


def test_school_route_finishes_before_lock_and_cannot_shift_to_0850():
    original = route(school_rows())
    assert original["returned"] == 506  # 08:26
    assert route(school_rows(), departure_minute=530) is None


def test_handoff_assigns_0800_to_school_and_0850_to_market():
    market = {
        "id": "market-run",
        "run_id": "market-run",
        "label": "市场组",
        "requested_minute": 480,
        "return_minute": 530,
        "duration_minutes": 50,
        "deadline_minute": 600,
        "makeup_by_appointment": True,
        "feasible_slots": {480: True, 530: True},
    }
    school = {
        "id": "school-run",
        "run_id": "school-run",
        "label": "校门组",
        "requested_minute": 480,
        "return_minute": 506,
        "duration_minutes": 26,
        "deadline_minute": 520,
        "hard_deadline": True,
        "feasible_slots": {480: True, 530: False},
    }
    plan = plan_handoff([market, school])
    assert plan["owner_at_0800_run_id"] == "school-run"
    assert plan["owner_at_0850_run_id"] == "market-run"
    assert plan["eight_oclock"]["expected_return_minute"] == 506
    assert plan["eight_fifty"]["delay_minutes"] == 50
    assert plan["eight_fifty"]["expected_return_minute"] == 580  # 09:40
    assert plan["conflicts"] == []

    # Concurrent submission order must not change the safety-based assignment.
    reversed_plan = plan_handoff([school, market])
    assert reversed_plan["owner_at_0800_run_id"] == "school-run"
    assert reversed_plan["owner_at_0850_run_id"] == "market-run"


def test_exact_0850_return_is_inclusive_for_0850_pickup():
    first = {
        "id": "early",
        "label": "早班单",
        "requested_minute": 480,
        "duration_minutes": 50,
        "feasible_slots": {480: True, 530: True},
    }
    second = {
        "id": "next",
        "label": "八点五十班",
        "requested_minute": 480,
        "duration_minutes": 10,
        "feasible_slots": {480: True, 530: True},
    }
    plan = plan_handoff([first, second])
    first_assignment = next(item for item in plan["assignments"] if item["run_id"] == "early")
    assert first_assignment["slot_minute"] == 480
    assert first_assignment["expected_return_minute"] == 530
    assert first_assignment["next_handoff_ready"] is True
    assert plan["conflicts"] == []


def test_1500_row_sheet_computes_return_under_eight_seconds():
    rows = []
    rng = __import__("random").Random(5212)
    for index in range(1492):
        rows.append({
            "case_id": f"HIST-{index:04d}", "cohort": "history", "district": "lane",
            "x_m": round(rng.uniform(0, 65), 2), "y_m": round(rng.uniform(-4, 4), 2),
            "access_from_minute": 480, "access_until_minute": 600,
            "asset_kind": "curb",
        })
    rows.extend(market_rows())
    started = time.perf_counter()
    result = calculate(rows, {"radius_m": 85})
    elapsed = time.perf_counter() - started
    market_packet = next(p for p in result["metrics"]["planned_routes"]
                        if "MKT-01" in p["visit_order"])
    assert market_packet["return_minute"] == 530
    assert elapsed < 8
