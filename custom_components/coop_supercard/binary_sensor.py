"""Binary sensors for Coop Supercard."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import EXPIRY_WARNING_DAYS
from .coordinator import SupercardConfigEntry
from .entity import SupercardEntity

BINARY_SENSORS: tuple[BinarySensorEntityDescription, ...] = (
    BinarySensorEntityDescription(
        key="coupon_expiring",
        translation_key="coupon_expiring",
        icon="mdi:clock-alert-outline",
        device_class=BinarySensorDeviceClass.PROBLEM,
    ),
    BinarySensorEntityDescription(
        key="coupon_slots_free",
        translation_key="coupon_slots_free",
        icon="mdi:tag-plus",
    ),
    BinarySensorEntityDescription(
        key="pass_reward_ready",
        translation_key="pass_reward_ready",
        icon="mdi:gift-open-outline",
    ),
    BinarySensorEntityDescription(
        key="session_valid",
        translation_key="session_valid",
        icon="mdi:shield-check",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category="diagnostic",
    ),
)


# One coordinator feeds every platform, and nothing here writes to the API,
# so there is no shared connection to serialise.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SupercardConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        SupercardBinarySensor(coordinator, description) for description in BINARY_SENSORS
    )


class SupercardBinarySensor(SupercardEntity, BinarySensorEntity):
    entity_description: BinarySensorEntityDescription

    def __init__(self, coordinator, description: BinarySensorEntityDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        key = self.entity_description.key

        if key == "session_valid":
            return data is not None
        if data is None:
            return None

        if key == "coupon_expiring":
            coupon = data.next_expiry
            if coupon is None or coupon.end is None:
                return False
            days = coupon.expires_in_days
            return days is not None and 0 <= days <= EXPIRY_WARNING_DAYS

        if key == "coupon_slots_free":
            return len(data.active_coupons) < data.active_count_max

        if key == "pass_reward_ready":
            # A pass crosses the finish line; the redeemed state is server-side,
            # so this stays on until the next poll reports a closed pass.
            return any(
                p.target and p.collected >= p.target and p.status != "CLOSED"
                for p in data.passes
            )

        return None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        if data is None:
            return {}
        if self.entity_description.key == "coupon_expiring" and (c := data.next_expiry):
            return {
                "coupon": c.description,
                "expires": c.end.isoformat() if c.end else None,
                "days_left": round(c.expires_in_days or 0, 1),
            }
        if self.entity_description.key == "coupon_slots_free":
            return {
                "active": len(data.active_coupons),
                "cap": data.active_count_max,
            }
        return {}
