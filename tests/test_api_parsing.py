"""Parser tests: the shapes that actually reach the entities.

Run with: python3 tests/test_api_parsing.py

Fixtures in ../coop-supercard/fixtures are real captured responses from the public
Supercard endpoints (unauthenticated, so every coupon in them is OPEN). A parser
test that only checks a field exists cannot catch a nesting error, so the
assertions here check converted values and the derived properties the entities use.
"""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "coop_supercard"
FIXTURES = ROOT / "fixtures"
sys.path.insert(0, str(ROOT / "custom_components"))


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


_stub("homeassistant")
sys.modules["homeassistant"].__path__ = []
_stub(
    "homeassistant.config_entries",
    ConfigEntry=object,
    ConfigFlow=type("ConfigFlow", (), {}),
    ConfigFlowResult=dict,
    OptionsFlow=type("OptionsFlow", (), {}),
)
_stub(
    "homeassistant.const",
    CONF_EMAIL="email",
    CONF_PASSWORD="password",
    PERCENTAGE="%",
    Platform=type("Platform", (), {"BINARY_SENSOR": "binary_sensor", "BUTTON": "button", "SENSOR": "sensor"}),
)
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub("homeassistant.exceptions", ConfigEntryAuthFailed=type("A", (Exception,), {}), HomeAssistantError=type("B", (Exception,), {}))
coord = _stub(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=type("DUC", (), {"__class_getitem__": classmethod(lambda cls, i: cls)}),
    CoordinatorEntity=type("CE", (), {"__class_getitem__": classmethod(lambda cls, i: cls)}),
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
_stub("homeassistant.helpers", update_coordinator=coord)


class _ClientTimeout:
    def __init__(self, **kw):
        self.kw = kw


aio = _stub("aiohttp")
aio.ClientError = type("ClientError", (Exception,), {})
aio.ClientTimeout = _ClientTimeout
aio.ClientSession = object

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


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def text(self):
        return json.dumps(self._payload)

    async def json(self, content_type=None):
        return self._payload

    async def read(self):
        return json.dumps(self._payload).encode()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    """Routes calls by path substring to captured fixtures."""

    TOKENS: ClassVar[dict[str, str]] = {"id_token": "it", "refresh_token": "rt"}

    def __init__(self, routes):
        self.routes = dict(routes)
        self.routes.setdefault("/cas/oidc/token", self.TOKENS)
        self.calls: list[tuple[str, str]] = []

    def get(self, url, **kw):
        return self._route("GET", url)

    def post(self, url, **kw):
        return self._route("POST", url)

    def put(self, url, **kw):
        return self._route("PUT", url)

    def request(self, method, url, **kw):
        return self._route(method, url)

    def _route(self, method, url):
        self.calls.append((method, url))
        for suffix, payload in self.routes.items():
            if suffix in url:
                return FakeResponse(payload)
        raise AssertionError(f"unexpected call: {method} {url}")


def make_client(routes, **kw):
    return api.SupercardClient(FakeSession(routes), refresh_token="rt", id_token="it", **kw)


def test_coupon_parsing():
    payload = json.loads((FIXTURES / "dc_public.json").read_text())
    client = make_client({"/dc": payload})
    coupons, cap = asyncio.run(client.async_get_coupons())

    assert cap == 20, f"activeCountMax parsed as {cap}"
    assert len(coupons) == len(payload["dc"]) == 40

    first = coupons[0]
    raw = payload["dc"][0]
    assert first.code == raw["code"]
    assert first.discount == raw["textDiscountAmount"]
    assert first.discount_unit == raw["textDiscountUnit"]
    assert first.product_types == [str(p) for p in raw["productTypes"]]

    # Dates are ISO with Z; a naive fromisoformat leaves them naive and the
    # "days until expiry" math then explodes on subtraction.
    assert first.end is not None and first.end.tzinfo is not None
    assert first.end == datetime(2026, 12, 24, 22, 59, 59, tzinfo=UTC)

    days = first.expires_in_days
    assert days is not None and 0 < days < 40, f"expires_in_days={days}"

    assert all(c.is_open for c in coupons), "every public coupon should be OPEN"
    assert not any(c.is_active for c in coupons)
    assert first.channel in {"STORE_ONLY", "ONLINE_ONLY", "DEFAULT"}


def test_coupon_status_filtering_and_cap():
    """ACTIVE coupons consume slots; only the remainder is offered."""
    payload = {
        "activeCountMax": 3,
        "dc": [
            {"code": "1", "status": "ACTIVE", "textDescription": "a"},
            {"code": "2", "status": "ACTIVE", "textDescription": "b"},
            {"code": "3", "status": "OPEN", "textDescription": "c"},
            {"code": "4", "status": "OPEN", "textDescription": "d"},
        ],
    }
    client = make_client({"dc": payload})
    coupons, cap = asyncio.run(client.async_get_coupons())
    assert cap == 3
    active = [c.code for c in coupons if c.is_active]
    assert active == ["1", "2"]

    session = FakeSession({"dc/action/activate": {}})
    client = api.SupercardClient(session, refresh_token="rt", id_token="it")
    # get coupons first so the fake session has the right route
    session.routes = {"dc/action/activate": {}}
    wanted = asyncio.run(client.async_activate_all_open(coupons, cap))
    assert wanted == ["3"], f"one free slot, expected only coupon 3, got {wanted}"
    assert session.calls and session.calls[-1][0] == "PUT"


def test_no_free_slots_does_not_call_api():
    payload = {
        "activeCountMax": 1,
        "dc": [{"code": "1", "status": "ACTIVE", "textDescription": "a"}],
    }
    client = make_client({"dc": payload})
    coupons, cap = asyncio.run(client.async_get_coupons())

    session = FakeSession({})
    client = api.SupercardClient(session, refresh_token="rt", id_token="it")
    wanted = asyncio.run(client.async_activate_all_open(coupons, cap))
    assert wanted == []
    assert session.calls == [], "must not hit the API when there is no free slot"


def test_pass_parsing():
    payload = json.loads((FIXTURES / "dsp_public.json").read_text())
    client = make_client({"/dsp": payload})
    passes = asyncio.run(client.async_get_passes())

    assert len(passes) == 13
    first = passes[0]
    raw = payload["dsp"][0]
    assert first.code == raw["code"]
    # progress.max was a float in the capture (20.0) -- int() would have worked
    # here but float() is what the entity math needs.
    assert first.target == float(raw["progress"]["max"]) == 20.0
    assert first.progress_text == raw["progress"]["text"]
    assert first.remaining == 20.0
    assert first.percent == 0.0
    assert first.title == raw["title"].strip(), "titles carry leading whitespace in the API"


def test_closest_pass_picks_highest_progress():
    data = api.SupercardData(
        account=api.LoyaltyAccount(supercard_number="123", points=0),
        passes=[
            api.CollectionPass("a", "A", "", "OPEN", 2, 20, "ST", "2 von 20", None, False),
            api.CollectionPass("b", "B", "", "OPEN", 18, 20, "ST", "18 von 20", None, True),
            api.CollectionPass("c", "C", "", "OPEN", 20, 20, "ST", "20 von 20", None, False),
        ],
    )
    closest = data.closest_pass
    assert closest is not None and closest.code == "b", "a completed pass must not be the 'closest'"


def test_password_grant_is_never_attempted():
    """Regression guard: the integration must not try a password flow.

    login.supercard.ch is DataDome-gated for every non-browser client, so a
    username/password step can only ever fail. Only the token endpoint is open.
    """
    source = (PKG / "config_flow.py").read_text()
    assert "CONF_PASSWORD" not in source, "config_flow must not read a password field"
    assert "grant_type=password" not in source
    assert "add_password" not in source
    api_source = (PKG / "api.py").read_text()
    assert '"password"' not in api_source, "api.py must never send a password grant"
    # The only grant types in the client are the two the app itself uses.
    assert api_source.count('"grant_type"') == 2


def test_rotating_refresh_token_is_persisted_via_callback():
    seen: list[tuple[str, str]] = []

    class Rotating:
        def __init__(self, payload):
            self.payload = payload
            self.status = 200

        async def text(self):
            return json.dumps(self.payload)

        async def json(self, content_type=None):
            return self.payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Session:
        def post(self, url, data=None, headers=None, **kw):
            return Rotating({"id_token": "new-id", "refresh_token": "rotated-2"})

    client = api.SupercardClient(
        Session(), refresh_token="rotated-1", on_token_refresh=lambda i, r: seen.append((i, r))
    )
    asyncio.run(client.async_refresh())
    assert seen == [("new-id", "rotated-2")], "rotated token must be handed to storage"
    assert client.refresh_token == "rotated-2"


def test_invalid_grant_raises_auth_error():
    class Resp:
        status = 400

        async def text(self):
            return '{"error":"invalid_grant"}'

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Session:
        def post(self, *a, **kw):
            return Resp()

    client = api.SupercardClient(Session(), refresh_token="dead")
    try:
        asyncio.run(client.async_refresh())
    except api.SupercardAuthError as err:
        assert "invalid_grant" in str(err)
    else:
        raise AssertionError("a dead refresh token must raise SupercardAuthError")


def test_headers_carry_mandatory_client_id():
    """X-Client-ID is required or webapi answers 400 InvalidInputParameterError."""
    client = api.SupercardClient(FakeSession({}), refresh_token="rt")
    headers = client._headers("tok")
    assert headers["X-Client-ID"] == "APP_SUPERCARD"
    assert headers["Authorization"] == "Bearer tok"
    assert "X-Device-ID" in headers and "X-Correlation-ID" in headers


def main() -> int:
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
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
