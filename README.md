# Home Assistant Grainfather Integration

Connect Home Assistant to the Grainfather cloud to see brew sessions, fermentation devices, and recipe images, and control brew sessions.

## Support

If you find this integration useful, you can support its development:

- [Buy Me a Beer](https://buymeacoffee.com/abapblog)

## Features

- Sign in with your Grainfather email and password.
- See batch details, gravity, style, recipe images, and batch variants.
- Track target ABV, IBU, color (SRM), calories, batch size, and boil time for each session.
- Track pre-boil gravity, conditioning temperature and duration, fermentation volume, and priming sugar.
- Read fermentables, hops, yeasts, and mash steps from the session's recipe sensor.
- Read history and dates such as `condition_date`, `fermentation_start_date`, and `created_at` from brew session attributes.
- Monitor device temperature and gravity. Fermentation controllers also report their target temperature.
- Change brew session status and fermentation steps with service actions.
- Use button and select helpers for common brew session actions.
- Use local integration branding on Home Assistant `2026.3+`.
- **Experimental:** live GF30 fermentation controller telemetry and target
  temperature control over the Grainfather MQTT broker, with GF30 cards.
- **Experimental:** live G40 brewing controller data and remote control over
  MQTT, with a G40 card.

> [!WARNING]
> The GF30 and G40 MQTT features and their cards are **experimental**. They
> use the undocumented MQTT protocol of the Grainfather app, decoded from live
> captures. Topics, fields and commands may be incomplete, wrong, or change
> without notice. Keep an eye on your equipment while you use them, and do not
> rely on them for unattended brewing.

## Installation

### HACS

1. Open HACS.
2. Add this repository as a custom repository of type `Integration` if it is not already listed.
3. Install `Grainfather`.
4. Restart Home Assistant.
5. Go to Settings > Devices & Services > Add Integration.
6. Search for `Grainfather` and enter your Grainfather credentials.

### Manual

1. Copy [custom_components/grainfather](custom_components/grainfather) into your Home Assistant `custom_components` directory.
2. Restart Home Assistant.
3. Add the `Grainfather` integration from Settings > Devices & Services.

## Exposed Data

The integration polls the Grainfather cloud API at an interval that depends on
session and device activity. See [Adaptive Polling](#adaptive-polling). It provides:

- Brew sessions
- Fermentation devices
- Fermentation history linked to devices and sessions
- Recipe images

The integration uses these API endpoints, among others:

- `/api/auth/login`
- `/api/2/brew-sessions`
- `/api/equipment/fermentation-devices`

See [docs/api.md](docs/api.md) for the full Grainfather cloud API reference.

### Historic Fermentation Statistics

When the integration loads, it imports Grainfather history into Home Assistant
Recorder as hourly external statistics. Each reload can repair the import.
The import covers active and completed batches regardless of the
`include_completed_sessions` option.

Each batch with measurements can produce these statistic IDs:

- `grainfather:<entry_id>_batch_<batch_id>_temperature` (`°C`)
- `grainfather:<entry_id>_batch_<batch_id>_specific_gravity` (`SG`)
- `grainfather:<entry_id>_batch_<batch_id>_plato` (`°P`)

`<entry_id>` is Home Assistant's slugged config-entry ID and `<batch_id>` is
the Grainfather brew-session ID. Use **Developer Tools → Statistics** to find
the exact IDs. Recorder stores the hourly mean, minimum, and maximum for
temperature, specific gravity, and Plato. The import uses the same one-decimal
SG-to-Plato conversion as the live sensors.

The brew session's **Batch Number** entity identifies the batch. Only an active
fermentation has `status` set to `fermenting` and `is_current_batch` set to `true`.
`fermentation_devices` lists the devices currently linked to the batch.
`fermentation_device_ids` preserves the device IDs reported by the API.
History graphs use three fixed attributes on this entity: `temperature_statistic_id`,
`specific_gravity_statistic_id`, and `plato_statistic_id`.

Fermentation-device sensors show live hardware readings: temperature, gravity,
Plato, and controller target temperature when available. A device linked to a
fermenting session also has an **Active Charge** sensor. Its state is the session
or recipe name. `brew_session_unique_id` identifies the Batch Number entity.
`brew_session_entity_id` gives its Home Assistant entity ID when available.
The sensor does not copy batch data. Several sessions can ferment at the same
time, each with its own Batch Number entity.

Use a `statistics-graph` card to chart a completed fermentation:

```yaml
type: statistics-graph
title: Batch fermentation
chart_type: line
period: hour
entities:
  - "grainfather:<entry_id>_batch_<batch_id>_temperature"
  - "grainfather:<entry_id>_batch_<batch_id>_plato"
```

Replace the example statistic IDs with the values returned by the Statistics
developer tool.

### Adaptive Polling

The Grainfather cloud API is REST-only. The integration varies how often it polls:

- It uses the **active interval** (default 60 s) while a session is **brewing**
  or **fermenting**, or when a linked fermentation controller has reported recently.
- Otherwise, it uses the **idle interval** (`scan_interval`, default 300 s) to
  reduce load on the Grainfather cloud and Home Assistant.
- After a service call or a write to a number or select entity, it refreshes
  immediately. It briefly keeps the active interval to pick up changes on the device.

Both intervals have a range of 60 to 3600 s. Set them under
**Settings > Devices & Services > Grainfather > Configure** using *Idle update interval*
and *Active update interval*. Home Assistant updates the entities when each poll completes.

### Brew Session & Recipe Sensors

Home Assistant represents each brew session as a device. Its sensor IDs follow
`sensor.grainfather_<session>_<key>`, for example `sensor.grainfather_batch_01_ibu`.
Home Assistant generates `<session>` from the device name. Find the exact IDs
under **Settings > Devices & Services > Grainfather** or search for `grainfather`
under **Developer Tools > States**.

Recipe metric sensors:

| Sensor key | Meaning | Unit |
| --- | --- | --- |
| `target_abv` | Recipe target ABV | `%vol` |
| `ibu` | Bitterness | `IBU` |
| `color_srm` | Beer color | `SRM` |
| `calories` | Estimated calories | `kcal` |
| `batch_size` | Recipe batch size | litres |
| `boil_time` | Boil time | minutes |

Extra brew-session sensors:

| Sensor key | Meaning | Unit |
| --- | --- | --- |
| `pre_boil_gravity` | Pre-boil gravity | (gravity) |
| `conditioning_temperature` | Conditioning temperature | °C |
| `conditioning_duration` | Conditioning duration | days |
| `ferment_volume` | Fermentation volume | litres |
| `priming_sugar` | Priming sugar amount, with `priming_sugar_type` / `priming_sugar_amount` attributes | (amount) |

A sensor reports `unknown` if the session or recipe does not provide the field.
For example, `target_abv` needs recipe data and the `conditioning_*` sensors need
the corresponding fields from the session.

### Recipe Ingredients (attributes)

Each brew session has a `recipe_info` sensor (`sensor.grainfather_<session>_recipe_info`).
Its state is the recipe name. Its attributes include:

- `abv`, `ibu`, `srm`, `og`, `fg`
- `fermentables`, `hops`, `yeasts`, `mash_steps` (ingredient lists, up to 30 items each)

A standard card shows only the count or name. To show the lists, use a Markdown
card with a Jinja template, as shown below. Check the sensor in
**Developer Tools > States** for the fields Grainfather supplies, such as `name`
and `amount`.

### Fermentation Controller Target Temperature

For a fermentation controller (`fermentation_device_type_id == 30`, or a device
with an ESP controller), the integration adds
`sensor.grainfather_<device>_target_temperature` (°C) alongside the
controller's temperature and gravity sensors. When live MQTT telemetry is
fresh, this sensor and the temperature sensor report the live values;
otherwise they fall back to the REST history.

### GF30 Live Controller (ESP/MQTT)

> [!NOTE]
> **Experimental.** GF30 live telemetry and target temperature control use the
> undocumented Grainfather MQTT protocol and may change or break without notice.

If the Grainfather API reports an ESP chip ID for a fermentation device, the
integration also connects to the Grainfather MQTT broker over TLS (port 8883)
and subscribes to that controller's telemetry. It adds per-device entities:

- Binary sensors: *Controller Online*, *Heating*, *Cooling*, *Control Active*,
  and diagnostics (*Managed Mode*, *Lower Temperature Alert Enabled*,
  *OTA Update Available*).
- Sensors: *Controller State* (`idle`, `heating`, `cooling`,
  `control_inactive`, `offline`, `mqtt_disconnected`, `telemetry_stale`,
  `unknown`), *Controller Hysteresis*, and diagnostics such as RSSI,
  firmware version, error and OTA codes.

The temperature and target sensors expose transport details as attributes,
for example `controller_transport`, `live_mqtt_connected`,
`live_mqtt_event_fresh` and `effective_temperature_source`
(`mqtt_live` or `rest_history`). Live data counts as fresh for 180 s.
REST polling keeps running, so the sensors still work when MQTT is unavailable.

### Brewing Equipment (G40) — experimental

> [!NOTE]
> **Experimental.** G40 MQTT support, decoded sensors, remote control and the
> G40 card are based on observed messages only.
> Field meanings and commands may be wrong or incomplete. Remote control sends
> real commands to the controller (including heating), so only use it while
> you can watch the equipment.

The integration reads your brewing equipment profiles from `/api/2/equipment`
and adds one **Brewing Equipment** device per profile, named after it:

- *Equipment Profile* sensor: the profile name, with every field from the API
  (volumes, losses, `controller_type_id`, `esp_chip_id`, …) as attributes.
- *Brewing System*: the system type from `/api/system-equipment-profiles`,
  linked through the profile's `system_equipment_profile_id` (for example
  `60` = *Grainfather G40*). It is also shown as the device's model ID.
- *Controller Chip ID* (diagnostic): the chip ID of the paired controller, if any.

For now, only a **Grainfather G40** profile (`system_equipment_profile_id`
`60`) with a chip ID gets a **Live MQTT** switch, **off by default**. Other
systems, including the G70, which uses the same controller type, get no MQTT
entities until they have been tested. While it is on, the integration subscribes to
`devices/<chip_id>/#` on the Grainfather broker with your account and only
reads: it never publishes anything to the controller. Two sensors show what
arrives:

- *MQTT Status*: `off`, `connecting`, `connected`, `subscribed` or `error`.
  Attributes hold the latest payload of up to 8 topics (each shortened to
  1500 characters), the message count and the last error.
- *MQTT Last Message*: the topic of the most recent message, with its payload
  as attributes.

Each message also fires a `grainfather_mqtt_message` event (`chip_id`,
`topic`, `payload`, plus `broker`, `qos`, `retain`, the raw command bytes as
`raw` and `from_home_assistant` for commands Home Assistant sent itself),
which you can watch under **Developer Tools > Events**.
From the latest `events` message the G40 also gets decoded, read-only entities:
*Current Temperature*, *Target Temperature*, *Temperature Probe 1/2*,
*Control Mode* (`temperature` / `power`), *Heating Power*, *Power Setting*,
*Timer Start*, *Timer End*, *Timer Duration*, *Timer Type* (`off` / `timer` /
`delayed_heat` / `paused`), *Delayed Heat Start*, the binary sensors *Heating*,
*Pump* and *Timer Active*, and diagnostics for boil temperature, firmware,
Wi-Fi signal and network. *Last App Command* shows the last command another
client (such as the app) sent, decoded in its attributes, for example
`T26.00` (target temperature), `L1` / `L2` (temperature / power mode), `O10`
(power 10 %), `H1` / `P1` (heating / pump on), `VT65` (65-minute timer) and
`Wpause` / `Wplay` / `Wstop`. The decoding comes
from live captures and is not official; see [docs/api.md](docs/api.md#g40-mqtt-messages-observed).
The controller may only publish while the Grainfather app is open.

*Controller Online* (diagnostic) turns off when the G40 publishes `false` on
its `status` topic, or when no event arrives for 10 minutes (events carry the
controller clock `tN`, so an old retained event does not count). While the
controller is offline, the decoded G40 entities are unavailable instead of
keeping the last values, and `grainfather.g40_command` is refused.

#### Controlling the G40

A G40 also gets a **Remote Control** switch, **off by default**. While it and
*Live MQTT* are on, `grainfather.g40_command` sends one command to the G40,
like the buttons in the Grainfather app:

| `action` | `value` | Command |
|---|---|---|
| `set_target_temperature` | 0–105 (°C) | `T66.50` |
| `pump_on` / `pump_off` | | `P1` / `P0` |
| `heat_on` / `heat_off` | | `H1` / `H0` |
| `set_control_mode` | `temperature` / `power` | `L1` / `L2` |
| `set_power` | 0–100 (%) | `O10` |
| `set_timer` | 1–999 (minutes) | `VT65` |
| `timer_pause` / `timer_resume` / `timer_cancel` | | `Wpause` / `Wplay` / `Wstop` (`timer_cancel` also cancels a delayed heat) |
| `set_delayed_heat` | Heat start: epoch seconds, ISO datetime or `HH:MM` (next occurrence, HA time zone); within 24 h | `VD1796204442` |
| `confirm` | | `D` (*SET*) |

```yaml
action: grainfather.g40_command
data:
  equipment_id: 110537
  action: set_target_temperature
  value: 66.5
```

Starting recipes, skipping stages and cancelling a session are not supported.
A command is sent once; the G40 confirms it only in its next event, which can
take a few minutes.

### G40 Card

> [!NOTE]
> **Experimental**, like the G40 MQTT support it uses. After **▲**/**▼** the
> card shows the new value right away and holds it for up to 15 s while the
> G40 catches up, because the controller can keep reporting the old value for
> a few events. If the G40 does not take the value, the card falls back to the
> reported one.

`custom:grainfather-g40-card` shows the G40 like the Grainfather app: current
and target temperature, timer countdown, heat bar, and the **PUMP**, **▲**,
**SET**, **▼** and **HEAT** buttons, plus control mode, timer and delayed heat
controls (pick a start time and press **Schedule** twice; *Cancel* sends
`Wstop`, like the app).
Below it shows the brew session with its mash steps and boil, but only when
the G40 itself reports that session (the `sId` in its events matches the brew
session ID); otherwise it shows that no session is linked. Then come the
device settings, alerts and Wi-Fi details. The card can turn *Live MQTT* on and
off and enable *Remote Control* for you; the buttons stay disabled until both are on.
When the G40 is offline (see *Controller Online*), the card shows
*G40 offline* with the time it was last seen and hides the last values.
Heating needs a second press on **HEAT** to turn on, and rapid ▲/▼ presses are
sent as one command.

![G40 card with current and target temperature, timer, controller buttons, linked brew session and device settings](docs/images/g40_card.png)

The current brew step is highlighted (▶, earlier steps ✓). The G40's own stage
data is not decoded yet, so the card estimates it: *Boil* when the controller
target is at boil temperature, otherwise the first mash step with the same
temperature as the target. Without a match nothing is highlighted.

Everything except the controller panel can be hidden in the visual editor:

| Option | Shows |
|---|---|
| `show_header` | Device name and Wi-Fi/MQTT status |
| `show_controls` | Control mode, timer and remote control buttons |
| `show_session` | Linked brew session and its steps |
| `show_settings` | Control mode, units, calibration, boil temperature, buzzer |
| `show_alerts` | Enabled controller alerts |
| `show_about` | Firmware, IP, MAC and Wi-Fi details |

```yaml
type: custom:grainfather-g40-card
device: <the Grainfather-G40 device>
show_settings: false
show_about: false
```

The settings and alerts labels other than control mode, units and boil
temperature are inferred from the app and may be wrong.

### Using the New Sensors

Show one brew session's metrics on an **Entities** card:

```yaml
type: entities
title: Batch 01 – Recipe & Metrics
entities:
  - sensor.grainfather_batch_01_target_abv
  - sensor.grainfather_batch_01_ibu
  - sensor.grainfather_batch_01_color_srm
  - sensor.grainfather_batch_01_calories
  - sensor.grainfather_batch_01_batch_size
  - sensor.grainfather_batch_01_boil_time
  - sensor.grainfather_batch_01_pre_boil_gravity
  - sensor.grainfather_batch_01_conditioning_temperature
  - sensor.grainfather_batch_01_conditioning_duration
  - sensor.grainfather_batch_01_ferment_volume
  - sensor.grainfather_batch_01_priming_sugar
```

Show a single metric as a **Gauge**:

```yaml
type: gauge
name: ABV
entity: sensor.grainfather_batch_01_target_abv
min: 0
max: 12
```

In a **Markdown** card, use `state_attr` to read the recipe ingredients:

```yaml
type: markdown
content: |
  ## {{ states('sensor.grainfather_batch_01_recipe_info') }}
  **ABV** {{ state_attr('sensor.grainfather_batch_01_recipe_info','abv') }} %
  **IBU** {{ state_attr('sensor.grainfather_batch_01_recipe_info','ibu') }}

  ### Hops
  {% for h in state_attr('sensor.grainfather_batch_01_recipe_info','hops') %}
  - {{ h.name }} {{ h.amount if h.amount is defined else '' }}
  {% endfor %}

  ### Fermentables
  {% for f in state_attr('sensor.grainfather_batch_01_recipe_info','fermentables') %}
  - {{ f.name }}
  {% endfor %}
```

Plot the controller target temperature next to its measured temperature with a
**history-graph**:

```yaml
type: history-graph
title: Fermentation Controller
hours_to_show: 48
entities:
  - sensor.grainfather_conical_temperature
  - sensor.grainfather_conical_target_temperature
```

Alert when the controller drifts away from its target temperature:

```yaml
alias: Fermentation temp drift alert
trigger:
  - platform: template
    value_template: >
      {{ (states('sensor.grainfather_conical_temperature') | float(0)
          - states('sensor.grainfather_conical_target_temperature') | float(0)) | abs > 1.5 }}
action:
  - service: notify.mobile_app_phone
    data:
      message: "Fermentation temp is off target!"
```

## Service Actions

The integration registers these service actions:

1. `grainfather.set_brew_session_status`
2. `grainfather.set_fermentation_steps`
3. `grainfather.set_fermentation_step_duration`
4. `grainfather.clear_fermentation_step_finish_temperature`
5. `grainfather.adjust_current_step_temperature`
6. `grainfather.adjust_current_step_duration`
7. `grainfather.advance_to_next_fermentation_step`
8. `grainfather.set_controller_target_temperature`

`grainfather.set_brew_session_status` accepts a `status` as either a numeric code or one of:

- `planning`
- `brewing`
- `fermenting`
- `conditioning`
- `serving`
- `completed`

`grainfather.set_controller_target_temperature` sets a GF30 target temperature
(0–40 °C) over MQTT. It requires `device_id`, `temperature` and `confirm: true`.
It succeeds only after the controller reports the new target in a fresh MQTT
event, and fails without retrying otherwise. It does not control heating,
cooling, control mode, or profiles. If you have more than one Grainfather
account and the device ID matches more than one, pass `entry_id`.

```yaml
action: grainfather.set_controller_target_temperature
data:
  device_id: 92245
  temperature: 18.0
  confirm: true
```

## Branding

This repository includes local branding assets in [custom_components/grainfather/brand](custom_components/grainfather/brand).

- Home Assistant uses `icon.png` where space is limited.
- It uses `logo.png` where it can show a wider image.

Home Assistant only uses local custom integration branding from `brand/` starting with version `2026.3`.

## Development

- [custom_components/grainfather](custom_components/grainfather) contains the integration source
- [tests](tests) contains API, config-flow, Home Assistant runtime, coordinator, control, and history-importer tests
- [pyproject.toml](pyproject.toml) contains local tooling configuration
- [docs/api.md](docs/api.md) documents the Grainfather cloud API used by the integration

CI tests on Python 3.13. The `dev` extra pins `pytest-homeassistant-custom-component`
to the last release that supports Python 3.13. That release uses Home Assistant Core 2026.2.3.

## Lovelace Cards

The repository includes several custom JavaScript cards in [custom_components/grainfather/www](custom_components/grainfather/www).

The integration registers the cards automatically; no dashboard resource entry
is needed. After updating the integration, restart Home Assistant and reload
the dashboard. Changed card files get new URLs, so you don't need to clear
the browser cache.

### Brew Collection Card

`grainfather-brew-collection-card.js` shows multiple brew sessions in a grid.
Set a fixed number of cards per row or let the grid fit the available width.
Choose a card layout, filter or group sessions by status, and hide duplicates
with the options below.

**Example configuration:**

```yaml
type: custom:grainfather-brew-collection-card
title: Active Brews
entities:
  - sensor.grainfather_batch_01_batch_number
  - sensor.grainfather_batch_02_batch_number
  - sensor.grainfather_batch_03_batch_number
card_type: brew-session-detailed
statuses: [fermenting, conditioning, serving]
deduplicate: false
group_by_status: true
```

**Configuration Options:**

- `title` (string): Display name for the collection
- `entities` (list): Grainfather `batch_number` sensors to show
- `card_type` (string): Choose `brew-session-detailed` (V2) or `brew-session-compact` (V3).
- `statuses` (list): Statuses to show (default: all available). Options: `fermenting`, `conditioning`, `serving`, `brewing`, `planning`, `completed`.
- `deduplicate` (boolean): Show one card per `batch_number` and session name pair
- `group_by_status` (boolean): Group sessions by status in separate sections
- `cards_per_row` (number): Fixed number of cards per row (`0` = auto-fit mode)
- `card_min_width` (number): Minimum card width in px used by auto-fit mode

### Brew Session Cards (Detailed & Compact)

Both cards show one brew session. Set `density_unit: default|sg|plato|brix`.
Choose `default` to use the integration-wide setting.

- Detailed card (V2) reads ingredients from the recipe sensor on the same Home
  Assistant brew-session device, even if you rename the sensor. Fermentable
  amounts below `1 kg` or `1 lb` show `g` or `oz`, respectively, when positive.
  Other amounts retain the recipe's `kg` or `lb` unit.
  Hop amounts show `g` for metric recipes or `oz` for imperial recipes.
  The card lists fermentation steps and shows durations such as `1d 7h`.
  It highlights the current step only while the session is `fermenting`.
  While fermenting, it charts the displayed batch's hourly temperature and
  gravity history from Recorder. The gravity chart follows `density_unit`.
- Compact card (V3) provides a denser summary layout for large dashboards.
- Both cards display target ABV to one decimal place and IBU as a whole number
  without changing the underlying sensor values.

### Fermentation Device Card

`grainfather-fermentation-device-card.js` shows live device readings and controls
for the active brew session.

- The card shows changes to step temperature and duration immediately.
- It groups rapid adjustments before sending them.
- It sends absolute values to reduce conflicts between dashboards.
- Linked recipe name in the card title
- Optional fermentation steps list (`show_fermentation_steps`)
- Optional temperature, duration, and next-step control panel (`show_controls`)
- Temperature and gravity history graphs are on by default. Set `show_graphs: false`
  to hide them. The gravity graph uses the same `density_unit` as the live reading.
  You can override the integration default on the card.
- Current-step highlighting only when status is `fermenting`

The graphs use the fixed Recorder statistic IDs from the linked brew session's
Batch Number entity, rather than live sensor history. The graphs clear when you
unlink the device or the session stops fermenting.

### On Tap Blackboard Card

`grainfather-on-tap-card.js` shows beers with `status = serving` on a pub-style
blackboard. If a batch has more than one variant, the card shows only the first.

- Shows only the batch number, style, ABV, and original gravity.
- Supports `density_unit: default|sg|plato|brix`, as do both Brew Session cards.
  The On Tap card also accepts `density_unit: none` to show only the ABV, without the gravity value.
- `font: chalkboard|kalam|system` (default `chalkboard`) sets the card font. `chalkboard` uses
  Chalkduster when the device has it and otherwise the bundled Kalam font. `kalam` always uses
  Kalam and `system` uses the Home Assistant font. Kalam is licensed under the SIL Open Font
  License; see `custom_components/grainfather/www/fonts/OFL.txt`.
- `tap_to_set_status: true` (default `false`) makes each beer name tappable. A picker lists the statuses
  (planning, brewing, fermenting, conditioning, serving, completed) and calls
  `grainfather.set_brew_session_status` for that session, which updates the status on your Grainfather account.
- `show_batch_number: true` (default `false`) keeps the batch number (e.g. `#58`) in each beer name; when off, any `#number` in the name is removed.
- On narrow screens, ABV and gravity move to a second line so beer names stay visible.

```yaml
type: custom:grainfather-on-tap-card
max_items: 12
density_unit: sg
```

### GF30 Control and Overview Cards

> [!NOTE]
> **Experimental**, like the GF30 live controller support they use.

`grainfather-gf30-control-card.js` contains two cards, each with a visual editor:

- `custom:grainfather-gf30-control-card` shows one GF30 controller: current
  and target temperature, heating/cooling/control state, MQTT freshness, and a
  supervised target-temperature control. A change needs a deliberate confirm
  step and calls `grainfather.set_controller_target_temperature`. The control
  is disabled when telemetry is stale or the device mapping is ambiguous.
- `custom:grainfather-gf30-overview-card` lists every ESP-connected GF30 as a
  tile. Select a tile to open its control panel.

The cards find controllers through entity attributes and the device registry,
not through entity names.

```yaml
type: custom:grainfather-gf30-overview-card
```

## Example Dashboard

[dashboard.yaml](dashboard.yaml) requires **Home Assistant 2026.11 or newer**
for its native [automatic section](https://www.home-assistant.io/dashboards/sections/#adding-an-automatic-section).
This requirement applies to the example, not the integration itself.

1. Set up the Grainfather integration and install
   [Auto Entities](https://github.com/thomasloven/lovelace-auto-entities) from
   **Settings > Marketplace** for the dynamic history and metrics cards. The
   example no longer requires Auto Sections Strategy or Device Card.
2. Create a Home Assistant label named **Grainfather Fermentation** and
   [apply it](https://www.home-assistant.io/docs/organizing/labels/#applying-labels)
   to the Grainfather fermentation hardware, not the brew-session devices.
   If you use a different label ID, set `target.label_id` in the **Active
   Fermentations** view to match. Label new hardware to include it in this view.
3. Create a dashboard under **Settings > Dashboards**. Open it, enter edit
   mode, and paste the example into the **Raw configuration editor**. Before
   saving, replace `sensor.grainfather_batch_01_recipe_info` with the recipe
   sensor you want the **Recipe Ingredients** card to show.
   The card rounds recipe figures and shows units without changing sensor values.

The **Brew Sessions** view discovers batches automatically, excludes completed
ones, and sorts the rest by batch number, newest first. To migrate an existing
dashboard, back up its raw configuration and replace the old Brew Sessions and
Active Fermentations views with the corresponding views from the example.

## Dashboard UI Overview

### Card Picker

Shows all custom Grainfather cards available in Lovelace.

![Card picker showing available Grainfather custom cards](docs/images/additional_cards.png)

### On Tap Blackboard

Shows serving and coming-soon beers using the blackboard layout.

![On Tap blackboard card with serving and coming soon sections](docs/images/on_tap_card.png)

### Brew Sessions With Compact Card

Shows active sessions with the compact brew session layout.

![Brew sessions dashboard using the compact card layout](docs/images/brew_session_with_compact_card.png)

### Active Fermentations

The example dashboard shows native Home Assistant tiles for labeled fermentation
devices and seven days of history.

![Native fermentation device tiles and seven-day history with example data](docs/images/fermentation_devices_cards.png)

### Brew Session Detailed Card

The detailed batch card shows recipe metrics, ingredients, and fermentation
steps. Temperature and gravity charts appear only while the batch is fermenting.

![Detailed batch card with example temperature and gravity curves](docs/images/brew_sessions_collection_with_detailed_card.png)

### Recipe Ingredients

The **Recipe & Metrics** view shows rounded values and units in the recipe
ingredient list.

![Example recipe with rounded metrics and ingredient amounts in kg and g](docs/images/recipe_metrics.png)

### G40 Card (experimental)

The [G40 card](#g40-card) mirrors the G40 controller and shows the linked
brew session and device settings.

![G40 card with current and target temperature, timer, controller buttons, linked brew session and device settings](docs/images/g40_card.png)

## Current Limitations

- Grainfather does not publish API documentation. Some assumptions about the
  payload come from observed responses.
- The REST API offers no push channel to third parties. The integration uses
  [adaptive polling](#adaptive-polling) for REST data. Live GF30 telemetry uses
  the same MQTT broker as the Grainfather app (`cloud_push`); this protocol is
  undocumented and may change. Older Particle-based controllers have no live
  telemetry.
- GF30 and G40 MQTT support, including G40 remote control and the GF30 and G40
  cards, is **experimental**. Only the Grainfather G40 profile gets G40 MQTT
  entities. Other brewing systems, such as the G70, are not supported yet.

## Roadmap

1. Add tests that use captured API responses as fixtures.
2. Add entities as more Grainfather API fields and workflows are confirmed.

## Changelog

### 0.1.11

**GF30 live controller (ESP/MQTT)** — ported from the fork by
[Jocke1970](https://github.com/Jocke1970/grainfather_integration)
(tag `v2026.11.0b3`).

- ESP controller discovery through the REST API and a read-only MQTT/TLS
  telemetry subscription per account, with reconnect and keepalive.
- Live temperature and target temperature, with REST fallback when the
  telemetry is stale.
- New binary sensor platform and live controller sensors (see
  [GF30 Live Controller](#gf30-live-controller-esp-mqtt)).
- New `grainfather.set_controller_target_temperature` service with explicit
  confirmation and fresh MQTT read-back.
- New GF30 control and overview cards. Their texts are in the integration
  translations (`en`, `de`, `pl`, `sv`).
- Partial Swedish translation (`sv.json`); missing texts fall back to English.
- `iot_class` changed to `cloud_push`.
- Experimental [brewing equipment](#brewing-equipment-g40--experimental)
  discovery from `/api/2/equipment`, with an on-demand MQTT subscription for
  a G40, decoded G40 sensors, the `grainfather.g40_command` service behind an
  off-by-default *Remote Control* switch, and the new G40 card.
- Entity IDs are always generated from the English entity names, regardless
  of the Home Assistant language; display names stay translated. Entity IDs
  generated in another language (for example `..._numer_warki`) are renamed
  to English on startup, even if the server language has since been switched
  to English, unless you renamed them yourself.
- Fermentation devices link to their brew session with `via_device_id` on
  newer Home Assistant versions, which no longer accept `via_device`.
- The Fermentation Device card shows batch details (stage, steps, controls,
  graphs) only when the device's *Active Charge* sensor has a value. Devices
  with no fermenting batch show "No active session". *Active Charge* now also
  covers controllers that are linked only through the session's device list.
- G40 offline handling: a new *Controller Online* binary sensor; decoded G40
  entities turn unavailable and the G40 card shows *G40 offline* instead of
  the last values when the controller reports `status` false or sends no
  event for 10 minutes. Commands are refused while it is offline. The G40
  card can now also turn *Live MQTT* off.
- The G40 card's `sA` alert is labelled *Session Alerts* (it was wrongly
  shown as *Sparge Alert*).
- G40 delayed heat: new *Timer Type* and *Delayed Heat Start* sensors, the
  app's `VD…` command is decoded, and the G40 card counts down to the heat
  start with a *Cancel* button (`Wstop`, as the app sends). *Timer Active* and the timer sensors now
  only cover the normal timer.
- G40 delayed heat can be scheduled: new `set_delayed_heat` action for
  `grainfather.g40_command` and a *Delayed heat* row on the G40 card (two
  presses on *Schedule*, like **HEAT**).
- *Last App Command* decodes the app's `R…` brew session start (session ID,
  volumes, boil additions, mash steps, strike temperature); see
  [docs/api.md](docs/api.md#session-start-r-observed).
- New G40 sensors from the event's session section: *Brew Session ID*,
  *Stage* (`prepare`, other stages as their raw letter), *Stage Step* and
  *Interaction Code* (diagnostic). The G40 card shows *Prepare* with the
  strike water target while the G40 is in that stage.
- The G40 card shows the active session (name, recipe and `#ID`) at the top
  while the G40 reports one (`sId` not 0).
- A paused G40 timer (`tS` 3) keeps its remaining time on the card (shown in
  amber, with *Resume* / *Cancel*) instead of blanking it; *Timer Type*
  reports `paused` and *MQTT Status* has a `timer_paused_remaining` attribute.
  The timer is kept over a Home Assistant restart (in the *Live MQTT*
  switch's restore data), so a timer paused across a restart still shows.
- G40 commands go through the primary broker `mqtt.grainfather.com`: the G40
  does not receive commands published on the fallback `mqtt2`. On the
  fallback broker a command is refused and the integration reconnects to the
  primary right away (and retries it every 5 minutes). *MQTT Status* shows
  why the primary was skipped in `primary_broker_error`.

### 0.1.10

**Translations**

- Added a Polish translation (`pl.json`) for configuration, options, and
  entity names.
- Moved all Lovelace card labels, editor fields, helper texts, and messages
  into the integration translations (`en`, `de`, `pl`). Cards load them in the
  Home Assistant user language and fall back to English.
- Replaced the separate per-card string lists in the compact, On Tap, and
  fermentation device cards. Polish card texts now use correct diacritics.
- Status badges, status group headers, and status filters show translated
  status names.
- The Brew Collection card shows a translated default title when no title is
  set, and its session count reads `Sessions: N`.
- Fixed the "Comming Soon" typo in the On Tap card ("Coming Soon").

**Brew Session Detailed card**

- Hop rows show IBU and alpha acid (`% AA`) next to the hop weight.
- Fermentable rows show color in SRM, converted from the recipe Lovibond
  value.

**Fermentation devices**

- A fermentation controller such as the GF30 is now linked to the active brew
  session through the session `fermentation_devices` list, even when the API
  reports no `brew_session_id` for the controller.
- When the controller has no gravity reading, it uses the gravity of another
  device on the same session, such as a RAPT Pill.
- The fermentation device card shows the session, stages, and gravity for the
  controller, matching the hydrometer card.

### Merge of the realholgi fork

Pull request [#3](https://github.com/fidley/grainfather_hacs/pull/3) merged
the fork by [realholgi](https://github.com/realholgi) (Holger Eiboeck) into
this repository. It brought the 0.1.5–0.1.9 work, including:

- Recipe metric, brew-session, and Plato gravity sensors, plus recipe
  ingredients as attributes.
- Fermentation controller target-temperature sensor.
- Adaptive polling with a short boost after changes.
- Historic fermentation statistics and batch history charts during
  fermentation.
- German translation.
- Unit and rounding fixes on the brew session cards, and cache busting for
  card assets.
- Hardened CI workflows, wider test coverage, API documentation, and refreshed
  README screenshots.
