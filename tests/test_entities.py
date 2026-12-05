"""Entity tests: the values Home Assistant would actually show.

Run with: python3 tests/test_entities.py

Stubs just enough of Home Assistant to construct the real entity classes and read
``native_value`` / ``is_on`` / ``extra_state_attributes``. This catches the class
of bug parser tests miss: a sensor wired to the wrong property, a binary sensor
whose polarity is inverted, a state class that would make HA record a reset.
"""

from __future__ import annotations

import sys
import types
from datetime import UTC, datetime, timedelta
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


# --- homeassistant -----------------------------------------------------------
_ha = _stub("homeassistant")
_ha.__path__ = []


class _Base:
    """Stands in for the HA entity mixins."""

    _attr_has_entity_name = False

    def __init__(self, *a, **kw):
        pass

    @property
    def hass(self):
        return None

    @property
    def unique_id(self):
        return getattr(self, "_attr_unique_id", None)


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
    EntityCategory=type("EntityCategory", (), {"DIAGNOSTIC": "diagnostic"}),
    Platform=type("Platform", (), {"SENSOR": "sensor", "BINARY_SENSOR": "binary_sensor", "BUTTON": "button"}),
)
_stub("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_stub(
    "homeassistant.exceptions",
    ConfigEntryAuthFailed=type("A", (Exception,), {}),
    HomeAssistantError=type("B", (Exception,), {}),
)


class _DeviceInfo(dict):
    def __init__(self, **kw):
        super().__init__(**kw)


_stub("homeassistant.helpers.device_registry", DeviceInfo=_DeviceInfo)


class _CoordinatorEntity:
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return True


