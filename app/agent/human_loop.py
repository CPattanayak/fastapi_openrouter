"""
Shared human-in-the-loop wiring for the HITL tool-calling graph (graph_hitl.py).

- Mutating tools (create_user, update_user) pause for human approval via
  LangGraph's interrupt() before ToolNode actually executes them.
- search_user (read-only) skips confirmation and goes straight to ToolNode.
- Paired with a Postgres checkpointer + auto-generated thread_id so the
  pause survives across requests/processes and can be resumed independently
  per conversation.
"""
import uuid
from typing import Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.graph import END, MessagesState
from langgraph.types import interrupt, Command

MUTATING_TOOLS = {"create_user", "update_user"}


def human_review(state: MessagesState) -> MessagesState:
    """Pauses (via interrupt()) for any mutating tool call; passes through read-only ones."""
    last = state["messages"][-1]
    call = last.tool_calls[0]
    if call["name"] not in MUTATING_TOOLS:
        return state

    decision = interrupt({
        "type": "confirm_tool_call",
        "tool": call["name"],
        "arguments": call["args"],
        "question": f"Confirm running '{call['name']}' with {call['args']}?",
    })
    approved = decision.get("approved") if isinstance(decision, dict) else bool(decision)
    if not approved:
        return {"messages": [AIMessage(
            content=f"Operation '{call['name']}' was not approved; no changes were made."
        )]}
    return state  # unchanged -> last message still has tool_calls -> proceeds to ToolNode


def route_after_agent(state: MessagesState):
    last = state["messages"][-1]
    if not getattr(last, "tool_calls", None):
        return END
    return "human_review" if last.tool_calls[0]["name"] in MUTATING_TOOLS else "tools"


def route_after_review(state: MessagesState):
    last = state["messages"][-1]
    return "tools" if getattr(last, "tool_calls", None) else END


def attach_human_in_the_loop(graph):
    """
    Wires human_review + routing into a StateGraph that already has an
    "agent" node (model call) and a "tools" node (ToolNode) added.
    """
    graph.add_node("human_review", human_review)
    graph.add_conditional_edges(
        "agent", route_after_agent, {"human_review": "human_review", "tools": "tools", END: END}
    )
    graph.add_conditional_edges("human_review", route_after_review, {"tools": "tools", END: END})
    graph.add_edge("tools", END)
    return graph


def _extract_result(out: dict, thread_id: str) -> dict:
    if out.get("__interrupt__"):
        payload = out["__interrupt__"][0].value
        return {"status": "needs_confirmation", "thread_id": thread_id, **payload}

    messages = out["messages"]
    ai_msg = next((m for m in messages if getattr(m, "tool_calls", None)), None)
    tool_msgs = [m for m in messages if m.__class__.__name__ == "ToolMessage"]
    if ai_msg is not None and tool_msgs:
        call = ai_msg.tool_calls[0]
        return {
            "status": "done", "thread_id": thread_id, "tool_used": call["name"],
            "arguments": call["args"], "output": tool_msgs[0].content,
        }

    last = messages[-1]
    return {"status": "done", "thread_id": thread_id, "message": getattr(last, "content", str(last))}


def make_run_and_resume(compiled, system_prompt: str):
    """
    Attaches:
      .run(prompt, thread_id=None)   - starts/continues a conversation;
                                        thread_id auto-generated (uuid4) if absent.
      .resume(thread_id, approved)   - resumes a paused thread after human approval/rejection.
    Both return {"status": "needs_confirmation" | "done", "thread_id": ..., ...}.
    """

    def run(prompt: str, thread_id: Optional[str] = None):
        thread_id = thread_id or str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}
        out = compiled.invoke(
            {"messages": [SystemMessage(content=system_prompt), HumanMessage(content=prompt)]},
            config=config,
        )
        return _extract_result(out, thread_id)

    def resume(thread_id: str, approved: bool):
        config = {"configurable": {"thread_id": thread_id}}
        out = compiled.invoke(Command(resume={"approved": approved}), config=config)
        return _extract_result(out, thread_id)

    compiled.run = run
    compiled.resume = resume
    return compiled
