# Grainfather Cloud API

This reference covers how the integration uses the Grainfather cloud API. It draws
on the [client code (`custom_components/grainfather/api.py`)](../custom_components/grainfather/api.py) and responses from
the live API. It is for maintainers and contributors.

> **Note**
> This is an unofficial reference for a private, undocumented API. Grainfather does not endorse
> it. Endpoints, payloads, and behavior can change without notice.

> **Verified**
> Verification used a real account on the live API
> (`https://community.grainfather.com/api`) on 2026-08-07. It covered the endpoints,
> fields, and enum values below. The API returns fields marked _(not consumed)_,
> but the integration does not map them. Live probing found the sections marked
> _(undocumented, verified live)_. The integration does not use them yet.

## Base URL

```
https://community.grainfather.com/api
```

All paths below are relative to this base URL.

## Authentication

The client signs in with an email and password to get a bearer token. It sends
the token with each subsequent request.

### `POST /auth/login`

Authenticate with Grainfather credentials.

**Request body (JSON):**

| Field      | Type   | Description             |
|------------|--------|-------------------------|
| `email`    | string | Grainfather account email |
| `password` | string | Grainfather account password |

**Response (JSON):**

The client reads the token from the first field present: `api_token`,
`accessToken`, or `token`. The live API returned `api_token`.

The client reads account information from the same response, using the first
key present for each field:

| Field        | Source keys                 |
|--------------|-----------------------------|
| `user_id`    | `id`, `userId`              |
| `email`      | `email`                     |
| `first_name` | `firstName`, `first_name`   |
| `last_name`  | `lastName`, `last_name`     |

**Observed response fields (live):** `id` (int), `first_name`, `last_name`,
`name` (full name), `email`, and `api_token`. The camelCase variants the client
also accepts were not observed; the live API uses snake_case.

**Errors:**

- `401` / `403` → invalid credentials.
- A missing token field is treated as an authentication failure.

### Authenticated requests

Every non-login request includes:

| Header          | Value                                   |
|-----------------|-----------------------------------------|
| `Authorization` | `Bearer <token>`                        |
| `Cache-Control` | `no-cache, no-store, max-age=0`         |
| `Pragma`        | `no-cache`                              |

The client adds `_ts` (the current Unix timestamp) to `GET` requests. This
reduces stale responses from proxies and CDNs.

If a request returns `401`/`403`, the client discards the token, signs in once,
and retries once. If the retry returns `401`/`403`, the client reports an
authentication error.

## Brew sessions

### `GET /2/brew-sessions`

List brew sessions, paginated.

**Query parameters:**

| Parameter | Example | Description                          |
|-----------|---------|--------------------------------------|
| `deleted` | `0`     | Exclude deleted sessions             |
| `page`    | `1`     | 1-based page number                  |

**Response (JSON):**

The response uses Laravel-style pagination:

- `data`: Array of brew session objects.
- `current_page`, `per_page`, `from`, `to`: Page metadata. The observed `per_page` was `10`.
- `current_page_url`, `first_page_url`, `next_page_url`, `prev_page_url`, `path`: Pagination URLs.
  `next_page_url` is `null` on the last page. `prev_page_url` is `null` on the first.

The client reads the next page from `next_page` or `nextPage` if present.
Otherwise, it reads the `page` query parameter in `next_page_url` or
`nextPageUrl`. It stops when there is no next page or a page repeats.

> The live API returns `next_page_url` with `?page=N`, so the client reads the
> URL. The live API did not return `next_page` as a separate field.

### `GET /recipes/{recipe_id}/brew-sessions/{brew_session_id}`

Fetch full detail for a single brew session (including `fermentation_steps`).

The integration fetches these details to get fermentation steps for sessions
with status `fermenting` (code `20`).

### `PUT /recipes/{recipe_id}/brew-sessions/{brew_session_id}`

