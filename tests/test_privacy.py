import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from secondbrain.privacy import (  # noqa: E402
    DEFAULT_BLOCKED_APPS,
    DEFAULT_BLOCKED_SITES,
    DEFAULT_BLOCKED_TITLES,
    Privacy,
    Verdict,
)

P = Privacy()


class BaseCase(unittest.TestCase):
    def blocked(self, verdict, reason=None, rule=None):
        self.assertFalse(verdict.allowed, verdict)
        if reason is not None:
            self.assertEqual(verdict.reason, reason)
        if rule is not None:
            self.assertEqual(verdict.rule, rule)

    def allowed(self, verdict):
        self.assertTrue(verdict.allowed, verdict)
        self.assertEqual(verdict.reason, "")
        self.assertEqual(verdict.rule, "")


class ShapeTests(BaseCase):
    def test_defaults_shape(self):
        self.assertIn("bitwarden.exe", DEFAULT_BLOCKED_APPS)
        self.assertIn("hdfcbank.com", DEFAULT_BLOCKED_SITES)
        self.assertTrue(all(isinstance(rx, str) and isinstance(r, str) for rx, r in DEFAULT_BLOCKED_TITLES))
        self.assertNotIn("paytm.com", DEFAULT_BLOCKED_SITES)
        self.assertNotIn("whatsapp.exe", DEFAULT_BLOCKED_APPS)

    def test_verdict_frozen(self):
        v = Verdict(True, "", "")
        with self.assertRaises(Exception):
            v.allowed = False

    def test_empty_inputs_allowed(self):
        self.allowed(P.check("", "", None))
        self.allowed(P.check("", "", ""))
        self.allowed(P.check(None, None, None))


class AppTests(BaseCase):
    def test_password_managers(self):
        self.blocked(P.check("bitwarden.exe", "Bitwarden"), "password manager", "app:bitwarden.exe")
        self.blocked(P.check("KeePassXC.exe", "db.kdbx - KeePassXC"), "password manager", "app:keepassxc.exe")
        self.blocked(P.check(r"C:\Program Files\1Password\1Password.EXE", "1Password"), "password manager")
        self.blocked(P.check("KeeperDesktop.exe", "Keeper"), "password manager", "app:keeper*")

    def test_windows_security(self):
        self.blocked(P.check("consent.exe", "User Account Control"), "Windows security", "app:consent.exe")
        self.blocked(P.check("CredentialUIBroker.exe", "Windows Security"), "Windows security")
        self.blocked(P.check("LockApp.exe", ""), "Windows security")
        self.blocked(P.check("SecHealthUI.exe", "Windows Security"), "Windows security")

    def test_ordinary_apps_allowed(self):
        self.allowed(P.check("WhatsApp.exe", "WhatsApp"))
        self.allowed(P.check("OUTLOOK.EXE", "Inbox - Outlook"))
        self.allowed(P.check("EXCEL.EXE", "DCF model v3.xlsx - Excel"))
        self.allowed(P.check("keepnotes.exe", "Notes"))  # not keeper / keepass

    def test_exe_without_extension(self):
        self.blocked(P.check("Bitwarden", ""), "password manager")


