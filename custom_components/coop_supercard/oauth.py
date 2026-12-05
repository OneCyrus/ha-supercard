"""OAuth2 implementation for Coop's CAS identity provider.

This is the piece that makes the config flow a real browser flow instead of a
copy-paste exercise. Home Assistant drives it: the flow asks for an authorize
URL, the user logs in, Coop redirects to Home Assistant's own
``/auth/external/callback``, and HA hands the code back to
``async_resolve_external_data``.

Two things differ from a textbook OIDC provider:

* The registered client authenticates with HTTP Basic
  (``client_secret_basic``). ``LocalOAuth2Implementation`` supports exactly this
  via ``token_auth_method``, so no private helper is needed.
* Coop returns ``id_token`` + ``refresh_token`` but no ``access_token`` and no
  ``expires_in``. The bearer the API accepts is the ``id_token`` — that is what
  the Android app sends — so it is surfaced as ``access_token`` for Home
  Assistant, and a lifetime is synthesised.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2Implementation,
    OAuth2TokenRequestError,
)

from .const import (
    AUTHORIZE_URL,
    CLIENT_ID,
    CLIENT_SECRET,
    DEFAULT_LANGUAGE,
    DOMAIN,
    TOKEN_ENDPOINT,
)

_LOGGER = logging.getLogger(__name__)

# Coop advertises no lifetime. The app refreshes on 401 rather than on a clock;
# this only needs to be short enough that HA refreshes before the bearer dies.
DEFAULT_EXPIRES_IN = 3600


class SupercardOAuth2Implementation(LocalOAuth2Implementation):
    """Authorization-code implementation for login.supercard.ch."""

    # Coop's CAS client authenticates with Basic, verified against the live
    # token endpoint: form-field credentials answer 401, Basic answers the grant.
    token_auth_method = "client_secret_basic"

    def __init__(self, hass: HomeAssistant, language: str = DEFAULT_LANGUAGE) -> None:
        super().__init__(
            hass,
            domain=DOMAIN,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_ENDPOINT,
        )
        self._language = language

    @property
    def name(self) -> str:
        """Name shown to the user."""
        return "Coop Supercard"

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        """Provider-specific query parameters on the authorize request.

        ``source=app`` is what the Android app sends and what the token endpoint
        expects a code to have been minted for.
        """
        return {
            "source": "app",
            "locale": self._language,
            "scope": "openid supercardApp",
        }

    @property
    def extra_token_resolve_data(self) -> dict[str, Any]:
        """Coop wants client_id explicitly, plus the language-bearing redirect."""
        return {"client_id": self.client_id}

    async def async_resolve_external_data(self, external_data: Any) -> dict[str, Any]:
        """Exchange the authorization code for tokens."""
        if "error" in external_data:
            raise OAuth2TokenRequestError(
                f"Authorization refused: {external_data['error']}", domain=self._domain
            )
        token = await super().async_resolve_external_data(external_data)
        return self._normalise(token)

    async def _async_refresh_token(self, token: dict[str, Any]) -> dict[str, Any]:
        """Rotate the pair.

        Coop issues a *new* refresh token on every grant and invalidates the old
        one, so the response must replace it rather than be merged shallowly in a
        way that keeps the stale value.
        """
        new_token = await self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "refresh_token": token["refresh_token"],
                "redirect_uri": self.redirect_uri,
            }
        )
        return {**token, **self._normalise(new_token)}

    def _normalise(self, token: dict[str, Any]) -> dict[str, Any]:
        """Fill in what Coop omits and what Home Assistant requires.

        ``AbstractOAuth2FlowHandler.async_step_creation`` aborts the whole flow
        with ``oauth_error`` when ``expires_in`` is missing, so it is mandatory.
        """
        id_token = token.get("id_token")
        if not id_token:
            raise OAuth2TokenRequestError(
                "Coop returned no id_token", domain=self._domain
            )
        refresh_token = token.get("refresh_token")
        if not refresh_token:
            raise OAuth2TokenRequestError(
                "Coop returned no refresh_token", domain=self._domain
            )

        expires_in = int(token.get("expires_in") or DEFAULT_EXPIRES_IN)
        return {
            **token,
            # The API bearer is the id_token; that is what the app sends.
            "access_token": token.get("access_token") or id_token,
            "refresh_token": refresh_token,
            "token_type": token.get("token_type", "Bearer"),
            "expires_in": expires_in,
            "expires_at": time.time() + expires_in,
        }
