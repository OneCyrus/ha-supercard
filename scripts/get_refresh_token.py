"""Login helper: get a refresh token from the Coop Supercard browser flow.

Run this on a machine with a real browser (your laptop), not on the HA host.

    python3 scripts/get_refresh_token.py

It opens the authorize URL, waits for the redirect to the Supercard API, then
exchanges the one-time code for tokens and prints the refresh token. Paste that
(or the redirect URL / code) into the integration's config flow.

Why a browser: login.supercard.ch is behind DataDome and answers 403 to curl and
to any non-browser client. The token endpoint is not gated, so only this first
step needs a browser.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler

CLIENT_ID = "api.supercard.ch"
CLIENT_SECRET = "A3s3f45uopwe--33HuhaDDEd3aeefKkLl"
REDIRECT_URI = (
    "https://api.supercard.ch/auth-redirects/api/v1/public/auth-redirects"
    "/post-authorize/redirect?language=de"
)
AUTHORIZE = "https://login.supercard.ch/cas/oidc/authorize"
TOKEN = "https://login.supercard.ch/cas/oidc/token"


def authorize_url(lang: str = "de") -> str:
    params = {
        "source": "app",
        "locale": lang,
        "response_type": "code",
        "client_id": CLIENT_ID,
        "scope": "openid supercardApp",
        "redirect_uri": REDIRECT_URI,
    }
    return f"{AUTHORIZE}?{urllib.parse.urlencode(params)}"


def exchange(code: str) -> dict:
    payload = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
        }
    ).encode()
    basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    req = urllib.request.Request(
        TOKEN,
        data=payload,
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


class _Catcher(BaseHTTPRequestHandler):
    """Optional local catcher.

    The real redirect goes to api.supercard.ch, which is why the manual flow
    (copy the URL out of the address bar) is the default. This handler exists for
    the case where the browser fails to follow the redirect and leaves you on a
    blank page: you can paste the URL back here.
    """

    code: str | None = None

    def do_GET(self):
        query = urllib.parse.urlparse(self.path).query
        code = urllib.parse.parse_qs(query).get("code", [None])[0]
        if code:
            _Catcher.code = code
            body = b"Login captured. You can close this tab."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", default="de", choices=["de", "fr", "it"])
    parser.add_argument("--code", help="Skip the browser and exchange this code")
    parser.add_argument(
        "--url", help="Skip the browser and parse a pasted redirect URL for the code"
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    code = args.code
    if args.url:
        code = urllib.parse.parse_qs(urllib.parse.urlparse(args.url).query).get("code", [None])[0]
        if not code:
            print("No ?code= in that URL", file=sys.stderr)
            return 2

    if not code:
        url = authorize_url(args.lang)
        print("Open this URL and log in:\n\n" + url + "\n")
        if not args.no_browser:
            try:
                webbrowser.open(url)
            except webbrowser.Error as err:
                print(f"(could not open a browser: {err})")
        print(
            "After login the browser lands on api.supercard.ch/…?code=ST-… (it may look\n"
            "like an error page — that is expected). Copy the whole URL and paste it here.\n"
        )
        code = input("Redirect URL or code: ").strip()
        if "code=" in code:
            code = urllib.parse.parse_qs(urllib.parse.urlparse(code).query).get("code", [None])[0]
        if not code:
            print("No code found.", file=sys.stderr)
            return 2

    try:
        tokens = exchange(code)
    except urllib.error.HTTPError as err:
        print(f"Token exchange failed ({err.code}): {err.read().decode()[:300]}", file=sys.stderr)
        return 1

    refresh = tokens.get("refresh_token")
    if not refresh:
        print("Response had no refresh_token: " + json.dumps(tokens)[:300], file=sys.stderr)
        return 1

    print("\nRefresh token (paste into the integration):\n")
    print(refresh)
    print(
        "\nKeep it private: it is a full account session. It rotates on every use,"
        "\nso once Home Assistant has it, do not use this copy again."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
