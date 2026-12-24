"""Privacy gate for Second Brain.

Decides, before any screenshot is taken, whether the window in front must never be
looked at. Design choice: block banking, password managers, incognito
and sign-in pages. WhatsApp and email stay allowed. OTP pages, payment pages and Windows
security prompts are blocked too.

Order in check(): app rules, then site rules, then title rules. First match wins.
"""

from __future__ import annotations

import logging
import ntpath
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

log = logging.getLogger("secondbrain.privacy")

R_PASSWORD = "password manager"
R_BANK = "banking site"
R_PRIVATE = "private window"
R_SIGNIN = "sign-in page"
R_PAYMENT = "payment page"
R_WINSEC = "Windows security"
R_OTP = "verification code page"
R_SETTINGS = "blocked in settings"
R_FILE = "secret file"


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str  # "" when allowed
    rule: str    # which rule matched, for the log


ALLOWED = Verdict(True, "", "")

# Apps. Exact lower-case exe names.
DEFAULT_BLOCKED_APPS: dict[str, str] = {
    # Password managers
    "1password.exe": R_PASSWORD,
    "bitwarden.exe": R_PASSWORD,
    "keepass.exe": R_PASSWORD,
    "keepassxc.exe": R_PASSWORD,
    "lastpass.exe": R_PASSWORD,
    "dashlane.exe": R_PASSWORD,
    "nordpass.exe": R_PASSWORD,
    "enpass.exe": R_PASSWORD,
    "protonpass.exe": R_PASSWORD,
    "proton pass.exe": R_PASSWORD,
    "roboform.exe": R_PASSWORD,
    "keeper.exe": R_PASSWORD,
    "keeperpasswordmanager.exe": R_PASSWORD,
    # Windows security surfaces
    "consent.exe": R_WINSEC,
    "credentialuibroker.exe": R_WINSEC,
    "lockapp.exe": R_WINSEC,
    "logonui.exe": R_WINSEC,
    "securityhealthhost.exe": R_WINSEC,
    "sechealthui.exe": R_WINSEC,
    "authhost.exe": R_WINSEC,
    "credwiz.exe": R_WINSEC,
}
# No Indian banking desktop apps: none with exe names known for sure.

# Exe name prefixes that also count (keeper*.exe and similar).
DEFAULT_BLOCKED_APP_PREFIXES: dict[str, str] = {
    "keeper": R_PASSWORD,
    "1password": R_PASSWORD,
    "bitwarden": R_PASSWORD,
    "keepass": R_PASSWORD,
    "lastpass": R_PASSWORD,
    "dashlane": R_PASSWORD,
    "nordpass": R_PASSWORD,
    "protonpass": R_PASSWORD,
    "roboform": R_PASSWORD,
}

# Sites. A host matches when it equals the domain or ends with "." + domain.
# A leading "." means subdomains only (the bare domain is not blocked).
# A trailing ".*" means that brand under any country suffix (hsbc.com, hsbc.co.in).
DEFAULT_BLOCKED_SITES: dict[str, str] = {
    # Indian banks. Only banks can register under bank.in (RBI rule), so block it all.
    "bank.in": R_BANK,
    "hdfcbank.com": R_BANK,
    "icicibank.com": R_BANK,
    "onlinesbi.sbi": R_BANK,
    "onlinesbi.com": R_BANK,
    "sbi.co.in": R_BANK,
    "axisbank.com": R_BANK,
    "kotak.com": R_BANK,
    "idfcfirstbank.com": R_BANK,
    "yesbank.in": R_BANK,
    "indusind.com": R_BANK,
    "pnbindia.in": R_BANK,
    "netpnb.com": R_BANK,
    "bankofbaroda.in": R_BANK,
    "bobibanking.com": R_BANK,
    "canarabank.com": R_BANK,
    "unionbankofindia.co.in": R_BANK,
    "unionbankonline.co.in": R_BANK,
    "federalbank.co.in": R_BANK,
    "fednetbank.com": R_BANK,
    "aubank.in": R_BANK,
    "rblbank.com": R_BANK,
    "idbibank.in": R_BANK,
    # Global banks
    "chase.com": R_BANK,
    "bankofamerica.com": R_BANK,
    "wellsfargo.com": R_BANK,
    "citi.com": R_BANK,
    "citibank.com": R_BANK,
    "hsbc.*": R_BANK,
    "sc.com": R_BANK,
    "barclays.*": R_BANK,
    # Payment pages. Not paytm.com as a whole: it is also a news site.
    "checkout.razorpay.com": R_PAYMENT,
    "api.razorpay.com": R_PAYMENT,
    "pages.razorpay.com": R_PAYMENT,
    "secure.payu.in": R_PAYMENT,
    "billdesk.com": R_PAYMENT,
    "ccavenue.com": R_PAYMENT,
    "pay.google.com": R_PAYMENT,
    "payments.google.com": R_PAYMENT,
    "paypal.com": R_PAYMENT,
    "phonepe.com": R_PAYMENT,
    "securegw.paytm.in": R_PAYMENT,
    "checkout.stripe.com": R_PAYMENT,
    # Sign-in hosts
    "accounts.google.com": R_SIGNIN,
    "login.microsoftonline.com": R_SIGNIN,
    "login.live.com": R_SIGNIN,
    "login.microsoft.com": R_SIGNIN,
    "appleid.apple.com": R_SIGNIN,
    "idmsa.apple.com": R_SIGNIN,
    ".auth0.com": R_SIGNIN,
    "login.yahoo.com": R_SIGNIN,
    "signin.aws.amazon.com": R_SIGNIN,
    # Password-manager web vaults
    "vault.bitwarden.com": R_PASSWORD,
    "vault.bitwarden.eu": R_PASSWORD,
    "my.1password.com": R_PASSWORD,
    "my.1password.eu": R_PASSWORD,
    "lastpass.com": R_PASSWORD,
    "keepersecurity.com": R_PASSWORD,
}