class SiteTests(BaseCase):
    def test_bank_with_and_without_scheme(self):
        self.blocked(P.check("brave.exe", "NetBanking", "https://netbanking.hdfcbank.com/netbanking/"),
                     "banking site", "site:hdfcbank.com")
        self.blocked(P.check("brave.exe", "x", "netbanking.hdfcbank.com/netbanking"), "banking site")
        self.blocked(P.check("brave.exe", "x", "hdfcbank.com"), "banking site")
        self.blocked(P.check("brave.exe", "x", "HTTPS://WWW.ICICIBANK.COM:443/login?x=1"), "banking site")
        self.blocked(P.check("brave.exe", "x", "retail.onlinesbi.sbi/retail/login.htm"), "banking site")
        self.blocked(P.check("brave.exe", "x", "www.hdfc.bank.in"), "banking site", "site:bank.in")
        self.blocked(P.check("brave.exe", "x", "hdfcbank.com."), "banking site")

    def test_lookalikes_not_matched(self):
        self.allowed(P.check("brave.exe", "x", "hdfcbank.com.evil.example"))
        self.allowed(P.check("brave.exe", "x", "nothdfcbank.com"))
        self.allowed(P.check("brave.exe", "x", "https://evil.example/hdfcbank.com"))
        self.allowed(P.check("brave.exe", "x", "mychase.com.example.org"))
        self.allowed(P.check("brave.exe", "x", "hsbc.com.evil.example"))
        self.allowed(P.check("brave.exe", "x", "sc.com.au.example.net"))

    def test_wildcard_brands(self):
        self.blocked(P.check("brave.exe", "x", "www.hsbc.co.in"), "banking site", "site:hsbc.*")
        self.blocked(P.check("brave.exe", "x", "online.hsbc.com"), "banking site")
        self.blocked(P.check("brave.exe", "x", "bank.barclays.co.uk/olb"), "banking site")
        self.allowed(P.check("brave.exe", "x", "hsbcfans.com"))

    def test_payments(self):
        self.blocked(P.check("brave.exe", "x", "https://checkout.razorpay.com/v1"), "payment page")
        self.blocked(P.check("brave.exe", "x", "secure.payu.in/_payment"), "payment page")
        self.blocked(P.check("brave.exe", "x", "www.paypal.com/signin"), "payment page")
        self.allowed(P.check("brave.exe", "Paytm news", "paytm.com/blog/some-news"))
        self.allowed(P.check("brave.exe", "Razorpay", "razorpay.com/docs"))
        self.allowed(P.check("brave.exe", "Google", "google.com"))

    def test_sign_in_hosts(self):
        self.blocked(P.check("brave.exe", "Google", "accounts.google.com/v3/signin"), "sign-in page")
        self.blocked(P.check("brave.exe", "x", "login.microsoftonline.com"), "sign-in page")
        self.blocked(P.check("brave.exe", "x", "mytenant.us.auth0.com/u/login"), "sign-in page", "site:.auth0.com")
        self.allowed(P.check("brave.exe", "Auth0 docs", "auth0.com/docs"))
        self.allowed(P.check("brave.exe", "x", "mail.google.com/mail/u/0/#inbox"))

    def test_vaults(self):
        self.blocked(P.check("brave.exe", "x", "vault.bitwarden.com/#/vault"), "password manager")
        self.blocked(P.check("brave.exe", "x", "my.1password.com"), "password manager")
        self.allowed(P.check("brave.exe", "x", "bitwarden.com/blog"))

    def test_garbage_urls(self):
        for url in (None, "", "best biryani near me", "http://", "::::", "https://[::1", "hdfcbank",
                    "   ", "http://:80", "javascript:void(0)"):
            with self.subTest(url=url):
                self.allowed(P.check("brave.exe", "Some page", url))

    def test_app_before_site_before_title(self):
        v = P.check("bitwarden.exe", "Sign in", "hdfcbank.com")
        self.assertEqual(v.rule, "app:bitwarden.exe")
        v = P.check("brave.exe", "Sign in", "hdfcbank.com")
        self.assertEqual(v.rule, "site:hdfcbank.com")


