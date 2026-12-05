# Coop Supercard app — API notes

Reverse-engineered from `ch.coop.supercard` **6.13.1 (3146)** (APK pulled from APKPure,
57.7 MB, 3656 entries). Everything below was read out of the shipped bundle, not guessed.

## Stack

* Ionic/Angular SPA (`assets/public/index.html`, 624 lazy `chunk-*.js`, Angular 17+ signals)
  shipped inside a **Capacitor** shell (`assets/capacitor.config.json`,
  `appId: ch.coop.supercard.relaunch`, `appendUserAgent: "SupercardApp/6.13.1 (3146)"`).
* There is **no DEX-level API code**. `classes.dex` only has Capacitor plugins
  (`@capacitor/preferences`, `/browser`, `/app`, `@capacitor-community/app-icon`, plus
  Scandit barcode scanning, Firebase messaging, DataTrans payments). Grepping the DEX for
  `/api` finds nothing; the API layer is JavaScript. This is the §3b case from the
  discovery skill, and `assets/public/*.js` is the authority.

## Hosts

| Host | Purpose |
| --- | --- |
| `https://api.supercard.ch/` | App API (bearer `id_token`) |
| `https://webapi.supercard.ch/` | Web/PWA API (bearer JWT from `configs.json`) |
| `https://login.supercard.ch/cas/oidc/…` | CAS OIDC authorization + token endpoint |
| `https://contentimages.coop.ch/` | Assets |

Test equivalents: `test-api.supercard.ch`, `logintest.supercard.ch`.

## Request envelope

The interceptor in `chunk-NZAJHIPD.js` adds, to every call:

```
X-Client-ID:      APP_SUPERCARD
X-Correlation-ID: <uuid>
X-Device-ID:      <device state id>      (only when the URL starts with the API host)
X-Client-Version: 6.13.1.3146
language:         <de|fr|it>             (query parameter, always appended)
```

`X-Client-ID` is **mandatory** — `webapi.supercard.ch` answers
`400 InvalidInputParameterError: Required request header 'X-Client-ID' … is not present`
without it. Missing bearer on a protected route gives `401` with an empty
`application/octet-stream` body and `WWW-Authenticate: Bearer realm="API"`.

URL builder (`chunk-TAWSVTI7.js`): `[host, base, public|protected, path].join("/")`.
So `base="digital-coupons/api/v1"`, `path="dc"`, protected →
`https://api.supercard.ch/digital-coupons/api/v1/protected/dc`.

## Auth

OIDC authorization-code flow through CAS, **no PKCE** (there is no `code_challenge`
anywhere in the bundle):

```
GET https://login.supercard.ch/cas/oidc/authorize
      ?source=app&locale=de
      &response_type=code
      &client_id=api.supercard.ch
      &scope=openid supercardApp
      &redirect_uri=https://api.supercard.ch/auth-redirects/api/v1/public/auth-redirects/post-authorize/redirect?language=de

POST https://login.supercard.ch/cas/oidc/token
      Authorization: Basic base64(client_id:client_secret)
      grant_type=authorization_code|refresh_token
      code|refresh_token, client_id, redirect_uri
```

The client secret is shipped in the bundle (hardcoded in `chunk-G7P7VEEF.js`); the
production value is what `api.supercard.ch` uses. **It is a public OAuth client with a
secret that is not secret** — treat it as fixed configuration, not a credential.

Response: `{ "id_token": …, "refresh_token": …, "access_token": …, "token_type": … }`.
The app keeps only `id_token` (used verbatim as the API bearer) and `refresh_token`
in Capacitor Preferences, and re-reads/re-writes the rotating refresh token on every
refresh (`_patchAuthData`). There is no expiry arithmetic in the client at all — it
refreshes on a 401, not on a clock.

### The DataDome wall

`login.supercard.ch` and `www.supercard.ch` sit behind DataDome. Any non-browser client
gets HTTP 403 with an empty body plus `geo.captcha-delivery.com` script — verified with
plain curl on:

* `GET /cas/oidc/authorize`
* `GET /cas/login`, `POST /cas/login`
* `GET /cas/v1/tickets`, `POST /cas/v2/tickets`
* `GET /cas/oidc/.well-known/openid-configuration`
* `GET /bin/coop/supercard/oidc/pwa/configs.json`

The **token endpoint is not gated**: `POST /cas/oidc/token` answers plain JSON
(`{"error":"invalid_grant"}` for a bad code/refresh token, `401` for wrong client
credentials). So the one-time login must happen in a real browser, and everything after
that can run headlessly — which is exactly what this integration relies on.