# Title rules. Titles are first split into segments on " - ", " | ", " : ", " / ",
# " · " and spaced dashes, one segment per line, and matched with re.I and re.M.
# So ^ and $ mean the start and end of one segment.
_SIGN = r"(?:sign|log)[ -]?(?:in|on)"
_TITLE_RULES: list[tuple[str, str, str]] = [
    # (label for the log, regex, reason)
    ("incognito", r"\bincognito\b", R_PRIVATE),
    ("inprivate", r"\binprivate\b", R_PRIVATE),
    ("private window", r"\bprivate (?:window|browsing|tab)\b", R_PRIVATE),
    ("(private)", r"\(private\)", R_PRIVATE),
    # Sign-in. The phrase must be the purpose of a whole segment, not a word in a headline.
    # "Sign in", "Log in page", "Welcome back! Log in"
    ("sign in", rf"^(?:please |welcome back[!.,]? )?{_SIGN}(?: (?:page|screen|required|here))?[.!]?$", R_SIGNIN),
    # "Sign in to your account", "Sign in with Google", "Sign In or Create Account"
    ("sign in to", rf"^(?:please )?{_SIGN} (?:to|with|into|using|via|or|and|for)(?: \S+){{1,5}}[.!]?$", R_SIGNIN),
    # "Amazon Sign-In", "Customer Login", "Welcome back! Log in"
    ("brand sign in", rf"^(?:\S+ ){{1,3}}{_SIGN}(?: page)?[.!]?$", R_SIGNIN),
    # OTP
    ("otp", r"\botp\b", R_OTP),
    ("verification code", r"\bverification code\b", R_OTP),
    ("two-factor", r"\btwo[- ]?factor\b", R_OTP),
    ("2-step verification", r"\b2[- ]?step verification\b", R_OTP),
    ("enter code", r"\benter (?:the |your )?code\b", R_OTP),
    ("one-time password", r"\bone[- ]time password\b", R_OTP),
    # Banking
    ("net banking", r"\bnet ?banking\b", R_BANK),
    ("internet banking", r"\binternet banking\b", R_BANK),
    ("online banking", r"\bonline banking\b", R_BANK),
    # Payment
    ("checkout", r"\bcheckout\b", R_PAYMENT),
    ("payment page", r"\bpayment (?:page|gateway|method|details)\b", R_PAYMENT),
    ("pay now", r"\bpay now\b", R_PAYMENT),
    ("card details", r"\bcard details\b", R_PAYMENT),
    ("enter card", r"\benter (?:your )?(?:card|cvv|upi pin)\b", R_PAYMENT),
]

DEFAULT_BLOCKED_TITLES: list[tuple[str, str]] = [(rx, reason) for _, rx, reason in _TITLE_RULES]

_FLAGS = re.IGNORECASE | re.MULTILINE
_SEGMENT_SPLIT = re.compile(r"\s+[-|:/·\u2013\u2014]+\s+")
_HOST_OK = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")
_COUNTRY_TAIL = re.compile(r"^[a-z]{2,3}(?:\.[a-z]{2,3})?$")


# Helpers

def _norm_exe(exe: str) -> str:
    name = ntpath.basename((exe or "").strip().strip('"')).lower()
    if name and "." not in name:
        name += ".exe"
    return name