The client fetches the full session from the detail endpoint and sends it back
with changes. It can change `status` or replace the `fermentation_steps` list.

Before sending a request, the client removes `user.api_token` if present.
When replacing steps, it supplies defaults for `order` (the step index),
`time_unit_id` (`30`), `is_ramp_step` (`false`), and `brew_session_id`.

> **Constraint:** Edit fermentation steps only before `conditioning` (status code `< 30`).

### Brew session fields

The client reads these fields from the session summary or detail response.
It accepts both snake_case and camelCase for many keys.

| Field                     | Source keys                                                        |
|---------------------------|--------------------------------------------------------------------|
| `batch_id`                | `id`, `batchId`                                                    |
| `recipe_id`               | `recipe_id`, or `recipe.id`                                        |
| `session_name`            | `session_name`, `sessionName`                                     |
| `recipe_name`             | `recipe.name`, or `name`                                          |
| `condition_date`          | `condition_date`, `conditionDate`                                |
| `fermentation_start_date` | `fermentation_start_date`, `fermentationStartDate`               |
| `created_at`              | `created_at`, `createdAt`                                         |
| `recipe_image_url`        | `recipe.image.url`, `recipe.image_url`/`imageUrl`, `image_url`   |
| `notes`                   | `notes`, `note`, `brew_notes`, `brewNotes`                       |
| `style_name`              | derived from `recipe.recipe_style` / `recipe.style` variants      |
| `batch_variant_name`      | `batch_variant_name`/`batchVariantName`, or `batch_variant.name` |
| `status`                  | `status`, `state`                                                |
| `batch_number`            | `batch_number`, `batchNumber`                                    |
| `original_gravity`        | `original_gravity`, `originalGravity`                            |
| `final_gravity`           | `final_gravity`, `finalGravity`                                  |
| `fermentation_device_ids` | `fermentation_devices` (list of IDs)                             |
| `equipment_name`          | `equipment_profile.name`                                         |
| `fermentation_steps`      | `fermentation_steps`                                             |
| `equipment_profile`       | `equipment_profile`                                             |

### Raw brew session payload _(verified live)_

The list and detail endpoints return additional fields that the integration
does not use. Observed top-level keys:

`id`, `unit_type_id`, `notes`, `grain_weight`, `grain_temp`, `boil_time`,
`boil_volume_est`, `ferment_volume_est`, `target_mash_temp`, `mash_thickness`,
`runoff_volume`, `total_water_needed`, `strike_water_temp`, `strike_water_volume`,
`first_runnings_volume`, `sparge_water_volume`, `brew_kettle_loss`,
`wort_shrinkage`, `mash_tun_loss`, `boil_loss`, `mash_grain_absorption`,
`sparge_grain_absorption`, `mash_ph`, `mash_start_temp`, `mash_end_temp`,
`mash_time`, `boil_volume_actual`, `pre_boil_gravity`, `boil_time_actual`,
`post_boil_volume`, `ferment_volume_actual`, `original_gravity`, `final_gravity`,
`condition_date`, `condition_id`, `priming_sugar_type`, `priming_sugar_amount`,
`keg_psi`, `is_active`, `is_public`, `recipe_id`, `user_id`, `created_at`,
`updated_at`, `equipment_profiles_id`, `status`, `fermentation_start_date`,
`no_sparge`, `is_managed`, `delayed_heating_starts_at`, `source_water_profile_id`,
`target_water_profile_id`, `water_calculator`, `deleted_at`, `source`,
`conditioning_temperature`, `conditioning_duration`, `volumes_of_co2`,
`conditioning_volume`, `keg_volume`, `forced_carbonation_psi`,
`volume_per_bottle`, `priming_sugar_rate`, `number_of_bottles`,
`priming_sugar_ppg`, `is_priming_sugar_custom`, `is_calc_volsco2`, `name`,
`batch_number`, `batch_variant_name`, `parent_batch_id`,
`fg_source_fermentation_device_id`, `is_fg_autofilled`, `last_fg_autofilled_date`,
`fermentation_devices` (array of device IDs), `fermentation_steps`,
`fermentation_notifications`, `session_name`, `source_water_profile`,
`target_water_profile`, `recipe` (nested), `equipment_profile` (nested `{id, name}`
in list view).

