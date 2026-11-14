from mcp.server import MCPServer

mcp = MCPServer("Anki MCP")

@mcp.tool()
def hello(name : str) -> str:
    """Say hello to someone."""
    return f"Hello, {name}!"

if __name__ == "__main__":
    mcp.run()