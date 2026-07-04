"""
Human-in-the-loop variant: mutating operations (create_user/update_user)
pause for explicit confirmation via app/agent/graph_hitl.py's interrupt(),
backed by Postgres-persisted graph state (so the pause survives across
requests/process restarts) and an auto-generated thread_id per conversation.

Flow:
  1. POST /agent-hitl            {"prompt": "add user chandan, email ..."}
     -> if the chosen tool is mutating, returns:
        {"result": {"status": "needs_confirmation", "thread_id": "...",
                     "tool": "create_user", "arguments": {...}, "question": "..."}}
     -> if read-only (search_user) or no tool needed, returns immediately:
        {"result": {"status": "done", "thread_id": "...", ...}}

  2. POST /agent-hitl/resume     {"thread_id": "...", "approved": true}
     -> executes (or skips) the pending tool call and returns the final result.
"""
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.dependencies import get_hitl_graph
from app.auth import get_current_user

router = APIRouter(prefix="/agent-hitl", tags=["agent-hitl"])


class HitlAgentRequest(BaseModel):
    prompt: str
    thread_id: Optional[str] = None  # supply to continue an existing conversation/thread


class ResumeRequest(BaseModel):
    thread_id: str
    approved: bool


class HitlAgentResponse(BaseModel):
    result: dict


@router.post("", response_model=HitlAgentResponse)
def start_or_continue(payload: HitlAgentRequest, graph=Depends(get_hitl_graph), _=Depends(get_current_user)):
    result = graph.run(payload.prompt, thread_id=payload.thread_id)
    return HitlAgentResponse(result=result)


@router.post("/resume", response_model=HitlAgentResponse)
def resume(payload: ResumeRequest, graph=Depends(get_hitl_graph), _=Depends(get_current_user)):
    result = graph.resume(payload.thread_id, payload.approved)
    return HitlAgentResponse(result=result)
