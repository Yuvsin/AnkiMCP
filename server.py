from collections import OrderedDict
from functools import wraps
import hashlib
import json
from threading import Lock
import unicodedata
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, StrictBool, StrictInt

if __package__:
    from . import history, study
    from .anki_client import anki_request
    from .semantic_client import (
        calculate_similarities, closest_matches, duplicate_pairs, field_texts, plain_text, topic_groups,
    )
else:
    import history
    import study
    from anki_client import anki_request
    from semantic_client import (
        calculate_similarities, closest_matches, duplicate_pairs, field_texts, plain_text, topic_groups,
    )


class Flashcard(BaseModel):
    front: str
    back: str


class TopicSelection(BaseModel, extra="forbid"):
    group_id: StrictInt
    name: str


mcp = MCPServer("Anki MCP")
move_lock = Lock()
# Keep only snapshot hashes and card IDs for the last few previews in this server.
organization_plans = OrderedDict()
card_merge_plans = OrderedDict()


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
    required(name, "Deck")
    decks = anki_request("deckNamesAndIds")
    if name in decks:
        return decks[name]
    with history.record("create_deck", {"summary": name}) as data:
        did = anki_request("createDeck", {"deck": name})
        if did in decks.values():
            data.clear()
        else:
            data.update(deck=name, deck_id=did)
        return did


@tool
def delete_deck(deck: str, confirm: StrictBool = False, permanent: StrictBool = False) -> str:
    """Suspend cards in the deck and subdecks. Only use permanent=true for explicitly
    requested irreversible deletion of the deck tree and cards.
    """
    if not confirm:
        return "Deletion canceled: No confirmation."
    if deck_id(deck) == 1:
        raise ValueError("The default deck cannot be deleted.")
    if not permanent:
        decks = anki_request("deckNamesAndIds")
        ids = []
        for name, did in decks.items():
            if name == deck or name.startswith(deck + "::"):
                ids.extend(anki_request("findCards", {"query": f"did:{did}"}))
        count = history.suspend("delete_deck", ids, deck)
        return f"Suspended {count} cards. Decks retained for recovery."
    with history.record("delete_deck", {"summary": deck, "permanent": True}):
        anki_request("deleteDecks", {"decks": [deck], "cardsToo": True})
    return f"Deleted deck: {deck}"


@tool
def add_card(deck: str, front: str, back: str) -> int:
    """Add a Basic note to an existing deck and return its note ID."""
    note = basic_note(deck, front, back)
    deck_id(deck)
    with history.record("add_card", {"summary": deck}) as data:
        nid = anki_request("addNote", {"note": note})
        history.added_notes(data, [nid])
        data["summary"] = f"Note {nid} in {deck}"
        return nid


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
    with history.record("add_cards", {"summary": deck}) as data:
        results = anki_request("multi", {"actions": actions})
        result = batch_results(results, len(cards))
        added = [nid for nid in result["note_ids"] if nid is not None]
        data["summary"] = f"{len(added)} notes in {deck}"
        history.added_notes(data, added)
        return result


