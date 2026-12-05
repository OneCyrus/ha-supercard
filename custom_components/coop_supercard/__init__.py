"""Coop Supercard integration for Home Assistant."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import SupercardClient
from .const import (
    CONF_DEVICE_ID,
    CONF_ID_TOKEN,
    CONF_LANGUAGE,
    CONF_REFRESH_TOKEN,
    DEFAULT_LANGUAGE,
)
from .coordinator import SupercardConfigEntry, SupercardCoordinator
from .oauth import SupercardOAuth2Implementation

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the OAuth2 implementation once, before any config flow runs.

    The config flow's browser path asks HA for a registered implementation for
    this domain; without this it aborts with ``missing_configuration``. Package
    setup runs before config flows, so this is the right place.
    """
    from .config_flow import SupercardConfigFlow

    SupercardConfigFlow.async_register_implementation(
        hass, SupercardOAuth2Implementation(hass)
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SupercardConfigEntry) -> bool:
    coordinator: SupercardCoordinator | None = None
    client = SupercardClient(
        async_get_clientsession(hass),
        refresh_token=entry.data[CONF_REFRESH_TOKEN],
        id_token=entry.data.get(CONF_ID_TOKEN),
        language=entry.data.get(CONF_LANGUAGE, DEFAULT_LANGUAGE),
        device_id=entry.data.get(CONF_DEVICE_ID),
        on_token_refresh=None,  # patched below once the coordinator exists
    )
    coordinator = SupercardCoordinator(hass, entry, client)
    # Refresh tokens rotate; every grant must be persisted immediately or the
    # entry dies with invalid_grant on the next poll.
    client._on_token_refresh = coordinator.persist_tokens

    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SupercardConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: SupercardConfigEntry) -> None:
    """Options changed (poll interval): reload so the coordinator picks it up."""
    await hass.config_entries.async_reload(entry.entry_id)