The single-session **detail** endpoint additionally embeds a full `user` object
(including `api_token`, which the client strips before any `PUT`). The
`recipe.recipe_style` object supplies the style name via `sub_category_name`.

### Brew session status codes

| Code | Name          |
|------|---------------|
| `5`  | `planning`    |
| `10` | `brewing`     |
| `20` | `fermenting`  |
| `30` | `conditioning`|
| `35` | `serving`     |
| `40` | `completed`   |

### Fermentation step fields

| Field                | Source key           |
|----------------------|----------------------|
| `step_id`            | `id`                 |
| `name`               | `name`               |
| `temperature`        | `temperature`        |
| `duration`           | `time` (minutes)     |
| `order`              | `order`              |
| `time_unit_id`       | `time_unit_id`       |
| `is_ramp_step`       | `is_ramp_step`       |
| `finish_temperature` | `finish_temperature` |

### Equipment profile fields

| Field          | Source keys                        |
|----------------|------------------------------------|
| `profile_id`   | `id`                               |
| `name`         | `name`                             |
| `brand`        | `brand`, or `profile_brand.name`   |
| `batch_size`   | `batch_size`                       |
| `mash_volume`  | `mash_volume`                      |
| `boil_volume`  | `boil_volume`                      |
| `unit_type_id` | `unit_type_id`                     |

## Fermentation devices

### `GET /equipment/fermentation-devices`

List fermentation devices for the account. Returns a JSON array of device objects.

### Fermentation device fields

| Field                          | Source keys                     |
|--------------------------------|---------------------------------|
| `device_id`                    | `id`                            |
| `name`                         | `name`                          |
| `fermentation_device_type_id`  | `fermentation_device_type_id`   |
| `linked_brew_session_id`       | `brew_session_id`               |
| `linked_brew_session_name`     | `brew_session.session_name`     |
| `last_heard`                   | `last_heard`                    |
| `last_specific_gravity`        | `last_sg`                       |
| `last_temperature`             | `last_temperature`              |
| `is_controller_linked`         | `is_controller_linked`          |

The live API returned these additional fields, which the integration does not
use: `device_token`, `user_id`, `created_at`, `updated_at`, `particle_device_id`,
`unique_device_token`, `serial_no`, `data_updated_at`, `firmware_ver`,
`firmware_updated_at`, `source_fermentation_device_id`, and `esp_chip_id`.
It also returned a nested `brew_session` object with the same fields as a brew
session, except `user`.

### `fermentation_device_type_id` values _(verified live)_

| Value | Device                | Readings                                    |
|-------|-----------------------|---------------------------------------------|
| `10`  | Hydrometer / pill     | `temperature` **and** `specific_gravity`; populates `last_sg` / `last_temperature` |
| `30`  | Fermentation controller | `temperature` and `target_temperature` (no gravity); `is_controller_linked = true` |

### `GET /equipment/fermentation-devices/{device_id}/history`

Fetch historical readings for a device.

**Query parameters:**

| Parameter | Example      | Description                                        |
|-----------|--------------|----------------------------------------------------|
| `from`    | `2001-01-07` | Start date (`YYYY-MM-DD`). Defaults vary by caller |
| `format`  | `raw`        | Data format                                        |
| `metric`  | `true`       | Metric units (lower-cased boolean string)          |

The integration requests the last 90 days of `raw`, metric data.

**Parameter behaviour _(verified live)_:**

- `metric=true` returns Celsius. `metric=false` returns Fahrenheit. The same
  reading was `~28.8` and `83.8`, respectively. Gravity values did not change.
