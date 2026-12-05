"""Data coordinator for the Coop Supercard integration."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    SupercardAuthError,
    SupercardClient,
    SupercardConnectionError,
    SupercardData,
    SupercardError,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_ID_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type SupercardConfigEntry = ConfigEntry[SupercardCoordinator]


class SupercardCoordinator(DataUpdateCoordinator[SupercardData]):
    """Polls points, coupons and collection passes in one cycle."""

    config_entry: SupercardConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SupercardConfigEntry,
        client: SupercardClient,
    ) -> None:
        self.client = client
        self._unavailable_logged = False
        minutes = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL.total_seconds() / 60))
        interval = max(timedelta(minutes=minutes), MIN_SCAN_INTERVAL)
        # Points and coupons share a cadence; there is no cheaper "unchanged"
        # probe that would let us skip the coupon list.
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=interval,
        )

    async def _async_update_data(self) -> SupercardData:
        try:
            data = await self.client.async_fetch_all()
        except SupercardAuthError as err:
            # Refresh token is dead: only an interactive re-login fixes this.
            raise ConfigEntryAuthFailed(str(err)) from err
        except SupercardConnectionError as err:
            # One warning per outage, not one per poll: the coordinator keeps the
            # last good data and marks entities unavailable until this recovers.
            if not self._unavailable_logged:
                _LOGGER.warning("Coop Supercard is unreachable: %s", err)
                self._unavailable_logged = True
            raise UpdateFailed(str(err)) from err
        except SupercardError as err:
            if not self._unavailable_logged:
                _LOGGER.warning("Coop Supercard returned an error: %s", err)
                self._unavailable_logged = True
            raise UpdateFailed(str(err)) from err

        if self._unavailable_logged:
            _LOGGER.info("Coop Supercard is reachable again")
            self._unavailable_logged = False
        return data

    def persist_tokens(self, id_token: str, refresh_token: str) -> None:
        """Store a rotated token pair on the config entry.

        Refresh tokens rotate on every grant, so losing one bricks the entry
        until the user logs in again. This runs from the client callback and
        must never raise into the request path.
        """
        data = dict(self.config_entry.data)
        if data.get(CONF_ID_TOKEN) == id_token and data.get(CONF_REFRESH_TOKEN) == refresh_token:
            return
        data[CONF_ID_TOKEN] = id_token
        data[CONF_REFRESH_TOKEN] = refresh_token
        data.setdefault(CONF_DEVICE_ID, self.client.device_id)
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)
        _LOGGER.debug("Persisted rotated Supercard tokens")
