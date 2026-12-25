# Changelog

## Unreleased

Changed:

- The MCP connector uses much less memory when idle (about 60 MB instead of 700 MB on a
  16-thread PC). It loads the meaning model at the first search and drops it after 10
  minutes without one. Until the model is ready, a search uses words alone.
- The MCP connector answers sooner when its files are on a slow disk.

## v0.3.1 - 2026-12-04

This release fixes one behaviour. Your `config.toml` and your notes load unchanged.

Fixed:

- A card you dismiss with the X stays gone after a restart. Second Brain keeps a small
  store of dismissed cards in `data/` (at most 500 entries, kept for 365 days). A new idea
  or card that matches a dismissed headline is dropped. A model check finding is matched by
  the workbook path, the finding and its description, so a finding that changed may show
  again. "Clear" does not count as a dismissal, and "Bring back" after an X undoes it.
- `[recall] dismiss_is_final` (default `true`) controls this; `false` keeps the old
  behaviour of skipping a card for the session only.
- To forget every dismissed card, stop Second Brain and run
  `python -m secondbrain --forget-dismissed`.

## v0.3.0 - 2026-12-04

This release adds the model check. Your `config.toml` and your notes load unchanged.

New:

- Model check: a free, local check of the Excel model in front (`secondbrain\modelcheck.py`
  and `secondbrain\modelcalc.py`). When the workbook's cells change, it reads its formulas
  and values and looks for common mistakes in valuation, three-statement, buyout and budget
  models: numbers typed into formulas, pattern breaks, sums that leave out or double-count
  a line, pasted values, circular references without a switch, balance sheet, cash and
  retained earnings checks, signs and units, references to blanks, text, other files or
  hidden places, rates from the wrong year, terminal growth at or above the discount rate,
  and inputs never used. At most three new findings become cards per run; "Show all" opens
  the full list. No call to Claude and nothing is sent; it never changes a cell.
- On by default. `[model_check] enabled = false` in `config.toml` turns it off, and "Never
  for this app" on one of its cards turns it off until the next start.
- Limits keep it light on large workbooks: a hard time and memory allowance per run, a
  size cap checked before anything is read, and a workbook is checked at most every 20
  seconds (a change inside that gap is checked when it ends). Excel is only read while it
  is ready, never during a cell edit or a dialog.
- Privacy: the block list is checked on the workbook's name and path before any read. The
  activity journal keeps ids, counts and a file-name fingerprint only. In presenter mode
  its cards show as titles only.
- Scripts: `scripts\make_model_tests.py` makes made-up test workbooks,
  `scripts\eval_modelcheck.py` and `scripts\stress_modelcheck.py` measure the check on
  them, and `scripts\modelcheck_week.py` counts what happened to its cards from the journal.

## v0.2.1 - 2026-12-03

This release fixes bugs and closes privacy gaps. Your `config.toml` and your notes load
unchanged.

Fixes:

- Secrets check: OpenAI project and service keys, Google, GitHub (fine-grained and OAuth),
  Stripe, Slack, Hugging Face and Groq keys are now caught. Before, a screen or note holding
  one of them could be sent to Claude.
- `config.toml`: a file saved with a BOM or as UTF-16 (what Notepad and Windows PowerShell 5
  often write) is read. A single string where a list belongs (for example
  `extra_sites = "mybank.example"`) becomes a one-item list instead of silently turning the
  block off. A value of the wrong type keeps its default, and the panel says so.
- Spend cap: `boost_until` must be a date written as YYYY-MM-DD. A date in another form is
  ignored with a warning, instead of making the boost last for ever. The cap is read again
  each day, so a boost ends on time while the app keeps running. The README and the example
  config say that `daily_cap_inr = 0` means no cap at all.
- Search of your notes (free) now works in `--dry-run`, in `--demo` and without an API key.
- `data\heard.jsonl`: a line still being written waits for the next read, and a BOM, a
  UTF-16 line or an overflowing number no longer jams or drops the inbox.
- MCP connector: `~` and environment variables in the vault path are expanded, and a vault
  folder that does not exist is reported with its path instead of looking like an empty
  vault. Its text for Claude names "the owner" and "their own words".