- The API accepted `raw`, `hourly`, `daily`, and `average` for `format`. All
  four returned the same number of points for the ranges tested, with no visible
  aggregation. Use `raw` as the default.

The response is either a JSON array of readings or an object with a `data`
array of readings. The live API returned a bare array.

### History point fields

The client converts each reading to a history point. It skips readings that
contain neither temperature nor specific gravity.

| Field              | Source keys                                                                                   |
|--------------------|-----------------------------------------------------------------------------------------------|
| `device_id`        | (the requested device)                                                                        |
| `brew_session_id`  | `brew_session_id`, `brewSessionId`, `batch_id`, `batchId`                                      |
| `timestamp`        | `timestamp`, `recorded_at`/`recordedAt`, `created_at`/`createdAt`, `date`, `datetime`, `time`, `last_heard` |
| `temperature`      | `temperature`, `temp`, `last_temperature`                                                     |
| `specific_gravity` | `specific_gravity`/`specificGravity`, `gravity`, `sg`, `last_sg`, `last_specific_gravity`     |

**Observed reading fields _(verified live)_:** `id`, `token`, `timestamp`, `local`
(local-time string), `recipe_name`, `brew_session_id`, `temperature`, `updated_at`,
`deleted_at`, plus **either** `specific_gravity` (pill / type `10`) **or**
`target_temperature` (controller / type `30`).

## Additional endpoints (undocumented, verified live)

Live probing found these endpoints. All require the `Authorization: Bearer <token>`
header. The integration does not use them yet unless noted.

### `GET /users/me`

Returns the authenticated user as a single object. Observed fields: `id`,
`first_name`, `last_name`, `name`, `email`, `role`, `type`, `region`,
`country_subdivision`, `city`, `geo_location`, `nickname`, `bio`, `brewery_name`,
`status`, `notifications`, `notify_whats_new`, `last_read_notifications`,
`brewing_101_chapter`, `brewing_skill_level_id`, `has_completed_onboarding`,
`email_verified_at`, `is_recipe_provider`, `beta`, `has_viewed_tour`,
`is_gcast_beta`, `grainkit_shop`, `image` (nested), `notification_messages`,
`last_seen_at`, `created_at`, `updated_at`, `deleted_at`, plus the secret
`api_token`, `email_uid`, `salt` fields.

### `GET /recipes`

Returns the account's recipes as a JSON array. Each item contains only `id`,
`name`, `description`, and `status` (for example, `current`). Use it to fill a
recipe picker without fetching full recipes.

### `GET /2/recipes`

Returns full recipes in the same Laravel pagination format as `/2/brew-sessions`.
The response includes `current_page`, `per_page` (about `10`), `next_page_url`,
and `data`. Pass the `page` query parameter to choose a page. Each item in `data`
is a full recipe object (see `GET /recipes/{recipe_id}`).

### `GET /recipes/{recipe_id}`

Returns the full recipe. The integration calls this endpoint if the embedded
recipe lacks required metrics or ingredients. It caches the result by recipe ID
for one snapshot refresh. Fields observed on the live API include:

- Core: `id`, `name`, `description`, `notes`, `image_url`, `batch_size`,
  `boil_size`, `boil_time`, `efficiency`, `og`, `fg`, `srm`, `ibu`, `bggu`,
  `abv`, `calories`, `losses`, `unit_type_id`, `recipe_type_id`, `style_id`,
  `bjcp_style_id`, `equipment_profile_id`, `source_water_profile_id`,
  `target_water_profile_id`, `hash`, `source`, `view_count`, `copy_count`,
  `brew_session_count`, `ranking_score`, `is_active`, `is_public`, `is_archived`,
  `is_searchable`, `is_bookmarked_by_user`, `is_liked_by_user`, `recipe_likes`,
  `recipe_dislikes`, `created_at`, `updated_at`, `deleted_at`.
