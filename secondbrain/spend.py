"""Spend ledger for Second Brain.

Every paid Claude call is priced here and written as one JSON line to a ledger file.
The ledger keeps today's and this month's totals in memory and enforces a daily cap in
rupees. Dates are local dates taken from the PC clock.
"""

from __future__ import annotations

import json
import math
import logging
import os
import threading
import time
from datetime import datetime

log = logging.getLogger("secondbrain.spend")

PRICES_CHECKED = "2026-12-22"
# US dollars per million tokens. "long" applies to claude-haiku-5-5 when the prompt
# (input + cache_read + cache_write) is over 100,000 tokens. The 5.5 rows stay: old ledger
# lines, and an answer from the API's fallback model, are priced from them.
PRICES = {
    "claude-haiku-5-5":  {"in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125,
                          "long": {"in": 0.50, "out": 2.50, "cache_read": 0.05, "cache_write": 0.625}},
    "claude-sonnet-5-6": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-opus-5-6":   {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-opus-5-5":   {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 5.00},
}

LONG_PROMPT_TOKENS = 100_000

_FAMILY = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-6",
    "opus": "claude-opus-5-6",
}

_warned_ids: set[str] = set()
_warned_lock = threading.Lock()

_USAGE_FIELDS = {
    "in": "input_tokens",
    "out": "output_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_write": "cache_creation_input_tokens",
}


def _as_int(value) -> int:
    if value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        log.warning("Usage value %r is not a number. Counted as 0.", value)
        return 0


def units(usage) -> dict:
    """Read token counts from an SDK usage object or a plain dict.

    Missing or None fields count as 0.
    """
    out = {}
    for key, field in _USAGE_FIELDS.items():
        if usage is None:
            value = None
        elif isinstance(usage, dict):
            value = usage.get(field)
        else:
            value = getattr(usage, field, None)
        out[key] = _as_int(value)
    return out


def _warn_once(model: str, message: str) -> None:
    with _warned_lock:
        if model in _warned_ids:
            return
        _warned_ids.add(model)
    log.warning(message)


def _price_table(model: str) -> dict:
    if model in PRICES:
        return PRICES[model]
    low = (model or "").lower()
    for word, known in _FAMILY.items():
        if word in low:
            _warn_once(model, f"Unknown model id {model!r}. Priced as {known}.")
            return PRICES[known]
    _warn_once(model, f"Unknown model id {model!r} with no family word. Priced as sonnet.")
    return PRICES["claude-sonnet-5-6"]


def cost_usd(u: dict, model: str) -> float:
    """Dollars for one call, given units() output and a model id."""
    table = _price_table(model)
    prompt = u.get("in", 0) + u.get("cache_read", 0) + u.get("cache_write", 0)
    if "long" in table and prompt > LONG_PROMPT_TOKENS:
        table = table["long"]
    total = 0.0
    for key in ("in", "out", "cache_read", "cache_write"):
        total += u.get(key, 0) * table[key] / 1_000_000
    return total


def _fmt_rupees(value: float) -> str:
    return f"{value:.2f}"


def _fmt_cap(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}"


