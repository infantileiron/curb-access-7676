from fastapi import APIRouter, Depends, HTTPException

from src.business.profile import PROFILE
from src.contracts import ReviewInput
from src.exports import as_csv
from src.handoffs import current_handoff
from src.reviews import decide, read_review
from src.runs_api import require_run
from src.security import identity, require_role
from src.settings import JWT_ISSUER
from src.storage import engine

router = APIRouter(prefix="/api/plans")


@router.get("/{run_id}")
def plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
        # The signed plan is the paper sheet; include the cross-sheet instrument
        # handoff so the equipment clerk sees both competing morning orders.
        handoff = current_handoff(conn)
    return {"run_id": run_id, "project": PROFILE["title"], "review": review,
            "items": run["result"]["items"], "handoff": handoff}


@router.post("/{run_id}/review", status_code=201)
def review_plan(run_id: str, payload: ReviewInput, actor=Depends(require_role("reviewer"))):
    with engine.begin() as conn:
        require_run(conn, run_id, succeeded=True)
        review = decide(conn, run_id, actor["email"], payload.decision, payload.note)
        if review is None:
            raise HTTPException(409, "The plan already has a recorded decision; submit a new run")
        result = dict(review)
        if payload.decision == "approved":
            # The clerk needs the cross-sheet instrument allocation as soon as
            # the issuance is recorded.  Persistent claims are created by the
            # idempotent /api/handoff issue call so concurrent retries stay stable.
            result["handoff"] = current_handoff(conn)
    return result


@router.get("/{run_id}/export")
def export_plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
    if review is None or review["decision"] != "approved":
        raise HTTPException(409, "Approval is required before handoff")
    return as_csv(run["result"]["items"], f"{JWT_ISSUER}-{run_id[:8]}.csv")
