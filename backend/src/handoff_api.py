from fastapi import APIRouter, Depends, HTTPException, Query

from src.contracts import HandoffIssueInput
from src.exports import as_csv
from src.handoffs import current_handoff, issue_handoff
from src.security import identity, require_role
from src.storage import engine

router = APIRouter(prefix="/api/handoff", tags=["handoff"])


def _run_ids(value: str | None) -> list[str] | None:
    if not value:
        return None
    run_ids = [part.strip() for part in value.split(",") if part.strip()]
    return run_ids or None


@router.get("")
def get_handoff(run_ids: str | None = Query(None, description="Comma-separated run IDs"),
                actor=Depends(identity)):
    with engine.connect() as conn:
        return current_handoff(conn, _run_ids(run_ids))


@router.get("/export")
def export_handoff(run_ids: str | None = Query(None), actor=Depends(identity)):
    with engine.connect() as conn:
        plan = current_handoff(conn, _run_ids(run_ids))
    return as_csv(plan["assignments"], "slope-meter-handoff.csv")


@router.post("", status_code=201)
@router.post("/issue", status_code=201)
def create_handoff(payload: HandoffIssueInput, actor=Depends(require_role("reviewer"))):
    run_ids = payload.run_ids or None
    with engine.begin() as conn:
        try:
            return issue_handoff(conn, actor["email"], run_ids, payload.idempotency_key)
        except KeyError as error:
            raise HTTPException(status_code=409, detail=str(error).strip("'")) from error
