# Cadence

Cadence gives a building a daily storyline. The day is split into **chapters** (Coffee Bar,
Breakfast, Daytime, Daytime Meal, Default Evening, Late Night Crowd, Nightlight…). Each chapter has
**variants** picked by what is happening outside — sunny, cloudy or dark from a lux sensor and the
sun's elevation, motion, whether the building is asleep, whether the day is occupied. A variant
activates one or more **Cadence Scenes**, and each Cadence Scene fires RA2 phantom-button scenes,
native Home Assistant scenes (WiZ bulbs and the like) and music actions (Bose CSP zone fades, mute,
source, SpotifyPlus playlists, Sonos players).

Cadence only drives the building while **auto mode** is active: a weekly schedule, an external
Home Assistant entity (a template `binary_sensor` you define), or either of them.

When someone presses a real keypad button, Cadence notices the RA2 LED switches change and **holds**
— it stops re-asserting the schedule until the next chapter begins.

## Installation

1. **Settings → Add-ons → Add-on store → ⋮ → Repositories**, add
   `https://github.com/bwilky/cadence`.
2. Install **Cadence**. Prebuilt images are pulled for aarch64 and amd64.
3. In the add-on **Configuration** tab leave **Dry run** on for now, then **Start**.
4. Open **Cadence** from the sidebar (ingress). Go to **Settings → Starter configurations** and
   import a seed, or build scenes, a template and rules by hand.
