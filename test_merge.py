import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server


def card(cid, nid, deck, front="Q"):
    return {"cardId": cid, "note": nid, "deckName": deck, "modelName": "Basic", "queue": 0,
            "fields": {"Front": {"value": front}, "Back": {"value": "A"}}}


class DeckFixture(unittest.TestCase):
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


class MergeTests(DeckFixture):
    def preview(self):
        return server.preview_deck_merge("Source", "Destination")

    def test_empty_destination_and_grouped_cards(self):
        result = self.preview()
        self.assertEqual(result["card_counts"]["ready"], 2)
        self.assertEqual(result["notes"][0]["card_ids"], [1, 2])
        self.assertEqual(result["notes"][1]["status"], "unchecked")
        self.cards.clear()
        self.assertEqual(self.preview()["notes"], [])

    def test_shared_note_and_unchecked_destination(self):
        self.cards[5] = card(5, 30, "Destination", "<img>")
        self.assertEqual(self.preview()["card_counts"]["unchecked"], 3)
        self.cards[6] = card(6, 10, "Destination")
        result = self.preview()
        self.assertEqual(result["card_counts"]["shared_note"], 2)
        self.assertEqual(result["unchecked_destination_note_ids"], [30])
        self.assertEqual(result["notes"][0]["destination_card_ids"], [6])

    def test_invalid_preview(self):
        for source, target, threshold in [("Source", "Source", 0), ("", "Destination", 1),
                                          ("Source", "missing", 1), ("Source", "Destination", -1)]:
            with self.assertRaises(ValueError):
                server.preview_deck_merge(source, target, threshold)

    def move(self, token, ids):
        return server.merge_decks("Source", "Destination", token, ids, confirm=True)

    def test_move_only_approved_ids(self):
        token = self.preview()["preview_token"]
        for ids in ([], [0], [True], [1, 1], [1, 3], [10]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.move(token, ids)
        self.assertFalse(any(c.args[0] == "changeDeck" for c in self.request.call_args_list))
        result = self.move(token, [1, 4])
        self.assertEqual(result["moved_card_ids"], [1, 4])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(self.cards[2]["deckName"], "Source")
        self.assertEqual(self.cards[3]["deckName"], "Source::Child")

    def test_changed_deck_profile_or_destination(self):
        token = self.preview()["preview_token"]
        self.profile = "Other"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.move(token, [1])
        self.profile = "Test"
        self.decks["Destination"] = 14
        with self.assertRaisesRegex(ValueError, "stale"):
            self.move(token, [1])
        self.decks["Destination"] = 12
        self.cards[5] = card(5, 30, "Destination")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.move(token, [1])
        self.assertEqual(self.cards[1]["deckName"], "Source")

    def test_partial_move_is_not_reported_as_success(self):
        token = self.preview()["preview_token"]

        def partial(action, params=None):
            if action == "changeDeck":
                params = {**params, "cards": params["cards"][:1]}
            return self.respond(action, params)

        self.request.side_effect = partial
        with self.assertRaisesRegex(RuntimeError, "Preview again"):
            self.move(token, [1, 2])
        self.assertEqual(self.cards[2]["deckName"], "Source")
