import json
from uuid import uuid4

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Table,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert

from src.audit import record
from src.business.handoff import (
    EQUIPMENT_ID,
    MORNING_PICKUP_MINUTES,
    plan_handoff,
)
from src.business.walking import route
from src.datasets import datasets, read_dataset
from src.reviews import reviews
from src.runs import runs
from src.storage import metadata

# Distinct from the schema-creation advisory lock in storage.initialize().
HANDOFF_LOCK_ID = 1373212002

handoff_receipts = Table(
    "handoff_receipts",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("idempotency_key", String(120), unique=True, nullable=False),
    Column("actor", String(150), nullable=False),
    Column("request_json", JSON, nullable=False),
    Column("response_json", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

equipment_loans = Table(
    "equipment_loans",
    metadata,
    Column("loan_id", String(32), primary_key=True),
    Column("equipment_id", String(64), nullable=False, server_default=EQUIPMENT_ID),
    Column("receipt_id", String(32), ForeignKey(handoff_receipts.c.id), nullable=True),
    Column("run_id", String(32), ForeignKey(runs.c.id), nullable=False),
    Column("slot_minute", Integer, nullable=False),
    Column("requested_minute", Integer, nullable=False),
    Column("borrower", String(150), nullable=False),
    Column("reviewer", String(150), nullable=False),
    Column("status", String(20), nullable=False, server_default="allocated"),
    Column("expected_return_minute", Integer, nullable=False),
    Column("actual_return_minute", Integer),
    Column("assignment_json", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(),
           onupdate=func.now(), nullable=False),
    UniqueConstraint("equipment_id", "slot_minute", name="uq_equipment_loan_slot"),
    UniqueConstraint("run_id", name="uq_equipment_loan_run"),
)


def _approved_run_rows(conn, run_ids=None):
    statement = (
        select(
            runs.c.id,
            runs.c.dataset_id,
            runs.c.author,
            runs.c.result,
            runs.c.created_at,
            datasets.c.name.label("dataset_name"),
            reviews.c.reviewer.label("reviewer"),
            reviews.c.decision.label("decision"),
            reviews.c.created_at.label("reviewed_at"),
        )
        .select_from(runs)
        .join(reviews, reviews.c.run_id == runs.c.id)
        .join(datasets, datasets.c.id == runs.c.dataset_id)
        .where(runs.c.status == "succeeded", reviews.c.decision == "approved")
        .order_by(reviews.c.created_at.asc(), runs.c.created_at.asc(), runs.c.id.asc())
    )
    if run_ids:
        statement = statement.where(runs.c.id.in_(list(run_ids)))
    return [dict(row) for row in conn.execute(statement).mappings().all()]


def _group_label(row):
    name = (row.get("dataset_name") or "").strip()
    if name:
        # Upload names commonly include the CSV suffix; the handoff list uses the
        # human sheet/group name supplied with the import.
        return name[:-4] if name.lower().endswith(".csv") else name
    return f"联巡单 {row['id'][:8]}"


def _contains_any(text, tokens):
    lowered = text.lower()
    return any(token.lower() in lowered for token in tokens)


MARKET_TOKENS = ("市场", "market")
SCHOOL_TOKENS = ("校门", "学校", "校园", "school", "gate")


def _is_market_label(label):
    return _contains_any(label, MARKET_TOKENS)


def _is_school_label(label):
    return _contains_any(label, SCHOOL_TOKENS)


def _detect_group_kind(label, dataset_rows):
    searchable = [label]
    for row in dataset_rows:
        searchable.extend((
            str(row.get("district", "")),
            str(row.get("case_id", "")),
            str(row.get("asset_kind", "")),
        ))
    text = " ".join(searchable)
    # The school gate has an immutable lock deadline and cannot be postponed, so
    # classify a sheet containing both vocabularies by the stricter constraint.
    if _contains_any(text, SCHOOL_TOKENS):
        return "school"
    if _contains_any(text, MARKET_TOKENS):
        return "market"
    return None


def build_handoff_orders(conn, run_ids=None):
    """Build planner orders and exact slot feasibility from stored route rows."""
    orders = []
    sources = []
    for row in _approved_run_rows(conn, run_ids):
        result = row.get("result") or {}
        metrics = result.get("metrics") or {}
        packets = metrics.get("planned_routes") or []
        dataset_rows = read_dataset(conn, row["dataset_id"]) or []
        rows_by_id = {item["case_id"]: item for item in dataset_rows}
        candidate_rows = [item for item in dataset_rows if item.get("cohort") == "candidate"]
        label = _group_label(row)
        requested = min((int(packet.get("depart_minute", 480)) for packet in packets), default=480)
        return_minute = max((int(packet.get("return_minute", requested)) for packet in packets),
                            default=requested)
        duration = max(
            (int(packet.get("return_minute", requested)) - int(packet.get("depart_minute", requested))
             for packet in packets),
            default=0,
        )
        deadline = min((int(item["access_until_minute"]) for item in candidate_rows), default=None)

        feasible_slots = {}
        return_at_slots = {}
        slot_warnings = {}
        for slot in MORNING_PICKUP_MINUTES:
            shifted_returns = []
            route_ok = bool(packets)
            for packet in packets:
                visit_ids = packet.get("visit_order") or []
                packet_rows = [rows_by_id[case_id] for case_id in visit_ids if case_id in rows_by_id]
                if len(packet_rows) != len(visit_ids):
                    route_ok = False
                    continue
                planned = route(packet_rows, slot)
                if planned is None:
                    route_ok = False
                else:
                    shifted_returns.append(int(planned["returned"]))
            feasible_slots[slot] = route_ok
            return_at_slots[slot] = max(shifted_returns) if shifted_returns else slot + duration

        market_like = _is_market_label(label)
        school_like = _is_school_label(label)
        group_kind = _detect_group_kind(label, dataset_rows)
        if group_kind == "school":
            school_like = True
            if not _is_school_label(label):
                label = "校门组"
        elif group_kind == "market":
            market_like = True
            if not _is_market_label(label):
                label = "市场组"
        makeup = market_like
        hard_deadline = school_like
        consequences = []
        if school_like and deadline is not None:
            consequences.append(f"{minute_text(deadline)} 校门锁门，当天不能再进入")
        if market_like:
            consequences.append("错过八点后可补查，但要逐摊约人")

        # The market sheet has an explicit make-up path.  If its fixed access
        # windows do not cover a later instrument slot, the operational schedule
        # is still feasible after re-appointment; record that adjustment rather
        # than treating the group as permanently blocked.
        if makeup and not feasible_slots[530]:
            feasible_slots[530] = True
            slot_warnings[530] = "原访问窗不覆盖 08:50 后路线，需逐摊约人并确认新时段"

        order = {
            "id": row["id"],
            "run_id": row["id"],
            "label": label,
            "requested_minute": requested,
            "depart_minute": requested,
            "return_minute": return_minute,
            "duration_minutes": duration,
            "deadline_minute": deadline,
            "hard_deadline": hard_deadline,
            "flexible": makeup,
            "makeup_by_appointment": makeup,
            "feasible_slots": feasible_slots,
            "return_at_slots": return_at_slots,
            "slot_warnings": slot_warnings,
            "consequence": "；".join(consequences) or None,
            "reviewer": row.get("reviewer"),
            "dataset_id": row["dataset_id"],
        }
        orders.append(order)
        sources.append(row)
    return orders, sources


def minute_text(minute):
    value = int(minute)
    return f"{value // 60:02d}:{value % 60:02d}"


def list_loans(conn):
    rows = conn.execute(select(equipment_loans).order_by(
        equipment_loans.c.slot_minute, equipment_loans.c.created_at)).mappings().all()
    return [dict(row) for row in rows]


def current_handoff(conn, run_ids=None):
    orders, _sources = build_handoff_orders(conn, run_ids)
    order_ids = {order["run_id"] for order in orders}
    loans = list_loans(conn)
    fixed = {loan["run_id"]: int(loan["slot_minute"]) for loan in loans}
    occupied = {
        int(loan["slot_minute"]) for loan in loans
        if loan["run_id"] not in order_ids
    }
    plan = plan_handoff(orders, fixed_assignments=fixed, occupied_slots=occupied)
    plan["loans"] = loans
    plan["run_ids"] = sorted(order_ids)
    return plan


def _receipt_response(row):
    response = json.loads(row["response_json"]) if isinstance(row["response_json"], str) else dict(row["response_json"])
    return response


def issue_handoff(conn, actor, run_ids=None, idempotency_key=None):
    """Atomically compute and persist the handoff for approved sheets.

    The advisory lock plus the unique slot/run constraints makes concurrent
    issuance safe.  A repeated idempotency key returns the original receipt and
    therefore never changes the borrower.
    """
    conn.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": HANDOFF_LOCK_ID})

    if idempotency_key:
        existing_receipt = conn.execute(
            select(handoff_receipts).where(handoff_receipts.c.idempotency_key == idempotency_key)
        ).mappings().one_or_none()
        if existing_receipt is not None:
            response = _receipt_response(existing_receipt)
            response["idempotent_replay"] = True
            return response

    ids = list(run_ids) if run_ids else None
    if ids:
        approved = _approved_run_rows(conn, ids)
        found = {row["id"] for row in approved}
        missing = [run_id for run_id in ids if run_id not in found]
        if missing:
            raise KeyError(f"以下联巡单尚未成功签发或不存在: {', '.join(missing)}")

    orders, _sources = build_handoff_orders(conn, ids)
    order_ids = {order["run_id"] for order in orders}
    loans = list_loans(conn)
    fixed = {loan["run_id"]: int(loan["slot_minute"]) for loan in loans}
    occupied = {
        int(loan["slot_minute"]) for loan in loans
        if loan["run_id"] not in order_ids
    }
    plan = plan_handoff(orders, fixed_assignments=fixed, occupied_slots=occupied)

    receipt_id = uuid4().hex
    inserted_loans = []
    for assignment in plan["assignments"]:
        run_id = assignment["run_id"]
        already = next((loan for loan in loans if loan["run_id"] == run_id), None)
        if already is not None:
            assignment["loan_id"] = already["loan_id"]
            assignment["persisted"] = True
            continue
        loan_id = uuid4().hex
        assignment["loan_id"] = loan_id
        assignment["persisted"] = False
        conn.execute(
            insert(equipment_loans)
            .values(
                loan_id=loan_id,
                equipment_id=assignment["equipment_id"],
                receipt_id=receipt_id if idempotency_key else None,
                run_id=run_id,
                slot_minute=assignment["slot_minute"],
                requested_minute=assignment["requested_minute"],
                borrower=assignment["borrower"],
                reviewer=actor,
                status="allocated",
                expected_return_minute=assignment["expected_return_minute"],
                assignment_json=assignment,
            )
            .on_conflict_do_nothing()
        )
        inserted_loans.append(loan_id)

    response = {
        **plan,
        "receipt_id": receipt_id,
        "idempotency_key": idempotency_key,
        "idempotent_replay": False,
        "inserted_loan_ids": inserted_loans,
    }
    if idempotency_key:
        conn.execute(
            insert(handoff_receipts)
            .values(
                id=receipt_id,
                idempotency_key=idempotency_key,
                actor=actor,
                request_json={"run_ids": ids or [], "idempotency_key": idempotency_key},
                response_json=response,
            )
            .on_conflict_do_nothing(index_elements=[handoff_receipts.c.idempotency_key])
        )
        # A concurrent replay can win the unique receipt insert after the lock
        # is released?  The lock serializes all issue calls; this branch is the
        # first holder.  Re-read defensively for transaction-isolation edge cases.
        replay = conn.execute(
            select(handoff_receipts).where(handoff_receipts.c.idempotency_key == idempotency_key)
        ).mappings().one_or_none()
        if replay is not None and replay["id"] != receipt_id:
            return _receipt_response(replay)

    record(conn, actor, "handoff_issued", f"handoff-{receipt_id}")
    return response
