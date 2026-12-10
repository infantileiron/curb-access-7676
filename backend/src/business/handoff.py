"""Deterministic scheduling for the team's single slope meter.

The narrative models two signed patrol sheets competing for one instrument at
the 08:00 pickup.  The planner is deliberately pure: persistence and HTTP do
not decide who wins.  It enumerates the two whole-minute pickup slots and
chooses the only schedule that respects site deadlines and instrument return
boundaries.
"""

from itertools import permutations
from typing import Any, Collection

EQUIPMENT_ID = "YJ-SLOPE-METER-01"
EQUIPMENT_NAME = "全队唯一坡度仪"
MORNING_PICKUP_MINUTES = (480, 530)
HANDOFF_BOUNDARY_MINUTE = 530
MINUTE_EPSILON = 1e-9


def minute_label(minute: int | float | None) -> str | None:
    if minute is None:
        return None
    value = int(round(float(minute)))
    return f"{value // 60:02d}:{value % 60:02d}"


def _first(mapping: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def normalize_order(order: dict[str, Any], index: int = 0) -> dict[str, Any]:
    order_id = str(_first(order, ("id", "order_id", "run_id"), f"order-{index + 1}"))
    requested = int(_first(order, ("requested_minute", "requested_at_minute", "depart_minute"), 480))
    return_minute = _first(order, ("return_minute", "expected_return_minute"))
    duration = _first(order, ("duration_minutes", "trip_minutes"))
    if duration is None and return_minute is not None:
        duration = int(return_minute) - requested
    duration = int(duration or 0)
    deadline = _first(order, ("deadline_minute", "hard_deadline_minute",
                              "latest_access_until_minute", "access_until_minute"))
    feasible_slots = order.get("feasible_slots")
    if feasible_slots is not None:
        feasible_slots = {int(slot): bool(ok) for slot, ok in feasible_slots.items()}
    return {
        **order,
        "id": order_id,
        "run_id": str(order.get("run_id") or order_id),
        "label": str(_first(order, ("label", "group_name", "borrower", "dataset_name", "name"),
                           order_id[:8])),
        "requested_minute": requested,
        "return_minute": int(return_minute) if return_minute is not None else None,
        "duration_minutes": duration,
        "deadline_minute": int(deadline) if deadline is not None else None,
        "priority": int(_first(order, ("priority", "urgency"), 0) or 0),
        "hard_deadline": bool(order.get("hard_deadline", order.get("strict_deadline", False))),
        "flexible": bool(order.get("flexible", False)),
        "makeup_by_appointment": bool(order.get("makeup_by_appointment", False)),
        "feasible_slots": feasible_slots,
        "return_at_slots": {
            int(slot): int(value) for slot, value in (order.get("return_at_slots") or {}).items()
        },
        "consequence": order.get("consequence"),
    }


def slot_is_feasible(order: dict[str, Any], slot: int) -> bool:
    feasible_slots = order["feasible_slots"]
    if feasible_slots is not None:
        return bool(feasible_slots.get(slot, False))
    deadline = order["deadline_minute"]
    if deadline is None:
        return True
    # The service layer normally supplies exact route re-evaluation.  This
    # conservative fallback shifts the whole trip and checks its return label.
    shifted_return = expected_return(order, slot)
    return shifted_return <= deadline + MINUTE_EPSILON


def expected_return(order: dict[str, Any], slot: int) -> int:
    overrides = order["return_at_slots"]
    if slot in overrides:
        return int(overrides[slot])
    return int(slot + order["duration_minutes"])


def _urgency_weight(order: dict[str, Any]) -> int:
    weight = order["priority"] * 100
    if order["hard_deadline"]:
        weight += 10_000
    deadline = order["deadline_minute"]
    requested = order["requested_minute"]
    if deadline is not None:
        # Small remaining slack means the order cannot absorb a later pickup.
        weight += max(0, 1_000 - (deadline - requested))
    label = order["label"].lower()
    if any(token in order["label"] for token in ("校门", "学校", "gate", "school")):
        weight += 5_000
    if any(token in label for token in ("市场", "market")):
        # The market sheet explicitly has a make-up path by appointment.
        weight += 100
    return weight


def _impact_text(order: dict[str, Any], slot: int, returned: int) -> str:
    delay = max(0, slot - order["requested_minute"])
    if order.get("consequence"):
        base = str(order["consequence"])
    elif delay == 0:
        base = f"按 {minute_label(slot)} 约定领仪并完成本单路线"
    else:
        parts = [f"较约定的 {minute_label(order['requested_minute'])} 领仪时间推迟 {delay} 分钟"]
        if order["makeup_by_appointment"] or any(
            token in order["label"] for token in ("市场", "market")
        ):
            parts.append("错过八点后需逐摊约人补查")
        if order["deadline_minute"] is not None:
            parts.append(f"访问截止 {minute_label(order['deadline_minute'])}")
        base = "，".join(parts)
    return f"{base}；预计 {minute_label(returned)} 还仪"


def _assignment_view(order: dict[str, Any], slot: int, next_slot: int | None = None,
                     previous_return: int | None = None) -> dict[str, Any]:
    returned = expected_return(order, slot)
    delay = max(0, slot - order["requested_minute"])
    feasible = slot_is_feasible(order, slot)
    handoff_ready = None
    if next_slot is not None:
        handoff_ready = returned <= next_slot + MINUTE_EPSILON
    elif previous_return is not None:
        handoff_ready = previous_return <= slot + MINUTE_EPSILON
    return {
        "order_id": order["id"],
        "run_id": order["run_id"],
        "borrower": order["label"],
        "equipment_id": EQUIPMENT_ID,
        "slot_minute": slot,
        "slot_label": minute_label(slot),
        "requested_minute": order["requested_minute"],
        "requested_label": minute_label(order["requested_minute"]),
        "depart_minute": slot,
        "depart_label": minute_label(slot),
        "original_depart_minute": order["requested_minute"],
        "delay_minutes": delay,
        "duration_minutes": order["duration_minutes"],
        "expected_return_minute": returned,
        "expected_return_label": minute_label(returned),
        "deadline_minute": order["deadline_minute"],
        "deadline_label": minute_label(order["deadline_minute"]),
        "feasible_at_slot": feasible,
        "handoff_boundary_inclusive": True,
        "next_handoff_ready": handoff_ready,
        "impact": _impact_text(order, slot, returned),
    }


def _evaluate(orders: list[dict[str, Any]], slot_indices: tuple[int, ...],
              slots: tuple[int, ...]) -> tuple[tuple[Any, ...], dict[int, str], list[dict[str, Any]]]:
    assigned_slots = tuple(slots[index] for index in slot_indices)
    mapping = {order["id"]: slot for order, slot in zip(orders, assigned_slots)}
    infeasible = 0
    overlap_count = 0
    total_delay = 0
    urgency_penalty = 0
    resource_notes: list[dict[str, Any]] = []
    by_slot: dict[int, str] = {}
    for order, slot in zip(orders, assigned_slots):
        if not slot_is_feasible(order, slot):
            infeasible += 1
        delay = max(0, slot - order["requested_minute"])
        total_delay += delay
        urgency_penalty += delay * _urgency_weight(order)
        by_slot[slot] = order["id"]
    ordered_slots = sorted(by_slot)
    for earlier, later in zip(ordered_slots, ordered_slots[1:]):
        earlier_order = next(order for order in orders if order["id"] == by_slot[earlier])
        earlier_return = expected_return(earlier_order, earlier)
        ready = earlier_return <= later + MINUTE_EPSILON
        resource_notes.append({
            "from_slot_minute": earlier,
            "to_slot_minute": later,
            "previous_return_minute": earlier_return,
            "ready": ready,
        })
        if not ready:
            overlap_count += 1
    # Deterministic tie breaker: prefer stable slot-index ordering.
    score = (infeasible, overlap_count, total_delay, urgency_penalty, slot_indices)
    return score, mapping, resource_notes


def plan_handoff(orders: list[dict[str, Any]],
                 slots: tuple[int, ...] = MORNING_PICKUP_MINUTES,
                 fixed_assignments: dict[str, int] | None = None,
                 occupied_slots: Collection[int] | None = None) -> dict[str, Any]:
    """Return the best unique-instrument handoff schedule.

    `fixed_assignments` represents loans already committed by a receipt/retry.
    Those borrowers are never moved; remaining orders compete for free slots.
    `occupied_slots` blocks pickup times used by loans outside the selected set.
    """
    normalized = [normalize_order(order, index) for index, order in enumerate(orders)]
    fixed_assignments = fixed_assignments or {}
    fixed = {str(order_id): int(slot) for order_id, slot in fixed_assignments.items()}

    if not normalized:
        return {
            "equipment_id": EQUIPMENT_ID,
            "equipment_name": EQUIPMENT_NAME,
            "slots": [{"minute": minute, "label": minute_label(minute)} for minute in slots],
            "assignments": [],
            "eight_oclock_owner": None,
            "eight_fifty_owner": None,
            "summary": "暂无已签发且计算成功的联巡单。",
            "conflicts": [],
        }

    flexible_orders = [order for order in normalized if order["id"] not in fixed]
    fixed_orders = [order for order in normalized if order["id"] in fixed]
    used_slots = {fixed[order["id"]] for order in fixed_orders}
    used_slots.update(int(slot) for slot in (occupied_slots or ()))
    available_slots = tuple(slot for slot in slots if slot not in used_slots)

    best = None
    if len(flexible_orders) <= len(available_slots):
        for assignment in permutations(range(len(available_slots)), len(flexible_orders)):
            score, mapping, notes = _evaluate(flexible_orders, assignment, available_slots)
            # Fixed orders also participate in feasibility/resource checks.
            fixed_score = (
                sum(not slot_is_feasible(order, fixed[order["id"]]) for order in fixed_orders),
                0, 0, 0, (),
            )
            all_notes = list(notes)
            timeline = sorted(
                [(fixed[order["id"]], order) for order in fixed_orders]
                + [(mapping[order["id"]], order) for order in flexible_orders],
                key=lambda item: item[0],
            )
            for (earlier_slot, earlier_order), (later_slot, _later_order) in zip(timeline, timeline[1:]):
                earlier_return = expected_return(earlier_order, earlier_slot)
                if earlier_return > later_slot + MINUTE_EPSILON:
                    fixed_score = (fixed_score[0], fixed_score[1] + 1, fixed_score[2],
                                   fixed_score[3], fixed_score[4])
                    all_notes.append({
                        "from_slot_minute": earlier_slot,
                        "to_slot_minute": later_slot,
                        "previous_return_minute": earlier_return,
                        "ready": False,
                    })
            candidate_score = (score[0] + fixed_score[0], score[1] + fixed_score[1],
                               score[2] + fixed_score[2], score[3] + fixed_score[3],
                               score[4])
            if best is None or candidate_score < best[0]:
                best = (candidate_score, mapping, all_notes)

    if best is None:
        # More pending orders than discrete slots: report deterministic first
        # assignments and an explicit conflict rather than silently dropping one.
        mapping = {order["id"]: slots[index % len(slots)]
                   for index, order in enumerate(normalized)}
        notes: list[dict[str, Any]] = []
        score = (len(normalized), 1, 0, 0, tuple())
    else:
        _score, mapping, notes = best

    full_mapping = dict(fixed)
    full_mapping.update(mapping)
    assignments = []
    timeline = sorted(normalized, key=lambda order: (full_mapping[order["id"]], order["id"]))
    for index, order in enumerate(timeline):
        slot = full_mapping[order["id"]]
        next_slot = full_mapping[timeline[index + 1]["id"]] if index + 1 < len(timeline) else None
        previous_return = None
        if index > 0:
            previous_order = timeline[index - 1]
            previous_slot = full_mapping[previous_order["id"]]
            previous_return = expected_return(previous_order, previous_slot)
        assignments.append(_assignment_view(order, slot, next_slot, previous_return))

    by_slot = {item["slot_minute"]: item for item in assignments}
    eight = by_slot.get(480)
    eight_fifty = by_slot.get(530)
    conflicts = [
        note for note in notes
        if note.get("ready") is False
    ] + [
        {"order_id": item["order_id"], "slot_minute": item["slot_minute"],
         "reason": "该时段的访问窗口或校门锁门时间不允许顺延"}
        for item in assignments if not item["feasible_at_slot"]
    ]

    summary_parts: list[str] = []
    if eight is not None:
        summary_parts.append(
            f"{minute_label(480)} {EQUIPMENT_NAME}交给{eight['borrower']}（{eight['run_id']}）。"
        )
        if eight["expected_return_minute"] <= HANDOFF_BOUNDARY_MINUTE:
            summary_parts.append(
                f"{eight['borrower']}预计 {eight['expected_return_label']} 回站，"
                f"在 {minute_label(530)} 前或正好该分钟归还，"
                + (f"{minute_label(530)} 可交给{eight_fifty['borrower']}。"
                   if eight_fifty is not None else f"{minute_label(530)} 班次可领用。")
            )
        else:
            summary_parts.append(
                f"但其预计 {eight['expected_return_label']} 才还仪，晚于 {minute_label(530)}，"
                "不能按整分边界交给八点五十班次。"
            )
    if eight_fifty is not None and eight_fifty["delay_minutes"] > 0:
        summary_parts.append(
            f"{eight_fifty['borrower']}顺延至 {eight_fifty['slot_label']} 领用，"
            f"耽误 {eight_fifty['delay_minutes']} 分钟。{eight_fifty['impact']}"
        )
    if conflicts:
        summary_parts.append("存在无法满足的交接约束，需器材员人工调整。")

    return {
        "equipment_id": EQUIPMENT_ID,
        "equipment_name": EQUIPMENT_NAME,
        "pickup_slots": [{"minute": minute, "label": minute_label(minute)} for minute in slots],
        "assignments": assignments,
        "eight_oclock": eight,
        "eight_fifty": eight_fifty,
        "owner_at_0800": eight["borrower"] if eight else None,
        "owner_at_0850": eight_fifty["borrower"] if eight_fifty else None,
        "owner_at_0800_run_id": eight["run_id"] if eight else None,
        "owner_at_0850_run_id": eight_fifty["run_id"] if eight_fifty else None,
        "boundary_minute": HANDOFF_BOUNDARY_MINUTE,
        "inclusive_boundary": True,
        "conflicts": conflicts,
        "summary": "".join(summary_parts),
    }