- Nested ingredient lists: `fermentables[]` (`name`, `amount`, `ppg`, `lovibond`,
  `fermentable_usage_type_id`, `supplier`, `usage_type{id,name}`), `hops[]`
  (`name`, `amount`, `aa`, `time`, `ibu`, `order`, `hop_type_id`,
  `hop_usage_type_id`, `type{}`, `usage_type{}`), `yeasts[]` (`name`,
  `attenuation`, `amount`, `unit`, `product_code`), `adjuncts[]`, `mash_steps[]`
  (`name`, `temperature`, `time`, `order`), `fermentation_steps[]`.
- Nested objects: `recipe_style` (full BJCP style, see below), `equipment_profile`
  (full profile, including controller/hardware fields such as
  `equipment_profile_type_id`, `controller_type_id`, `cooling_method_id`, etc.),
  `type{id,name}`, `unit_type{id,name}`, `parent_recipe`, `media[]`.

### `GET /recipes/{recipe_id}/brew-sessions`

Returns a JSON **array** of brew-session stubs for a recipe. Observed fields per
item: `id`, `created_at`, `updated_at`, `deleted_at`. Combine the `id` with the
`recipe_id` to call the brew-session detail endpoint.

### `GET /recipe-styles`

Returns a large JSON **array** of style definitions (316 entries observed - the
full BJCP catalogue). Each style includes: `id` (e.g. `23D`), `class` (e.g.
`beer`), `category_id`, `category_name`, `sub_category_id`, `sub_category_name`,
`aroma`, `appearance`, `flavor`, `mouthfeel`, `impression`, `comments`,
`ingredients`, `examples`, the `*_low` / `*_high` ranges for `og`, `fg`, `ibu`,
`srm`, `abv`, `display_sub_category_id`, `extended_data`, `style_type` (e.g.
`bjcp_beer`), `created_at`, `updated_at`.

### `GET /unit-types`

Returns the unit systems as a JSON array _(verified live)_:

| `id` | `name`        |
|------|---------------|
| `10` | `Metric`      |
| `20` | `US Standard` |

### `GET /2/equipment`

Returns the user's brewing equipment profiles _(verified live)_ as
`{"rows": <count>, "data": [ ... ]}`. Each item has the equipment-profile
fields (volumes, losses, `batch_size`, `efficiency`, …) plus:

| Field | Meaning |
|---|---|
| `controller_type_id` | Controller type; `15` was observed for a G40 |
| `esp_chip_id` | Chip ID of the paired Wi-Fi controller, or `null`. A G40 reported a 24-hex-character ID, unlike the `prd-WFC-…` IDs of GF30 controllers |
| `particle_device_id` | Legacy Particle controller ID, `null` for a G40 |
| `deleted_at` | Set for deleted profiles; the integration ignores those |

| `system_equipment_profile_id` | ID in `/system-equipment-profiles`, e.g. `60` = Grainfather G40 |

The integration uses `esp_chip_id` for the read-only MQTT subscription
`devices/<esp_chip_id>/#` on demand, only for G40 profiles
(`system_equipment_profile_id` `60`).

### G40 MQTT messages _(observed)_

A G40 publishes on `devices/<esp_chip_id>/events` (about every 4–5 minutes in
the first capture, and within seconds after a command such as `VD…`) with four sections. Meanings marked ✓ were matched against
the Grainfather app or are arithmetically consistent; the rest are guesses.

