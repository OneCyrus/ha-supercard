"""Config flow tests: the login path a person actually walks through.

Run with: python3 tests/test_config_flow.py

The interesting cases are the ones that create a *wrong* entry: a URL with no
code, a code that the token endpoint rejects, and a token that exchanges fine but
cannot read protected data. Each must fail before an entry exists.
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "coop_supercard"
sys.path.insert(0, str(ROOT / "custom_components"))


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class AbortFlow(Exception):
    def __init__(self, reason):
        self.reason = reason


class FakeConfigFlow:
    """Records what the flow decides instead of rendering a form."""

    VERSION = 1

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()

    def __init__(self):
        self.context = {}
        self.hass = types.SimpleNamespace(config_entries=FakeEntries())

    async def async_set_unique_id(self, uid):
        self._unique = uid

    def _abort_if_unique_id_configured(self):
        if getattr(self, "existing_unique", None) == getattr(self, "_unique", None):
            raise AbortFlow("already_configured")

    def async_show_form(self, step_id, data_schema=None, errors=None, description_placeholders=None):
        return {
            "type": "form",
            "step_id": step_id,
            "errors": errors or {},
            "placeholders": description_placeholders or {},
            "schema": data_schema,
        }

    def async_create_entry(self, title, data):
        return {"type": "create_entry", "title": title, "data": data}

    def async_abort(self, reason):
        return {"type": "abort", "reason": reason}


class FakeEntries:
    def __init__(self):
        self.store = {}

    def async_get_entry(self, entry_id):
        return self.store.get(entry_id)

    def async_update_entry(self, entry, data=None, **kw):
        if data is not None:
            entry.data = data

    async def async_reload(self, entry_id):
        return True


class FakeOptionsFlow:
    def __init__(self):
        self.config_entry = types.SimpleNamespace(options={})

    def async_show_form(self, step_id, data_schema=None, **kw):
        return {"type": "form", "step_id": step_id, "schema": data_schema}

    def async_create_entry(self, data):
        return {"type": "create_entry", "data": data}


_stub("homeassistant")
sys.modules["homeassistant"].__path__ = []
_stub(
    "homeassistant.config_entries",
    ConfigFlow=FakeConfigFlow,
    ConfigFlowResult=dict,
    OptionsFlow=FakeOptionsFlow,
)
_stub(
    "homeassistant.const",
    CONF_EMAIL="email",
    CONF_PASSWORD="password",
    PERCENTAGE="%",
    Platform=types.SimpleNamespace(SENSOR="sensor", BINARY_SENSOR="binary_sensor", BUTTON="button"),
)
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub(
    "homeassistant.exceptions",
    ConfigEntryAuthFailed=type("A", (Exception,), {}),
    HomeAssistantError=type("B", (Exception,), {}),
)
class _FakeLocalOAuth2Implementation:
    """Accepts the real constructor signature so subclasses can call super()."""

    token_auth_method = "client_secret_post"

    def __init__(self, hass, domain, client_id, client_secret, authorize_url, token_url):
        self.hass = hass
        self._domain = domain
        self.client_id = client_id
        self.client_secret = client_secret
        self.authorize_url = authorize_url
        self.token_url = token_url

    @property
    def redirect_uri(self):
        return "https://ha.example.com/auth/external/callback"


class _FakeOAuth2FlowHandler:
    """Stand-in for AbstractOAuth2FlowHandler.

    The real class drives the browser callback; these tests exercise the manual
    path and the shared entry creation, so only its flow plumbing is needed.
    """

    DOMAIN = None

    def __init__(self, *args, **kwargs):
        self.context = {}
        self.hass = types.SimpleNamespace(config_entries=FakeEntries())

    def __init_subclass__(cls, **kwargs):
        # Real HA's ConfigFlow accepts domain=... as a class keyword.
        super().__init_subclass__()

    async def async_step_user(self, user_input=None):
        return {"type": "form", "step_id": "pick_implementation"}

    async def async_set_unique_id(self, uid):
        self._unique = uid

    def _abort_if_unique_id_configured(self):
        pass

    def async_show_form(self, step_id, data_schema=None, errors=None,
                        description_placeholders=None, **kw):
        return {"type": "form", "step_id": step_id, "errors": errors or {},
                "placeholders": description_placeholders or {}, "schema": data_schema}

    def async_show_menu(self, step_id, menu_options):
        return {"type": "menu", "step_id": step_id, "options": menu_options}

    def async_create_entry(self, title, data):
        return {"type": "create_entry", "title": title, "data": data}

    def async_abort(self, reason):
        return {"type": "abort", "reason": reason}


_stub("homeassistant.helpers")
REGISTERED: list[tuple] = []


def _record_register(cls, hass, impl):
    REGISTERED.append((cls, hass, impl))


_FakeOAuth2FlowHandler.async_register_implementation = classmethod(_record_register)

_stub(
    "homeassistant.helpers.config_entry_oauth2_flow",
    AbstractOAuth2FlowHandler=_FakeOAuth2FlowHandler,
    LocalOAuth2Implementation=_FakeLocalOAuth2Implementation,
    OAuth2TokenRequestError=type("OAuth2TokenRequestError", (Exception,), {}),
    OAuth2TokenRequestReauthError=type("Reauth", (Exception,), {}),
    async_get_redirect_uri=lambda hass: "https://ha.example.com/auth/external/callback",
    AbstractAuthorizationCodeImplementation=type("A", (), {}),
)
_stub("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: None)

_aio = _stub("aiohttp")
_aio.ClientError = type("ClientError", (Exception,), {})
_aio.ClientTimeout = lambda **kw: None
_aio.ClientSession = object


class _Vol:
    """Just enough of voluptuous to build a schema object."""

    def __init__(self, *a, **kw):
        self.spec = a[0] if a else None
        self.default = kw.get("default")

    def __call__(self, value):
        return value

    class Required:
        def __init__(self, key, default=None):
            self.key = key
            self.default = default

        def __call__(self, v):
            return v

    class Optional:
        def __init__(self, key, default=None):
            self.key = key
            self.default = default

        def __call__(self, v):
            return v

    class In:
        def __init__(self, values):
            self.values = values

        def __call__(self, v):
            return v

    @staticmethod
    def Coerce(t):
        return lambda v: t(v)

    @staticmethod
    def All(*a):
        def chain(v):
            for f in a:
                v = f(v)
            return v

        return chain

    @staticmethod
    def Range(**kw):
        return lambda v: v


_stub("voluptuous", Schema=_Vol, In=_Vol.In, Required=_Vol.Required, Optional=_Vol.Optional,
      Coerce=_Vol.Coerce, All=_Vol.All, Range=_Vol.Range)

# --- package ---------------------------------------------------------------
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
api = _load("api")
sys.modules["coop_supercard.const"] = const
sys.modules["coop_supercard.api"] = api
cfg = _load("config_flow")


# --- controllable client ----------------------------------------------------
class Scripted:
    """Replaces SupercardClient with a scriptable outcome."""

    outcome = "ok"
    calls: ClassVar[list[str]] = []

    def __init__(self, session, *, refresh_token="", id_token=None, language="de", **kw):
        self.refresh_token = refresh_token or "rt-new"
        self.id_token = id_token
        self.device_id = "dev-1"
        Scripted.calls.append("init")

    async def async_exchange_code(self, code):
        Scripted.calls.append(f"exchange:{code}")
        if Scripted.outcome == "bad_code":
            raise api.SupercardAuthError("invalid_grant")
        self.id_token = "id-from-code"
        self.refresh_token = "rt-from-code"

    async def async_refresh(self):
        Scripted.calls.append("refresh")
        if Scripted.outcome == "bad_token":
            raise api.SupercardAuthError("invalid_grant")

    async def async_get_account(self):
        Scripted.calls.append("account")
        if Scripted.outcome == "no_access":
            raise api.SupercardAuthError("401")
        return {"supercardNumber": "7612345678"}


def run(coro):
    return asyncio.run(coro)


def fresh_flow():
    flow = cfg.SupercardConfigFlow()
    flow.hass = types.SimpleNamespace(
        config_entries=FakeEntries(),
        config_entries_flow=None,
        data={},
    )
    return flow


def test_menu_offers_browser_and_manual():
    flow = fresh_flow()
    result = run(flow.async_step_user(None))
    assert result["type"] == "menu", result
    assert result["options"] == ["browser", "manual"]


def test_manual_step_shows_authorize_link():
    flow = fresh_flow()
    result = run(flow.async_step_manual(None))
    assert result["type"] == "form"
    url = result["placeholders"]["authorize_url"]
    assert url.startswith("https://login.supercard.ch/cas/oidc/authorize")
    assert "client_id=api.supercard.ch" in url
    assert "response_type=code" in url


def test_redirect_url_creates_entry():
    cfg.SupercardClient = Scripted
    Scripted.outcome = "ok"
    Scripted.calls = []
    flow = fresh_flow()
    result = run(
        flow.async_step_manual(
            {"method": "redirect_url", "value": "https://api.supercard.ch/auth-redirects/x?language=de&code=ST-123-abc", "language": "de"}
        )
    )
    assert result["type"] == "create_entry", result
    assert result["data"][const.CONF_REFRESH_TOKEN] == "rt-from-code"
    assert result["data"][const.CONF_ID_TOKEN] == "id-from-code"
    assert "7612345678" in result["title"]
    # proves the session was validated before the entry was made
    assert Scripted.calls == ["init", "exchange:ST-123-abc", "init", "account"]


def test_bare_code_accepted():
    cfg.SupercardClient = Scripted
    Scripted.outcome = "ok"
    Scripted.calls = []
    flow = fresh_flow()
    result = run(flow.async_step_manual({"method": "redirect_url", "value": "ST-999", "language": "de"}))
    assert result["type"] == "create_entry"
    assert "exchange:ST-999" in Scripted.calls


def test_url_without_code_rejected_without_network():
    cfg.SupercardClient = Scripted
    Scripted.outcome = "ok"
    Scripted.calls = []
    flow = fresh_flow()
    result = run(
        flow.async_step_manual({"method": "redirect_url", "value": "https://api.supercard.ch/nothing", "language": "de"})
    )
    assert result["type"] == "form"
    assert result["errors"]["base"] == "invalid_url"
    assert Scripted.calls == [], "must not call the API for a URL with no code"


def test_rejected_code_shows_invalid_auth():
    cfg.SupercardClient = Scripted
    Scripted.outcome = "bad_code"
    flow = fresh_flow()
    result = run(
        flow.async_step_manual({"method": "redirect_url", "value": "https://x/y?code=dead", "language": "de"})
    )
    assert result["type"] == "form"
    assert result["errors"]["base"] == "invalid_auth"


def test_token_that_cannot_read_data_is_rejected():
    """A well-formed token that 401s must not create an entry."""
    cfg.SupercardClient = Scripted
    Scripted.outcome = "no_access"
    flow = fresh_flow()
    result = run(flow.async_step_manual({"method": "refresh_token", "value": "rt-x", "language": "de"}))
    # Entry creation is the only place the session is proven; a token that
    # exchanges but cannot read data must abort, never create an entry.
    assert result["type"] == "abort", result
    assert result["reason"] == "invalid_auth", result


def test_refresh_token_method():
    cfg.SupercardClient = Scripted
    Scripted.outcome = "ok"
    Scripted.calls = []
    flow = fresh_flow()
    result = run(flow.async_step_manual({"method": "refresh_token", "value": "rt-pasted", "language": "fr"}))
    assert result["type"] == "create_entry"
    assert result["data"][const.CONF_LANGUAGE] == "fr"
    assert Scripted.calls == ["init", "refresh", "init", "account"]


def test_language_changes_authorize_link():
    flow = fresh_flow()
    result = run(flow.async_step_manual({"method": "redirect_url", "value": "", "language": "it"}))
    assert result["type"] == "form"
    assert "locale=it" in result["placeholders"]["authorize_url"]


def test_options_flow_has_minimum():
    flow = cfg.SupercardOptionsFlow()
    flow.config_entry = types.SimpleNamespace(options={})
    result = run(flow.async_step_init(None))
    assert result["type"] == "form"
    assert result["step_id"] == "init"


def test_browser_step_registers_implementation_before_asking_ha():
    """Guards the missing_configuration bug.

    ``async_setup`` only runs when a config entry is set up, so on a first UI
    setup it has not run yet. If the flow does not register the implementation
    itself, HA's base handler finds none and aborts with missing_configuration.
    """
    REGISTERED.clear()
    flow = fresh_flow()
    result = run(flow.async_step_browser(None))
    assert REGISTERED, "flow must register the OAuth2 implementation on entry"
    cls, hass, impl = REGISTERED[-1]
    assert cls is cfg.SupercardConfigFlow
    assert hass is flow.hass
    # The registered object must be our real implementation, not a stub.
    assert type(impl).__name__ == "SupercardOAuth2Implementation"
    assert impl.token_auth_method == "client_secret_basic"
    # After registering, the stub base handler is reached (it returns its own form).
    assert result["type"] == "form"


def test_async_setup_does_not_import_config_flow_at_module_scope():
    """A module-level import of config_flow from __init__ would be circular."""
    source = (ROOT / "custom_components" / "coop_supercard" / "__init__.py").read_text()
    lines = [ln for ln in source.splitlines() if ln.startswith("from .config_flow")]
    assert not lines, "config_flow must be imported lazily inside async_setup"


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
