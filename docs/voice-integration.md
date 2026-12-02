# Voice integration

Second Brain has no microphone code. It reads one text file, `data\heard.jsonl`, and any
voice assistant (or any script) can append lines to it. The original author used a
personal voice assistant called Jarvis; nothing here depends on it.

The file is created in the `data` folder next to the app when something first writes to
it. Second Brain checks it once a second. Lines written before the app started are not
replayed. If the file is replaced by a smaller one, reading starts again from the top.

## Line format

One JSON object per line, UTF-8, ending with a newline. Fields:

| Field   | Meaning |
|---------|---------|
| `kind`  | What this line is (table below). Missing means `"heard"`. |
| `text`  | The words, or an argument for the command. Optional for most kinds. |
| `which` | Only for `do`: which suggestion, counted from the newest (1 = newest). |
| `t`     | A timestamp. Free text. Ignored by the app, useful in the file. |

A line is read once it ends with a newline, so a line still being written waits for
the next check. A line that is not valid JSON is skipped and logged. Save the file as
UTF-8: in Windows PowerShell 5, `>>` writes UTF-16, which the app skips.

## Kinds

Panel buttons by voice. These work even while watching is paused:

| `kind`       | What it does | `text` |
|--------------|--------------|--------|
| `pause`      | Pause watching | not used |
| `resume`     | Resume watching | not used |
| `search`     | Search your notes (free) | the words to search for |
| `clear`      | Clear the cards | not used |
| `bring_back` | Bring back cards you just removed | not used |
| `show_me`    | Show the pointer for the newest card that has a place on screen | not used |
| `open_note`  | Open the newest card's note in the panel | not used |
| `note`       | Save a spoken note (in `vault\Noted\`) with what was on screen | your words |
| `review`     | Show the day or week review | `day` or `week` |
| `tour`       | Start the model tour through the key Excel cells | not used |
| `presenter`  | Presenter mode | `on`, `off`, or empty to switch |

Other kinds:

| `kind`  | What it does |
|---------|--------------|
| `ask`   | A question for Claude. It is answered with a card (uses the `[models] ask` model and counts in the daily cap). Ignored while paused. |
| `do`    | "Implement that": carries out the action of the newest card that has an Implement button (`which` picks another). Only the three actions in `secondbrain\actions.py` exist: one Excel cell change with undo, copy text, open a note. |
| `heard` | Something the user said. It is kept as short context for the next looks and never shown. Ignored while paused. A sentence such as "move my second brain to my third monitor" also moves the panel (screen numbers: see `[screens]` in the config). |
| `pointer_demo` | Shows the pointer once with a made-up card. `python -m secondbrain --show-pointer` writes this line. |

## Examples

```json
{"t": "2026-12-02 10:15:00", "kind": "pause"}
{"t": "2026-12-02 10:16:00", "kind": "search", "text": "discounted cash flow"}
{"t": "2026-12-02 10:17:00", "kind": "note", "text": "check the churn number with finance"}
{"t": "2026-12-02 10:18:00", "kind": "review", "text": "day"}
{"t": "2026-12-02 10:19:00", "kind": "presenter", "text": "on"}
{"t": "2026-12-02 10:20:00", "kind": "ask", "text": "what does this formula do?"}
{"t": "2026-12-02 10:21:00", "kind": "do", "which": 1}
```

From a Windows command prompt, a quick test (the running Second Brain must be started
first; write from the project folder):

```
python -c "import json,time; open('data/heard.jsonl','a',encoding='utf-8').write(json.dumps({'t':time.strftime('%Y-%m-%d %H:%M:%S'),'kind':'pause'})+'\n')"
```

## Notes for assistant authors

- Append only. Open the file in append mode, write the whole line and the newline in one
  write.
- Text that looks like a secret (a key, a card number) or comes from a blocked context is
  dropped before it is kept as context.
- Voice commands for the panel are reversible or read-only. `do` is the one that changes
  something, and only through the three actions above.
- A `do` line works like a click on Implement, with no click. Anything that can write to
  `data\heard.jsonl` can trigger it, so only let programs you trust write there.
