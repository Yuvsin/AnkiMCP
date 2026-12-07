from pathlib import Path
from pypdf import PdfReader

DOCUMENTS_DIR = Path(__file__).resolve().parent / "documents"


def read_pdf(filename: str) -> dict:
    path = (DOCUMENTS_DIR / filename).resolve()

    if not path.is_relative_to(DOCUMENTS_DIR):
        raise ValueError("File must be inside the documents folder.")

    if not path.is_file():
        raise FileNotFoundError("PDF file not found.")

    if path.suffix.lower() != ".pdf":
        raise ValueError("File must be a PDF.")

    reader = PdfReader(path)

    pages = []

    for index, page in enumerate(reader.pages):
        text = page.extract_text() or ""

        pages.append({
            "page": index + 1,
            "text": text
        })

    return {
        "filename": path.name,
        "total_pages": len(reader.pages),
        "pages": pages
    }