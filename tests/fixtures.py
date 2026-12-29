import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def card(cid, nid, deck, front="Q"):
    return {"cardId": cid, "note": nid, "deckName": deck, "modelName": "Basic", "queue": 0,
            "fields": {"Front": {"value": front}, "Back": {"value": "A"}}}


class DeckFixture(unittest.TestCase):
    """Give each test simulated decks and a fresh, temporary SQLite history file."""

    def setUp(self):
        self.cards = {1: card(1, 10, "Source"), 2: card(2, 10, "Source"),
                      3: card(3, 10, "Source::Child"), 4: card(4, 20, "Source", "<br>")}
        self.decks = {"Source": 11, "Destination": 12, "Source::Child": 13}
        self.profile = "Test"
        self.request = self.enterContext(patch("server.anki_request", side_effect=self.respond))
        self.enterContext(patch("history.anki_request", self.request))
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"ANKIMCP_HISTORY_PATH": str(Path(tmp) / "history.sqlite3")}))

    def respond(self, action, params=None):
        if action == "deckNamesAndIds":
            return self.decks.copy()
        if action == "createDeck":
            did = max(self.decks.values()) + 1
            self.decks[params["deck"]] = did
            return did
        if action == "getActiveProfile":
            return self.profile
        if action == "getDeckConfig":
            return {"dyn": False}
        if action == "findCards":
            return [cid for cid, c in self.cards.items()
                    if params["query"] == f"did:{self.decks[c['deckName']]}"]
        if action == "cardsInfo":
            return [self.cards[cid] for cid in params["cards"]]
        if action == "changeDeck":
            for cid in params["cards"]:
                self.cards[cid]["deckName"] = params["deck"]
            return None
        if action == "getDecks":
            locations = {}
            for cid in params["cards"]:
                locations.setdefault(self.cards[cid]["deckName"], []).append(cid)
            return locations
        self.fail(f"Unexpected action: {action}")
