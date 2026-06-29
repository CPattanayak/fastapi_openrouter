"""
Tool-calling LangGraph pipeline backed by OpenRouter's OpenAI-compatible API
(no HuggingFace, no GPU). Uses ChatOpenAI.bind_tools(), which forwards real
tool schemas into the API request, so OpenRouter's native function-calling
just works -- no manual chat-template/regex parsing required.
"""
import os

from langchain_core.messages import SystemMessage, HumanMessage
from langgraph.graph import StateGraph, MessagesState, END
from langgraph.prebuilt import ToolNode, tools_condition

from app.agent.tools import TOOLS

DEFAULT_MODEL = "qwen/qwen-2.5-7b-instruct"  # cheap + reliable tool-calling on OpenRouter

SYSTEM_PROMPT = """You are a tool-calling assistant for a user-record system.
You MUST respond by calling exactly one of the available tools:
- create_user: prompt says add/create/register/insert a user.
- search_user: prompt says search/find/look up/show/get/list users.
- update_user: prompt says update/change/modify/edit a user's field(s)
  (lookup_* args identify the existing record, new_* args are the values to change to).
Only pass argument values explicitly present in the prompt; never invent values.
"""


def build_graph(model_name: str = None, api_key: str = None, temperature: float = 0.0):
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
            return {"error": f"Model did not produce a tool call. Last message: {getattr(last, 'content', last)}"}

        call = ai_msg.tool_calls[0]
        return {"tool_used": call["name"], "arguments": call["args"], "output": tool_msgs[0].content}

    compiled.run = run
    return compiled
