from fastapi import Request


def get_simple_graph(request: Request):
    """The plain tool-calling graph (no human confirmation) -- agent/graph_simple.py."""
    return request.app.state.simple_graph


def get_hitl_graph(request: Request):
    """The human-in-the-loop tool-calling graph -- agent/graph_hitl.py."""
    return request.app.state.hitl_graph


def get_mcp_graph(request: Request):
    """The MCP Toolbox-backed tool-calling graph -- agent/graph_mcp.py."""
    return request.app.state.mcp_graph
