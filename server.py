from functools import wraps

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, StrictBool

from anki_client import anki_request
from semantic_client import calculate_similarities, plain_text


class Flashcard(BaseModel):
    front: str
    back: str


mcp = MCPServer("Anki MCP")


def tool(func):
    """Expose actionable validation and service errors to MCP clients."""
    @wraps(func)
    def invoke(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (ValueError, RuntimeError) as exc:
            raise ToolError(str(exc)) from exc

    mcp.tool()(invoke)
    return func


def required(value: str, label: str) -> str:
    if not value.strip():
        raise ValueError(f"{label} cannot be empty.")
    return value


def deck_id(deck: str) -> int:
    required(deck, "Deck")
    decks = anki_request("deckNamesAndIds")
    if deck not in decks:
        raise ValueError(f"Deck does not exist: {deck}")
    return decks[deck]


def basic_note(deck: str, front: str, back: str) -> dict:
    return {
        "deckName": deck,
        "modelName": "Basic",
        "fields": {"Front": required(front, "Front"), "Back": required(back, "Back")},
        "options": {"allowDuplicate": False},
    }


def existing_note(note_id: int) -> dict:
    if note_id <= 0:
        raise ValueError("Note ID must be positive.")
    notes = anki_request("notesInfo", {"notes": [note_id]})
    if not notes or notes[0].get("noteId") != note_id:
        raise ValueError(f"Note does not exist: {note_id}")
    return notes[0]


@tool
def hello(name: str) -> str:
    """Say hello to someone."""
    return f"Hello, {required(name, 'Name')}!"


@tool
def list_decks() -> list[str]:
    """Retrieve the names of all Anki decks."""
    return anki_request("deckNames")


@tool
def search_decks(query: str) -> list[str]:
    """Find deck names containing a case-insensitive substring."""
    needle = required(query, "Query").casefold()
    return [deck for deck in list_decks() if needle in deck.casefold()]


@tool
def create_deck(name: str) -> int:
    """Create a deck, or return the ID of an existing deck."""
    return anki_request("createDeck", {"deck": required(name, "Deck")})


@tool
def delete_deck(deck: str, confirm: StrictBool = False) -> str:
    """Delete a deck, its subdecks and their cards after explicit confirmation."""
    if not confirm:
        return "Deletion canceled: No confirmation."
    if deck_id(deck) == 1:
        raise ValueError("The default deck cannot be deleted.")
    anki_request("deleteDecks", {"decks": [deck], "cardsToo": True})
    return f"Deleted deck: {deck}"


@tool
def add_card(deck: str, front: str, back: str) -> int:
    """Add a Basic note to an existing deck and return its note ID."""
    note = basic_note(deck, front, back)
    deck_id(deck)
    return anki_request("addNote", {"note": note})


@tool
def add_cards(deck: str, cards: list[Flashcard]) -> dict[str, object]:
    """Add Basic notes, reporting note IDs or null for failed entries in input order."""
    if not cards:
        raise ValueError("Provide at least one card.")
    actions = [
        {"action": "addNote", "version": 6,
         "params": {"note": basic_note(deck, card.front, card.back)}}
        for card in cards
    ]
    deck_id(deck)
    results = anki_request("multi", {"actions": actions})
    if not isinstance(results, list) or len(results) != len(cards):
        raise RuntimeError("Incomplete AnkiConnect batch response. Check the deck before retrying.")
    ids = []
    errors = []
    for index, item in enumerate(results):
        if not isinstance(item, dict) or not {"error", "result"} <= item.keys():
            raise RuntimeError("Invalid AnkiConnect batch response. Check the deck before retrying.")
        if item["error"] is not None:
            errors.append({"index": index, "error": item["error"]})
            ids.append(None)
        elif type(item["result"]) is int:
            ids.append(item["result"])
        else:
            raise RuntimeError("Missing note ID in AnkiConnect batch response.")
    return {"total": len(cards), "added": len(cards) - len(errors),
            "failed": len(errors), "note_ids": ids, "errors": errors}


@tool
def search_cards(query: str) -> list[dict]:
    """Search with Anki's query syntax and return matching note details."""
    ids = anki_request("findNotes", {"query": required(query, "Query")})
    notes = []
    for start in range(0, len(ids), 500):
        batch = anki_request("notesInfo", {"notes": ids[start:start + 500]})
        notes.extend(note for note in batch if note.get("noteId"))
    return notes


@tool
def update_card(note_id: int, front: str | None = None, back: str | None = None) -> str:
    """Update the supplied Front and/or Back fields of an Anki note."""
    fields = {name: required(value, name) for name, value in
              (("Front", front), ("Back", back)) if value is not None}
    if not fields:
        raise ValueError("Provide a front or back to update.")
    if not fields.keys() <= existing_note(note_id)["fields"].keys():
        raise ValueError("The note type lacks a requested field.")
    anki_request("updateNoteFields", {"note": {"id": note_id, "fields": fields}})
    return f"Updated note {note_id} successfully."


@tool
def delete_card(note_id: int, confirm: StrictBool = False) -> str:
    """Delete an Anki note and all its cards after explicit confirmation."""
    if not confirm:
        return "Deletion requires confirmation."
    existing_note(note_id)
    anki_request("deleteNotes", {"notes": [note_id]})
    return f"Deleted note {note_id}."


@tool
def find_similar_cards(deck: str, front: str, back: str, threshold: float = 0.85) -> list[dict]:
    """Rank potential duplicate notes in the selected deck by mean front/back cosine similarity."""
    if not 0 <= threshold <= 1:
        raise ValueError("Threshold must be between 0 and 1.")
    front = required(plain_text(front), "Front text")
    back = required(plain_text(back), "Back text")
    cards = []
    fronts = []
    backs = []
    for note in search_cards(f"did:{deck_id(deck)}"):
        fields = note["fields"]
        if "Front" not in fields or "Back" not in fields:
            continue
        raw_front, raw_back = fields["Front"]["value"], fields["Back"]["value"]
        front_text, back_text = plain_text(raw_front), plain_text(raw_back)
        if front_text and back_text:
            cards.append({"note_id": note["noteId"], "front": raw_front, "back": raw_back})
            fronts.append(front_text)
            backs.append(back_text)

    matches = []
    for card, front_score, back_score in zip(
        cards, calculate_similarities(front, fronts), calculate_similarities(back, backs), strict=True
    ):
        similarity = (front_score + back_score) / 2
        if similarity >= threshold:
            matches.append({**card, "front_similarity": front_score,
                            "back_similarity": back_score, "similarity": similarity})
    return sorted(matches, key=lambda card: card["similarity"], reverse=True)


if __name__ == "__main__":
    mcp.run()
