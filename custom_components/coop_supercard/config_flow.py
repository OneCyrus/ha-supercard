"""Config flow for Coop Supercard.

DataDome guards `login.supercard.ch` and answers a 403 interstitial to anything
that is not a real browser, so a username/password step here can never work. The
flow therefore takes the artefact a browser produces: either the full redirect
URL the login ends on (contains `?code=…`) or an already-issued refresh token.
Both are validated against the live API before an entry is created.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import parse_qs, urlparse

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    SupercardAuthError,
    SupercardClient,
    SupercardConnectionError,
    SupercardError,
)
from .const import (
    AUTHORIZE_URL,
    CONF_DEVICE_ID,
    CONF_ID_TOKEN,
    CONF_LANGUAGE,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_LANGUAGE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LANGUAGES,
    MIN_SCAN_INTERVAL,
    REDIRECT_URI,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required("method", default="redirect_url"): vol.In(
            {
                "redirect_url": "Paste the full URL from the browser after logging in",
                "refresh_token": "Paste a refresh token",
            }
        ),
        vol.Required("value"): str,
        vol.Optional(CONF_LANGUAGE, default=DEFAULT_LANGUAGE): vol.In(LANGUAGES),
    }
)


def _authorize_link(language: str) -> str:
    from urllib.parse import quote

    return AUTHORIZE_URL.format(lang=language, redirect=quote(REDIRECT_URI, safe=""))


def _extract_code(value: str) -> str | None:
    """Accept either a bare code, a full redirect URL, or a query fragment.

    A URL that carries no `code` returns None rather than being passed through as
    if it were a code: pasting the wrong URL is the most common mistake here, and
    sending it to the token endpoint turns a clear "wrong URL" into a confusing
    credential error.
    """
    value = value.strip()
    is_url = value.startswith(("http://", "https://"))
    if "code=" in value:
        if is_url:
            return parse_qs(urlparse(value).query).get("code", [None])[0]
        # e.g. "?code=abc&tokenRefresh=false"
        return parse_qs(value.lstrip("?")).get("code", [None])[0]
    if is_url or " " in value or "://" in value:
        return None
    return value or None


class SupercardConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one Coop Supercard account."""

    VERSION = 1

    def __init__(self) -> None:
        self._language = DEFAULT_LANGUAGE

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"authorize_url": _authorize_link(self._language)}

        if user_input is not None:
            self._language = user_input.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
            placeholders = {"authorize_url": _authorize_link(self._language)}
            session = async_get_clientsession(self.hass)
            method = user_input["method"]
            value = user_input["value"].strip()

            refresh_token: str | None = None
            id_token: str | None = None

            try:
                if method == "redirect_url":
                    code = _extract_code(value)
                    if not code:
                        errors["base"] = "invalid_url"
                    else:
                        client = SupercardClient(
                            session, refresh_token="", language=self._language
                        )
                        await client.async_exchange_code(code)
                        refresh_token, id_token = client.refresh_token, client.id_token
                else:
                    client = SupercardClient(
                        session, refresh_token=value, language=self._language
                    )
                    await client.async_refresh()
                    refresh_token, id_token = client.refresh_token, client.id_token
            except SupercardAuthError as err:
                _LOGGER.warning("Supercard login rejected: %s", err)
                errors["base"] = "invalid_auth"
            except (SupercardConnectionError, SupercardError) as err:
                _LOGGER.warning("Supercard login failed: %s", err)
                errors["base"] = "cannot_connect"

            if not errors and refresh_token:
                # Prove the session can actually read protected data before we
                # create an entry: a token can be well-formed and still useless.
                client = SupercardClient(
                    session,
                    refresh_token=refresh_token,
                    id_token=id_token,
                    language=self._language,
                )
                try:
                    account = await client.async_get_account()
                except SupercardAuthError:
                    errors["base"] = "invalid_auth"
                except (SupercardConnectionError, SupercardError):
                    errors["base"] = "cannot_connect"
                else:
                    number = _account_number(account) or "Supercard"
                    await self.async_set_unique_id(f"supercard_{number}")
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Coop Supercard ({number})",
                        data={
                            CONF_REFRESH_TOKEN: client.refresh_token,
                            CONF_ID_TOKEN: client.id_token,
                            CONF_LANGUAGE: self._language,
                            CONF_DEVICE_ID: client.device_id,
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return SupercardOptionsFlow()

    # ------------------------------------------------------------- reauth

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a fresh artefact when the refresh token died.

        A rotated token that was persisted too late, or a provider-side
        revocation, both land here instead of silently showing stale points.
        """
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        assert entry is not None
        self._language = entry.data.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
        placeholders = {"authorize_url": _authorize_link(self._language)}
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            value = user_input["value"].strip()
            refresh_token: str | None = None
            id_token: str | None = None
            try:
                if user_input["method"] == "redirect_url":
                    code = _extract_code(value)
                    if not code:
                        errors["base"] = "invalid_url"
                    else:
                        client = SupercardClient(
                            session, refresh_token="", language=self._language
                        )
                        await client.async_exchange_code(code)
                        refresh_token, id_token = client.refresh_token, client.id_token
                else:
                    client = SupercardClient(
                        session, refresh_token=value, language=self._language
                    )
                    await client.async_refresh()
                    refresh_token, id_token = client.refresh_token, client.id_token
            except SupercardAuthError:
                errors["base"] = "invalid_auth"
            except (SupercardConnectionError, SupercardError):
                errors["base"] = "cannot_connect"

            if not errors and refresh_token:
                data = dict(entry.data)
                data[CONF_REFRESH_TOKEN] = refresh_token
                data[CONF_ID_TOKEN] = id_token
                self.hass.config_entries.async_update_entry(entry, data=data)
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )


class SupercardOptionsFlow(OptionsFlow):
    """Polling cadence only."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = int(
            self.config_entry.options.get(
                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL.total_seconds() / 60
            )
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_SCAN_INTERVAL, default=current): vol.All(
                        vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL.total_seconds() / 60, max=1440)
                    )
                }
            ),
        )


def _account_number(account: dict[str, Any]) -> str | None:
    """Pull the Supercard number out of `user/account/full`.

    The exact key has not been observed on a live account yet (see
    docs/API-NOTES.md), so several plausible spellings are tried and the caller
    falls back to a generic title.
    """
    if not isinstance(account, dict):
        return None
    candidates = [
        account.get("supercardNumber"),
        (account.get("supercard") or {}).get("supercardNumber")
        if isinstance(account.get("supercard"), dict)
        else None,
        (account.get("card") or {}).get("number")
        if isinstance(account.get("card"), dict)
        else None,
    ]
    for candidate in candidates:
        if candidate:
            return str(candidate)
    return None
