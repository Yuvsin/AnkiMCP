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

@mcp.tool()
def create_deck(name: str) -> int: #returns deck ID
    """Create a new Anki deck."""
    return anki_request("createDeck", {"deck": name})

@mcp.tool()
def add_card(deck: str, front: str, back: str) -> int:
    """Add a flashcard to an existing Anki deck."""
    note = {
        "deckName": deck,
        "modelName": "Basic",
        "fields": {
            "Front": front,
            "Back": back
        }
    }
    return anki_request("addNote", {"note": note})

@mcp.tool()
def search_cards(query: str) -> list[dict]:
    """Search Anki and return matching note details."""

    note_ids = anki_request(
        "findNotes",
        {"query": query}
    )

    if not note_ids:
        return []

    return anki_request(
        "notesInfo",
        {"notes": note_ids}
    )

@mcp.tool()
def search_decks(query: str) -> list[str]:
    """Find decks whose names contain the search query."""

    decks = anki_request("deckNames")

    return [
        deck for deck in decks
        if query.lower() in deck.lower()
    ]

@mcp.tool()
def delete_deck(deck: str, confirm: bool = False) -> str:
    """Delete an Anki deck and its cards.
       Require explicit user confirmation before deletion."""

    if not confirm:
        return "Deletion canceled: No confirmation."

    anki_request("deleteDecks", {"decks": [deck], "cardsToo": True})

    return f"Deleted deck: {deck}"