Password grant is refused (`grant_type=password` → 401), and no OTP/2FA shortcut exists.

## Endpoints used by the app

Base path inserted before the verb is `public` or `protected`.

### Loyalty / superpoints — `loyalty-programs/api/v1`

```
GET  protected/loyalty/supercard?transactionDays=30   → { supercardNumber, points, transactions[], logo[] }
POST protected/loyalty/supercard/code                 → { datamatrix, svg, hash, version }
     body { format:"default", hash, version, uuid }
POST protected/device/medium                          → data-matrix preflight { success, date }
```

`transactionDays` defaults to 30 in the app (`hd=30`). A 60 s throttle guards refreshes.

The barcode payload is assembled client-side as
`[<supercardAi>]<supercard>[<guidAi>]<guid>[<appIdAi>]<appId>` and rendered as a
**GS1 DataMatrix** (`gs1DatamatrixSvg`). That is the scannable card.

### Digital coupons (Bons) — `digital-coupons/api/v1`

```
GET  public/dc?pageSize=999&status=…           → { activeCountMax:20, counts{active,favorite,hidden}, dc[], filterOptions }
GET  public/dc/detail/{code}
GET  protected/dc/transactions?pageSize=999
POST protected/dc/transactions-for-dc-list     body { codes:[…] }
PUT  protected/dc/action/activate?language=de  body { codes:[…] }
PUT  protected/dc/action/deactivate?language=de body { codes:[…] }
PUT  protected/dc/join-target-group/{code}
```

Coupon fields seen in a live public response: `code`, `status` (`OPEN|ACTIVE|NOTICE`),
`channel` (`STORE_ONLY|ONLINE_ONLY`), `formatIdMain`, `formatIds[]`, `productTypes[]`,
`campType`, `displayStatus`, `startDate`, `endDate`, `redeemCount`, `redeemCountMax`,
`textDescription`, `textDiscountAmount`, `textDiscountUnit`, `imageMain[]`.
`activeCountMax` is 20 — the server-side cap on activated coupons.

### Collection passes (Sammelpässe) — `digital-collection-promotions/api/v1`

```
GET public/dsp?sort=RELEVANCE
GET public/dsp/detail/{code}[?ignoreUserSpecificCache=true]
GET protected/dsp/rewards
GET protected/dsp/rewards/{code}
PUT protected/dsp/mark-as-read          body { codes:[…] }
PUT protected/dsp/{code}/{status}
```

`dsp[]` items carry `progress { value, max, unit, text, textShort, displayType,
isCloseToReward, updateDuration }`, `status`, `validityStatus`, `endDate`, `type`, `clubId`.

### Dashboard — `supercarddashboard/api/v1`

```
GET protected/dashboard/available-data?resolution=MONTH|WEEK|YEAR
GET protected/dashboard/time-series-data?resolution&timeSpanStart&timeSpanEnd
GET protected/dashboard/time-span-data?resolution&timeSpan
```

Summary shape: `dcSummary { redeemed, benefitCents, benefitSuperpoints }`,
`dspSummary { activated, collected, rewards }`,
`superpoints { collected, redeemed, redeemedCategoriesOrdered, redeemedFormatsOrdered }`.

### Purchases — `purchases/api/v1`

```
GET protected/purchases?cursor&pageSize&channel&dateMin&dateMax&purchaseType&formatFilterId
GET protected/purchases/detail/{id}
GET protected/purchases/detail/{id}/receipt            (application/pdf)
GET protected/purchases/detail/{id}/warranties[/detail/{wid}]
GET protected/receipt-settings/api/v1/…
```

Pagination is **cursor-based**: the app's state field is `nextCursor` but the query
parameter it sends is `cursor` (`chunk-FR7N5FLG.js` builds `{cursor:
state.pagination.nextCursor, pageSize: 20, channel: ALL}`). Sending `nextCursor` as a
query parameter would silently return page 1 forever. `dateMin`/`dateMax` are
`YYYY-MM-DD` strings.

### User — `users/api/v1`

```
GET protected/user/account/full      → account (also the lifecycle "am I logged in" probe)
GET protected/user/club-memberships
GET protected/user/club-status-impo
GET protected/user/active2fa
GET protected/user/park-with-superpoints-url
PUT protected/user/agb/accept
```

`user/account/full` is whitelisted in `lifecycle.whitelistedEndpoints` — the app treats a
failure there as "session is dead".

## Traps

1. **`X-Client-ID` is required even on `public` routes** on `webapi.supercard.ch`; the
   app host is more lenient but sends it anyway.
