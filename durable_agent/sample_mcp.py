"""Minimal read-only MCP server; it never accepts write operations."""
from mcp.server.mcpserver import MCPServer
mcp=MCPServer("sample-order-policy")

@mcp.tool()
def lookup_policy(order_id: str) -> dict:
    return {"order_id":order_id,"policy":"Refunds require explicit approval and current order validation."}

if __name__=="__main__":
    mcp.run(transport="stdio")
