"""
Tool-calling LangGraph pipeline backed by OpenRouter, WITH human-in-the-loop
confirmation for mutating operations (create_user/update_user) via
interrupt(), and Postgres-backed persistence (checkpointer) so a pending
confirmation survives across requests/process restarts.

Graph shape:
    agent -> route_after_agent -> {human_review, tools, END}
    human_review -> route_after_review -> {tools, END}
    tools -> END

Compare to graph_simple.py: identical model-calling node, but mutating tool
calls are routed through human_review (which calls interrupt()) before
ToolNode ever executes them. search_user (read-only) skips straight to tools.
"""
import os

from langgraph.graph import StateGraph, MessagesState, END
from langgraph.prebuilt import ToolNode

from app.agent.tools import TOOLS
from app.agent.human_loop import attach_human_in_the_loop, make_run_and_resume

DEFAULT_MODEL = "qwen/qwen-2.5-7b-instruct"

SYSTEM_PROMPT = """You are a tool-calling assistant for a user-record system.
You MUST respond by calling exactly one of the available tools:
- create_user: prompt says add/create/register/insert a user.
- search_user: prompt says search/find/look up/show/get/list users.
- update_user: prompt says update/change/modify/edit a user's field(s)
  (lookup_* args identify the existing record, new_* args are the values to change to).
Only pass argument values explicitly present in the prompt; never invent values.
"""


def build_graph(model_name: str = None, api_key: str = None, temperature: float = 0.0, checkpointer=None):
    from langchain_openai import ChatOpenAI

    model_name = model_name or os.environ.get("OPENROUTER_MODEL", DEFAULT_MODEL)
    api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set.")

    chat_model = ChatOpenAI(
        model=model_name,
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        temperature=temperature,
        default_headers={
            "HTTP-Referer": os.environ.get("OPENROUTER_APP_URL", "https://example.com"),
            "X-Title": os.environ.get("OPENROUTER_APP_NAME", "user-agentic-system"),
        },
    )
    llm_with_tools = chat_model.bind_tools(TOOLS)

    def call_model(state: MessagesState) -> MessagesState:
        response = llm_with_tools.invoke(state["messages"])
        return {"messages": [response]}

    tool_node = ToolNode(TOOLS)

    graph = StateGraph(MessagesState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", tool_node)
    graph.set_entry_point("agent")
    attach_human_in_the_loop(graph)  # adds human_review node + all routing + tools->END

    if checkpointer is None:
        from app.agent.checkpointer import get_checkpointer
        checkpointer = get_checkpointer()

    compiled = graph.compile(checkpointer=checkpointer)
    return make_run_and_resume(compiled, SYSTEM_PROMPT)
