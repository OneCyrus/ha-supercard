"""Constants for the Coop Supercard integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "coop_supercard"

# ---------------------------------------------------------------- API surface
# Verified against ch.coop.supercard 6.13.1; see docs/API-NOTES.md.
API_HOST = "https://api.supercard.ch"
TOKEN_HOST = "https://login.supercard.ch"

CLIENT_ID = "api.supercard.ch"
# Shipped in the app bundle (chunk-G7P7VEEF.js). This is a public OAuth client:
# the secret is not a secret, it is fixed protocol configuration.
CLIENT_SECRET = "A3s3f45uopwe--33HuhaDDEd3aeefKkLl"

# The app is an OAuth client whose redirect is a SERVER hop: CAS redirects to
# api.supercard.ch/auth-redirects/..., which then bounces to the app's own
# custom scheme (ch.coop.supercard://). That second hop is what Safari shows as
# "Seite nicht verfügbar" when Home Assistant's callback is not on Coop's
# allow-list -- see docs/API-NOTES.md.
REDIRECT_URI = (
    "https://api.supercard.ch/auth-redirects/api/v1/public/auth-redirects"
    "/post-authorize/redirect?language=de"
)
AUTHORIZE_URL = f"{TOKEN_HOST}/cas/oidc/authorize"
# The page a human starts from. DataDome is a non-issue here because the browser
# arrives normally and the site handles the challenge itself.
LOGIN_PAGE_URL = "https://www.supercard.ch/de/profitieren/avantages/mes-achats.html"
TOKEN_ENDPOINT = f"{TOKEN_HOST}/cas/oidc/token"

X_CLIENT_ID = "APP_SUPERCARD"

DEFAULT_LANGUAGE = "de"
LANGUAGES = ["de", "fr", "it"]

REQUEST_TIMEOUT = 30

# -------------------------------------------------------------------- polling
# The app refreshes superpoints at most once a minute and re-reads coupons on
# screen focus -- it does not poll in the background. 15 minutes is plenty for
# points/coupons and is deliberately gentler than the app so a shared production
# API does not see Home Assistant as a traffic source.
DEFAULT_SCAN_INTERVAL = timedelta(minutes=15)
MIN_SCAN_INTERVAL = timedelta(minutes=5)

# Collecion passes move slowly too, but they ride the same poll: one extra call.

# Coupons expiring inside this window raise the binary sensor.
EXPIRY_WARNING_DAYS = 3

# ---------------------------------------------------------------- config keys
CONF_REFRESH_TOKEN = "refresh_token"
CONF_ID_TOKEN = "id_token"
CONF_LANGUAGE = "language"
CONF_DEVICE_ID = "device_id"
CONF_CODE = "authorization_code"
CONF_SCAN_INTERVAL = "scan_interval"

MANUFACTURER = "Coop"
MODEL = "Supercard"