class TitleTests(BaseCase):
    MUST_NOT_BLOCK = [
        "WhatsApp",
        "Inbox (3) - Gmail - Brave",
        "Why Indian banks are raising deposit rates - Mint - Brave",
        "The banking crisis explained - YouTube",
        "How to design a better login page - Medium - Brave",
        "Sign-in friction is killing your funnel - Substack",
        "Password managers compared: which is best? - Wired",
        "Central bank digital currency - Wikipedia",
        "DCF model v3.xlsx - Excel",
        "Claude",
        "Payments banks in India - Economic Times",
        "private equity primer - Brave",
        "A private matter - Netflix",
        # More negatives
        "Sign up for our newsletter - Brave",
        "Sign-up - Example",
        "Logistics in India - Mint",
        "Login flows that convert - UX Collective - Brave",
        "Why private credit is booming - FT",
        "Code review notes - GitHub - Brave",
    ]

    def test_must_not_block(self):
        for title in self.MUST_NOT_BLOCK:
            with self.subTest(title=title):
                self.allowed(P.check("brave.exe", title, None))

    def test_private_windows(self):
        for title in ("New Tab - Google Chrome (Incognito)", "InPrivate - Microsoft Edge",
                      "Mozilla Firefox Private Browsing", "Some page (Private) - Brave",
                      "Private Window with Tor - Brave", "New Incognito Tab"):
            with self.subTest(title=title):
                self.blocked(P.check("brave.exe", title), "private window")

    def test_sign_in_titles(self):
        for title in ("Sign in - Google Accounts - Brave", "Sign In | Microsoft",
                      "Log in to Twitter / X", "Sign in to GitHub \u00b7 GitHub",
                      "Amazon Sign-In", "Login", "Login page - Example Corp",
                      "Welcome back! Log in", "Sign In or Create Account - Brave",
                      "Sign On to View Your Accounts", "Customer Login - Brave",
                      "Log in \u2013 Notion", "Sign in with Google"):
            with self.subTest(title=title):
                self.blocked(P.check("brave.exe", title), "sign-in page")

    def test_otp(self):
        for title in ("Enter OTP - Bank", "Your verification code - Brave",
                      "Two-factor authentication - GitHub", "2-Step Verification - Brave",
                      "Enter the code we sent", "One-time password"):
            with self.subTest(title=title):
                self.blocked(P.check("brave.exe", title), "verification code page")
        self.allowed(P.check("brave.exe", "Hotpot recipes - Brave"))
        self.allowed(P.check("brave.exe", "Code of conduct - Brave"))

    def test_banking_titles(self):
        self.blocked(P.check("brave.exe", "Welcome to NetBanking - Brave"), "banking site")
        self.blocked(P.check("brave.exe", "Internet Banking | Some Bank"), "banking site")
        self.blocked(P.check("brave.exe", "Online Banking - Brave"), "banking site")
        self.allowed(P.check("brave.exe", "Banking on India's growth - Mint"))
        self.allowed(P.check("brave.exe", "Net interest margins of banks - Brave"))

    def test_payment_titles(self):
        for title in ("Checkout - Amazon.in", "Payment page - Store", "Pay now - Brave",
                      "Enter card details - Brave", "Enter your CVV", "Choose a payment method - Brave",
                      "Enter UPI PIN"):
            with self.subTest(title=title):
                self.blocked(P.check("brave.exe", title), "payment page")
        self.allowed(P.check("brave.exe", "Payment systems in India - Wikipedia"))
        self.allowed(P.check("brave.exe", "Card games for kids - Brave"))


class SettingsTests(BaseCase):
    def test_extra_apps_sites_titles(self):
        p = Privacy(extra_apps=["Signal.exe"], extra_sites=["example.org"], extra_titles=[r"\btax return\b"])
        self.blocked(p.check("signal.exe", "Signal"), "blocked in settings", "app:signal.exe")
        self.blocked(p.check("brave.exe", "x", "docs.example.org/a"), "blocked in settings", "site:example.org")
        self.blocked(p.check("brave.exe", "My Tax Return 2026 - Brave"), "blocked in settings")
        self.allowed(p.check("brave.exe", "Taxes explained"))
        self.allowed(P.check("signal.exe", "Signal"))

    def test_allow_removes_defaults(self):
        p = Privacy(allow_apps=["KeePassXC.exe"], allow_sites=["kotak.com"])
        self.allowed(p.check("keepassxc.exe", "KeePassXC"))
        self.blocked(p.check("bitwarden.exe", "Bitwarden"), "password manager")
        self.allowed(p.check("brave.exe", "Kotak", "www.kotak.com/en/investor-relations.html"))
        self.blocked(p.check("brave.exe", "x", "hdfcbank.com"), "banking site")
        # The default object is untouched.
        self.blocked(P.check("brave.exe", "x", "kotak.com"), "banking site")

    def test_allow_does_not_skip_titles(self):
        p = Privacy(allow_sites=["kotak.com"])
        self.blocked(p.check("brave.exe", "Kotak Net Banking - Brave", "kotak.com"), "banking site")

    def test_bad_regex_logged_and_ignored(self):
        with self.assertLogs("secondbrain.privacy", "WARNING"):
            p = Privacy(extra_titles=["([unclosed", r"\bsecret project\b"])
        self.allowed(p.check("brave.exe", "([unclosed"))
        self.blocked(p.check("brave.exe", "Secret Project - Docs"), "blocked in settings")


