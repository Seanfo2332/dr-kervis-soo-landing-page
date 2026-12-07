"""Sets up the /admin sign-in. The owner runs this on their own computer.

It asks for a login ID (and optionally a new password) and the two Google reCAPTCHA keys, makes the
authenticator-app secret and shows it as a QR code, checks that the phone really produces the right
code, and only then stores the values in the Vercel project. Nothing is written to a file. Run it
again to move to a new phone or to change the login.

    python scripts/setup_login_security.py      (or double-click setup-login-security.cmd)

Needs: the Vercel command line, signed in; and the QR library (pip install segno).
The new settings take effect at the next deployment.
"""

import base64
import getpass
import hashlib
import hmac
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer

PROJECT = "dr-kervis-soo-landing"
SCOPE = "n8nteams"
SITE = "drkervis.com"
STEP_SECONDS = 30
CODE_TRIES = 5
DEFAULT_LOGIN_ID = "drkervis"
MIN_PASSWORD = 12

Save = Callable[[str, str, bool], None]


def ask_login(
    ask: Callable[[str], str], ask_hidden: Callable[[str], str], say: Callable[[str], None]
) -> tuple[str, str] | None:
    """The login ID and the new password ('' keeps the current one), or None if either is unusable."""
    say("\nStep 1 of 3: your login for /admin.")
    login_id = ask(f"Login ID (press Enter for {DEFAULT_LOGIN_ID}): ").strip() or DEFAULT_LOGIN_ID
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,32}", login_id):
        say("A login ID is 3 to 32 letters, numbers, dots or dashes. Nothing was saved.")
        return None
    password = ask_hidden("New password (press Enter to keep the one you use now): ")
    if not password:
        return login_id, ""
    if len(password) < MIN_PASSWORD or password != password.strip():
        say(f"A password needs at least {MIN_PASSWORD} characters, with no space at either end. Nothing was saved.")
        return None
    if ask_hidden("Type the new password once more: ") != password:
        say("The two passwords did not match. Nothing was saved.")
        return None
    return login_id, password


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    """The 6-digit code for one 30-second step (RFC 6238), the same as api/_lib/totp.js."""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def is_current_code(secret: str, code: str, now: float) -> bool:
    step = int(now // STEP_SECONDS)
    return any(hmac.compare_digest(code_at(secret, step + drift), code) for drift in (-1, 0, 1))


def looks_like_key(key: str) -> bool:
    """Google's keys begin "6L". This catches a half-copied or wrong paste only: Google gives no way to
    test a secret key in advance, so a wrong one shows up when someone signs in."""
    return re.fullmatch(r"6L[0-9A-Za-z_-]{30,60}", key) is not None


def qr_page(secret: str) -> bytes:
    import segno

    uri = f"otpauth://totp/{SITE}:admin?secret={secret}&issuer={SITE}&digits=6&period={STEP_SECONDS}"
    grouped = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
    return (
        "<!doctype html><meta charset='utf-8'><title>Scan with your authenticator app</title>"
        "<body style='font:18px system-ui;text-align:center;padding:32px'>"
        "<h1>Scan this with your authenticator app</h1>"
        "<p>Google Authenticator or Microsoft Authenticator: tap +, then scan.</p>"
        f"{segno.make(uri, error='m').svg_inline(scale=7, border=3)}"
        f"<p>Cannot scan? Choose 'enter a key' and type:<br><code>{grouped}</code></p>"
        "<p>Then go back to the black window and type the 6-digit code.</p>"
    ).encode()


def show_in_browser(secret: str) -> Callable[[], None]:
    """Serves the QR code from memory to this computer only. Returns the function that stops it."""
    page, path = qr_page(secret), f"/{secrets.token_urlsafe(16)}"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}{path}"
    print(f"A QR code is opening in your browser. If it does not, open: {address}")
    webbrowser.open(address)

    def stop() -> None:
        server.shutdown()
        server.server_close()

    return stop


def vercel_saver(folder: str) -> Save:
    """Links a throw-away folder to the project and returns the function that stores one value."""
    vercel = shutil.which("vercel")
    if not vercel:
        raise RuntimeError("the 'vercel' command was not found")

    def call(*args: str, value: str | None = None) -> None:
        done = subprocess.run(
            [vercel, *args, "--cwd", folder],
            input=value, capture_output=True, encoding="utf-8", errors="replace", timeout=180,
        )
        if done.returncode != 0:
            lines = (done.stderr or done.stdout).strip().splitlines() or ["unknown error"]
            raise RuntimeError(lines[-1].replace(value, "***") if value else lines[-1])

    call("link", "--yes", "--project", PROJECT, "--scope", SCOPE)

    def save(name: str, value: str, sensitive: bool) -> None:
        extra = ["--sensitive"] if sensitive else []
        call("env", "add", name, "production", "--force", *extra, value=value)

    return save


def run(
    *,
    ask: Callable[[str], str],
    ask_hidden: Callable[[str], str],
    say: Callable[[str], None],
    show_qr: Callable[[str], Callable[[], None]],
    save: Save,
    make_secret: Callable[[], str],
    clock: Callable[[], float],
) -> int:
    login = ask_login(ask, ask_hidden, say)
    if login is None:
        return 1
    login_id, password = login

    say("\nStep 2 of 3: the two keys from Google reCAPTCHA. Right-click pastes.")
    site_key = ask("Site Key: ").strip()
    secret_key = ask_hidden("Secret Key (nothing shows while you paste): ").strip()
    if not (looks_like_key(site_key) and looks_like_key(secret_key)) or site_key == secret_key:
        say('Both keys are needed. Each begins with "6L", and they are different. Nothing was saved.')
        return 1

    say("\nStep 3 of 3: your authenticator app.")
    secret = make_secret()
    stop_showing = show_qr(secret)
    try:
        for attempt in range(CODE_TRIES):
            code = ask("6-digit code from the app: ").replace(" ", "")
            if is_current_code(secret, code, clock()):
                break
            if attempt < CODE_TRIES - 1:
                say("That is not the right code. Wait for the next one and try again.")
        else:
            say("The code never matched. Check the phone's clock is automatic. Nothing was saved.")
            return 1
    finally:
        stop_showing()

    say("\nSaving to Vercel...")
    try:
        save("RECAPTCHA_SECRET_KEY", secret_key, True)
        save("RECAPTCHA_SITE_KEY", site_key, False)
        save("ADMIN_TOTP_SECRET", secret, True)
        save("ADMIN_USERNAME", login_id, False)
        if password:
            save("ADMIN_PASSWORD", password, True)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        say(f"Could not save to Vercel: {error}\nRun this again before anything else is changed.")
        return 1
    say(f"Saved. Your login ID is: {login_id}")
    say("Now tell Claude: done. The new sign-in starts after the next deployment.")
    return 0


def main() -> int:
    try:
        import segno  # noqa: F401  (fail before asking anything)
    except ImportError:
        print("One thing is missing. Run:  python -m pip install segno")
        return 1
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            print("Connecting to Vercel...")
            save = vercel_saver(folder)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            print(f"Could not connect to Vercel: {error}\nSign in with:  vercel login")
            return 1
        return run(
            ask=input, ask_hidden=getpass.getpass, say=print,
            show_qr=show_in_browser, save=save, make_secret=new_secret, clock=time.time,
        )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        sys.exit(1)