| Field | Meaning | |
|---|---|---|
| `data.t` | Current temperature; always the mean of `t0` and `t1` | ✓ |
| `data.tT` | Target temperature (follows `T…` commands) | ✓ |
| `data.t0`, `data.t1` | The two temperature probes | ✓ |
| `data.hS` | Heating on/off (app showed *HEAT OFF* with `0`) | ✓ |
| `data.pS` | Pump on/off (app sends `P0`/`P1`) | likely |
| `data.cM` | Control mode, `1` temperature, `2` power (matches `L1`/`L2`) | ✓ |
| `data.hO` | Heating power in temperature mode | ✓ (app user) |
| `data.cP` | Power setting in power mode, % (set with `O<percent>`) | ✓ (app user) |
| `data.tS` | Timer type: `0` off, `1` timer (after `VT65`), `2` delayed heat (after `VD…`), `3` timer paused (after `Wpause`) | ✓ |
| `data.tST`, `data.tET` | Only present while a timer runs. Timer: start / end, epoch seconds; `tET − tST` = 3899 s for a 65-minute timer. Paused: `tST` keeps the start, `tET` is `0`, so the remaining time is not reported (the integration keeps it from the last running event). Delayed heat: `tST` is the scheduled heat start, `tET` the time it was set (so `tST > tET`) | ✓ |
| `data.tN` | Controller clock, epoch milliseconds (matches event time) | ✓ |
| `data.aB`, `pD`, `fM` | Unknown | |
| `session.sId` | Brew session ID the G40 runs (same as in `R…`), `0` idle | ✓ |
| `session.sS` | Stage and step: `<letter><index>`, same letters as the `X…` skip command. `A0` = prepare (heating strike water, `tT` = strike water temperature) right after the session start; `--` idle | ✓ for `A` |
| `session.iId` | `A2` while preparing, `--` idle. Probably the current screen/prompt (interaction) | guess |
| `session.bPM` | `0` idle, `1` with an active session | likely |
| `session.dS` | `0` in all captures | |
| `settings.u` | Units, `1` = Celsius | likely |
| `settings.bT` | Boil temperature (`100`) | likely |
| `settings.mTA`, `mBA`, `mDA` | Alerts enabled: manual timer finished, boil temperature reached, delayed heat triggered | likely |
| `settings.sA` | Session alerts enabled | ✓ (app user) |
| `settings.bS`, `oST` | Buzzer, temperature offset (calibration) | guesses |
| `metaData.v` | Firmware version | ✓ |
| `metaData.r` | Wi-Fi signal, dBm | ✓ |
| `metaData.s`, `ip`, `ma` | Wi-Fi SSID, IP and MAC address | ✓ |
| `metaData.cV` | Controller type, equals `controller_type_id` `15` | ✓ |
| `metaData.sT` | Counts down about 0.86 per second; possibly a subscription timer | |
| `metaData.o`, `oS` | Probably OTA available / status | |

The alert flags only say which alerts are enabled. The alerts themselves
(for example *Manual Timer Finished*) are not published over MQTT: when a
timer ended, the app showed its message without any new message on
`devices/<esp_chip_id>/#`. The app most likely raises them itself from the
event data (`tET` for the timer end, `t` against `tT` for temperatures).

Commands seen on `devices/<esp_chip_id>/command` from the app are plain text,
not JSON:

| Command | Meaning |
|---|---|
| `T26.00` | Set target temperature (°C, two decimals) |
| `L1` / `L2` | Control mode: temperature / power |
| `O10` | Power setting in power mode, 10 % (up to 100) |
| `H1` / `H0` | Heating on / off |
| `P1` / `P0` | Pump on / off |
| `VT65` | Start or edit the timer, 65 minutes |
| `VD1796204442` | Delayed heat: start heating at this time (epoch seconds). The app cancels it with `Wstop` (both its *Cancel* and *SET* buttons) |
| `Wpause` / `Wplay` / `Wstop` | Pause / resume / cancel the timer |
| `D` | Confirm (*SET* on the controller screen) |
| `K` | Cancel the current brew session |
| `XA` | Skip to the *prepare* stage |
| `XB1`, `XC0` | Skip to a step: `X<stage letter><step index>`. `B1` was sent for "skip to step"; the stage letters `B` and `C` are not identified yet |
| `R…` | Start a brew session (see below) |

#### Session start (`R…`) _(observed)_

When a brew session starts, the app sends the whole brew plan in one
comma-separated command (with a trailing comma), for example:

