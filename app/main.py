"""
Plain FastAPI app (no Modal), organized as multiple routers/modules:

    app/routers/users.py        CRUD: POST /create, GET /search, PUT /update
    app/routers/agent_simple.py  POST /agent           (SQLAlchemy tools, no confirmation)
    app/routers/agent_hitl.py    POST /agent-hitl      (SQLAlchemy tools, interrupt+confirm)
                                 POST /agent-hitl/resume
    app/routers/agent_mcp.py     POST /agent-mcp       (MCP Toolbox tools, no confirmation)

Three LangGraph agents are built once at startup, stored on app.state,
and handed to each router via app/dependencies.py Depends():

  simple_graph  (app/agent/graph_simple.py)
      agent -> tools_condition -> ToolNode -> END
      tools: hand-coded SQLAlchemy @tool functions (app/agent/tools.py)

  hitl_graph    (app/agent/graph_hitl.py)
      agent -> {human_review (interrupt), tools, END}
      human_review -> {tools, END}
      tools: same SQLAlchemy functions; graph is Postgres-checkpointed

  mcp_graph     (app/agent/graph_mcp.py)
      agent -> tools_condition -> ToolNode -> END
      tools: loaded from MCP Toolbox for Databases server (tools.yaml)
             SQL lives in tools.yaml; MCP Toolbox handles connection
             pooling, auth, and observability.

Run locally (with MCP Toolbox binary already running on port 5000):
    uvicorn app.main:app --host 0.0.0.0 --port 8000

Or with Docker Compose (starts postgres + toolbox + api together):
    docker compose up --build

Required environment variables:
    DATABASE_URL        postgresql://user:pass@host:5432/dbname
    OPENROUTER_API_KEY  sk-or-...
    OPENROUTER_MODEL    (optional) defaults to "qwen/qwen-2.5-7b-instruct"
    TOOLBOX_URL         (optional) defaults to "http://localhost:5000"
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.session import init_engine
from app.agent.graph_simple import build_graph as build_simple_graph
from app.agent.graph_hitl import build_graph as build_hitl_graph
from app.agent.graph_mcp import build_graph_with_tools
from app.agent.checkpointer import get_checkpointer
from app.agent.toolbox_client import init_toolbox, close_toolbox, get_toolbox_tools
from app.routers import users, agent_simple, agent_hitl, agent_mcp


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. SQLAlchemy engine (users table + Alembic-style auto-create)
    init_engine(os.environ["DATABASE_URL"])

    # 2. Plain + HITL graphs (SQLAlchemy hand-coded tools)
    app.state.simple_graph = build_simple_graph()
    app.state.hitl_graph = build_hitl_graph(
        checkpointer=get_checkpointer(os.environ["DATABASE_URL"])
    )

    # 3. MCP Toolbox graph (tools loaded from tools.yaml via sidecar)
    #    init_toolbox() is async -- opens a long-lived ToolboxClient session.
    #    Falls back gracefully if toolbox isn't running yet (logs a warning).
    toolbox_url = os.environ.get("TOOLBOX_URL", "http://localhost:5000")
    try:
        await init_toolbox(toolbox_url)
        app.state.mcp_graph = build_graph_with_tools(get_toolbox_tools())
    except Exception as exc:
        print(f"WARNING: MCP Toolbox unavailable ({exc}). /agent-mcp will return 503.")
        app.state.mcp_graph = None

    yield

    # Shutdown: close MCP Toolbox HTTP session cleanly
    await close_toolbox()


app = FastAPI(
    title="User Agentic System (OpenRouter + LangGraph + MCP Toolbox)",
    description=(
        "Dynamic SQLAlchemy CRUD over Postgres, plus three agent endpoints:\n"
        "- /agent: plain tool-calling (SQLAlchemy)\n"
        "- /agent-hitl: human-in-the-loop confirmation (SQLAlchemy + Postgres checkpoints)\n"
        "- /agent-mcp: tool-calling via MCP Toolbox for Databases (SQL in tools.yaml)\n\n"
        "**Auth**: click the 🔒 Authorize button, log in with Keycloak "
        "(testuser / testpass), and Swagger will attach the Bearer token to every request."
    ),
    version="3.0.0",
    lifespan=lifespan,
    # Swagger OAuth2 config -- tells the Authorize button which Keycloak
    # client to use and to use PKCE (safe for public clients, no client secret).
    swagger_ui_oauth2_redirect_url="/docs/oauth2-redirect",
    swagger_ui_init_oauth={
        "clientId": os.environ.get("KEYCLOAK_CLIENT_ID", "agentic-swagger"),
        "realm": os.environ.get("KEYCLOAK_REALM", "agentic"),
        "appName": "Agentic System",
        "scopes": "openid profile email",
        "usePkceWithAuthorizationCodeGrant": True,
    },
)

app.include_router(users.router)
app.include_router(agent_simple.router)
app.include_router(agent_hitl.router)
app.include_router(agent_mcp.router)


@app.get("/health", tags=["meta"])
def health():
    return {
        "status": "ok",
        "mcp_toolbox": "connected" if app.state.mcp_graph is not None else "unavailable",
    }
