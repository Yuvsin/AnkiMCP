# Anki MCP

Anki MCP connects an AI assistant like Claude to your local Anki collection. You can create flashcards, organize decks, find duplicates, and review your progress by asking in plain English.

<img src="https://raw.githubusercontent.com/Yuvsin/AnkiMCP/main/assets/ankimcp-demo.gif" alt="Anki MCP demo" width="600">

## What it can do

- Create, search, and edit flashcards and decks
- Find similar cards and preview merging them
- Move cards between decks and organize them into subdecks
- Show study statistics and cards you find difficult
- Review, undo, and redo supported changes

You can also attach a PDF to Claude and ask it to make cards from your notes. Claude reads the PDF; Anki MCP adds the cards to Anki.

## Setup

You'll need [Python 3.11 or later](https://www.python.org/downloads/), [Anki Desktop](https://apps.ankiweb.net/), and an MCP-compatible assistant such as Claude Desktop.

1. Install [AnkiConnect](https://ankiweb.net/shared/info/2055492159): in Anki, select **Tools > Add-ons > Get Add-ons**, enter `2055492159`, and restart Anki.
2. Download the project and create a virtual environment:

   ```sh
   git clone https://github.com/Yuvsin/AnkiMCP.git
   cd AnkiMCP
   python -m venv .venv
   ```

3. Activate the environment:

   ```powershell
   # Windows PowerShell
   .\.venv\Scripts\Activate.ps1
   ```

   ```sh
   # macOS / Linux
   source .venv/bin/activate
   ```

4. Install the dependencies:

   ```sh
   python -m pip install -r requirements/core.txt
   ```

   For duplicate detection and topic grouping, also run:

   ```sh
   python -m pip install -r requirements/semantic.txt
   ```

   The similarity model downloads the first time you use it.

5. Keep Anki Desktop open while using Anki MCP.

## Connect Claude Desktop

Open Claude Desktop's local MCP settings and edit `claude_desktop_config.json`. Add an `anki` entry under `mcpServers`, using the full paths to your Python executable and `server.py`:

```json
{
  "mcpServers": {
    "anki": {
      "command": "/path/to/AnkiMCP/.venv/bin/python",
      "args": ["/path/to/AnkiMCP/server.py"]
    }
  }
}
```

On Windows, the Python path ends in `.venv/Scripts/python.exe`. If the file already contains settings or other servers, add the `anki` entry without replacing them. Fully quit and reopen Claude Desktop, then try:

> Using Anki MCP, list my decks.

## Things to try

- “Create a Biology deck and add five flashcards about photosynthesis.”
- “Read this PDF and draft 10 flashcards. Show me the cards before adding them.”
- “Find possible duplicates in my Biology deck and suggest a merge.”
- “Preview moving cards from Exam Prep to Biology, including possible duplicates.”
- “Suggest topic-based subdecks for Biology and show me the groups before moving anything.”
- “Which cards have I struggled with in the last 30 days?”

Review suggested cards, duplicates, and groups before approving changes. Some tools only look at cards directly in the selected deck, not its subdecks.

## Undo and deletion

Ask your assistant to show your recent Anki MCP changes and preview an undo. Supported actions include adding or editing cards, moving cards, and merging cards. History only covers changes made through Anki MCP.

By default, deleting a card or deck through Anki MCP suspends the affected cards so they can be restored; the deck remains in place. Explicit permanent deletion cannot be undone.

## Testing

Run the automated tests from the project folder:

```sh
python -m unittest -v
```

To try individual tools, use the [MCP Inspector](https://github.com/modelcontextprotocol/inspector). Point it to your virtual environment's Python executable and this project's `server.py`. Try `hello` to test the server, then `list_decks` to test the Anki connection.

## License

MIT. See the [license](https://github.com/Yuvsin/AnkiMCP/blob/main/LICENSE).
