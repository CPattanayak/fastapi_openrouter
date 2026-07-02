"""
MCP Toolbox for Databases client lifecycle manager.

The `toolbox-langchain` ToolboxClient is async and uses an HTTP session
internally. To avoid creating a new session per request (expensive) or
closing it too early (tools can't call back to the toolbox server), we:

  1. Open ONE client at app startup (in main.py's lifespan).
  2. Load the 'user-tools' toolset -- this returns proper LangChain @tool
     instances that make HTTP calls to the toolbox server when invoked,
     so they're compatible with bind_tools() and ToolNode out of the box.
  3. Keep the client in _toolbox_client so it (and its HTTP session) stays
     alive for the entire process lifetime.
  4. Close it cleanly in lifespan's finally block.

Usage in main.py lifespan:
    from app.agent.toolbox_client import init_toolbox, close_toolbox, get_toolbox_tools

    await init_toolbox(os.environ.get("TOOLBOX_URL", "http://localhost:5000"))
    app.state.mcp_tools = get_toolbox_tools()
    yield
    await close_toolbox()
"""
import os
from typing import Optional

_toolbox_client = None
_toolbox_tools: Optional[list] = None


import inspect

from toolbox_langchain import ToolboxClient
import inspect

async def init_toolbox(toolbox_url=None, toolset="user-tools"):
    global _toolbox_client, _toolbox_tools

    url = toolbox_url or os.environ.get("TOOLBOX_URL", "http://localhost:5000")

    _toolbox_client = ToolboxClient(url)

    result = _toolbox_client.load_toolset(toolset)

    if inspect.isawaitable(result):
        _toolbox_tools = await result
    else:
        _toolbox_tools = result

    print("Loaded", len(_toolbox_tools), "tools")


async def close_toolbox():
    """Close the HTTP session. Call in lifespan finally."""
    global _toolbox_client, _toolbox_tools
    if _toolbox_client is not None:
        await _toolbox_client.close()
        _toolbox_client = None
        _toolbox_tools = None


def get_toolbox_tools() -> list:
    """Return the already-loaded tools. Call after init_toolbox()."""
    if _toolbox_tools is None:
        raise RuntimeError("MCP Toolbox not initialised. Call init_toolbox() first.")
    return _toolbox_tools
