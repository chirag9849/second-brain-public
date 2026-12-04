# Second Brain

**Windows 10 and 11 only.** The app needs Windows screen capture, Windows OCR and Excel
through COM. On Linux and macOS you can run its tests and its read-only MCP connector,
not the app.

[![tests](https://github.com/chirag9849/second-brain-public/actions/workflows/tests.yml/badge.svg)](https://github.com/chirag9849/second-brain-public/actions/workflows/tests.yml)

Second Brain is a companion app for Windows. It sits in a small panel on a screen you are
not working on, watches the window you are working on, saves what you read into a personal
knowledge base of Markdown notes on your own PC, and shows short pointers and suggestions
as cards. It uses the Claude API for the looking and writing, so it costs a little money
and needs your own API key.

![The Second Brain panel with sample cards, beside a made-up spreadsheet where the pointer marks a cell](docs/images/second-brain.png)

*A made-up example, drawn by `scripts/readme_image.py` from the app's own panel code with
its sample cards. The frosted glass is imitated. No real screen was captured.*

> Early version (v0.3.1). It was built for one person's daily use and is being opened up.
> Expect rough edges.

## Who it is for

- People who read and work a lot on a Windows PC, ideally with a second screen, and want
  what they read saved and searchable without any manual filing.
- People who use Excel, documents, email or the browser and want a quiet second pair of
  eyes that points at things worth a look.
- People who use Claude and want it to be able to search their own saved reading.

## Features

- A frosted-glass panel with cards. It moves to another screen while you work on its home
  screen. It never takes the keyboard.
- Watches the window in front, but only looks when you used the keyboard or mouse and the
  window visibly changed. A free local check (Windows OCR) decides whether the words
  really changed before any paid look.
- Saves pages and articles you read, with a short summary, as Markdown notes in a vault
  folder, sorted into topics.
- Search of your notes by words and by meaning (a small embedding model that runs on the
  CPU), from any window with a hotkey. Free.
- Ask box: ask Claude (Sonnet by default) a question about your screen and your recent
  reading.
- Cards can carry one of three actions: change one Excel cell (with undo), copy text, open
  a note. An action runs only when you click Implement, or when a voice assistant you
  connected writes a "do" line (see [docs/voice-integration.md](docs/voice-integration.md)).
  Nothing else is ever done on your PC.
- An on-screen pointer (ring, arrow, bubble) that shows where a card is about.
- Spoken notes and panel buttons by voice, if you connect a voice assistant (optional,
  see below).
- Day and week review, counted locally from a text-only activity journal.
- Presenter mode: bigger text and private cards shown as titles only while you share
  your screen. Can switch on by itself when Zoom, Teams or Meet is sharing.
- Model tour: the pointer walks through the key cells of the Excel sheet in front.
- Model check: a free, local check of the Excel model in front. When its cells change, it
  looks for common modelling mistakes (a number typed into a formula, a cell that breaks
  its row's pattern, a total that leaves out a line, a balance sheet that does not balance,
  a rate typed as 8 instead of 8%, a circular reference with no switch, and more) and shows
  at most three new findings as cards, with "Show all" for the full list. No call to
  Claude, and it never changes a cell. On by default; `[model_check] enabled = false`
  turns it off.
- A read-only MCP connector so Claude chats and Claude Code can search your notes. MCP
  (Model Context Protocol) is the standard way Claude apps call local tools.
- A "Better prompt" card for the prompt you are typing into Claude (optional, needs a
  separate local tool called Relay).
- A daily spending cap on Claude calls.

## How it works

1. The watcher checks the window in front a few times a second. Before anything else, the
   privacy block list is checked (see Privacy). A blocked window is never captured.
2. If you used the keyboard or mouse and the window changed enough, a free local gate
   runs: Windows OCR reads the window in memory, and the text is checked for secrets such
   as API keys and card numbers. If the words did not really change, no paid look happens.
3. Otherwise a look is sent to Claude (Haiku by default): a shrunk picture of that window,
   or for many text cards only the text the PC read.
4. Claude's answer is checked locally (for example, a quote is shown only if it is really
   in your note) and becomes a card. The model has no tools. It can describe an action on
   a card, but only `secondbrain\actions.py` can carry one out, and only on your click (or a
   "do" line from a voice assistant you connected).
5. Pages you read are saved to `vault\` as Markdown files. The search index
   (`vault\.index.db`) and the meaning vectors (`vault\.vectors.npz`) are rebuilt from
   those files, so the Markdown files are the truth.

## Requirements

- Windows 10 or 11 (the app uses Windows screen capture, Windows OCR, Excel through COM,
  and Windows window and monitor calls). On Linux and macOS the tests, the MCP connector
  and `--shot` run; the app itself does not.
- Python 3.12, 3.13 or 3.14 (tested). Newer Python versions may not install until every
  package has a build for them (Python 3.15 lacks onnxruntime, which runs the search model).
- An Anthropic API key. The app reads it from the environment variable
  `SECOND_BRAIN_API_KEY` (the name can be changed under `[api]` in `config.toml`).
- Disk: the Python packages (including PySide6) take a few hundred MB. The embedding
  model is about 67 MB.
- Optional: Microsoft Excel, for the Excel features.
- Optional: English Windows OCR language pack. Windows OCR uses the languages installed
  on your PC. English is the only language this project was used and tested with.

## Install

These steps are for Windows. On Linux or macOS the app does not run (it prints a message
and exits with code 2), but the tests, the MCP connector and `--shot` do: see "Running the tests"
below.

Open a Command Prompt in the folder where you want it. The steps use the Python launcher
`py`, which comes with Python from python.org. `py -0` lists the Python versions you have;
pick 3.12, 3.13 or 3.14, and put that version in the `py -3.14` line below (for example
`py -3.13`).

```
git clone https://github.com/chirag9849/second-brain-public.git second-brain
cd second-brain
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy config.example.toml config.toml
```

Fetch the embedding model once (it prints its size first, and skips if it is present):

```
.venv\Scripts\python tools\fetch_models.py
```

If you skip this, the app downloads the model itself the first time it needs it. The MCP
connector never downloads it.

Save your API key (then open a new Command Prompt, because running programs do not see
a key saved later in their own window):

```
setx SECOND_BRAIN_API_KEY "your-key-here"
```

Edit `config.toml`. See Settings below.

## First run

Start with the demo. It shows the panel with sample cards, watches nothing and makes no
paid calls:

```
.venv\Scripts\python -m secondbrain --demo
```

Then run it for real:

```
.venv\Scripts\python -m secondbrain
```

Other commands:

```
.venv\Scripts\python -m secondbrain --status
.venv\Scripts\python -m secondbrain --stop
.venv\Scripts\python -m secondbrain --dry-run
.venv\Scripts\python -m secondbrain --show-pointer
.venv\Scripts\python -m secondbrain --shot panel.png
```

- `--status` says whether it is running. `--stop` closes the running copy.
- `--dry-run` watches the real screen (pictures stay in memory) but sends nothing to
  Claude.
- `--show-pointer` has the running copy show its pointer once, with a made-up card.
- `--shot out.png` draws the panel with sample cards into a picture and exits.

There is also a tray icon with switches (pause, screen sharing, presenter mode).

## Hotkeys

Defaults, set under `[hotkey]` in `config.toml` (use `""` for none):

| Keys | Action |
|------|--------|
| `ctrl+alt+b` | Pause or resume watching |
| `ctrl+alt+f` | Search your notes (free) |
| `ctrl+alt+a` | Ask Claude about your screen and reading |

## Settings

`config.example.toml` lists every section with a one-line explanation. Anything you leave
out falls back to the defaults in `secondbrain\config.py`. `config.toml` is yours and is
not part of the repository. Restart Second Brain after a change.

Worth setting first:

- `[screens]` and `[panel]`: which screen the panel lives on and where it goes while you
  work there. By default screens are numbered left to right and screen 1 is the leftmost.
  With one screen only, the panel stays where it is.
- `[owner] about`: one or two lines about you and your work, sent with each look so the
  suggestions fit you. Empty by default.
- `[spend]`: the daily cap.
- `[models]`: which Claude model does what.
- `[privacy]`: add your own apps, sites and window titles to the block list.
- `[better_prompt] enabled`: off in the example; set it to `true` if you run Relay.
- `[model_check] enabled`: the free Excel model check, on by default. Its limits (how often
  a workbook is checked, how large a workbook it reads, how long a run may take) are in
  `secondbrain\config.py`.

## Cost

You pay Anthropic for the calls. Second Brain keeps a ledger (`data\spend.jsonl`) and a
daily cap.

- The cap is in Indian rupees (INR): `daily_cap_inr = 25` by default (about USD 0.28), with
  `usd_to_inr = 88` to convert the models' dollar prices. Change both to suit you. When the
  cap is reached, watching pauses for the day. `daily_cap_inr = 0` means no cap at all,
  not "spend nothing": to spend nothing, use `--dry-run`. An optional higher cap for the
  first days is `boost_cap_inr` and `boost_until` (a date written as YYYY-MM-DD).
- Prices in `secondbrain\spend.py` (checked 2026-11-19), in US dollars per million tokens:
  Haiku 5.5 is 0.10 in and 0.50 out, Sonnet 5.5 is 2.00 in and 10.00 out. Check Anthropic's
  current prices, because they change.
- By default Haiku watches and writes cards and summaries, and Sonnet answers your typed
  questions. A "Better prompt" card or a tour costs about Rs 0.02 (the code's own estimate).
  There is no measured cost per day in this repository. Use `--dry-run` first and then
  watch the ledger.
- Today's cost by kind of call:

```
.venv\Scripts\python scripts\spend_report.py
```

The free parts are the local gate, search, the Excel model check, and the MCP connector.

## Privacy

Never looked at. Before any picture is taken, the window in front is checked against a
block list (`secondbrain\privacy.py`). It blocks, among others: banking sites, password
managers, private (incognito) windows, sign-in pages, payment pages, verification-code
pages, Windows security prompts and files that look like secrets. WhatsApp and email are
allowed. You can add to the list or allow things off it in `config.toml`. If the list fails
to load, nothing is watched. Games are not watched. A gate also checks the OCR text for
keys and card numbers before any picture is sent.

What leaves your PC goes to the Claude API, with two exceptions:

- To the website of a page you read: Second Brain downloads that page itself (one plain
  web request, no cookies) to save its full text. The site sees the request and your IP
  address, as it did when you opened the page. Sign-in, payment and other blocked pages
  are never fetched.
- To Hugging Face, once: the download of the embedding model.

What goes to the Claude API:

- A shrunk picture (long edge 1280 pixels) of the window in front, for looks. For many
  text cards, the text the PC read from the screen instead of the picture.
- For Excel, the formulas and cells in view of the open workbook (read only).
- The window title and the page address of the window in front, with each look.
- Passages from your notes that match the screen, your `[owner] about` text, recent card
  headlines, and your typed questions.
- Page text for saved articles, to write a summary.
- If you connect a voice assistant: the last few things you said to it (up to five
  lines), as context with each look and question.
- The day and week review: the counted facts from the activity journal (time per app,
  what you were doing, titles of saved articles, card headlines you kept).
- The "Better prompt" card, if Relay is running: the draft you are typing into Claude.
- The model tour: the label, value and formula of each cell it walks through.

Screen text, voice lines, typed questions and Relay drafts are checked locally first:
text that looks like an API key, a private key or a card number is not sent.

Stays on your PC:

- Screenshots are kept in memory only and are never written to disk.
- Your notes (`vault\`), the logs, the spend ledger, the activity journal file and the
  voice assistant file (`data\`). Both folders are git-ignored.
- Search and meaning vectors: computed locally.
- The Excel model check: it reads the workbook in front on your PC and sends nothing. The
  block list is checked on the workbook's name and path before anything is read. The
  activity journal keeps only which check fired, how severe it was, a short fingerprint
  of the file name (never the name) and which button you pressed. Its cards show as
  titles only in presenter mode.
- The MCP connector sends nothing anywhere except to the Claude chat that asked it a
  question, and only for what that question found.

Anything that can write to `data\heard.jsonl` can trigger the three card actions with a
"do" line, the same as a click on Implement. Only connect voice assistants and scripts
you trust.

Second Brain's own windows are painted out of every picture, so the model does not read its own
cards. The panel is shown in screen shares by default (tray switch, and `in_screen_shares`
in the config).

## Optional: use it from Claude (MCP)

A small read-only connector lets Claude chats and Claude Code search your saved notes. See
[docs/connector.md](docs/connector.md) for the tools, what it can and cannot see, and how to register it.

## Optional: voice assistant

Second Brain reads one JSON line per spoken thing from `data\heard.jsonl`. Any voice
assistant or script can write there to pause, search, take a note, ask a question, switch
presenter mode and so on. The original was built with a personal assistant called Jarvis.
The line format is in [docs/voice-integration.md](docs/voice-integration.md).

## Optional: Relay, the "Better prompt" card

While Claude is in front, Second Brain can ask a separate local tool called Relay for the
draft you are typing, and show a clearer version as a card with a Copy button. Relay is not
included in this repository and is not needed. The app asks it at
`http://127.0.0.1:8765/draft` and does nothing when Relay is not there. It is off in
`config.example.toml`; to turn it on, set `enabled = true` under `[better_prompt]`.

## Limits

- The app runs on Windows only. On Linux or macOS the tests, `python -m secondbrain --help`,
  `--shot` and the MCP connector (`python -m secondbrain.mcp_server`) run; the app itself
  stops with a message.
- It costs money, by the Claude call. Set the cap before leaving it on.
- Windows OCR quality depends on your installed language packs. English is the tested
  language.
- Early version. Built and tested on the author's own PC, so other setups may show problems.
- It looks at what you read. Use the block list, pause it (`ctrl+alt+b`), or stop it for
  anything private.
- The model's suggestions can be wrong. Check a card before you click Implement.

## Running the tests

On Windows:

```
.venv\Scripts\python -m unittest discover -s tests
```

On Linux or macOS (the app itself does not run there, but the tests do), with Python
3.12, 3.13 or 3.14 (`python3 --version` shows which one you have):

```
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-cloud.txt
python -m unittest discover -s tests
```

`requirements-cloud.txt` holds the same packages minus the Windows-only ones, pinned to the
tested versions. The suite has about 830 tests and takes about a minute. On Linux about 37 are
skipped, because they call Windows itself (window functions, COM, OCR). The Qt tests run
offscreen, so they need no display (on a bare Linux server they need the `libEGL` system
library). Lines such as "This plugin does not support raise()" and a few warnings in the
output are expected. The tests never call Claude, never touch your `vault\` or `data\`, and never
capture a real window.

## Files that are not in this repository

- `.venv\`: made by the install steps above.
- `models\`: the embedding model (BAAI/bge-small-en-v1.5, about 67 MB).
- `vault\`, `data\`: your saved reading, notes, logs and ledger.
- `config.toml`: your own settings. Copy `config.example.toml`.

## Uninstall

Second Brain keeps everything in its own folder, except the API key you saved with
`setx` and the connector entries you may have added for Claude.

1. Close it: `.venv\Scripts\python -m secondbrain --stop`.
2. If you registered the connector: run `claude mcp remove second-brain -s user` for
   Claude Code, and `.venv\Scripts\python scripts\connect_claude.py --remove` for the
   Claude desktop app (see `docs\connector.md`).
3. Remove the saved key: `reg delete HKCU\Environment /v SECOND_BRAIN_API_KEY /f`.
4. Copy `vault\` somewhere else if you want to keep your notes.
5. Delete the folder.

## Licence

MIT. See [LICENSE](LICENSE). Changes by version are in [CHANGELOG.md](CHANGELOG.md).

The packages it installs keep their own licences. Two are worth knowing: PyMuPDF, which
reads PDF files, is under the GNU AGPL 3.0 (or a paid licence from Artifex), and PySide6,
which draws the panel, is under the GNU LGPL 3.0. If you hand the app on together with
these packages, their terms apply to them.
