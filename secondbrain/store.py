"""The vault: plain Markdown notes plus a SQLite FTS5 search index.

The Markdown files are the source of truth. They open in Obsidian and can be
edited by hand. The index in root/.index.db can always be rebuilt from them.
Standard library only.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

log = logging.getLogger("secondbrain.store")

__all__ = ["Note", "Passage", "Vault", "canonical_url", "slugify"]

SCHEMA_VERSION = 1
CHUNK_MAX_WORDS = 220
SIMILAR = 0.9
MAX_TERMS = 12
JOURNAL_DIR = "Journal"
UNSORTED = "Unsorted"

_TRACKING = {"fbclid", "gclid", "ref", "ref_src", "mc_cid", "mc_eid", "igshid", "si"}
# Query keys that carry a sign-in or a share secret. They are left out of a saved address
# so the secret does not end up in a note file, the index or the notes connector.
_SECRET_KEYS = {
    "access_token", "id_token", "refresh_token", "token", "auth", "auth_token",
    "authorization", "password", "passwd", "pwd", "secret", "client_secret", "api_key",
    "apikey", "sig", "signature", "x-amz-signature", "x-amz-credential",
    "x-amz-security-token", "x-goog-signature", "x-goog-credential", "sessionid",
    "session_id", "jsessionid",
}

_STOP = set("""
a about above after again against all also am an and any are aren't as at be because been
before being below between both but by can can't cannot could couldn't did didn't do does
doesn't doing don't down during each few for from further had hadn't has hasn't have haven't
having he her here hers herself him himself his how i if in into is isn't it it's its itself
just let's me more most mustn't my myself near no nor not now of off on once only or other
ought our ours ourselves out over own same she should shouldn't so some such than that that's
the their theirs them themselves then there there's these they this those through to too under
until up very was wasn't we were weren't what what's when where which while who whom why will
with won't would wouldn't you your yours yourself yourselves s t d ll m o re ve y
""".split())

_KNOWN_KEYS = ("id", "kind", "title", "url", "topic", "entities", "source",
               "first_read", "last_read", "visits", "topics")
_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(.*)$")
_SECTION_RE = re.compile(r"^##\s+(summary|key\s+points?|text)\s*#*\s*$", re.IGNORECASE)
_SENT_RE = re.compile(r"(?<=[.!?।॥])\s+|\s*\n\s*")
_WIN_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                 *(f"lpt{i}" for i in range(1, 10))}


# ---------------------------------------------------------------- data types

@dataclass
class Note:
    id: str
    kind: str
    title: str
    url: str | None
    topic: str
    entities: list[str]
    source: str
    summary: str
    key_points: list[str]
    text: str
    first_read: str
    last_read: str
    visits: int
    path: Path


@dataclass
class Passage:
    note_id: str
    title: str
    topic: str
    url: str | None
    text: str
    score: float
    last_read: str
    path: Path


@dataclass
class _Parsed:
    note: Note
    extras: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- helpers

def canonical_url(url: str | None) -> str | None:
    """Return the canonical form of a url, or None for an empty one."""
    u = (url or "").strip()
    if not u:
        return None
    if "://" not in u:
        u = "https://" + u.lstrip("/")
    try:
        parts = urlsplit(u)
    except ValueError as exc:
        log.warning("could not parse url %r: %s", u, exc)
        return u
    netloc = parts.netloc.lower().rpartition("@")[2]   # never keep "user:password@"
    if netloc.startswith("www."):
        netloc = netloc[4:]
    kept = []
    for pair in parts.query.split("&"):
        if not pair:
            continue
        key = pair.split("=", 1)[0].lower()
        if key.startswith("utm_") or key in _TRACKING or key in _SECRET_KEYS:
            continue
        kept.append(pair)
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), netloc, path, "&".join(kept), ""))


def slugify(title: str) -> str:
    """ASCII lower-case slug with hyphens, max 60 chars. May be empty."""
    s = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:60].rstrip("-")


def _clean_line(s: str | None) -> str:
    return " ".join((s or "").split())


def _note_id(canon: str | None, title: str) -> str:
    if canon:
        key = canon
    else:
        # The slug names a file: ASCII only and 60 characters at most. Where it leaves
        # something out ("... Capital Structure Part 1" and "Part 2", or two Hindi titles
        # that share the word GDP) the whole folded title is the key, or the two would be
        # one note.
        folded = " ".join(title.casefold().split())
        key = "title:" + (folded if _slug_loses(title) else slugify(title))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _slug_loses(title: str) -> bool:
    plain = unicodedata.normalize("NFKD", title or "")
    return len(slugify(title)) >= 60 or not slugify(title) or any(
        ord(ch) > 127 and unicodedata.category(ch)[0] in "LN" for ch in plain)


def _old_title_id(title: str) -> str:
    """The id a note without an address got before 2026-12-22 (from the cut slug)."""
    return hashlib.sha1(("title:" + slugify(title)).encode("utf-8")).hexdigest()[:12]


def _file_slug(title: str, nid: str) -> str:
    slug = slugify(title) or f"note-{nid[:6]}"
    # "con.md", "nul.md" ... are device names on Windows: the save would fail.
    return slug + "_" if slug.lower() in _WIN_RESERVED else slug


def _folder_name(topic: str) -> str:
    name = _WIN_BAD.sub("-", topic).strip().rstrip(". ")
    if not name:
        return UNSORTED
    if name.lower() in _WIN_RESERVED:
        name += "_"
    return name


def _paragraphs(text: str | None) -> list[str]:
    if not text:
        return []
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for block in re.split(r"\n[ \t]*\n", t):
        p = "\n".join(line.rstrip() for line in block.split("\n")).strip()
        if p:
            out.append(p)
    return out


def _norm(p: str) -> str:
    return " ".join(p.casefold().split())


# Two long paragraphs 90% alike letter by letter share many of their words. Comparing
# word sets first skips the slow letter-by-letter comparison for paragraphs that can't be
# a match (tables of numbers took 20 s and more to merge, holding the vault's lock).
# Short paragraphs always get the full comparison: one misread word changes most of them.
_WORDS_SHARED = 0.25
_WORDS_MIN = 30


def _words(n: str) -> frozenset:
    return frozenset(re.findall(r"\w+", n))


def _same_numbers(a: str, b: str) -> bool:
    """Two paragraphs that read alike but give other figures ("Rs 1,240 crore in March",
    "Rs 1,385 crore in June") are two facts. One figure apart in a long paragraph is taken
    for a misread digit."""
    x, y = (Counter(re.sub(r"[.,]", "", m) for m in re.findall(r"\d[\d.,]*", t)) for t in (a, b))
    apart = max(sum((x - y).values()), sum((y - x).values()))
    return apart == 0 or (apart == 1 and min(len(a.split()), len(b.split())) >= _WORDS_MIN)


def _is_known(n: str, norms: list[str], normset: set[str], words: list | None = None) -> bool:
    if n in normset:
        return True
    ln = len(n)
    mine = _words(n) if words is not None else None
    for i, e in enumerate(norms):
        le = len(e)
        # A partial screen capture of a paragraph we already hold counts as known.
        if ln >= 40 and ln < le and n in e:
            return True
        if 2.0 * min(ln, le) / (ln + le) < SIMILAR:
            continue
        if mine is not None:
            theirs = words[i]
            fewer = min(len(mine), len(theirs))
            if fewer >= _WORDS_MIN and len(mine & theirs) < _WORDS_SHARED * fewer:
                continue
        sm = difflib.SequenceMatcher(None, n, e, autojunk=False)
        if (sm.real_quick_ratio() >= SIMILAR and sm.quick_ratio() >= SIMILAR
                and sm.ratio() >= SIMILAR and _same_numbers(n, e)):
            return True
    return False


def _merge_paragraphs(existing: list[str], new: list[str]) -> tuple[list[str], int]:
    result = list(existing)
    norms = [_norm(p) for p in existing]
    normset = set(norms)
    words = [_words(n) for n in norms]
    added = 0
    for p in new:
        n = _norm(p)
        if not n or _is_known(n, norms, normset, words):
            continue
        cut = next((i for i, e in enumerate(norms) if len(e) >= 40 and n.startswith(e)), None)
        if cut is not None:
            # The bottom of the last screen cut this paragraph short; now it is whole.
            normset.discard(norms[cut])
            result[cut], norms[cut], words[cut] = p, n, _words(n)
            normset.add(n)
            added += 1
            continue
        result.append(p)
        norms.append(n)
        normset.add(n)
        words.append(_words(n))
        added += 1
    return result, added


def _word_count(s: str) -> int:
    return len(s.split())


def _split_long(para: str) -> list[str]:
    """Split one long paragraph on sentence ends. Pieces are exact slices."""
    spans = []
    prev = 0
    for m in _SENT_RE.finditer(para):
        if m.start() > prev:
            spans.append((prev, m.start()))
        prev = m.end()
    if prev < len(para):
        spans.append((prev, len(para)))
    fine = []
    for s, e in spans:
        words = [(m.start() + s, m.end() + s) for m in re.finditer(r"\S+", para[s:e])]
        if not words:
            continue
        if len(words) <= CHUNK_MAX_WORDS:
            fine.append((s, e, len(words)))
        else:
            for i in range(0, len(words), CHUNK_MAX_WORDS):
                grp = words[i:i + CHUNK_MAX_WORDS]
                fine.append((grp[0][0], grp[-1][1], len(grp)))
    out = []
    start = end = None
    count = 0
    for s, e, w in fine:
        if start is not None and count + w > CHUNK_MAX_WORDS:
            out.append(para[start:end])
            start, count = None, 0
        if start is None:
            start = s
        end = e
        count += w
    if start is not None:
        out.append(para[start:end])
    return out


def _chunk_section(text: str) -> list[str]:
    units = []
    for para in _paragraphs(text):
        if _word_count(para) <= CHUNK_MAX_WORDS:
            units.append(para)
        else:
            units.extend(_split_long(para))
    chunks: list[str] = []
    cur: list[str] = []
    count = 0
    for u in units:
        w = _word_count(u)
        if cur and count + w > CHUNK_MAX_WORDS:
            chunks.append("\n\n".join(cur))
            cur, count = [], 0
        cur.append(u)
        count += w
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


def _note_chunks(note: Note) -> list[str]:
    head = []
    if note.summary.strip():
        head.append(note.summary.strip())
    if note.key_points:
        head.append("\n".join(f"- {k}" for k in note.key_points))
    return _chunk_section("\n\n".join(head)) + _chunk_section(note.text)


def _tokens(s: str) -> list[str]:
    """Split on anything that is not a letter, mark or number. Lower-cased."""
    buf = []
    for ch in s:
        cat = unicodedata.category(ch)
        buf.append(ch if cat[0] in "LMN" else " ")
    return "".join(buf).casefold().split()


def _keep_term(t: str) -> bool:
    return t not in _STOP and (len(t) > 1 or t.isdigit()) and len(t) <= 64


# "M&A", "R&D", "S&P", "P/E", "D/E": letters that mean nothing apart, and which the index
# holds as neighbouring one-letter words.
_LETTERS = re.compile(r"(?<!\w)[^\W\d_](?:\s?[&/]\s?[^\W\d_])+(?!\w)")


def build_match(query) -> str:
    """Build a safe FTS5 MATCH string. Every term is quoted and OR-ed."""
    if isinstance(query, str):
        items, phrases = [query], False
    elif isinstance(query, (list, tuple, set)):
        items, phrases = list(query), True
    elif query is None:
        return ""
    else:
        items, phrases = [str(query)], False
    terms: list[str] = []
    seen = set()

    def add(t: str) -> None:
        if t not in seen and len(terms) < MAX_TERMS:
            seen.add(t)
            terms.append(t)

    for item in items:
        if len(terms) >= MAX_TERMS:
            break
        if item is None:
            continue
        toks = _tokens(str(item)[:5000])
        joined = [_tokens(m) for m in _LETTERS.findall(str(item)[:5000])]
        if not phrases or not any(_keep_term(t) for t in toks):
            for letters in joined:
                add(" ".join(letters))
        if not phrases or len(toks) == 1:
            for t in toks:
                if _keep_term(t):
                    add(t)
        elif toks:
            if not any(_keep_term(t) for t in toks):
                continue
            # A phrase keeps its stop words so word order still matches.
            add(" ".join(t for t in toks[:8] if len(t) <= 64))
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


# ---------------------------------------------------------------- file format

def _fm_str(v: str) -> str:
    if (v == "" or any(c in v for c in ':"\'#') or v[0] in "[{-&*!|>%@`"
            or v != v.strip()):
        return json.dumps(v, ensure_ascii=False)
    return v


def _decode_scalar(v: str):
    v = v.strip()
    if v.startswith('"'):
        try:
            return json.loads(v)
        except ValueError:
            return v.strip('"')
    if len(v) >= 2 and v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'")
    if v.startswith("["):
        try:
            val = json.loads(v)
            if isinstance(val, list):
                return [str(x) for x in val]
        except ValueError:
            pass
        inner = v[1:-1] if v.endswith("]") else v[1:]
        return [x.strip().strip("\"'") for x in inner.split(",") if x.strip().strip("\"'")]
    return v


def _as_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v).strip()


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [_clean_line(str(x)) for x in v if _clean_line(str(x))]
    s = str(v).strip()
    return [s] if s else []


def _split_front_matter(raw: str) -> tuple[list[str], str] | None:
    raw = raw.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    lines = raw.split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or lines[i].strip() != "---":
        return None
    for j in range(i + 1, len(lines)):
        if lines[j].strip() in ("---", "..."):
            return lines[i + 1:j], "\n".join(lines[j + 1:])
    return None


# A spoken note ("Build the hey jarvis note this thing"): one file per
# note under Noted/. Note.summary holds his words exactly, Note.text what was on screen.
NOTED_KIND = "noted"
NOTED_DIR = "Noted"
NOTED_SAID = "## You said"
NOTED_SCREEN = "## On screen"


def _parse_noted(rest: list[str]) -> tuple[str, str]:
    said: list[str] = []
    screen: list[str] = []
    cur = screen
    for line in rest:
        head = line.strip().lower()
        if head == NOTED_SAID.lower():
            cur = said
            continue
        if head == NOTED_SCREEN.lower():
            cur = screen
            continue
        cur.append(line.rstrip())
    return "\n".join(said).strip(), "\n".join(screen).strip()


def _parse_body(body: str, kind: str) -> tuple[str | None, str, list[str], str]:
    lines = body.split("\n")
    title = None
    idx = 0
    for k, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith("# "):
            title = s[2:].strip()
            idx = k + 1
        break
    rest = lines[idx:]
    if kind == "journal":
        return title, "", [], "\n".join(x.rstrip() for x in rest if x.strip())
    if kind == NOTED_KIND:
        said, screen = _parse_noted(rest)
        return title, said, [], screen
    sections: dict[str, list[str]] = {"summary": [], "key points": [], "text": []}
    preamble: list[str] = []
    current = None
    for line in rest:
        if current != "text":
            m = _SECTION_RE.match(line.strip())
            if m:
                name = m.group(1).lower()
                current = "summary" if name == "summary" else "text" if name == "text" else "key points"
                continue
        (sections[current] if current else preamble).append(line)
    if current is None:
        return title, "", [], "\n\n".join(_paragraphs("\n".join(preamble)))
    summary = "\n\n".join(_paragraphs("\n".join(sections["summary"])))
    points: list[str] = []
    for line in sections["key points"]:
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)$", s)
        if m:
            points.append(_clean_line(m.group(1)))
        elif points:
            points[-1] = _clean_line(points[-1] + " " + s)
        else:
            points.append(_clean_line(s))
    text_parts = sections["text"]
    if not text_parts and any(x.strip() for x in preamble):
        text_parts = preamble
    text = "\n\n".join(_paragraphs("\n".join(text_parts)))
    return title, summary, [p for p in points if p], text


def _render(note: Note, extras: list[str], topics: list[str] | None = None) -> str:
    fm = [
        "---",
        f"id: {note.id}",
        f"kind: {_fm_str(note.kind)}",
        f"title: {json.dumps(note.title, ensure_ascii=False)}",
        f"url: {note.url}" if note.url else "url:",
        f"topic: {_fm_str(note.topic)}",
        f"entities: {json.dumps(note.entities, ensure_ascii=False)}",
        f"source: {_fm_str(note.source)}",
        f"first_read: {note.first_read}",
        f"last_read: {note.last_read}",
        f"visits: {note.visits}",
    ]
    if topics is not None:
        fm.append(f"topics: {json.dumps(topics, ensure_ascii=False)}")
    fm.extend(extras)
    fm.append("---")
    out = fm + ["", f"# {note.title}", ""]
    if note.kind == "journal":
        if note.text.strip():
            out += [note.text.strip(), ""]
    elif note.kind == NOTED_KIND:
        # His words apart from everything else ("note this").
        if note.summary.strip():
            out += [NOTED_SAID, "", note.summary.strip(), ""]
        if note.text.strip():
            out += [NOTED_SCREEN, "", note.text.strip(), ""]
    else:
        if note.summary.strip():
            out += ["## Summary", "", note.summary.strip(), ""]
        if note.key_points:
            out += ["## Key points", ""] + [f"- {k}" for k in note.key_points] + [""]
        out += ["## Text", ""]
        if note.text.strip():
            out += [note.text.strip(), ""]
    return "\n".join(out).rstrip("\n") + "\n"


# ---------------------------------------------------------------- the vault

class Vault:
    def __init__(self, root: Path, topics: list[str], clock=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._clock = clock or datetime.now
        self._lock = threading.RLock()
        self._topic_map = {}
        for t in topics or []:
            t2 = _clean_line(t)
            if t2:
                self._topic_map[t2.casefold()] = t2
        self._topic_map.setdefault(UNSORTED.casefold(), UNSORTED)
        self._db_path = self.root / ".index.db"
        self._db = self._open_db()
        with self._lock:
            self._sync()

    # ------------------------------------------------ public API

    def save_article(self, *, title: str, text: str, url: str | None = None, summary: str = "",
                     key_points: list[str] | None = None, topic: str = UNSORTED,
                     entities: list[str] | None = None, source: str = "fetched") -> Note:
        with self._lock:
            title = _clean_line(title) or "Untitled"
            canon = canonical_url(url)
            nid = _note_id(canon, title)
            new_topic = self._resolve_topic(topic, title)
            now = self._now()
            kps = [_clean_line(k) for k in (key_points or []) if _clean_line(k)]
            ents = list(dict.fromkeys(_clean_line(e) for e in (entities or []) if _clean_line(e)))
            source = _clean_line(source) or "fetched"
            parsed = self._load(nid)
            if parsed is None and canon is None and _slug_loses(title):
                # A note saved under the old, shorter key: the same note only when its
                # title is the same.
                old = self._load(_old_title_id(title))
                if old is not None and old.note.title.casefold() == title.casefold():
                    parsed = old
            if parsed is not None:
                note, extras = parsed.note, parsed.extras
                old_topic = note.topic
                note.visits += 1
                note.last_read = now
                if summary.strip():
                    note.summary = "\n\n".join(_paragraphs(summary))
                if kps:
                    note.key_points = kps
                if new_topic != UNSORTED:
                    note.topic = new_topic
                if ents:
                    note.entities = ents
                if canon and not note.url:
                    note.url = canon
                new_paras = _paragraphs(text)
                if source == "fetched" and note.source == "screen" and new_paras:
                    note.text = "\n\n".join(new_paras)
                    note.source = "fetched"
                else:
                    merged, _ = _merge_paragraphs(_paragraphs(note.text), new_paras)
                    note.text = "\n\n".join(merged)
                    if source == "fetched":
                        note.source = "fetched"
                self._write(note, extras, move=(_norm(old_topic) != _norm(note.topic)))
            else:
                note = Note(id=nid, kind="article", title=title, url=canon, topic=new_topic,
                            entities=ents, source=source,
                            summary="\n\n".join(_paragraphs(summary)), key_points=kps,
                            text="\n\n".join(_merge_paragraphs([], _paragraphs(text))[0]),
                            first_read=now, last_read=now, visits=1, path=Path())
                self._write(note, [], move=True)
            return note

    def append_text(self, note_id: str, text: str) -> int:
        with self._lock:
            parsed = self._load(note_id)
            if parsed is None:
                log.warning("append_text: no note with id %s", note_id)
                return 0
            note = parsed.note
            merged, added = _merge_paragraphs(_paragraphs(note.text), _paragraphs(text))
            if not added:
                return 0
            note.text = "\n\n".join(merged)
            note.last_read = self._now()
            self._write(note, parsed.extras, move=False, topics=parsed.topics if note.kind == "journal" else None)
            return added

    def add_journal(self, text: str, *, topic: str = UNSORTED, app: str = "",
                    source: str = "work") -> Note:
        with self._lock:
            entry = _clean_line(text)
            if not entry:
                raise ValueError("journal text is empty")
            now_dt = self._clock()
            day = now_dt.strftime("%Y-%m-%d")
            stamp = now_dt.strftime("%Y-%m-%dT%H:%M")
            resolved = self._resolve_topic(topic, entry[:80])
            app_s = _clean_line(app).replace("[", "(").replace("]", ")")
            line = f"- {now_dt.strftime('%H:%M')} [{app_s}] {entry}" if app_s else \
                f"- {now_dt.strftime('%H:%M')} {entry}"
            path = self.root / JOURNAL_DIR / f"{day}.md"
            title = f"Journal {day}"
            source = _clean_line(source) or "work"
            if path.exists():
                parsed = self._read_file(path)
                if parsed is None:
                    # Never overwrite a day file the owner broke. Append the raw line.
                    log.error("journal file %s is unreadable; appending raw line", path)
                    try:
                        raw = path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError) as exc:
                        log.error("cannot read %s: %s", path, exc)
                        raw = ""
                    self._atomic_write(path, raw.rstrip("\n") + "\n" + line + "\n")
                    return Note(id=_note_id(None, title), kind="journal", title=title, url=None,
                                topic=JOURNAL_DIR, entities=[], source=source, summary="",
                                key_points=[], text=line, first_read=stamp, last_read=stamp,
                                visits=1, path=path)
                note, extras, topics = parsed.note, parsed.extras, parsed.topics
                note.text = (note.text.rstrip("\n") + "\n" + line).strip("\n")
                note.visits += 1
                note.last_read = stamp
                note.source = source
            else:
                note = Note(id=_note_id(None, title), kind="journal", title=title, url=None,
                            topic=JOURNAL_DIR, entities=[], source=source, summary="",
                            key_points=[], text=line, first_read=stamp, last_read=stamp,
                            visits=1, path=path)
                extras, topics = [], []
            if resolved != UNSORTED and resolved not in topics:
                topics.append(resolved)
            note.path = path
            self._write(note, extras, move=False, topics=topics)
            return note

    def save_noted(self, said: str, screen: str = "", *, title: str = "",
                   source: str = "voice") -> Note:
        """A spoken note ("Build the hey jarvis note this thing"): one
        new file under Noted/, never merged into another note. `said` is his words exactly
        (may be empty: the screen alone was noted), `screen` what was in front of him.
        No url in the front matter on purpose: a page address there would make
        find_by_url treat the note as that article."""
        with self._lock:
            said = (said or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            screen = (screen or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            if not said and not screen:
                raise ValueError("a note needs his words or what was on screen")
            now_dt = self._clock()
            stamp = now_dt.strftime("%Y-%m-%dT%H:%M")
            title = _clean_line(title) or ("Noted: " + _clean_line(said)[:80] if said
                                           else f"Noted at {now_dt.strftime('%H:%M')}")
            nid = hashlib.sha1(f"noted:{now_dt.isoformat()}:{time.time_ns()}:{said}"
                               .encode("utf-8")).hexdigest()[:12]
            base = f"{now_dt.strftime('%Y-%m-%d-%H%M%S')}-{slugify(said or title)[:40] or 'screen'}"
            path = self.root / NOTED_DIR / f"{base.rstrip('-')}.md"
            if path.exists():
                path = path.with_name(f"{path.stem}-{nid[:6]}.md")
            note = Note(id=nid, kind=NOTED_KIND, title=title, url=None, topic=NOTED_DIR,
                        entities=[], source=_clean_line(source) or "voice", summary=said,
                        key_points=[], text=screen, first_read=stamp, last_read=stamp,
                        visits=1, path=path)
            self._write(note, [], move=False)
            return note

    def get(self, note_id: str) -> Note | None:
        with self._lock:
            parsed = self._load(note_id)
            return parsed.note if parsed else None

    def find_by_url(self, url: str) -> Note | None:
        with self._lock:
            canon = canonical_url(url)
            if not canon:
                return None
            note = self.get(_note_id(canon, ""))
            if note is not None:
                return note
            row = self._db.execute("SELECT id FROM notes WHERE url=? LIMIT 1", (canon,)).fetchone()
            return self.get(row[0]) if row else None

    def find_by_path(self, path) -> Note | None:
        """The note stored in this file (absolute or vault-relative path), from the index:
        one row and one file read, not the whole vault."""
        with self._lock:
            try:
                p = Path(path)
                rel = (p.resolve().relative_to(self.root.resolve()) if p.is_absolute() else p).as_posix()
            except (ValueError, OSError, TypeError):
                return None
            row = self._db.execute("SELECT id FROM notes WHERE path=? LIMIT 1", (rel,)).fetchone()
            return self.get(row[0]) if row else None

    def read_since(self, since: str, ids=(), kinds=()) -> list[Note]:
        """Notes last read on or after `since` (an ISO date), plus the notes named in `ids`;
        only the given kinds when any are given. For spaced recall: the few notes it needs,
        not the whole vault."""
        with self._lock:
            sql = "SELECT id, kind FROM notes WHERE last_read >= ?"
            rows = self._db.execute(sql, (str(since),)).fetchall()
            want = {r[0] for r in rows if not kinds or r[1] in kinds}
            for nid in ids or ():
                want.add(str(nid))
            out = []
            for nid in sorted(want):
                n = self.get(nid)
                if n is not None and (not kinds or n.kind in kinds):
                    out.append(n)
            return out

    def search(self, query, *, limit: int = 5, exclude_ids: tuple[str, ...] = ()) -> list[Passage]:
        with self._lock:
            try:
                match = build_match(query)
                if not match or limit <= 0:
                    return []
                excl = [str(x) for x in (exclude_ids or ())]
                sql = ("SELECT note_id, title, topic, url, body, bm25(chunks, 5.0, 1.0) AS s, "
                       "last_read, path FROM chunks WHERE chunks MATCH ?")
                params: list = [match]
                if excl:
                    sql += " AND note_id NOT IN (%s)" % ",".join("?" * len(excl))
                    params.extend(excl)
                sql += " ORDER BY s LIMIT ?"
                params.append(max(50, int(limit) * 10))
                rows = self._db.execute(sql, params).fetchall()
            except (sqlite3.Error, ValueError, TypeError) as exc:
                log.warning("search failed for %r: %s", str(query)[:200], exc)
                return []
            out: list[Passage] = []
            per_note: dict[str, int] = {}
            for nid, title, topic, url, body, s, last_read, rel in rows:
                if per_note.get(nid, 0) >= 2:
                    continue
                per_note[nid] = per_note.get(nid, 0) + 1
                out.append(Passage(note_id=nid, title=title, topic=topic, url=url or None,
                                   text=body, score=-float(s), last_read=last_read,
                                   path=self.root / rel))
                if len(out) >= limit:
                    break
            return out

    def recent(self, limit: int = 10) -> list[Note]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM notes ORDER BY last_read DESC, rowid DESC LIMIT ?",
                (max(0, int(limit)),)).fetchall()
            out = []
            for (nid,) in rows:
                n = self.get(nid)
                if n is not None:
                    out.append(n)
            return out

    def topics_in_use(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute(
                "SELECT topic, COUNT(*) FROM notes WHERE kind NOT IN ('journal', 'noted') "
                "GROUP BY topic "
                "ORDER BY COUNT(*) DESC, topic").fetchall()
            return {t: n for t, n in rows}

    def stats(self) -> dict:
        with self._lock:
            notes, words = self._db.execute("SELECT COUNT(*), COALESCE(SUM(words), 0) FROM notes").fetchone()
            chunks = self._db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            return {"notes": notes, "chunks": chunks, "words": words}

    # Added 2026-11-20 for the local meaning search (secondbrain/meaning.py, cost plan
    # lever 7). Read-only views of the index; nothing here changes a note.

    def chunk_signature(self) -> tuple:
        """Changes whenever a passage is added, removed or rewritten. Cheap.

        The count and the highest row alone missed a rewrite of the newest note (its rows
        come back under the same numbers), which is the page being read from the screen:
        its new text never reached the meaning search. `total_changes` counts this
        connection's writes, `data_version` those of another program."""
        with self._lock:
            try:
                count, last = self._db.execute(
                    "SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM chunks").fetchone()
                other = self._db.execute("PRAGMA data_version").fetchone()[0]
                return count, last, self._db.total_changes, other
            except sqlite3.Error as exc:
                log.warning("chunk_signature failed: %s", exc)
                return (-1, -1)

    def chunks(self) -> list[tuple[Passage, str]]:
        """Every passage in the index with its note's kind ("article", "journal", ...)."""
        with self._lock:
            try:
                rows = self._db.execute(
                    "SELECT c.note_id, c.title, c.topic, c.url, c.body, c.last_read, c.path, "
                    "COALESCE(n.kind, 'article') FROM chunks c LEFT JOIN notes n "
                    "ON n.id = c.note_id").fetchall()
            except sqlite3.Error as exc:
                log.warning("chunks failed: %s", exc)
                return []
            return [(Passage(note_id=nid, title=title, topic=topic, url=url or None, text=body,
                             score=0.0, last_read=last_read, path=self.root / rel), kind)
                    for nid, title, topic, url, body, last_read, rel, kind in rows]

    def reindex(self) -> int:
        with self._lock:
            self._db.execute("DELETE FROM chunks")
            self._db.execute("DELETE FROM notes")
            self._db.commit()
            count = 0
            for rel, path in self._scan().items():
                if self._index_file(path, commit=False) is not None:
                    count += 1
            self._db.commit()
            log.info("reindexed %d notes", count)
            return count

    def close(self) -> None:
        with self._lock:
            try:
                self._db.close()
            except sqlite3.Error as exc:
                log.warning("closing index failed: %s", exc)

    # ------------------------------------------------ internals

    def _now(self) -> str:
        return self._clock().strftime("%Y-%m-%dT%H:%M")

    def _resolve_topic(self, topic: str | None, title: str) -> str:
        t = _clean_line(topic)
        if not t:
            return UNSORTED
        known = self._topic_map.get(t.casefold())
        if known:
            return known
        log.info("topic %r is not in the list; filing %r under %s", t, title, UNSORTED)
        try:
            with open(self.root / ".proposed_topics.jsonl", "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"time": self._now(), "topic": t, "title": title},
                                   ensure_ascii=False) + "\n")
        except OSError as exc:
            log.error("could not record proposed topic %r: %s", t, exc)
        return UNSORTED

    def _open_db(self) -> sqlite3.Connection:
        for attempt in (1, 2):
            db = sqlite3.connect(str(self._db_path), check_same_thread=False)
            try:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != SCHEMA_VERSION:
                    db.execute("DROP TABLE IF EXISTS chunks")
                    db.execute("DROP TABLE IF EXISTS notes")
                db.execute("CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, path TEXT NOT NULL, "
                           "mtime INTEGER NOT NULL, title TEXT, topic TEXT, url TEXT, kind TEXT, "
                           "last_read TEXT, visits INTEGER, words INTEGER)")
                db.execute("CREATE INDEX IF NOT EXISTS notes_path ON notes(path)")
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(title, body, "
                           "note_id UNINDEXED, topic UNINDEXED, url UNINDEXED, last_read UNINDEXED, "
                           "path UNINDEXED, tokenize='porter unicode61')")
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.commit()
                return db
            except sqlite3.DatabaseError as exc:
                db.close()
                if attempt == 2:
                    raise
                log.error("index %s is broken (%s); rebuilding it", self._db_path, exc)
                try:
                    self._db_path.unlink()
                except OSError as exc2:
                    log.error("could not delete broken index: %s", exc2)
                    raise
        raise RuntimeError("unreachable")

    def _scan(self) -> dict[str, Path]:
        out = {}
        for p in self.root.rglob("*.md"):
            rel = p.relative_to(self.root)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if p.is_file():
                out[rel.as_posix()] = p
        return out

    def _sync(self) -> None:
        files = self._scan()
        rows = dict(self._db.execute("SELECT path, mtime FROM notes").fetchall())
        for rel in rows:
            if rel not in files:
                self._db.execute("DELETE FROM chunks WHERE path=?", (rel,))
                self._db.execute("DELETE FROM notes WHERE path=?", (rel,))
        changed = 0
        for rel, path in files.items():
            try:
                mtime = path.stat().st_mtime_ns
            except OSError as exc:
                log.warning("cannot stat %s: %s", path, exc)
                continue
            if rows.get(rel) != mtime:
                self._index_file(path, commit=False)
                changed += 1
        self._db.commit()
        if changed:
            log.info("index sync: %d files read", changed)

    def _read_file(self, path: Path) -> _Parsed | None:
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("skipping %s: cannot read (%s)", path, exc)
            return None
        split = _split_front_matter(raw)
        if split is None:
            log.warning("skipping %s: no valid front matter", path)
            return None
        fm_lines, body = split
        entries: list[list] = []
        for line in fm_lines:
            if not line.strip():
                continue
            m = _KEY_RE.match(line)
            if m:
                entries.append([m.group(1), m.group(2).strip(), []])
            elif entries:
                entries[-1][2].append(line)
            else:
                log.warning("%s: ignoring front matter line %r", path, line)
        fm: dict = {}
        extras: list[str] = []
        for key, val, cont in entries:
            if key in _KNOWN_KEYS:
                if not val and cont:
                    fm[key] = [_decode_scalar(c.strip()[1:]) for c in cont if c.strip().startswith("-")]
                else:
                    fm[key] = _decode_scalar(val)
            else:
                extras.append(f"{key}: {val}" if val else f"{key}:")
                extras.extend(cont)
        kind = _as_str(fm.get("kind")) or "article"
        h1, summary, points, text = _parse_body(body, kind)
        title = _clean_line(_as_str(fm.get("title"))) or h1 or path.stem
        url = canonical_url(_as_str(fm.get("url"))) if _as_str(fm.get("url")) else None
        nid = _as_str(fm.get("id")).lower()
        if not nid:
            nid = _note_id(url, title)
            log.info("%s has no id; using %s", path, nid)
        try:
            visits = max(1, int(_as_str(fm.get("visits")) or 1))
        except ValueError:
            log.warning("%s: bad visits value %r", path, fm.get("visits"))
            visits = 1
        try:
            mtime_iso = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%dT%H:%M")
        except OSError as exc:
            log.warning("cannot stat %s: %s", path, exc)
            mtime_iso = self._now()
        first = _as_str(fm.get("first_read")) or mtime_iso
        last = _as_str(fm.get("last_read")) or first
        note = Note(id=nid, kind=kind, title=title, url=url,
                    topic=_as_str(fm.get("topic")) or UNSORTED,
                    entities=_as_list(fm.get("entities")),
                    source=_as_str(fm.get("source")) or "file",
                    summary=summary, key_points=points, text=text,
                    first_read=first, last_read=last, visits=visits, path=path)
        return _Parsed(note=note, extras=extras, topics=_as_list(fm.get("topics")))

    def _load(self, note_id: str) -> _Parsed | None:
        row = self._db.execute("SELECT path FROM notes WHERE id=?", (note_id,)).fetchone()
        if not row:
            return None
        path = self.root / row[0]
        if not path.exists():
            log.info("note %s file %s is gone; dropping it from the index", note_id, path)
            self._db.execute("DELETE FROM chunks WHERE note_id=?", (note_id,))
            self._db.execute("DELETE FROM notes WHERE id=?", (note_id,))
            self._db.commit()
            return None
        parsed = self._read_file(path)
        if parsed is None or parsed.note.id != note_id:
            if parsed is not None:
                log.warning("%s now holds id %s, not %s", path, parsed.note.id, note_id)
            self._index_file(path)
            return None
        return parsed

    def _file_id(self, path: Path) -> str | None:
        parsed = self._read_file(path)
        return parsed.note.id if parsed else None

    def _target_path(self, note: Note) -> Path:
        if note.kind in ("journal", NOTED_KIND):
            return note.path
        folder = self.root / _folder_name(note.topic)
        slug = _file_slug(note.title, note.id)
        cand = folder / f"{slug}.md"
        if not cand.exists() or self._file_id(cand) == note.id:
            return cand
        return folder / f"{slug}-{note.id[:6]}.md"

    def _write(self, note: Note, extras: list[str], *, move: bool,
               topics: list[str] | None = None) -> None:
        old = note.path if note.path and str(note.path) not in ("", ".") and note.path.exists() else None
        target = self._target_path(note) if (move or old is None) else old
        target.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_write(target, _render(note, extras, topics))
        if old is not None and os.path.normcase(str(old.resolve())) != os.path.normcase(str(target.resolve())):
            try:
                old.unlink()
                log.info("moved note %s from %s to %s", note.id, old, target)
            except OSError as exc:
                log.error("could not remove old file %s after move: %s", old, exc)
            self._db.execute("DELETE FROM chunks WHERE path=?", (old.relative_to(self.root).as_posix(),))
        note.path = target
        self._index_file(target)

    def _atomic_write(self, path: Path, content: str) -> None:
        tmp = path.with_name(path.name + ".tmp")
        try:
            # errors="replace": a lone surrogate from OCR or a page becomes "?" instead of
            # failing the save and leaving the .tmp file behind.
            with open(tmp, "w", encoding="utf-8", newline="\n", errors="replace") as f:
                f.write(content)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                # Another program (Obsidian, antivirus) may hold the file for a moment.
                if attempt == 4:
                    log.error("could not replace %s: %s", path, exc)
                    raise
                log.warning("replace of %s blocked (%s); retrying", path, exc)
                time.sleep(0.05 * (attempt + 1))

    def _index_file(self, path: Path, commit: bool = True) -> Note | None:
        rel = path.relative_to(self.root).as_posix()
        db = self._db
        db.execute("DELETE FROM chunks WHERE path=?", (rel,))
        db.execute("DELETE FROM notes WHERE path=?", (rel,))
        parsed = self._read_file(path)
        if parsed is None:
            if commit:
                db.commit()
            return None
        note = parsed.note
        other = db.execute("SELECT path FROM notes WHERE id=?", (note.id,)).fetchone()
        if other and other[0] != rel and (self.root / other[0]).exists():
            log.warning("id %s is in both %s and %s; indexing the second", note.id, other[0], rel)
        db.execute("DELETE FROM chunks WHERE note_id=?", (note.id,))
        db.execute("DELETE FROM notes WHERE id=?", (note.id,))
        chunks = _note_chunks(note)
        for body in chunks:
            db.execute("INSERT INTO chunks(title, body, note_id, topic, url, last_read, path) "
                       "VALUES (?,?,?,?,?,?,?)",
                       (note.title, body, note.id, note.topic, note.url or "", note.last_read, rel))
        words = (_word_count(note.summary) + sum(_word_count(k) for k in note.key_points)
                 + _word_count(note.text))
        try:
            mtime = path.stat().st_mtime_ns
        except OSError as exc:
            log.warning("cannot stat %s: %s", path, exc)
            mtime = 0
        db.execute("INSERT INTO notes(id, path, mtime, title, topic, url, kind, last_read, visits, words) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (note.id, rel, mtime, note.title, note.topic, note.url, note.kind,
                    note.last_read, note.visits, words))
        if commit:
            db.commit()
        return note
