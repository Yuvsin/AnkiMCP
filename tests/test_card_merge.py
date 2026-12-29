from unittest.mock import patch

import history
import server
from tests.fixtures import DeckFixture, card


class CardMergeTests(DeckFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(server.card_merge_plans, clear=True))
        self.cards = {1: card(1, 10, "Source"), 2: card(2, 20, "Destination")}
        for item in self.cards.values():
            item.update(reps=3, interval=2, lapses=0)

    def respond(self, action, params=None):
        if action == "notesInfo":
            notes = []
            for nid in params["notes"]:
                related = [c for c in self.cards.values() if c["note"] == nid]
                if related:
                    notes.append({"noteId": nid, "modelName": related[0]["modelName"],
                                  "cards": [c["cardId"] for c in related], "fields": related[0]["fields"]})
            return notes
        if action == "updateNoteFields":
            note = params["note"]
            for key, value in note["fields"].items():
                self.cards[1]["fields"][key]["value"] = value
            return None
        if action in ("suspend", "unsuspend"):
            self.cards[2]["queue"] = -1 if action == "suspend" else 0
            return True
        return super().respond(action, params)

    def preview(self):
        return server.preview_card_merge(10, 20, "New question", "Combined answer")["preview_token"]

    def test_validation(self):
        for args in [(10, 10, "Q", "A"), (10, 20, "<br>", "A"), (10, 99, "Q", "A")]:
            with self.assertRaises(ValueError):
                server.preview_card_merge(*args)
        self.cards[2]["queue"] = -1
        with self.assertRaisesRegex(ValueError, "active"):
            self.preview()
        self.cards[3] = card(3, 10, "Source")
        with self.assertRaisesRegex(ValueError, "one card"):
            self.preview()

    def test_stale_or_unapproved(self):
        token = self.preview()
        with self.assertRaises(ValueError):
            server.merge_cards(token)
        self.cards[2]["deckName"] = "Source"
        with self.assertRaisesRegex(ValueError, "stale"):
            server.merge_cards(token, True)
        self.assertEqual(server.get_operation_history(), [])

    def test_both_notes_protected_and_token_consumed(self):
        token = self.preview()
        server.merge_cards(token, True)
        with self.assertRaisesRegex(ValueError, "expired"):
            server.merge_cards(token, True)
        self.cards[2]["fields"]["Front"]["value"] = "Manual edit"
        with self.assertRaisesRegex(ValueError, "changed"):
            server.undo_operation(server.get_operation_history()[0]["operation_id"], True)
        self.assertEqual(history.note_fields(10)["Back"], "Combined answer")

    def test_failed_suspension_restores_edit(self):
        def fail(action, params=None):
            if action == "suspend":
                raise RuntimeError("failed")
            return self.respond(action, params)

        self.request.side_effect = fail
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            server.merge_cards(self.preview(), True)
        self.assertEqual(history.note_fields(10), {"Front": "Q", "Back": "A"})
        self.assertEqual(server.get_operation_history()[0]["status"], "incomplete")
