"""API client for Coop Supercard (ch.coop.supercard).

Endpoint shapes, header requirements and the OIDC flow were recovered from the
6.13.1 Android bundle; see docs/API-NOTES.md for the evidence behind each call.

Two things make this client different from a naive REST wrapper:

* ``login.supercard.ch`` is behind DataDome and answers a 403 interstitial to any
  non-browser client. The token endpoint is *not* gated, so the interactive login
  happens once in a real browser (scripts/get_refresh_token.py) and this client
  only ever performs headless ``refresh_token`` grants afterwards.
* Refresh tokens rotate. Every grant returns a new one, so the caller must persist
  it before the next request, or the entry is bricked with ``invalid_grant``.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import (
    API_HOST,
    CLIENT_ID,
    CLIENT_SECRET,
    DEFAULT_LANGUAGE,
    REDIRECT_URI,
    REQUEST_TIMEOUT,
    TOKEN_HOST,
    X_CLIENT_ID,
)

_LOGGER = logging.getLogger(__name__)


class SupercardError(Exception):
    """Base error."""


class SupercardAuthError(SupercardError):
    """Credentials were rejected, or the refresh token is dead."""


class SupercardConnectionError(SupercardError):
    """Transport failure or a non-JSON response where JSON was expected."""


@dataclass(slots=True)
class Coupon:
    """One digital Bon (``dc[]`` item)."""

    code: str
    status: str
    description: str
    discount: str
    discount_unit: str
    channel: str
    format_id: str
    product_types: list[str]
    start: datetime | None
    end: datetime | None
    redeem_count: int
    redeem_count_max: int
    tracking_name: str

    @property
    def is_active(self) -> bool:
        return self.status == "ACTIVE"

    @property
    def is_open(self) -> bool:
        return self.status == "OPEN"

    @property
    def expires_in_days(self) -> float | None:
        if self.end is None:
            return None
        return (self.end - datetime.now(UTC)).total_seconds() / 86400


@dataclass(slots=True)
class CollectionPass:
    """One digital Sammelpass (``dsp[]`` item)."""

    code: str
    title: str
    description: str
    status: str
    collected: float
    target: float
    unit: str
    progress_text: str
    end: datetime | None
    is_close_to_reward: bool

    @property
    def remaining(self) -> float:
        return max(self.target - self.collected, 0)

    @property
    def percent(self) -> float | None:
        if not self.target:
            return None
        return min(self.collected / self.target * 100, 100)


@dataclass(slots=True)
class LoyaltyAccount:
    """``loyalty/supercard`` payload."""

    supercard_number: str | None
    points: int
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SupercardData:
    """One poll's worth of state."""

    account: LoyaltyAccount
    coupons: list[Coupon] = field(default_factory=list)
    active_count_max: int = 20
    passes: list[CollectionPass] = field(default_factory=list)

    @property
    def active_coupons(self) -> list[Coupon]:
        return [c for c in self.coupons if c.is_active]

    @property
    def open_coupons(self) -> list[Coupon]:
        return [c for c in self.coupons if c.is_open]

    @property
    def next_expiry(self) -> Coupon | None:
        dated = [c for c in self.active_coupons if c.end is not None]
        return min(dated, key=lambda c: c.end) if dated else None

    @property
    def closest_pass(self) -> CollectionPass | None:
        capped = [p for p in self.passes if p.target and p.collected < p.target]
        return max(capped, key=lambda p: p.percent or 0) if capped else None


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class SupercardClient:
    """Minimal async client. One instance per config entry."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        refresh_token: str,
        id_token: str | None = None,
        language: str = DEFAULT_LANGUAGE,
        device_id: str | None = None,
        on_token_refresh: Callable[[str, str], None] | None = None,
    ) -> None:
        self._session = session
        self.refresh_token = refresh_token
        self.id_token = id_token
        self.language = language
        self.device_id = device_id or str(uuid.uuid4())
        self._on_token_refresh = on_token_refresh
        self._lock = asyncio.Lock()
        # If the entry already carries a bearer, trust it until the API says 401.
        # Refreshing here instead would rotate the token on every HA restart for
        # no reason, and each rotation is a chance to lose the new one.
        self._tokens_expire_at: float = time.monotonic() + 3000 if id_token else 0.0

    # ------------------------------------------------------------------ auth

    @property
    def _basic(self) -> str:
        raw = f"{CLIENT_ID}:{CLIENT_SECRET}".encode()
        return "Basic " + base64.b64encode(raw).decode()

    async def async_exchange_code(self, code: str, redirect_uri: str | None = None) -> None:
        """Exchange an authorization code for tokens.

        ``redirect_uri`` should be the URL the browser actually ended on. CAS may
        bind the code to it, and sending a reconstructed constant instead would
        produce ``invalid_grant`` for a perfectly good code.
        """
        await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": CLIENT_ID,
                "redirect_uri": redirect_uri or REDIRECT_URI,
            }
        )

    async def async_refresh(self) -> None:
        """Rotate the token pair. Raises SupercardAuthError when the grant is dead."""
        await self._token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
            }
        )

    async def _token_request(self, payload: dict[str, str]) -> None:
        url = f"{TOKEN_HOST}/cas/oidc/token"
        headers = {"Authorization": self._basic}
        try:
            async with self._session.post(
                url,
                data=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                body = await resp.text()
                if resp.status == 401:
                    raise SupercardAuthError(
                        "Token endpoint rejected the client credentials (401)"
                    )
                if resp.status >= 400:
                    # {"error":"invalid_grant"} for a dead or rotated token.
                    if "invalid_grant" in body:
                        raise SupercardAuthError(
                            "Refresh token rejected (invalid_grant). The token was "
                            "revoked, rotated elsewhere, or too old; log in again."
                        )
                    raise SupercardAuthError(f"Token request failed ({resp.status}): {body[:200]}")
                data = await resp.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise SupercardConnectionError(f"Token request failed: {err}") from err

        id_token = data.get("id_token")
        refresh_token = data.get("refresh_token")
        if not id_token:
            raise SupercardAuthError("Token response contained no id_token")
        self.id_token = id_token
        if refresh_token:
            # Rotating: the old value is dead the moment this one is issued.
            self.refresh_token = refresh_token
        # No expiry is advertised reliably; treat the bearer as good for 50 min
        # and rely on the 401 path as the real trigger.
        self._tokens_expire_at = time.monotonic() + 3000
        if self._on_token_refresh:
            self._on_token_refresh(id_token, self.refresh_token)

    async def _ensure_token(self) -> str:
        async with self._lock:
            if not self.id_token or time.monotonic() >= self._tokens_expire_at:
                await self.async_refresh()
        assert self.id_token
        return self.id_token

    # --------------------------------------------------------------- request

    def _url(self, base: str, path: str, *, protected: bool = True) -> str:
        scope = "protected" if protected else "public"
        return f"{API_HOST}/{base}/{scope}/{path}"

    def _headers(self, token: str | None) -> dict[str, str]:
        headers = {
            "X-Client-ID": X_CLIENT_ID,
            "X-Correlation-ID": str(uuid.uuid4()),
            "X-Device-ID": self.device_id,
            "Accept": "application/json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _request(
        self,
        method: str,
        base: str,
        path: str,
        *,
        protected: bool = True,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        retry_on_401: bool = True,
    ) -> Any:
        token = await self._ensure_token() if protected else None
        query = dict(params or {})
        query.setdefault("language", self.language)
        url = self._url(base, path, protected=protected)

        try:
            async with self._session.request(
                method,
                url,
                params=query,
                json=json_body,
                headers=self._headers(token),
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status == 401:
                    if protected and retry_on_401:
                        # Bearer stopped being accepted: rotate and try once more.
                        _LOGGER.debug("401 from %s, refreshing token", path)
                        await self.async_refresh()
                        return await self._request(
                            method,
                            base,
                            path,
                            protected=protected,
                            params=params,
                            json_body=json_body,
                            retry_on_401=False,
                        )
                    raise SupercardAuthError(f"401 from {path}")
                if resp.status >= 400:
                    body = await resp.text()
                    raise SupercardError(f"{method} {path} -> {resp.status}: {body[:200]}")
                if resp.status == 204 or not (await resp.read()):
                    return {}
                return await resp.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise SupercardConnectionError(f"{method} {path} failed: {err}") from err

    # -------------------------------------------------------------- entities

    async def async_get_account(self) -> dict[str, Any]:
        """``user/account/full`` -- also the cheapest "is the session alive" probe."""
        return await self._request("GET", "users/api/v1", "user/account/full")

    async def async_get_loyalty(self, transaction_days: int = 30) -> LoyaltyAccount:
        data = await self._request(
            "GET",
            "loyalty-programs/api/v1",
            "loyalty/supercard",
            params={"transactionDays": transaction_days},
        )
        supercard = data.get("supercard") if isinstance(data.get("supercard"), dict) else data
        return LoyaltyAccount(
            supercard_number=supercard.get("supercardNumber"),
            points=_as_int(supercard.get("points")),
            raw=supercard if isinstance(supercard, dict) else {},
        )

    async def async_get_coupons(self) -> tuple[list[Coupon], int]:
        data = await self._request(
            "GET",
            "digital-coupons/api/v1",
            "dc",
            protected=True,
            params={"pageSize": 999},
        )
        items = data.get("dc") or []
        coupons = [
            Coupon(
                code=str(item.get("code", "")),
                status=str(item.get("status", "")),
                description=str(item.get("textDescription") or ""),
                discount=str(item.get("textDiscountAmount") or ""),
                discount_unit=str(item.get("textDiscountUnit") or ""),
                channel=str(item.get("channel") or ""),
                format_id=str(item.get("formatIdMain") or ""),
                product_types=[str(p) for p in (item.get("productTypes") or [])],
                start=_parse_dt(item.get("startDate")),
                end=_parse_dt(item.get("endDate")),
                redeem_count=_as_int(item.get("redeemCount")),
                redeem_count_max=_as_int(item.get("redeemCountMax")),
                tracking_name=str(item.get("trackingName") or ""),
            )
            for item in items
            if isinstance(item, dict) and item.get("code")
        ]
        return coupons, _as_int(data.get("activeCountMax"), 20)

    async def async_get_passes(self) -> list[CollectionPass]:
        data = await self._request(
            "GET",
            "digital-collection-promotions/api/v1",
            "dsp",
            protected=True,
            params={"sort": "RELEVANCE"},
        )
        passes: list[CollectionPass] = []
        for item in data.get("dsp") or []:
            if not isinstance(item, dict) or not item.get("code"):
                continue
            progress = item.get("progress") or {}
            passes.append(
                CollectionPass(
                    code=str(item["code"]),
                    title=str(item.get("title") or "").strip(),
                    description=str(item.get("description") or ""),
                    status=str(item.get("status") or ""),
                    collected=_as_float(progress.get("value")),
                    target=_as_float(progress.get("max")),
                    unit=str(progress.get("unit") or ""),
                    progress_text=str(progress.get("text") or ""),
                    end=_parse_dt(item.get("endDate")),
                    is_close_to_reward=bool(progress.get("isCloseToReward")),
                )
            )
        return passes

    async def async_fetch_all(self) -> SupercardData:
        account = await self.async_get_loyalty()
        coupons, cap = await self.async_get_coupons()
        passes = await self.async_get_passes()
        return SupercardData(
            account=account,
            coupons=coupons,
            active_count_max=cap,
            passes=passes,
        )

    # -------------------------------------------------------------- actions

    async def async_set_coupon_status(self, codes: list[str], activate: bool) -> None:
        verb = "activate" if activate else "deactivate"
        await self._request(
            "PUT",
            "digital-coupons/api/v1",
            f"dc/action/{verb}",
            json_body={"codes": codes},
        )

    async def async_activate_all_open(self, coupons: list[Coupon], cap: int) -> list[str]:
        """Activate open coupons up to the server-side cap, best effort.

        Coupons already active keep their slot. Returns the codes we asked for.
        """
        active = [c for c in coupons if c.is_active]
        free_slots = max(cap - len(active), 0)
        if free_slots == 0:
            _LOGGER.info("All %s coupon slots are taken; nothing to activate", cap)
            return []
        wanted = [c.code for c in coupons if c.is_open][:free_slots]
        if not wanted:
            return []
        await self.async_set_coupon_status(wanted, activate=True)
        return wanted