_stub(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=type("DUC", (), {"__class_getitem__": classmethod(lambda c, i: c)}),
    CoordinatorEntity=_CoordinatorEntity,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
_stub("homeassistant.helpers", update_coordinator=sys.modules["homeassistant.helpers.update_coordinator"])


class _SensorEntity(_Base):
    pass


import dataclasses as _dc


@_dc.dataclass(frozen=True, kw_only=True)
class _SensorEntityDescription:
    """Mirrors the real description dataclass.

    HA's SensorEntityDescription is a frozen kw_only dataclass; subclasses add
    their own fields to it. This stub must be a dataclass too, or dataclass()
    on the subclass only sees the new fields and rejects `key=` at import time.
    """

    key: str
    translation_key: str | None = None
    icon: str | None = None
    state_class: object | None = None
    native_unit_of_measurement: str | None = None
    device_class: object | None = None
    entity_category: object | None = None
    force_update: bool = False
    name: str | None = None
    entity_registry_enabled_default: bool = True


_stub(
    "homeassistant.components.sensor",
    SensorEntity=_SensorEntity,
    SensorEntityDescription=_SensorEntityDescription,
    SensorDeviceClass=type("SensorDeviceClass", (), {"DATE": "date"}),
    SensorStateClass=type("SensorStateClass", (), {"MEASUREMENT": "measurement", "TOTAL": "total"}),
)
_stub("homeassistant.components", sensor=sys.modules["homeassistant.components.sensor"])


class _BinarySensorEntity(_Base):
    pass


class _BinarySensorEntityDescription(_SensorEntityDescription):
    pass


_stub(
    "homeassistant.components.binary_sensor",
    BinarySensorEntity=_BinarySensorEntity,
    BinarySensorEntityDescription=_BinarySensorEntityDescription,
    BinarySensorDeviceClass=type("BinarySensorDeviceClass", (), {"PROBLEM": "problem", "CONNECTIVITY": "connectivity"}),
)
sys.modules["homeassistant.components"].binary_sensor = sys.modules["homeassistant.components.binary_sensor"]


class _ButtonEntity(_Base):
    pass


_stub(
    "homeassistant.components.button",
    ButtonEntity=_ButtonEntity,
    ButtonEntityDescription=_SensorEntityDescription,
)
sys.modules["homeassistant.components"].button = sys.modules["homeassistant.components.button"]

_stub("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)

# --- aiohttp ----------------------------------------------------------------
aio = _stub("aiohttp")
aio.ClientError = type("ClientError", (Exception,), {})
aio.ClientTimeout = lambda **kw: None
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
api.SupercardData = api.SupercardData
coordinator = None  # entity.py imports coordinator types only
sys.modules["coop_supercard.const"] = const
sys.modules["coop_supercard.api"] = api
# entity.py imports from .coordinator; provide a light stub
coord_mod = types.ModuleType("coop_supercard.coordinator")
coord_mod.SupercardConfigEntry = object
coord_mod.SupercardCoordinator = type("SupercardCoordinator", (), {})
sys.modules["coop_supercard.coordinator"] = coord_mod
entity_mod = _load("entity")
sys.modules["coop_supercard.entity"] = entity_mod
sensor_mod = _load("sensor")
binary_mod = _load("binary_sensor")
button_mod = _load("button")


# --- fixtures ---------------------------------------------------------------
def _dt(days: float) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)


def make_data(*, active=0, open_=0, cap=20, points=1234, expiring_in=10.0):
    coupons = []
    for i in range(active):
        coupons.append(
            api.Coupon(
                code=f"A{i}",
                status="ACTIVE",
                description=f"active {i}",
                discount="+100",
                discount_unit="Superpunkte",
                channel="STORE_ONLY",
                format_id="retail",
                product_types=["30"],
                start=_dt(-5),
                end=_dt(expiring_in if i == 0 else 30 + i),
                redeem_count=0,
                redeem_count_max=1,
                tracking_name="",
            )
        )
    for i in range(open_):
        coupons.append(
            api.Coupon(
                code=f"O{i}",
                status="OPEN",
                description=f"open {i}",
                discount="10%",
                discount_unit="Rabatt",
                channel="ONLINE_ONLY",
                format_id="retail",
                product_types=["30"],
                start=_dt(-1),
                end=_dt(12),
                redeem_count=0,
                redeem_count_max=1,
                tracking_name="",
            )
        )
    return api.SupercardData(
        account=api.LoyaltyAccount(supercard_number="7612345678", points=points),
        coupons=coupons,
        active_count_max=cap,
        passes=[
            api.CollectionPass("p1", "Trophy", "", "OPEN", 5, 20, "ST", "5 von 20", _dt(30), False),
            api.CollectionPass("p2", "Lunchpass", "", "OPEN", 20, 20, "ST", "20 von 20", _dt(30), True),
        ],
    )


class FakeCoordinator:
    def __init__(self, data):
        self.data = data
        self.config_entry = type("E", (), {"entry_id": "entry1", "options": {}, "data": {}})()


def sensor(key, data):
    desc = next(d for d in sensor_mod.SENSORS if d.key == key)
    return sensor_mod.SupercardSensor(FakeCoordinator(data), desc)


def binary(key, data):
    desc = next(d for d in binary_mod.BINARY_SENSORS if d.key == key)
    return binary_mod.SupercardBinarySensor(FakeCoordinator(data), desc)


# --- tests ------------------------------------------------------------------
def test_points_sensor():
    s = sensor("points", make_data(points=1234))
    assert s.native_value == 1234
    assert s.entity_description.state_class == "total"


def test_card_number_sensor():
    s = sensor("card_number", make_data())
    assert s.native_value == "7612345678"


def test_active_coupon_count_and_attributes():
    s = sensor("active_coupons", make_data(active=3, open_=4))
    assert s.native_value == 3
    attrs = s.extra_state_attributes
    assert attrs["cap"] == 20
    assert attrs["free_slots"] == 17
    assert len(attrs["coupons"]) == 3
    assert attrs["coupons"][0]["discount"] == "+100 Superpunkte"


def test_open_coupon_sensor():
    s = sensor("open_coupons", make_data(active=3, open_=4))
    assert s.native_value == 4
    assert s.extra_state_attributes["count"] == 4


def test_coupon_expiry_picks_soonest_active():
    s = sensor("coupon_expiry", make_data(active=3, expiring_in=2.0))
    value = s.native_value
    assert value is not None
    days = (value - datetime.now(UTC).date()).days
    assert days in (1, 2), f"expected the 2-day coupon, got {value}"
    assert s.extra_state_attributes["days_left"] <= 2.5
    assert s.extra_state_attributes["coupon"] == "active 0"


def test_coupon_expiry_none_when_nothing_active():
    s = sensor("coupon_expiry", make_data(active=0, open_=5))
    assert s.native_value is None


def test_nearest_reward_percentage():
    s = sensor("nearest_reward", make_data())
    # p1 is 5/20 = 25%, p2 is 20/20 = 100% but completed, so p1 wins
    assert s.native_value == 25.0
    assert s.extra_state_attributes["pass"] == "Trophy"
    assert s.extra_state_attributes["remaining"] == 15


def test_coupon_expiring_problem_sensor():
    assert binary("coupon_expiring", make_data(active=2, expiring_in=1.0)).is_on is True
    assert binary("coupon_expiring", make_data(active=2, expiring_in=30.0)).is_on is False
    # No active coupons at all is not a problem.
    assert binary("coupon_expiring", make_data(active=0, open_=3)).is_on is False


def test_slots_free_sensor_polarity():
    assert binary("coupon_slots_free", make_data(active=19, cap=20)).is_on is True
    assert binary("coupon_slots_free", make_data(active=20, cap=20)).is_on is False


def test_pass_complete_sensor():
    data = make_data()
    assert binary("pass_reward_ready", data).is_on is True
    no_complete = make_data()
    no_complete.passes = [api.CollectionPass("x", "X", "", "OPEN", 1, 20, "ST", "", None, False)]
    assert binary("pass_reward_ready", no_complete).is_on is False


def test_session_valid_sensor():
    assert binary("session_valid", make_data()).is_on is True
    assert binary("session_valid", None).is_on is False


def test_sensors_handle_missing_data():
    for desc in sensor_mod.SENSORS:
        s = sensor_mod.SupercardSensor(FakeCoordinator(None), desc)
        assert s.native_value is None, f"{desc.key} must not invent a value"
        assert s.extra_state_attributes == {}


def test_unique_ids_are_stable_and_distinct():
    data = make_data()
    ids = [sensor(d.key, data).unique_id for d in sensor_mod.SENSORS]
    assert len(set(ids)) == len(ids)
    assert all(i.startswith("entry1_") for i in ids)


def test_button_entities_exist():
    keys = {d.key for d in button_mod.BUTTONS}
    assert keys == {"activate_coupons", "refresh"}


def main() -> int:
    tests = [
        (n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)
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
