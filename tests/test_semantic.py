import os
import sys
import unittest
from unittest.mock import Mock, patch

from semantic_client import calculate_similarities, closest_matches, duplicate_pairs, get_model, plain_text
from server import find_similar_cards


class SemanticTests(unittest.TestCase):
    def test_visible_html(self):
        html = "<div>Na<b>Cl</b>&nbsp;&amp;<br>water</div><style>css</style>[sound:a.mp3]"
        self.assertEqual(plain_text(html), "NaCl & water")

    def test_missing_dependency_and_cached_model(self):
        get_model.cache_clear()
        self.addCleanup(get_model.cache_clear)
        with patch.dict(sys.modules, {"sentence_transformers": None}):
            self.assertEqual(calculate_similarities("query", []), [])
            with self.assertRaisesRegex(RuntimeError, "requirements/semantic"):
                get_model()
        module = Mock()
        with patch.dict(sys.modules, {"sentence_transformers": module}):
            self.assertIs(get_model(), get_model())
            module.SentenceTransformer.assert_called_once_with(
                "sentence-transformers/all-MiniLM-L6-v2", device="cpu")

    @patch("server.calculate_similarities")
    @patch("server.anki_request")
    def test_ranking_and_threshold(self, request, score):
        def note(i, front, back):
            return {"noteId": i, "fields": {"Front": {"value": front}, "Back": {"value": back}}}
        request.side_effect = [{"Deck": 7}, [1, 2, 3, 4, 5],
                               [note(1, "<b>A</b>", "X"), note(2, "B", "Y"),
                                note(3, "C", "Z"), note(4, "<img src='x'>", "Y"),
                                {"noteId": 5, "fields": {"Text": {"value": "cloze"}}}]]
        score.side_effect = [[0.8, 0.95, 1], [0.9, 0.95, 0]]
        matches = find_similar_cards("Deck", "<p>q</p>", "a", 0.85)
        self.assertEqual([m["note_id"] for m in matches], [2, 1])
        self.assertEqual(matches[1]["front"], "<b>A</b>")
        self.assertEqual(matches[0]["similarity"], 0.95)
        self.assertEqual(score.call_args_list[0].args, ("q", ["A", "B", "C"]))
        self.assertEqual(score.call_args_list[1].args, ("a", ["X", "Y", "Z"]))

    @patch("server.anki_request")
    def test_empty_unsupported_missing_and_invalid(self, request):
        request.side_effect = [{"D": 1}, [], {"D": 1}, [5], [{"noteId": 5, "fields": {}}], {}]
        self.assertEqual(find_similar_cards("D", "q", "a"), [])
        self.assertEqual(find_similar_cards("D", "q", "a"), [])
        with self.assertRaisesRegex(ValueError, "does not exist"):
            find_similar_cards("missing", "q", "a")
        for front, back, threshold in [("<br>", "a", 0), ("q", " ", 1), ("q", "a", -1),
                                       ("q", "a", float("nan")), ("q", "a", 2)]:
            with self.subTest(front=front, back=back, threshold=threshold), self.assertRaises(ValueError):
                find_similar_cards("D", front, back, threshold)

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    def test_duplicate_pairs_across_blocks(self):
        pairs = {i: (f"Which number is {i}?", f"The number {i}") for i in range(67)}
        pairs[65] = pairs[0]
        pairs[66] = pairs[64]
        result = duplicate_pairs(pairs, 1, 10)
        self.assertEqual([item["note_ids"] for item in result], [[0, 65], [64, 66]])
        self.assertEqual(len(duplicate_pairs(pairs, 0, 3)), 3)

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    def test_real_model(self):
        query = "What is the purpose of virtual memory?"
        related, identical, unrelated = calculate_similarities(query, [
            "Why do operating systems use virtual memory?", query, "What is symmetric encryption?"])
        self.assertGreater(identical, 0.99)
        self.assertGreater(related, unrelated)

    @unittest.skipUnless(os.getenv("ANKI_SEMANTIC_TEST") == "1", "requires optional model")
    def test_merge_scores_across_batches(self):
        pair = ("Why use virtual memory?", "To abstract physical memory.")
        sources = dict.fromkeys(range(65), pair)
        targets = {100: ("What is encryption?", "Encoding data to keep it secret."),
                   101: ("What is virtual memory for?", "Abstracting physical memory.")}
        matches = closest_matches(sources, targets, 0.5)
        self.assertEqual(len(matches), len(sources))
        self.assertEqual({m["note_id"] for m in matches.values()}, {101})
        self.assertEqual(closest_matches({1: pair}, {2: pair}, 1)[1]["similarity"], 1)
