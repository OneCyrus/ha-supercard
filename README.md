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

## Setup: get a refresh token, then paste it

Home Assistant cannot log in to Coop, and neither can your browser on its behalf.
This was verified, not assumed:

- **`login.supercard.ch` answers 403 to every client that is not already
  authenticated there.** Not just curl: even the bare host, and a real Chromium.
  DataDome gates the whole host except the token endpoint.
- A 403 from that host is served in a way browsers treat as a **file download**,
  which is why "open this link" produces a download instead of a login form.
- Coop's own app is exempt because it is the app: native WebView, known client,
  no ad blocker, on a device that already passed the challenge.

So there is no link to click. There is a token to obtain.

### Step 1 — obtain a refresh token

Run the helper **in a browser where you are signed in to supercard.ch**:

```bash
python3 scripts/get_refresh_token.py
```

It reuses that browser session, follows Coop's own login link, exchanges the code
and prints a refresh token. If it cannot reuse the session, it says so instead of
pretending.

Any other way of getting a refresh token works too — this is only the shortest
path that does not fight the bot protection.

### Step 2 — paste it

In the dialog choose *"Paste a refresh token"* and paste it. The integration
verifies the session against `user/account/full` before creating the entry, so a
token that cannot read data never produces a broken integration.

**Treat the refresh token like a password** — it is a full account session.

### Why it stays working

Coop issues a **new** refresh token on every grant and invalidates the old one.
The integration persists the rotated pair immediately; if Coop later rejects it
(revoked, or an entry restored from an older backup), you get a reauth prompt
instead of silently stale points.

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

## Troubleshooting

**Opening the link downloads a file instead of showing a login page.** Expected,
and the reason the dialog no longer offers a link. DataDome blocks the host for
any client without an existing session and the browser saves the 403. Use the
token flow above.

**`invalid_auth` after pasting a URL.** The code is single-use and short-lived.
Start the login again and paste the URL from the *new* attempt; a code from an
earlier attempt is already spent.

**`invalid_grant` on a working setup.** Coop rotates the refresh token on every
use. If a backup was restored, or the token was also used somewhere else, the
stored one is dead and the integration asks you to re-authenticate.

**Entities show "unavailable" for a while.** Coop was unreachable and the
integration kept the last known values instead of inventing new ones. One warning
is logged per outage, and an info line when it recovers. Nothing to do.

**The URL you paste shows a blank or broken page.** Expected — Coop's app
intercepts that redirect before it renders. What matters is the `?code=` in the
address bar.

## Removing the integration

1. Settings → Devices & Services → **Coop Supercard** → ⋮ → **Delete**.
2. If installed via HACS: HACS → Integrations → **Coop Supercard** → ⋮ →
   **Remove**, then restart Home Assistant.

Deleting the entry drops the stored tokens with it; nothing else is written
outside Home Assistant's own storage.

## Data updates

Everything is read in one poll on a single coordinator:

| Data | Cadence |
| --- | --- |
| Superpoints, coupons, collection passes | every poll (default 15 min, min 5) |

The app itself does not poll in the background — it refreshes on screen focus — so
15 minutes is already more traffic than the official client generates. Changing
the interval reloads the entry; no restart needed.

### Use cases

- Get a notification before a coupon expires instead of losing it.
- See at a glance whether the 20 coupon slots are full before shopping.
- Track Superpoints over time with a `statistics` sensor.
- Automate the monthly "activate coupons" chore with a button press at a set time.

## Development

```bash
python3 tests/test_api_parsing.py   # parsers against captured live payloads
python3 tests/test_entities.py      # entity values, polarity, attributes
python3 tests/test_config_flow.py   # menu, manual path, failure paths
```

The fixtures in `fixtures/` are real captured API responses, so
the tests fail if Coop changes a field name, a nesting level, or a date format.

`scripts/build_brand.py` regenerates `brand/` from the
official store icon; nothing in `brand/` is hand-drawn.

## Credits

Not affiliated with Coop. Coop, Supercard and the coop logotype are trademarks of
their owners; the brand assets here are reproduced only to identify the
integration in Home Assistant.
