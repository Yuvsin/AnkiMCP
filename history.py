"""Local history for changes made through this server. Anki owns the collection."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3

if __package__:
    from .anki_client import anki_request
else:
    from anki_client import anki_request


@contextmanager
def database():
    path = Path(os.environ.get("ANKIMCP_HISTORY_PATH", Path.home() / ".ankimcp" / "history.sqlite3"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute("""
                CREATE TABLE IF NOT EXISTS operations (
                    id INTEGER PRIMARY KEY, profile TEXT NOT NULL, action TEXT NOT NULL,
                    created TEXT DEFAULT CURRENT_TIMESTAMP, updated TEXT DEFAULT CURRENT_TIMESTAMP,
                    status TEXT NOT NULL, data TEXT NOT NULL
                )
            """)
            yield db
    except (sqlite3.Error, OSError) as exc:
        raise RuntimeError(f"Cannot access local Anki MCP history at {path}: {exc}") from exc


def save(db, operation_id, status, data):
    db.execute("UPDATE operations SET status=?, data=?, updated=CURRENT_TIMESTAMP WHERE id=?",
               (status, json.dumps(data), operation_id))
    db.commit()


@contextmanager
def record(action, data):
    """Commit intent before contacting Anki. Leave interrupted operations visible."""
    with database() as db:
        profile = anki_request("getActiveProfile")
        cursor = db.execute("INSERT INTO operations (profile, action, status, data) VALUES (?, ?, ?, ?)",
                            (profile, action, "incomplete", json.dumps(data)))
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        if anki_request("getActiveProfile") != profile:
            raise RuntimeError("Anki profile changed. Check the active profile.")
        yield data
        if anki_request("getActiveProfile") != profile:
            raise RuntimeError("Anki profile changed during the operation. Check Anki.")
        if not data:
            db.execute("DELETE FROM operations WHERE id=?", (cursor.lastrowid,))
            db.commit()
        else:
            save(db, cursor.lastrowid, "permanent" if "permanent" in data else "applied", data)


def recent(limit, offset):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Use a limit of 1–100 and a nonnegative offset.")
    with database() as db:
        rows = db.execute("""
            SELECT id AS operation_id, action, created, updated, status, data
            FROM operations WHERE profile=? ORDER BY id DESC LIMIT ? OFFSET ?
        """, (anki_request("getActiveProfile"), limit, offset))
        results = []
        for row in rows:
            item = dict(row)
            data = json.loads(item.pop("data"))
            item["summary"] = data.get("summary", row["action"])
            results.append(item)
        return results


def card_states(ids):
    """Keep a content fingerprint instead of storing full field text for every move."""
    decks = anki_request("deckNamesAndIds")
    result = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        cards = anki_request("cardsInfo", {
            "cards": batch, "fields": ["cardId", "note", "modelName", "fields", "deckName", "queue"]
        })
        for card in cards:
            if not card or card.get("deckName") not in decks:
                raise ValueError("A card or deck is missing. Check Anki before continuing.")
            content = [card["modelName"], card["fields"]]
            result[str(card["cardId"])] = {
                "note": card["note"], "deck": card["deckName"], "deck_id": decks[card["deckName"]],
                "suspended": card["queue"] == -1,
                "content": field_digest(content),
            }
    if set(result) != {str(cid) for cid in ids}:
        raise ValueError("Some cards are missing. Check Anki before continuing.")
    return result


def added_notes(data, ids):
    if not ids:
        data.clear()
        return
    notes = []
    for start in range(0, len(ids), 500):
        notes.extend(anki_request("notesInfo", {"notes": ids[start:start + 500]}))
    if {n.get("noteId") for n in notes} != set(ids):
        raise RuntimeError("Cannot verify new notes. Check Anki and operation history.")
    cards = [cid for note in notes for cid in note["cards"]]
    after = card_states(cards)
    if not after or any(card["suspended"] for card in after.values()):
        raise RuntimeError("Unexpected new card state. Check Anki and operation history.")
    data.update(after=after, before={cid: dict(card, suspended=True) for cid, card in after.items()})


def suspend(action, ids, summary):
    before = {cid: card for cid, card in card_states(ids).items() if not card["suspended"]}
    if not before:
        return 0
    after = {cid: dict(card, suspended=True) for cid, card in before.items()}
    cards = list(map(int, before))
    with record(action, {"summary": summary, "before": before, "after": after}):
        if card_states(cards) != before:
            raise ValueError("Cards changed before suspension. Check Anki.")
        anki_request("suspend", {"cards": cards})
        if card_states(cards) != after:
            raise RuntimeError("Suspension could not be verified. Check Anki.")
    return len(cards)


@contextmanager
def moves(action, source, destinations):
    ids = [cid for group in destinations.values() for cid in group]
    before = card_states(ids)
    if any(card["deck"] != source for card in before.values()):
        raise ValueError("Source cards changed. Preview again.")
    data = {"summary": f"{len(ids)} cards from {source}", "before": before}
    with record(action, data):
        if card_states(ids) != before:
            raise ValueError("Source cards changed. Preview again.")
        yield
        after = card_states(ids)
        for deck, group in destinations.items():
            if any(after[str(cid)]["deck"] != deck or
                   after[str(cid)]["content"] != before[str(cid)]["content"] for cid in group):
                raise RuntimeError("Unable to verify card destinations. Check Anki.")
        data["after"] = after


def note_fields(note_id):
    notes = anki_request("notesInfo", {"notes": [note_id]})
    if not notes or notes[0].get("noteId") != note_id:
        raise ValueError("Note no longer exists.")
    return {key: field["value"] for key, field in notes[0]["fields"].items()}


def check_deck(data, redo):
    decks = anki_request("deckNamesAndIds")
    name = data["deck"]
    if redo:
        if any(d.casefold() == name.casefold() for d in decks):
            raise ValueError("Deck already exists.")
    elif (data["deck_id"] == 1 or decks.get(name) != data["deck_id"]
          or any(d.startswith(name + "::") for d in decks)
          or anki_request("findCards", {"query": f"did:{data['deck_id']}"})):
        raise ValueError("Only the original empty deck without subdecks can be removed.")


def merge_notes(ids, *, include_schedule=True):
    """Validate the note-to-card mapping before editing or suspending either card."""
    notes = {n.get("noteId"): n for n in anki_request("notesInfo", {"notes": ids})}
    if set(notes) != set(ids):
        raise ValueError("One of the notes no longer exists.")
    for note in notes.values():
        if (note["modelName"] != "Basic" or len(note["cards"]) != 1
                or set(note["fields"]) != {"Front", "Back"}):
            raise ValueError("Merging requires two Basic notes with one card each.")
    cards = [notes[nid]["cards"][0] for nid in ids]
    details = anki_request("cardsInfo", {
        "cards": cards, "fields": ["cardId", "note", "deckName", "queue", "reps", "lapses", "interval"]
    })
    by_id = {c.get("cardId"): c for c in details}
    decks = anki_request("deckNamesAndIds")
    result = []
    for nid, cid in zip(ids, cards, strict=True):
        card = by_id.get(cid)
        if not card or card["note"] != nid or card["deckName"] not in decks:
            raise ValueError("Card membership changed. Check Anki.")
        if card["queue"] < -1:
            raise ValueError("Unbury the cards before merging.")
        fields = notes[nid]["fields"]
        item = {
            "note_id": nid, "card_id": cid, "deck": card["deckName"], "deck_id": decks[card["deckName"]],
            "front": fields["Front"]["value"], "back": fields["Back"]["value"],
            "suspended": card["queue"] == -1,
        }
        if include_schedule:
            item["schedule"] = {key: card[key] for key in ("reps", "lapses", "interval")}
        result.append(item)
    return result


def merge_cards(originals, proposed):
    ids = [item["note_id"] for item in originals]
    before = [{k: v for k, v in item.items() if k != "schedule"} for item in originals]
    after = [dict(before[0], **proposed), dict(before[1], suspended=True)]
    data = {"summary": f"Keep note {ids[0]} and suspend note {ids[1]}",
            "merged_notes": ids, "before": before, "after": after}
    if merge_notes(ids) != originals:
        raise ValueError("Card merge preview is stale. Preview again.")
    with record("merge_cards", data):
        apply_merge(ids, before, after)


def apply_merge(ids, current, target):
    if merge_notes(ids, include_schedule=False) != current:
        raise ValueError("Cards changed. Check both notes before continuing.")
    fields = {"Front": target[0]["front"], "Back": target[0]["back"]}
    intermediate = [target[0], current[1]]
    try:
        if current[0] != target[0]:
            apply_edit(ids[0], fields, field_digest(fields))
        if merge_notes(ids, include_schedule=False) != intermediate:
            raise RuntimeError("Card state changed during the merge.")
        action = "suspend" if target[1]["suspended"] else "unsuspend"
        anki_request(action, {"cards": [target[1]["card_id"]]})
        if merge_notes(ids, include_schedule=False) != target:
            raise RuntimeError("Could not verify both cards.")
    except (ValueError, RuntimeError) as exc:
        # Restore the first note only if the second write definitely did not apply.
        actual = merge_notes(ids, include_schedule=False)
        if actual == target:
            return
        if actual == intermediate and intermediate != current:
            original = {"Front": current[0]["front"], "Back": current[0]["back"]}
            apply_edit(ids[0], original, field_digest(original))
        raise RuntimeError(f"Merge interrupted. Check notes {ids} before retrying. {exc}") from exc


def preview_change(data, redo):
    if "deck" in data:
        check_deck(data, redo)
        return {"change": "Recreate empty deck" if redo else "Remove empty deck"}

    current = data["before" if redo else "after"]
    target = data["after" if redo else "before"]
    if "merged_notes" in data:
        if merge_notes(data["merged_notes"], include_schedule=False) != current:
            raise ValueError("One of the merged notes changed. Check both cards.")
        return {"current": current, "target": target}
    if "note_id" in data:
        if field_digest(note_fields(data["note_id"])) != data["before_hash" if redo else "after_hash"]:
            raise ValueError("Note has changed since this operation. Refusing to overwrite edits.")
        return {"note_id": data["note_id"], "current": current, "target": target}

    if card_states(list(map(int, current))) != current:
        raise ValueError("Card content, deck or suspension changed. Check Anki before continuing.")
    decks = anki_request("deckNamesAndIds")
    if any(decks.get(c["deck"]) != c["deck_id"] for c in target.values()):
        raise ValueError("A destination deck was removed or replaced.")
    return {"changes": [
        {"card_id": int(cid), "note_id": card["note"], "from_deck": current[cid]["deck"],
         "to_deck": card["deck"], "suspended": card["suspended"]}
        for cid, card in target.items()
    ]}


def field_digest(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def edit(note_id, before, fields):
    after = before | fields
    data = {
        "summary": f"Note {note_id}", "note_id": note_id,
        "before": {key: before[key] for key in fields}, "after": fields,
        "before_hash": field_digest(before), "after_hash": field_digest(after),
    }
    with record("update_card", data):
        if note_fields(note_id) != before:
            raise ValueError("Note changed before editing. Check Anki.")
        apply_edit(note_id, fields, data["after_hash"])


def apply_edit(note_id, fields, expected):
    anki_request("updateNoteFields", {"note": {"id": note_id, "fields": fields}})
    if field_digest(note_fields(note_id)) != expected:
        raise RuntimeError("Edit could not be verified. Check Anki before retrying.")


def apply_change(action, data, redo, profile):
    if action == "merge_cards":
        apply_merge(data["merged_notes"], data["before" if redo else "after"],
                    data["after" if redo else "before"])
        return
    if "deck" in data:
        check_deck(data, redo)
        if redo:
            data["deck_id"] = anki_request("createDeck", {"deck": data["deck"]})
        else:
            anki_request("deleteDecks", {"decks": [data["deck"]], "cardsToo": True})
        if anki_request("deckNamesAndIds").get(data["deck"]) != (data["deck_id"] if redo else None):
            raise RuntimeError("Deck change could not be verified.")
        return

    target = data["after" if redo else "before"]
    if "note_id" in data:
        apply_edit(data["note_id"], target, data["after_hash" if redo else "before_hash"])
        return

    ids = list(map(int, target))
    if action in ("merge_decks", "organize_deck"):
        groups = {}
        for cid, card in target.items():
            groups.setdefault(card["deck"], []).append(int(cid))
        for destination, cards in groups.items():
            if anki_request("getActiveProfile") != profile:
                raise RuntimeError("Anki profile changed during the move.")
            anki_request("changeDeck", {"cards": cards, "deck": destination})
    else:
        method = "suspend" if next(iter(target.values()))["suspended"] else "unsuspend"
        anki_request(method, {"cards": ids})
    if card_states(ids) != target:
        raise RuntimeError("Card changes could not be verified. Check Anki before retrying.")


def replay(operation_id, *, redo=False, preview=False):
    if operation_id <= 0:
        raise ValueError("Use a positive operation ID.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = anki_request("getActiveProfile")
        row = db.execute("SELECT * FROM operations WHERE id=? AND profile=?", (operation_id, profile)).fetchone()
        if not row:
            raise ValueError("Operation not found for this Anki profile.")
        expected = "undone" if redo else "applied"
        if row["status"] != expected:
            raise ValueError(f"Operation is {row['status']}. Expected {expected}.")
        data = json.loads(row["data"])
        result = {"operation_id": operation_id, "action": row["action"], "summary": data["summary"]}
        result.update(preview_change(data, redo))
        if preview:
            return result

        # SQLite and Anki cannot commit atomically. Persist intent before the first write.
        save(db, operation_id, "incomplete", data)
        db.execute("BEGIN IMMEDIATE")
        if anki_request("getActiveProfile") != profile:
            raise ValueError("Profile changed. Check Anki before continuing.")
        preview_change(data, redo)
        apply_change(row["action"], data, redo, profile)
        result["status"] = "applied" if redo else "undone"
        save(db, operation_id, result["status"], data)
        return result