class PathTests(BaseCase):
    def test_extensions(self):
        for path in (r"C:\path\to\main.kdbx", r"C:\path\to\me.PFX", "id.pem", r"C:\path\to\server.key",
                     "putty.ppk", "release.keystore", "app.jks", "old.kdb", "my.p12", "coins.wallet"):
            with self.subTest(path=path):
                self.blocked(P.check_path(path), "secret file")

    def test_folders(self):
        self.blocked(P.check_path(r"C:\Users\me\.ssh\config"), rule="path:folder:.ssh")
        self.blocked(P.check_path("/home/me/.gnupg/pubring.kbx"))
        self.blocked(P.check_path(r"C:\Users\me\.aws\config"))
        self.allowed(P.check_path(r"C:\Users\me\ssh notes\config.txt"))

    def test_secret_names(self):
        for path in ("passwords.txt", "My_Passwords.xlsx", "old-passwd", "credentials.json",
                     "client_secret.json", "Aadhaar card.pdf", "PAN card scan.jpg", "passport.pdf",
                     "salary slip march.pdf", "Payslip_Oct.pdf", "Form 16 FY26.pdf", ".env",
                     ".env.local", "id_rsa", "GitHub recovery codes.txt", "seed phrase.txt",
                     "private key backup.txt", "HDFC bank statement Oct.pdf",
                     "Account statement Sept.pdf", "ICICI statement 2026.pdf",
                     r"C:\path\to\Passwords\list.txt", "Password managers compared.pdf"):
            with self.subTest(path=path):
                self.blocked(P.check_path(path), "secret file")

    def test_allowed_names(self):
        for path in ("DCF model v3.xlsx", "Bank valuation - HDFC.xlsx", "Statement of purpose.docx",
                     "environment notes.md", "Income statement model.xlsx", r"C:\path\to\notes.txt",
                     "passage.txt", "keynote.pptx", "", "Secretariat history.pdf"):
            with self.subTest(path=path):
                self.allowed(P.check_path(path))


class TextTests(BaseCase):
    def test_cards(self):
        self.blocked(P.check_text("card 4111 1111 1111 1111 exp 12/29"), "card number")
        self.blocked(P.check_text("5500-0000-0000-0004"), "card number")
        self.blocked(P.check_text("pay with 4111111111111111"), "card number")
        self.blocked(P.check_text("amex 3782 822463 10005"), "card number")

    def test_not_cards(self):
        for text in ("4111 revenue", "1234567890123", "+91 98765 43210", "FY2026 and 2027",
                     "0000 0000 0000 0000", "4444444444444444", "4111 1111 1111 1112",
                     "Revenue 12,345,678 and 9,876,543", ""):
            with self.subTest(text=text):
                self.allowed(P.check_text(text))

    def test_api_keys(self):
        self.blocked(P.check_text("key=sk-ant-api03-abcdefghijklmnop"), "API key")
        self.blocked(P.check_text("OPENAI sk-abcdefghijklmnopqrstuvwx"), "API key")
        self.blocked(P.check_text("AKIA" + "ABCDEFGHIJKLMNOP"), "API key")  # split: no scanner hit
        self.blocked(P.check_text("ghp_" + "a" * 36), "API key")
        self.blocked(P.check_text("Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abcdefghijk"), "API key")
        self.allowed(P.check_text("the task-list is short"))
        self.allowed(P.check_text("AKIA is a prefix"))
        self.allowed(P.check_text("ghp_short"))

    def test_api_keys_of_other_providers(self):
        # Made-up values in each provider's published shape. Built from pieces so that a
        # secret scanner reading this file sees no key.
        tail = "Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5bC7dE9fG1hJ3kL5mN"
        for text in ("OPENAI_API_KEY=sk-" + "proj-" + tail + "_x-Y",
                     "sk-" + "svcacct-" + tail,
                     "key=AI" + "za" + tail[:35],
                     "github" + "_pat_" + "11ABCDEFG0_" + tail,
                     "gh" + "o_" + tail[:36],
                     "sk_" + "live_" + tail[:24],
                     "xo" + "xb-123456789012-" + tail[:24],
                     "h" + "f_" + tail[:34],
                     "gs" + "k_" + tail[:52]):
            with self.subTest(text=text[:12]):
                self.blocked(P.check_text(text), "API key")
        for text in ("the proj-plan is due", "AIza is a prefix", "hf_short", "gsk_short",
                     "sk_live_ is how a Stripe key starts", "xoxb- tokens are for bots",
                     "github_pat_ starts a fine-grained token"):
            with self.subTest(text=text):
                self.allowed(P.check_text(text))

    def test_private_key(self):
        BEGIN = "-----" + "BEGIN "    # built here so secret scanners skip this file
        self.blocked(P.check_text(BEGIN + "RSA PRIVATE KEY-----\nMIIE"), "private key")
        self.blocked(P.check_text(BEGIN + "OPENSSH PRIVATE KEY-----"), "private key")
        self.blocked(P.check_text(BEGIN + "PRIVATE KEY-----"), "private key")
        self.allowed(P.check_text("-----BEGIN PUBLIC KEY-----"))
        self.allowed(P.check_text("A private key is a secret number."))


if __name__ == "__main__":
    unittest.main()
