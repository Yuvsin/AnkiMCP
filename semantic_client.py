from functools import lru_cache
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

@lru_cache(maxsize=1)
def get_model():
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "Semantic search requires optional dependencies. "
            "Run: pip install -r requirements-semantic.txt"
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

    scores = candidate_embeddings @ query_embedding

    return scores.clip(-1, 1).tolist()
