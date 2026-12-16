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
| Keeps it awake | Optional: a second entity or sensor group, for rooms that have their own lighting (a kitchen, a meeting room). See below. |
| Timeouts | One or more rows of *from HH:MM, after N minutes*. A row applies until the next row's start; the last one runs past midnight. The row for the current time is the one that counts. |
| Off scene | A Cadence scene that turns everything off. Give it the keypad LED of its button. |
| Fade off over | Minutes for the fade to off. Under a minute, the off scene fires directly. |

**Keeps it awake.** People in a kitchen or a meeting room are still people in the building, even
though those rooms are not what this mode lights. Put their sensors in *Keeps it awake* and:

- while the building is **in use**, activity there counts like activity on the main sensor: the
  timeout only starts once both have gone quiet;
- during the **fade-off**, activity there brings the look straight back;
- while the building is **empty**, it does nothing. Someone walking into the kitchen of a dark
  building does not light the rest of it; only the main sensor (or a light switched on by hand) does.

If the keep-awake sensor is unavailable it counts as quiet, so a dead sensor can never hold the
lights on. On `sensor.cadence_status`, `presence.kept_awake_by` names the sensor while it alone is
holding the lights on, and `presence.active` is true.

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

### Away mode

For stretches when nearly everyone is gone. During an **away period** the building runs a small
**Away template** (a few lights, different by day and by night) so it does not look empty, and
still looks after anyone who does come in:

- **Empty.** The Away template runs like any template: its chapters start on the clock or with the
  sun, its variants follow the sky, its slow fades apply.
- **Someone arrives.** The day's own template takes over at once, on the chapter it would be running
  right now. The look is fired directly, never with the chapter's slow fade. From then on the building
  behaves as on any other day: chapters change, holds work, variants that ask for motion match.
- **Quiet for the timeout.** The building fades back to the Away template, on whatever chapter that is
  in by then, over the fade-back time. Movement during the fade brings the day's look straight back.

Set it up once under **Settings → Away mode**:

| Setting | What it does |
|---|---|
| Away template | The template that runs while the building is empty. Build it like any other: a daytime chapter, an evening chapter that starts at sunset, a night chapter that turns everything off. |
| Sensor | An entity or a sensor group. Any activity counts for the whole building. |
| Quiet time | One or more rows of *from HH:MM, after N minutes*, as for *Run only when occupied*. The row for the current time is the one that counts. |
| Fade back over | Minutes for the change back to the away lights. Under a minute the scenes simply fire. Also used when a period starts or ends in an empty building. |

Then add **away periods**, in the same place or from the dashboard cards. A period is whole days: it
starts at 00:00 on its first day (or right away, when that is today) and ends at midnight after its
last. Periods can be queued; ones that overlap or follow each other directly are joined. A period can
be ended early, and a queued one removed.

Things worth knowing:

- **Starting with people in the building changes nothing yet.** That counts as a visit: the away lights
  come up once it has been quiet for the timeout. **Away lights now** (the `now` action) is for whoever
  is last out: the lights start fading to the away look and the sensors are ignored for the fade-back
  time (at least five minutes).
- **A visit never ends a period.** Only its last day, or someone ending it, does.
- **When a period ends** the building fades to the day's own template. On a day that *runs only when
  occupied* nothing is brought up for an empty building: its own timeout takes the away lights off.
- **It runs around the clock**, whatever the weekly auto schedule says. **Auto off for today** and a
  day plan set to *auto off* or to its own windows still win.
- ***Run only when occupied* is set aside** for the length of a period: Away decides what the empty
  building looks like, and its quiet times are the ones that count.
- **A hand-picked template, a rule or a day's own chapters** inside a period decide what a visitor gets
  on that day. The away lights still return whenever the building is quiet; the app and the
  `template` command say so when you set one.
- **A keypad button pressed on away lights** is an ordinary manual hold until the next chapter. It does
  not count as a visit. Someone arriving, or the building going back to away lights, ends a hold.
- **If the sensor is unavailable** during a visit the building stays as it is, and the Activity log
  says so.
