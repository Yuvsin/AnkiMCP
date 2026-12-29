import sys
from unittest.mock import patch

import server
from tests.fixtures import DeckFixture, card


class OrganizationTests(DeckFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(server.organization_plans, clear=True))

    def preview(self):
        return server.preview_deck_organization("Source")

    def test_single_note_and_unsupported(self):
        with patch("semantic_client.generate_embeddings") as encode:
            result = self.preview()
            encode.assert_not_called()
        self.assertEqual(result["groups"], [])
        self.assertEqual(result["ungrouped_cards"], 3)
        self.assertEqual(result["ungrouped"][0]["card_ids"], [1, 2])
        self.assertEqual(result["ungrouped"][1]["reason"], "missing_front_or_back_text")

    def test_invalid_preview(self):
        for threshold in [-0.1, 1, float("nan")]:
            with self.assertRaises(ValueError):
                server.preview_deck_organization("Source", threshold)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            server.preview_deck_organization("Missing")

    def test_missing_dependencies(self):
        self.cards[5] = card(5, 30, "Source")
        with patch.dict(sys.modules, {"sklearn.cluster": None}):
            with self.assertRaisesRegex(RuntimeError, "requirements/semantic"):
                self.preview()

    def plan(self):
        for cid in (5, 6, 7):
            self.cards[cid] = card(cid, cid * 10, "Source")
        with patch("server.topic_groups", return_value=[[10, 50], [60, 70]]):
            return self.preview()["preview_token"]

    def organize(self, token, *topics):
        groups = [server.TopicSelection(group_id=i, name=name) for i, name in topics]
        return server.organize_deck("Source", token, groups, confirm=True)

    def test_one_group_and_sibling_cards(self):
        token = self.plan()
        result = self.organize(token, (1, "Science"))
        self.assertEqual(result["subdecks"], {"Source::Science": [1, 2, 5]})
        self.assertEqual(result["skipped"], 3)
        self.assertEqual(self.cards[3]["deckName"], "Source::Child")
        self.assertEqual(self.cards[6]["deckName"], "Source")

    def test_preflight_checks_all_groups(self):
        token = self.plan()
        for invalid in [(1, "Other"), (3, "Other"), (2, "a"), (2, "CHILD"), (2, ""),
                        (2, "Sub::Nested"), (2, " Space"), (2, "Bad\nName")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.organize(token, (1, "A"), invalid)
        with self.assertRaises(ValueError):
            self.organize(token)
        self.assertFalse(any(c.args[0] in ("createDeck", "changeDeck") for c in self.request.call_args_list))

    def test_stale_membership_or_profile(self):
        token = self.plan()
        self.profile = "Other"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.organize(token, (1, "A"))
        self.profile = "Test"
        self.cards[1]["deckName"] = "Source::Child"
        with self.assertRaisesRegex(ValueError, "stale"):
            self.organize(token, (1, "A"))
        self.assertNotIn("Source::A", self.decks)

    def test_partial_move_stops_and_invalidates_plan(self):
        token = self.plan()

        def incomplete(action, params=None):
            if action == "changeDeck" and params["deck"] == "Source::B":
                params = {**params, "cards": params["cards"][:1]}
            return self.respond(action, params)

        self.request.side_effect = incomplete
        with self.assertRaisesRegex(RuntimeError, "Stopped at Source::B.*Source::A"):
            self.organize(token, (1, "A"), (2, "B"))
        self.assertEqual(self.cards[7]["deckName"], "Source")
        with self.assertRaisesRegex(ValueError, "expired"):
            self.organize(token, (1, "A"))