class Ledger:
    """Append-only spend ledger with a daily rupee cap. Thread-safe."""

    def __init__(self, path, *, usd_to_inr: float = 88.0, daily_cap_inr: float = 25.0, clock=None,
                 cap_for_day=None):
        self.path = os.fspath(path)
        self.usd_to_inr = float(usd_to_inr)
        self.daily_cap_inr = float(daily_cap_inr)
        # cap_for_day("YYYY-MM-DD") -> rupees: the cap is read again for each day, so a
        # boost cap ends on its last day even while the app keeps running.
        self.cap_for_day = cap_for_day
        self._clock = clock or time.time
        self._lock = threading.Lock()
        # Local date "YYYY-MM-DD" -> {"usd": float, "calls": int, "purpose": {name: usd}}
        self._days: dict[str, dict] = {}
        parent = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError:
            log.exception("Could not create the ledger folder %s.", parent)
        self._load()

    # Loading

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            log.exception("Could not read the ledger %s. Starting from zero.", self.path)
            return
        for number, line in enumerate(lines, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                ts = float(row["ts"])
                usd = float(row["usd"])
                purpose = str(row.get("purpose", ""))
                # A damaged line must not switch the cap off: "nan" makes every
                # comparison with the cap false, a negative amount cancels real spend,
                # and a time out of range raised and stopped the ledger loading.
                if not (math.isfinite(ts) and math.isfinite(usd)) or usd < 0:
                    raise ValueError("amount or time out of range")
                self._day_key(ts)
            except (ValueError, KeyError, TypeError, OverflowError, OSError) as exc:
                log.warning("Skipped broken ledger line %d in %s: %s", number, self.path, exc)
                continue
            self._add(ts, usd, purpose)

    # Helpers (call with the lock held, or during __init__)

    @staticmethod
    def _day_key(ts: float) -> str:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

    def _add(self, ts: float, usd: float, purpose: str) -> None:
        day = self._days.setdefault(self._day_key(ts), {"usd": 0.0, "calls": 0, "purpose": {}})
        day["usd"] += usd
        day["calls"] += 1
        day["purpose"][purpose] = day["purpose"].get(purpose, 0.0) + usd

    def _today(self) -> dict:
        return self._days.get(self._day_key(self._clock()), {"usd": 0.0, "calls": 0, "purpose": {}})

    # Public API

    def record(self, usage, model: str, purpose: str, detail: dict | None = None) -> float:
        """Price one call, append it to the ledger file and return the dollars.

        `detail` (cost plan, 2026-11-20) says why the call was made: for a look its
        reason and app, for a card what opened the gate. Never any screen text."""
        u = units(usage)
        usd = round(cost_usd(u, model), 8)
        with self._lock:
            ts = float(self._clock())
            row = {
                "t": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                "ts": ts,
                "api": "anthropic",
                "model": model,
                "purpose": purpose,
                "units": u,
                "usd": usd,
            }
            if detail:
                row["detail"] = detail
            self._add(ts, usd, purpose)
            line = json.dumps(row, ensure_ascii=False) + "\n"
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                log.exception("Could not write to the ledger %s. Cost kept in memory only.", self.path)
        return usd

    def today_usd(self) -> float:
        with self._lock:
            return self._today()["usd"]

    def today_inr(self) -> float:
        return self.today_usd() * self.usd_to_inr

    def month_inr(self) -> float:
        with self._lock:
            month = self._day_key(self._clock())[:7]
            usd = sum(d["usd"] for key, d in self._days.items() if key.startswith(month))
        return usd * self.usd_to_inr

    def calls_today(self) -> int:
        with self._lock:
            return self._today()["calls"]

    def cap(self) -> float:
        """Today's cap in rupees (0 or less: no cap)."""
        if self.cap_for_day is not None:
            try:
                return float(self.cap_for_day(self._day_key(self._clock())))
            except Exception:
                log.exception("The daily cap couldn't be read; using %s.", self.daily_cap_inr)
        return self.daily_cap_inr

    def over_cap(self) -> bool:
        cap = self.cap()
        if cap <= 0:
            return False
        return self.today_inr() >= cap

    def remaining_inr(self) -> float:
        """Rupees left today. No cap gives infinity."""
        cap = self.cap()
        if cap <= 0:
            return float("inf")
        return max(0.0, cap - self.today_inr())

    def by_purpose_today(self) -> dict[str, float]:
        with self._lock:
            purposes = dict(self._today()["purpose"])
        return {name: usd * self.usd_to_inr for name, usd in purposes.items()}

    def summary(self) -> str:
        with self._lock:
            today = self._today()
            usd, calls = today["usd"], today["calls"]
        spent = _fmt_rupees(usd * self.usd_to_inr)
        noun = "call" if calls == 1 else "calls"
        cap = self.cap()
        if cap <= 0:
            return f"Rs {spent} today (no cap) · {calls} {noun}"
        return f"Rs {spent} of Rs {_fmt_cap(cap)} today · {calls} {noun}"
