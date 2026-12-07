from mcp.server import MCPServer
from anki_client import anki_request
from pydantic import BaseModel
from pdf_client import read_pdf

class Flashcard(BaseModel):
    front: str
    back: str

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

@mcp.tool()
def update_card(
    note_id: int,
    front: str | None = None,
    back: str | None = None
) -> str:
    """Update the front and/or back of an Anki flashcard."""

    fields = {}

    if front is not None:
        fields["Front"] = front

    if back is not None:
        fields["Back"] = back

    if not fields:
        raise ValueError("Provide a front or back to update.")

    anki_request("updateNoteFields", {
        "note": {
            "id": note_id,
            "fields": fields
        }
    })

    return f"Updated note {note_id} successfully."

@mcp.tool()
def delete_card(note_id: int, confirm: bool = False) -> str:
    """Delete an Anki note and its associated flashcards."""

    if not confirm:
        return "Deletion requires confirmation."

    anki_request("deleteNotes", {
        "notes": [note_id]
    })

    return f"Deleted note {note_id}."

@mcp.tool()
def add_cards(deck: str, cards: list[Flashcard]) -> dict:
    """Add multiple front-and-back flashcards to an Anki deck."""

    notes = []

    for card in cards:
        note = {
            "deckName": deck,
            "modelName": "Basic",
            "fields": {
                "Front": card.front,
                "Back": card.back
            },
            "options": {
                "allowDuplicate": False
            }
        }

        notes.append(note)

    results = anki_request("addNotes", {"notes": notes})

    return {
        "total": len(cards),
        "added": sum(r is not None for r in results),
        "failed": sum(r is None for r in results),
        "note_ids": results
    }

@mcp.tool()
def extract_pdf_text(filename: str) -> dict:
    """
    Extract text from a PDF in the documents folder.

    Returns text organized by page for use in
    generating study material and flashcards.
    """
    return read_pdf(filename)