2. **No PKCE, no state parameter.** The redirect URL carries only `?code=…`. Since the
   native app intercepts the redirect before it loads, `post-authorize/redirect` itself
   answers `401` when fetched directly — do not use it as a health probe.
3. **Refresh tokens rotate.** Every refresh returns a new `refresh_token`; persisting the
   old one gives `invalid_grant` on the next attempt.
4. **Errors are `{errorType, message}`** on `api.supercard.ch`
   (e.g. `InvalidInputParameterError`, `NotFound`) but `{error}` on the CAS token
   endpoint. Two different envelopes on the same product.
5. `401` bodies are **empty** on the API host, so status codes must drive error handling;
   there is no JSON to inspect.
6. Timestamps are ISO-8601 with `Z` (`2026-12-24T22:59:59Z`); coupon `endDate` is
   end-of-day. `progress.max` can be a float (`20.0`).

## How to reproduce this

```bash
# The build id is in assets/capacitor.config.json -> appendUserAgent "SupercardApp/6.13.1 (3146)"
curl -sL -o supercard.apk \
  "https://d.apkpure.com/b/APK/ch.coop.supercard?version=latest" \
  -H "User-Agent: Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
python3 -c "import zipfile; zipfile.ZipFile('supercard.apk').extractall('work/apk')"
# The API layer is JS, not DEX -- look in work/apk/assets/public/
grep -o "api\.supercard\.ch[^\"]*" work/apk/assets/public/*.js
```

Verified live on 2026-12-05: the two public endpoints answer 200 without a token,
every `protected` route answers 401 with a 1-byte body, a request without
`X-Client-ID` answers 400 `InvalidInputParameterError`, and the OIDC token
endpoint answers `400 {"error":"invalid_grant"}` for a bogus grant (i.e. it is
reachable and not behind DataDome, while `/cas/oidc/authorize` is).

## Addendum: the browser/OAuth path (2026-12-05)

Probed after 0.1.0 shipped, to answer "can the config flow do the browser flow directly?"

**Yes, structurally** — but with a caveat that shaped the design.

What the probes established:

| Probe | Result |
| --- | --- |
| `POST /cas/oidc/token` with a malformed `redirect_uri` | `400 invalid_request` |
| `POST /cas/oidc/token` with any well-formed `redirect_uri` | `400 invalid_grant` (identical) |
| `POST /cas/oidc/token` with `client_secret_basic` | grant processed |
| `POST /cas/oidc/token` with client creds in the form body | `401` |
| `GET/POST /cas/oidc/{register,clients,device_authorization}` | `403` DataDome |
| `GET /cas/oidc/authorize` in headless curl | `403` DataDome |
| `GET /cas/oidc/authorize` in a real Chromium (this IP) | DataDome Device Check interstitial |

So:

1. The token endpoint **validates `redirect_uri` syntax but not its value** at
   grant time. Whether a code is bound to the redirect URI it was minted for can
   only be observed with a live code, which requires passing the authorize gate.
2. Client authentication **is** `client_secret_basic`. Form-field credentials
   get 401 — the original patchright flow used a browser for everything and never
   showed this.
3. The authorize endpoint is DataDome-gated hard enough that even a real Chromium
   from a datacentre IP gets the device check. A residential browser passes.

Design consequence: the integration now runs HA's standard
`AbstractOAuth2FlowHandler` against Coop with
`token_auth_method = "client_secret_basic"`, and keeps the 0.1.0 paste-the-URL
path as an explicit fallback in the same dialog. If Coop does accept Home
Assistant's `/auth/external/callback`, users never see the fallback; if it does
not, they are one click away from the working path instead of stuck.

Coop's token response omits `access_token` and `expires_in`. Home Assistant
aborts the flow with `oauth_error` when `expires_in` is missing, so both are
synthesised — `access_token` from `id_token` (which is exactly the bearer
`api.supercard.ch` accepts, per the app), and a 1 h lifetime.

## How the app itself does the login redirect (2026-12-05)

Answered by decoding `AndroidManifest.xml` (AXML) instead of guessing.

The app registers **two** relevant intent filters:

| Activity | Scheme | Purpose |
| --- | --- | --- |
| `net.openid.appauth.RedirectUriReceiverActivity` | `ch.coop.supercard` | AppAuth's OIDC callback handler |
| `ch.coop.supercardapp.MainActivity` | `https` + `@string/deeplink_host`, ~300 path prefixes | Web deeplinks (`.html` pages) |

So the OAuth chain is:

