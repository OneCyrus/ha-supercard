"""Config flow for Coop Supercard.

Default path: a real OAuth2 browser flow. Home Assistant shows the authorize
URL, the user logs in at Coop, and Coop redirects to this instance's
``/auth/external/callback`` — nothing is copied out of an address bar.

That only works if Coop accepts Home Assistant's redirect URI. Coop's authorize
endpoint sits behind DataDome and its redirect allow-list could not be probed
offline (see docs/API-NOTES.md), so the manual paste from 0.1.0 stays available
as a fallback. Both paths end in the same place: a refresh token in the entry.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import parse_qs, urlparse

import voluptuous as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler

from .api import (
    SupercardAuthError,
    SupercardClient,
    SupercardConnectionError,
    SupercardError,
)
from .const import (
    AUTHORIZE_URL,
    CLIENT_ID,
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

MANUAL_SCHEMA = vol.Schema(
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

    return (
        f"{AUTHORIZE_URL}?source=app&locale={language}&response_type=code"
        f"&client_id={CLIENT_ID}&scope=openid+supercardApp"
        f"&redirect_uri={quote(REDIRECT_URI, safe='')}"
    )


def _extract_code(value: str) -> str | None:
    """Accept either a bare code, a full redirect URL, or a query fragment.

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


def _register_implementation(hass) -> None:
    """Register the OAuth2 implementation if it is not there yet.

    Idempotent: re-registering the same domain/implementation is harmless, and
    this must be safe to call on every flow start (initial setup as well as
    reauth, where the entry and therefore ``async_setup`` may or may not exist).
    """
    from .oauth import SupercardOAuth2Implementation

    SupercardConfigFlow.async_register_implementation(
        hass, SupercardOAuth2Implementation(hass)
    )


class SupercardConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Set up one Coop Supercard account."""

    VERSION = 1
    DOMAIN = DOMAIN

    def __init__(self) -> None:
        super().__init__()
        self._language = DEFAULT_LANGUAGE
        self._manual_refresh_token: str | None = None
        self._manual_id_token: str | None = None

    @property
    def logger(self) -> logging.Logger:
        return _LOGGER

    # ------------------------------------------------------------ entry point

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose between the browser flow and the manual fallback.

        The browser path only works if Coop accepts this instance's callback URL.
        Coop mints codes for a redirect that hops through api.supercard.ch and
        then into the app's own ``ch.coop.supercard://`` scheme, so a third-party
        https callback is very likely rejected. The manual path exists for that
        case and is offered alongside rather than hidden.
        """
        if user_input is not None:
            if user_input.get("path") == "manual":
                return await self.async_step_manual()
            # Pick the single registered implementation and start OAuth.
            return await super().async_step_user()
        return self.async_show_menu(step_id="user", menu_options=["browser", "manual"])

    async def async_step_browser(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the standard OAuth2 authorize step.

        The implementation is registered here rather than in ``async_setup``:
        ``async_setup`` only runs once a config entry exists (it is invoked from
        config-entry setup), so on a *first* UI setup it has not run yet and the
        base handler would abort with ``missing_configuration``. Registering from
        the flow itself makes a fresh setup work without an entry present.
        """
        _register_implementation(self.hass)
        return await super().async_step_user(user_input)

    # ------------------------------------------------------------ OAuth hooks

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        """Provider-specific query parameters."""
        return {
            "source": "app",
            "locale": self._language,
            "scope": "openid supercardApp",
        }

    async def async_oauth_create_entry(self, data: dict) -> ConfigFlowResult:
        """Verify the freshly issued session before storing it.

        A token can be well-formed and still useless; reading
        ``user/account/full`` is the only proof the account is reachable.
        """
        token = data["token"]
        refresh_token = token["refresh_token"]
        id_token = token.get("id_token")
        result = await self._create_entry_from_tokens(refresh_token, id_token)
        if result["type"] == "create_entry":
            return result
        # Map the helper's abort reasons onto the OAuth flow's own vocabulary.
        return self.async_abort(reason=result.get("reason", "oauth_error"))

    # ----------------------------------------------------------- manual flow

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paste-the-URL fallback for when Coop refuses HA's redirect URI."""
        errors: dict[str, str] = {}
        placeholders = {"authorize_url": _authorize_link(self._language)}

        if user_input is not None:
            self._language = user_input.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
            placeholders = {"authorize_url": _authorize_link(self._language)}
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
            except SupercardAuthError as err:
                _LOGGER.warning("Supercard login rejected: %s", err)
                errors["base"] = "invalid_auth"
            except (SupercardConnectionError, SupercardError) as err:
                _LOGGER.warning("Supercard login failed: %s", err)
                errors["base"] = "cannot_connect"

            if not errors and refresh_token:
                self._manual_refresh_token = refresh_token
                self._manual_id_token = id_token
                return await self._create_entry_from_tokens(refresh_token, id_token)

        return self.async_show_form(
            step_id="manual",
            data_schema=MANUAL_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    # ---------------------------------------------------------------- shared

    async def _create_entry_from_tokens(
        self, refresh_token: str, id_token: str | None
    ) -> ConfigFlowResult:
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

    # ---------------------------------------------------------------- reauth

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
            data_schema=MANUAL_SCHEMA,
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
