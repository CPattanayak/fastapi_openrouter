"""
Tool-calling LangGraph pipeline backed by OpenRouter, where the tools are
loaded from the MCP Toolbox for Databases server (tools.yaml) instead of
being hand-coded SQLAlchemy functions.

Differences from graph_simple.py:
  - Tools come from `ToolboxClient.load_toolset("user-tools")` -- the SQL
    for create/search/update lives in tools.yaml, not in Python code.
    MCP Toolbox handles connection pooling, parameterisation, and
    observability on its side.
  - `build_graph_with_tools(tools, ...)` is synchronous (tool loading is
    done async upstream in main.py lifespan via toolbox_client.py) and
    accepts the pre-loaded tool list directly.

Graph shape (identical to graph_simple.py):
    agent -> tools_condition -> {tools, END}
    tools -> END
"""
import os

from langchain_core.messages import SystemMessage, HumanMessage
from langgraph.graph import StateGraph, MessagesState, END
from langgraph.prebuilt import ToolNode, tools_condition

DEFAULT_MODEL = "openrouter/auto"

SYSTEM_PROMPT = """You are a tool-calling assistant for a user-record system.
You MUST respond by calling exactly one of the available tools:
- create_user: prompt says add/create/register/insert a user.
- search_user: prompt says search/find/look up/show/get/list users.
  Pass empty string ("") for any filter field you don't want to filter on.
- update_user: prompt says update/change/modify/edit a user.
  Use lookup_* fields to identify the target user(s); use new_* fields for
  the values to change to. Pass empty string ("") to skip a field.
Only pass values explicitly present in the prompt; never invent values.
Pass empty string ("") instead of null for unused optional fields.
"""


def build_graph_with_tools(
    tools: list,
    model_name: str = None,
    api_key: str = None,
    temperature: float = 0.0,
):
    """
    Build the compiled LangGraph app from already-loaded MCP Toolbox tools.
    Synchronous -- tool loading (async) is done upstream in main.py lifespan.
    """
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
    llm_with_tools = chat_model.bind_tools(tools)

    def call_model(state: MessagesState) -> MessagesState:
        response = llm_with_tools.invoke(state["messages"])
        return {"messages": [response]}

    tool_node = ToolNode(tools)

    graph = StateGraph(MessagesState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", tool_node)

    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", END)

    compiled = graph.compile()

    def run(prompt: str) -> dict:
        out = compiled.invoke({
            "messages": [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=prompt)]
        })
        messages = out["messages"]
        ai_msg = next((m for m in messages if getattr(m, "tool_calls", None)), None)
        tool_msgs = [m for m in messages if m.__class__.__name__ == "ToolMessage"]

        if ai_msg is None or not tool_msgs:
            last = messages[-1]
            return {"error": f"No tool call produced. Last message: {getattr(last, 'content', last)}"}

        call = ai_msg.tool_calls[0]
        return {
            "tool_used": call["name"],
            "arguments": call["args"],
            "output": tool_msgs[0].content,
        }

    compiled.run = run
    return compiled
