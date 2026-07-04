"""
Single natural-language endpoint, no human confirmation step. Routes the
prompt through app/agent/graph_simple.py, which picks exactly one of
create_user/search_user/update_user via OpenRouter's native tool-calling
and executes it immediately.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.dependencies import get_simple_graph
from app.auth import get_current_user

router = APIRouter(tags=["agent"])


class AgentRequest(BaseModel):
    prompt: str


class AgentResponse(BaseModel):
    result: dict


@router.post("/agent", response_model=AgentResponse)
def agent_endpoint(payload: AgentRequest, graph=Depends(get_simple_graph), _=Depends(get_current_user)):
    """
    Example payloads:
      {"prompt": "add user chandan, email chandan@x.com, phone 9876543210"}
      {"prompt": "search by name chandan and phone 987"}
      {"prompt": "update user with email chandan@x.com, set phone to 9999999999"}
    """
    result = graph.run(payload.prompt)
    return AgentResponse(result=result)
