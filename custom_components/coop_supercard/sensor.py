"""Sensors for Coop Supercard."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import SupercardData
from .const import DOMAIN, EXPIRY_WARNING_DAYS
from .coordinator import SupercardConfigEntry
from .entity import SupercardEntity


@dataclass(frozen=True, kw_only=True)
class SupercardSensorDescription(SensorEntityDescription):
    """Sensor with a value function over the coordinator snapshot."""

    value_fn: Callable[[SupercardData], float | int | str | datetime | None]
    attributes_fn: Callable[[SupercardData], dict] | None = None


def _active_attributes(data: SupercardData) -> dict:
    coupons = data.active_coupons
    return {
        "cap": data.active_count_max,
        "free_slots": max(data.active_count_max - len(coupons), 0),
        "coupons": [
            {
                "code": c.code,
                "description": c.description,
                "discount": f"{c.discount} {c.discount_unit}".strip(),
                "expires": c.end.isoformat() if c.end else None,
                "channel": c.channel,
            }
            for c in coupons
        ],
    }


def _open_attributes(data: SupercardData) -> dict:
    return {
        "count": len(data.open_coupons),
        "coupons": [
            {
                "code": c.code,
                "description": c.description,
                "discount": f"{c.discount} {c.discount_unit}".strip(),
                "channel": c.channel,
            }
            for c in data.open_coupons
        ],
    }


def _pass_attributes(data: SupercardData) -> dict:
    return {
        "passes": [
            {
                "code": p.code,
                "title": p.title,
                "progress": p.progress_text,
                "collected": p.collected,
                "target": p.target,
                "unit": p.unit,
                "status": p.status,
                "ends": p.end.isoformat() if p.end else None,
                "close_to_reward": p.is_close_to_reward,
            }
            for p in data.passes
        ]
    }


SENSORS: tuple[SupercardSensorDescription, ...] = (
    SupercardSensorDescription(
        key="points",
        translation_key="points",
        icon="mdi:star-circle",
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="Superpoints",
        value_fn=lambda d: d.account.points,
    ),
    SupercardSensorDescription(
        key="card_number",
        translation_key="card_number",
        icon="mdi:card-account-details",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.account.supercard_number,
    ),
    SupercardSensorDescription(
        key="active_coupons",
        translation_key="active_coupons",
        icon="mdi:tag-check",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.active_coupons),
        attributes_fn=_active_attributes,
    ),
    SupercardSensorDescription(
        key="open_coupons",
        translation_key="open_coupons",
        icon="mdi:tag-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.open_coupons),
        attributes_fn=_open_attributes,
    ),
    SupercardSensorDescription(
        key="coupon_expiry",
        translation_key="coupon_expiry",
        icon="mdi:calendar-clock",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda d: (c.end.date() if (c := d.next_expiry) and c.end else None),
        attributes_fn=lambda d: (
            {
                "coupon": d.next_expiry.description,
                "discount": f"{d.next_expiry.discount} {d.next_expiry.discount_unit}".strip(),
                "days_left": round(d.next_expiry.expires_in_days or 0, 1),
            }
            if d.next_expiry
            else {}
        ),
    ),
    SupercardSensorDescription(
        key="passes",
        translation_key="passes",
        icon="mdi:sticker-circle-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.passes),
        attributes_fn=_pass_attributes,
    ),
    SupercardSensorDescription(
        key="nearest_reward",
        translation_key="nearest_reward",
        icon="mdi:trophy-outline",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: (
            round(p.percent, 1) if (p := d.closest_pass) and p.percent is not None else None
        ),
        attributes_fn=lambda d: (
            {
                "pass": d.closest_pass.title,
                "progress": d.closest_pass.progress_text,
                "remaining": d.closest_pass.remaining,
                "unit": d.closest_pass.unit,
            }
            if d.closest_pass
            else {}
        ),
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
        SupercardSensor(coordinator, description) for description in SENSORS
    )


class SupercardSensor(SupercardEntity, SensorEntity):
    entity_description: SupercardSensorDescription

    def __init__(self, coordinator, description: SupercardSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict:
        if self.coordinator.data is None or self.entity_description.attributes_fn is None:
            return {}
        return self.entity_description.attributes_fn(self.coordinator.data)


_ = DOMAIN, EXPIRY_WARNING_DAYS