def _norm_domain(domain: str) -> str:
    return (domain or "").strip().lower().rstrip(".")


def _host_of(url: str | None) -> str | None:
    """Return a lower-case host name, or None when the text is not a usable URL."""
    if not url:
        return None
    text = url.strip()
    if not text or any(ch.isspace() for ch in text):
        return None  # a search phrase or junk
    if "://" not in text:
        text = "//" + text
    try:
        host = urlsplit(text).hostname
    except ValueError as exc:
        log.debug("Could not parse url %r: %s", url, exc)
        return None
    if not host:
        return None
    host = host.rstrip(".")
    if not _HOST_OK.match(host):
        return None
    return host


def _host_matches(host: str, domain: str) -> bool:
    if domain.startswith("."):
        return host.endswith(domain)
    if domain.endswith(".*"):
        brand = domain[:-2]
        labels = host.split(".")
        for i, label in enumerate(labels):
            if label == brand:
                tail = ".".join(labels[i + 1:])
                return bool(tail) and bool(_COUNTRY_TAIL.match(tail))
        return False
    return host == domain or host.endswith("." + domain)


def _segments(title: str) -> str:
    return "\n".join(part.strip() for part in _SEGMENT_SPLIT.split(title or "") if part.strip())


def _split_item(item, default_reason: str) -> tuple[str, str]:
    if isinstance(item, (tuple, list)) and len(item) == 2:
        return str(item[0]), str(item[1])
    return str(item), default_reason


class Privacy:
    def __init__(self, *, extra_apps=(), extra_sites=(), extra_titles=(), allow_apps=(), allow_sites=()):
        self._allow_apps = {_norm_exe(a) for a in allow_apps if _norm_exe(a)}
        self._allow_sites = {_norm_domain(s) for s in allow_sites if _norm_domain(s)}

        self._apps = {k: v for k, v in DEFAULT_BLOCKED_APPS.items() if k not in self._allow_apps}
        self._extra_apps: dict[str, str] = {}
        for item in extra_apps:
            name, reason = _split_item(item, R_SETTINGS)
            if _norm_exe(name):
                self._extra_apps[_norm_exe(name)] = reason

        self._sites = {k: v for k, v in DEFAULT_BLOCKED_SITES.items() if k not in self._allow_sites}
        self._extra_sites: dict[str, str] = {}
        for item in extra_sites:
            domain, reason = _split_item(item, R_SETTINGS)
            domain = _norm_domain(domain)
            if domain:
                self._extra_sites[domain] = reason

        self._titles: list[tuple[str, re.Pattern, str]] = [
            (label, re.compile(rx, _FLAGS), reason) for label, rx, reason in _TITLE_RULES
        ]
        for item in extra_titles:
            rx, reason = _split_item(item, R_SETTINGS)
            try:
                self._titles.append((rx, re.compile(rx, _FLAGS), reason))
            except re.error as exc:
                log.warning("Ignored bad title pattern %r from settings: %s", rx, exc)

    # Window check

    def check(self, exe: str, title: str, url: str | None = None) -> Verdict:
        v = self._check_app(exe)
        if v:
            return v
        v = self._check_site(url)
        if v:
            return v
        v = self._check_title(title)
        if v:
            return v
        return ALLOWED

    def _check_app(self, exe: str) -> Verdict | None:
        name = _norm_exe(exe)
        if not name:
            return None
        if name in self._extra_apps:
            return Verdict(False, self._extra_apps[name], f"app:{name}")
        if name in self._allow_apps:
            return None
        if name in self._apps:
            return Verdict(False, self._apps[name], f"app:{name}")
        for prefix, reason in DEFAULT_BLOCKED_APP_PREFIXES.items():
            if name.startswith(prefix):
                return Verdict(False, reason, f"app:{prefix}*")
        return None

    def _check_site(self, url: str | None) -> Verdict | None:
        host = _host_of(url)
        if not host:
            return None
        for domain, reason in self._extra_sites.items():
            if _host_matches(host, domain):
                return Verdict(False, reason, f"site:{domain}")
        if any(_host_matches(host, allowed) for allowed in self._allow_sites):
            return None
        for domain, reason in self._sites.items():
            if _host_matches(host, domain):
                return Verdict(False, reason, f"site:{domain}")
        return None

    def _check_title(self, title: str) -> Verdict | None:
        text = _segments(title)
        if not text:
            return None
        for label, pattern, reason in self._titles:
            if pattern.search(text):
                return Verdict(False, reason, f"title:{label}")
        return None

    # File check

    def check_path(self, path: str) -> Verdict:
        if not path:
            return ALLOWED
        parts = [p for p in re.split(r"[\\/]+", path.strip()) if p]
        if not parts:
            return ALLOWED
        name = parts[-1]
        lower = name.lower()
        for folder in parts[:-1]:
            if folder.lower() in _SECRET_FOLDERS:
                return Verdict(False, R_FILE, f"path:folder:{folder.lower()}")
        if lower in _SECRET_FOLDERS:
            return Verdict(False, R_FILE, f"path:folder:{lower}")
        ext = ntpath.splitext(lower)[1]
        if ext in _SECRET_EXTENSIONS:
            return Verdict(False, R_FILE, f"path:ext:{ext}")
        if lower == ".env" or lower.startswith(".env."):
            return Verdict(False, R_FILE, "path:name:.env")
        for part in parts:
            if re.fullmatch(r"[a-zA-Z]:", part):
                continue  # drive letter
            words = " " + re.sub(r"[_\-.\s]+", " ", part.lower()).strip() + " "
            match = _SECRET_WORDS.search(words)
            if match:
                return Verdict(False, R_FILE, f"path:name:{match.group(1)}")
            if _STATEMENT.search(words) and _BANKISH.search(words):
                return Verdict(False, R_FILE, "path:name:bank statement")
        return ALLOWED

    # Text check

    def check_text(self, text: str) -> Verdict:
        if not text:
            return ALLOWED
        if _PRIVATE_KEY.search(text):
            return Verdict(False, "private key", "text:private key")
        for label, pattern in _API_KEYS:
            if pattern.search(text):
                return Verdict(False, "API key", f"text:{label}")
        for match in _CARD_CANDIDATE.finditer(text):
            digits = re.sub(r"\D", "", match.group(0))
            if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn_ok(digits):
                return Verdict(False, "card number", "text:card number")
        return ALLOWED


