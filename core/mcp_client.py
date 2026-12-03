"""
Model Context Protocol (MCP) client implementation.
Supports tool discovery and execution via stdio or SSE transports.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.sse import sse_client
    import mcp.types as types
    HAS_MCP = True
except ImportError:
    HAS_MCP = False

logger = logging.getLogger(__name__)


class MCPClient:
    """Client for discovering and executing tools from external MCP servers."""

    def __init__(self):
        self.session: Optional[ClientSession] = None
        self._exit_stack = None

    async def connect(self, transport_type: str, url_or_command: str, args: list[str] = None):
        """Connect to an MCP server via stdio or SSE."""
        if not HAS_MCP:
            raise RuntimeError("MCP package not installed. Run: pip install mcp")

        if transport_type == "stdio":
            server_params = StdioServerParameters(command=url_or_command, args=args or [])
            self._exit_stack = stdio_client(server_params)
        elif transport_type == "sse":
            self._exit_stack = sse_client(url_or_command)
        else:
            raise ValueError(f"Unsupported transport type: {transport_type}")

        # Note: In a real integration, we'd manage the exit stack lifecycle
        # properly within the event loop scope of the assistant.
        transport = await self._exit_stack.__aenter__()
        self.session = ClientSession(transport[0], transport[1])
        await self.session.initialize()

    async def list_tools(self) -> list[dict]:
        """Discover tools available on the connected MCP server."""
        if not self.session:
            return []
        
        response = await self.session.list_tools()
        tools = []
        for tool in response.tools:
            tools.append({
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.inputSchema
            })
        return tools

    async def execute_tool(self, name: str, arguments: dict) -> Any:
        """Execute a tool on the MCP server."""
        if not self.session:
            raise RuntimeError("MCP session not connected")
        
        response = await self.session.call_tool(name, arguments=arguments)
        
        # MCP tool results are content lists; return the text or object content
        results = []
        for content in response.content:
            if isinstance(content, types.TextContent):
                results.append(content.text)
            elif isinstance(content, types.ImageContent):
                results.append(f"[Image Data: {content.mimeType}]")
        
        return "\n".join(results)

    async def close(self):
        """Clean up the MCP connection."""
        if self.session:
            await self.session.close()
        if self._exit_stack:
            await self._exit_stack.__aexit__(None, None, None)
            self._exit_stack = None
            self.session = None


def is_available() -> bool:
    return HAS_MCP
