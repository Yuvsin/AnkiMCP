"""Opt-in integration tests against the running local Anki Desktop instance."""
import os
from pathlib import Path
import sys
import unittest
from uuid import uuid4

from mcp import Client, StdioServerParameters

from anki_client import anki_request


@unittest.skipUnless(os.getenv("ANKI_LIVE_TEST") == "1", "set ANKI_LIVE_TEST=1 to use Anki")
class LiveTools(unittest.IsolatedAsyncioTestCase):
    async def in_temp_deck(self, workflow):
        self.name = "AnkiMCPtest" + uuid4().hex
        self.assertNotIn(self.name, anki_request("deckNames"))
        params = StdioServerParameters(command=sys.executable,
                                       args=[str(Path(__file__).with_name("server.py"))],
                                       env={"HF_HUB_OFFLINE": os.getenv("HF_HUB_OFFLINE", "0")})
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
                                 "update_card", "delete_card", "find_similar_cards"})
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
        await self.call("delete_card", note_id=note, confirm=True)
        self.assertEqual(await self.call("search_cards", query=f"nid:{note}"), [])
        self.assertIn("confirmation", (await self.call("delete_deck", deck=name)).lower())
        await self.call("delete_deck", deck=name, confirm=True)
        self.assertNotIn(name, await self.call("list_decks"))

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
