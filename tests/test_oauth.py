"""OAuth implementation tests.

Run with: python3 tests/test_oauth.py

The dangerous part of the browser flow is not the redirect: it is Coop's token
response. Coop returns ``id_token`` + ``refresh_token`` and no ``access_token``
and no ``expires_in``, while Home Assistant aborts the whole flow with
``oauth_error`` when ``expires_in`` is missing. These tests pin that
normalisation, and pin that the refresh path replaces the rotating token rather
than keeping the stale one.
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "coop_supercard"
sys.path.insert(0, str(ROOT / "custom_components"))


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class OAuth2TokenRequestError(Exception):
    def __init__(self, *a, domain=None, **kw):
        super().__init__(*a)
        self.domain = domain


class FakeLocalOAuth2Implementation:
    """Mirrors LocalOAuth2Implementation's surface used by the subclass."""

    token_auth_method = "client_secret_post"

    def __init__(self, hass, domain, client_id, client_secret, authorize_url, token_url):
        self.hass = hass
        self._domain = domain
        self.client_id = client_id
        self.client_secret = client_secret
        self.authorize_url = authorize_url
        self.token_url = token_url
        self.requests: list[dict] = []

    @property
    def redirect_uri(self):
        return "https://ha.example.com/auth/external/callback"

    async def async_resolve_external_data(self, external_data):
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": external_data["code"],
                "redirect_uri": self.redirect_uri,
            }
        )

    async def _token_request(self, data):
        self.requests.append(dict(data))
        return dict(self._next_response)


_stub("homeassistant")
sys.modules["homeassistant"].__path__ = []
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub(
    "homeassistant.helpers.config_entry_oauth2_flow",
    LocalOAuth2Implementation=FakeLocalOAuth2Implementation,
    OAuth2TokenRequestError=OAuth2TokenRequestError,
    AbstractAuthorizationCodeImplementation=type("A", (), {}),
    async_get_redirect_uri=lambda hass: "https://ha.example.com/auth/external/callback",
)
_stub("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: None)
_stub("homeassistant.helpers")

pkg = types.ModuleType("coop_supercard")
pkg.__path__ = [str(PKG)]
sys.modules["coop_supercard"] = pkg


def _load(name):
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"coop_supercard.{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"coop_supercard.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


const = _load("const")
sys.modules["coop_supercard.const"] = const
oauth = _load("oauth")


def impl(response: dict) -> oauth.SupercardOAuth2Implementation:
    instance = oauth.SupercardOAuth2Implementation(hass=object(), language="de")
    instance._next_response = response  # type: ignore[attr-defined]
    return instance


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------- client auth
def test_uses_basic_client_auth():
    """Verified against the live endpoint: form-field creds answer 401, Basic does not."""
    assert oauth.SupercardOAuth2Implementation.token_auth_method == "client_secret_basic"


def test_authorize_extra_data_marks_app_source():
    data = impl({}).extra_authorize_data
    assert data["source"] == "app"
    assert data["locale"] == "de"
    assert data["scope"] == "openid supercardApp"


def test_authorize_url_uses_real_endpoint():
    instance = impl({})
    assert instance.authorize_url == "https://login.supercard.ch/cas/oidc/authorize"
    assert instance.token_url == "https://login.supercard.ch/cas/oidc/token"
    assert instance.redirect_uri.endswith("/auth/external/callback")


# ------------------------------------------------------------- normalisation
def test_missing_access_token_uses_id_token():
    """The API bearer is the id_token; the app never uses access_token."""
    instance = impl({"id_token": "ID", "refresh_token": "RT"})
    token = run(instance.async_resolve_external_data({"code": "c"}))
    assert token["access_token"] == "ID", token
    assert token["id_token"] == "ID"
    assert token["refresh_token"] == "RT"


def test_expires_in_is_always_present():
    """HA aborts the flow with oauth_error when expires_in is absent."""
    instance = impl({"id_token": "ID", "refresh_token": "RT"})
    token = run(instance.async_resolve_external_data({"code": "c"}))
    assert isinstance(token["expires_in"], int) and token["expires_in"] > 0
    assert token["expires_at"] > 0


def test_existing_access_token_is_kept():
    instance = impl({"id_token": "ID", "access_token": "AT", "refresh_token": "RT"})
    token = run(instance.async_resolve_external_data({"code": "c"}))
    assert token["access_token"] == "AT"


def test_missing_id_token_raises():
    instance = impl({"refresh_token": "RT"})
    try:
        run(instance.async_resolve_external_data({"code": "c"}))
    except OAuth2TokenRequestError as err:
        assert "id_token" in str(err)
    else:
        raise AssertionError("a response without id_token must not be accepted")


def test_missing_refresh_token_raises():
    """Without a refresh token the entry would die at the first poll."""
    instance = impl({"id_token": "ID"})
    try:
        run(instance.async_resolve_external_data({"code": "c"}))
    except OAuth2TokenRequestError as err:
        assert "refresh_token" in str(err)
    else:
        raise AssertionError("a response without refresh_token must not be accepted")


def test_provider_error_surfaces():
    instance = impl({})
    try:
        run(instance.async_resolve_external_data({"error": "access_denied"}))
    except OAuth2TokenRequestError as err:
        assert "access_denied" in str(err)
    else:
        raise AssertionError("a declined authorization must not be silently accepted")


# ------------------------------------------------------------------ rotation
def test_refresh_replaces_rotating_token():
    """Coop invalidates the old refresh token; the new one must win."""
    instance = impl({"id_token": "NEW-ID", "refresh_token": "ROTATED-2"})
    old = {
        "access_token": "OLD",
        "refresh_token": "ROTATED-1",
        "id_token": "OLD-ID",
        "expires_at": 1,
        "expires_in": 3600,
    }
    new = run(instance._async_refresh_token(old))
    assert new["refresh_token"] == "ROTATED-2", "stale refresh token would brick the entry"
    assert new["access_token"] == "NEW-ID"
    assert new["id_token"] == "NEW-ID"


def test_refresh_request_shape():
    instance = impl({"id_token": "ID", "refresh_token": "R2"})
    run(instance._async_refresh_token({"refresh_token": "R1", "expires_at": 0}))
    sent = instance.requests[-1]
    assert sent["grant_type"] == "refresh_token"
    assert sent["refresh_token"] == "R1"
    assert sent["client_id"] == const.CLIENT_ID
    assert "redirect_uri" in sent


def test_code_exchange_request_shape():
    instance = impl({"id_token": "ID", "refresh_token": "R"})
    run(instance.async_resolve_external_data({"code": "ST-123"}))
    sent = instance.requests[-1]
    assert sent["grant_type"] == "authorization_code"
    assert sent["code"] == "ST-123"
    assert sent["redirect_uri"] == "https://ha.example.com/auth/external/callback"


def main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failures = 0
    for name, fn in tests:
        try:
            fn()
        except Exception as err:  # noqa: BLE001
            failures += 1
            print(f"FAIL {name}: {type(err).__name__}: {err}")
        else:
            print(f"ok   {name}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
