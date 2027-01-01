"""Study metrics for graded Anki reviews, grouped by current card membership."""
from collections import Counter
from time import time

if __package__:
    from .anki_client import anki_request
else:
    from anki_client import anki_request


def reviews_for(ids: list[int], days: int) -> dict[int, list[dict]]:
    if days < 1:
        raise ValueError("Days must be positive.")
    end = int(time() * 1000)
    start = end - days * 86_400_000
    reviews = {}
    for offset in range(0, len(ids), 250):
        batch = ids[offset:offset + 250]
        response = anki_request("getReviewsOfCards", {"cards": batch})
        for cid in batch:
            rows = response.get(str(cid)) if isinstance(response, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError(f"Missing review history for card {cid}.")
            reviews[cid] = [
                row for row in rows if start <= row["id"] <= end
                and row["type"] in (0, 1, 2, 3) and row["ease"] in (1, 2, 3, 4)
            ]
    return reviews


def summarize(reviews: dict[int, list[dict]], ids: list[int]) -> dict:
    rows = [r for cid in ids for r in reviews[cid]]
    ratings = Counter(r["ease"] for r in rows)
    scheduled = [r for r in rows if r["type"] == 1]
    passed = sum(r["ease"] > 1 for r in scheduled)
    return {
        "cards": len(ids), "reviewed_cards": sum(bool(reviews[cid]) for cid in ids),
        "attempts": len(rows), "again": ratings[1], "hard": ratings[2],
        "good": ratings[3], "easy": ratings[4],
        "study_seconds": sum(r["time"] for r in rows) / 1000,
        "again_percent": round(100 * ratings[1] / len(rows), 2) if rows else None,
        "scheduled_reviews": len(scheduled),
        "review_retention_percent": round(100 * passed / len(scheduled), 2) if scheduled else None,
    }


def weakness_order(item: dict) -> tuple:
    # Worst failure rate first, then repeated misses and frequent Hard ratings.
    attempts = item["attempts"]
    if not attempts:
        return (1, 0, 0)
    return (-item["again"] / attempts, -item["again"], -item["hard"] / attempts)
