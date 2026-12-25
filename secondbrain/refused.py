"""One phone and PC ping, with the reason, when Claude refuses a call (25 Dec 2026).

    refused.install("Jarvis")        an app with many call sites: every refusal the anthropic library raises is seen
    refused.report("equity", error)  an app with one call path (claudekit): called once the retries are over

The ping goes to the Guardian hub on this PC, which adds the phone, quiet hours and mutes. One ping per reason per day
for all apps together (per app for a model, permission or request fault). No connection, a slow answer and a fault on
Claude's side (5xx) are not refusals: no ping. An error page that did not come from Claude is called a network block
(some public Wi-Fi looks like "no credit"). The error text itself goes to the app's log only.

The same file is in Sub-Agents/_shared/claude, Jarvis/jarvis and Second Brain/secondbrain: change it here, copy it there
(tests/test_refused.py compares them). Python standard library only. Nothing here raises.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
import urllib.request

HUB = "http://127.0.0.1:8781/api/agent/notify"
log = logging.getLogger("jarvis.refused" if __name__.startswith("jarvis.") else "claude.refused")

WHY = {     # reason: (title, what to do, True = the same for every app)
    "credit": ("no API credit left", "Every app on this key is stopped until credit is added: platform.claude.com, Billing.", True),
    "limit": ("the spend limit is reached", "Raise it at platform.claude.com, Limits, or wait until it resets.", True),
    "key": ("the API key was not accepted", "It may be deleted, expired or mistyped.", True),
    "busy": ("too many calls in a short time", "This usually clears by itself in a few minutes.", True),
    "network": ("the network blocked it, not Claude", "Turn WARP on or change the Wi-Fi. Credit and key are not the cause.", True),
    "permission": ("the key may not make this call", "The model or place is not allowed for this key.", False),
    "model": ("the model name was not found", "It may be retired. The app needs a newer model name.", False),
    "request": ("the request was not valid", "The same fault came twice. The app needs a fix; its log has the details.", False),
}
_KINDS = {"authentication_error": "key", "permission_error": "permission", "not_found_error": "model",
          "rate_limit_error": "busy", "billing_error": "credit"}
_CODES = {401: "key", 402: "credit", 403: "permission", 404: "model", 429: "busy", 400: "request", 413: "request"}
_lock = threading.Lock()
_told: set = set()
_bad: set = set()


def reason(error) -> str | None:
    """A key of WHY, or None when this is not a refusal."""
    status = getattr(error, "status_code", None)
    if not isinstance(status, int) or status >= 500:
        return None
    body = getattr(error, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return "network" if status in (401, 403, 404, 407, 429, 451) else None
    text = str(err.get("message") or "").lower()
    if "credit balance" in text:
        return "credit"
    if "usage limit" in text and ("regain access" in text or "specified" in text):
        return "limit"
    return _KINDS.get(str(err.get("type"))) or _CODES.get(status)


def _testing() -> bool:
    return bool(os.environ.get("CLAUDEKIT_TEST") or os.environ.get("CLAUDEKIT_NO_PING")
                or any(re.search(r"unittest|pytest|(^|[\\/])test_\w+\.py$", a) for a in sys.orig_argv))


def _post(ping: dict) -> None:
    req = urllib.request.Request(HUB, data=json.dumps(ping).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=5).close()


def report(app: str, error) -> None:
    try:
        why = reason(error)
        if why is None:
            return
        title, todo, shared = WHY[why]
        log.warning("claude refused a call (%s): %s: %s", app, title, str(error)[:200])
        if why == "request":            # one bad request is often retried in another shape by the app itself
            same = str(error.body["error"].get("message"))[:200]
            if same not in _bad:
                _bad.add(same)
                return
        if _testing():
            return
        ref = f"claude-refused:{why}" + ("" if shared else f":{app}")
        key = f"{ref}:{time.strftime('%Y-%m-%d')}"
        with _lock:
            if key in _told:
                return
            _told.add(key)
        head = "A Claude call was blocked" if why == "network" else "Claude refused a call"
        ping = {"agent": "orchestrator", "key": key, "ref": ref, "tag": "System", "title": f"{head}: {title}",
                "body": f"App: {app[:1].upper()}{app[1:]}. {todo}", "priority": "high", "deliver": "both"}

        def send():
            try:
                _post(ping)
            except Exception as e:  # noqa: BLE001  the hub is down: not told, so the next refusal tries again
                _told.discard(key)
                log.warning("claude refused: the ping did not go out (%s)", type(e).__name__)
        threading.Thread(target=send, name="claude-refused").start()
    except Exception:  # noqa: BLE001
        log.warning("claude refused: could not report", exc_info=True)


def install(app: str) -> None:
    """Every error answer the anthropic library turns into an exception, its own retries over, is reported."""
    try:
        import anthropic
        make = anthropic.Anthropic._make_status_error
        if getattr(make, "reports", False):         # already on
            return

        def wrapped(self, *a, **kw):
            error = make(self, *a, **kw)
            report(app, error)
            return error
        wrapped.reports = True
        anthropic.Anthropic._make_status_error = wrapped
    except Exception:  # noqa: BLE001
        log.warning("claude refused: the alert is not on in %s", app, exc_info=True)
