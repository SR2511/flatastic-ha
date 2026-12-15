# Flatastic for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/SR2511/flatastic-ha/actions/workflows/validate.yml/badge.svg)](https://github.com/SR2511/flatastic-ha/actions/workflows/validate.yml)
[![Tests](https://github.com/SR2511/flatastic-ha/actions/workflows/tests.yml/badge.svg)](https://github.com/SR2511/flatastic-ha/actions/workflows/tests.yml)

Brings [Flatastic](https://www.flatastic-app.com/) chores, flatmates, points and the shopping list
into Home Assistant. You can also enable expense entities, remind people, record chore completions
and post on the WG board.

Flatastic delivers chore reminders to the assigned flatmate and shows board posts on the shared WG board.

> **Unofficial.** Flatastic has no public API. This integration uses the endpoints of the
> Flatastic web app. Changes to those endpoints can disrupt this independent integration.
> Every action runs **as the account whose API key you enter**.

UI and messages are in English and German.

## Installation

Requires Home Assistant **2025.8.0** or later. Set up a new Flatastic config entry for this fork.

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=SR2511&repository=flatastic-ha&category=integration)

1. Click the button above, or in HACS open **⋮ → Custom repositories**, add
   `https://github.com/SR2511/flatastic-ha` with type **Integration**. Then install **Flatastic**.
2. Restart Home Assistant.
3. Add the integration, then enter your API key:

   [![Open your Home Assistant instance and start setting up Flatastic.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=flatastic)

   Or go to **Settings → Devices & services → Add integration → Flatastic**.

HACS installs `custom_components/flatastic` from the selected version's tagged source. For a
manual install, copy that directory into `config/custom_components/` and restart.

### Getting the API key

1. Sign in to the [Flatastic web app](https://www.flatastic-app.com/webapp/).
2. Open your browser's developer tools, go to the **Network** tab and click around in the app.
3. Pick any request to `api.flatastic-app.com` and copy the value of the **`x-api-key`**
   request header.

If your key stops working, Home Assistant asks for a new one (re-authentication). The replacement
must belong to the same flat. If Flatastic rejects the client version during setup or
re-authentication, copy `x-client-version` from the same web request and enter it when prompted.

## Entities

One device per flat. The examples in this README use made-up flatmates **Alex** and **Sam** and a
chore **"Staubsaugen"**; your entity names follow your own flat. For that example you get:

| Entity | What it is | Default |
|---|---|---|
| `sensor.<flat>_staubsaugen` | Chore state: `overdue` / `upcoming` / `if_needed` / `unscheduled`. Attributes include `chore_id`, `assigned_person`, `assigned_person_id`, `due_date`, `last_done`, `last_scheduled_occurrence`, `periodicity_days`, and `points` | on |
| `sensor.<flat>_alex` | Number of overdue chores assigned to Alex. Attributes: `user_id`, `chore_points`, `assigned_chores`, `person_entity`, `home`, … | on |
| `sensor.<flat>_alex_points` | Alex's chore points, with long-term statistics (for fairness graphs) | on |
| `sensor.<flat>_alex_balance` | Alex's expense balance (monetary, e.g. EUR) | **off** |
| `sensor.<flat>_settlement` | Number of open transfers; attribute `transfers` lists who pays whom | **off** |
| `todo.<flat>_shopping_list` | Add an item with its amount in the description, tick or untick it, or delete it | on |
| `todo.<flat>_alex_chores` | Chores assigned to Alex. The item description shows the assignee. Ticking one records a completion with Alex as the requested actor | **off** |
| `event.<flat>_chore_completed` | Fires when a chore gets done, whether in the app or from Home Assistant | on |
| `calendar.<flat>_chore_schedule` | All-day events for chores with known due dates | on |
| `notify.<flat>_wg_board` | Posts a shout on the WG board | on |

Financial data is exposed through the dedicated balance and settlement entities, disabled by
default. To opt in, enable those entities individually in their settings. A chore's due date
is available once Flatastic provides enough information to determine it.

New chores and flatmates appear automatically. Entity IDs follow your device name, and you can
rename them as usual.

### Completion event

`event.<flat>_chore_completed` has the event type `completed` with these attributes:

| Attribute | Example |
|---|---|
| `chore`, `chore_id` | `Staubsaugen`, `123456` |
| `completed_by`, `completed_by_id` | `Sam`, `2`, when Flatastic confirms who completed it |
| `points` | `2`, when available |
| `done_at` | Actual check-off time as an ISO timestamp when available |
| `scheduled_for` | Flatastic's scheduling timestamp for the completed occurrence, when available |
| `source` | `home_assistant` for verified Home Assistant check-offs, `history` for confirmed history matches, or `unknown` when the actor cannot be verified |

On chore sensors, `last_done` is the latest known actual completion time. It is empty until a
verified Home Assistant check-off or a matching Flatastic history entry supplies the time.
`last_scheduled_occurrence` exposes Flatastic's schedule marker, which may be the previous due date
for a recurring chore. Due dates still follow the Flatastic schedule.

The event detects completion on the next successful chore poll. Unknown attribution leaves
the actor fields empty.

## Actions

Both actions accept chore sensor targets. A raw `chore_id` must resolve to one loaded chore
with a registered sensor. When a Home Assistant user calls either action, Home Assistant's
entity control permissions apply to every selected chore.

### `flatastic.remind_chore`

Sends Flatastic's own reminder push to whoever the chore is assigned to.

```yaml
action: flatastic.remind_chore
target:
  entity_id: sensor.wg_staubsaugen
```

The integration enforces a **cooldown per chore** (default 30 min, set in the options). It
applies to every caller, whether a dashboard, an automation or a second tablet. A call during
the cooldown fails with a readable error, e.g. *"Staubsaugen was reminded recently. Try again
in 12 min"*.

### `flatastic.complete_chore`

Records a chore completion. `completed_by` accepts a Flatastic user ID, a unique first name, a
flatmate sensor or a mapped `person.*`. It defaults to the assignee. The integration checks the
current assignment before writing and leaves the next assignment to Flatastic. Use the user's ID
if two flatmates have the same first name.

```yaml
action: flatastic.complete_chore
target:
  entity_id: sensor.wg_staubsaugen
data:
  completed_by: Sam
```

### Posting to the WG board

The action publishes a message to the shared board. Flatastic controls any push notifications for the post.

```yaml
action: notify.send_message
target:
  entity_id: notify.wg_wg_board
data:
  title: Waschmaschine
  message: ist fertig
```

### Shopping list

Set the amount in the description when adding an item. For existing items, Home Assistant
supports changing the purchased status and deleting the item. Removing completed items deletes
the exact IDs passed by Home Assistant, individually.

## Options

**Settings → Devices & services → Flatastic → Configure**

| Option | Default | |
|---|---|---|
| Polling interval for chores and shopping list | 3 min | Core data is polled in parallel |
| Polling interval for expenses | 30 min | Expenses rarely change |
| Reminder cooldown per chore | 30 min | 0 turns it off |
| Client version header | `2.3.20` | See [Troubleshooting](#troubleshooting) |
| Flatmates and people | – | Link a flatmate's stable ID to a `person.*`. The flatmate sensor then exposes `person_entity` and `home`. Existing links are kept if the roster is unavailable |

## Automation ideas

Flatastic already sends its own scheduled reminders, so Home Assistant shouldn't duplicate them.
Use it for the things the app can't do.

The entity IDs, names and persons below (`sensor.wg_kuche_putzen`, Alex, Sam, `person.sam`)
are examples. Replace them with the ones from your own flat.

**Remind someone when they get home and a chore is 2+ days overdue** (needs the person mapping):

```yaml
triggers:
  - trigger: state
    entity_id: person.sam
    to: home
conditions:
  - condition: template
    value_template: >
      {{ is_state('sensor.wg_kuche_putzen', 'overdue')
         and state_attr('sensor.wg_kuche_putzen', 'assigned_person') == 'Sam'
         and (now() - as_datetime(state_attr('sensor.wg_kuche_putzen', 'due_date'), now())).days >= 2 }}
actions:
  - action: flatastic.remind_chore
    target:
      entity_id: sensor.wg_kuche_putzen
```

**Dishwasher finished → remind whoever has "Spülmaschine ausräumen"**:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.dishwasher_power
    below: 3
    for: "00:05:00"
actions:
  - action: flatastic.remind_chore
    target:
      entity_id: sensor.wg_spulmaschine_ausraumen
```

**Thank people on the tablet or log completions** with `event.<flat>_chore_completed`:

```yaml
triggers:
  - trigger: state
    entity_id: event.wg_chore_completed
    not_from: unavailable
actions:
  - action: logbook.log
    data:
      name: WG
      message: >
        {{ trigger.to_state.attributes.completed_by or 'Jemand' }} hat
        {{ trigger.to_state.attributes.chore }} erledigt
        {% if trigger.to_state.attributes.points is not none %}
          (+{{ trigger.to_state.attributes.points }})
        {% endif %}
```

**Calendar trigger, the evening before a chore is due**:

```yaml
triggers:
  - trigger: calendar
    event: start
    entity_id: calendar.wg_chore_schedule
    offset: "-04:00:00"
```

## Release verification

Flatastic's API is unofficial. Local tests use simulated responses to check what the integration
sends and how it responds. Before publishing, verify these operations in a disposable flat or
with the agreement of everyone affected.

| Operation | Live behavior to confirm |
|---|---|
| Remind a chore | Flatastic delivers the reminder to the assignee |
| Complete a chore | Flatastic advances its own rotation and credits the correct account for both assignee and explicitly attributed completions |
| Post a shout | The message appears once on the shared board |
| Add, tick, untick and delete shopping items | The amount appears when creating items, status changes take effect, and deletion affects only the selected items |

Confirm the live behavior and pass tag validation before publishing a GitHub release. The tag
workflow verifies the version against the manifest. Home Assistant 2025.8.0
and 2026.10.4 use pinned pytest harnesses in CI. The current stable release, 2026.12.2, runs a
separate setup and unload smoke test because the newest published pytest harness pins 2026.10.4.

## Troubleshooting

- **Repair "Flatastic rejects the client"**: Flatastic refused the `x-client-version` header.
  Copy the current value from the web app's network requests into the options. You don't need
  to wait for a new release.
- **Unavailable entities**: A failing or stale feed affects its dependent entities. Finance
  feeds refresh independently of chores and the shopping list.
- **Diagnostics**: *Download diagnostics* on the integration for feed health, timestamps,
  field types, and record counts.
- **Request handling**: Flatastic requests refuse redirects. The integration attempts each write
  once. After an uncertain response, check the current Flatastic state before retrying.
- **Debug logging**:
  ```yaml
  logger:
    logs:
      custom_components.flatastic: debug
  ```
- Rate limits are unknown, so keep polling at 3 minutes or more.

## Deutsch

Die Integration holt Putzplan, Mitbewohner, Punkte und die Einkaufsliste aus Flatastic in Home
Assistant. Salden und Ausgleichszahlungen kannst du bei Bedarf als Entitäten aktivieren.
Du kannst Aufgaben abhaken, Erinnerungen senden und auf die WG-Pinnwand schreiben.
Oberfläche und Meldungen gibt es auf Deutsch. Erinnerungen und Pinnwand-Einträge laufen über
Flatastic.

## Credits

Based on [avidoni/hass-flatastic](https://github.com/avidoni/hass-flatastic), which drew on
[MMM-flatastic](https://github.com/joschi27/MMM-flatastic). MIT licensed.