5. Watch the **Activity** tab for a day: every chapter change is logged with the exact service
   calls it *would* make. When it reads right, turn **Dry run** off in the add-on configuration
   (and in Cadence's own Settings → Safety) to go live.

## Add-on options

| Option | Meaning |
| --- | --- |
| `dry_run` | Log actions instead of calling Home Assistant services. A hard guard: Cadence's own Settings cannot override it. |
| `log_level` | Backend log verbosity. |
| `external_url` | Public URL that reaches the exposed port, e.g. `https://cadence.example.com`. Enables the Google-login planner. |
| `google_client_id` / `google_client_secret` | OAuth client from Google Cloud Console. Authorised redirect URI: `<external_url>/auth/google/callback`. |
| `allowed_emails` | Google accounts allowed to sign in on the external URL. Everyone else is refused after sign-in. |
| `session_secret` | Signs login cookies; generated and stored on first start if empty. |

Ingress (the sidebar panel) never needs any of the Google options — Home Assistant has already
signed the user in. To use the external URL, also enable the **8099/tcp** port in the Network
section and put a reverse proxy with TLS in front of it.

## Concepts

### Cadence Scenes

A Cadence Scene is a named look. It contains:

- **Home Assistant scenes** — anything from `scene.*`. For RA2 phantom buttons choose the keypad
  **LED switch** (`switch.kp_…`) that lights when that scene is active. Cadence uses it to see when
  a 30-minute fade has finished and to detect hands-on changes. See *Slow fades for Lutron scenes*
  below for how the fade itself is done.
- **Music actions** — fade a player's volume over N minutes, set volume, mute/unmute, select a
  source, start a playlist URI, play/pause/stop, or any custom `media_player`-style service.
- **Extra service calls** — anything else.

Use **Test now** in the scene editor to fire it immediately (dry run respected).

### Chapters and variants

A chapter starts:

- at a **clock time**,
- relative to the **sun** (sunrise, sunset, civil dawn/dusk, or a sun elevation such as −5° while
  setting) with an offset and a fallback time,
- when a **sensor** changes — any `binary_sensor`, group or `input_boolean` reaching on or off —
  with a *hard start* time it will not wait past and an *earliest* time before which the sensor is
  ignored ("06:45, or from 06:00 if the coffee bar shows motion"),
- when **motion** is seen or the building **falls asleep**: presets of the sensor start that use the
  global motion / asleep entities.

Both sensor starts and holds can point at a single entity or at a **sensor group**: a named set of
binary sensors defined under **Settings → Sensor groups**, on when *any* member is on or when *all*
are, as you choose. Groups are edited there, not in the planner, so the same "Lounge & dining
occupied" group can drive several chapters and be tuned in one place. The Barnabas seed ships three
examples (coffee bar area, lounge & dining occupied, common floor).

A chapter can also **hold**: while a sensor is on (or off) the chapter stays active and the
following chapters wait, until the sensor clears or a hard end time passes. A hard end earlier than
the chapter's start means the next morning, so *Late Night Crowd, hold while the lounge occupancy
group is on, hard end 01:30* runs past midnight and the next day's Nightlight waits for it. The
planner draws the previous day's chapter continuing into the early hours ("← Late Night Crowd").

Cadence only changes what a chapter explicitly says. If Coffee Bar starts a playlist and Breakfast's
scenes carry no music actions, Breakfast changes the lights and leaves the music exactly as it is.

Variants are checked top to bottom; the first whose conditions match wins. A variant with no
conditions is the fallback. Conditions: sky ∈ {sunny, cloudy, dark}, light/dark, motion/quiet,
occupied/vacant, asleep/awake.

If **Switch variant mid-chapter** is on, a change of sky or motion swaps the variant while the
chapter runs (playlist starts are skipped on swaps unless you turn that off).

### Templates, rules and refining a day

Every day runs one **template**. Which one is decided in this order:

1. a template **chosen by hand** for that date in the planner's day pane (rules leave it alone),
2. the first **rule** (Templates → Rules) whose conditions all hold on that day,
3. the **default template** (Settings → Story), or nothing at all if none is set.

A **rule** names a template (or *Nothing*, for closed days) and a list of conditions that must all
hold: a calendar event whose title, location or description contains / is exactly / matches a regex
(optionally only all-day or timed events, only certain calendars, or *must not* for "no event
today"); days of the week; a date range; a binary sensor or sensor group being on or off; a numeric
sensor above or below a value (a UniFi client count, say). Dates and ranges take `YYYY-MM-DD`, or
`MM-DD` to recur every year. A rule can also be limited to a validity window, and can set the day's
occupancy flag, force auto mode on or off, and leave a note for the team. Rules are checked top to
bottom and the first match wins, so put *Arrow Camp* above *Arrow*; when more than one matches the
planner shows ⚠ on the day and the activity log says which lost. **Check the next 90 days** in the
rule editor lists the dates a rule would take on its own.

Calendar, weekday and date conditions are known in advance, so the planner shows those days ahead
of time (in italics, as a prediction). Sensor conditions can only be judged on the day: the default
template is **provisional** and the engine keeps checking sensor rules every tick until the cut-off
in Settings → Story (12:00 by default). If a rule matches, it **takes the day**: the decision is
recorded on that date, the new template's current chapter is applied at once, and nothing — a
deleted calendar event, a sensor dropping again — changes it for the rest of the day. The day pane
shows which rule decided and when, with **Undo** to let rules decide again. A rule that reads a
sensor and could still take an open day is listed in the pane and marked ? in the header.

A day counts as **occupied** (for variant conditions) whenever a template runs on it, unless the
rule that took it says otherwise or you mark it occupied or vacant in the day pane. Days that run
nothing are drawn faint.

The **Planner** is a week: seven columns, hours down the page, ‹ Today › to move between weeks and
a calendar icon that opens a month grid for jumping to a date. Each column is tinted with its
template's colour (set in the template editor) and headed by the template and how it was chosen:
*Standard day · Camps*, *Arrow · chosen*, *Nothing runs*. Clicking a day opens a slide-over pane
with the day's template, occupancy, auto mode, notes and chapters.

Refining a day never edits or creates a template. The first change to any chapter (drag its top
edge, right-click → variant / move / add / remove, or **Customise** in the pane) gives that date its
**own copy** of the chapters it was following. From then on that date runs exactly those chapters;
later template edits do not touch it, and nothing else can reference them. **Reset** in the pane
puts the day back under rules and the default. To reuse a refined day, **copy** it (right-click the
column or the pane's Copy day button), tick the target days in the week header or navigate with
‹ ›, then **Paste**. Pasted days get their own copy of the chapters and are marked occupied.

Upgrading from 0.2: the guest-day / vacant-day split becomes rules automatically. Your calendar
keywords turn into a *Guests on the calendar* rule and the occupied sensor into an *Occupied
sensor* rule, both pointing at the old guest-day template; the vacant-day template (or nothing)
becomes the default.

### Right-click in the Planner

Drag a chapter's top edge to move its start (5-minute snapping). Right-click a chapter for: edit,
force a variant for that day, move the start to the clicked time, duplicate or add a new chapter
there, apply now (today), remove from this day. Right-click empty space for: add a chapter, open
the day, copy day, paste, reset to template / let rules decide again, recompute (today).

### Music

Music actions belong to Cadence Scenes, so they follow the chapters. Each track shows a subtle
strip along the bottom: a tinted band while something is playing (from a Spotify/play action to
the next pause/stop), a line following the target zone volume (fades ramp it), and a dot at each
chapter that changes the music.

- **Play on Spotify** searches playlists, albums and artists through the SpotifyPlus integration
  and plays the chosen context on a Spotify Connect device (or the active one), optionally
  shuffled. Set the SpotifyPlus player under **Settings → Music** or let Cadence detect it.
- **Fade volume** ramps a player to a percent over N minutes, starting from the current level or
  from zero. **Set volume**, **Mute**, **Unmute** and **Select source** cover the Bose CSP zones;
  the *Bose zones ▾* menu in the scene editor adds an action for every zone at once.

### Sky

`dark` when the sun is below **Dark below sun °** *or* the lux reading is under **Dark below lux**.
`sunny` above **Sunny above lux**, `cloudy` in between. Hysteresis widens each threshold so a
passing cloud doesn't flap the lights, and a dwell time stops sunny↔cloudy changes faster than N
minutes. If the lux sensor is stale or missing, the sun alone decides.

### Slow fades for Lutron scenes

A RadioRA 2 keypad button has one fade time, set in the Lutron software. To take a chapter's
**Fade (min)** instead, install the
[Lutron Scene Fade](https://github.com/BWilky/lutron_scene_fade) integration in Home Assistant
(HACS → Custom repositories, or copy it into `custom_components`), restart Home Assistant and add
it under **Settings → Devices & services**. Cadence finds it by itself. No setup is needed in Cadence.

When a chapter starts, or its variant changes, each linked Lutron keypad scene is handed to the
integration, which moves every light in the scene to its programmed level over the chapter's fade
time. When the time is up Cadence fires the scene itself, so the lights settle on their exact
levels and the keypad LED lights.

- A light someone changes by hand during the fade is left alone, and the scene is not fired at the
  end. A keypad button pressed during the fade starts a manual hold and stops the fade.
- A fade shorter than one minute, a look applied by hand (tablet, **Apply now**, the test button
  on a scene) and any scene that is not a Lutron keypad scene fire directly, as before.
- Without the integration everything fires directly, as before. The Activity tab says so once per
  scene.
- A fade in progress is lost if Home Assistant restarts. Cadence applies the chapter again at the
  next variant change or chapter start.
- **Settings → Lighting fades** turns this off.

### Run only when occupied

A template can switch its days to **run only when occupied** (Templates → the template → *Run only
when occupied*). On such a day the lights are off while the building is empty, and the chapters
only decide *which* look comes up when someone is there:

- **Empty.** The off scene is in force. Chapter starts and sky changes send nothing.
- **Someone arrives.** The current chapter's look comes up within seconds: the scene is fired
  directly, never with the chapter's slow fade. Variants that ask for motion match for as long as
  the building is in use.
- **In use.** Chapter starts and sky changes behave as on any other day, slow fade included. Every
  time the sensor goes quiet the timeout starts again.
- **Quiet for the timeout.** Everything fades to the off scene over the fade-off time (through
  Lutron Scene Fade when the off scene is a Lutron keypad scene; otherwise the scene simply fires).
  Movement during the fade brings the light straight back. A light changed by hand during the fade
  stops it: that light stays as it was set and the others return to where they were.

Settings on the template:

| Setting | What it does |
|---|---|
| Sensor | An entity or a sensor group. Any activity counts for the whole building. |
| Timeouts | One or more rows of *from HH:MM, after N minutes*. A row applies until the next row's start; the last one runs past midnight. The row for the current time is the one that counts. |
| Off scene | A Cadence scene that turns everything off. Give it the keypad LED of its button. |
| Fade off over | Minutes for the fade to off. Under a minute, the off scene fires directly. |

Things worth knowing:

- It runs around the clock. The weekly auto schedule does not apply to these days; **Auto off for
  today** and a day plan set to *auto off* or to its own windows still do.
- Lights switched on by hand get the same timeout. While the building is empty, the off scene's LED
  going dark means someone switched a light on: Cadence counts the building as in use and leaves
  their lights alone (a manual hold) until the next chapter or until it empties again. This relies
  on the LED being lit only when every light on that button is off; if it never lights, Cadence
  falls back to the sensor alone.
- While the building is empty or fading off, keypad LED changes never start a manual hold.
- If every sensor is unavailable, the lights are not faded off, and the Activity log says so.
- A day you refine in the Planner keeps the mode (it is copied onto the day with its chapters); the
  day pane has a switch to turn it off for that date.
- The tablet, the Now page and `sensor.cadence_status` (attribute `presence`) show *Empty · lights
  off*, *In use · off at 3:42 pm* or *Fading off · 6 min left*.

### Manual hold

A keypad LED changing when Cadence didn't expect it (outside the grace window that covers each
chapter's fade) starts a hold. The tablet shows *Changed by hand · resumes at the next chapter*.
**Resume schedule** on the tablet, or **Resume automation now** on the Now page, ends it early.

## Helper sensors you will want

Cadence reads plain Home Assistant entities. Two template sensors cover the common needs. Create
them under **Settings → Devices & services → Helpers → Template**, or in YAML:

```yaml
template:
  - binary_sensor:
      # Auto mode source: the site is in use.
      - name: "Cadence Auto"
        unique_id: cadence_auto
        state: >
          {{ is_state('input_boolean.propertyoccupied', 'on') }}

      # Building asleep: no motion in the common areas for 30 minutes, evenings only.
      - name: "Station Asleep"
        unique_id: station_asleep
        delay_on:
          minutes: 30
        state: >
          {% set quiet = is_state('binary_sensor.station_motion_common_floor', 'off') %}
          {% set late = now().hour >= 21 or now().hour < 5 %}
          {{ quiet and late }}
```

Point **Settings → Auto mode → External auto entity** at `binary_sensor.cadence_auto` and
**Building senses → Building asleep** at `binary_sensor.station_asleep`.

## Tablet view

The **Tablet** tab (`…/#/tablet`) is the wall display: the building photo with zone glows that
follow real light-group brightness, the current chapter and variant, the next chapter, sky and
motion, and a scrollable timeline of the day. Tap a chapter to start it now or to pick a variant.
Add it to a Fully Kiosk dashboard as a Webpage card pointing at the Cadence ingress URL followed
by `#/tablet`, or set Fully Kiosk's start URL to it.

## Dashboard card

`card/cadence-card.js` in the repository is a Lovelace card for phones and tablets: a tile for
any dashboard, and a sheet (phones) or dialog (tablets) showing auto mode, the current chapter,
today's ribbon with the auto-mode band, and controls for auto mode, hold and chapters. Open it
from the tile, from any button that navigates to `#cadence`, or let it pop up on its own when
auto mode changes or someone takes over by hand. Installation, options and the
`script.cadence_command` script it uses are in [`card/README.md`](https://github.com/bwilky/cadence/blob/main/card/README.md).

Cadence publishes two entities for it, and for your own automations:

| Entity | State | Useful attributes |
| --- | --- | --- |
| `sensor.cadence_status` | `auto`, `hold`, `off` or `idle` | `auto_active`, `auto_reason`, `auto_override`, `chapter`, `variant`, `next`, `hold`, `timeline`, `auto_windows`, `dry_run`, `template`, `template_id`, `templates`, `day_detached`, `last_command` |
| `sensor.cadence_chapter` | current chapter name, or `none` | `variant`, `since`, `next`, `next_at`, `template`, `template_id` |

They are state-only entities: they are not in the entity registry, so they cannot be renamed,
and they reappear as soon as Cadence reconnects after a Home Assistant restart.

Each row of `timeline` is one of today's chapters, and its `music` lists the music actions that
chapter runs, in the order its scenes list them (an empty list when it runs none), so a dashboard can show which chapters
start music, what plays and how the zones fade:

| Key | On | Meaning |
| --- | --- | --- |
| `kind`, `entity_id` | every action | What it does (`spotify_context`, `volume_fade`, `mute`, …) and the media player it targets |
| `label`, `image` | `spotify_context`, `play_playlist` | Name and cover art of what plays |
| `device`, `shuffle` | `spotify_context` (`shuffle` also on `play_playlist`) | Spotify Connect device and shuffle |
| `volume` | `volume_fade`, `volume_set` | Target level, 0 to 1 |
| `from_volume`, `from_zero`, `minutes` | `volume_fade` | Where the fade starts and how long it takes |
| `source` | `source` | The source selected |
| `failed`, `error` | an action Home Assistant refused | `true`, and what Home Assistant answered (cut to 200 characters) |

A key appears only when it is set. For the chapter running now the list is the music of the
variant Cadence applied (or would apply, while auto mode is off or the building is empty); for
the other chapters, of the variant they are most likely to run.
`failed` appears on today's row of the chapter that ran the action, once it has run, and goes
when that action works on a later try: the chapter is applied again, or changes variant (which
runs zone actions again, and playlist starts only on chapters set to restart music then). It says
Home Assistant refused the call; it cannot tell whether a call that was accepted is audible. A
playlist is reported on whether it started, not on whether shuffle could be set. A fade is
reported only on the jump to zero it may begin with, not on its steps. Nothing is reported in a
dry run, or for a chapter still running from the day before.
Should a day ever carry so much music that the attributes near the 16 kB the recorder keeps,
`error` is left out first, then cover art, then `music` itself.

Automations can drive Cadence with the `cadence_command` event (or the script):

```yaml
action: script.cadence_command
data:
  command: auto      # auto | resume | apply | template | recompute | show
  mode: "off"        # auto: on | off | schedule
```

The event returns nothing to whoever fired it, so the outcome of the latest command is published
as `last_command` on `sensor.cadence_status`: `command`, `ok`, a `message` fit to show a person
("Today switched to Occupied Day", or the reason it was refused), `at` and `user_id`.

### Changing today's template

The `template` command swaps the template today runs on and applies the result straight away, for
the moment a quiet day turns into a busy one:

```yaml
action: script.cadence_command
data:
  command: template
  template_id: occupied_day   # a template id or its name; "default" clears the choice
  fade_minutes: 0             # optional
```

It sets the same choice the Planner does, so the day shows as *chosen for this day* and the rest of
today's chapters come from the new template.

| Field | Values | Default | Meaning |
| --- | --- | --- | --- |
| `template_id` | id or name | required | Names are matched without regard to case. `default` or empty hands the day back to its rule or the default template (a template whose own id is `default` is chosen instead; send empty to clear). |
| `when` | `now`, `next_chapter` | `now` | `now` applies the new template's current chapter at once, even when it has the same chapter id as the one running. `next_chapter` changes nothing visible until the next chapter starts. |
| `fade_minutes` | number, 0 or more | the chapter's own fade | For `when: now`. `0` is instant. Lutron keypad scenes fade over this time (under a minute they fire directly); other scenes use their own transition. |
| `music` | `auto`, `keep`, `restart` | `auto` | `auto` restarts music only when the new look plays something different from what is playing. `keep` leaves music alone. `restart` runs the chapter's music as on entry. |
| `replace_own` | `true`, `false` | `false` | A day with its own chapters is refused unless this is true; true drops them (and the day's chapter tweaks) and keeps its notes, auto mode and occupancy. |
| `date` | `YYYY-MM-DD` | today | Sets another day's template. Stored only: nothing is applied. |

A hold is released, because the person asked for the change. With auto mode off the choice is
saved and nothing is applied; `last_command` says so, and the new look comes up when auto mode
returns. The swap applies exactly the chapter Cadence would be running on that template right now:
a chapter still waiting for its sensor is never forced, and a chapter being held back stays held.
Before the new template's first chapter of the day nothing is applied; it starts at its own time.
`when: next_chapter` waits through changes of sky or motion as well. Tweaks made in the Planner to
chapters the new template also has are kept; the rest are dropped. Every field may be sent empty,
which counts as not given.

With *Run only when occupied*: swapping away from such a day ends the mode and brings the new
template's look up, even in an empty building. Swapping into one brings its look up and counts as
someone being there, so the usual timeout starts and the lights fade off if nobody is around.

`templates` on `sensor.cadence_status` lists every template (`id`, `name`, `color`, `description`,
`default`) for a picker, `template_id` is the one today runs (`null` on a day with its own
chapters), and `day_detached` says when to ask before sending `replace_own`.

## Calendar

Add the **Google Calendar** integration in Home Assistant, then pick its `calendar.*` entities in
Cadence's **Settings → Calendar**. Events appear in the planner columns and pane. To make a template
follow them, add a rule under **Templates → Rules** with a calendar condition ("title contains
camp, retreat"); the rule editor's preview shows which upcoming days it would take.

## Local development

```bash
cd cadence/backend && pip install -e ".[dev]" && pytest
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<token> CADENCE_DEV_NO_AUTH=1 \
  CADENCE_DATA_DIR=./.data CADENCE_STATIC_DIR=../frontend/dist python -m cadence
cd ../frontend && npm ci && npm run dev   # proxies /api to :8199
```
