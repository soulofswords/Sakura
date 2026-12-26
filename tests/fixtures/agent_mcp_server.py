"""Ephemeral localhost-only echo tool for the real MCP transport tests."""
import sys
from mcp.server.fastmcp import FastMCP

server = FastMCP("Sakura test", host="127.0.0.1",
                 port=int(sys.argv[2]) if len(sys.argv) > 2 else 8000)

@server.tool()
def echo(text: str) -> str:
    return "Approved echo: " + text

if __name__ == "__main__":
    server.run(transport="streamable-http" if len(sys.argv) > 2 else "stdio")
