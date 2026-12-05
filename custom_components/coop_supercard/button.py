"""Buttons for Coop Supercard: activate coupons, refresh now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import SupercardAuthError, SupercardConnectionError, SupercardError
from .coordinator import SupercardConfigEntry
from .entity import SupercardEntity

BUTTONS: tuple[ButtonEntityDescription, ...] = (
    ButtonEntityDescription(
        key="activate_coupons",
        translation_key="activate_coupons",
        icon="mdi:tag-check-outline",
    ),
    ButtonEntityDescription(
        key="refresh",
        translation_key="refresh",
        icon="mdi:refresh",
        entity_category="diagnostic",
    ),
)


# Activating coupons is a mutating call and Coop caps how many may be
# active; run these one at a time.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SupercardConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(SupercardButton(coordinator, d) for d in BUTTONS)


class SupercardButton(SupercardEntity, ButtonEntity):
    entity_description: ButtonEntityDescription

    def __init__(self, coordinator, description: ButtonEntityDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        if self.entity_description.key == "refresh":
            await self.coordinator.async_request_refresh()
            return

        data = self.coordinator.data
        if data is None:
            raise HomeAssistantError("No Supercard data yet; refresh first")

        client = self.coordinator.client
        try:
            activated = await client.async_activate_all_open(
                data.coupons, data.active_count_max
            )
        except SupercardAuthError as err:
            # Force a reauth prompt rather than silently doing nothing.
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(f"Supercard session rejected: {err}") from err
        except (SupercardConnectionError, SupercardError) as err:
            raise HomeAssistantError(f"Activation failed: {err}") from err

        self._attr_extra_state_attributes = {
            "last_activated": activated,
            "last_activated_count": len(activated),
        }
        await self.coordinator.async_request_refresh()
