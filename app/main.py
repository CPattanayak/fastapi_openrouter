"""
Plain FastAPI app (no Modal), organized as multiple routers/modules:

    app/routers/users.py        CRUD: POST /create, GET /search, PUT /update
    app/routers/agent_simple.py  POST /agent              (plain tool-calling, no confirmation)
    app/routers/agent_hitl.py    POST /agent-hitl          (human-in-the-loop confirmation)
                                 POST /agent-hitl/resume

Two separate LangGraph agents are built once at startup and stored on
app.state, then handed to each router via app/dependencies.py:
    - simple_graph (app/agent/graph_simple.py): agent -> tools_condition -> ToolNode -> END
    - hitl_graph   (app/agent/graph_hitl.py):   agent -> {human_review, tools, END}
                                                  human_review -> {tools, END}
                                                  Postgres-checkpointed, with interrupt()
                                                  pausing mutating tool calls for approval.

Run locally:
    uvicorn app.main:app --host 0.0.0.0 --port 8000

Required environment variables:
    DATABASE_URL        postgresql://user:pass@host:5432/dbname
    OPENROUTER_API_KEY  sk-or-...
    OPENROUTER_MODEL    (optional) defaults to "qwen/qwen-2.5-7b-instruct"
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.session import init_engine
from app.agent.graph_simple import build_graph as build_simple_graph
from app.agent.graph_hitl import build_graph as build_hitl_graph
from app.agent.checkpointer import get_checkpointer
from app.routers import users, agent_simple, agent_hitl


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_engine(os.environ["DATABASE_URL"])
    app.state.simple_graph = build_simple_graph()
    app.state.hitl_graph = build_hitl_graph(checkpointer=get_checkpointer(os.environ["DATABASE_URL"]))
    yield


app = FastAPI(
    title="User Agentic System (OpenRouter + LangGraph)",
    description="Dynamic SQLAlchemy CRUD over Postgres, a plain tool-calling /agent endpoint, "
                 "and a human-in-the-loop /agent-hitl endpoint that pauses mutating operations "
                 "for explicit confirmation (Postgres-persisted, resumable by thread_id).",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(users.router)
app.include_router(agent_simple.router)
app.include_router(agent_hitl.router)


@app.get("/health", tags=["meta"])
def health():
    return {"status": "ok"}