# File and text patterns

_SECRET_EXTENSIONS = {".kdbx", ".kdb", ".pfx", ".p12", ".pem", ".key", ".ppk", ".jks",
                      ".keystore", ".wallet"}
_SECRET_FOLDERS = {".ssh", ".gnupg", ".aws"}
# Names are lower-cased and separators (_ - . space) turned into single spaces first.
_SECRET_WORDS = re.compile(
    r" (passwords?|passwd|credentials?|secrets?|aadhaa?r|pan card|passport|salary slips?|"
    r"pay ?slips?|form 16|id rsa|id ed25519|recovery codes?|seed phrase|private keys?|"
    r"bank statements?) "
)
_STATEMENT = re.compile(r" statements? ")
_BANKISH = re.compile(
    r" (bank|account|acct|a c|hdfc|icici|sbi|axis|kotak|idfc|indusind|pnb|baroda|canara|"
    r"federal|rbl|idbi|citi|hsbc|chase|barclays) "
)

# Any letter case: OCR and some tools write the header in lower case.
_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----", re.I)
_API_KEYS = [
    ("anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}")),
    ("sk key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    # OpenAI project, service-account and admin keys: "sk-proj-...", "sk-svcacct-...".
    ("openai key", re.compile(r"\bsk-(?:proj|svcacct|admin|None)-[A-Za-z0-9_\-]{20,}")),
    ("aws key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws secret", re.compile(
        r"(?i)\baws_secret_access_key\s*[=:]\s*[\"']?[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])")),
    ("github token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b")),
    ("github token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("google key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("stripe key", re.compile(r"\b[sr]k_(?:live|test)_[0-9A-Za-z]{16,}")),
    ("slack token", re.compile(r"\bxox[abprs]-[0-9A-Za-z\-]{10,}")),
    ("hugging face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("groq key", re.compile(r"\bgsk_[A-Za-z0-9]{40,}")),
    # Keys of the other services used on this PC (2026-12-22), each with a mark of its own.
    ("openrouter key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{32,}")),
    ("elevenlabs key", re.compile(r"\bsk_[0-9a-f]{40,}\b")),
    ("nvidia key", re.compile(r"\bnvapi-[A-Za-z0-9_\-]{40,}")),
    ("cerebras key", re.compile(r"\bcsk-[A-Za-z0-9]{32,}")),
    ("cloudflare token", re.compile(r"\bcf(?:ut|at|k)_[A-Za-z0-9]{36,}")),
    ("telegram bot token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_\-]{32,34}(?![A-Za-z0-9_\-])")),
    ("google oauth secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_\-]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")),
]
# A space may also be a non-breaking or narrow space: web pages often group card digits
# with those, and on screen they look the same as the plain spaces checked before.
_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ \-\u00a0\u2007\u202f]?){12,18}\d(?!\d)")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0
