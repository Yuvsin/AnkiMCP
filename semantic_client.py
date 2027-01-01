from functools import lru_cache
from heapq import nlargest
from html.parser import HTMLParser
import re


class FieldText(HTMLParser):
    """Extract visible field text while preserving inline word boundaries."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True
        if tag in {"br", "p", "div", "li", "tr", "td", "hr"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False
        if tag in {"p", "div", "li", "tr", "td"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(field: str) -> str:
    parser = FieldText()
    parser.feed(field)
    parser.close()
    text = re.sub(r"\[sound:[^\]]+\]", " ", "".join(parser.parts), flags=re.I)
    return " ".join(text.split())


def field_texts(fields: dict) -> tuple[str, str] | None:
    """Return comparable front/back text, or None for unsupported notes."""
    front = plain_text(fields.get("Front", {}).get("value", ""))
    back = plain_text(fields.get("Back", {}).get("value", ""))
    return (front, back) if front and back else None


@lru_cache(maxsize=1)
def get_model():
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "Semantic search requires optional dependencies. "
            + ("Run: pip install sentence-transformers==6.3.0 scikit-learn==1.9.1" if __package__
               else "Run: pip install -r requirements/semantic.txt")
        ) from exc

    return SentenceTransformer(
        "sentence-transformers/all-MiniLM-L6-v2",
        device="cpu"
    )


def generate_embeddings(texts: list[str]):
    model = get_model()

    return model.encode(
        texts,
        normalize_embeddings=True,
        show_progress_bar=False
    )


def calculate_similarities(
    query: str,
    candidates: list[str]
) -> list[float]:

    if not candidates:
        return []

    embeddings = generate_embeddings(
        [query] + candidates
    )

    query_embedding = embeddings[0]
    candidate_embeddings = embeddings[1:]

    scores = cosine_scores(candidate_embeddings, query_embedding).tolist()
    return [1.0 if text == query else score for text, score in zip(candidates, scores, strict=True)]


def cosine_scores(left, right):
    """Dot products of normalized embeddings, bounded against float drift."""
    return (left @ right.T).clip(-1, 1)


def topic_groups(pairs: dict[int, tuple[str, str]], threshold: float) -> list[list[int]]:
    """Cluster notes by average cosine similarity, leaving isolated notes ungrouped."""
    if len(pairs) < 2:
        return []
    try:
        from sklearn.cluster import AgglomerativeClustering
    except ImportError as exc:
        raise RuntimeError(
            "Topic clustering requires optional dependencies. "
            + ("Run: pip install sentence-transformers==6.3.0 scikit-learn==1.9.1" if __package__
               else "Run: pip install -r requirements/semantic.txt")
        ) from exc

    vectors = generate_embeddings([text for pair in pairs.values() for text in pair])
    # Cosine normalizes the sum, giving each normalized side equal weight.
    topics = vectors[::2] + vectors[1::2]
    model = AgglomerativeClustering(
        n_clusters=None, metric="cosine", linkage="average", distance_threshold=1 - threshold
    )
    groups = {}
    for note_id, label in zip(pairs, model.fit_predict(topics), strict=True):
        groups.setdefault(label, []).append(note_id)
    return [group for group in groups.values() if len(group) >= 2]


def duplicate_pairs(pairs: dict, threshold: float, limit: int) -> list[dict]:
    """Compare each unordered pair once, retaining only the highest scores."""
    if len(pairs) < 2:
        return []
    ids = list(pairs)
    vectors = generate_embeddings([text for pair in pairs.values() for text in pair])
    fronts, backs = vectors[::2], vectors[1::2]
    exact = {}
    for index, pair in enumerate(pairs.values()):
        exact.setdefault(pair, []).append(index)

    def candidates():
        for start in range(0, len(ids), 64):
            rows = slice(start, start + 64)
            front = cosine_scores(fronts[rows], fronts[start:])
            back = cosine_scores(backs[rows], backs[start:])
            for row, left in enumerate(ids[rows]):
                # Identical normalized fields should qualify even at threshold 1.
                for index in exact[pairs[left]]:
                    if index > start + row:
                        front[row, index - start] = back[row, index - start] = 1
                scores = (front[row].astype(float) + back[row]) / 2
                for col in (scores[row + 1:] >= threshold).nonzero()[0] + row + 1:
                    yield {
                        "note_ids": [left, ids[start + col]],
                        "front_similarity": float(front[row, col]),
                        "back_similarity": float(back[row, col]),
                        "similarity": float(scores[col]),
                    }

    return nlargest(limit, candidates(), key=lambda pair: pair["similarity"])


def closest_matches(sources: dict, targets: dict, threshold: float) -> dict:
    """Best qualifying destination per source, keyed by note ID."""
    if not sources or not targets:
        return {}

    pairs = [*sources.values(), *targets.values()]
    vectors = generate_embeddings([text for pair in pairs for text in pair])
    fronts, backs = vectors[::2], vectors[1::2]
    split = len(sources)
    source_ids, target_ids = list(sources), list(targets)
    exact = {pair: note_id for note_id, pair in targets.items()}
    matches = {}
    # Bound intermediate score matrices instead of allocating a full deck cross product.
    for start in range(0, split, 64):
        rows = slice(start, min(start + 64, split))
        front_scores = cosine_scores(fronts[rows], fronts[split:])
        back_scores = cosine_scores(backs[rows], backs[split:])
        for row, note_id in enumerate(source_ids[rows]):
            # Identical text must still match at threshold 1 despite float rounding.
            if sources[note_id] in exact:
                matches[note_id] = {"note_id": exact[sources[note_id]], "similarity": 1.0,
                                    "front_similarity": 1.0, "back_similarity": 1.0}
                continue
            scores = (front_scores[row].astype(float) + back_scores[row]) / 2
            best = int(scores.argmax())
            if scores[best] >= threshold:
                matches[note_id] = {
                    "note_id": target_ids[best],
                    "front_similarity": float(front_scores[row, best]),
                    "back_similarity": float(back_scores[row, best]),
                    "similarity": float(scores[best]),
                }
    return matches