```text
R1448364,60,2,20.7,30.3,0,0,0,LIPA - 40L,0,3,60,10,5,67,78,60,5,1,71.91,0,0,0,75,100.0,0,1,100,
```

Matched against brew session `1448364` from `/api/2/brew-sessions` (recipe
`1011583` *LIPA - 40L*, mash profile *IPA/APA with mash out*):

| # | Value | Meaning | Source | |
|---|---|---|---|---|
| 1 | `1448364` | Brew session ID (not the recipe ID) | `id` | ✓ |
| 2 | `60` | Boil time, minutes | `boil_time` | ✓ |
| 3 | `2` | Number of mash steps | recipe `mash_steps` | likely |
| 4 | `20.7` | Mash (strike) water, L | `strike_water_volume` | ✓ |
| 5 | `30.3` | Sparge water, L | `sparge_water_volume` | ✓ |
| 6–8 | `0,0,0` | Flags, e.g. water additions / sparge / sparge heater reminder in the older Bluetooth protocol | (`no_sparge` false?) | guesses |
| 9 | `LIPA - 40L` | Recipe name (may contain commas) | recipe `name` | ✓ |
| 10 | `0` | Hop stand, minutes | recipe hops | guess |
| 11 | `3` | Number of boil additions | recipe hops | likely |
| 12… | `60,10,5` | Boil addition times, minutes before end of boil | recipe hops `time` | likely |
| next *n* | `67,78` | Mash step temperatures, °C | recipe `mash_steps[].temperature` | likely |
| next *n* | `60,5` | Mash step times, minutes | recipe `mash_steps[].time` | likely |
| +1 | `1` | Unknown | | |
| +2 | `71.91` | Strike water temperature (2 decimals; older sessions have `71.914…`) | `strike_water_temp` | ✓ |
| +3–5 | `0,0,0` | Unknown; possibly delayed heating (`delayed_heating_starts_at` was `null`) | | guesses |
| +6 | `75` | Sparge water temperature, °C | | guess |
| +7 | `100.0` | Boil temperature, °C (equals `settings.bT`) | | likely |
| +8, +9 | `0`, `1` | Unknown | | |
| +10 | `100` | Boil power, % | | guess |

The temperatures are listed first and then the times, unlike the older
Bluetooth protocol, which sent one `temperature,time` pair per step. The
earlier capture `R1448261,…` was identical apart from the session ID.
*Last App Command* decodes it as `start_session` with these fields under
`session`; the integration never sends `R…` itself.

To settle the guesses, start sessions that differ in one setting each (a
hop stand, *no sparge*, a delayed heat start, another sparge temperature or
boil power) and compare the commands.

The integration decodes these (*Last App Command* sensor). With the G40's
*Remote Control* switch on, the `grainfather.g40_command` service and the G40
card can send `T`, `P`, `H`, `L`, `O`, `VT`, `VD`, `W…` and `D`. The recipe command
(`R…`), stage skips (`X…`) and session cancel (`K`) are never sent.

### `GET /system-equipment-profiles`

Returns the catalog of predefined brewing systems as a JSON array
_(verified live, 66 entries)_. Items have the equipment-profile fields plus
`brand`, `brand_id`, `profile_brand`, `image` and `is_public`. A user's
equipment links to it through `system_equipment_profile_id`. Selected entries:

| `id` | `name` | `controller_type_id` |
|---|---|---|
| `60` | Grainfather G40 | `15` |
| `57` | Grainfather G70 | `15` |
| `66` | Grainfather G70v2 | `15` |
| `61` | Grainfather S40 | `40` |
| `1`, `59`, `64`, `65` | Grainfather G30 (Bluetooth / v3) | `20` |
| `3`, `4` | Grainfather G30 (Manual) | `30` |

Third-party systems use controller types `10` and `40`. The catalog is static,
so the integration fetches it once and caches it.

