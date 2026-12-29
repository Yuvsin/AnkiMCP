import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import history
import server
from tests.fixtures import DeckFixture


class HistoryTests(DeckFixture):
    def merge(self):
        preview = server.preview_deck_merge("Source", "Destination")
        server.merge_decks("Source", "Destination", preview["preview_token"], [1, 2], confirm=True)
        return server.get_operation_history()[0]["operation_id"]

    def test_persistent_and_profile_scoped(self):
        oid = self.merge()
        code = (
            "import history; history.anki_request = lambda action: 'Test'; "
            "print(history.recent(1, 0)[0]['operation_id'])"
        )
        output = subprocess.check_output([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(int(output), oid)
        self.profile = "Other"
        self.assertEqual(server.get_operation_history(), [])
        with self.assertRaisesRegex(ValueError, "profile"):
            server.undo_operation(oid, True)

    def test_preview_conflict_blocks_whole_batch(self):
        oid = self.merge()
        self.assertEqual(len(server.preview_undo(oid)["changes"]), 2)
        self.assertEqual(self.cards[1]["deckName"], "Destination")
        self.cards[2]["fields"]["Front"]["value"] = "Edited by hand"
        with self.assertRaisesRegex(ValueError, "changed"):
            server.undo_operation(oid, True)
        self.assertEqual(self.cards[1]["deckName"], "Destination")
        self.assertEqual(server.get_operation_history()[0]["status"], "applied")

    def test_replaced_deck_and_repeated_requests(self):
        oid = self.merge()
        self.decks["Source"] = 100
        with self.assertRaisesRegex(ValueError, "replaced"):
            server.undo_operation(oid, True)
        self.decks["Source"] = 11
        server.undo_operation(oid, True)
        with self.assertRaises(ValueError):
            server.undo_operation(oid, True)
        with self.assertRaises(ValueError):
            server.redo_operation(oid)
        server.redo_operation(oid, True)
        with self.assertRaises(ValueError):
            server.redo_operation(oid, True)

    def test_incomplete_replay_blocks_retry(self):
        oid = self.merge()

        def partial(action, params=None):
            if action == "changeDeck":
                self.cards[1]["deckName"] = "Source"
                raise RuntimeError("Client timed out")
            return self.respond(action, params)

        self.request.side_effect = partial
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            server.undo_operation(oid, True)
        self.assertEqual(server.get_operation_history()[0]["status"], "incomplete")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            server.undo_operation(oid, True)

    def test_undo_empty_deck_only(self):
        server.create_deck("Empty")
        oid = server.get_operation_history()[0]["operation_id"]
        self.cards[1]["deckName"] = "Empty"
        with self.assertRaisesRegex(ValueError, "empty"):
            server.undo_operation(oid, True)
        self.cards[1]["deckName"] = "Source"
        self.decks["Empty::Other"] = 200
        with self.assertRaisesRegex(ValueError, "empty"):
            server.undo_operation(oid, True)

    def test_database_error_blocks_write(self):
        directory = Path(os.environ["ANKIMCP_HISTORY_PATH"]).parent
        with patch.dict(os.environ, {"ANKIMCP_HISTORY_PATH": str(directory)}):
            with self.assertRaisesRegex(RuntimeError, "history"):
                server.create_deck("New")
        self.assertNotIn("New", self.decks)

    def test_history_pagination_and_irreversible_entries(self):
        server.create_deck("New")
        with history.record("delete_card", {"summary": "Note 10", "permanent": True}):
            pass
        latest = server.get_operation_history(limit=1)[0]
        self.assertEqual(latest["status"], "permanent")
        with self.assertRaisesRegex(ValueError, "permanent"):
            server.undo_operation(latest["operation_id"], True)
        self.assertEqual(server.get_operation_history(offset=1)[0]["summary"], "New")
        for limit, offset in [(0, 0), (101, 0), (1, -1)]:
            with self.assertRaises(ValueError):
                server.get_operation_history(limit, offset)
