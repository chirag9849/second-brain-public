"""Turn a web address or a local file into clean text for Second Brain.

Everything in this module is read only. No function writes, saves, moves or
changes a file, and nothing calls Excel in a way that changes its state.

Heavy packages (trafilatura, pymupdf, openpyxl, pywin32) are imported inside
the functions that need them. Importing this module stays fast and works even
when one of them is missing.
"""

from __future__ import annotations

import html as _html
import ipaddress
import logging
import posixpath
import re
import time
import warnings
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

log = logging.getLogger("secondbrain.reader")

__all__ = [
    "Article",
    "FileText",
    "looks_fetchable",
    "normalise_url",
    "fetch_article",
    "read_file",
    "read_workbook",
    "read_open_workbook",
]


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

@dataclass
class Article:
    ok: bool
    why: str  # "fetched" | "not a web page" | "paywall or sign-in" | "too short" | "bot check" | "not html" | "pdf" | "error: <short>"
    url: str
    title: str = ""
    text: str = ""  # plain text, paragraphs separated by one blank line
    author: str = ""
    date: str = ""
    site: str = ""


@dataclass
class FileText:
    ok: bool
    why: str  # "ok" | "not found" | "unsupported type" | "too big" | "empty" | "locked" | "error: <short>"
    path: str
    kind: str = ""  # "workbook" | "pdf" | "docx" | "pptx" | "text" | "csv"
    text: str = ""
    truncated: bool = False
    # The open workbook only (cost plan lever 4): the cells in view and the selection, as
    # Excel addresses like "$A$1:$T$40". "" when Excel didn't say.
    view: str = ""
    selection: str = ""


# ---------------------------------------------------------------------------
# Web addresses
# ---------------------------------------------------------------------------

# Hosts where a plain fetch can never show the page the owner sees.
# A subdomain of any of these is blocked too.
_APP_HOSTS = frozenset({
    "mail.google.com", "web.whatsapp.com", "docs.google.com", "drive.google.com",
    "claude.ai", "chatgpt.com", "chat.openai.com", "gemini.google.com",
    "notion.so", "youtube.com", "youtu.be", "netflix.com", "open.spotify.com",
    # Added by the module author: more signed-in web apps of the same kind.
    "accounts.google.com", "calendar.google.com", "meet.google.com",
    "outlook.live.com", "outlook.office.com", "outlook.office365.com",
    "teams.microsoft.com", "login.microsoftonline.com", "web.telegram.org",
    "app.slack.com",
})

# Hosts that are fine in general but have signed-in app paths.
_APP_PATHS = {
    "linkedin.com": ("/feed", "/messaging", "/notifications", "/mynetwork"),
    "x.com": ("/home", "/messages", "/notifications"),
    "twitter.com": ("/home", "/messages", "/notifications"),
}

_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):(.?)")
_TLD_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9\-]{2,59})$")
_LABEL_RE = re.compile(r"^[a-z0-9_](?:[a-z0-9_\-]{0,61}[a-z0-9_])?$")


def _explicit_scheme(s: str) -> str | None:
    """Return the scheme when the text starts with one, else None.

    "localhost:8000" and "example.com:8080/x" are a host and port, not a scheme.
    """
    if "://" in s:
        return s.split("://", 1)[0].lower()
    m = _SCHEME_RE.match(s)
    if not m:
        return None
    after = m.group(2)
    if after and after.isdigit():
        return None  # host:port
    return m.group(1).lower()


def normalise_url(url: str) -> str:
    """Add "https://" when the scheme is missing and strip whitespace."""
    if not isinstance(url, str):
        return ""
    s = url.strip()
    if not s:
        return ""
    if s.startswith("//"):
        return "https:" + s
    if _explicit_scheme(s) is not None:
        return s
    return "https://" + s


def _host_is_private(host: str) -> bool:
    host = host.lower().rstrip(".")
    if not host:
        return True
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_global or ip.is_multicast


def _host_matches(host: str, base: str) -> bool:
    return host == base or host.endswith("." + base)


def looks_fetchable(url: str) -> bool:
    """True only for an http or https address of a public page."""
    if not isinstance(url, str):
        return False
    s = url.strip()
    if not s or any(ch.isspace() for ch in s):
        return False
    full = normalise_url(s)
    scheme = _explicit_scheme(full)
    if scheme not in ("http", "https"):
        return False
    try:
        parts = urlsplit(full)
        host = (parts.hostname or "").lower().rstrip(".")
        _ = parts.port  # raises ValueError on a bad port
    except ValueError:
        return False
    if not host or parts.username or parts.password:
        return False
    if _host_is_private(host):
        return False
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if not is_ip:
        labels = host.split(".")
        if len(labels) < 2:
            return False  # bare host name such as "intranet"
        if not _TLD_RE.match(labels[-1]):
            return False
        if not all(_LABEL_RE.match(lb) for lb in labels):
            return False
        for base in _APP_HOSTS:
            if _host_matches(host, base):
                return False
        path = (parts.path or "/").lower()
        for base, prefixes in _APP_PATHS.items():
            if _host_matches(host, base):
                for pre in prefixes:
                    if path == pre or path.startswith(pre + "/"):
                        return False
    if _is_action_link(parts):
        return False
    return True


