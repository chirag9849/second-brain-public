"""Logging to data/secondbrain.log. Started without a console (pythonw), a crash shows
nothing and print() can itself crash, so everything goes to the file from the first line."""
from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup(data_dir: Path, *, console: bool = False) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "secondbrain.log"
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fh = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)

    # pythonw: stdout and stderr are None. Give them somewhere harmless to go.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    elif console:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(sh)

    def on_crash(kind, value, tb):
        logging.getLogger("secondbrain").critical("crash", exc_info=(kind, value, tb))

    def on_thread_crash(args):
        logging.getLogger("secondbrain").critical(
            "crash in thread %s", args.thread.name if args.thread else "?",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = on_crash
    threading.excepthook = on_thread_crash
    # Chatty libraries.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2", "anthropic", "trafilatura",
                 "comtypes", "htmldate", "courlan"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return path
