"""Base entity for the Coop Supercard integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import SupercardCoordinator


class SupercardEntity(CoordinatorEntity[SupercardCoordinator]):
    """Common wiring: coordinator, device info, has_entity_name."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SupercardCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name="Coop Supercard",
        )

    @property
    def available(self) -> bool:
        """Unavailable while the coordinator has no data.

        CoordinatorEntity already gates on ``last_update_success``; this makes
        the intent explicit and keeps a stale snapshot from being reported as
        current after an outage.
        """
        return super().available and self.coordinator.data is not None