### Endpoints that returned `404`

These paths returned `404` in live testing:
`/user`, `/me`, `/account`, `/profile`,
`/brew-sessions`, `/2/brew-sessions/{id}`, `/equipment-profiles`,
`/equipment/equipment-profiles`, `/water-profiles`, `/inventory`, `/styles`,
`/notifications`, `/fermentation-devices` (without the `/equipment` prefix),
`/fermentation-device-types`, `/hops`, `/fermentables`, `/yeasts`, `/adjuncts`,
`/miscs`, `/units`, `/time-units`, `/conditions`, `/priming-sugars`,
`/dashboard`, `/countries`, `/regions`, `/brewing-skill-levels`. Reference data
for equipment profiles, water profiles, and ingredients appears to be embedded in
the recipe/brew-session payloads rather than exposed as standalone collections.

## Snapshot polling

On each poll, `GrainfatherApiClient.async_get_snapshot()` builds one snapshot:

1. Read all pages of brew sessions.
2. For each `fermenting` session (status `20`), fetch the full session to get its
   fermentation steps.
3. If an embedded recipe lacks required metrics or ingredients, fetch the full
   recipe once per recipe ID. Merge the details into the session.
4. List fermentation devices.
5. Fetch the last 90 days of history for each device. Index the readings by
   device ID and by linked brew session (batch) ID.

### Adaptive interval

The Grainfather cloud API is REST-only. It offers no WebSocket, MQTT, or webhook
channel to third parties. After each refresh, `GrainfatherDataUpdateCoordinator`
uses the snapshot to choose the next poll interval:

- **Active interval** (`active_scan_interval`, default 60 s): The coordinator uses
  it when a brew session has status `10` (brewing) or `20` (fermenting). It also
  uses it when a fermentation controller is `is_controller_linked` and its
  `last_heard` timestamp is within one hour.
- **Idle interval** (`scan_interval`, default 300 s): The coordinator uses it
  otherwise to reduce load on the Grainfather cloud and Home Assistant.
- **Post-action boost**: After a service call or a write to a number or select
  entity, the coordinator refreshes immediately. It keeps the active interval
  for 120 s to pick up the change and any follow-up from the device.

The coordinator limits both intervals to `MIN_SCAN_INTERVAL` (60 s) through
`MAX_SCAN_INTERVAL` (3600 s). The pure functions `snapshot_is_active` and
`compute_update_interval` make these choices in `custom_components/grainfather/polling.py`.
Unit tests cover both functions. The integration remains `iot_class: cloud_polling`.

## Service actions

[`custom_components/grainfather/services.yaml`](../custom_components/grainfather/services.yaml)
defines the Home Assistant service actions that call the write endpoints above:

| Service                                       | API operation                                                   |
|-----------------------------------------------|-----------------------------------------------------------------|
| `set_brew_session_status`                     | `PUT` brew session with new `status`                            |
| `set_fermentation_steps`                      | `PUT` brew session with a replacement `fermentation_steps` list |
| `set_fermentation_step_duration`              | `PUT` brew session, updating one step's fields                  |
| `clear_fermentation_step_finish_temperature`  | `PUT` brew session, clearing one step's finish temperature      |
| `adjust_current_step_temperature`             | `PUT` brew session, setting the active step temperature         |
| `adjust_current_step_duration`                | `PUT` brew session, setting the active step duration            |
| `advance_to_next_fermentation_step`           | `PUT` brew session, shortening the active step to elapsed time  |

The `status` field of `set_brew_session_status` accepts either a numeric status code
or one of the names: `planning`, `brewing`, `fermenting`, `conditioning`, `serving`,
`completed`.

## Errors

| Exception                        | Meaning                                             |
|----------------------------------|-----------------------------------------------------|
| `GrainfatherAuthenticationError` | Invalid credentials or an expired/rejected session. |
| `GrainfatherApiError`            | Any other failed request or API-level error.        |
