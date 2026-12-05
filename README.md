# Coop Supercard for Home Assistant

Superpoints, digital Bons (coupons) and Sammelpässe (collection passes) from your
Coop Supercard account, as Home Assistant entities.

Everything here was reverse-engineered from the shipped **Coop Supercard 6.13.1**
Android app (`ch.coop.supercard`): the app is a Capacitor shell around an
Ionic/Angular bundle, and the API layer lives in `assets/public/*.js`, not in the
DEX. The endpoint table, header requirements and evidence for each call are in
[`docs/API-NOTES.md`](docs/API-NOTES.md).

## What you get

| Entity | Type | Notes |
| --- | --- | --- |
| `sensor.coop_supercard_superpoints` | sensor | Current Superpoints balance |
| `sensor.coop_supercard_active_coupons` | sensor | Activated Bons; attributes list them with expiry |
| `sensor.coop_supercard_available_coupons` | sensor | Open Bons you could still activate |
| `sensor.coop_supercard_next_coupon_expiry` | sensor (date) | Soonest expiry among **active** Bons |
| `sensor.coop_supercard_collection_passes` | sensor | Active Sammelpässe; attributes carry progress per pass |
| `sensor.coop_supercard_closest_collection_pass` | sensor (%) | Progress of the pass nearest to a reward |
| `sensor.coop_supercard_card_number` | sensor | Diagnostic |
| `binary_sensor.coop_supercard_coupon_expiring_soon` | problem | A Bon expires within 3 days |
| `binary_sensor.coop_supercard_coupon_slots_free` | — | Fewer than 20 Bons active |
| `binary_sensor.coop_supercard_collection_pass_complete` | — | A pass reached its target |
| `binary_sensor.coop_supercard_session_valid` | connectivity | Token still accepted |
| `button.coop_supercard_activate_available_coupons` | button | Activates open Bons up to the cap |
| `button.coop_supercard_refresh_now` | button | Forces a poll |

The cap of 20 simultaneously active Bons is enforced by Coop (`activeCountMax`),
so the activate button fills free slots and stops.

## Install

### HACS (custom repository)

1. HACS → Integrations → ⋮ → *Custom repositories*
2. Add `https://github.com/OneCyrus/ha-supercard`, category **Integration**
3. Install, restart Home Assistant
4. Settings → Devices & Services → *Add Integration* → **Coop Supercard**

### Manual

Copy `custom_components/coop_supercard` into your `config/custom_components/`
directory and restart.

## Setup: you log in once in a browser

Coop's login server (`login.supercard.ch`) is behind DataDome and answers **HTTP
403 with an empty page** to any non-browser client — curl, requests, aiohttp, all
of it. There is no OTP or app-password shortcut, and a username/password form in
Home Assistant could never work. So the integration does not ask for your
password. It takes the one artefact a real browser produces.

**Important:** the API bearer token is a full account session. Treat the values
below like a password.

### Step 1 — get the code

Run the helper on a machine with a real browser (your laptop, not the HA host):

```bash
python3 scripts/get_refresh_token.py
```

It opens the Coop login in your browser. Log in (including 2FA). The browser then
lands on `api.supercard.ch/auth-redirects/...?code=ST-…`. **That page may look
broken or blank — that is expected**, the app intercepts this redirect before it
renders. Copy the whole URL from the address bar.

Alternatively, open the URL the integration shows you in the setup dialog, log
in, and copy the resulting URL.

### Step 2 — paste it into Home Assistant

In the setup dialog choose *"Paste the full URL from the browser"* and paste the
URL. The integration extracts `code`, exchanges it for tokens, verifies the
session against `user/account/full`, and only then creates the entry.

You can also paste a bare refresh token if you obtained one another way.

### Why it stays working

The refresh token is stored in the config entry and rotated automatically:
Coop issues a **new** refresh token on every grant, and the integration persists
the new pair immediately. If Coop ever rejects it (revoked, or the entry was
restored from a backup taken before a rotation), the integration raises a proper
reauth prompt instead of quietly showing stale points.

## Options

* **Poll interval** — default 15 minutes, minimum 5. The app itself does not poll
  in the background (it refreshes on screen focus), so 15 minutes is already more
  traffic than the official client generates; do not lower it without a reason.

## Limitations

* **Read-only for passes.** Sammelpass rewards are not redeemed by the
  integration; the API call exists (`dsp/{code}/{status}`) but redemption has
  real-world consequences, so it is deliberately not wired to a button.
* **Coupons only activate.** Deactivation is implemented in the API layer but not
  exposed, because freeing a slot only matters right before activating.
* **Purchases/receipts are not exposed.** The endpoints are documented in
  `docs/API-NOTES.md`, but the app's receipt PDFs are per-purchase and there is no
  useful entity shape for them.
* **Unofficial.** This uses Coop's consumer app API, not a published partner API.
  It can break without notice and its use is not sanctioned by Coop. Check the
  terms you agreed to before running it against your account.

## Development

```bash
python3 tests/test_api_parsing.py   # parsers against captured live payloads
python3 tests/test_entities.py      # entity values, polarity, attributes
```

The fixtures in `fixtures/` are real captured API responses, so
the tests fail if Coop changes a field name, a nesting level, or a date format.

`scripts/build_brand.py` regenerates `brand/` from the
official store icon; nothing in `brand/` is hand-drawn.

## Credits

Not affiliated with Coop. Coop, Supercard and the coop logotype are trademarks of
their owners; the brand assets here are reproduced only to identify the
integration in Home Assistant.
