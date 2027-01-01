import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

from anki_client import anki_request
import server


class ClientTests(unittest.TestCase):
    @patch("anki_client.requests.post")
    def test_request(self, post):
        post.return_value.json.return_value = {"result": ["D"], "error": None}
        self.assertEqual(anki_request("deckNames"), ["D"])
        post.assert_called_once_with("http://127.0.0.1:8765",
                                     json={"action": "deckNames", "params": {}, "version": 6}, timeout=10)

    @patch("anki_client.requests.post")
    def test_errors(self, post):
        response = post.return_value
        for value in ({}, [], {"result": None, "error": "duplicate"}):
            response.json.return_value = value
            with self.assertRaises(RuntimeError):
                anki_request("addNote")
        response.json.side_effect = ValueError()
        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            anki_request("deckNames")
        response.raise_for_status.side_effect = requests.HTTPError()
        with self.assertRaisesRegex(RuntimeError, "request failed"):
            anki_request("deckNames")
        post.side_effect = requests.Timeout()
        with self.assertRaisesRegex(RuntimeError, "request failed"):
            anki_request("deckNames")

    def test_core_import(self):
        subprocess.run([sys.executable, "-c",
                        "import sys; sys.modules.update(dict.fromkeys("
                        "['sentence_transformers', 'torch', 'sklearn', 'pypdf'])); import server; "
                        "assert server.hello('Sam') == 'Hello, Sam!'"], check=True,
                       cwd=Path(__file__).resolve().parents[1])

    def test_package_import(self):
        root = Path(__file__).resolve().parents[1]
        code = (
            "import importlib.util, pathlib, sys; "
            "root = pathlib.Path(sys.argv[1]); "
            "spec = importlib.util.spec_from_file_location("
            "'ankimcp', root / '__init__.py', submodule_search_locations=[str(root)]); "
            "pkg = importlib.util.module_from_spec(spec); sys.modules['ankimcp'] = pkg; "
            "spec.loader.exec_module(pkg); "
            "from ankimcp import server; assert server.hello('Sam') == 'Hello, Sam!'; "
            "assert callable(server.main)"
        )
        subprocess.run([sys.executable, "-c", code, str(root)], check=True)


class ProtocolErrors(unittest.IsolatedAsyncioTestCase):
    async def test_optional_install_hint(self):
        from mcp import Client
        from semantic_client import get_model

        note = {"noteId": 3, "fields": {"Front": {"value": "q"}, "Back": {"value": "a"}}}
        get_model.cache_clear()
        with patch.dict(sys.modules, {"sentence_transformers": None}), patch(
            "server.anki_request", side_effect=[{"D": 1}, [3], [note]]
        ):
            async with Client(server.mcp) as client:
                result = await client.call_tool("find_similar_cards", {"deck": "D", "front": "q", "back": "a"})
                self.assertTrue(result.is_error)
                self.assertIn("pip install -r requirements/semantic.txt", result.content[0].text)


class ToolTests(unittest.TestCase):
    @patch("server.anki_request")
    def test_invalid_inputs_do_not_write(self, request):
        for tool, args in [
            (server.create_deck, (" ",)), (server.search_cards, ("",)),
            (server.search_decks, ("",)), (server.add_card, ("D", "", "a")),
            (server.add_cards, ("D", [])), (server.update_card, (1,)),
            (server.update_card, (1, " ")), (server.delete_card, (0, True))
        ]:
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                tool(*args)
        server.delete_card(4)
        server.delete_deck("D")
        request.assert_not_called()

    @patch("server.anki_request")
    def test_nonexistent_or_unsupported_targets(self, request):
        request.return_value = {}
        for tool, args in [(server.delete_deck, ("D", True)), (server.add_card, ("D", "q", "a"))]:
            with self.assertRaisesRegex(ValueError, "does not exist"):
                tool(*args)
        request.return_value = [{}]
        with self.assertRaisesRegex(ValueError, "does not exist"):
            server.delete_card(10, True)
        request.return_value = [{"noteId": 10, "fields": {"Text": {}}}]
        with self.assertRaisesRegex(ValueError, "field"):
            server.update_card(10, front="q")
        request.return_value = {"Default": 1}
        with self.assertRaisesRegex(ValueError, "default"):
            server.delete_deck("Default", True)

    def test_batch_responses(self):
        results = [{"result": 10, "error": None}, {"result": None, "error": "duplicate"}]
        self.assertEqual(server.batch_results(results, 2), {
            "added": 1, "failed": 1, "total": 2, "note_ids": [10, None],
            "errors": [{"index": 1, "error": "duplicate"}]})
        with self.assertRaisesRegex(RuntimeError, "Incomplete"):
            server.batch_results([], 2)

    @patch("server.anki_request")
    def test_search(self, request):
        request.return_value = ["Math", "Music"]
        self.assertEqual(server.search_decks("ATH"), ["Math"])
        self.assertEqual(server.search_decks("Science"), [])
        request.side_effect = [[3, 4], [{"noteId": 3}, {}]]
        self.assertEqual(server.search_cards("tag:test"), [{"noteId": 3}])


@unittest.skipUnless(importlib.util.find_spec("pypdf"), "requires requirements/pdf.txt")
class PdfTests(unittest.TestCase):
    def test_extraction_and_path_validation(self):
        import pdf_client
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        with tempfile.TemporaryDirectory() as tmp, patch.object(pdf_client, "DOCUMENTS_DIR", Path(tmp)):
            writer = PdfWriter()
            page = writer.add_blank_page(100, 100)
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf (Study topic) Tj ET")
            page[NameObject("/Contents")] = writer._add_object(stream)
            writer.add_blank_page(100, 100)
            writer.write(Path(tmp) / "sample.pdf")
            self.assertEqual(pdf_client.read_pdf("sample.pdf"), {
                "filename": "sample.pdf", "total_pages": 2,
                "pages": [{"page": 1, "text": "Study topic"}, {"page": 2, "text": ""}]})
            (Path(tmp) / "sample.txt").touch()
            for path, error in [("missing.pdf", FileNotFoundError), ("../outside.pdf", ValueError),
                                ("sample.txt", ValueError)]:
                with self.subTest(path=path), self.assertRaises(error):
                    pdf_client.read_pdf(path)