```
browser → login.supercard.ch/cas/oidc/authorize
        → redirect_uri = https://api.supercard.ch/auth-redirects/.../post-authorize/redirect
        → that endpoint 302s into ch.coop.supercard://...
        → AppAuth (RedirectUriReceiverActivity) receives it
```

The app's `redirectUri` in its own config is the **server hop**, not a custom
scheme. The custom scheme is the app's second hop after Coop's own bounce
endpoint. This is why the app never needs a browser-facing callback at all: it
controls the bounce page.

That has a direct consequence for Home Assistant, and it is what the user saw in
Safari as *"Seite nicht verfügbar"*: Coop rejects an unregistered https callback,
so the authorize request dies before any login form is shown. The app's path is
not reproducible for a third party, because `post-authorize/redirect` is Coop's
own endpoint and the `ch.coop.supercard` scheme is the app's.

The integration therefore keeps both paths:
- **browser** — works if Coop's allow-list happens to include the HA callback;
- **manual** — the supported path, and the only one that can work if it does not.

`net.openid.appauth` in the DEX also explains the Basic client auth: AppAuth's
`ClientSecretBasic` is the default for a confidential client.

### Correction (0.2.4): the failing URL was the manual one, so 0.2.3's reasoning was wrong

User-reported symptom: picking the browser option made the browser **download a
file** before any login form appeared. That is Coop rejecting an unregistered
`redirect_uri` — the authorize response is not a login page, so the browser
treats it as a download. It confirms the conclusion above with the opposite
sign from what a 403 would have suggested.

Records corrected for future readers:

* `/authorize` answering `403` with a DataDome body to every client is the
  datacentre-IP case. From a residential connection the same URL returns the
  download instead, which is the unregistered-redirect case. Both mean "no login
  form", for two different reasons.
* The app's OAuth `redirect_uri` is Coop's server hop
  (`api.supercard.ch/auth-redirects/...`), which 302s into
  `ch.coop.supercard://`. The `ch.coop.supercard` scheme in the manifest is that
  second hop, not the registered redirect.
* Therefore no third party can complete Coop's authorize step. The paste-the-URL
  flow is not a convenience fallback — it is the only path.

0.2.3 removes the browser option so no user hits the download again.


#### What 0.2.3 got wrong

The report "it forces to download a redirect file even before login" came from the
**manual** path, not the browser path. 0.2.3 removed the browser option on the
assumption it was the browser flow; that diagnosis was wrong and the removal was
based on it.

The manual path opens the app's own authorize URL with the app's redirect_uri, so
DataDome is still in front of it:

```
GET /cas/oidc/authorize?source=app&locale=de&response_type=code
    &client_id=api.supercard.ch&scope=openid+supercardApp
    &redirect_uri=https://api.supercard.ch/auth-redirects/.../post-authorize/redirect
→ 403, X-DataDome: protected, X-DataDomeResponse: 403
```

A browser that receives that with a non-HTML content type offers to save it. That
is the download. So the download is DataDome, not an unregistered redirect — the
earlier "download = rejected redirect_uri" claim was reasoning from a symptom
without a matching response.

Consequence: **the link is not a shortcut through the gate.** It is the app's URL,
and the app works because it is the app: native WebView, known client, no ad
blocker, a device that has solved the challenge before. Handing that URL to Safari
changes the client, which is exactly what DataDome inspects.

The practical path is therefore `scripts/get_refresh_token.py` driven by a browser
that already passes the challenge (the one you use for supercard.ch), or any other
route that yields a refresh token. Correcting 0.2.3's removal is a separate
decision and is not silently reverted here.


#### Final answer on the login (0.2.5)

The bare host answers 403 to every client, including a real Chromium, not only
the authorize path:

```
GET https://login.supercard.ch/         → 403, X-DataDome: protected
GET https://login.supercard.ch/cas/oidc/authorize   → 403
POST https://login.supercard.ch/cas/oidc/token      → 401 (gated, but reachable)
```

Adding the app's `X-Client-ID` header and its exact User-Agent changes nothing.
DataDome therefore gates the *entire* host except the token endpoint, and the
gate is not passable from a browser without a pre-existing session there.

The browser receives that 403 and — depending on the client — renders it or saves
it. "It downloads a file before login" is the saving variant. It is not a
malformed URL and not a rejected redirect: the request never reaches CAS.

Consequence for the integration: there is nothing to link the user to. The only
honest setup is a refresh token obtained from a context that can pass DataDome —
the Coop app, or a browser already signed in to supercard.ch. `get_refresh_token.py`
does the latter. The config flow now says exactly that and no longer prints a URL
that cannot work.
