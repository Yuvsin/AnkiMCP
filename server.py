from mcp.server import MCPServer
from anki_client import anki_request

mcp = MCPServer("Anki MCP")

@mcp.tool()
def hello(name : str) -> str:
    """Say hello to someone."""
    return f"Hello, {name}!"

if __name__ == "__main__":
    mcp.run()

@mcp.tool()
def list_decks() -> list[str]:
    """Retrieve the names of all Anki decks."""
    return anki_request("deckNames")