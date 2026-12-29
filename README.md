# Anki MCP

Anki MCP lets an LLM client search and edit a local Anki collection through AnkiConnect. It runs as a Python subprocess and communicates with the client over stdio.

## Current tools

| Task | Tools | Behavior |
| --- | --- | --- |
| Study performance | `get_study_statistics`, `find_difficult_cards`, `analyze_topic_performance` | Review study time, missed answers, and weak topics over a chosen period. |
| Manage decks | `list_decks`, `search_decks`, `create_deck`, `delete_deck` | Search names by substring. Confirmed deletion suspends cards in the deck and its subdecks by default. |
| Create flashcards | `add_card`, `add_cards` | Create Basic notes in an existing deck. Batch results preserve input order and report failed entries by zero-based index. |
| Find and edit notes | `search_cards`, `update_card`, `delete_card` | Search using Anki query syntax. Update Front or Back by note ID. Confirmed deletion suspends the note’s cards by default. |
| Review and reverse changes | `get_operation_history`, `preview_undo`, `undo_operation`, `redo_operation` | Inspect local history and reverse or reapply one operation at a time. |
| Check potential duplicates | `find_similar_cards` | Rank notes in one deck by similarity to a proposed front and back. Requires the semantic dependencies for comparisons. |
| Consolidate cards | `find_deck_duplicates`, `preview_card_merge`, `merge_cards` | Find similar pairs, review combined wording, and suspend the redundant card after approval. |
| Combine decks | `preview_deck_merge`, `merge_decks` | Review possible duplicates and move selected cards between two existing decks. |
| Organize by topic | `preview_deck_organization`, `organize_deck` | Review topic groups and move approved groups into new subdecks. |
| Check the connection to the server | `hello` | Return a greeting without contacting Anki. |

## Installation