- **Music** is not touched by Away itself. If the day's template starts music during a visit and the
  Away template should silence it, give an Away scene a pause or volume action.
- **A restart** of the add-on keeps the period and where it stands.
- The Planner marks the days of a period *Away*; the columns keep showing each day's own template,
  which is what a visitor gets.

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

The dashboard cards live in their own repository,
[`cadence-card`](https://github.com/BWilky/cadence-card): **cadence-card**, a tile for any dashboard
with a sheet (phones) or dialog (tablets) showing auto mode, the current chapter, today's ribbon,
away mode, and controls for all of them; and **station-cadence-view**, a phone view that wraps a
dashboard's light zones and swaps the layout with auto mode. Installation, options and the
`script.cadence_command` script they use are in that repository's README.

Cadence publishes two entities for it, and for your own automations:

| Entity | State | Useful attributes |
| --- | --- | --- |
| `sensor.cadence_status` | `auto`, `hold`, `off` or `idle` | `auto_active`, `auto_reason`, `auto_override`, `chapter`, `variant`, `next`, `hold`, `timeline`, `auto_windows`, `dry_run`, `template`, `template_id`, `templates`, `day_detached`, `presence`, `away`, `last_command`, `events`, `events_dropped`, `transition`, `tomorrow` |
| `sensor.cadence_chapter` | current chapter name, or `none` | `variant`, `since`, `next`, `next_at`, `template`, `template_id` |

They are state-only entities: they are not in the entity registry, so they cannot be renamed,
and they reappear as soon as Cadence reconnects after a Home Assistant restart.

A `timeline` row whose chapter waits on a condition (asleep, motion, a sensor) has `pending: true` and, when
the chapter has a latest start, `latest`: the time it starts whatever the condition says (it can be
after midnight). `latest` is `null` on every other row.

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
Should a day ever carry so much that the attributes near the 16 kB the recorder keeps, `error` is
left out first, then cover art, then `music` itself (with older events and tomorrow in between; see
below).

For an activity timeline of the day, `sensor.cadence_status` also carries four attributes (from
0.10.0; older versions do not have them):

```yaml
events:
  - t: "2026-12-15T07:35:53-07:00"
    type: lights_on
    band: lit
    cause: Lobby Occupancy
  - t: "2026-12-15T18:30:04-07:00"
    type: chapter
    band: lit
    id: evening
    name: Evening
    color: "#7b6cd9"
events_dropped: 0
transition:
  since: "2026-12-15T18:30:04-07:00"
  until: "2026-12-15T18:50:04-07:00"
  what: chapter
  label: Evening
tomorrow:
  date: "2026-12-16"
  template: Daytime
  template_id: daytime
  template_kind: default
  pending: false
  away: false
  chapters:
    - id: coffee
      name: Coffee Bar
      color: "#e8b45a"
      kind: clock
      nominal: "2026-12-16T06:46:00-07:00"
      latest: null
      fade: 20
```

| Attribute | Meaning |
| --- | --- |
| `events` | Today's events, oldest first. Each has `t` (when, to the second), `type`, `band` and the fields of its type below. A field with no value is left out. The list starts again at midnight. |
| `events_dropped` | How many of today's older events were removed to keep the list in bounds (see below). |
| `transition` | A slow fade of a minute or more while it runs: `since`, `until`, `what` and `label`. Otherwise `null`. |
| `tomorrow` | Tomorrow's template and chapters as the Planner predicts them now, or `null` when tomorrow runs nothing. |

The events:

| `type` | Fields | Recorded when |
| --- | --- | --- |
| `state` | none | The band changed with no other event to carry it. The day's first event, and the first after Cadence starts and has connected to Home Assistant, is a `state` event when nothing else happened at that moment, so the day always opens with its band. A restart adds one, unless it records something else, such as a chapter that started while Cadence was stopped. |
| `chapter` | `id`, `name`, `color`, `by` | The running chapter changed, or its name or colour did (a template change to a copy that keeps the chapter ids, or the chapter renamed). A chapter that started while Cadence was stopped is recorded when it starts again. `by` says what started a chapter that waits on a condition: a sensor's name, `motion`, `asleep`, or `hard start` when its latest start came first. It is left out for a chapter that starts at its time. |
| `lights_on` | `cause` or `by_hand: true` | *Run only when occupied*: the building came into use, seen by the sensor named in `cause`, or a light was switched on or changed by hand. |
| `fading_off` | `quiet`, `fade` | It was quiet for `quiet` minutes and the fade to off began, over `fade` minutes. |
| `empty` | `quiet` or `by_hand: true`, both optional | The building is empty and its lights are off: `quiet` when the timeout fired the off scene directly, `by_hand` when everything was switched off by hand, neither when a fade-off ended. |
| `hold` | `reason`, `until` | A manual hold began. `reason` is the sentence Cadence shows for it; `until` is when it ends, left out when it has no end time. |
| `hold_released` | `why` | A manual hold ended: `resume` (released from the app, the tablet or the `resume` command), `chapter` (the next chapter), `timeout`, `away` (an Away change of look), `template` (a template change), `in_use` (the building came into use), `empty` (it emptied) or `other` (a look applied by hand). |
| `variant` | `from`, `to` | The running chapter changed variant. Both are variant labels. |
| `chapter_hold_released` | `name`, `why` | A chapter that was holding the following ones back let go: `sensor_cleared` or `hard_end`. |
| `applied` | `name`, `variant` | A chapter was applied by hand; `variant` is the label of the variant applied. |
| `template` | `name`, `when` | Today's template changed. `when` (`now` or `next_chapter`) is there when the `template` command made the change, and left out when the Planner or a rule did. |
| `auto` | `on`, `why` | Auto mode went on (`true`) or off (`false`); `why` is the reason, as in `auto_reason`. |
| `music_failed` | `entity_id`, `label`, `error` | Home Assistant refused one of a chapter's music actions (see `failed` above). |
| `away` | `what`, `cause` | A step of an away period: `started` (the away lights), `visit` (someone is in; `cause` is what saw them), `returning` (fading back to the away lights) or `ended` (`cause` says why, such as `ended early` or `the period is over`). A period that begins with someone in starts with `visit`, without a `started`. |
| `sensor` | `which`, `down` | The *Run only when occupied* sensor (`presence`) or the Away sensor (`away`) became unavailable (`down: true`) or came back (`down: false`). |

`band` is the state the building is in once the event has happened, until the next event. Cadence
stamps it within a few seconds, and an event is published only once it has its band. Nothing is
recorded while Cadence is starting up, until it has connected to Home Assistant.

| `band` | The building is |
| --- | --- |
| `lit` | on its chapter's look, run by Cadence (during an Away visit too) |
| `hold` | on a manual hold |
| `fading` | fading off (*Run only when occupied*) or fading back to the away lights |
| `empty` | empty, with its lights off (*Run only when occupied*) |
| `off` | not run by Cadence: auto mode is off, or no chapter is running |
| `away` | on the away lights |

A day keeps at most 60 events: when another comes, the oldest goes and `events_dropped` counts it.
An event that repeats the latest one of its type, with the same fields, less than a minute after it
is not recorded. A sensor's trouble is recorded once, when it first becomes unavailable, and it is
recorded as back only once it has stayed available for a whole minute, so a sensor that flaps is one
`down: true` and one `down: false`. A `down: false` can come with no `down: true` before it when the
trouble began the day before. Minutes (`quiet`, `fade`) are whole numbers when they are whole.

`transition` is set while Cadence has a fade of a minute or more under way through Lutron Scene Fade
(see *Slow fades for Lutron scenes*). `what` is `template` when a template change or Away set the
fade's length, `variant` for a variant change and `chapter` otherwise; `label` is the chapter's name
(the variant's label for `variant`). It is never set in a dry run, for a look applied by hand or
brought up for someone walking in (those are instant), for the fade back to the away lights after a
visit (the band says `fading`, as it does for a fade-off), or when the integration took none of the
scenes. It is cleared once `until` has passed, and earlier when the next look is applied, a manual
hold begins, a fade-off begins, the building empties, a scene is tested, Cadence starts, or the
connection to Home Assistant drops or comes back.

`tomorrow` has `date`; `template` and `template_id` (`null` on a day with its own chapters);
`template_kind` (`default`, `rule`, `custom` for a template chosen for that day, `own`, or `away`);
`pending` (true while a rule may still change the template); `away` (true on a day inside an away
period, when the chapters are the Away template's: what an empty building runs; `template_kind` is
then `away` and `pending` false); and `chapters`, the enabled ones, with `id`, `name`, `color`,
`kind`, `nominal` (when it starts; its earliest time, for a chapter that waits on a condition),
`latest` (as on `timeline`) and `fade` (minutes).

Home Assistant's recorder stores no attributes at all for a state whose attributes pass 16,384
bytes, so Cadence keeps those of `sensor.cadence_status` under 14,000. On a day that carries more,
things go in this order until they fit: the `error` of music actions that failed (`failed` stays),
cover art (`image`), all but the newest 20 events, `tomorrow` (it becomes `null`), `music` on every
`timeline` row, and the rest of the events. Events cut this way are counted in `events_dropped`.
Today's chapters and `transition` are never cut. Should the attributes still be over after all of
that, Cadence logs a warning with their size, once until they fit again.

Automations can drive Cadence with the `cadence_command` event (or the script):

```yaml
action: script.cadence_command
data:
  command: auto      # auto | resume | apply | template | away | recompute | show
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

### Away periods from Home Assistant

The `away` command adds, removes and ends away periods (see *Away mode* above for what a period does):

```yaml
action: script.cadence_command
data:
  command: away
  days: 3            # today and the two days after it
```

| Field | Values | Default | Meaning |
| --- | --- | --- | --- |
| `action` | `add`, `remove`, `end`, `now` | `add` | `end` ends the period that is running; queued ones stay. `now` goes to the away lights at once, during a visit. |
| `start` | `YYYY-MM-DD` | today | First day of the period (`add`). |
| `end` or `until` | `YYYY-MM-DD` | | Last day of the period (`add`). A date and time is cut to its date. |
| `days` | 1 or more | | Instead of `end`: the number of days, the first one included. |
| `note` | text | | Kept with the period and shown in the queue. |
| `period_id` | id | | The queued period to `remove`, from `away.periods`. |

`away` on `sensor.cadence_status` is what a dashboard needs. It is always there:

| Key | When | Meaning |
| --- | --- | --- |
| `configured`, `problem` | always | Whether Away is set up, and what is missing when it is not |
| `active`, `state` | always | Whether a period is running, and where it stands: `away` (the away lights), `visit` (someone is there) or `returning` (fading back) |
| `periods` | always | The queue, soonest first: `id`, `start`, `end`, `note`, `current` |
| `template`, `template_id`, `sensor`, `timeout_minutes`, `fade_back_minutes` | set up | The Away template and the settings that apply right now |
| `period`, `until`, `since` | running | The period, the moment it ends, and when the current state began |
| `normal_template`, `normal_template_id`, `normal_template_kind` | running | What someone walking in gets today, and how it was chosen (as `template_kind` outside a period) |
| `sensor_active`, `sensor_down`, `cause` | running | Whether someone is on the sensors now, and which sensor started the visit |
| `back_at` | a visit gone quiet | When the fade back to the away lights starts |
| `fade_ends_at` | returning | When the away lights are fully back |

While the building is on the away lights, `template`, `template_id`, `chapter` and `timeline` describe
the Away template, and `template_kind` is `away`; during a visit they describe the day's own. A
template picker should treat `away.normal_template_id` as today's choice while `away.active`.

To be told when someone comes in while the building is away, trigger an automation on `state`
becoming `visit`:

```yaml
triggers:
  - trigger: template
    value_template: "{{ state_attr('sensor.cadence_status', 'away').state == 'visit' }}"
```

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