def batch_results(results, total):
    if not isinstance(results, list) or len(results) != total:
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
    return {"total": total, "added": total - len(errors),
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
    note = existing_note(note_id)
    if not fields.keys() <= note["fields"].keys():
        raise ValueError("The note type lacks a requested field.")
    before = {key: field["value"] for key, field in note["fields"].items()}
    fields = {key: value for key, value in fields.items() if value != before[key]}
    if not fields:
        return f"Note {note_id} is already up to date."
    history.edit(note_id, before, fields)
    return f"Updated note {note_id} successfully."


@tool
def delete_card(note_id: int, confirm: StrictBool = False, permanent: StrictBool = False) -> str:
    """Suspend all cards of a note. Only use permanent=true for explicitly requested
    irreversible deletion of the note and all its cards.
    """
    if not confirm:
        return "Deletion requires confirmation."
    note = existing_note(note_id)
    if not permanent:
        count = history.suspend("delete_card", note["cards"], f"Note {note_id}")
        return f"Suspended {count} cards for note {note_id}."
    with history.record("delete_card", {"summary": f"Note {note_id}", "permanent": True}):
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
        pair = field_texts(fields)
        if pair is None:
            continue
        cards.append({"note_id": note["noteId"], "front": fields["Front"]["value"],
                      "back": fields["Back"]["value"]})
        fronts.append(pair[0])
        backs.append(pair[1])

    matches = []
    for card, front_score, back_score in zip(
        cards, calculate_similarities(front, fronts), calculate_similarities(back, backs), strict=True
    ):
        similarity = (front_score + back_score) / 2
        if similarity >= threshold:
            matches.append({**card, "front_similarity": front_score,
                            "back_similarity": back_score, "similarity": similarity})
    return sorted(matches, key=lambda card: card["similarity"], reverse=True)


def deck_notes(deck: str, did: int, *, active_only: bool = False) -> dict:
    """Group only cards physically in this deck by note, excluding siblings elsewhere."""
    config = anki_request("getDeckConfig", {"deck": deck})
    if not config or config.get("dyn"):
        raise ValueError("Choose a regular deck for this operation.")
    ids = sorted(anki_request("findCards", {"query": f"did:{did}"}))
    notes = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        cards = anki_request("cardsInfo", {
            "cards": batch, "fields": ["cardId", "deckName", "note", "modelName", "fields", "queue"]
        })
        if sorted(card.get("cardId", 0) for card in cards) != batch:
            raise RuntimeError("Incomplete card details. Run the preview again.")
        for card in sorted(cards, key=lambda c: c["cardId"]):
            if card["deckName"] != deck:
                raise RuntimeError("Deck membership changed. Run the preview again.")
            if active_only and card["queue"] < 0:
                continue
            note = notes.setdefault(card["note"], {
                "card_ids": [], "model": card["modelName"], "fields": card["fields"]
            })
            note["card_ids"].append(card["cardId"])
    return notes


def merge_snapshot(source: str, destination: str) -> tuple[dict, dict, str]:
    source_id, destination_id = deck_id(source), deck_id(destination)
    if source_id == destination_id:
        raise ValueError("Choose two different decks.")
    profile = anki_request("getActiveProfile")
    targets = deck_notes(destination, destination_id)
    sources = deck_notes(source, source_id)
    state = [profile, source, source_id, sources, destination, destination_id, targets]
    token = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return sources, targets, token


def comparable_notes(notes: dict) -> dict:
    pairs = {}
    for note_id, note in notes.items():
        pair = field_texts(note["fields"])
        if pair:
            pairs[note_id] = pair
    return pairs


@tool
def find_deck_duplicates(deck: str, threshold: float = 0.85, limit: StrictInt = 20) -> list[dict]:
    """Rank potential duplicate pairs within one deck. Exclude suspended and buried cards.
    Review each pair before proposing combined text with preview_card_merge.
    """
    if not 0 <= threshold <= 1 or not 1 <= limit <= 100:
        raise ValueError("Use a threshold from 0 to 1 and a limit from 1 to 100.")
    notes = deck_notes(deck, deck_id(deck), active_only=True)
    pairs = comparable_notes(notes)
    results = duplicate_pairs(pairs, threshold, limit)
    for match in results:
        match["notes"] = [{"note_id": nid, "front": pairs[nid][0], "back": pairs[nid][1]}
                          for nid in match["note_ids"]]
    return results


@tool
def preview_card_merge(keep_note_id: StrictInt, suspend_note_id: StrictInt,
                       front: str, back: str) -> dict[str, object]:
    """Preview two single-card Basic notes and your proposed combined Front and Back.
    Show both originals, the draft and any lost details. Ask for explicit approval.
    """
    if min(keep_note_id, suspend_note_id) <= 0 or keep_note_id == suspend_note_id:
        raise ValueError("Choose two different positive note IDs.")
    required(plain_text(front), "Front text")
    required(plain_text(back), "Back text")
    profile = anki_request("getActiveProfile")
    originals = history.merge_notes([keep_note_id, suspend_note_id])
    if any(note["suspended"] for note in originals):
        raise ValueError("Choose two active cards.")
    proposed = {"front": front, "back": back}
    token = uuid4().hex
    with move_lock:
        card_merge_plans[token] = (profile, originals, proposed)
        if len(card_merge_plans) > 8:
            card_merge_plans.popitem(last=False)
    most_studied = max(originals, key=lambda note: note["schedule"]["reps"])
    return {"preview_token": token, "keep": originals[0], "suspend": originals[1],
            "proposed": proposed, "most_studied_note_id": most_studied["note_id"],
            "history": "Each card keeps its own scheduling and review history."}


@tool
def merge_cards(preview_token: str, confirm: StrictBool = False) -> dict[str, object]:
    """After approval, apply the exact previewed text and suspend the second card. Reversible."""
    if confirm is not True:
        raise ValueError("Explicit confirmation is required to merge cards.")
    with move_lock:
        if preview_token not in card_merge_plans:
            raise ValueError("Unknown or expired preview. Preview the card merge again.")
        profile, originals, proposed = card_merge_plans.pop(preview_token)
        if anki_request("getActiveProfile") != profile:
            raise ValueError("Profile changed. Preview the card merge again.")
        history.merge_cards(originals, proposed)
    return {"kept_note_id": originals[0]["note_id"], "suspended_card_id": originals[1]["card_id"]}


@tool
def preview_deck_merge(source_deck: str, destination_deck: str,
                       threshold: float = 0.85) -> dict[str, object]:
    """Preview one exact deck against another without edits. Review matches and unchecked notes."""
    if not 0 <= threshold <= 1:
        raise ValueError("Threshold must be between 0 and 1.")
    sources, targets, token = merge_snapshot(source_deck, destination_deck)
    target_pairs = comparable_notes(targets)
    source_pairs = comparable_notes(sources)
    for shared in sources.keys() & targets.keys():
        source_pairs.pop(shared, None)
    matches = closest_matches(source_pairs, target_pairs, threshold)
    counts = {"ready": 0, "potential_duplicate": 0, "shared_note": 0, "unchecked": 0}
    entries = []
    for note_id, note in sources.items():
        entry = {"note_id": note_id, **note}
        if note_id in targets:
            status = "shared_note"
            entry["destination_card_ids"] = targets[note_id]["card_ids"]
        elif note_id in matches:
            status = "potential_duplicate"
            match = matches[note_id]
            entry["match"] = {**match, **targets[match["note_id"]]}
        elif note_id not in source_pairs or len(target_pairs) != len(targets):
            status = "unchecked"
        else:
            status = "ready"
        counts[status] += len(note["card_ids"])
        entries.append({**entry, "status": status})
    return {
        "source_deck": source_deck, "destination_deck": destination_deck,
        "preview_token": token, "threshold": threshold, "card_counts": counts,
        "notes": entries, "unchecked_destination_note_ids": sorted(targets.keys() - target_pairs.keys()),
    }


@tool
def merge_decks(source_deck: str, destination_deck: str, preview_token: str,
                card_ids: list[StrictInt], confirm: StrictBool = False) -> dict[str, object]:
    """Move only user-approved source card IDs from a current preview. Require explicit
    confirmation, including specific approval for any flagged or unchecked cards.
    Keep both decks and all unselected cards.
    """
    if confirm is not True:
        raise ValueError("Explicit confirmation is required to move cards.")
    required(preview_token, "Preview token")
    if not card_ids or any(type(cid) is not int or cid <= 0 for cid in card_ids):
        raise ValueError("Provide a nonempty list of positive card IDs.")
    selected = set(card_ids)
    if len(selected) != len(card_ids):
        raise ValueError("Each card ID must appear only once.")

    with move_lock:
        sources, _, token = merge_snapshot(source_deck, destination_deck)
        if token != preview_token:
            raise ValueError("Preview is stale or invalid. Preview both decks again.")
        available = {cid for note in sources.values() for cid in note["card_ids"]}
        if not selected <= available:
            raise ValueError("Every approved card must belong to the exact source deck.")
        # A timeout or partial failure can still leave cards moved. Never retry blindly.
        try:
            with history.moves("merge_decks", source_deck, {destination_deck: card_ids}):
                anki_request("changeDeck", {"cards": card_ids, "deck": destination_deck})
                verify_card_deck(card_ids, destination_deck)
        except RuntimeError as exc:
            raise RuntimeError(f"Move outcome uncertain. Preview again before retrying. {exc}") from exc
    return {"source_deck": source_deck, "destination_deck": destination_deck,
            "moved": len(card_ids), "moved_card_ids": card_ids, "skipped": len(available - selected)}


def organization_snapshot(deck: str) -> tuple[dict, dict, str, str, int]:
    required(deck, "Deck")
    profile = anki_request("getActiveProfile")
    decks = anki_request("deckNamesAndIds")
    if deck not in decks:
        raise ValueError(f"Deck does not exist: {deck}")
    children = {name: did for name, did in decks.items() if name.startswith(deck + "::")}
    notes = deck_notes(deck, decks[deck])
    state = [profile, deck, decks[deck], children, notes]
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return notes, children, fingerprint, profile, decks[deck]


@tool
def preview_deck_organization(deck: str, threshold: float = 0.45) -> dict[str, object]:
    """Group direct cards by topic without editing Anki. Suggest a short subdeck name
    for each group from its notes and show the proposed groups for user approval.
    Higher thresholds produce tighter groups. Leave ungrouped notes in place.
    """
    if not 0 <= threshold < 1:
        raise ValueError("Topic threshold must be at least 0 and less than 1.")
    notes, children, fingerprint, _, _ = organization_snapshot(deck)
    pairs = comparable_notes(notes)
    groups = []
    grouped = set()
    for index, members in enumerate(topic_groups(pairs, threshold), start=1):
        grouped.update(members)
        groups.append({
            "group_id": index,
            "card_ids": [cid for nid in members for cid in notes[nid]["card_ids"]],
            "notes": [{"note_id": nid, "front": pairs[nid][0], "back": pairs[nid][1]}
                      for nid in members],
        })
    ungrouped = [
        {"note_id": nid, "card_ids": note["card_ids"],
         "reason": "isolated" if nid in pairs else "missing_front_or_back_text"}
        for nid, note in notes.items() if nid not in grouped
    ]
    token = uuid4().hex
    if groups:
        plans = {group["group_id"]: tuple(group["card_ids"]) for group in groups}
        with move_lock:
            organization_plans[token] = (fingerprint, plans)
            if len(organization_plans) > 8:
                organization_plans.popitem(last=False)
    return {
        "deck": deck, "threshold": threshold, "preview_token": token if groups else None,
        "existing_subdecks": sorted(children), "groups": groups, "ungrouped": ungrouped,
        "grouped_cards": sum(len(group["card_ids"]) for group in groups),
        "ungrouped_cards": sum(len(note["card_ids"]) for note in ungrouped),
    }


def verify_card_deck(ids: list[int], deck: str):
    locations = anki_request("getDecks", {"cards": ids})
    if not isinstance(locations, dict) or set(locations.get(deck, [])) != set(ids):
        raise RuntimeError(f"Could not verify all selected cards in {deck}.")


def organization_moves(deck: str, selections: list[TopicSelection], plans: dict,
                       children: dict) -> dict[str, list[int]]:
    """Validate every selection before creating the first subdeck."""
    used_names = {unicodedata.normalize("NFC", name).casefold() for name in children}
    moves = {}
    selected = set()
    for selection in selections:
        name = required(selection.name, "Subdeck name")
        if name != name.strip() or not name.isprintable() or ':' in name or '"' in name:
            raise ValueError("Use a single subdeck name without colons, quotes or surrounding spaces.")
        destination = deck + "::" + unicodedata.normalize("NFC", name)
        if destination.casefold() in used_names:
            raise ValueError(f"Choose a unique new subdeck name: {destination}")
        if selection.group_id not in plans or selection.group_id in selected:
            raise ValueError("Select each group at most once using its preview group ID.")
        selected.add(selection.group_id)
        used_names.add(destination.casefold())
        moves[destination] = list(plans[selection.group_id])
    return moves


@tool
def organize_deck(deck: str, preview_token: str, groups: list[TopicSelection],
                  confirm: StrictBool = False) -> dict[str, object]:
    """After explicit approval, move each selected preview group into a new child deck.
    Supply group_id and the approved short name for each group. Omit groups to leave in place.
    """
    if confirm is not True:
        raise ValueError("Explicit confirmation is required to organize a deck.")
    if not groups:
        raise ValueError("Select at least one preview group.")
    with move_lock:
        if preview_token not in organization_plans:
            raise ValueError("Unknown or expired preview. Preview the deck again.")
        expected, plans = organization_plans[preview_token]
        notes, children, fingerprint, profile, did = organization_snapshot(deck)
        if fingerprint != expected:
            raise ValueError("Preview is stale. Preview the deck again.")
        moves = organization_moves(deck, groups, plans, children)
        del organization_plans[preview_token]
        with history.moves("organize_deck", deck, moves):
            apply_organization(deck, moves, profile, did)
    moved = sum(len(ids) for ids in moves.values())
    total = sum(len(note["card_ids"]) for note in notes.values())
    return {"deck": deck, "moved": moved, "skipped": total - moved, "subdecks": moves}


def apply_organization(deck, moves, profile, did):
    completed = []
    for destination, ids in moves.items():
        try:
            decks = anki_request("deckNamesAndIds")
            if anki_request("getActiveProfile") != profile or decks.get(deck) != did:
                raise RuntimeError("Source deck or profile changed.")
            if destination.casefold() in {name.casefold() for name in decks}:
                raise RuntimeError("The proposed subdeck already exists.")
            new_id = anki_request("createDeck", {"deck": destination})
            if new_id in decks.values() or deck_id(destination) != new_id:
                raise RuntimeError("Could not verify the new subdeck.")
            verify_card_deck(ids, deck)
            anki_request("changeDeck", {"cards": ids, "deck": destination})
            verify_card_deck(ids, destination)
        except (ValueError, RuntimeError) as exc:
            raise RuntimeError(
                f"Stopped at {destination}. Verified subdecks: {completed}. "
                f"Check for partial changes and preview again. {exc}"
            ) from exc
        completed.append(destination)


@tool
def get_study_statistics(deck: str, days: StrictInt = 30) -> dict[str, object]:
    """Summarize graded attempts and time for current direct cards. Retention uses review-stage
    answers only, counting Hard, Good and Easy as recalled. Missing rates mean no observations.
    """
    ids = anki_request("findCards", {"query": f"did:{deck_id(deck)}"})
    reviews = study.reviews_for(ids, days)
    return {"deck": deck, "days": days, **study.summarize(reviews, ids)}


@tool
def find_difficult_cards(deck: str, days: StrictInt = 30, min_attempts: StrictInt = 3,
                         limit: StrictInt = 10) -> list[dict]:
    """Rank cards with Again or Hard answers by Again rate, misses, then Hard rate."""
    if min_attempts < 1 or not 1 <= limit <= 100:
        raise ValueError("Use a positive minimum and a limit from 1 to 100.")
    notes = deck_notes(deck, deck_id(deck))
    ids = [cid for note in notes.values() for cid in note["card_ids"]]
    reviews = study.reviews_for(ids, days)
    results = []
    for nid, note in notes.items():
        for cid in note["card_ids"]:
            if len(reviews[cid]) < min_attempts:
                continue
            metrics = study.summarize(reviews, [cid])
            if metrics["again"] or metrics["hard"]:
                results.append({"note_id": nid, "card_id": cid, "fields": note["fields"], **metrics})
    return sorted(results, key=study.weakness_order)[:limit]


@tool
def analyze_topic_performance(deck: str, days: StrictInt = 30,
                              threshold: float = 0.45) -> dict[str, object]:
    """Cluster direct notes by topic and rank groups by Again rate. Use example fronts
    to name topics. Check attempt counts before drawing conclusions about weak areas.
    """
    if not 0 <= threshold < 1:
        raise ValueError("Topic threshold must be at least 0 and less than 1.")
    notes = deck_notes(deck, deck_id(deck))
    ids = [cid for note in notes.values() for cid in note["card_ids"]]
    reviews = study.reviews_for(ids, days)
    pairs = comparable_notes(notes)
    topics = []
    grouped = set()
    for members in topic_groups(pairs, threshold):
        cards = [cid for nid in members for cid in notes[nid]["card_ids"]]
        grouped.update(cards)
        topics.append({"note_ids": members, "example_fronts": [pairs[n][0] for n in members[:3]],
                       **study.summarize(reviews, cards)})
    return {
        "deck": deck, "days": days, "threshold": threshold,
        "topics": sorted(topics, key=study.weakness_order),
        "ungrouped": study.summarize(reviews, [cid for cid in ids if cid not in grouped]),
    }


@tool
def get_operation_history(limit: StrictInt = 20, offset: StrictInt = 0) -> list[dict]:
    """List this profile's MCP changes, newest first, including operation IDs and status."""
    return history.recent(limit, offset)


@tool
def preview_undo(operation_id: StrictInt, redo: StrictBool = False) -> dict[str, object]:
    """Check conflicts and preview undo (or redo=true) without modifying Anki."""
    return history.replay(operation_id, redo=redo, preview=True)


@tool
def undo_operation(operation_id: StrictInt, confirm: StrictBool = False) -> dict[str, object]:
    """Reverse one applied operation after explicit approval. Undoing additions suspends cards."""
    if confirm is not True:
        raise ValueError("Explicit confirmation is required to undo an operation.")
    with move_lock:
        return history.replay(operation_id)


@tool
def redo_operation(operation_id: StrictInt, confirm: StrictBool = False) -> dict[str, object]:
    """Reapply one undone operation after explicit approval."""
    if confirm is not True:
        raise ValueError("Explicit confirmation is required to redo an operation.")
    with move_lock:
        return history.replay(operation_id, redo=True)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
