"""Actual MCP stdio call. The server and permitted tool are selected by code."""
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .contracts import PolicyResult

async def lookup_policy(order_id):
    config=StdioServerParameters(command=sys.executable,args=["-m","durable_agent.sample_mcp"])
    async with stdio_client(config) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            result=await session.call_tool("lookup_policy",{"order_id":order_id})
            if result.is_error or result.structured_content is None:
                raise ValueError("MCP policy tool returned no valid result")
            return PolicyResult.model_validate(result.structured_content).model_dump()
