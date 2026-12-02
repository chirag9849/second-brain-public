"""Local meaning search over the vault (cost plan lever 7, Design choice:
"You can do the ones that you do to cut the cost further").

Each passage of his notes gets a 384-number "meaning vector" from a small model that
runs on this PC's processor (BAAI/bge-small-en-v1.5 through fastembed, about 67 MB, kept
in the project's models folder). Two passages about the same idea are close even when
they share no word. Nothing is sent anywhere: the only network use is the one-time model
download from Hugging Face.

Used by the brain to find passages for cards together with the keyword search, and as the
card gate's match floor: a passage that is not close in meaning to the screen is not worth
a paid card call.

The vectors live in vault/.vectors.npz, keyed by a hash of each passage's text, so they
can always be rebuilt from the Markdown notes. The model loads on its own thread, never
on the Qt thread. If it can't load, `ready` stays False and the brain keeps using the
keyword search alone."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("secondbrain.meaning")

MODEL = "BAAI/bge-small-en-v1.5"
STORE_NAME = ".vectors.npz"
MAX_QUERY_CHARS = 1500      # the model reads about 512 tokens; more is cut anyway


def text_key(text: str) -> str:
    """The key a passage's vector is stored under: its text, hashed."""
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def _unit(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        n = float(np.linalg.norm(m))
        return m / n if n > 0 else m
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


def load_model(models_dir: Path, model_name: str = MODEL, threads: int = 2):
    """The fastembed model, on the processor only. Files are looked for in models_dir
    first; only if they are missing is the model downloaded there (once)."""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    # Keep every Hugging Face file inside the project folder, never in the user profile.
    os.environ.setdefault("HF_HOME", str(models_dir / ".hf"))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("DO_NOT_TRACK", "1")
    from fastembed import TextEmbedding
    # CPU only: nothing of Second Brain may use the graphics card (games rule).
    kw = dict(cache_dir=str(models_dir), threads=threads, providers=["CPUExecutionProvider"])
    try:
        return TextEmbedding(model_name, local_files_only=True, **kw)
    except Exception as exc:
        log.info("meaning: model not in %s yet (%s); downloading it once", models_dir,
                 type(exc).__name__)
    return TextEmbedding(model_name, **kw)


class Meaning:
    """Meaning vectors for the vault's passages, and search by meaning."""

    def __init__(self, vault, *, models_dir: Path | None = None, model_name: str = MODEL,
                 threads: int = 2, embedder=None, store_path: Path | None = None):
        self.vault = vault
        self.models_dir = Path(models_dir) if models_dir else None
        self.model_name = model_name
        self.threads = threads
        self._embedder = embedder           # a fake in tests; the real model is loaded later
        self.store_path = Path(store_path) if store_path else Path(vault.root) / STORE_NAME
        self._lock = threading.RLock()
        self._ready = threading.Event()
        self.failed = False
        self._sig = None
        self._vectors: dict[str, np.ndarray] = {}       # text key -> unit vector
        self._rows: list = []                           # (Passage, kind) per matrix row
        self._matrix = np.zeros((0, 0), dtype=np.float32)
        self._thread: threading.Thread | None = None

    # --- loading ---

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    def start(self) -> None:
        """Load the model and the vectors on a thread of their own."""
        if self._thread is None:
            self._thread = threading.Thread(target=self.load, name="meaning", daemon=True)
            self._thread.start()

    def wait(self, timeout: float | None = None) -> bool:
        return self._ready.wait(timeout)

    def load(self) -> bool:
        t0 = time.monotonic()
        try:
            if self._embedder is None:
                self._embedder = load_model(self.models_dir, self.model_name, self.threads)
            self._read_store()
            n = self.refresh()
        except Exception:
            self.failed = True
            log.exception("meaning: the local meaning search didn't start; cards use the "
                          "keyword search alone")
            return False
        self._ready.set()
        log.info("meaning: ready in %.1f s (%d passages)", time.monotonic() - t0, n)
        return True

    # --- vectors ---

    def _embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        return _unit(np.array(list(self._embedder.embed(texts)), dtype=np.float32))

    def _read_store(self) -> None:
        if not self.store_path.exists():
            return
        try:
            with np.load(self.store_path, allow_pickle=False) as z:
                if str(z["model"]) != self.model_name:
                    log.info("meaning: stored vectors are from another model; rebuilding")
                    return
                keys, mat = [str(k) for k in z["keys"]], z["vectors"].astype(np.float32)
            self._vectors = dict(zip(keys, mat))
        except Exception as exc:
            log.warning("meaning: couldn't read %s (%s); rebuilding it", self.store_path, exc)
            self._vectors = {}

    def _write_store(self, keys: list[str]) -> None:
        if not keys:
            return
        tmp = self.store_path.with_name(self.store_path.name + ".tmp.npz")
        try:
            mat = np.stack([self._vectors[k] for k in keys])
            np.savez(tmp, model=np.array(self.model_name), keys=np.array(keys), vectors=mat)
            os.replace(tmp, self.store_path)
        except Exception as exc:
            log.warning("meaning: couldn't save %s: %s", self.store_path, exc)

    def refresh(self) -> int:
        """Bring the vectors in line with the vault. Cheap when nothing changed; a new
        article costs a fraction of a second of processor time per few passages."""
        with self._lock:
            sig = self.vault.chunk_signature()
            if sig == self._sig:
                return len(self._rows)
            rows = self.vault.chunks()
            keys = [text_key(p.text) for p, _ in rows]
            missing = sorted({k: p.text for (p, _), k in zip(rows, keys)
                              if k not in self._vectors}.items())
            if missing:
                vecs = self._embed([t for _, t in missing])
                for (k, _), v in zip(missing, vecs):
                    self._vectors[k] = v
            kept = set(keys)
            dropped = [k for k in self._vectors if k not in kept]
            for k in dropped:
                del self._vectors[k]
            self._rows = rows
            self._matrix = (np.stack([self._vectors[k] for k in keys]) if keys
                            else np.zeros((0, 0), dtype=np.float32))
            self._sig = sig
            if missing or dropped:
                self._write_store(sorted(self._vectors))
                log.info("meaning: %d passages added, %d dropped", len(missing), len(dropped))
            return len(rows)

    # --- search ---

    def query_vector(self, text: str) -> np.ndarray | None:
        text = " ".join((text or "").split())[:MAX_QUERY_CHARS]
        if not self.ready or not text:
            return None
        try:
            return self._embed([text])[0]
        except Exception:
            log.exception("meaning: a query couldn't be read")
            return None

    def similarity(self, qvec: np.ndarray | None, passage_text: str) -> float | None:
        """How close one passage is to the query, -1 to 1. None when unknown."""
        if qvec is None:
            return None
        with self._lock:
            v = self._vectors.get(text_key(passage_text))
        if v is None:
            try:
                v = self._embed([passage_text])[0]
            except Exception:
                return None
        return float(np.dot(qvec, v))

    def search(self, qvec: np.ndarray | None, *, limit: int = 5, floor: float = 0.0,
               exclude_ids=(), skip_kinds=()) -> list:
        """Passages closest in meaning to the query, best first, at most two per note.
        Each passage's score is its similarity."""
        if qvec is None or not self.ready:
            return []
        try:
            self.refresh()
        except Exception:
            log.exception("meaning: refresh failed; searching the vectors as they are")
        with self._lock:
            if not self._rows or self._matrix.size == 0:
                return []
            sims = self._matrix @ qvec
            order = np.argsort(-sims)
            out, per_note = [], {}
            excl = set(exclude_ids or ())
            for i in order:
                s = float(sims[i])
                if s < floor:
                    break
                p, kind = self._rows[i]
                if p.note_id in excl or kind in skip_kinds or per_note.get(p.note_id, 0) >= 2:
                    continue
                per_note[p.note_id] = per_note.get(p.note_id, 0) + 1
                out.append(_copy(p, s))
                if len(out) >= limit:
                    break
            return out


def _copy(p, score: float):
    from dataclasses import replace
    return replace(p, score=score)
