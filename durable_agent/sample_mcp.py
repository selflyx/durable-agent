"""Minimal read-only MCP server; it never accepts write operations."""
from mcp.server.mcpserver import MCPServer
from .contracts import PolicyResult
mcp=MCPServer("sample-order-policy")

@mcp.tool(structured_output=True)
def lookup_policy(order_id: str) -> PolicyResult:
    return PolicyResult(order_id=order_id, policy="Refunds require explicit approval and current order validation.")

if __name__=="__main__":
    mcp.run(transport="stdio")
