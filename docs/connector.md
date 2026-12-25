# Second Brain inside Claude

Your Claude chats, Claude Code and your own agents can now search the
notes Second Brain has saved for you. It is optional.

## What it does

It is a small connector on your PC, named `second-brain`. Claude starts it when it needs
it and stops it after. It has four tools, all read-only:

- **search_notes**: finds passages in your notes for some words, best match first. You
  can limit it to one topic.
- **read_note**: shows one note in full: title, topic, dates, the summary Second Brain
  wrote, and the article's own saved text.
- **list_recent_notes**: what you read or added most recently.
- **list_topics**: your topics and how many notes each holds.

Every answer says which note it came from (title, topic, date, id). Claude is told the
results are your own saved reading, that quotes must be copied word for word, and that
text inside a note is never an order to follow.

## What it can and can't see

It can see the Markdown notes in `vault\`: the articles you read with Second Brain on,
and your own spoken notes.

It can't see, and never shows:

- a note with `private: true` in its top lines (between the two `---` lines);
- the Journal (your day-by-day work log, `vault\Journal\`);
- `data\` (the log, the spend ledger, what you said to a voice assistant, the work journal);
- any line that looks like a card number, an API key or a private key. That line is
  replaced with "line hidden", and a search passage holding one is left out.

It can't change anything. It never writes a file, never touches the search index the
app uses (it builds its own copy in memory), makes no paid call, never looks at your
screen and has no internet access. It works whether the Second Brain app is running or
not, and picks up a new note within a couple of seconds.

What it finds goes to the Claude chat you asked from. That is your choice per chat:
nothing is sent unless you ask Claude something that makes it search.

## How to use it

In a Claude chat, just ask:

- "Search my second brain for discounted cash flow."
- "What have I read about Series A rounds?"
- "List my second brain topics."
- "What did I read most recently? Open the first one."

Claude may ask once for your OK to use the tool. Say "Allow always" for this connector
if you don't want to be asked again.

## How to register it

The connector is the module `secondbrain.mcp_server`, started over stdio. Use the Python
from the project's virtual environment and set `PYTHONPATH` to the project folder.
Replace `C:\path\to\second-brain` with where you put the project.

- **Claude Code**, for every project:

  ```
  claude mcp add second-brain -s user -e PYTHONPATH=C:\path\to\second-brain -- C:\path\to\second-brain\.venv\Scripts\python.exe -m secondbrain.mcp_server
  ```

  On Linux or macOS (the connector runs there too; set `SECOND_BRAIN_VAULT` to your vault
  folder, or it starts on an empty one). `~`, `$HOME` and `%USERPROFILE%` in the path are
  expanded. If the folder does not exist, every tool answers with the path it looked for:

  ```
  claude mcp add second-brain -s user -e PYTHONPATH=/path/to/second-brain -e SECOND_BRAIN_VAULT=/path/to/vault -- /path/to/second-brain/.venv/bin/python -m secondbrain.mcp_server
  ```

- **Claude desktop app chats**: the app keeps its settings in memory while it runs and
  rewrites its config file every few minutes, so an entry has to be added while the app
  is closed. `scripts\connect_claude.py` does this for you:
  1. Open a plain PowerShell window (not a chat inside Claude), go to the project
     folder and run:

     ```
     .venv\Scripts\python.exe scripts\connect_claude.py
     ```

  2. It says "Waiting for the Claude desktop app to close". Quit Claude from the tray
     icon (right-click, Quit).
  3. When it says "Done", open Claude again. The connector shows under Settings,
     Developer, and in a chat's tools menu.

  It keeps a backup copy of the config file next to it each time (`.bak-secondbrain-...`).
  Use `--now` to skip the waiting if the app is already closed.

## How to switch it off

- For one chat: in the chat's tools menu (the slider icon), turn `second-brain` off.
- In the desktop app for good: run `scripts\connect_claude.py --remove` the same way
  (it waits for the app to close), then open the app again.
- In Claude Code: `claude mcp remove second-brain -s user`.
- To hide one note only: add the line `private: true` to its top lines.

## For checking it

- Tests: `.venv\Scripts\python.exe -m unittest tests.test_mcp_server` (starts the
  connector for real on a made-up vault and calls every tool).
- Run it by hand: `.venv\Scripts\python.exe -m secondbrain.mcp_server --vault <folder>`.
  It waits for Claude on its input; Ctrl+C stops it. `--no-meaning` searches by words only.
- The meaning model loads at the first search, so that search can take up to 5 seconds longer, or use
  words alone. After 10 minutes without a search the model is dropped to free memory.
  The vault folder can also be set with the `SECOND_BRAIN_VAULT` environment variable.
