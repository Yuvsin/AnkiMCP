"""Opt-in integration tests against the running local Anki Desktop instance."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

from mcp import Client, StdioServerParameters

from anki_client import anki_request


@unittest.skipUnless(os.getenv("ANKI_LIVE_TEST") == "1", "set ANKI_LIVE_TEST=1 to use Anki")
class LiveTools(unittest.IsolatedAsyncioTestCase):
    async def in_temp_deck(self, workflow):
        self.name = "AnkiMCPtest" + uuid4().hex
        self.assertNotIn(self.name, anki_request("deckNames"))
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        params = StdioServerParameters(command=sys.executable,
                                       args=[str(Path(__file__).resolve().parents[1] / "server.py")],
                                       env={"HF_HUB_OFFLINE": os.getenv("HF_HUB_OFFLINE", "0"),
                                            "ANKIMCP_HISTORY_PATH": str(Path(tmp) / "history.sqlite3")})
        self.addCleanup(self.cleanup_deck)
        async with Client(params) as self.client:
            self.deck_id = await self.call("create_deck", name=self.name)
            await workflow()

    def cleanup_deck(self):
        if self.name in anki_request("deckNames"):
            anki_request("deleteDecks", {"decks": [self.name], "cardsToo": True})
        self.assertNotIn(self.name, anki_request("deckNames"))

    async def call(self, tool, **args):
        result = await self.client.call_tool(tool, args)
        self.assertFalse(result.is_error, result.content)
        data = result.structured_content
        return data["result"] if set(data) == {"result"} else data

    async def test_tools(self):
        await self.in_temp_deck(self.exercise_tools)

    async def exercise_tools(self):
        name = self.name
        listed = {t.name for t in (await self.client.list_tools()).tools}
        self.assertEqual(listed, {"hello", "list_decks", "create_deck", "delete_deck",
                                 "add_card", "add_cards", "search_decks", "search_cards",
                                 "update_card", "delete_card", "find_similar_cards",
                                 "preview_deck_merge", "merge_decks",
                                 "preview_deck_organization", "organize_deck", "get_operation_history",
                                 "preview_undo", "undo_operation", "redo_operation",
                                 "get_study_statistics", "find_difficult_cards", "analyze_topic_performance",
                                 "find_deck_duplicates", "preview_card_merge", "merge_cards"})
        self.assertEqual(await self.call("hello", name="Anki"), "Hello, Anki!")
        self.assertIn(name, await self.call("list_decks"))
        self.assertEqual(await self.call("search_decks", query=name.lower()), [name])
        self.assertEqual(await self.call("create_deck", name=name), self.deck_id)
        proposed = {"front": name + " What is RAM?", "back": "Random access memory"}
        self.assertEqual(await self.call("find_similar_cards", deck=name, **proposed), [])
        note = await self.call("add_card", deck=name, **proposed)
        duplicate = await self.client.call_tool("add_card", {"deck": name, **proposed})
        self.assertTrue(duplicate.is_error)
        self.assertIn("duplicate", duplicate.content[0].text.lower())
        batch = await self.call("add_cards", deck=name, cards=[
            proposed, {"front": name + " other", "back": "other answer"}])
        self.assertEqual((batch["added"], batch["failed"]), (1, 1))
        self.assertEqual(batch["note_ids"][0], None)
        await self.call("update_card", note_id=note, back="Updated answer")
        notes = await self.call("search_cards", query=f"nid:{note}")
        self.assertEqual(notes[0]["fields"]["Back"]["value"], "Updated answer")
        self.assertIn("confirmation", (await self.call("delete_card", note_id=note)).lower())
        await self.call("delete_card", note_id=note, confirm=True, permanent=True)
        self.assertEqual(await self.call("search_cards", query=f"nid:{note}"), [])
        self.assertIn("confirmation", (await self.call("delete_deck", deck=name)).lower())
        await self.call("delete_deck", deck=name, confirm=True, permanent=True)
        self.assertNotIn(name, await self.call("list_decks"))
        self.assertEqual((await self.call("get_operation_history"))[0]["status"], "permanent")

    async def undo_latest(self, action):
        latest = (await self.call("get_operation_history", limit=1))[0]
        self.assertEqual(latest["action"], action)
        oid = latest["operation_id"]
        await self.call("preview_undo", operation_id=oid)
        denied = await self.client.call_tool("undo_operation", {"operation_id": oid})
        self.assertTrue(denied.is_error)
        result = await self.call("undo_operation", operation_id=oid, confirm=True)
        self.assertEqual(result["status"], "undone")
        return oid

    async def redo(self, oid):
        await self.call("preview_undo", operation_id=oid, redo=True)
        result = await self.call("redo_operation", operation_id=oid, confirm=True)
        self.assertEqual(result["status"], "applied")

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    async def test_card_merge(self):
        await self.in_temp_deck(self.exercise_card_merge)

    async def exercise_card_merge(self):
        front = self.name + " What does RAM store?"
        back = "Working data"
        keep = await self.call("add_card", deck=self.name, front=front, back=back)
        other = anki_request("addNote", {"note": {
            "deckName": self.name, "modelName": "Basic", "options": {"allowDuplicate": True},
            "fields": {"Front": f"<b>{front}</b>", "Back": back},
        }})
        pairs = await self.call("find_deck_duplicates", deck=self.name, threshold=1)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(set(pairs[0]["note_ids"]), {keep, other})
        args = {"keep_note_id": keep, "suspend_note_id": other, "front": front,
                "back": "Working data and instructions used by running programs."}
        preview = await self.call("preview_card_merge", **args)
        cards = [preview[key]["card_id"] for key in ("keep", "suspend")]
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False, False])
        denied = await self.client.call_tool("merge_cards", {"preview_token": preview["preview_token"]})
        self.assertTrue(denied.is_error)
        anki_request("setDueDate", {"cards": cards, "days": "7"})
        history = anki_request("getReviewsOfCards", {"cards": cards})
        self.assertTrue(all(history[str(cid)] for cid in cards))
        anki_request("updateNoteFields", {"note": {"id": other, "fields": {"Back": "Working data in RAM"}}})
        stale = await self.client.call_tool("merge_cards", {"preview_token": preview["preview_token"],
                                                            "confirm": True})
        self.assertTrue(stale.is_error)
        self.assertIn("stale", stale.content[0].text)
        preview = await self.call("preview_card_merge", **args)
        await self.call("merge_cards", preview_token=preview["preview_token"], confirm=True)
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False, True])
        self.assertEqual(anki_request("notesInfo", {"notes": [keep]})[0]["fields"]["Back"]["value"], args["back"])
        self.assertEqual(await self.call("find_deck_duplicates", deck=self.name, threshold=0), [])
        oid = await self.undo_latest("merge_cards")
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False, False])
        self.assertEqual(anki_request("notesInfo", {"notes": [keep]})[0]["fields"]["Back"]["value"], back)
        await self.redo(oid)
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False, True])
        self.assertEqual(anki_request("getReviewsOfCards", {"cards": cards}), history)

    async def test_history(self):
        await self.in_temp_deck(self.exercise_history)

    async def exercise_history(self):
        oid = await self.undo_latest("create_deck")
        self.assertNotIn(self.name, await self.call("list_decks"))
        await self.redo(oid)
        first = {"front": self.name + " Q", "back": "Initial"}
        nid = await self.call("add_card", deck=self.name, **first)
        cards = anki_request("notesInfo", {"notes": [nid]})[0]["cards"]
        oid = await self.undo_latest("add_card")
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [True])
        await self.redo(oid)
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False])
        await self.call("update_card", note_id=nid, back="Revised")
        oid = await self.undo_latest("update_card")
        self.assertEqual(anki_request("notesInfo", {"notes": [nid]})[0]["fields"]["Back"]["value"], "Initial")
        await self.redo(oid)
        self.assertEqual(anki_request("notesInfo", {"notes": [nid]})[0]["fields"]["Back"]["value"], "Revised")
        anki_request("updateNoteFields", {"note": {"id": nid, "fields": {"Back": "Manual edit"}}})
        blocked = await self.client.call_tool("undo_operation", {"operation_id": oid, "confirm": True})
        self.assertTrue(blocked.is_error)
        self.assertIn("changed", blocked.content[0].text)
        batch = await self.call("add_cards", deck=self.name, cards=[
            first, {"front": self.name + " B", "back": "b"}, {"front": self.name + " C", "back": "c"}])
        self.assertEqual(batch["failed"], 1)
        others = [n["cards"][0] for n in anki_request("notesInfo", {"notes": batch["note_ids"][1:]})]
        oid = await self.undo_latest("add_cards")
        self.assertEqual(anki_request("areSuspended", {"cards": cards + others}), [False, True, True])
        await self.redo(oid)
        await self.call("delete_card", note_id=nid, confirm=True)
        oid = await self.undo_latest("delete_card")
        self.assertEqual(anki_request("areSuspended", {"cards": cards}), [False])
        await self.redo(oid)
        await self.call("delete_deck", deck=self.name, confirm=True)
        oid = await self.undo_latest("delete_deck")
        self.assertEqual(anki_request("areSuspended", {"cards": cards + others}), [True, False, False])
        await self.redo(oid)
        self.assertEqual(anki_request("areSuspended", {"cards": cards + others}), [True, True, True])

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "set ANKI_SEMANTIC_TEST=1 for model")
    async def test_semantic(self):
        await self.in_temp_deck(self.exercise_semantic)

    async def exercise_semantic(self):
        proposed = {"front": "What is virtual memory?", "back": "An abstraction of physical memory."}
        card = {"front": self.name + " <b>What is virtual memory?</b>", "back": proposed["back"]}
        note = await self.call("add_card", deck=self.name, **card)
        child = self.name + "::child"
        await self.call("create_deck", name=child)
        await self.call("add_card", deck=child, front=self.name + " child", back="other")
        matches = await self.call("find_similar_cards", deck=self.name, front=self.name + " " + proposed["front"],
                                  back=proposed["back"], threshold=0)
        self.assertEqual([m["note_id"] for m in matches], [note])
        self.assertGreater(matches[0]["similarity"], 0.99)
        self.assertEqual(matches[0]["front"], card["front"])

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    async def test_merge_preview(self):
        await self.in_temp_deck(self.exercise_preview)

    async def exercise_preview(self):
        destination = self.name + "::destination"
        await self.call("create_deck", name=destination)
        front = self.name + " What is photosynthesis?"
        back = "Plants use sunlight to make sugar."
        source = await self.call("add_card", deck=self.name, front=front, back=back)
        target = anki_request("addNote", {"note": {
            "deckName": destination, "modelName": "Basic",
            "fields": {"Front": "<b>" + front + "</b>", "Back": back},
            "options": {"allowDuplicate": True},
        }})
        other = await self.call("add_card", deck=self.name, front=self.name + " Define RAM",
                                back="Random access memory.")
        args = {"source_deck": self.name, "destination_deck": destination}
        preview = await self.call("preview_deck_merge", **args)
        notes = {entry["note_id"]: entry for entry in preview["notes"]}
        self.assertEqual(set(notes), {source, other})
        self.assertEqual(notes[other]["status"], "ready")
        self.assertEqual(notes[source]["match"]["note_id"], target)
        self.assertGreater(notes[source]["match"]["similarity"], 0.99)
        self.assertEqual(preview["card_counts"]["potential_duplicate"], 1)
        self.assertEqual(set(anki_request("findNotes", {"query": f"did:{self.deck_id}"})), {source, other})
        moved = await self.call("merge_decks", **args, preview_token=preview["preview_token"],
                                card_ids=notes[other]["card_ids"], confirm=True)
        self.assertEqual((moved["moved"], moved["skipped"]), (1, 1))
        self.assertEqual(anki_request("findNotes", {"query": f"did:{self.deck_id}"}), [source])

    async def test_confirmed_move(self):
        await self.in_temp_deck(self.exercise_move)

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    async def test_organization(self):
        await self.in_temp_deck(self.exercise_organization)

    async def exercise_organization(self):
        empty = await self.call("preview_deck_organization", deck=self.name)
        self.assertEqual(empty["groups"], [])
        self.assertEqual((await self.call("get_study_statistics", deck=self.name))["attempts"], 0)
        child = self.name + "::Existing"
        child_id = await self.call("create_deck", name=child)
        child_note = await self.call("add_card", deck=child, front=self.name + " child", back="untouched")
        examples = [
            ("Where does <b>photosynthesis</b> occur?", "Plants carry out photosynthesis in chloroplasts."),
            ("What powers photosynthesis?", "Plants use sunlight to make sugar during photosynthesis."),
            ("Which gas do plants absorb during photosynthesis?", "Photosynthesis consumes carbon dioxide."),
            ("What is a TCP handshake?", "TCP establishes a network connection with SYN, SYN-ACK and ACK."),
            ("How does TCP handle packet loss?", "TCP retransmits missing packets across the network."),
            ("What does TCP guarantee?", "TCP delivers network packets reliably and in order."),
            ("Who wrote Hamlet?", "William Shakespeare."),
        ]
        ids = []
        for front, back in examples:
            nid = anki_request("addNote", {"note": {
                "deckName": self.name, "modelName": "Basic", "options": {"allowDuplicate": True},
                "fields": {"Front": front, "Back": back},
            }})
            ids.append(nid)
        query = {"query": f"did:{self.deck_id}"}
        before = sorted(anki_request("findCards", query))
        preview = await self.call("preview_deck_organization", deck=self.name)
        members = [{note["note_id"] for note in group["notes"]} for group in preview["groups"]]
        self.assertCountEqual(members, [set(ids[:3]), set(ids[3:6])])
        self.assertEqual([n["note_id"] for n in preview["ungrouped"]], [ids[6]])
        self.assertEqual(preview["grouped_cards"], 6)
        missed = preview["groups"][0]["card_ids"][0]
        recalled = preview["groups"][1]["card_ids"][0]
        answers = [{"cardId": missed, "ease": 1}, {"cardId": recalled, "ease": 3}]
        self.assertEqual(anki_request("answerCards", {"answers": answers}), [True, True])
        stats = await self.call("get_study_statistics", deck=self.name)
        self.assertEqual((stats["cards"], stats["attempts"], stats["again_percent"]), (7, 2, 50))
        difficult = await self.call("find_difficult_cards", deck=self.name, min_attempts=1)
        self.assertEqual([c["card_id"] for c in difficult], [missed])
        report = await self.call("analyze_topic_performance", deck=self.name)
        self.assertEqual([t["again_percent"] for t in report["topics"]], [100, 0])
        self.assertEqual(report["ungrouped"]["cards"], 1)
        self.assertEqual(preview["existing_subdecks"], [child])
        self.assertEqual(sorted(anki_request("findCards", query)), before)
        self.assertCountEqual(await self.call("search_decks", query=self.name), [self.name, child])

        selections = []
        expected = {}
        for group in preview["groups"]:
            name = "Photosynthesis" if group["notes"][0]["note_id"] in ids[:3] else "TCP"
            selections.append({"group_id": group["group_id"], "name": name})
            expected[self.name + "::" + name] = group["card_ids"]
        move = {"deck": self.name, "preview_token": preview["preview_token"], "groups": selections}
        self.assertTrue((await self.client.call_tool("organize_deck", move)).is_error)
        move["confirm"] = True
        await self.call("update_card", note_id=ids[-1], back="Shakespeare")
        stale = await self.client.call_tool("organize_deck", move)
        self.assertTrue(stale.is_error)
        self.assertIn("stale", stale.content[0].text)
        self.assertCountEqual(await self.call("search_decks", query=self.name), [self.name, child])
        refreshed = await self.call("preview_deck_organization", deck=self.name)
        self.assertEqual(refreshed["groups"], preview["groups"])
        move["preview_token"] = refreshed["preview_token"]
        reviewed = [preview["groups"][0]["card_ids"][0]]
        anki_request("setDueDate", {"cards": reviewed, "days": "7"})
        history = anki_request("getReviewsOfCards", {"cards": reviewed})
        self.assertTrue(history[str(reviewed[0])])
        details = {"cards": before, "fields": ["cardId", "note", "due", "interval", "queue",
                                               "type", "reps", "lapses", "factor"]}
        schedule = anki_request("cardsInfo", details)
        result = await self.call("organize_deck", **move)
        self.assertEqual(result["subdecks"], expected)
        self.assertEqual((result["moved"], result["skipped"]), (6, 1))
        for destination, cards in expected.items():
            self.assertEqual(anki_request("getDecks", {"cards": cards}), {destination: cards})
        self.assertEqual(anki_request("findNotes", query), [ids[-1]])
        self.assertEqual(anki_request("findNotes", {"query": f"did:{child_id}"}), [child_note])
        self.assertEqual(anki_request("cardsInfo", details), schedule)
        self.assertEqual(anki_request("getReviewsOfCards", {"cards": reviewed}), history)
        self.assertTrue((await self.client.call_tool("organize_deck", move)).is_error)
        oid = await self.undo_latest("organize_deck")
        self.assertEqual(sorted(anki_request("findCards", query)), before)
        await self.redo(oid)
        for destination, cards in expected.items():
            self.assertEqual(anki_request("getDecks", {"cards": cards}), {destination: cards})
        self.assertEqual(anki_request("cardsInfo", details), schedule)
        self.assertEqual(anki_request("getReviewsOfCards", {"cards": reviewed}), history)

    async def exercise_move(self):
        destination = self.name + "::destination"
        await self.call("create_deck", name=destination)
        note = await self.call("add_card", deck=self.name, front=self.name + " Q", back="A")
        args = {"source_deck": self.name, "destination_deck": destination}
        preview = await self.call("preview_deck_merge", **args)
        ids = preview["notes"][0]["card_ids"]
        move = {**args, "preview_token": preview["preview_token"], "card_ids": ids}
        denied = await self.client.call_tool("merge_decks", move)
        self.assertTrue(denied.is_error)
        await self.call("update_card", note_id=note, back="Changed")
        stale = await self.client.call_tool("merge_decks", {**move, "confirm": True})
        self.assertTrue(stale.is_error)
        self.assertIn("stale", stale.content[0].text)
        self.assertEqual(anki_request("getDecks", {"cards": ids}), {self.name: ids})
        # A manual reschedule creates a history entry without recording a study session.
        anki_request("setDueDate", {"cards": ids, "days": "7"})
        history = anki_request("getReviewsOfCards", {"cards": ids})
        self.assertTrue(history[str(ids[0])])
        details = {"cards": ids, "fields": ["cardId", "note", "due", "interval", "queue",
                                            "type", "reps", "lapses", "factor"]}
        before = anki_request("cardsInfo", details)
        move["preview_token"] = (await self.call("preview_deck_merge", **args))["preview_token"]
        result = await self.call("merge_decks", **move, confirm=True)
        self.assertEqual(result["moved_card_ids"], ids)
        self.assertEqual(anki_request("cardsInfo", details), before)
        self.assertEqual(anki_request("getReviewsOfCards", {"cards": ids}), history)
        self.assertEqual(anki_request("getDecks", {"cards": ids}), {destination: ids})
        self.assertIn(self.name, await self.call("list_decks"))
        self.assertTrue((await self.client.call_tool("merge_decks", {**move, "confirm": True})).is_error)
        oid = await self.undo_latest("merge_decks")
        self.assertEqual(anki_request("getDecks", {"cards": ids}), {self.name: ids})
        await self.redo(oid)
        self.assertEqual(anki_request("getDecks", {"cards": ids}), {destination: ids})
        self.assertEqual(anki_request("getReviewsOfCards", {"cards": ids}), history)