# A GET to these does something on a site you are signed in to (log out, unsubscribe,
# confirm an address, reset a password), or carries a sign-in secret in the address.
# Such a page is never fetched; its words on screen can still be saved.
_ACTION_SEGMENTS = frozenset({
    "logout", "log-out", "log_out", "signout", "sign-out", "sign_out", "logoff", "log-off",
    "unsubscribe", "optout", "opt-out", "opt_out", "verify", "verify-email", "verify_email",
    "confirm", "confirm-email", "confirm_email", "magic-link", "magiclink", "magic_link",
    "reset-password", "password-reset", "reset_password", "password_reset", "activate",
})
_SECRET_QUERY_KEYS = frozenset({
    "token", "access_token", "id_token", "refresh_token", "auth", "authtoken", "auth_token",
    "otp", "magic", "password", "pwd", "passwd", "apikey", "api_key", "secret", "session",
    "sessionid", "session_id",
})


def _is_action_link(parts) -> bool:
    for seg in (parts.path or "").lower().split("/"):
        stem = seg.rsplit(".", 1)[0] if "." in seg else seg
        if seg in _ACTION_SEGMENTS or stem in _ACTION_SEGMENTS:
            return True
    for key, _value in parse_qsl(parts.query or "", keep_blank_values=True):
        if key.strip().lower() in _SECRET_QUERY_KEYS:
            return True
    return False


def _resolves_private(url: str) -> bool:
    """True when the address's host name resolves to a private, loopback or local
    address (a name like localtest.me points at this PC). An unknown name is left to
    the fetch itself, which then fails as before."""
    import socket
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return True
    if not host:
        return True
    try:
        ipaddress.ip_address(host)
        return _host_is_private(host)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return False
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return True
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            return True
    return False


# ---------------------------------------------------------------------------
# Fetching an article
# ---------------------------------------------------------------------------

_MAX_BODY = 3 * 1024 * 1024
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_PAYWALL_PHRASES = (
    "subscribe to continue", "subscribe to read", "sign in to continue",
    "log in to continue", "login to continue", "already a subscriber",
    "create a free account to", "this article is for subscribers",
    "members only", "to continue reading", "sign in to read", "log in to read",
    "please sign in", "please log in", "you must be logged in",
    "register to continue", "for subscribers only", "subscribe now to read",
    "become a member to read",
)

_BOT_PHRASES = (
    "verify you are human", "verifying you are human", "checking your browser",
    "checking if the site connection is secure", "enable javascript and cookies",
    "access denied", "captcha", "are you a robot", "unusual traffic",
    "attention required",
)

_PAYWALL_MAX_TEXT = 3000  # a longer article is never called a paywall
_PAYWALL_TAIL = 800       # where in a short text the wall phrases are looked for
_BOT_MAX_TEXT = 1500