1. Install Python 3.11 or later and [Anki Desktop](https://apps.ankiweb.net/). In Anki, open **Tools → Add-ons → Get Add-ons**, enter `2055492159`, and restart Anki. Keep your collection open while using the server. The server uses AnkiConnect's default local endpoint, `http://127.0.0.1:8765`. [AnkiConnect add-on](https://ankiweb.net/shared/info/2055492159)
2. Clone the repository and create a virtual environment.

   ```sh
   git clone https://github.com/Yuvsin/AnkiMCP.git
   cd AnkiMCP
   python -m venv .venv
   ```

3. Activate the environment with `source .venv/bin/activate` on macOS/Linux or `.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Install the core dependencies.

   ```sh
   python -m pip install -r requirements/core.txt
   ```

4. For semantic comparisons and topic grouping, run `python -m pip install -r requirements/semantic.txt`. This installs Sentence Transformers, PyTorch, and scikit-learn. The standalone PDF utility has its own optional installation, `python -m pip install -r requirements/pdf.txt`.

## Run and inspect

Run `python server.py` in the activated environment. The process waits for a client on standard input. A configured client launches its own process.

To test interactively, install Node.js with npm and run `npx @modelcontextprotocol/inspector`. Open the displayed local URL, choose **STDIO**, set the command to the virtual environment's Python executable and the argument to the absolute path to `server.py`. Connect, list tools, then call `hello` and `list_decks` to check the MCP connection and AnkiConnect separately. [Inspector documentation](https://github.com/modelcontextprotocol/inspector)

## Connect Claude Desktop

Open **Settings → Developer → Edit Config**. Add the `anki` entry under `mcpServers`, replace both paths with absolute paths on your machine, and restart Claude Desktop. On Windows, use a command such as `C:/path/to/AnkiMCP/.venv/Scripts/python.exe` and an argument such as `C:/path/to/AnkiMCP/server.py`.

```json
{
  "mcpServers": {
    "anki": {
      "command": "/absolute/path/to/AnkiMCP/.venv/bin/python",
      "args": ["/absolute/path/to/AnkiMCP/server.py"]
    }
  }
}
```

Example requests for a connected client include:

- “Which of my decks have ‘biology’ in the name?”
- “Check whether my Physiology deck already covers this card: ‘What does insulin do?’ / ‘It lowers blood glucose.’ Show the closest matches.”
- “Find the notes tagged `exam1` and show their fronts, backs, and note IDs.”
- “Preview moving cards from Exam Prep to Physiology. Show me possible duplicates and anything you couldn't compare. Wait for my approval.”
- “Group my Biology cards by topic. Suggest subdeck names and show me the cards in each group before moving anything.”
- “Show my last five changes and preview undoing the most recent batch of flashcards.”

For PDF-based study, attach the PDF directly to a client that supports document and image analysis. For example, ask “Draft five cards from the diagram on page 3. Show me the cards, then add the ones I approve to Physiology.” The client reads the attachment and sends the selected fronts and backs to the card tools. The separate `pdf_client.read_pdf` utility extracts page text from local files in `documents/` and is available only from Python.

## Study performance

Ask “Which topics in Biology did I struggle with over the last 30 days? Show the evidence and five cards to revisit.”

All three tools use a rolling window (`days=30`) for cards currently in the named deck, excluding subdecks. Graded learning, review, relearning, and filtered attempts count toward time and Again percentage. Scheduled review retention counts Hard, Good, and Easy as recalled on review-stage attempts only. A missing rate means there were no qualifying answers.

`find_difficult_cards` defaults to at least three attempts and one Again or Hard answer. It returns up to ten cards ranked by Again percentage, then misses and Hard percentage. Adjust `min_attempts` and `limit` as needed. `analyze_topic_performance` uses the optional clustering model, shows example questions for naming each group, and reports ungrouped cards separately. Check the attempt count before interpreting a high miss rate.

## Semantic similarity

On the first comparison, Sentence Transformers downloads `sentence-transformers/all-MiniLM-L6-v2` into the local Hugging Face cache. The server reuses the loaded CPU model for subsequent requests. It strips HTML for comparison, embeds fronts and backs in batches, and averages the two cosine scores. Results include the note ID, original fields, both component scores, and the combined score, highest first.

The default threshold is `0.85` and accepts values from `0` to `1`. Lower values return more candidates. The search skips subdecks and notes without usable text in both `Front` and `Back`. Related questions can have different answers, and paraphrases can fall below the threshold. Review matches yourself. The similarity tool is read-only. [Model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)

## Merge two cards

Ask “Find possible duplicates in Biology. Show both versions and suggest a combined answer for the closest pair. Wait for my approval.”

1. `find_deck_duplicates` ranks pairs of distinct notes directly in one deck. It uses the optional semantic model and skips buried and suspended cards. The defaults are `threshold=0.85` and `limit=20`. You can also use note IDs from a deck merge preview.
2. The connected client drafts the combined text. Pass `keep_note_id`, `suspend_note_id`, `front`, and `back` to `preview_card_merge`. Check both originals, their review counts, lapses and intervals, and the draft for missing details. Choose two active Basic notes with one card each. They can be in different decks.
3. After approval, call `merge_cards` in the same server session with the returned `preview_token` and `confirm=true`. The server updates the first note in place and suspends the second card. Each card retains its own review history. Preview again to change the wording or switch which card to keep.

## Merge decks

1. Call `preview_deck_merge` with `source_deck`, `destination_deck`, and optionally `threshold` (default `0.85`). Choose two regular decks. Only cards directly in each named deck are included.
2. Review the card counts and source notes. Each note lists its source card IDs and one of the following statuses.

   | Status | Meaning |
   | --- | --- |
   | `ready` | No destination match met the threshold, or the destination is empty. |
   | `potential_duplicate` | The closest qualifying destination note is shown with its fields and scores. |
   | `shared_note` | Another card from this same note is already in the destination. |
   | `unchecked` | The source lacks comparable text, or some destination notes could not be checked and no match was found. |

3. Call `merge_decks` with the same deck names, the returned `preview_token`, the specific `card_ids` you approve, and `confirm=true`. Include flagged or unchecked cards only after reviewing them. Both decks and all unselected cards remain in place.

The preview is read-only. It uses the optional semantic model when both sides have comparable notes and checks source notes against the destination only. A note may generate several cards, so approve **card IDs** individually. Moving existing cards retains their IDs and review history. Changes to deck membership or note fields invalidate the preview. AnkiConnect checks and moves run as separate requests. If a move times out or cannot be verified, preview again before retrying.

## Organize a deck by topic

1. Call `preview_deck_organization` with a regular `deck` and an optional `threshold` (default `0.45`, range `0 ≤ threshold < 1`). The preview reads only cards directly in that deck. It returns groups with note text and card IDs, plus ungrouped notes and the reason each was skipped.
2. Ask the connected LLM to suggest a short name for each group. Review the contents and choose which groups to move. Higher thresholds produce tighter groups. Preview again with a different threshold if needed.
3. Call `organize_deck` with the same `deck`, the returned `preview_token`, and `confirm=true`. For example, `groups=[{"group_id": 2, "name": "Photosynthesis"}]` moves all cards in group 2 into a new `Biology::Photosynthesis` subdeck when the source is `Biology`. Each name must be unique and one level deep.

The server embeds Front and Back locally, combines their vectors, and groups notes by average cosine similarity using hierarchical clustering. Each group contains at least two notes. Isolated notes, notes missing usable text on either side, and unselected groups stay in the parent. Existing subdecks keep their cards.

Use the same server session for both calls. It remembers up to eight actionable previews. Changes to the source cards, note fields, or subdeck names require a fresh preview. Moves are verified one group at a time. If an operation stops midway, check the reported subdecks and preview again before retrying.

## Undo and redo

The server creates a local history file at `~/.ankimcp/history.sqlite3` using Python's built-in SQLite support. No database setup is required. Set `ANKIMCP_HISTORY_PATH` to use a different file. History includes edited field text and is private to this machine. Only changes made through this server are recorded, grouped by Anki profile name.

1. Call `get_operation_history` to find an `operation_id`. Results list the newest operations first with UTC timestamps.
2. Call `preview_undo` with that ID. Review the affected notes, cards, or deck.
3. After approval, call `undo_operation` with the ID and `confirm=true`. For redo, preview with `redo=true` and call `redo_operation` with confirmation.

| Operation | What undo does |
| --- | --- |
| Add one or more notes | Suspends the newly created cards. Redo unsuspends them. A batch includes only successful additions. |
| Edit a note | Restores the previous values of the edited fields. |
| Merge two cards | Restores the original wording and unsuspends the second card in one undo operation. |
| Merge decks or organize | Returns the moved cards to their original decks. New subdecks remain available for redo. |
| Create a deck | Removes the created deck only if it is still empty and has no subdecks. Redo creates a new deck ID. |
| Delete a card or deck | Restores cards suspended by that operation. Previously suspended cards stay suspended. |

Suspended cards remain searchable and can still trigger duplicate checks. Passing both `permanent=true` and `confirm=true` to a deletion tool permanently removes the note or deck tree and cannot be undone.

Changes to affected fields, card locations, or suspension can block reversal. AnkiConnect and SQLite write separately. If an operation is marked `incomplete`, inspect Anki before making further changes. The server blocks automatic replay of uncertain operations.

## Tests

Run `python -m unittest -v` from the repository. To include real AnkiConnect tests, open Anki and set `ANKI_LIVE_TEST=1` in the environment. The tests create uniquely named temporary decks and clean them up. Set `ANKI_SEMANTIC_TEST=1` to include real model comparisons. With both flags enabled, the suite exercises semantic search, merging, and topic organization through stdio against Anki.

## Roadmap

- Cache existing note embeddings to speed up repeated searches.
- Evaluate duplicate-detection quality and calibrate similarity thresholds.
