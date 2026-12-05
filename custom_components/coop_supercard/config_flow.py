"""Config flow for Coop Supercard.

Coop's login server cannot be driven by Home Assistant, and this was confirmed
three ways rather than assumed:

* ``/cas/oidc/authorize`` sits behind DataDome: 403 + empty body to curl, and a
  device-check interstitial to a real Chromium from a datacentre IP.
* The app's registered OAuth redirect is Coop's own server hop
  (``api.supercard.ch/auth-redirects/.../post-authorize/redirect``) which then
  bounces into the app's ``ch.coop.supercard://`` scheme. A third-party
  ``https://<ha>/auth/external/callback`` is not registered, and Coop answers it
  by handing the browser a file instead of a login form.
* The Android manifest registers ``ch.coop.supercard`` for AppAuth; that scheme
  and the bounce endpoint both belong to Coop.

So there is exactly one workable path: the user logs in with a real browser and
pastes the resulting URL. That is what this flow does.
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
    CONF_DEVICE_ID,
    CONF_ID_TOKEN,
    CONF_LANGUAGE,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_LANGUAGE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LANGUAGES,
    LOGIN_PAGE_URL,
    MIN_SCAN_INTERVAL,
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


def _start_url() -> str:
    """Where the user starts.

    Not the OAuth authorize URL: that is the app's own client and DataDome blocks
    it for a browser that has not already solved the challenge there -- the
    browser then saves the 403 as a file instead of showing anything. Starting
    from the normal site means DataDome has a session and a solved challenge,
    and the login link on that page is the one that works.
    """
    return LOGIN_PAGE_URL


def _extract_code(value: str) -> str | None:
    """Accept a bare code, a full redirect URL, or a query fragment.

    A URL without ``code`` returns None rather than being passed through as if it
    were a code: pasting the wrong URL is the common mistake, and sending it to
    the token endpoint turns a clear "wrong URL" into a credential error.
    """
    value = value.strip()
    is_url = value.startswith(("http://", "https://"))
    if "code=" in value:
        if is_url:
            return parse_qs(urlparse(value).query).get("code", [None])[0]
        return parse_qs(value.lstrip("?")).get("code", [None])[0]
    if is_url or " " in value or "://" in value:
        return None
    return value or None


def _account_number(account: dict[str, Any]) -> str | None:
    """Pull the Supercard number out of ``user/account/full``.

    The exact key has not been observed on a live account yet (see
    docs/API-NOTES.md), so several plausible spellings are tried.
    """
    if not isinstance(account, dict):
        return None
    supercard = account.get("supercard")
    card = account.get("card")
    candidates = [
        account.get("supercardNumber"),
        supercard.get("supercardNumber") if isinstance(supercard, dict) else None,
        card.get("number") if isinstance(card, dict) else None,
    ]
    for candidate in candidates:
        if candidate:
            return str(candidate)
    return None


class SupercardConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one Coop Supercard account."""

    VERSION = 1

    def __init__(self) -> None:
        self._language = DEFAULT_LANGUAGE

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"start_url": _start_url()}

        if user_input is not None:
            self._language = user_input.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
            placeholders = {"start_url": _start_url()}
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
                        # The pasted URL is the redirect_uri the code was minted
                        # for; a reconstruction could differ and break the grant.
                        redirect_uri = value if value.startswith("http") else None
                        await client.async_exchange_code(code, redirect_uri)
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
                return await self._create_entry_from_tokens(refresh_token, id_token)

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _create_entry_from_tokens(
        self, refresh_token: str, id_token: str | None
    ) -> ConfigFlowResult:
        """Verify the session, then create the entry.

        A token can be well-formed and still useless; reading
        ``user/account/full`` is the only proof that the account is reachable.
        """
        session = async_get_clientsession(self.hass)
        client = SupercardClient(
            session,
            refresh_token=refresh_token,
            id_token=id_token,
            language=self._language,
        )
        try:
            account = await client.async_get_account()
        except SupercardAuthError:
            return self.async_abort(reason="invalid_auth")
        except (SupercardConnectionError, SupercardError):
            return self.async_abort(reason="cannot_connect")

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

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a fresh login when the refresh token died.

        A rotated token persisted too late, or a provider-side revocation, both
        land here instead of silently showing stale points.
        """
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        assert entry is not None
        self._language = entry.data.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
        placeholders = {"start_url": _start_url()}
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
                        redirect_uri = value if value.startswith("http") else None
                        await client.async_exchange_code(code, redirect_uri)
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

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return SupercardOptionsFlow()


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
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL.total_seconds() / 60, max=1440),
                    )
                }
            ),
        )
