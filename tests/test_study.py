from unittest.mock import patch

import server
from tests.fixtures import DeckFixture, card


class StudyTests(DeckFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("study.time", return_value=100000))
        self.rows = {"1": [], "2": [], "4": []}
        self.fetch = self.enterContext(patch("study.anki_request", return_value=self.rows))

    def test_window_and_rating_types(self):
        self.rows["1"] = [
            {"id": stamp, "type": kind, "ease": rating, "time": 1500}
            for stamp, kind, rating in [
                (13600000, 1, 1), (13600001, 1, 2), (13600002, 0, 3), (13600003, 2, 4),
                (13600004, 4, 0), (13600005, 5, 1), (13599999, 1, 1), (100000001, 1, 1)
            ]
        ]
        result = server.get_study_statistics("Source", days=1)
        self.assertEqual(result["review_retention_percent"], 50)
        self.assertEqual(result["again_percent"], 25)
        self.assertEqual(result["reviewed_cards"], 1)
        self.assertEqual(result["study_seconds"], 6)
        self.fetch.assert_called_once_with("getReviewsOfCards", {"cards": [1, 2, 4]})

    def test_difficulty_and_minimum(self):
        for key, ratings in {"1": [1, 3, 2], "2": [1, 1, 3], "4": [1]}.items():
            self.rows[key] = [{"id": 90000000 + i, "type": 1, "ease": grade, "time": 500}
                              for i, grade in enumerate(ratings)]
        result = server.find_difficult_cards("Source")
        self.assertEqual([item["card_id"] for item in result], [2, 1])
        self.assertEqual(server.find_difficult_cards("Source", min_attempts=1, limit=1)[0]["card_id"], 4)

    def test_no_data_and_missing_response(self):
        self.assertIsNone(server.get_study_statistics("Source")["again_percent"])
        self.assertEqual(server.find_difficult_cards("Source"), [])
        del self.rows["1"]
        with self.assertRaisesRegex(RuntimeError, "Missing"):
            server.get_study_statistics("Source")

    def test_topic_counts_include_siblings(self):
        self.cards[5] = card(5, 30, "Source")
        self.rows["5"] = []
        with patch("server.topic_groups", return_value=[[10, 30]]):
            report = server.analyze_topic_performance("Source")
        self.assertEqual(report["topics"][0]["cards"], 3)
        self.assertIsNone(report["topics"][0]["again_percent"])
        self.assertEqual(report["ungrouped"]["cards"], 1)

    def test_validation(self):
        for tool, args in [(server.get_study_statistics, ("Source", 0)),
                           (server.find_difficult_cards, ("Source", 30, 0)),
                           (server.analyze_topic_performance, ("Source", 30, 1))]:
            with self.assertRaises(ValueError):
                tool(*args)
