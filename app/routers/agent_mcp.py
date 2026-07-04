"""
POST /agent-mcp -- same natural-language endpoint as /agent, but the tools
are loaded from the MCP Toolbox for Databases server (app/agent/graph_mcp.py)
instead of being hand-coded SQLAlchemy functions.

The SQL for each operation lives in tools.yaml; MCP Toolbox handles
connection pooling, authentication, and observability on its side.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.dependencies import get_mcp_graph
from app.auth import get_current_user

router = APIRouter(prefix="/agent-mcp", tags=["agent-mcp"])


class McpAgentRequest(BaseModel):
    prompt: str


class McpAgentResponse(BaseModel):
    result: dict


@router.post("", response_model=McpAgentResponse)
def agent_mcp_endpoint(payload: McpAgentRequest, graph=Depends(get_mcp_graph), _=Depends(get_current_user)):
    """
    Same routing as POST /agent, but tools come from the MCP Toolbox sidecar
    (tools.yaml) instead of hand-coded SQLAlchemy.

    Example payloads:
      {"prompt": "add user chandan, email chandan@x.com, phone 9876543210"}
      {"prompt": "search by name chandan"}
      {"prompt": "update user with email chandan@x.com, set phone to 9999999999"}
    """
    result = graph.run(payload.prompt)
    return McpAgentResponse(result=result)