_FREE_FALSE_RE = re.compile(r'"isAccessibleForFree"\s*:\s*"?false', re.I)
_DROP_BLOCKS_RE = re.compile(r"<(script|style|template|svg)\b.*?</\1\s*>", re.I | re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_\-]+)""", re.I)


class _BlockedRedirect(Exception):
    """A redirect pointed at an address that is not a public web page."""


def _default_fetcher(url: str, timeout: float):
    """One GET. No cookies, no retries, at most 3 MB read."""
    import urllib.error
    import urllib.request

    class _Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not looks_fetchable(newurl) or _resolves_private(newurl):
                raise _BlockedRedirect(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    if _resolves_private(url):
        raise _BlockedRedirect(url)
    # build_opener adds no cookie handler, so no cookies are stored or sent.
    opener = urllib.request.build_opener(_Redirect)
    req = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(_MAX_BODY)
            ctype = resp.headers.get("Content-Type", "") or ""
            enc = resp.headers.get("Content-Encoding", "") or ""
            return resp.status, ctype, _maybe_decompress(body, enc)
    except urllib.error.HTTPError as err:
        try:
            body = err.read(256 * 1024) if err.fp else b""
        except Exception as exc:
            log.info("could not read the error page body: %s", exc)
            body = b""
        finally:
            err.close()
        headers = err.headers
        ctype = (headers.get("Content-Type", "") if headers else "") or ""
        enc = (headers.get("Content-Encoding", "") if headers else "") or ""
        return err.code, ctype, _maybe_decompress(body, enc)


def _maybe_decompress(body: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower().strip()
    if enc not in ("gzip", "x-gzip", "deflate"):
        return body
    wbits = 16 + zlib.MAX_WBITS if "gzip" in enc else zlib.MAX_WBITS
    try:
        d = zlib.decompressobj(wbits)
        return d.decompress(body, _MAX_BODY)
    except zlib.error as exc:
        log.info("could not decompress the page (%s): %s", enc, exc)
        return body


def _decode(body, ctype: str) -> str:
    if isinstance(body, str):
        return body
    if body is None:
        return ""
    charset = None
    m = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9_\-]+)", ctype or "", re.I)
    if m:
        charset = m.group(1)
    else:
        m2 = _META_CHARSET_RE.search(body[:4096])
        if m2:
            charset = m2.group(1).decode("ascii", "ignore")
    for cs in (charset, "utf-8"):
        if not cs:
            continue
        try:
            return body.decode(cs, errors="replace")
        except LookupError:
            log.info("unknown charset %r, trying utf-8", cs)
    return body.decode("utf-8", errors="replace")


_OPEN_BLOCK_RE = re.compile(r"<(script|style|template|svg)\b", re.I)


def _drop_comments(s: str) -> str:
    """Same result as _COMMENT_RE.sub(" ", s), in linear time. The regex scans to the
    end of the page for every unclosed "<!--", which a hostile page can use to stall
    the reader for minutes."""
    out, i = [], 0
    while True:
        a = s.find("<!--", i)
        if a < 0:
            break
        b = s.find("-->", a + 4)
        if b < 0:
            break               # no closing mark anywhere after: nothing more matches
        out.append(s[i:a])
        out.append(" ")
        i = b + 3
    out.append(s[i:])
    return "".join(out)


def _drop_blocks(s: str) -> str:
    """Same result as _DROP_BLOCKS_RE.sub(" ", s), in linear time (see _drop_comments)."""
    out, i, pos = [], 0, 0
    no_close: set[str] = set()      # names with no closing tag after some point
    closers: dict[str, re.Pattern] = {}
    while True:
        m = _OPEN_BLOCK_RE.search(s, pos)
        if m is None:
            break
        name = m.group(1).lower()
        if name in no_close:
            pos = m.start() + 1
            continue
        close = closers.get(name)
        if close is None:
            close = closers[name] = re.compile(r"</" + name + r"\s*>", re.I)
        c = close.search(s, m.end())
        if c is None:
            no_close.add(name)      # none after here, so none after any later start
            pos = m.start() + 1
            continue
        out.append(s[i:m.start()])
        out.append(" ")
        i = pos = c.end()
    out.append(s[i:])
    return "".join(out)


def _drop_tags(s: str) -> str:
    """Same result as _TAG_RE.sub(" ", s), in linear time (see _drop_comments)."""
    out, i, pos = [], 0, 0
    while True:
        a = s.find("<", pos)
        if a < 0:
            break
        b = s.find(">", a + 1)
        if b < 0:
            break
        if b == a + 1:              # "<>" is not a tag
            pos = b
            continue
        out.append(s[i:a])
        out.append(" ")
        i = pos = b + 1
    out.append(s[i:])
    return "".join(out)


def _visible_text(page: str) -> str:
    """Rough visible text of a page. Only used to spot walls and bot checks."""
    s = _drop_comments(page)
    s = _drop_blocks(s)
    s = _drop_tags(s)
    s = _html.unescape(s)
    return _WS_RE.sub(" ", s).strip()


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").lower()
    return _WS_RE.sub(" ", s)


def _looks_bot_check(text: str, visible: str) -> bool:
    if len(text) >= _BOT_MAX_TEXT:
        return False
    hay = _norm(text + " " + visible)
    return any(p in hay for p in _BOT_PHRASES)


def _looks_paywalled(text: str, visible: str, page: str, min_chars: int) -> bool:
    n = len(text)
    if n >= _PAYWALL_MAX_TEXT:
        return False
    tail = _norm(text[-_PAYWALL_TAIL:])
    if any(p in tail for p in _PAYWALL_PHRASES):
        return True
    if _FREE_FALSE_RE.search(page):
        return True
    # The extractor often drops the wall box itself. When almost nothing came
    # out, look at the whole page's visible text instead.
    if n < min_chars:
        hay = _norm(visible)
        if any(p in hay for p in _PAYWALL_PHRASES):
            return True
    return False


def _tidy_text(raw: str) -> str:
    """One paragraph per block, one blank line between. Table rows stay together."""
    paras: list[str] = []
    for line in raw.splitlines():
        ln = line.strip()
        if not ln:
            continue
        if paras and ln.startswith("|") and paras[-1].rsplit("\n", 1)[-1].startswith("|"):
            paras[-1] += "\n" + ln
        else:
            paras.append(ln)
    return "\n\n".join(paras)


def _looks_like_html(page: str) -> bool:
    head = page[:4096].lower()
    return any(t in head for t in ("<html", "<!doctype html", "<body", "<head", "<article", "<p>"))


def _metadata(page: str, url: str) -> tuple[str, str, str, str]:
    """(title, author, date, site) from trafilatura. Empty strings on failure."""
    try:
        import trafilatura

        meta = trafilatura.extract_metadata(page, default_url=url)
    except Exception as exc:
        log.info("metadata failed for %s: %s: %s", url, type(exc).__name__, exc)
        return "", "", "", ""
    if meta is None:
        return "", "", "", ""

    def get(name: str) -> str:
        v = getattr(meta, name, None)
        return str(v).strip() if v else ""

    return get("title"), get("author"), get("date"), get("sitename")


def fetch_article(url: str, *, timeout: float = 10.0, min_chars: int = 600,
                  fetcher=None) -> Article:
    """Fetch one page and return its main text. Never raises."""
    raw = url if isinstance(url, str) else ""
    norm = normalise_url(raw)
    try:
        if not looks_fetchable(raw):
            return Article(False, "not a web page", norm)
        return _fetch_article(norm, timeout, min_chars, fetcher or _default_fetcher)
    except _BlockedRedirect as exc:
        log.info("fetch_article: %s redirected to a blocked address %s", norm, exc)
        return Article(False, "error: blocked redirect", norm)
    except Exception as exc:
        log.warning("fetch_article failed for %s: %s: %s", norm, type(exc).__name__, exc)
        return Article(False, f"error: {type(exc).__name__}", norm)


def _fetch_article(url: str, timeout: float, min_chars: int, fetcher) -> Article:
    status, ctype, body = fetcher(url, timeout)
    ctype = (ctype or "").lower()
    status = int(status)

    if isinstance(body, (bytes, bytearray)):
        body = bytes(body[:_MAX_BODY])
        is_pdf_body = body[:5] == b"%PDF-"
    else:
        body = (body or "")[:_MAX_BODY]
        is_pdf_body = body[:5] == "%PDF-"

    if not (200 <= status < 300):
        page = _decode(body, ctype)
        if status in (401, 403, 429, 503) and _looks_bot_check("", _visible_text(page)[:5000]):
            log.info("fetch_article: bot check at %s (HTTP %s)", url, status)
            return Article(False, "bot check", url)
        log.info("fetch_article: HTTP %s for %s", status, url)
        return Article(False, f"error: HTTP {status}", url)

    if "application/pdf" in ctype or is_pdf_body:
        log.info("fetch_article: %s is a PDF", url)
        return Article(False, "pdf", url)

    page = _decode(body, ctype)
    if ctype:
        if "html" not in ctype:
            log.info("fetch_article: %s is %s, not html", url, ctype)
            return Article(False, "not html", url)
    elif not _looks_like_html(page):
        log.info("fetch_article: %s has no content type and does not look like html", url)
        return Article(False, "not html", url)

    import trafilatura

    extracted = trafilatura.extract(
        page,
        url=url,
        output_format="txt",
        include_comments=False,
        include_tables=True,
        favor_precision=True,
    ) or ""
    text = _tidy_text(extracted)
    visible = _visible_text(page)
    title, author, pub_date, site = _metadata(page, url)
    if not site:
        site = (urlsplit(url).hostname or "").lower()
        if site.startswith("www."):
            site = site[4:]

    def result(ok: bool, why: str) -> Article:
        # The text is kept even when ok is False, so the caller can look at it.
        return Article(ok, why, url, title, text, author, pub_date, site)

    if _looks_bot_check(text, visible):
        log.info("fetch_article: bot check at %s", url)
        return result(False, "bot check")
    if _looks_paywalled(text, visible, page, min_chars):
        log.info("fetch_article: paywall or sign-in at %s (%d chars)", url, len(text))
        return result(False, "paywall or sign-in")
    if len(text) < min_chars:
        log.info("fetch_article: too short at %s (%d chars)", url, len(text))
        return result(False, "too short")
    return result(True, "fetched")


# ---------------------------------------------------------------------------
# Local files
# ---------------------------------------------------------------------------

_KINDS = {
    ".xlsx": "workbook", ".xlsm": "workbook",
    ".pdf": "pdf",
    ".docx": "docx",
    ".pptx": "pptx",
    ".csv": "csv", ".tsv": "csv",
    ".txt": "text", ".md": "text", ".json": "text", ".py": "text", ".sql": "text",
}

_MAX_XML_PART = 200_000_000  # an unpacked part bigger than this is refused
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class _TooBig(Exception):
    pass


def _cap(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars is not None and len(text) > max_chars:
        return text[:max_chars], True
    return text, False


def read_file(path, *, max_chars: int = 40000, max_bytes: int = 50_000_000) -> FileText:
    """Read a local file as text. Never raises and never changes the file."""
    spath = str(path) if path is not None else ""
    kind = ""
    try:
        p = Path(path)
        kind = _KINDS.get(p.suffix.lower(), "")
        if not p.is_file():
            return FileText(False, "not found", spath, kind)
        if not kind:
            return FileText(False, "unsupported type", spath)
        size = p.stat().st_size
        if size > max_bytes:
            log.info("read_file: %s is %d bytes, over %d", spath, size, max_bytes)
            return FileText(False, "too big", spath, kind)
        if size == 0:
            return FileText(False, "empty", spath, kind)
        if kind == "workbook":
            return read_workbook(p, max_chars=max_chars)
        if kind == "pdf":
            text, truncated = _read_pdf(p, max_chars)
        elif kind == "docx":
            text, truncated = _cap(_read_docx(p), max_chars)
        elif kind == "pptx":
            text, truncated = _cap(_read_pptx(p), max_chars)
        else:
            text, truncated = _cap(_read_text(p), max_chars)
        if not text.strip():
            return FileText(False, "empty", spath, kind)
        return FileText(True, "ok", spath, kind, text, truncated)
    except PermissionError as exc:
        log.info("read_file: %s is locked: %s", spath, exc)
        return FileText(False, "locked", spath, kind)
    except _TooBig:
        log.info("read_file: %s unpacks to more than %d bytes", spath, _MAX_XML_PART)
        return FileText(False, "too big", spath, kind)
    except _Encrypted:
        log.info("read_file: %s is password protected", spath)
        return FileText(False, "error: password protected", spath, kind)
    except Exception as exc:
        log.warning("read_file failed for %s: %s: %s", spath, type(exc).__name__, exc)
        return FileText(False, f"error: {type(exc).__name__}", spath, kind)


class _Encrypted(Exception):
    pass


def _read_text(p: Path) -> str:
    data = p.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8", "utf-8-sig"):
        try:
            text = data.decode(enc)
            return text[1:] if text.startswith("﻿") else text
        except UnicodeDecodeError:
            continue
    # cp1252 leaves five byte values undefined; replace them instead of failing.
    return data.decode("cp1252", errors="replace")


def _read_pdf(p: Path, max_chars: int) -> tuple[str, bool]:
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz  # older name of the same package

    parts: list[str] = []
    total = 0
    truncated = False
    with fitz.open(str(p)) as doc:
        if doc.needs_pass:
            raise _Encrypted()
        for i, page in enumerate(doc, start=1):
            t = (page.get_text("text") or "").strip()
            if not t:
                continue
            block = f"## Page {i}\n{t}"
            parts.append(block)
            total += len(block) + 2
            if total > max_chars:
                truncated = True
                break
    text = "\n\n".join(parts)
    text, cut = _cap(text, max_chars)
    return text, truncated or cut


def _zip_xml(z: zipfile.ZipFile, name: str):
    import xml.etree.ElementTree as ET

    info = z.getinfo(name)
    if info.file_size > _MAX_XML_PART:
        raise _TooBig()
    return ET.fromstring(z.read(info))


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_para(p) -> str:
    parts: list[str] = []
    for el in p.iter():
        tag = el.tag
        if tag == _W + "t":
            parts.append(el.text or "")
        elif tag == _W + "tab":
            parts.append("\t")
        elif tag in (_W + "br", _W + "cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _read_docx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        root = _zip_xml(z, "word/document.xml")
    out: list[str] = []

    def walk(el) -> None:
        for child in el:
            tag = child.tag
            if tag == _W + "p":
                t = _docx_para(child)
                if t:
                    out.append(t)
            elif tag == _W + "tbl":
                for tr in child.iter(_W + "tr"):
                    cells = []
                    for tc in tr.findall(_W + "tc"):
                        cells.append(" ".join(
                            t for t in (_docx_para(q) for q in tc.findall(_W + "p")) if t))
                    if any(cells):
                        out.append(" | ".join(cells))
            else:
                walk(child)

    body = root.find(_W + "body")
    walk(body if body is not None else root)
    return "\n".join(out)


_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def _pptx_slide_order(z: zipfile.ZipFile) -> list[str]:
    names = set(z.namelist())
    try:
        pres = _zip_xml(z, "ppt/presentation.xml")
        rels = _zip_xml(z, "ppt/_rels/presentation.xml.rels")
        targets = {r.get("Id"): r.get("Target", "") for r in rels.iter(_REL + "Relationship")}
        order = []
        lst = pres.find(_P + "sldIdLst")
        for sid in (lst if lst is not None else []):
            target = targets.get(sid.get(_R + "id"), "")
            if not target:
                continue
            full = target.lstrip("/") if target.startswith("/") else posixpath.normpath("ppt/" + target)
            if full in names:
                order.append(full)
        if order:
            return order
    except (KeyError, _TooBig) as exc:
        log.info("pptx slide list not found, using file names: %s", exc)
    found = []
    for n in names:
        m = _SLIDE_RE.match(n)
        if m:
            found.append((int(m.group(1)), n))
    return [n for _, n in sorted(found)]


def _read_pptx(p: Path) -> str:
    out: list[str] = []
    with zipfile.ZipFile(p) as z:
        for i, name in enumerate(_pptx_slide_order(z), start=1):
            root = _zip_xml(z, name)
            lines = []
            for para in root.iter(_A + "p"):
                bits = []
                for el in para.iter():
                    if el.tag == _A + "t":
                        bits.append(el.text or "")
                    elif el.tag == _A + "br":
                        bits.append("\n")
                t = "".join(bits).strip()
                if t:
                    lines.append(t)
            out.append(f"## Slide {i}")
            out.extend(lines)
    if not any(not ln.startswith("## Slide ") for ln in out):
        return ""
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Workbooks: shared formatting
# ---------------------------------------------------------------------------

_REF_RE = re.compile(r"(?<![A-Za-z0-9_.\"])(\$?)([A-Z]{1,3})(\$?)(\d{1,7})(?![A-Za-z0-9_(])")
_ADDR_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")
_MAX_STR = 120
_MAX_FORMULA = 500
_RUN_MIN = 5  # a run of this many same-pattern formulas gets compressed

_EXCEL_ERRORS = {
    -2146826281: "#DIV/0!",
    -2146826246: "#N/A",
    -2146826259: "#NAME?",
    -2146826288: "#NULL!",
    -2146826252: "#NUM!",
    -2146826265: "#REF!",
    -2146826273: "#VALUE!",
}


def _col_letter(n: int) -> str:
    s = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _fmt_value(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return "NaN"
        if v in (float("inf"), float("-inf")):
            return str(v)
        r = float(f"{v:.6g}")
        if r.is_integer() and abs(r) < 1e15:
            return str(int(r))
        return repr(r)
    if isinstance(v, datetime):
        if v.tzinfo is not None:
            v = v.replace(tzinfo=None)
        if v.time() == dtime(0, 0):
            return v.date().isoformat()
        return v.isoformat(sep=" ", timespec="seconds")
    if isinstance(v, (date, dtime)):
        return v.isoformat()
    if isinstance(v, timedelta):
        return str(v)
    s = str(v).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if len(s) > _MAX_STR:
        s = s[:_MAX_STR] + "..."
    return s


def _pattern(formula: str, col: int) -> str:
    """The formula with relative column letters turned into offsets."""
    def sub(m: re.Match) -> str:
        c_abs, letters, r_abs, row = m.groups()
        if c_abs:
            return m.group(0)
        return f"C[{_col_index(letters) - col}]{r_abs}{row}"
    return _REF_RE.sub(sub, formula)


def _cell_line(row: int, col: int, formula: str | None, value) -> str:
    coord = f"{_col_letter(col)}{row}"
    if formula is not None:
        f = formula if len(formula) <= _MAX_FORMULA else formula[:_MAX_FORMULA] + "..."
        shown = _fmt_value(value)
        return f"{coord}: {f}  -> {shown}" if value is not None else f"{coord}: {f}"
    return f"{coord}: {_fmt_value(value)}"


def _row_lines(r: int, row: list[tuple[int, str | None, object]]) -> list[str]:
    """Lines for one row, with long runs of the same formula pattern shortened."""
    row = sorted(row, key=lambda t: t[0])
    pats = [(_pattern(f, c) if f is not None else None) for c, f, _ in row]
    lines: list[str] = []
    i = 0
    while i < len(row):
        if pats[i] is not None:
            j = i
            while (j + 1 < len(row) and pats[j + 1] == pats[i]
                   and row[j + 1][0] == row[j][0] + 1):
                j += 1
            if j - i + 1 >= _RUN_MIN:
                lines.append(_cell_line(r, *row[i]))
                lines.append(_cell_line(r, *row[i + 1]))
                a = f"{_col_letter(row[i + 2][0])}{r}"
                b = f"{_col_letter(row[j - 1][0])}{r}"
                lines.append(f"  ... same pattern across {a}:{b}")
                lines.append(_cell_line(r, *row[j]))
                i = j + 1
                continue
        lines.append(_cell_line(r, *row[i]))
        i += 1
    return lines


def _bounds_text(cells: dict[int, list]) -> str:
    rows = sorted(cells)
    cols = [c for r in rows for c, _, _ in cells[r]]
    return (f"rows {rows[0]}-{rows[-1]}, "
            f"cols {_col_letter(min(cols))}-{_col_letter(max(cols))}")


class _Out:
    """Collects lines and stops at max_chars."""

    def __init__(self, max_chars: int):
        self.max_chars = max_chars
        self.lines: list[str] = []
        self.size = 0
        self.full = False

    def add(self, line: str) -> bool:
        if self.full:
            return False
        if self.size + len(line) + 1 > self.max_chars:
            self.full = True
            return False
        self.lines.append(line)
        self.size += len(line) + 1
        return True

    def text(self) -> str:
        return "\n".join(self.lines)


# ---------------------------------------------------------------------------
# Workbooks on disk
# ---------------------------------------------------------------------------

def read_workbook(path, *, max_chars: int = 40000, max_cells_per_sheet: int = 4000) -> FileText:
    """Formulas and last saved values of an .xlsx or .xlsm file. Never raises."""
    spath = str(path) if path is not None else ""
    try:
        p = Path(path)
        if not p.is_file():
            return FileText(False, "not found", spath, "workbook")
        if p.suffix.lower() not in (".xlsx", ".xlsm", ".xltx", ".xltm"):
            return FileText(False, "unsupported type", spath)
        with open(p, "rb") as fh:
            head = fh.read(8)
        if not head:
            return FileText(False, "empty", spath, "workbook")
        if head == _OLE_MAGIC:
            # A password protected .xlsx is stored in the old container format.
            log.info("read_workbook: %s is encrypted or in the old format", spath)
            return FileText(False, "error: encrypted or old format", spath, "workbook")
        return _read_workbook(p, spath, max_chars, max_cells_per_sheet)
    except PermissionError as exc:
        log.info("read_workbook: %s is locked: %s", spath, exc)
        return FileText(False, "locked", spath, "workbook")
    except Exception as exc:
        log.warning("read_workbook failed for %s: %s: %s", spath, type(exc).__name__, exc)
        return FileText(False, f"error: {type(exc).__name__}", spath, "workbook")


def _defined_names(wb) -> list[str]:
    out: list[str] = []
    try:
        dn = wb.defined_names
        items = list(dn.items()) if hasattr(dn, "items") else [
            (d.name, d) for d in getattr(dn, "definedName", [])]
        for name, d in items:
            if name.startswith("_xlnm.") or getattr(d, "hidden", False):
                continue
            out.append(f"{name} = {getattr(d, 'attr_text', '') or getattr(d, 'value', '')}")
        for ws in wb.worksheets:
            local = getattr(ws, "defined_names", None)
            if not local or not hasattr(local, "items"):
                continue
            for name, d in local.items():
                if name.startswith("_xlnm.") or getattr(d, "hidden", False):
                    continue
                out.append(f"{name} ({ws.title}) = {getattr(d, 'attr_text', '')}")
    except Exception as exc:
        log.info("defined names could not be read: %s: %s", type(exc).__name__, exc)
    return out[:500]


def _formula_text(v) -> str:
    if isinstance(v, str):
        return v
    text = getattr(v, "text", None)  # ArrayFormula and similar objects
    s = str(text if text is not None else v)
    return s if s.startswith("=") else "=" + s


def _read_workbook(p: Path, spath: str, max_chars: int, max_cells: int) -> FileText:
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb_f = openpyxl.load_workbook(p, read_only=True, data_only=False, keep_links=False)
        try:
            wb_v = openpyxl.load_workbook(p, read_only=True, data_only=True, keep_links=False)
        except Exception:
            wb_f.close()
            raise
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return _format_workbook(wb_f, wb_v, p, spath, max_chars, max_cells)
    finally:
        # Read-only workbooks keep the file open until closed.
        for wb in (wb_f, wb_v):
            try:
                wb.close()
            except Exception as exc:
                log.info("closing workbook failed: %s", exc)


def _format_workbook(wb_f, wb_v, p: Path, spath: str, max_chars: int, max_cells: int) -> FileText:
    out = _Out(max_chars)
    truncated = False
    any_cells = False
    out.add(f"# Workbook: {p.name}")

    names = _defined_names(wb_f)
    if names:
        out.add("## Names")
        for line in names:
            out.add(line)

    for name in wb_f.sheetnames:
        if out.full:
            truncated = True
            break
        ws = wb_f[name]
        state = getattr(ws, "sheet_state", "visible") or "visible"
        if state != "visible":
            out.add(f"## Sheet: {name}  ({state}, not read)")
            continue
        if not hasattr(ws, "iter_rows"):
            out.add(f"## Sheet: {name}  (chart sheet)")
            continue

        cells: dict[int, list] = {}
        fcoords: set[tuple[int, int]] = set()
        count = 0
        hit_cap = False
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if v is None or v == "":
                    continue
                if count >= max_cells:
                    hit_cap = True
                    break
                count += 1
                r, c = cell.row, cell.column
                if getattr(cell, "data_type", None) == "f":
                    cells.setdefault(r, []).append([c, _formula_text(v), None])
                    fcoords.add((r, c))
                else:
                    cells.setdefault(r, []).append([c, None, v])
            if hit_cap:
                break

        if not cells:
            out.add(f"## Sheet: {name}  (empty)")
            continue
        any_cells = True

        if fcoords:
            cached = {}
            last_row = max(cells)
            first_row = min(cells)
            for row in wb_v[name].iter_rows(min_row=first_row, max_row=last_row):
                for cell in row:
                    if cell.value is None:
                        continue
                    key = (cell.row, cell.column)
                    if key in fcoords:
                        cached[key] = cell.value
            for r, lst in cells.items():
                for item in lst:
                    if item[1] is not None:
                        item[2] = cached.get((r, item[0]))

        header = f"## Sheet: {name}  ({_bounds_text(cells)})"
        if hit_cap:
            header += f"  (stopped after {max_cells} cells)"
            truncated = True
        out.add(header)
        for r in sorted(cells):
            for line in _row_lines(r, [tuple(x) for x in cells[r]]):
                if not out.add(line):
                    break
            if out.full:
                break

    truncated = truncated or out.full
    if not any_cells and not names:
        return FileText(False, "empty", spath, "workbook", out.text(), truncated)
    return FileText(True, "ok", spath, "workbook", out.text(), truncated)


# ---------------------------------------------------------------------------
# The workbook open in the owner's running Excel
# ---------------------------------------------------------------------------

def _signed(hr: int) -> int:
    return hr - (1 << 32) if hr > 0x7FFFFFFF else hr


_CALL_REJECTED = frozenset(_signed(h) for h in (
    0x80010001,  # RPC_E_CALL_REJECTED: Excel is busy (cell being edited)
    0x8001010A,  # RPC_E_SERVERCALL_RETRYLATER
    0x800AC472,  # Excel busy, often a dialog is open
))
_NOT_RUNNING = frozenset(_signed(h) for h in (
    0x800401E3,  # MK_E_UNAVAILABLE: no running Excel
))

_MAX_ROWS = 200
_MAX_COLS = 60
_RETRIES = 3          # extra tries after the first one
_RETRY_WAIT = 0.3


def _hresult(exc: BaseException) -> int | None:
    """The COM error code of an exception, or None."""
    codes = []
    hr = getattr(exc, "hresult", None)
    if isinstance(hr, int):
        codes.append(hr)
    args = getattr(exc, "args", ()) or ()
    if args and isinstance(args[0], int):
        codes.append(args[0])
    info = getattr(exc, "excepinfo", None)
    if info is None and len(args) > 2:
        info = args[2]
    if isinstance(info, tuple) and len(info) > 5 and isinstance(info[5], int):
        codes.append(info[5])
    codes = [_signed(c) for c in codes]
    for c in codes:
        if c in _CALL_REJECTED or c in _NOT_RUNNING:
            return c
    return codes[0] if codes else None


def _retry(fn, sleep, what: str):
    for attempt in range(_RETRIES + 1):
        try:
            return fn()
        except Exception as exc:
            if _hresult(exc) in _CALL_REJECTED and attempt < _RETRIES:
                log.info("Excel is busy during %s (try %d), waiting", what, attempt + 1)
                sleep(_RETRY_WAIT)
                continue
            raise


def _parse_address(addr: str) -> tuple[int, int, int, int]:
    first = addr.split(",")[0]
    parts = first.split(":")
    m1 = _ADDR_RE.match(parts[0].strip())
    m2 = _ADDR_RE.match(parts[-1].strip())
    if not m1 or not m2:
        raise ValueError(f"unexpected address {addr!r}")
    r1, c1 = int(m1.group(2)), _col_index(m1.group(1))
    r2, c2 = int(m2.group(2)), _col_index(m2.group(1))
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def _grid(x) -> list[list]:
    if isinstance(x, (tuple, list)):
        return [list(r) if isinstance(r, (tuple, list)) else [r] for r in x]
    return [[x]]


def _excel_value(v):
    if isinstance(v, int) and not isinstance(v, bool) and v in _EXCEL_ERRORS:
        return _EXCEL_ERRORS[v]
    return v


def read_open_workbook(*, max_chars: int = 40000, excel=None, sleep=None) -> FileText:
    """Read the active sheet of the workbook open in the running Excel.

    Only reads properties. Never starts Excel, never saves or changes anything.
    `excel` is a fake Application for tests; `sleep` replaces time.sleep there.
    """
    sleep = sleep or time.sleep
    com_ready = False
    pythoncom = None
    try:
        if excel is None:
            try:
                import pythoncom
                import win32com.client
            except ImportError as exc:
                log.warning("read_open_workbook: pywin32 is missing: %s", exc)
                return FileText(False, "error: pywin32 missing", "", "workbook")
            try:
                pythoncom.CoInitialize()
                com_ready = True
            except Exception as exc:
                # COM is already set up on this thread in another mode. It still works.
                log.info("CoInitialize: %s", exc)
            try:
                # GetActiveObject attaches to a running Excel. It never starts one.
                excel = win32com.client.GetActiveObject("Excel.Application")
            except Exception as exc:
                log.info("read_open_workbook: Excel is not running (%s)", exc)
                return FileText(False, "error: Excel not running", "", "workbook")
        return _read_open(excel, max_chars, sleep)
    except Exception as exc:
        hr = _hresult(exc)
        if hr in _CALL_REJECTED:
            log.warning("read_open_workbook: Excel stayed busy (0x%08X)", hr & 0xFFFFFFFF)
            return FileText(False, "locked", "", "workbook")
        log.warning("read_open_workbook failed: %s: %s", type(exc).__name__, exc)
        return FileText(False, f"error: {type(exc).__name__}", "", "workbook")
    finally:
        excel = None
        if com_ready and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception as exc:
                log.info("CoUninitialize: %s", exc)


def _read_open(excel, max_chars: int, sleep) -> FileText:
    def meta():
        wb = excel.ActiveWorkbook
        if wb is None:
            return None
        ws = excel.ActiveSheet
        used = ws.UsedRange
        return wb, str(wb.FullName), str(wb.Name), ws, str(ws.Name), used, str(used.Address)

    got = _retry(meta, sleep, "workbook info")
    if got is None:
        log.info("read_open_workbook: Excel has no workbook open")
        return FileText(False, "error: no workbook open", "", "workbook")
    wb, full_name, wb_name, ws, sheet_name, used, address = got

    r1, c1, r2, c2 = _parse_address(address)
    truncated = False
    rng = used
    if r2 - r1 + 1 > _MAX_ROWS or c2 - c1 + 1 > _MAX_COLS:
        truncated = True
        r2 = min(r2, r1 + _MAX_ROWS - 1)
        c2 = min(c2, c1 + _MAX_COLS - 1)
        sub = f"{_col_letter(c1)}{r1}:{_col_letter(c2)}{r2}"
        rng = _retry(lambda: ws.Range(sub), sleep, "range")

    formulas, values = _retry(lambda: (rng.Formula, rng.Value), sleep, "cell read")
    fgrid, vgrid = _grid(formulas), _grid(values)

    cells: dict[int, list] = {}
    for i, frow in enumerate(fgrid):
        vrow = vgrid[i] if i < len(vgrid) else []
        for j, f in enumerate(frow):
            v = vrow[j] if j < len(vrow) else None
            r, c = r1 + i, c1 + j
            if isinstance(f, str) and f.startswith("="):
                cells.setdefault(r, []).append((c, f, _excel_value(v)))
            elif v is not None and v != "":
                cells.setdefault(r, []).append((c, None, _excel_value(v)))

    out = _Out(max_chars)
    out.add(f"# Workbook: {wb_name}  (open in Excel, unsaved edits included)")
    out.add(f"Path: {full_name}")
    if cells:
        header = f"## Sheet: {sheet_name}  ({_bounds_text(cells)})"
        if truncated:
            header += f"  (cut to the first {_MAX_ROWS} rows x {_MAX_COLS} cols)"
        out.add(header)
        for r in sorted(cells):
            for line in _row_lines(r, cells[r]):
                if not out.add(line):
                    break
            if out.full:
                break
    else:
        out.add(f"## Sheet: {sheet_name}  (empty)")

    try:
        def others():
            res = []
            for s in wb.Sheets:
                res.append((str(s.Name), s.Visible))
                if len(res) >= 200:
                    break
            return res
        sheets = _retry(others, sleep, "sheet list")
        rest = [(n, vis) for n, vis in sheets if n != sheet_name]
        if rest:
            out.add("## Other sheets")
            for n, vis in rest:
                hidden = vis in (0, 2, False)
                out.add(f"{n}  (hidden)" if hidden else n)
    except Exception as exc:
        log.info("read_open_workbook: sheet list failed: %s: %s", type(exc).__name__, exc)

    # Where he is looking (cost plan lever 4): a look is sent only the cells in view.
    # Read-only, and optional: a chart or shape selected has no address.
    view = selection = ""
    try:
        view = str(_retry(lambda: excel.ActiveWindow.VisibleRange.Address, sleep, "view"))
    except Exception as exc:
        log.info("read_open_workbook: view not read: %s", type(exc).__name__)
    try:
        selection = str(_retry(lambda: excel.Selection.Address, sleep, "selection"))
    except Exception as exc:
        log.info("read_open_workbook: selection not read: %s", type(exc).__name__)

    truncated = truncated or out.full
    return FileText(True, "ok", full_name, "workbook", out.text(), truncated,
                    view=view, selection=selection)