- `scripts/connect_claude.py`: a config with a BOM, broken JSON or a null `mcpServers` is
  left unchanged with a message, and it stops with a message if the `.venv` Python is missing.
- Saving a screenful into a long note no longer takes many seconds on number tables.
- Article reader: a page full of unclosed `<script`, `<!--` or `<` tags no longer stalls
  the reader (a 3 MB page could take hours; now well under a second). The text it finds
  is the same as before.
- Saved page addresses leave out a user name and password (`user:pw@`) and query keys that
  carry a sign-in or share secret (`access_token`, `token`, `sig`, `X-Amz-Signature` and
  similar). Before, such a secret was written into the note and shown by the MCP connector.
- Excel card actions: a formula that sends cell data to an outside service (`PY`,
  `COPILOT`, `TRANSLATE`, `DETECTLANGUAGE`), calls add-in code (`_xll.`) or holds a line
  break is not offered.
- Secrets check: card numbers grouped with non-breaking or narrow spaces are caught, like
  those grouped with plain spaces.
- Spend cap: `daily_cap_inr` or `boost_cap_inr` set to `nan`, `inf` or a negative number
  used to switch the cap off without a word. The default is used and the panel says so.
- `--shot` runs on Linux and macOS too. A name without an ending gets `.png`, a missing
  folder is refused with a message, and the pointer picture is named `<name>-pointer.png`.
- The prompts sent to Claude name "the user" instead of "he" or "the owner", and carry no
  private remarks. (v0.2.0 made this change for the MCP connector only.)

Other changes:

- `python -m secondbrain --version` prints the version. The package version now matches
  the release (it said 0.1.0 in v0.2.0).
- `suite.json`: how the friend Suite installs, starts and stops Second Brain. Its box is
  not ticked by default, because the app sends screen pictures to Claude.
- Removed `pymupdf4llm` from the requirements: nothing imported it.
- `requirements.txt` has a lower bound at each tested version and an upper bound below the
  next major version.
- The privacy tests build their fake keys at run time, so secret scanners report nothing.
- `config.example.toml`: the "Better prompt" card (needs Relay) is off for new users.
- README: a picture of the panel (made-up content, drawn by `scripts/readme_image.py`); the
  tested Python versions (3.12 to 3.14); the privacy list names everything that is sent; an
  exact note on what can run a card's action; new Uninstall section; a note on the licences
  of PyMuPDF (AGPL 3.0) and PySide6 (LGPL 3.0); test badge.
- Tests run on GitHub Actions in the public repository (Linux, Python 3.12, 3.13 and 3.14,
  tested and newest packages, and weekly).

## v0.2.0 - 2026-12-02

- Tests run on Linux and macOS too: the Windows-only parts load lazily. All 717 tests pass
  there, with 37 skipped that need Windows itself.
- `requirements.txt` marks the Windows-only packages, so it installs anywhere.
- On a system other than Windows, `python -m secondbrain` stops with a clear message.
- The MCP connector's text for Claude no longer assumes one user's pronouns.
- README rewritten for new users: what it does, requirements, install, first run, cost,
  privacy, limits and tests.
- Neutral `config.example.toml` and config comments. Screens are numbered left to right by
  default (`by_refresh = []`). The example no longer sets a higher first-days spending cap.
- Voice integration documented (`docs/voice-integration.md`): the `data\heard.jsonl` line format.
- Connector doc made general (how to register it, no machine-specific paths).

## v0.1.0 - 2026-12-02

First public version. It was never tagged or released on its own: v0.2.0 replaced it the
same day.

- Floating panel that watches the screen you work on and saves what you read.
- Short pointers and suggestions as cards, with a spending cap per day.
- Local search over saved reading and notes, by words and by meaning (small local model).
- Ask box and hotkeys for search and asking Claude about the screen.
- Presenter mode and model tour.
- MCP server so Claude chats and Claude Code can search your saved reading (read-only).
- Privacy filters: banking, password managers, incognito and sign-in pages are never read.
