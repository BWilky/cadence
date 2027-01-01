# Cadence

Cadence gives a building a daily storyline. The day is split into **chapters** (Coffee Bar,
Breakfast, Daytime, Daytime Meal, Default Evening, Late Night Crowd, Nightlight…). Chapters are made
once, on the **Chapters** page, and **templates** use them, each giving a chapter its start. Each chapter has
**looks** (variants) picked by what is happening outside — a light level (dark, cloudy and sunny to begin with) from a lux sensor and the
sun's elevation, motion, whether the building is asleep, whether the day is occupied. A look
activates one or more **Cadence Scenes**, and each Cadence Scene fires RA2 phantom-button scenes,
native Home Assistant scenes and **lamp scenes** (levels for ordinary Home Assistant lights, which
fade with the Lutron lights). The chapter itself carries the **music** (Bose CSP zone fades, mute,
source, SpotifyPlus playlists, Sonos players), so every look of a chapter plays the same thing.

Cadence drives the building around the clock. It has one switch, on or off: off until somebody switches it
on again, or for the rest of today (see *Switching Cadence off* below).

A building can have more than one storyline, each with its own lights and its own day: the rooms inside
and the lights outside, say. See *Storylines* below. Everything before that chapter is about one
storyline, and a building with one can leave it unread.

When someone changes the lights by hand, Cadence notices the RA2 LED switches change and does what the
chapter says: it **holds** until the next chapter, holds for a set time, carries on, or puts the lights
back. A chapter holds until the next chapter unless you choose otherwise (see *When the lights are
changed by hand* below).

## Installation

1. **Settings → Add-ons → Add-on store → ⋮ → Repositories**, add
   `https://github.com/bwilky/cadence`.
2. Install **Cadence**. Home Assistant builds it on its own machine (aarch64 or amd64), so the first install and each update take a few minutes.
3. In the add-on **Configuration** tab leave **Dry run** on for now, then **Start**.
4. Open **Cadence** from the sidebar (ingress). Go to **Settings → System → Starter configurations** and
   import a seed, or build scenes, chapters, a template and rules by hand. On a phone the eight pages
   (Now, Planner, Templates, Chapters, Scenes, Lamps, Settings, Activity) are tabs along the bottom
   that slide sideways.
5. Watch the **Activity** tab for a day: every chapter change is logged with the exact service
   calls it *would* make. When it reads right, turn **Dry run** off in the add-on configuration
   (and in Cadence's own **Settings → General → Safety**) to go live.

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

A Cadence Scene is a named set of lights. It contains:

- **Home Assistant scenes** — anything from `scene.*`. For RA2 phantom buttons choose the keypad
  **LED switch** (`switch.kp_…`) that lights when that scene is active. Cadence uses it to see when
  a 30-minute fade has finished and to detect hands-on changes. See *Slow fades for Lutron scenes*
  below for how the fade itself is done.
- **Lamp scenes** (`lamp_scene_ids`) — levels for lamps, made on the **Lamps** page, in order: if two
  of them hold the same lamp, the later one wins. See *Lamps* below.
- **Extra service calls** — anything else.

A scene holds no music: music belongs to the chapter (see *Music* below).

### The Scenes page

The page has one table. Each row has a **⋮** menu at its end, and clicking a row opens the scene on a
page of its own, with a back link to Scenes. Changes made there are saved with the page's own **Save
scene** button. If you have unsaved edits and try to leave (a link, the navigation, the browser's back
button, closing the tab), Cadence asks whether to discard them. The scenes are listed by name.

| Column | Shows |
|---|---|
| Name | The scene's colour and name. |
| Holds | How many Home Assistant scenes and lamp scenes it has, or "Nothing in it yet". It is left out on a narrow screen. |
| Used by | The templates that use it, with how many chapters, and *off scene* if it is a template's off scene. A chapter that no template uses but whose look applies the scene shows as "1 chapter, in no template". A dash means nothing uses it. "Unknown" means Cadence could not load the templates, so it cannot tell; Delete is then left to try, and Cadence refuses it if a template uses the scene. |

**What Used by counts.** A scene is used by a template when one of the chapters the template uses has a look
that applies it, or when it is the template's off scene. A chapter that is switched off still counts,
and so does an off scene while presence is not switched on. A chapter on the Chapters page that no
template uses counts too: **Delete** is refused for a scene any chapter's look uses, and the menu says "Used by the chapter" and its name.

The row menu has **Edit**, **Inspect**, **Test now**, **Duplicate** and **Delete**. **Delete** asks you
to press it again. It is unavailable for a scene a template or a chapter uses, and the menu says which, for example
"Used by the template Weekday." **Test now** also asks you to press it again, so a slip cannot change
the lights; on the scene's own page it takes one press, and it saves your edits first. On the scene's own page
**Delete** is greyed out, with the reason beside it, when a template or a chapter uses the scene.
A test fires the scene immediately (dry run respected). Its lamps are sent their levels too, and are
then left as the test set them until the next look.

**Inspect** opens a pop-up, read only: what the scene holds (its Home Assistant scenes, lamp scenes
and extra service calls) and every template, chapter and look that uses it, with each chapter's
start beside its name. **Edit scene** in the
pop-up goes to the scene's page. **Duplicate** makes a copy named after the scene with "(copy)" added, and opens it: a copy of "Evening" is named "Evening (copy)".

### Chapters and variants

A chapter is a part of the day: its looks, its fade and its music. Chapters are made and changed on
the **Chapters** page (see *The Chapters page* below), once each. A template does not hold chapters of
its own. It **uses** them from the list, and says for each use how it starts, whether it holds, and
whether it is on. The same chapter can be used more than once in a template.

**What a chapter holds**, the same wherever it is used:

- its name, colour and note,
- its looks, with their conditions, and **Change look while the chapter runs**,
- its own motion sensor and motion hold time, under **Motion & behaviour**,
- its own sky timing (see *Sky* below),
- its **Fade (min)**,
- its music,
- what Cadence does **when the lights are changed by hand** (see below).

**What a template decides for each use**, which is not carried from one template to another:

- how the chapter **starts**,
- whether and when it **ends** (see *Chapters that end, and the default beneath the day* below),
- whether it **holds**,
- whether it is **on in this template**,
- which chapter it is.

A change to a chapter reaches every template, and every date, that uses it, including today's
running day. A changed look is sent the next time the look is applied, as with any change to a
template; nothing is pushed to the lights at the moment you save.

There are no exceptions per template. To make one template differ, **duplicate** the chapter on the
Chapters page and use the copy in that template. A chapter with no music, used where the others play
a playlist, is a chapter of its own: "Coffee Bar" and "Coffee Bar, vacant".

A template starts a chapter:

- at a **clock time**,
- relative to the **sun** (sunrise, sunset, civil dawn/dusk, or a sun elevation such as −5° while
  setting) with an offset and a fallback time, optionally **sooner by light** (see *Starting sooner, by
  light* below),
- when a **sensor** changes — any `binary_sensor`, group or `input_boolean` reaching on or off —
  with a *hard start* time it will not wait past and an *earliest* time before which the sensor is
  ignored ("06:45, or from 06:00 if the coffee bar shows motion"),
- when **motion** is seen or the building **falls asleep**: presets of the sensor start that use the
  global motion / asleep entities.

Both sensor starts and holds can point at a single entity or at a **sensor group**: a named set of
binary sensors defined under **Settings → Sensors → Sensor groups**, on when *any* member is on or when *all*
are, as you choose. Groups are edited there, not in the planner, so the same "Lounge & dining
occupied" group can drive several chapters and be tuned in one place.

A use can also **hold**: while a sensor is on (or off) the chapter stays active and the
following chapters wait, until the sensor clears or a hard end time passes, or the chapter's own end
comes (see *Chapters that end* below): an end ends the chapter, and its hold on the next chapter with
it. A hard end earlier than
the chapter's start means the next morning, so *Late Night Crowd, hold while the lounge occupancy
group is on, hard end 01:30* runs past midnight and the next day's Nightlight waits for it. The
planner draws the previous day's chapter continuing into the early hours ("← Late Night Crowd").

**Chapters that end, and the default beneath the day.** Until 0.23.0 a chapter always ran until the
next one started, so a quiet look for the small hours had to be a chapter of its own, placed twice in
every template. Now a use can **end**, and a template can name a chapter that runs underneath.

- **Ends.** A use has an **Ends** setting, under its start. **When the next chapter starts** is the
  default and is how every chapter has always worked. The other choices are set the ways a start is: a
  clock time, a time relative to the sun, when the building is asleep, when motion is quiet (on the
  chapter's own motion sensor), or when a sensor changes, the last three with a "no sooner than" and an
  "at the latest" time; and when the building is quiet, which has a description of its own below. A
  chapter that is still running when the next one starts is ended by that start: the end is then never
  used. An end at or before the chapter's own start means the next day: an evening that ends at 02:00
  ends the morning after. A chapter that has ended does not come back, even after a restart, and a date
  with its own chapters can give them ends as a template does.
- **An evening that runs on past midnight** runs until its end, also into a day with no chapters. It stays
  its own day's while it does: an evening of an occupied day is not switched off at midnight because
  the new day runs only when occupied, and the other way round. The Now page says which template it is
  from, and until when it can run while its end still waits. An evening with no end is carried on until
  the next day's first chapter, and takes the new day's settings at midnight, as always.
- **After an end, with no default,** nothing is current, as before a day's first chapter: Cadence
  sends nothing, the lights stay as the ended chapter left them (or as anyone sets them) until the next
  chapter starts, and **Re-apply current chapter** on the Now page (or the `apply` command naming no
  chapter) answers "Nothing to apply" and sends nothing, its music included. While the chapter runs, the Now page and
  the dashboard name the default as next at the end; for an end that waits on a condition it is shown
  as a chapter waiting for its start is: from the end's "no sooner than" time (the chapter's start
  when it has none), waiting.
- **On a first start,** before Home Assistant has said where the building is (its time zone), Cadence
  judges no end and does not start the default: it waits for the connection, a second or two, so as
  not to judge them on the wrong clock.
- **The default beneath the day.** A template has a **Default beneath the day**: one chapter from the
  list, or none of its own. (There is also one for every day at once: see *A default beneath every day*
  below.) It runs whenever the template runs and no chapter does: before the day's first
  chapter (when yesterday's last chapter has ended, or nothing carries over), and from the end of a
  chapter until the next one starts. While it runs it is the current chapter in every way: its looks
  follow the light and motion as any chapter's do, its fade is used, a change by hand does what the
  chapter says, and its name is on the Now page and the dashboard. Its music is not used. A chapter can be both
  placed on the day and picked as the default.
- **When it takes over,** a manual hold ends, as at any chapter change. The night ends too for lamps
  that are left alone (see *Groups that are left alone*): they are sent the look again. The same happens
  when a chapter starts while the default is running. If the default runs at midnight and the new day's
  template picks the same chapter, it carries on as one run: nothing is sent, no hold is released and
  the lamps stay as they are. If the new day picks another, that one takes over at midnight. If the new
  day's template picks none, the default carries on until that day's first chapter, if that day has
  chapters; if the new day runs no template, nothing is current and Cadence sends nothing, as before
  (with a default beneath every day, that one runs). A run of the default that goes on over several days
  stays one run: a chapter's look applied by hand meanwhile (from the Now page or a card) does not start
  it again, so it ends no night and lamps left alone stay as they were set. A template with a default
  and no chapter switched on runs the default all day.
- **If the default cannot be read** (its chapter was deleted, say), the template runs as if it had
  none, and Activity says so once. It never means "every lamp off", nor does the default beneath every
  day take its place.
- **Run only when occupied is a separate thing.** The default is treated as any chapter is on such a
  day: which look shows follows the day's occupancy settings.
- **What does not change.** A template with no default and no chapter that ends runs exactly as it did
  before 0.23.0, and the update changes nothing that is stored: converting a template is done by
  hand. To convert one that has a Nightlight chapter at both ends of the day: pick Nightlight as the
  default; give the evening chapter an end, with the condition the late Nightlight's start had or when
  the building is quiet; then remove the two Nightlight places from the template.
- **Not yet.** Starting the default early by hand ("end this chapter now") is not offered.

**Ending when the building is quiet.** Choose **Ends when the building is quiet** and the evening lasts as
long as people stay: until 22:00 on a quiet night, until two in the morning on a late one. You set four
things:

| Setting | What it does |
|---|---|
| The sensor | A sensor, or better a sensor group with every room people may sit in (**Settings → Sensors → Sensor groups**). |
| **Quiet for** … **minutes** | For how long nobody must have been seen: 15 to begin with, 1440 at most. |
| **No sooner than** | 21:00 to begin with. Before it a quiet building changes nothing, so a long dinner does not end the evening. It may be left empty. |
| **At the latest** | 04:00 to begin with. The chapter ends then whatever the sensor says, so a sensor that sticks cannot keep the lights on. It cannot be left empty. |

What then happens, with a default beneath the day that fades over 10 minutes:

- **Once it has been quiet for that long the lights fade out** to the default beneath, over the
  default's own fade. Until the fade is over the evening is still the chapter that runs. The Now page
  says "Quiet: fading out until 22:05. Someone seen brings it back.", and Activity `'Evening' has been
  quiet for 15 min: fading to 'Nightlight' · Quiet`.
- **Somebody seen during the fade brings the look straight back,** at once, and the minutes start again:
  `Someone is here (Hall motion): back to 'Evening' · On`. That can happen any number of times. The
  music is left as it is.
- **When the fade is over the chapter has ended.** Activity says `'Evening' ended: the building stayed
  quiet`, and the default runs. Somebody who comes after that gets the default's looks, so give it one for
  people in the dark (see *A look for somebody who walks in* below).
- **At the latest time** a chapter that people have kept going simply ends, and the default comes in
  over its own fade. A fade that is already under way then runs to its end, and is no longer stopped by
  somebody seen.
- **A light changed by hand during the fade** stays as it was set until the chapter ends, and then goes
  with the rest. No hold begins and nothing is put back. A manual hold from before ends as the fade
  begins, and neither **Resume** nor a hold that runs out brings the look back during it.
- **A look you apply by hand** during the fade comes up. In a building that is still quiet the
  lights soon begin to fade again.
- **A sensor that is unavailable** counts neither as somebody there nor as quiet. The latest time still
  ends the chapter.
- **A sensor of the group that drops out and comes back every few minutes** starts the minutes again each
  time, so the lights do not begin to fade and the chapter ends at its latest time, with
  `'Evening' ended at its latest time` in Activity.
- **With no default beneath** there is nothing to fade to: the chapter ends when it has been quiet for that
  long, and the lights stay as they are. The page warns of it.
- **After a restart** of Cadence, or of Home Assistant, in the middle of the fade, the chapter still ends
  when it was due, and somebody seen before that still brings the look back.
- **It does not go with *Run only when occupied*,** which fades the lights off by itself. A template, or a day
  with its own chapters, that has both cannot be saved.
- **While Cadence is switched off** no fade begins: the chapter ends at its latest time.

**A default beneath every day.** **Settings → General → Default beneath every day** is one chapter for the
whole storyline, None to begin with. It is the default of every template, and of every day with its own
chapters, that picks none, so it is chosen once and not on each. A template that picks its own keeps
its own. On a template's page the first choice then reads *The storyline's (Nightlight)* in place of *None*.

- **On a day with no chapters it runs all day:** one with no template, or with every chapter switched off.
  Without it nothing runs on such a day, as before. The Planner, the Now page and the Templates page then
  say "No template: Nightlight runs beneath all day" where they said "Nothing runs", and Activity writes
  "no template, with Nightlight beneath" where it wrote "nothing", also when a rule gives a day no template.
  The day still counts as vacant.
- **It is beneath everything.** While it is set no template can have none, the Away template included:
  where the Away template has no chapter running, this default does. And where nothing was running before,
  a chapter is now, with all that goes with one: a change by hand does what that chapter says, a hold can
  begin, and the look is sent again after an outage.
- A chapter that is the storyline's default cannot be deleted. Each storyline has its own.

**Chapters after midnight.** A chapter that belongs to an evening but should come on in the small hours
(a Nightlight at 01:00, say) can be marked **After midnight, as the end of this day's night**. The switch
is on the chapter's **Starts** panel, in a template or on a date, and shows only where it can be used.
Its help says: "The chapter starts on the next calendar day and still belongs to this day: it runs until
the next day's first chapter starts."

- **What the mark does.** The chapter starts on the next calendar day and still belongs to the day it is
  on, so it keeps that day's overrides and is recorded under that day. It runs until the next day's first
  chapter of its own starts. If it and that chapter both start at 00:00, the new day's wins. A chapter
  marked to start at or after the next day's first chapter would never run: Cadence sends nothing for it,
  and the template's page and the Planner's day warn you under **Starts**: "This starts after the next
  day's first chapter (`<name>`, `<time>`), so it would never run." The page compares the marked chapter's
  clock time, or the **or earlier, from** time of a start that waits, with the next day's first chapter
  of its own. A start by the sun is not compared: the page cannot know the sun's time. On a template's
  page the next day is the template itself; in the Planner's day it is the next day at the times the
  Planner shows for it, and while that day is not loaded nothing is said. When the next day runs no
  template, or only a default, a marked chapter with an **end** runs to its end, and one with no end is
  not carried into that day; the page warns of that too ("This has no end, and the day has no chapter
  of its own to stop it, so it would not be carried into the night."), and the slate and the Planner
  draw it dimmed. During an away period the Away template wins
  from midnight, as it does for any chapter carried over. A template changed by hand while a marked
  chapter is still to come takes over at the day's first chapter of its own, as it does during any
  carry-over.
- **Which starts can be marked.** A clock time from 00:00 to 11:59. A start by the sun that rises: a
  sunrise, a dawn, or a sun angle on the way up. A start that waits (the building asleep, motion or a
  sensor) when its **Hard start at** and **or earlier, from** times are both set, both before 12:00, the
  hard start after the earlier time: both are then read on the next day. Anything else is refused when you save,
  with the reason. A start that waits and is **not** marked is not reached after midnight, as before.
  Moving a marked start past noon (dragging it, or **Move start to**) takes the mark off.
- **The night.** A day's night begins at that day's first chapter of its own. From then, while a chapter
  marked after midnight is still to come, three things do not end the night for lamps that are left alone
  (see *Groups that are left alone*): the default filling a gap (the default there is the day's own, or
  nothing when that day picks none), a later chapter of the same day starting while the default runs, and
  a chapter after midnight starting. So a lamp a guest switched off at 20:30 stays as they left it through
  an evening that ends at 23:00, a Nightlight at 01:00 and on to sunrise. When the night's last such
  chapter has ended, the new day's default takes over and ends the night, and the lamps are sent the look
  again. Before the day's first chapter everything is as it was in 0.23.0. Known and accepted: a template
  whose first chapter is in the morning keeps a light changed by hand at 10:00 until the night is over;
  and a day with only chapters after midnight keeps changes by hand until the default after its last one.
- **Ends and holds.** An end at or before a marked chapter's start is the day after its start. A chapter
  held back by an earlier chapter's hold starts when the hold lets go, also after midnight, up to the next
  day's first chapter of its own; a hold that lets go after that never lets it run. A manual hold during
  such a chapter lasts until its end. A restart at any hour comes up on the right chapter and sends
  nothing.
- **What shows.** The template's slate and the Planner draw a chapter after midnight below a **Midnight**
  line at the foot of its own day, with "+1" after its time ("01:00 +1"), and a chapter that would never
  run is drawn dimmed. The Now page's track carries the night's chapter from when it began and says
  "After midnight: Nightlight · 01:00 +1" for today's chapters that have not started. The dashboard's
  status keeps today's own chapters in `timeline`; today's chapters after midnight are under
  `after_midnight`, which the installed cards do not read yet (see the changelog for what they draw).
  The carry-over also says `since`, when it began.
- **A template that marks nothing** behaves exactly as it did in 0.23.0, in everything but **Resume**
  (below). Updating changes nothing that is stored.

**Starting sooner, by light.** A chapter that starts by the sun can also start earlier when the sky is
dark. On the chapter's **Starts** panel, for a start by the sun (never a clock time, a start that waits,
or an end), switch on **Or sooner by light**. Its help says: "The chapter still starts at the sun time at
the latest. It can start up to three hours sooner when the light sensor says so. With no light sensor, or
one that has been quiet for a while, it starts at the sun time." Then fill in:

- **when the outside light falls below** *a number* **lux**, for a start that sets (sunset, dusk, or a
  sun angle on the way down), or **when the outside light rises above** *a number* **lux**, for one that
  rises (sunrise, dawn, a sun angle on the way up). The words follow the start; change the sun event and
  they change with it, and the number stays. With the switch on and no number, the panel says "Give a light
  level. Without one this is saved as off." and the start is saved as off.
- **not before**, and an optional time. The chapter does not start by light before this time. Left empty,
  the earliest is three hours before the sun time. If the time is at or after the sun time, there is no
  stretch left and the panel warns: "With this "not before" time it would not start by light today (the
  sun time is 17:29)." In the Planner's day it says "on this day" instead of "today". The warning shows
  once both a level and a time are set and the drawing of the day shows no stretch. It is judged on that
  one day's sun time, which moves with the seasons: a time that closes the stretch in winter may leave
  one in summer, and the other way round.

The rules, in the order you would meet them:

- **When it can start.** From the later of three hours before the sun time (fixed, not a setting) and
  the **not before** time, up to the sun time. The sun time is the latest the chapter starts, exactly
  as before, and a chapter with no light level is untouched. Only a start by the sun can have one; an end
  never does. For a start by the sun that is marked **After midnight** (a dawn chapter of the night), the
  stretch and the **not before** time are read on the next day.
- **When the light sensor is believed.** The light sensor is the one set under **Settings → Light
  levels**, which every storyline reads. A chapter starts by light only when Cadence believes it, which
  takes both of these: the sensor has been live on every reading for a whole **Judge the reading over**
  time (15 minutes to begin with) since Cadence started, Home Assistant came back, or the sensor last
  dropped out; and it has reported within that same time (within **Stale after**, when judging is set
  to 0 minutes, and never longer ago than **Stale after**). The chapter then reads the smoothed light, the
  middle value of the readings over that time (Cadence samples the light on every tick), so a passing
  cloud is not enough. With no light sensor set, a sensor that last reported more than a judging time
  ago, Home Assistant not connected, or the building's place not yet known, nothing starts by light and
  the chapter starts at its sun time, as it always did. After a restart a chapter waits a whole judging
  time before it can start by light.
- **Only when it is next.** A chapter does not start by light while another chapter is still to come
  before its sun time: one of today's, or one of last night's that runs after midnight. A start by light
  never jumps over a chapter placed before it. Nor does it on the tick another chapter starts or is released
  from a hold, while an earlier chapter's hold keeps it waiting, or while its own end is already due. It
  then starts by light on a later tick if the light still says so, or at its sun time.
- **What Activity and the day say.** Activity says `'Evening' started by light: 35 lx (the sun time was
  17:29)`, then the usual "Entering 'Evening' · On". The number is the smoothed light. The day's journal
  marks the chapter event `by: "light"`. It is remembered as a start that waits is: a restart keeps the
  chapter started and sends nothing again. While Cadence is switched off it is recorded and said with nothing
  sent, and the look comes up once when Cadence is on again.
- **Ends.** An end is read against the chapter's sun time, whatever moment it started by light, so a
  template means the same on a dark day as on a clear one. A chapter whose end is set to 19:00 and whose
  sun time is 19:43 ends at 19:00 the next day on both. An end that waits for a condition with no "no
  sooner than" time counts from when the chapter started. A chapter hold's "until" time is read the same
  way: "until 19:00" on that chapter is 19:00 the next day, however early it started by light.
- **What shows.** Until it starts, the Now page, the status, the cards, the Planner and tomorrow show
  the sun time; in the app it reads, for example, "17:29 or sooner", and a hatched stretch is drawn from
  when it may begin up to the sun time, as for a start that waits: just above the block in the Planner
  and on a template's slate, to the left of the block on the Now page's track. A day already past draws
  neither, but for a chapter after midnight in last night's column that has not started yet: it keeps
  "or sooner" and its stretch until its sun time. Until it starts, these times are cut to the minute in
  the app, as Activity writes them (a sun time of 17:29:50 reads 17:29). When the chapter has started by
  light, today shows the time it started: the Now page says "Started 15:37 · by light", and the block's
  tooltip says "started by light; the sun time was 17:29".
  The two Home Assistant sensors Cadence posts carry `light_from` (when the stretch opens) on a chapter
  that has a light level; see *Dashboard card* below.
- **A manual hold before it.** A manual hold begun before a start by light is announced until the sun
  time, and ends when the chapter starts by light.

*A worked example.* Evening starts at sunset (17:29 today), **Or sooner by light** is on with
**falls below 40 lux** and no **not before** time, so the stretch runs from 14:29. The afternoon is
heavily overcast; the sensor reports every minute, and the light drops below 40 lx at 15:30. The
smoothed light (the middle value of the last 15 minutes of readings) is below 40 once more than half of
those readings are, at about 15:37. If the sensor has been steady since before 14:29 and has reported in
the last 15 minutes, Evening starts then, and Activity says:

```
'Evening' started by light: 35 lx (the sun time was 17:29)
Entering 'Evening' · On
```

The Now page shows Evening's start as "15:37 · by light", and the sun time at 17:29 does nothing more. On a clear
day the smoothed light is above 40 at 17:29, and Evening starts at 17:29 as it always has. On other
days: a storm at 13:00 that has passed before the stretch opens changes nothing (one still on when the
stretch opens at 14:29 starts Evening at once); a five-minute dip at 16:30 does not move the smoothed
light far enough; a sensor that stopped reporting more than a judging time ago means Evening starts at
17:29; and a restart of Cadence at 15:30 on the overcast day delays the start to about 15:45, a whole
judging time later.

*What to expect of different sensors.*

- **A sensor that reports every minute** (or more often than the judging time) is what this is built
  for. The chapter starts a few minutes after the light crosses the number, and a dip shorter than
  about half the judging time does nothing, unless the sensor then goes quiet (below).
- **A sensor that reports only when the light changes, or every 20 minutes.** Cadence believes a
  sensor only for the judging time after a report, so with a report every 20 minutes the chapter can start by
  light only in the first 15 minutes after each report; a sensor that stays quiet in steady light is not
  believed in between. Home Assistant counts a report only when the value changes, so a sensor that
  sends the same number again and again is quiet to Cadence. With such a sensor expect the sun time more
  often. (**Judge the reading over** also sets how the sky smooths its own reading, so it is not a
  setting to change for this alone.)
- **A sensor slower than Stale after** (a report every 40 minutes, with **Stale after** at 30) drops out
  between reports while the sun is up, so after each report its reading has been live for a whole
  judging time only when that report is too old to be believed. It can start a chapter by light only once
  the sun is low enough for the sky to count its reading live at any age (below **Light by sun °**),
  shortly before the sun time of an evening start.
- **Known and accepted.** A sensor's last word is believed for one judging time. Cadence samples its
  last value again on every tick, so a sensor whose last report said it was dark, and that then goes
  quiet, can still start the chapter within a judging time of that report: the moment the stretch opens,
  at the **not before** time, or about half a judging time after the report. For example: bright every
  minute until 16:59, one report of 5 lx at 17:00, then nothing: Evening starts by light at 17:07. A
  start that sets, with a level of 0, never starts by light, since the light is never below 0. With
  judging set to 0 minutes, one reading is enough. When the sun event does not happen that day (far
  north, in summer or winter), the start's fallback time is used as the sun time, and the stretch is
  the three hours before it.

*"Outside now".* On the panel, beside the number, **Outside now: 1,240 lx** is the smoothed light, the
number a start by light would compare with, read when the panel opens or the switch is turned on, not
live. It does not say whether Cadence would believe it at that moment. If no light sensor is set, a line says
"No light sensor is set (Settings, Light levels): this will start at the sun time." If the sky has no live
reading at all (the sensor quiet for longer than **Stale after**, or unavailable), it says "The light
sensor is not reporting now." So the panel can still show a number that a start by light would not
trust: one from a sensor that has been quiet for longer than the judging time.

*A template with no start by light* behaves exactly as in 0.24.0 (apart from the one fix in the
changelog), and the update changes nothing that is stored.

Cadence only changes what a chapter explicitly says. If Coffee Bar starts a playlist and Breakfast
has no music, Breakfast changes the lights and leaves the music exactly as it is.

A chapter with one look simply shows its scenes. **Add a look** and the chapter becomes a short list of
decisions: each new look has an **If** line with its conditions, and the look you started with becomes
the **Default**, used when no look above it matches. The looks with conditions are checked top to bottom
and the first that matches wins. Conditions: the **light level** (any of the levels set under **Settings
→ Light levels**: Dark, Cloudy and Sunny to begin with), light/dark (*Light: dark* is the first level;
*Light: light* is every other), motion/quiet, occupied/vacant, asleep/awake, and any of the site's named
conditions (see *Conditions* below): **+ Condition** lists each one with **holds** and **does not
hold**, and on the look it reads as a choice of *Group in*, *not Group in*, or *Group in or not*, which
takes it off the look. A look whose named condition cannot be told (a calendar that could not be read
for more than 48 hours, say) is passed over, as if it did not match. A named condition that no longer
exists shows as **(missing condition)**; press it to take it off. **Show as a flow** opens a picture of
the whole chapter: its music and its looks, each as a question and what follows from it.

**Light levels** opens the building's light levels in a pop-up, without leaving the chapter: rename a
level, change where it begins and where it is fully reached, add a new one, and set how long the
reading is judged over and how long a level is kept. The levels belong to the whole building, so
every chapter sees the same list, and the pop-up saves them at once (the chapter itself is still
saved with the chapter's own **Save chapter** button). A new level changes nothing until a look asks for it. To make one
for a look in one step, press **+ Condition** on the look and choose **New light level…**: the level
you add becomes that look's condition. Choosing a named level takes the place of a plain *dark
outside* or *light outside* on the same look. The sliders icon beside a look's levels opens the same
pop-up.

The Default is the look with no conditions. It is the last resort wherever it sits in a template
saved by an earlier version: a look with conditions is always tried first.

A chapter whose looks all have conditions has no Default, and says so under its looks: "No default
look: when no look matches, the first one is used." That holds for named conditions too: when no look
holds, the first look comes on, even when it is a look whose own condition cannot be told or does not
hold. Give such a chapter a look with no condition if it should fall back to something else.

Templates made before 0.12 keep working as they are. A look with *Light: dark* matches the first
level, and the Default takes every other level, so a building with only a dark look and a
light look sees no change. Add looks for the levels in between whenever you like.

If **Change look while the chapter runs** is on, a change of light level or motion swaps the look
while the chapter runs. The music is not touched by such a change: it belongs to the chapter and
started when the chapter came on. Near the end of a chapter, and during a slow fade, a change of
light level waits (see *Sky* below). A named condition is followed the same way: a booking or a
calendar pick read, or a switch by hand in the Planner, swaps the look on the next check, also on a day
whose template is fixed. While the calendar cannot be read, a look goes by what it last said (see
*Conditions* below).
With the switch off, the chapter picks its look once, when it starts, and **keeps the look it picked**
until its next start, whatever a named condition says meanwhile. A look's conditions are judged for
the day the chapter belongs to: a chapter still running after midnight (carried over from the
evening, or marked **After midnight**) judges the evening's day, not the new date.

**A look for somebody who walks in.** With that switch on, a look that changes because somebody has just been
seen comes on at once, its keypad scene and its lamps. Give the night's chapter a look for *dark outside* and
*motion*, and whoever walks into the hall at three in the morning has light as they come in. When they have
gone the look goes back over the chapter's own fade. Every other change takes that fade too: the light
outside changing while people are there, a condition, a chapter coming on. It applies to every chapter that has
that switch on, a look for *motion*, and a motion sensor: its own, or the storyline's under **Settings → Sensors →
Building senses**. With none chosen a look for motion never comes on. A day that *runs only when occupied*
goes by its own sensor, and already lights at once for whoever walks in. Three things to know:

- Somebody who is there already when Cadence starts, or when the sensor or Home Assistant comes back, gets the
  look over the fade. The next one to walk in gets it at once.
- So does somebody who came while nothing could be sent, under a manual hold, say. (When Cadence is switched
  on by hand the look comes at once, whoever is there.)
- A motion sensor that is unavailable says nothing, and a look for motion then waits until it answers
  (motion seen just before still counts for the chapter's minutes).

### The Chapters page

**Chapters** is in the navigation between Templates and Scenes. The page has one table, listed by
name. Each row has a **⋮** menu at its end, and clicking a row opens the chapter on a page of its own,
with a back link to Chapters. The **+** at the top of the table makes a **New chapter** and opens it.
Changes made on a chapter's page are saved with its own **Save chapter** button (and **Discard**
drops them). If you have unsaved edits and try to leave, Cadence asks whether to discard them.

| Column | Shows |
|---|---|
| Name | The chapter's colour and name. |
| Looks | How many looks it has. |
| Fade | Its fade time, or a dash for none. It is left out on a narrow screen. |
| Music | A note and the name of what it first plays, or a dash for no music. It is left out on a narrow screen. |
| Used in | The templates that use it, with "×2" when a template uses it twice (for example "Standard day ×2, Quiet day"), "the default of Quiet day" when a template picks it as its default beneath the day, "the storyline's default" for the default beneath every day, or a dash when nothing does. "Unknown" means Cadence could not load what uses it, so it cannot tell; Delete is then left to try, and Cadence refuses it if something uses the chapter. |

The row menu has **Edit**, **Duplicate** and **Delete**. **Duplicate** makes a copy named after the
chapter with "(copy)" added, and opens it: a copy of "Coffee Bar" is named "Coffee Bar (copy)". This is how
one template gets a chapter that differs from the others. **Delete** asks you to press it again.

**A chapter that is used cannot be deleted.** That means a chapter that a template uses or picks as its
default beneath the day, that is the default beneath every day, or that a date uses from yesterday
onward (a date's own arrangement in the Planner). For a template, the menu says which, for example "Used
by the template Standard day.", and on the chapter's own page **Delete** is greyed out with the reason
beside it. The menu does not know about dates: when only a date uses the chapter, **Delete** can be
pressed, and Cadence then refuses it and names the dates. To delete a chapter, point its uses at another
chapter first, or remove them.

A chapter's page is the chapter editor (name, colour, fade, note, **Motion & behaviour**, looks, sky
timing and music, as described under *Chapters and variants*, *Sky* and *Music*), and under it
**Used in**: each template that uses the chapter, with the starts of its uses. A line above the
editor says "Changes here reach every template that uses this chapter." while a template uses it.

**Scenes and chapters.** A Cadence Scene that any chapter's look uses cannot be deleted, including a
chapter that no template uses; the Scenes page then says "Used by the chapter" and the chapter's name.

**Tidy up after the upgrade to 0.20.** The first start of 0.20 moved every chapter of every template
onto this page (see below), so a building that had written the same chapter in several templates now
sees each once. Look through the page once: where two chapters are really the same thing with a small
difference you do not need, open a template, pick the chapter you want to keep for that use, and then
delete the other one here.

**What the upgrade did.** It ran once, at the first start, and changed nothing the building is doing.

- Every chapter in every template became a chapter in the list.
- Chapters that were the same in everything a chapter holds (name, colour, note, looks and their
  conditions, **Change look while the chapter runs**, motion sensor and hold time, sky timing, fade
  and music) became one chapter, used by each of those templates.
- Two different chapters with the same name both stay. The later one is renamed with its template's
  name in brackets, such as "Daytime (Weekend)", or with a number if that is taken too. The
  **Activity** page says each time this happened. From then on the new name is what the status
  sensor (`sensor.cadence_chapter`) and the timeline show while that chapter runs.
- Dates from two days ago onward, and the chapters they had of their own, were moved the same way.
  Older dates keep the copy they have.
- Starts, holds and on/off stayed with each template's use, so the chapter that is running is still
  the chapter that is running.

The upgrade is one way. Version 0.19 cannot read templates saved by 0.20, so to go back to 0.19 you
need a backup taken before the update.

### The Templates page

The page has two tables, **Templates** and **Rules**. Each row has a **⋮** menu at its end, and
clicking a row opens it on a page of its own, with a back link to Templates. Changes made there are
saved with the page's own Save button. If you have unsaved edits and try to leave (a link, the
navigation, the browser's back button, closing the tab), Cadence asks whether to discard them. A
press in the first moment after a page opens is ignored, so a double-click on a row cannot press a
button on the page it opens.

**Templates table.** The default template is listed first, then the rest by name.

| Column | Shows |
|---|---|
| Name | The template's colour and name, and a *default* tag on the default template. |
| Chapters | How many chapters it uses. |
| Used by | *Default*, *Away mode* and how many rules name it, or a dash. |
| Last ran | When it last ran (see below): "Today 05:32", "Yesterday 22:10", "3 Dec", "3 Dec 2025" for another year, or "Not yet". Hover for what picked it. |

The row menu has **Edit**, **Inspect**, **Duplicate**, **Make default** (on the default
template it is **Stop using as default**, which asks you to press again to stop, and a line under it says
that days no rule takes will then run nothing), and **Delete**. Delete asks you to press it again. It is unavailable for the default
template, for a template a rule uses and for the Away template, and the menu says which, for
example "Used by the rule Camp week." The second press must come a moment after the first, so a
double-tap does not confirm.

**Inspect** opens a pop-up, read only: when the template last ran and what picked it (the default
template, a rule and what matched, a choice for the day, or Away mode), its ten most recent runs,
what uses it, and the chapters it uses with their start times. **Edit template** in the pop-up goes to the
template's page.

**Rules table.** Rules are listed in the order they are checked: the first that matches takes the day. A
day no rule takes runs the default template; with none set, it runs nothing, or the default beneath
every day when there is one (the page then says so in each of these places). The columns are the number,
the name (with a *paused* tag), the template it applies and when. The row menu has **Edit**, **Move
up**, **Move down**, **Pause** or **Resume**, and **Delete** (press again). Moving, pausing and deleting
are saved at once.

A rule's conditions are a calendar event, a day of the week, a date range, a sensor on or off, a number
above or below, and any of the site's named conditions (see *Conditions* below), each with **must** or
**must not**. The add buttons list the named conditions first, by name, then the other kinds; in a
condition's kind list they are under **Conditions**, the rest under **Other kinds**. A named condition
that no longer exists reads "(missing condition)", with "This condition no longer exists. Pick another,
or remove this one."; the rules table then says "a condition that was removed", in the warning colour.

Under the rules table, **Rules may take today until** sets the time after which today's template is
settled (each storyline has its own). Until then the rules are checked on every tick, and the
first rule that holds takes the day. A day taken by a rule made of calendars, dates and days of the
week alone (no sensor in it, nor in any rule above it, nor in a named condition they use) still
**follows the calendar until this time**: each time the calendars are read, and whenever the rules,
the named conditions or the calendars are saved changed, the day is judged again, and if another rule
now takes it, or none does, or the rule that took it has had its template or what it sets beside the
template edited, the decision is replaced. What the old rule set beside the template
(occupied, its note) is taken back where the day still holds it, the new rule's is applied,
and Activity says what changed and why (`2026-12-24: now 'Standard day' (Booked), was 'Vacant'
(Weekdays): calendar: Group visit, from the next chapter`). The new template comes in from its next
chapter today, as **From the next chapter** does, or at once when it has no chapter left to start
today. (A day that no rule had yet is another matter: the rule that takes it brings its template in at
once.) A day taken by a rule that reads a sensor (or with one above it) is settled as soon as it is
taken.

**After this time today is fixed.** A booking made, moved or cancelled later in the day does not change
it, and nor does a rule edited then. A person can: choose a template for today in the Planner, or switch
a condition for it where that changes which rule has the day. A day that no rule took stays on the default
template, for the night that runs on past midnight too, and the Planner goes on showing it so.

**A fixed day says when the calendar would now give something else.** Say today is fixed on "Standard
day", for a group, and the group cancels at two in the afternoon. Today in the Planner then says "The
calendar and the rules now give 'Vacant' (Weekdays); today stays as decided. To change today, choose a
template here.", the week shows a ⚠ beside today's template (hover it to read the line), and Activity
says it once. It goes again when the calendar and the rules agree with the day, when you choose a
template for today, and at midnight. It shows only where a rule reads a calendar, and not on a day taken
by a rule that reads a sensor (or with one above it). While a calendar cannot be read the line stays as
it was.

**Which time to choose.** Think of a booking that comes in, or falls away, on the morning itself:

- **Noon**, as it is to begin with, lets the morning put today right: a booking made at eight for this
  afternoon still counts, and so does a cancellation.
- **A very early time**, such as 00:30, is as good as deciding when the day begins: what happens on the
  calendar that day is only said, and a person changes today. It also leaves little room to recover.
  If the calendar cannot be read at midnight and Cadence was restarted in the meantime, the day is fixed
  on the default template at 00:30, and stays on it when the calendar answers at 00:45.
- **00:00** leaves no time at all: no rule takes a day by itself, whether it goes by the calendar, a date or
  a sensor, and every day runs the default template unless you choose one. A condition switched in the
  Planner still counts, on the day or set ahead, when it changes which rule would have the day: "Group in"
  switched on for tomorrow, with nothing booked, gives tomorrow to its rule as the day begins. With a group
  booked already it changes nothing, and the day stays on the default: choose the template then. (For the
  days ahead the Planner still shows what the rules would give.)

**When a calendar cannot be read,** the rules go by what it last said, for up to 48 hours, and the day
says "as last known: the calendar could not be read" (see *Conditions* below). A day that nobody could
judge before this time, because the calendar, Home Assistant or Cadence itself was away, is judged once
as soon as Home Assistant is there again, by the calendar and dates alone. (This is where a rule reads a
calendar; otherwise the day stays on the default. And after a restart nothing is known of a calendar
until it answers: when Home Assistant is back before its calendars are, after a power cut say, the day
stays on the default too.)

While a rule above the one that would take the day cannot tell (a calendar it reads has not answered and
nothing it said before counts any more, or a named condition in it cannot be told), the day is not decided:
a decision already made stays, and with none the day runs the default template until it can be told. A rule
that waits only for a plain sensor's answer holds nothing back.

The time is saved when you leave the field or press Enter with a new time (an emptied field goes
back to the time it had), and a message says "Saved". A template chosen by hand in the planner wins
over any rule, and nothing above touches such a day. With no default template set, a line under the templates table says that days no rule takes run nothing. A day counts as occupied (for variant conditions) when a template runs on it, unless a
rule or the planner says otherwise.

**Checking the rules.** Under the rules are two folds, closed until you press them. Both go by the rules as
they are saved, and only read: nothing is decided, saved or sent.

- **Try an event.** Type a **Title** (and, when a rule looks at them, a **Location** or
  **Description**), choose a **Calendar** or leave **Every calendar**, set the **Date** and **All-day**,
  and press **Try**. Cadence answers for a day with that one event on it: for each rule whether it
  holds, and why, and then which would have the day, for example "Group in would take the day: Standard
  day." or "No rule would take the day: Vacant, the default." A rule that reads a sensor cannot be told
  before the day, so the line may end with ", unless Guests does on the day". A paused rule is tried
  too, marked *paused*, and never takes the day. Switches and choices made in the Planner are not
  counted, nor is what is really on the calendar that day. For a calendar pick (see *Conditions* below)
  it says what the title switches: `Read as a calendar pick: "Vacant" switches Group in off.` A misspelt
  one is found out here: `Read as a calendar pick, but no condition has the word "Vacnt": it switches
  nothing.`
- **On the calendar, the coming 28 days.** For each rule, the events from today on that count for it,
  with the day, the calendar and the title (not on a day the rule fails for another reason, a day of the
  week say). A note says where the rule does not have the day after all ("another rule has this day", or
  "this rule does not have this day") and where it has a day with no event of its own: "this rule has
  this day through a calendar pick". Under them, **Calendar picks** lists each pick and what it does:
  "switches Group in off", "switches nothing: no condition has this word", or that another entry or the
  switch in the Planner wins over it. An event is marked "as last known" while its calendar cannot be
  read, and a calendar of which nothing is known is named at the foot. The list shows the calendars as
  Cadence last read them (at most 15 minutes ago, while they can be read), when you open the fold and
  again when you change a rule on the page.

A new rule is best made **paused** first: it takes no day, and the second fold then lists what it would
match ("What it would match if it were on."). When the list is right, resume it.

**What Last ran means.** A template has run when one of its own chapters comes on while Cadence is
driving the lights, or when the default beneath its day runs. On an ordinary day that is when the
day's first chapter starts, not at midnight, unless the default is running at midnight: then it is
midnight. When a rule, a choice for the day, a `template` command or Away mode swaps the day's
template, it is when the new template's chapter, or its default, comes on. A change *from the next
chapter* is recorded when that chapter starts. When the default is running and the new template has
the same one, it is recorded straight after the change instead; only a default that began that same
day and whose look is not on, as in an empty building, still waits for the chapter. It counts on dry
run, and on a *run only when occupied* day when nobody came in. It does not count while Cadence is
switched off, while yesterday's last chapter is still running, on a day with its own chapters, or for a
template that was chosen but replaced before it had run in any of these ways. Cadence keeps the last
20 runs of each template, and begins from version 0.15.0: until a template next runs it reads
"Not yet". Deleting a template deletes its runs.

### A template's page

The page opens with the template's name, description and colour and, under them, **Run only when
occupied** and **Default beneath the day** (with, when there is a default, its own or the storyline's,
**Lamps a look does not name**). Below that is the day as a **slate**, with a panel for the chapter you
pick beside it (below it on a narrow screen), and the page's own **Save template** and **Discard**
buttons.

The slate is a 24-hour day drawn as a column, midnight at the top, with each chapter the template
uses as a block from its start to the start of the next one, or to its own end when that comes first.
A block shows its chapter's colour and name. The template does not hold the chapters' looks, fades or music: those are on the Chapters page.

- **Pick a block** to open it in the side panel. The panel has **Chapter** (which chapter this use
  is; change it to point the use at another), **Starts**, **Ends**, **Hold**, **On in this template** and, with music, **Change the music at once**,
  with a short summary of the chapter's looks, fade and music, **Edit chapter** (to the Chapters
  page) and how many templates use the chapter. Changing **Chapter** for the use that is running now
  changes the lights only if the new chapter's look differs, and the new chapter's music does not
  start until that chapter next starts. **Remove from template** takes the use out of this
  template and leaves the chapter in the list. With nothing picked the panel says "Pick a chapter on
  the day, or add one."
- **Drag a block's top edge** to move a start that is a clock time. Other kinds of start (sun,
  sensor) are set in the panel. **Drag a block's bottom edge** to move its end when it has a clock
  end that comes before the next chapter's start; otherwise it moves the next chapter's start. A drag
  never makes an end: set one in the panel.
- **The default beneath the day** is a grey band under the whole day, named once, with the chapters
  drawn over it. Where no chapter runs, the band shows what runs: the time after a block's end, and
  before the first chapter. A template with no default leaves the time after an end empty.
- **An end that waits for a condition** is drawn as a hold's tail is: hatched, from its earliest time
  to its latest (or the next start), with "ends when the building is asleep, by 23:30" on hover, or "Ends
  when the building is quiet, between 21:00 and 04:00".
- **Add a chapter** with the **Add chapter** button under the slate, or by right-clicking the slate at
  the time you want ("Add a chapter at 07:30"). Both list the chapters by name and
  **New chapter…**, which asks for a name, makes the chapter on the Chapters page (empty, to be
  filled in there) and uses it here. A chapter added from the button starts at 12:00; from a right-click
  it starts where you clicked.
- **A hold** is drawn as a faint hatched tail in the chapter's colour, from the start of the next
  chapter down to the hold's hard end, labelled "can hold until 01:30": the chapter may still be going
  there, and the next chapter waits while it does.
- **A start that waits for a condition** (a sensor, motion, asleep) is drawn with a hatched span at
  the top of the block, from its earliest time to its latest, with "Starts between 06:00 and 06:45,
  when its condition comes" on hover.
- **A start by the sun with a light level** (see *Starting sooner, by light*) keeps its block at the sun
  time, reads "17:29 or sooner", and has a hatched stretch just above the block, from when it may start by
  light up to the sun time (on the Now page's track the stretch is to the left of the block). A day
  already past draws neither.
- **The time before the first chapter** is greyed, "Carried over from the day before": whatever the
  day before was running goes on until the first chapter starts.
- **Chapters after midnight** (marked **After midnight**) are drawn below a **Midnight** line under the
  day, with "+1" after their time, up to where the night runs (the next day's first chapter, at most 36
  hours down). They are not drawn as carried over at the top.
- **Chapters switched off** are not drawn. They are listed under the slate after "Off in this
  template:", with their start; pick one to turn it on again.
- **The keyboard.** Each block can be reached with Tab and opened with Enter or Space.

The drawing is the day as the Planner would draw it, so a start at sunset sits where sunset falls (with
a light level, its block is at the sunset and the stretch before it is the time it may start sooner).
It refreshes a moment after each change; "The drawing could not be refreshed." shows if it cannot.

### The Planner

The Planner shows a week of days side by side, each a column of its chapters from midnight to
midnight. A day that simply follows its template sits behind a pale sheet with the template's name.
Click the sheet once to open the day. Double-click it (or double-tap it) to show the day's chapters
on the grid instead, where you can drag a chapter's start or right-click it; a double-click does not
open the day. A click on a day's heading, or on a chapter that is showing, opens the day too.

**The template comes first.** A day opens in a pane over the week, and its first section,
**Template for this day**, lists every template: the default first (with a *Default* tag), then the
rest by name, each with its colour and description. The one the day runs is marked, with how it got
there: *chosen* (picked for this day), *set by a rule* (and which rule), or *by default*. A day that rests
on what a calendar last said, because it cannot be read now, says so in the rule's reason: "as last known:
the calendar could not be read". For a day on the default the words show when you hover the template's
name in the week, for today only while the day may still change.

- **Picking a template saves it at once.** Nothing else about the day changes, and there is no need
  to press **Save day**. A message says what happened, and the week behind the pane shows the change.
- **Back to automatic** shows when the day's template was chosen by hand. It hands the day back to
  the rules, then the default template.
- **A day with its own chapters** still shows the list. Choosing a template replaces the day's own
  arrangement of chapters, so the row asks you to press it again.
- **Notes you have not saved are kept.** If you have changed the day's notes and then pick a
  template, they stay in the pane, waiting for **Save day**. **Save day** never changes the
  template: it keeps the one you picked.

**Today asks how to switch.** A template picked for today changes what the lights do, so a pop-up
asks how, with the same choices as the phone:

| Choice | What happens |
|---|---|
| Now | The new template's look comes up at once. |
| Fade over N minutes | The new look fades in over 2, 5, 10 or 20 minutes (5 to begin with). |
| From the next chapter | The lights stay as they are until the new template's next chapter starts. Into a template that runs only when occupied, that mode starts at once, so lights that are on fade off after the quiet time if nobody is seen. |

**Keep music as is** leaves the music alone, whichever choice you press. The pop-up also warns you
before you switch:

- If the template runs only when occupied, it says the lights come on only when someone is there.
  Switching to it never lights an empty building (see *Changing today's template* below).
- While Cadence is switched off, so that the change would do nothing yet, it says so in place of the
  three choices ("Cadence is off until 06:46. Nothing changes by itself until then."). Its one button,
  **Set for today**, saves the choice, and the new look comes up when Cadence is on again.

The message after the switch says what it did: for *From the next chapter*, which chapter of the new
template takes over and when; for a template that runs only when occupied, why the lights stayed as
they were. A template picked for any other day is saved straight away, with no pop-up.

**Conditions for the day.** On a site with named conditions (see *Conditions* below), the pane has a
**Conditions** section after **Template for this day**. Each condition shows its name, whether it
**holds**, **does not hold** or **cannot tell** for that day, and why: "calendar: Group visit",
"switched on by hand", "switched off by the calendar: Cadence: Vacant" for a calendar pick, "not
switched on" for one that is by hand only, "it reads a sensor, so it can only be told on the day" for a
day other than today, or the calendar that could not be read. While a calendar cannot be read this goes
by what it last said, for 48 hours. (For today while Home Assistant is not connected, a condition that
reads a calendar cannot tell: "calendar not loaded", or "the calendar could not be read" for a calendar
pick. The rules cannot tell then either.) Under it, **On for this day**, **Off for this day** and **From
its own rules** switch the condition by hand for that date (a past day shows no switch). On a day with a
calendar pick for the condition the last one reads **Not switched here**: with no switch in the Planner
the condition goes by the pick.

- A switch is saved at once, for the whole site: every storyline sees it. A message says what was done
  ("Group in: switched on by hand for Fri, Dec 25"), and Activity says it too ("Group in: switched on
  by hand for Dec 25").
- It overrides the whole condition, sensors and calendar picks included, for that date only. **From its own
  rules** (or **Not switched here**) takes the switch away again.
- When the calendar has a pick that says the opposite, both are shown: `The calendar says otherwise:
  "Cadence: Vacant" (north_hall). The switch here wins.` Two picks for one day that disagree read `Two
  calendar entries disagree: "Cadence: Occupied" and "Cadence: Vacant". On wins.`
- A switch can be made for any day ahead and up to seven days back. Switches for dates more than a week
  past are forgotten.
- For today, the switch is taken into account on the next check, even after **Rules may take today
  until**, because a person made it. The day's template changes only if the switch changes which rule
  takes the day, from the new template's next chapter, or at once when it has no chapter left today. A
  switch that changes no rule changes nothing at all, so it cannot bring in a booking made after that
  time. Nor can it act on one cancelled after that time: "Group in" switched off then is what the
  calendar says already, so the day stays, and choosing a template is what changes it. While a rule
  above cannot tell, the switch waits until it can. (Until **Rules may take today until** a rule goes by
  what its calendar last said, so the switch does not wait for a calendar that is out; after it, it
  does.) A day whose template was chosen by hand is not touched; **Back to automatic** then takes the
  switch into account at once.

On a day whose template was chosen here, or that has its own chapters, no calendar pick decides
anything. Where there is one, a line under the templates says so: `The calendar has "Cadence: Vacant"
for this day; what is chosen here wins.`

A day heading in the week, and a day in the month pop-up, carries a small hollow ring when a condition
is switched for that date, by hand or by a calendar pick; hover it in the week to read which ("Group in
switched off by the calendar, Wedding switched on by hand").

While a rule that could still take a day cannot be judged yet, a line under the templates names it.
When every such rule waits for a sensor, which is read only on the day itself, it says "May still
become: Choir practice (Standard day) — sensor rules are checked on the day." When one cannot be told
for another reason, the line says why, in the words of the conditions' answers: "May still become: Camp
days (Standard day) — some rules cannot be told yet (calendar not loaded)." (with "; sensor rules are
checked on the day" added when some others wait for a sensor). A coming day whose calendar cannot be read
now, but was in the last 48 hours, does not wait for it: it is judged on what the calendar last said.

While today's or a coming day's template was taken by a rule made of calendars and dates alone and
**Rules may take today until** has not passed, a line under the templates says so: "May still change
until 12:00." (see *The Templates page* above). It shows only on a site with named conditions. Once that
time has passed, today says instead when the calendar and the rules would now give it another template
("today stays as decided", on any site with a rule that reads a calendar).

**Refining comes second.** The day's chapters, **Customise** and **Reset**, and the *Run only when
occupied* switch of a day with its own chapters sit in a fold at the foot of the pane, **Refine this
day's times and chapters**. It starts closed. It starts open when the day already has its own
chapters, and when you opened the day from a chapter. **Customise** gives the day its own
arrangement: a list of the template's chapters, the same chapters from the Chapters page, that this
date can arrange for itself; dragging or right-clicking a chapter on the grid does the same in one
step. **Reset** puts the day back on its template. Chapter changes and the notes are saved
with **Save day**; occupied or vacant is saved as you press it. Closing the fold does not lose
anything you have changed inside it. If you have changes not yet saved and leave the Planner (for
example with **Edit chapter**), Cadence asks whether to discard them. Closing the pane does not ask:
its changes are dropped.

**A date's own arrangement is made of chapters from the list.** It is a temporary template for that
one date. For each chapter on it you can change which chapter it is (**Chapter**), **Starts**,
**Hold** and **On this day**, and take a chapter away with **Remove chapter**. To add one, press
**Chapter** under the list, or right-click the day on the grid and choose **Add chapter here**; both
offer the chapters on the Chapters page by name. **Duplicate here** on the right-click menu of a
chapter uses it again from the time you clicked. What a date cannot do is change a chapter's looks or
music: those are the chapter's, changed on the Chapters page for every template and date that uses
it. To give one date different looks or music, make a copy of the chapter there and pick the copy
for that date. A look can still be **forced** for one date: a chapter with more than one look shows
**Force variant** with **Auto** and each look, and the look you pick is used for that date.

A date's own chapters keep their chapter in the list in use: a chapter used by a date from yesterday
onward cannot be deleted from the Chapters page.

**Defaults and ends in the Planner.** Each day is drawn as the template's slate is, the default beneath
it as a grey band and each block ending where its chapter ends. A day that follows its template shows
the ends but cannot move them; a day with its own chapters can drag a clock end by the bottom edge of a
block. The morning after a chapter whose end waits on a condition shows that chapter carried over until
the end's "at the latest" time at the most, or not at all when that time is before midnight; a chapter
with an end is drawn so into a day with no chapters too. When a date is given its own chapters it takes
the template's default and its **Lamps a look does not name** choice, as it takes the occupancy
settings; they are kept with the date. When the date goes back to its template (**Reset**, or a template
sent to it in place of its own chapters), they go with its chapters. Setting a template's default to
**None** sets **Lamps a look does not name** back to leaving them as they are; with a default beneath
every day there is no None, and the choice stays.

### Music

Music belongs to the **chapter**, not to its looks. It is set once, under **Music** in the chapter
editor (on the Chapters page), and it starts once, when the chapter comes on. A change
of look during the chapter, someone walking back into an empty building or a look picked by hand
leaves it playing. A chapter with no music leaves whatever is playing alone.

A chapter's music has two halves:

- **What plays**: **Play on Spotify** searches playlists, albums and artists through the SpotifyPlus
  integration and plays the chosen one on a Spotify Connect device (or the active one), optionally
  shuffled. Set the SpotifyPlus player under **Settings → System → Connections** or let Cadence detect it.
  **Resume**, **Pause** and **Stop** act on a player.
- **Zones, fades and inputs**: **Fade volume** ramps a player to a percent over N minutes, from the
  current level or from zero (a fade from zero is how music comes in). **Set volume**, **Mute**,
  **Unmute** and **Select source** cover the Bose CSP zones; the *For every Bose CSP zone* buttons
  add an action for every zone at once.

The pencil opens both halves in one pop-up.

**Music choices** let a chapter play something else on some days. The button is **Add a condition**;
it adds an **If** line above the chapter's own music, which becomes the **Default**:

- A music choice has a name ("Christmas"), one or more conditions that must all hold (a date range, a
  day of the week, a calendar event, a sensor being on or off, a number above or below, or one of the
  site's named conditions, or its opposite: see *Conditions* below) and its own music. A date range
  written as `MM-DD` repeats every year: `12-01` to `12-26`. The pencil on its line (**Edit this
  condition**) opens it.
- **What plays** is the music choice's own unless *Same as the chapter* is on.
- **Zones, fades and inputs** are the chapter's by default: the box on the music choice's line stays
  ticked. Untick it and the editor opens with a copy of the chapter's to change. Ticking it again
  goes back to the chapter's; the copy is kept in case you untick it later.
- Music choices are checked top to bottom **once, when the chapter comes on**. The first that holds is
  used; otherwise the Default. A sensor is read at that moment only: the music does not change
  part-way through a chapter. A calendar that cannot be read at that moment counts as it last said, for
  48 hours. A music choice that cannot tell (there is nothing the calendar said that still counts, say) is
  passed over, and is not tried again during the chapter, even when the calendar answers a minute later.

Each track shows a subtle strip along the bottom: a tinted band while something is playing (from a
Spotify/play action to the next pause/stop), a line following the target zone volume (fades ramp
it), and a dot at each chapter that changes the music. The strip and the dashboard cards show the
music a day will get, so a December day shows the Christmas playlist. For a day other than today a
music choice on a sensor cannot be told in advance and is passed over.

**Starting a chapter by hand** with no look chosen (*Apply now* or *Re-apply current chapter* on the
Now page, a card's start button) starts its music again, which is also the way to retry music that
Home Assistant refused. (With a speaker chosen, a playlist that is playing already plays on; see *From one playlist to the next*.) Picking one of the running chapter's looks by hand changes the lights only.
After midnight, while yesterday's last chapter is still the one running, both go to that chapter, also
when today has a chapter of the same name later on.

**From one playlist to the next** (from 0.34.0). Choose the **Speaker that plays the music** under Settings → System →
Connections, and a change of music goes like this:

- The chapter starts on time, lights and all. Its music, volumes included, waits for the song that is playing to end, 10 minutes
  at most. The speaker fades down over the song's last seconds, the new playlist starts, and the speaker fades back up to the
  volume it had. How long a fade takes is **Fade between playlists** beside it: 20 seconds to begin with; 0 changes without one.
- **Change the music at once**, on a chapter's place in a template or a day, does not wait. Nor does a person who answers **Now** when
  a dashboard card asks.
- With nothing playing the music starts at once, and fades up.
- A playlist or album that is playing already plays on. So does whatever plays when the chapter has no music. (A playlist not
  started through SpotifyPlus cannot be recognised, and starts again.)
- While music plays, a zone goes to its chapter's volume from where it is, and one that is there already is left alone. A fade *from
  zero* is for a start in silence.
- **Somebody pauses the music while it waits:** it stays paused, and the change is dropped. **Somebody turns the speaker's volume
  during the fade:** their volume stays, and the playlist still changes.
- Another chapter that starts meanwhile, with music of its own, takes over. **Back to schedule** drops what the early chapter still waits for. Switching Cadence off drops the change, and gives the
  speaker its volume back at once. A restart goes on with it.
- When the music does not stay on after it was started, it is started once more; then the timeline says that it did not start.

**Starting the next chapter early** (from 0.33.0). A chapter of today that is still to come can be started before its time, from
the button **Skip to …** on the dashboard cards, or from the Now page and the Planner. It then *is* the running chapter:

- It stays on until the chapter after it starts, or until its own end. When its own time comes, nothing happens.
- The chapters it jumped over do not run that day.
- Its music is what it says: its playlist and volumes, or, when it has none, what plays is left alone.
- It ends a manual hold, and counts as somebody being there on a day that *runs only when occupied*.
- A chapter that waits for a sensor, or is kept waiting by the one before it, can be started too.
- A restart of Cadence changes nothing about it. Changing today's template at once ends it.

**Back to schedule**, on the cards, takes it back: the chapter that would be running now comes up at once. Only a chapter still
to come can be started. One that is over is refused, and so is tomorrow's.

**Which look comes up then.** A chapter started early gets the look that is right for it, as at its own time. When the chapter that
is running is applied again with no look chosen, Cadence picks one as for a day that is not occupied, with nobody
seen and nobody asleep (on a day that *runs only when occupied*, as if somebody had just been seen). The light outside
and the named conditions count as ever. So where a chapter has a look for an occupied day, for motion or for people
asleep, the press can bring another of its looks than the one that is right. A chapter that changes look while it
runs is put right at Cadence's next check, seconds later, over its fade; one that picks its look once keeps it until
the next chapter. Press the look itself on the Now page to have that one.

**Upgrading from 0.12 or earlier.** Music used to sit in Cadence Scenes. At the first start Cadence
moves it onto the chapters whose looks used those scenes, once, and says what it did in the Activity
log:

- When every look of a chapter had the same music (the usual case), the chapter gets it.
- When the looks differed, the chapter gets the music of the look that had the most, and the log
  names the chapter so you can check it.
- A scene that held nothing but music is taken out of the looks. It is left on the Scenes page for
  you to delete.
- The scene a template turns on when the building empties (*Run only when occupied*) keeps what it
  did to the music: its mutes, pauses and volume changes become extra service calls on that scene.

### Sky

Cadence picks each chapter's look from the **light level** outside. A light level is a name for how
bright it is: **Dark**, **Cloudy** and **Sunny** to begin with. They are set under **Settings →
Light levels**, where you can rename them, change their numbers and add more (a *Bright overcast* between
Cloudy and Sunny, say). The levels run dimmest first. The first is dark and has no numbers; every
other level has a **band**.

**Adding a level.** Type the new level's name beside **Add a light level** and press it. The new
level goes in as the brightest; to put it between two others, give it a band between theirs (for a
*Bright overcast* between Cloudy and Sunny, 150 to 250, say). When you save, the levels are put in
order of **Begins at**, and the page shows them in that order. A level whose **Begins at** or
**Fully reached at** is empty stops the save, with a message naming it. A level's name can be
changed at any time; the key Cadence stores for it is made from the first name and never changes.

**Bands.** A level's band runs from **Begins at** to **Fully reached at**, in lux. The first
settings are Cloudy 10 to 90 and Sunny 300 to 500. Going brighter, Cadence moves up to a level only
once the light is past the top of its band, and going dimmer it moves down only once the light is
below the bottom of the band. Between the two the look stays where it is, so a passing cloud does
not make the lights flap. Buildings upgrading from 0.11 have their old thresholds turned into
bands: Dark below 30 became a band of 10 to 90 for Cloudy, and Sunny above 400 a band of 300 to
500 (a building with other thresholds gets bands around them).

**The reading is smoothed.** Cadence does not react to one reading of the sensor. It uses the
middle value of the readings over the last **Judge the reading over** minutes (15 to begin with),
so a single bright flash or a shadow is ignored.

**Staying put.** Once the light level has changed, it stays at least **Stay at least** minutes (30
to begin with) before it changes again in the middle of the day.

**A chapter's own timing.** These two times, **Stay at least** and **No change in the last (min) of
a chapter**, are the building's. A chapter can have its own: open the chapter's **Motion &
behaviour** and turn off **Sky timing: same as the building**. A pop-up opens on a copy of the
building's two numbers; change them and they are saved with the chapter. A long daytime chapter can
keep a level for an hour, an evening chapter can follow the sky within a few minutes. Turn the
switch back on to return to the building's. What counts as each light level is the building's
either way, and so is how long the reading is judged over. While a chapter with its own timing
runs, the building's light level itself (on the Now page and the cards) moves at that chapter's
pace. The switch is shown only while **Change look while the chapter runs** is on.

**Dawn and dusk.** The sun decides the time of day. Below **Dark below sun °** it is night and the
level is the first one, whatever the sensor says. From there to **Dawn and dusk end at sun °** the
sun is low, and Cadence moves the level one way only: up in the morning, down in the evening. This
keeps a low, bright sun or a dark sky near the horizon from making the lights go back and forth.
Above that elevation it is day, and bands work both ways as described above. The minimum stay does
not apply at dawn and dusk.

**Change with the sky.** Each band has a setting for dawn and dusk. *Change when it is reached*
changes the look at the top of the band going up and at the bottom going down, as in the day.
*Change with the sky* is for the long slow changes of light at dawn and dusk. In this version the
look changes once, at the middle of the band, and in one direction only. For Cloudy (10 to 90) the
middle is about 30 lux, and for Sunny (300 to 500) about 387 lux. The middle of a band is not the
plain average: the eye judges light by ratio, so the middle is the number that is as many times
above the bottom as the top is above it. For 10 to 90 that is 30, which is three times 10, and 90 is
three times 30; the plain average, 50, would sit too near the top. Sliding smoothly between two
looks comes with Lutron Scene Fade 0.2. A band that is half crossed when dawn ends is still crossed
at its middle later that day. That holds too on a morning whose dawn Cadence did not see, because it
or Home Assistant was down through the night or through dawn.

**Two quiet rules.** A new light level never moves the lights in these two cases. Nothing is lost:
when the wait is over, the look comes up for whatever the level is then.

- *During a slow fade.* While Cadence is fading the lights on purpose (a chapter's fade, a change of
  look within a chapter, a change of template, the fade back to the away lights), the look stays as
  it is. When the fade has landed, the look
  follows the level at once.
- *Near the end of a chapter.* In the last **No change in the last (min) of a chapter** minutes
  (30 to begin with, or the chapter's own number when it has its own sky timing), or the length of
  the chapter's own fade if that is longer, before the next
  chapter starts, the look stays put, because the next chapter is about to change it anyway. A
  next chapter that is waiting for a sensor counts from its hard start; with no hard start it is
  not known when it begins, so the rule does not apply. The same goes for a chapter that is being
  held past the next one's start. A chapter that ends at a set time (a clock or sun end) counts
  from that end when it comes first. An end that waits for a condition is not known until it comes,
  so it does not count, and a look may change in the minutes before it.

When a look is held back like this, the sky shows the level it is really in; the look is still the
one that was chosen before. The Now page says "holding until the next chapter" (or "until this
change has finished") only when the new level would bring another look, and not while *Run only
when occupied* has the building's lights off.

**If the light sensor goes offline.** If the sensor is unavailable, or its reading is older than
**Stale after** minutes (counted only once the sun is above **Light by sun °**; below that, as at
night, the sensor reads zero and says nothing), Cadence first waits: the level is kept as it is for
**Judge the reading over** minutes, so a sensor that drops out for a moment (Home Assistant
restarting its integrations, say) changes nothing. If the sensor is still offline after that,
Cadence follows the sun instead: dark while the sun is low, and **Without a sensor use** (Cloudy to
begin with) once it is up. The sun alone never goes brighter than that level and never takes a
brighter level down in daylight. Night is the exception to the wait: below **Dark below sun °** the
level is the first one at once. Once the wait is over and Cadence has begun to follow the sun, it
writes "light sensor offline, following the sun" in the Activity log, and "light sensor back" when
the sensor returns, and journals both; a dropout shorter than the wait writes nothing. During the
wait, Now and **Settings → Light levels** give the reason "sensor offline; waiting 15 min"; once the sun is
followed they say "light sensor offline, following the sun". When the sensor returns, Cadence waits until its readings cover **Judge the reading
over** before it follows them again, and the level stays as it is meanwhile. The phone view does not
list the light sensor's dropouts yet (see the dashboard card below).

With no lux sensor chosen at all, the sun does the work, at once, with no wait. Here too it never
goes brighter than **Without a sensor use**: with the first settings, a building with no sensor is
Dark or Cloudy, never Sunny.

**Light by sun ° (no sensor)** (3° to begin with) has two jobs. Without a sensor, Cadence goes from
dark to **Without a sensor use** when the sun is half-way between **Dark below sun °** and this
number: 0° with the first settings, the middle of -3° and 3°. In the evening it goes back to dark
when the sun drops below that same point. And a reading that has not changed for **Stale after**
minutes is only counted as stale when the sun is above this number. A start by light allows no such
exception: the sensor must have reported within the judging time, whatever the sun's height.

**Home Assistant not answering.** While Home Assistant is not answering (a restart, say), the light
level is kept as it is. That is not treated as the light sensor going offline. When Home Assistant
answers again the readings start afresh: the readings from before are not used, and the level is
kept until the new ones cover **Judge the reading over**, as after a Cadence restart. A light sensor
that was already offline, with the sun followed, is not waited for again, and nothing more is
written about it.

**After a Cadence restart.** The level is saved and kept, and so is the time of day (night, dawn,
day or dusk), so a restart in the morning is not taken for a new morning. The sensor is not followed
again until its readings cover **Judge the reading over**. A sensor that goes offline at the restart
is waited for that long before the sun is followed; one that was already offline, with the sun
followed, stays so, with no new wait and no second Activity line. A restart changes nothing by
itself.

**Starts by light** read the same sensor and the same **Judge the reading over** time, but decide only
whether a chapter may start sooner (see *Starting sooner, by light* above). They change none of the
rules here: the level, its bands and the sun's lead are as they were. A sensor that is offline, or that
has not yet been live for a whole judging time (after a restart or after Home Assistant came back), starts
nothing by light.

**Removing a level.** A light level that a chapter's variant still uses cannot be removed in
Settings: the save is refused and names the chapters. Change those variants first.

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
  end. A keypad button pressed during the fade is a change by hand, and what Cadence does about it is the
  chapter's choice (see *When the lights are changed by hand*). A hold stops the fade; a chapter that
  puts its lights back carries the fade on over the time left.
- A fade shorter than one minute, a look applied by hand (**Apply now**, a dashboard card, the test
  button on a scene), a look for somebody who has just walked in or been seen, and any scene that is not
  a Lutron keypad scene fire directly, as before.
- Without the integration everything fires directly, as before. The Activity tab says so once per
  scene.
- A fade in progress is lost if Home Assistant restarts. Cadence applies the chapter again at the
  next variant change or chapter start.
- **Settings → General → Fade Lutron scenes and lamps** turns this off, and the slow fades of lamps with it (see *Lamps*). The
  fade-off of *Run only when occupied* still fades the lamps over *Fade off over*, whatever this
  setting is.

### Lamps

Lamps are Home Assistant lights and switches that Cadence sets one by one, outside the keypad
scenes: Wi-Fi bulbs in floor lamps and bookshelf lamps, an outdoor light on a plug, say. A Lutron
zone can be a lamp too. Cadence can make them part of the looks, so that they change with
the keypad scenes at a chapter start, fade with them, and come on with them when someone walks into
a building that has put itself to sleep. Their levels are kept in Cadence and set on the **Lamps**
page.

- A **lamp** is any light or switch you put in a group. Cadence reads from Home Assistant what each
  light can do (on and off only, dim, tone, colour) and offers only that. A switch is on or off: a
  lamp scene shows **on** and **off** for it, with no slider, tone, colour or lowest level.
- A **lamp group** is a named set of lamps, such as "Lounge lamps", with the lowest level they can
  dim to. A lamp is in one group at most, on the whole site: saving a group with a lamp that another
  group holds, in this storyline or another, is refused, and the message names that group (and its
  storyline, when it is another's). A lamp in no group is left alone. (This is "left alone" in the
  other sense: Cadence sends it nothing. For lamps that are left alone only once someone has changed
  them, see *Groups that are left alone* below.)
- A **lamp scene** is a named set of levels, one for each lamp it holds: a brightness (0% is off)
  and, where the lamp can show it, a tone (how warm its white is, in kelvin) or a colour. A lamp
  scene can set one **tone or colour for all lamps**; every lamp follows it unless its row is set to
  its own tone or colour. A lamp the lamp scene does not hold is left as it is.

To bring lamps into a look: make a group in the **Groups** table on the **Lamps** page and add its lamps, make a
lamp scene in the **Lamp scenes** table, then open a Cadence scene under **Scenes** and add the lamp scene under **Lamp scenes**. A
Cadence scene can list several (one for the whole building, or one per room); if two hold the same
lamp, the later one in the list wins. Several Cadence scenes can share one lamp scene: "Evening" and
"Evening dark" can both use "Evening lamps". A lamp scene that a Cadence scene uses cannot be
deleted; Cadence names the scenes that use it.

**Lamps follow the look.** Wherever Cadence applies a Cadence scene (a chapter start, a variant
change, a template change, Away, someone arriving, **Apply now**, the off scene of *Run only when
occupied*), its lamps go with it. A new look takes every lamp it holds again, including those
changed by hand under the last one. A lamp goes off only where a lamp scene holds it at 0%: a look
whose lamp scenes do not hold it leaves it as it is. So the off scene of *Run only when occupied*,
the night look of an Away template and any other look meant to be dark each need a lamp scene that
turns the lamps off; without one the lamps stay on in a building Cadence counts as dark.

**Lamps a look does not name, and the default beneath the day.** A template with a default, its own or
the one beneath every day (see *Chapters that end, and the default beneath the day*), can change that.
On the template's page, **Lamps a look does not name** has two choices. **Leave them as they are** is
what is written above, and is how every template works until you change it. **Take the default's level**
lays a chapter's look over the default's: each lamp gets the chapter's level if the chapter's look names
it, else the default's level, else 0% (off). The default's look is chosen with the sky, motion and the
rest as they are when the chapter's look is sent, and is not followed afterwards. Only lamps are laid
over: a keypad scene sets all its zones, and the default's keypad scenes are pressed only while the
default itself runs. A lamp that is left alone (below) stays so whatever names it. When the default
itself runs, every lamp in this storyline's groups that its look does not name is switched off,
left-alone lamps included, because the default taking over ends the night for them. A default with no
looks, or looks with no lamp scenes, switches every lamp of the storyline off, which is how an exterior
storyline goes dark. Another storyline's lamps are never touched. If the default cannot be read, no lamp
is switched off because of it.

- **Slow fades.** When a look has a fade of a minute or more (a chapter's **Fade (min)**, a template
  change, Away), the lamps fade over that time, alongside the Lutron lights; they do not need Lutron
  Scene Fade for it. Cadence moves each lamp in small steps from where it is to its level: a point of
  brightness, 100 K of tone or 5 degrees of colour at a time, and no lamp more often than every 5
  seconds. A lamp coming on starts at its group's lowest level; one going off steps down to it and is
  switched off at the end. At the end each lamp is sent its exact level and checked, as after a
  burst. A fade carries on from where it should be by then if Cadence restarts or loses Home
  Assistant for a while. A manual hold stops it where it is, as it stops Lutron fades, and so does
  switching Cadence off. With **Settings → General → Fade Lutron scenes and lamps** off the lamps take their levels at once (the fade-off
  of *Run only when occupied* is not affected: see below).
- **Bursts, with a check.** Everything else arrives at once: someone walking into an empty building,
  a look applied by hand, a fade under a minute. Every lamp is sent its level at the same moment as
  the keypad scene, all together. Cadence then looks at each lamp 3, 7 and 15 seconds later and sends
  its level again to any that is not there yet (on or off as asked, brightness within 2 points, tone
  within 100 K, colour within 10 degrees and 10 points of saturation). About 3 seconds after the last
  re-send it looks once more, and names any lamp still not there in one warning in the Activity log.
  Wi-Fi bulbs are each reached on their own, so one that lags or misses now and then is to be
  expected; the re-send is there to catch it.

**Switches and Lutron zones.** A switch is switched on or off with its own switch service. In a
burst it is switched with the rest. In a slow fade a switch going on is switched at the start, and one
going off at the end. One that is unreachable when a look is sent is switched when it comes back, as a
light is. A switch that is the light on a keypad button of a Cadence Scene's keypad scene cannot be a
lamp, because those switches are how Cadence reads the keypads; the message names the Cadence Scene.
A Lutron zone can be a lamp, and Cadence steps it like any other lamp. If a keypad scene a Cadence
Scene uses also sets that zone, the keypad scene and the lamp scene will pull against each other:
the group's page names such a lamp and the Cadence Scene whose keypad scene sets it (in any
storyline). It is a warning only, and there is none without the Lutron Scene Fade integration.

**The lowest level.** Many bulbs cannot dim all the way down: a WiZ bulb asked for 3% shows 10%.
Set the group's *Lowest level these lamps can dim to* to that floor (10 for WiZ bulbs; 1 if they
dim smoothly to nothing). The sliders start there, and a level saved below it is sent as the floor,
so the check does not count a miss for ever. Between off and that level there is nothing: during a
slow fade a lamp jumps between off and its lowest level as it comes on or goes off. Where the bulb
has a short fade of its own, set in its maker's app, that can soften the jump.

**Changed by hand.** Once a lamp has reached its level and the check is done with it, a lamp that
changes (dimmed in the Home Assistant app, say) is left as it is until the next look. A lamp changed
during a slow fade leaves the fade and the others carry on. On its own this does not start a manual
hold: the rest of the building carries on with the schedule. On a chapter set to **Put them back** a
lamp is put back too (see *When the lights are changed by hand*). The exception is a day that runs only
when occupied, where a lamp switched on in an empty building, or changed by hand during the
fade-off, starts one just as a light would (see *With Run only when occupied* below). Cadence
remembers these lamps through a restart.

**Groups that are left alone.** A group's page has a switch, **Once changed by hand, leave alone
until the night ends**, for lights people switch for themselves, such as a light outside a guest
room. For a lamp in such a group:

- Anything Cadence did not do marks it: its own switch, its maker's app, a dashboard, a tablet,
  another automation, a Home Assistant lamp scene Cadence wrote, activated by something else. A lamp
  the look gives no level is marked too, when it is switched on or off.
- While it is marked, no look sends to it, no fade steps it, no check sends it again, and a chapter
  set to **Put them back** does not put it back. Lamps of other groups follow the chapter as before.
- A look applied by hand in the app does not take it back. **Try it** and the preview on the Lamps
  page, and **Test now** on a Cadence scene, do send to it, and it stays marked. The same presses on
  a lamp that is not marked do not leave it alone for the night: the next look takes it. But if
  someone changes it after the press (a guest switches it off, say), it is marked from then on, as any
  lamp changed by hand is, and so is one found changed when the connection to Home Assistant comes
  back, if it was changed while the connection was down. What the lamp reports in the 20 seconds after a
  press, or at the level the press sent, is taken as the press's own. After a restart Cadence forgets
  the press, and the lamp stays marked until the next look.
- It is let go when the night ends: the first chapter to start on a later date than the one it was
  marked on takes it again, and so does the default beneath the day taking over, or a chapter starting
  while the default runs (a lamp changed by day, under the default, is not kept for the night). On a day
  with a chapter marked after midnight the night is longer: see *Chapters after midnight*. Sooner if whoever changed it puts it back where Cadence had it (it must
  be at the level the look had for it when it was marked, and the look must still have it there;
  nothing is sent to it). If the look has moved on, it stays marked: a light switched off at dusk is
  not switched off again at two in the morning.
- After a start, an update or a lost connection to Home Assistant, Cadence cannot know what happened
  meanwhile. A lamp of such a group found changed is left alone from then on. One found exactly as it
  was last seen is sent its level when Cadence runs the look. A lamp that was away when Cadence
  started, or that comes back changed, is marked, unless it comes back at its level. The 30 seconds
  after a connection in which a lamp coming back is never counted as changed do not apply to these
  lamps. After a power cut that is not what you want, as every lamp comes back as its hardware decides:
  a setting has these lamps set right with the others (see *Send the look again after an outage*).
- In a dry run no lamp is left alone for the night: a change counts as by hand until the next look,
  as for any lamp. Activity then says where Cadence would have the lamp, as nothing was sent.
- On a day that runs only when occupied, a marked lamp that is on does not stop the building counting
  as dark, and the off scene and the fade-off leave it as it is.
- Cadence keeps the marks, and the night, through a restart. Activity says it once for each lamp:
  "was changed by hand: left alone until the night ends".
- **A known limit.** For up to 18 seconds after a look is sent, Cadence is still checking that each
  lamp got there, and a change made in that time is sent again, to these lamps too.

A lamp group Cadence cannot read (a saved group that is damaged) never stops a look: the keypad
scenes are sent and the look is kept as sent, and Activity says the lamps were not sent their levels.

A group that is not set to be left alone behaves as before. A site that adds no switch to a group
and sets no group to be left alone sees nothing new in 0.22.0. Going back to 0.21 needs every switch
taken out of your lamp groups first, or restore the backup made with this update. Going back also
forgets which lamps were left alone, so the next look may switch one back on.

**A lamp switched off at its own switch** shows as unavailable in Home Assistant, and Cadence sends it
nothing. When it comes back:

- If its level is on, and Cadence is running the look (it is switched on, there is no manual hold and,
  on a day that runs only when occupied, the building is in use), it is sent its level at once.
  During a slow fade it joins the fade where it is.
- If its level is off and it comes back on, it is left on (someone wanted that light) and counts as
  changed by hand.
- A lamp already changed by hand is never sent anything when it comes back.
- For 30 seconds after Cadence connects to Home Assistant, at start-up or after Home Assistant
  restarts, a lamp coming back is never counted as changed by hand.

**Test, Try it and preview.** **Test now** on a Cadence scene and **Try it** on a lamp scene send the
lamps their levels as a burst, with the check. Lamps set by them, or by a preview, count as changed
by hand, so the look leaves them as you set them until the next look (a lamp that is already left alone
stays so, and one of a group that is left alone is left for the night if someone changes it afterwards,
as above). In a dry run nothing is sent to
a lamp and nothing is marked. The Activity log gets one line per burst, with what would have been
sent; one per slow fade, naming the lamps and how long it takes; and, for previews, one at most every
minute however often a slider moves.

**With *Run only when occupied*.**

- **Dark.** The building counts as dark (empty, lights off) when the off scene's keypad LED is lit
  *and* none of the lamps that the off scene's lamp scenes turn off is on. An unavailable lamp counts
  as off. A lamp the off scene leaves on (a night light) never counts, nor does a lamp in no lamp
  scene of the off scene.
- **A lamp that goes unavailable** while the building is in use was not switched off by hand: lamps
  dropping off the network together (a Wi-Fi drop, Home Assistant restarting) leave the building in
  use until the usual timeout fades it off.
- **A lamp coming on in an empty building** (switched on, back after a power cut, a Try or a preview)
  counts as a light switched on by hand: the building is in use, a manual hold leaves it as it is
  and the rest of the building stays dark, and the usual timeout takes the lamp off again. If it is
  switched off first, with nobody on the sensors, the building is empty again.
- **The Lutron lights switched off while lamps are on** leave the building in use; once the sensors
  have been quiet for the timeout, the fade-off takes the lamps off.
- **The fade-off** fades the off scene's lamps alongside the Lutron lights over *Fade off over*,
  whatever **Settings → General → Fade Lutron scenes and lamps** says; either fading is enough for the building to count as
  fading off. Movement during it brings the lamps back with the lights. A lamp changed by hand during
  it stops it like a light does: that lamp stays, the others go back to where they were, and a manual
  hold begins. At the end, lamps whose fade was lost are sent their levels once more.

**Lamp scenes in Home Assistant.** Each lamp scene is also a Home Assistant scene, named
"Lamps: *lamp scene name*", holding each of its lamps at its level, with the tone, the lowest level
and what each lamp can do already worked out. Cadence writes it whenever the lamp scene or a group
is saved (also in a dry run), and removes it when the lamp scene is deleted. It is there after a
Home Assistant restart and works while Cadence is stopped, so a script, a dashboard button or an
automation can call it. Cadence finds it by its own id, so you may rename the entity. Cadence owns
it: a change made in Home Assistant's scene editor is overwritten at the next save in Cadence.

- Cadence never activates these scenes itself. When something else does, Cadence checks the lamps
  and re-sends as after a burst, and the lamps count as changed by hand until the next look.
- During the fade-off, an activation that turns a lamp on counts as someone touching the lights (the
  fade-off stops); one that only turns lamps off lets the fade-off finish.
- If Home Assistant refuses the add-on access to its scene configuration, Cadence makes the scenes
  with `scene.create` instead and says so once in the Activity log. Those last until Home Assistant
  restarts, and Cadence makes them again each time it connects.

For example, an **Off button** that switches off the Lutron lights and the lamps together: a script
that calls the keypad's off scene and the mirrored lamp scene in one step.

```yaml
script:
  off_button:
    alias: Off button
    sequence:
      - action: scene.turn_on
        target:
          entity_id:
            - scene.keypad_all_off   # the keypad scene that switches the Lutron lights off
            - scene.lamps_all_off    # the lamp scene "All off", as Cadence writes it
```

Use the entity ids your keypad scene and lamp scene have in Home Assistant. With the off LED lit and
the lamps off, the building is dark (see above). On a day that does not run only when occupied, what
follows is the chapter's choice for a change made through Home Assistant (see *When the lights are
changed by hand*): on a chapter that holds, or puts its lights back, a manual hold begins and the
lamps stay off with it; on **Carry on** the lights stay off until Cadence next sends a look.

**The Lamps page.** The page has two tables, **Lamp scenes** and **Groups**. Each row has a **⋮** menu
at its end, and clicking a row opens the lamp scene or the group on a page of its own, with a back
link to Lamps. Both tables are listed by name. Ids are made from the name when you create one
(lowercase letters, digits and underscores) and do not change after.

| Lamp scenes column | Shows |
|---|---|
| Name | The lamp scene's colour and name. |
| Lamps | How many lamps it holds, and its tone or "colour". It is left out on a narrow screen. |
| Used by | The Cadence scenes that include it: one or two by name, otherwise how many. A dash means no scene uses it. "Unknown" means Cadence could not load the scenes, so it cannot tell; Delete is then left to try, and Cadence refuses it if a scene uses the lamp scene. |

| Groups column | Shows |
|---|---|
| Name | The group's name. |
| Lamps | How many lamps it has. |
| Dims from | The lowest level its lamps can dim to. It is left out on a narrow screen. |
| Left alone | "Yes" when the group is left alone once changed by hand, a dash when not. It is left out on a narrow screen. |
| In lamp scenes | How many lamp scenes hold a level for at least one of its lamps. A dash means none. It is left out on a narrow screen. |

The menu of a lamp scene has **Edit**, **Inspect**, **Try it**, **Duplicate** and **Delete**.
**Delete** asks you to press it again. It is unavailable for a lamp scene that a Cadence scene
includes, and the menu says which, for example "Used by the scene Evening." **Try it** also asks you
to press it again, so a slip cannot change the lamps; in the menu it is unavailable for a lamp scene
that holds no lamp yet. On the lamp scene's own page it takes one press. **Inspect** opens a pop-up, read
only: the lamp scene's tone, the level of each lamp it holds (under its group's name, and lamps in
no group apart) and the Cadence scenes that use it. **Edit lamp scene** in the pop-up goes to the
lamp scene's page. **Duplicate** makes a copy named after the lamp scene with "(copy)" added, and
opens it.

On a lamp scene's page, a lamp that is left alone shows a **Left alone tonight** chip. On a group's
page, a lamp that a keypad scene also sets is named under its row. The menu of a group has **Edit** and **Delete**. **Delete** asks you to press it again. When lamp
scenes hold levels for the group's lamps, a note under it says how many, and that without the group
Cadence leaves those lamps alone. The lamp scenes keep their levels, which then show under *Not in a
group*.

A new lamp scene is saved as soon as you name it, and opens on its page; so it appears in Home
Assistant at once (see *Lamp scenes in Home Assistant*). A new group is saved at once too. Changes
made on a page are saved with the page's own button: **Save group** on a group, **Save** on a lamp
scene. If you have unsaved edits and try to leave (a link, the navigation, the browser's back
button, closing the tab), Cadence asks whether to discard them. On a lamp scene's page **Delete** is
greyed out, with the reason beside it, when a Cadence scene uses the lamp scene; on a group's page
the note about the lamp scenes that hold its lamps is shown beside it.

- **A group**: its name, its lamps (picked from Home Assistant's lights) and *Lowest level these
  lamps can dim to*. A group that takes a lamp from another group is not saved; the message names the
  other group.
- **A lamp scene** lists each group's lamps under the group's name. A row shows the lamp, what it is
  doing now, and its level here: an on/off switch, a brightness slider from the group's lowest level
  for a lamp that dims, and *Follows the scene*, *Own tone* or *Own colour* where the lamp can show
  them. **Add** puts a lamp into the lamp scene and × takes it out. **Set all** sets a whole group to
  off or to a percent. A lamp that cannot show the scene's tone or colour takes the brightness and
  keeps its own tone; its row says so.
- **Grab current levels** reads the lamps the lamp scene holds (for a new one, every lamp in the
  groups) and puts what they are doing into the editor, without saving. A lamp that cannot be
  reached keeps its saved level, and the message says so. A lamp whose tone matches the scene's tone
  keeps following it; one that differs gets its own. A lamp running an effect gives its brightness
  only.
- **Save** opens a review first: one line per lamp with its saved level, its new level and what
  changes, the unchanged lamps folded away. Untick a line to keep that lamp's saved level. When the
  tone or colour for all lamps changes, the lamps that follow it are listed under the tone line and
  go with its tick; unticking it keeps the saved tone. Nothing is stored until **Confirm**. A save
  that changes only the name, the description or the colour dot is stored at once.
- **Try it** sends the lamp scene as it stands in the editor, saved or not.
- **Preview on the lamps while I edit** (off by default) sends each change to its lamp as you make
  it, so the room shows what you are setting.
- Levels held for a lamp in no group are listed under *Not in a group*, with a button to remove
  them; a look ignores them. While a lamp scene holds any, **Try it** sends nothing at all and says
  which lamp is in no group: remove the level, or put the lamp in a group, first.
- Saving a lamp scene the current look uses does not move the lamps. They take the new levels at the
  next look, or with **Try it**.
- **Used by**, on the lamp scene's page, lists the Cadence scenes that include the lamp scene.

**Not covered.** Light effects (a bulb's built-in animated scenes). The bulb's own fade time: set it
in the bulb maker's app (for WiZ bulbs, the WiZ app); Cadence cannot. The dashboard cards: lamp
scenes cannot be edited there, and lamps do not appear on the cards or
`sensor.cadence_status`, apart from `transition` (see below).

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
  Lutron Scene Fade when the off scene is a Lutron keypad scene; otherwise the scene simply fires),
  and the off scene's lamps fade off with it (see *Lamps*). Movement during the fade brings the light
  straight back. A light changed by hand during the fade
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

- While Cadence is switched off this stops too: nothing comes up for whoever walks in, and nothing fades
  off. Once it is on again, by hand or by itself in the morning, it starts afresh. With somebody on the sensor
  the look comes at once. Lights that are still on with nobody seen are left as they are until the quiet time
  is up or the next chapter starts, also for somebody who walks in meanwhile; **Re-apply current chapter** on
  the Now page brings the light sooner. It picks the look as for a day that is not occupied, with nobody asleep: where
  the chapter's looks go by either, press the look itself (*Starting a chapter by hand*, under **Music**).
- Lights switched on by hand get the same timeout. While the building is empty, the off scene's LED
  going dark means someone switched a light on: Cadence counts the building as in use and leaves
  their lights alone (a manual hold, which ends at the next chapter, or after the chapter's set time if
  it holds for a set time) or until it empties again. This relies
  on the LED being lit only when every light on that button is off; if it never lights, Cadence
  falls back to the sensor alone. One of the off scene's lamps coming on counts the same way (see
  *Lamps* for when the building counts as dark).
- While the building is empty or fading off, keypad LED changes never start a manual hold.
- If every sensor is unavailable, the lights are not faded off, and the Activity log says so.
- An evening with an end that runs on past midnight keeps the settings of its own day until it ends; then the
  new day's count.
- A chapter on such a template cannot end when the building is quiet: this mode does that itself.
- A day you refine in the Planner keeps the mode (it is copied onto the day with its chapters); the
  day pane has a switch, under *Refine this day's times and chapters*, to turn it off for that date.
- Switching today into such a template, from the Planner, a dashboard card or the `template` command,
  does not count as someone arriving: the sensors decide (see *Changing today's template*).
- The Now page and `sensor.cadence_status` (attribute `presence`) show *Empty · lights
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

Set it up once under **Settings → Away**:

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
- **Where the Away template has no chapter running,** the default beneath every day does, when the storyline has
  one.
- **While Cadence is switched off** a period keeps its place: nothing moves to or from the away lights until
  it is on again, and **Away lights now** does nothing. The period still ends with its last day, or when
  somebody ends it.
- ***Run only when occupied* is set aside** for the length of a period: Away decides what the empty
  building looks like, and its quiet times are the ones that count.
- **A hand-picked template, a rule or a day's own chapters** inside a period decide what a visitor gets
  on that day. The away lights still return whenever the building is quiet; the app and the
  `template` command say so when you set one.
- **A keypad button pressed on away lights** is a change by hand like any other: what Cadence does is
  the choice of the chapter that is running, which holds until the next chapter unless you chose
  otherwise. It does not count as a visit. Someone arriving, or the building going back to away lights, ends a hold.
- **If the sensor is unavailable** during a visit the building stays as it is, and the Activity log
  says so.
- **Music** is not touched by Away itself. If the day's template starts music during a visit and the
  Away template should silence it, give a chapter of the Away template music that pauses or turns
  the zones down.
- **A restart** of the add-on keeps the period and where it stands.
- **With several storylines** a period is the whole site's, and each storyline set up for Away takes part in it
  with its own template, sensor and quiet times (see *Away with several storylines*).
- The Planner marks the days of a period *Away*; the columns keep showing each day's own template,
  which is what a visitor gets.

### When the lights are changed by hand

Every chapter says what Cadence does when someone changes its lights by hand. It is set on the
chapter's own page, under **When the lights are changed by hand**. It is not a setting of the
building: Settings no longer has "Manual hold behaviour". There are four choices:

- **Hold until the next chapter.** Cadence leaves the change alone and sends nothing until the next
  chapter starts. This is how every chapter starts out, and what Cadence did before, so nothing changes
  until you change a chapter's choice, apart from two things: the clearer message (below), and that a
  light switched off by hand just after Cadence restarts or is updated now holds too (see *After a
  restart or an update*, below), where before it went unnoticed. A building that was set
  to hold for a fixed time before is the exception: its chapters start on **Hold for a set time**, with
  the minutes it had. A hold that would last until the next chapter lasts only until the chapter's
  **end** when that comes first, and says so: "holding until 22:00", or "until the chapter ends" when
  the end waits on a condition and may come first. A next chapter that waits for a sensor counts from
  its hard start, unless the running chapter has a hold of its own that can keep the next one waiting
  past it: then the end is named. When the chapter ends, the hold ends, and the default
  beneath the day (if the template has one) takes over.
- **Hold for a set time.** The same hold, but it lasts the **Minutes** you give. When they are up the
  lights fade back to the chapter's look, over the chapter's own fade. The music is not started again.
  Nothing fades back into an empty building, or while Cadence is switched off, and it is not tried again
  later (switching Cadence on brings the look that is right then). The hold still ends early at the next chapter, on **Resume automation now** (which puts the look back at once: see *Manual hold*), and so on. The
  length is fixed when the hold begins: editing the chapter during a hold changes the next hold, not
  this one. There is no limit to how often this happens: something that keeps changing a light is
  undone each time the minutes run out, all chapter long.
- **Carry on.** The change is left as it is and Cadence keeps running. The next look or the next
  chapter replaces it. For the sky or motion to replace it sooner, before the next chapter, the
  chapter needs **Change look while the chapter runs** on.
- **Put them back.** The lights Cadence set go back to the chapter's look, as described next.

On a day that runs only when occupied, a light switched on by hand in an empty building starts a hold
whatever the chapter's choice, **Carry on** and **Put them back** included (see *Run only when
occupied*).

While a chapter fades out because the building is quiet, a change by hand is left as it is and nothing
follows from it, whatever the choice: the light goes with the rest when the chapter has ended.

**After a restart or an update.** As soon as Cadence has reconnected to Home Assistant it watches the
look that was on, so a change by hand just after a restart or an update does what the chapter's choice
says, as at any other time: it holds, carries on, or is put back. If the Lutron integration is still
loading (after the Home Assistant machine itself restarts, say), Cadence waits until it can see the
keypad buttons. Two things are not watched until Cadence next sends a look (the next change of look,
the next chapter, or **Re-apply current chapter** on the Now page): a look that was already changed
before the restart (its button on the keypad was already out), and the old look still on while a
template change waits for the next chapter. A change by hand to them is not noticed until then; another
scene being pressed at a keypad is noticed at once, as always.

**Telling who changed a light.** Cadence works out where a change came from, two seconds after it. A
change with no Home Assistant call behind it is a change at a wall control: a keypad or a dimmer on the
wall. Anything else that talks to the Lutron system directly counts the same, such as the Lutron app or
the repeater's own timeclock. A change from a tablet, a dashboard, a person in Home Assistant, an
automation or a script came through Home Assistant. When Cadence cannot tell, it treats the change as
one made through Home Assistant. Cadence's own controls (the card, the app, **Resume automation now**,
a look applied by hand, a template change) always work, whatever the chapter's choice.

**What Put them back does.**

- Only a change made at a wall control is put back. A change made through Home Assistant is left alone
  and holds until the next chapter, as on **Hold until the next chapter**. A change Cadence cannot place
  is left alone and holds too.
- Cadence waits until the lights have been still for about ten seconds (and no more than a minute, if
  they keep moving), then restores the look. A put-back made while the chapter is still fading in
  carries the fade on over the time left (with less than a minute of the fade left, the look is simply
  pressed again).
- It gives up and holds after three put-backs in ten minutes, or ten in one chapter, so it never
  fights someone all evening. Activity says so. The limits are shared by the keypad lights and the
  lamps: a lamp that keeps ending up away from its level uses them up too, and the next change to the
  keypad lights then holds the building until the next chapter.
- On a day that runs only when occupied, the day's own off scene pressed at a wall keypad is left
  standing: it is how people leave. So is every light switched off one by one, because that lights
  the same button. Any other off button is put back.
- **Leave on a light that somebody switches on** is a further switch, shown while the choice is **Put
  them back**, and off until you set it. With it on, a lamp this chapter has off (its look names it at
  0, or does not name it and the default beneath has it off) that somebody switches on at its own switch
  stays on, as on a chapter set to **Carry on**: until the next look or chapter. Switched off again by
  hand, it is where the chapter has it, and all is as before. It does not count toward the limits, and
  it stays on whatever is put back beside it. A lamp the chapter has on is put back however it was
  changed, one still fading out counts as on until its fade ends, and a light that only a keypad scene
  sets is put back too: the switch is for lamps. A change through Home Assistant, and a lamp in a group
  that is left alone, are as without it.
- Lamps on a chapter that puts its lights back are put back too, by the same wait and the same
  limits. A lamp in a group that is left alone is never put back (see *Groups that are left alone*).
  A lamp changed with nothing in Home Assistant behind it reads "by hand" (not "at a wall control").
  A lamp's own late report of a level Cadence sent it is not put back and does not count toward the
  limits; the lamp is left as it is until the next look.
  A lamp Cadence gives up on, or one changed through Home Assistant, is left as it was set and does
  not hold the building: the rest carries on. Only a change to the keypad lights begins a hold here.
- Nothing is put back into an empty building, while a hold is in force, while Cadence is switched off, or
  while the lights are fading back to the away look after a visit. During an away period, on the away
  look itself, a change at a wall keypad on a chapter set to **Put them back** is put back. In a dry
  run nothing is sent: Activity says "would be put back (dry run)", and nothing counts toward the
  limits.
- After a restart or an update, a change at a wall control is put back as at any other time, except
  where *After a restart or an update* (above) says it is not noticed.

**The message.** Activity and the Now page say which lights, what happened, and who or what did it:

- "Hall Pots and Hall Pendant switched off at a wall control"
- "Hall Pots and Hall Pendant switched off by Sam from Home Assistant"
- "Hall Pots and Hall Pendant switched off by the automation Evening Routine"

Then Activity says what Cadence did, after a colon: "holding until 23:00" (or "holding until the next
chapter"), "carrying on", "put back", "left on" (a lamp somebody switched on, on a chapter that leaves
such a lamp on), "left as set, holding until 23:00" (a change through Home
Assistant to the keypad lights on a chapter that puts lights back; a lamp reads "left as set"),
"could not be put back", or "keeps being changed, so Cadence has stopped putting it back". The hold card shows the first part: which lights, what
happened, and who or what. On the Now page, a change that carried on, was put back, or was given up on gets one row under the chapter,
with the time; a hold shows on the hold card.

### Manual hold

A hold begins when the chapter's choice is one of the two holds and a keypad LED changes when Cadence
didn't expect it (outside the grace window that covers each chapter's fade), or when a light is changed
through Home Assistant on a chapter that puts its lights back. The Now page and the dashboard cards
show it, with when it ends: the next chapter's start, or the running chapter's end when that comes
first ("until the chapter ends" when the end waits on a condition). **Resume automation now** on the
Now page, or resuming from a dashboard card (or the `resume` or `release` command, from an automation or
a script too), ends it early, and the running chapter's look is put back at once, as **Re-apply current
chapter** does; a hold for a set time that runs out fades back over the chapter's own fade instead. The
music is not started again, and a lamp that is left alone stays left alone. On the Activity page the line
"Manual hold released from the panel" (or "from Home Assistant") is followed by `Resumed: back to
'<chapter>' · <look>`. Pressing Resume when no hold is on does nothing. Nothing is sent while Cadence
is switched off, into an empty building on a day that runs only when occupied, in a dry run (Activity says what
it would send), when no chapter is running, when the chapter's look was never sent (only noted, as in an
empty building), or while a template change waits for the next chapter; the hold still ends, and the
look is not tried again later. Pressed just as the next chapter starts, only the new chapter's look is
sent, over its own fade. If Home Assistant is not connected at the press, the look goes out once it is
connected again, unless the chapter has changed meanwhile. A restart in the moment between the press and
the look loses it. Every other way a hold ends (the next chapter, the minutes running out, an away
period, a template change, a look applied by hand) is as it was. Before 0.24.0 Resume only ended the
hold and sent nothing.

### Switching Cadence off

Cadence drives its lights and music around the clock, on every day. One switch stops it. It is at the top of
**Control** on the Now page and on the dashboard cards, and an automation can use it too (see *Switching
Cadence from Home Assistant* below). It reads **Cadence** and *On*. With more than one storyline each has a switch
of its own, so the storyline's name stands beside it: Cadence off for **Exterior** leaves the rooms inside as
they were.

Pressing it asks until when:

- **Until I switch it back on.** It stays off over midnights, restarts and updates, until somebody does.
- **For the rest of today.** It comes back by itself, as a rule the next morning (see below).

While it is off the switch's place says what that means, "Cadence is off until 06:46. Nothing changes by itself
until then.", with **Switch on** under it, and the chip beside the title says "Off until 06:46". With more than one
storyline the words say whose switch it was: "Cadence is off for Exterior until 06:46". It is Cadence that is off, not
the lights: they stay as they are. (On the dashboard cards the storyline's name stands beside the words instead.)

**When "the rest of today" is over.** At the next morning's first change that has a set time. Such a change is:

- the start of a chapter, before noon, at a clock time or by the sun (at its sun time, also where it may start
  sooner by light); or
- the set end, after midnight and before noon, of a chapter that ran on from the evening. One at 01:00 counts too.

Which morning is the next one goes by whether today's has begun. It has once a chapter of today's has started
after 00:00, whether by the clock, the sun, light or a sensor: the next morning is then tomorrow's. Before that it is
today's, as long as a set change is still to come this morning; otherwise tomorrow's. When the next morning has no
set change, it is over at the coming midnight.

| The day's chapters start at | Pressed at | Off until |
|---|---|---|
| 06:46, 07:30 and 11:45 | 22:00 | 06:46 tomorrow |
| the same | 07:00 | 06:46 tomorrow, not 07:30 |
| the same | 00:30 | 06:46, that same morning |
| 11:00 and later | 10:00 | 11:00, that same day |
| dusk, and the night's last chapter ends at sunrise | 00:30, or any time before sunrise that night | sunrise, that same morning |
| the same | 10:00 | sunrise tomorrow |
| dusk, and nothing is set before noon | 10:00 | the coming midnight |
| 00:00, 06:46 and later | 07:00 | the coming midnight |
| the same | 00:30 | 06:46, that same morning |

What does not count: a start or an end that waits for a sensor, whatever the latest time it has; the start of a chapter marked **After midnight**,
which belongs to the night (its set end does count); and anything from noon on. A chapter at 00:00, as the starter's
template has, is the first of the new day, so pressed by day "the rest of today" is over at midnight there: put a night
look beneath the day instead (**Default beneath every day**) when you want it to last until morning. The page always
shows the time you got, "off until 11:00", though not which day that is.

**What happens while it is off:**

- What is under way stops where it is: a slow fade of the lights or the lamps, a music fade, music that was to
  start after a delay or when a song ends.
- Nothing is sent by itself: no chapter, no change of look, nothing for somebody who walks in. A change by hand
  begins no hold and is not put back.
- **Lights that are on stay on, all night too.** Nothing fades out when the building empties, so whoever wants a dark
  building switches the lights off as well.
- **Lights that are off stay off.** On a storyline whose lights come on at dusk and whose night ends at sunrise, "for
  the rest of today" pressed after sunrise leaves them off that evening and that night. Where nothing before noon has a
  set time Cadence is back at midnight, and an evening chapter that is still running then comes on.
- Music that a chapter would have started meanwhile is not started later, unless that chapter is still the one running
  when Cadence is on again. So a morning that is switched on late can stay silent until a later chapter with music
  starts, or until the one with the music is pressed on the Now page.
- The day goes on. Chapters start and end on the Now page and in Activity, and a template picked for today is
  saved.
- What you press yourself still goes out: **Re-apply current chapter**, a chapter or a look on the Now page,
  **Test now**, **Try it**.

**On again.** Switched on by hand, the look that is right at that moment comes up at once. When another chapter
has started meanwhile, its music starts too; otherwise the music is left as it is. (Not under a manual hold that
is still in force, nor in an empty building on a day that *runs only when occupied*.)

When it comes back by itself, the chapter that starts then comes on over its own fade, as every morning. When
the chapter that was on as Cadence was switched off is still the one running, its look comes up at once. One that
started meanwhile and is still running takes its own fade.

**After a night switched off with the lights left on,** a morning that *runs only when occupied* begins with those
lights. With nobody on the sensors as Cadence comes back, they stay for the usual quiet time, and also for somebody who
walks in meanwhile, until the next chapter. **Re-apply current chapter** on the Now page brings the chapter's light at
once. It picks the look as for a day that is not occupied, with nobody asleep: where the chapter's looks go by either,
press the look itself.

Activity says "Cadence switched off", "Cadence switched off until 06:46", "Cadence switched on" and, by itself,
"Cadence is back on".

**If you are coming from 0.30.0 or earlier.** Auto mode is gone, and this switch is what there is in its place.
Until then Cadence drove a storyline only during a weekly schedule, while a Home Assistant entity said so, or
always; a day or a rule could choose otherwise, and Now had **Force on today** and **Off today**. The update
takes all of that out and says in Activity what it removed. A building that had hours is now driven at night as
well: see that nothing in the small hours is unwanted, and let the evening end by itself (*Ending when the
building is quiet*, over a **Default beneath every day**). A helper made only for it, such as "Cadence Auto",
can be deleted; use it in a rule or a named condition if it should still choose the day. Update the dashboard cards
in the same sitting (see *Dashboard card*).

### Send the look again after an outage

After a power cut the lights come back as their own hardware decides, and Cadence, which had already sent the
look, would leave them so until the next chapter. **Settings → General → Behaviour → Send the look again
after an outage** is a number of minutes. When Cadence was stopped, or cut off from Home Assistant, for
longer than that, it sends the running chapter's look once more when it is back. Activity says so:
"Back after 42 minutes: 'Evening' · Dark", in hours from two hours on. Empty is off, as it is until you set
it; the least is 1 minute.

- The look comes up over the chapter's own fade. If the fade the look first came with would still be under
  way, it takes only what is left of it, so the fade ends when it would have. The music is left as it is.
- After a power cut Home Assistant often answers before it has loaded the keypads. The look waits for them,
  for five minutes at most.
- After a power cut some machines start with an old time and have the right one a few minutes later. When the
  clock is put right within ten minutes of Cadence starting, Cadence asks again how long it was away, and sends
  the look then.
- If another chapter has started meanwhile, that chapter's look comes up as always, and there is nothing to
  send again.
- Nothing is sent under a manual hold, while Cadence is switched off, into an empty building on a day that *runs
  only when occupied*, for a look that was never sent, while a template change waits for the next
  chapter, or while the chapter fades out because the building is quiet (the default's look comes when
  that is over). It is asked once: what stops it then stops it for good.
- A lamp of a left-alone group that somebody has changed stays as it is, unless the switch below is on.
  Other lights changed by hand are taken back, as by any new look: on a chapter set to carry on, for
  example, a light dimmed before the outage comes back to the chapter's level.
- Only a stop of Cadence and a lost connection count as an outage.

**And set right the lights that are left alone.** After a power cut the lamps of a group that is left alone
(see *Groups that are left alone*) come back as their own hardware decides too. Cadence cannot tell that from
somebody's doing, so it leaves each one that is away from its level alone, until the night ends: door lights
full on all night, or dark on a night with guests. This switch, under the minutes and off until you set it,
is for that:

- When Cadence itself was stopped for longer than the minutes (as it is when the power goes), every "left
  alone until the night ends" is forgotten, and the look that comes up is sent to those lamps with the rest.
  Only the stop counts: the time Home Assistant then takes to answer does not make a short restart a power cut.
  That is the look sent again, the look of a chapter that has started meanwhile, or one somebody applies in
  the first minutes. Activity says so once: "Back after 42 minutes: the lights left alone are set right too".
- What somebody had set before the power cut is forgotten with it. So is a change made between the power coming
  back and Cadence first seeing the light: nothing tells it from the light's own doing. Cadence cannot tell a power cut from a long
  stop of its own machine (an update that takes a quarter of an hour, say): give more minutes than that takes.
- A lamp that comes back later than Cadence, the same night, is sent its level the first time it is seen,
  however it comes back. Once it has been seen, a change to it is somebody's again, and it is left alone as
  always.
- Nothing is sent, and nothing is forgotten, where the look itself is not sent: under a manual hold, while
  Cadence is switched off, or into an empty building; nor in a dry run, where Activity says what would be done.
- Activity does not first say of each of these lamps that it was found changed and is left alone: that is said
  only once it is clear that they are not set right.
- A connection to Home Assistant that was lost while Cadence ran is not a power cut: the marks stay, however
  long it was. Nor does Cadence notice a power cut of the lights alone.
- If Cadence is started again before such a lamp has come back, the lamp is taken as found changed, as
  without the switch.

### Conditions

A condition is "a condition you name once and use wherever Cadence chooses: a kind of day such as Group
in, Wedding or Christmas." It is made once, under **Settings → System → Conditions**, and then picked
by its name in a rule (see *The Templates page*), in a chapter's look (see *Chapters and variants*) and
in a music choice (see *Music*), each time either as it is or as its opposite. Change it in one place
and every rule, look and music choice that uses it follows. The list is the whole site's: every
storyline sees the same conditions and the same switches by hand.

**Making one.** **+ Condition** adds one, with **Name** ("Group in"), **Description** ("What this
condition means", shown beside it wherever it is picked) and a remove button, "Remove the condition
Group in" (press again). It then either:

- **holds when every condition below holds**: one or more of a calendar event, a day of the week, a
  date range, a sensor on or off and a number above or below, as a rule has. A condition cannot use
  another named condition. In the Planner it can also be switched on or off for a date; or
- is **By hand only**: it "holds only on the dates it is switched on in the Planner" ("… or by the
  calendar", once it has a word that switches it on). Turning **By hand
  only** on puts its conditions aside; turning it off again before the settings are saved brings them
  back, and otherwise starts again with one calendar event.

Either kind can have **calendar words** too: **Calendar words that switch it on** and **… that switch it
off** (see *Calendar picks*, just below).

A condition with no conditions that is not by hand only says "No conditions yet: add one, or make it by
hand only." and the save is refused. Two conditions with the same name say "Another condition has this
name. The pickers show conditions by name: give each its own." Renaming a condition is safe: rules,
looks and music choices hold on to it, not to its name. The new list is saved with **Save settings**.

**Five ways to tell a kind of day.** The first three are a **Calendar event** condition:

1. **Any event that day.** Leave the words empty ("empty = any event"): any event on the calendars
   that day makes it hold.
2. **Words in the event.** Fill in the words, for example "group, retreat", under the title, the
   location or the description; **is exactly one of** and **matches regex** narrow it further.
3. **A calendar of its own.** Keep a calendar just for this kind of day, and pick only it under
   **Calendars** (shown when more than one calendar is set up). Any event on it makes the condition
   hold, and the other calendars do not count for it.
4. **By hand.** Make it **By hand only** and switch it on in the Planner for the dates it holds.
5. **A calendar pick.** Give it calendar words and put an event titled `Cadence: Occupied` on the calendar.

They can be mixed: add a **Day of the week** to "Words in the event" for "a group in on a weekday", or give
calendar words to a condition that already looks for bookings, so that one day can be told otherwise.

**Calendar picks.** An event whose whole title is `Cadence:` and one of a condition's words switches
that condition for the dates of the event. Say "Group in" has the word **Occupied** to switch it on and
**Vacant** to switch it off. Then `Cadence: Vacant`, an all-day event from Friday to Sunday, makes
"Group in" not hold on those three days, whatever else is booked, and `Cadence: Occupied` makes it hold
with nothing booked.

- **The words.** Separate them with commas: "Occupied, Group here". A word can be several words.
  Capitals and extra spaces do not count (`cadence: occupied` is the same). One word cannot be in both
  fields of a condition: the save is refused (`"Group in": "Occupied" is in both lists`). Two conditions
  may share a word: one event then switches both.
- **The title** is all that counts, and all of it: "Re: Cadence: Occupied" is no pick, nor is one in an
  event's description. The event can be on any calendar set up in Cadence, all day or with times.
- **Who wins.** A switch in the Planner wins over a pick, and a pick wins over the condition's own
  conditions, sensors included. Of two picks for one day, "on" wins. A template chosen for the day in
  the Planner, or the day's own chapters, win over them all.
- **For today** a pick counts as any event does: until **Rules may take today until**, not after (see *The
  Templates page*). It never counts as a switch made by a person. A look goes by it at once, though, if its
  chapter changes look while it runs, and so does the music of a chapter that starts later.
- **Every storyline** sees the same pick, and each goes by its own rules.
- **A pick is also an event.** A rule or a condition for any event on the same calendar takes `Cadence:
  Vacant` for a booking. Either put picks on a calendar that no such rule reads (choose the bookings
  calendar under **Calendars** in the rule's condition), or give the rule words that a booking has and a
  pick has not. The condition the pick switches is safe: its own conditions do not count that day. **Try
  an event** (see *The Templates page*) says "It is also an event: a rule that takes any event on this
  calendar counts it as one." when that is so.
- **Every calendar in Settings counts.** A pick could be on any calendar set up in Cadence, so a condition
  with words needs them all, also one that has nothing to do with it. When one of them cannot be read and
  nothing it said before counts (it has been out for more than 48 hours, or Cadence was restarted while it
  was out), the condition **cannot tell**, unless it holds by its own conditions, a pick on another calendar
  switches it, or you switch it in the Planner. A rule that uses it then keeps the day open and the rules
  beneath it wait: a day that no rule has yet runs the default template, and stays on it when the calendar
  has not answered by **Rules may take today until**. You see it in the Planner, where the condition reads
  **cannot tell** and names the calendar, and in Activity: `The calendar "calendar.south_rooms" could not be
  read`. So before you give a condition words, take a calendar that no longer answers off the list under
  **Settings → System → Connections**.
- **A misspelt word switches nothing,** and the day's **Conditions** in the Planner do not mention it.
  **On the calendar, the coming 28 days** on the Templates page does: "switches nothing: no condition
  has this word".

**As last known.** Now and then a calendar cannot be read: Home Assistant leaves it out of its answer,
it is unavailable or unknown there, or the call fails. Cadence does not take that for an empty calendar.
It keeps what each calendar last said of each day, and goes by that for up to **48 hours** after it was
read: for the rules, the looks, the music, the coming days and what the Planner shows. A day that rests
on it says so, "as last known: the calendar could not be read", in the Planner and in Activity; the
condition itself only shows the event it goes by. When the calendar answers again while the day may
still change, the day is judged on what it says then: the words go, or the day changes. A day that a
rule has and that is fixed keeps the words.

The copy is kept in memory only. **A restart of Cadence forgets it**, and until the calendar answers
nothing is known of it; a day that was already decided keeps its decision.

**Three answers.** For a given day a condition **holds**, **does not hold** or **cannot tell**. It
cannot tell when something it needs is not known:

- a calendar it reads, or that could hold a calendar pick for it, cannot be read, and nothing it said before
  counts: Cadence has not read it for that day since it was started, or last did more than 48 hours ago;
- for today, while Home Assistant is not connected, any calendar;
- a sensor in it is unavailable or unknown;
- for a day other than today, it reads a sensor at all: "it reads a sensor, so it can only be told on
  the day".

(The rule editor's preview reads the calendars afresh when you run it and shows what it could not read: when
that call fails, every day the rule's other conditions allow is listed as one that can only be told on the
day, marked *day-of*. Calendar picks count there as last known.)

A condition that reads several calendars holds as soon as one calendar that answered has a matching
event, so a booking on a calendar that answered is never lost because another one did not answer. A
condition with several parts does not hold as soon as one part does not, whatever another cannot tell.
The opposite of a condition that cannot tell cannot tell either. A switch by hand always answers. A
calendar pick last seen on a calendar that cannot be read goes on counting, on or off, for the 48 hours:
the condition's own conditions do not come back in its place.

What "cannot tell" does depends on where the condition is used:

- **In a rule**, a rule that cannot tell neither takes the day nor gives way to the rules below it.
  While a rule above the one that would take the day cannot tell, Cadence does not decide: a decision
  already made stays, and with none the day runs the default template until it can be told (see *The
  Templates page*). A new day that begins while Home Assistant is not connected waits so for its
  calendars, and is judged on the first check after it is back.
- **On a look**, the look is passed over, and the next look (in the end the Default) comes on. A
  chapter that changes look while it runs takes the look once the condition can be told; one that
  picks its look once keeps what it picked.
- **In a music choice**, it is passed over when the chapter comes on, and is not tried again during the
  chapter (see *Music*).

A calendar that cannot be read is asked for again once a minute while a condition reads it, so "cannot tell"
and "as last known" last about a minute after the calendar comes back.

**Removing one.** A condition still used by a rule, a look or a music choice, in any storyline, cannot
be removed: the save is refused and names each user, with the storyline where it is not the first one:
`condition "Group in" is used by rule(s): Camp days (Exterior); look(s): Breakfast: Dark`. Take it out
of those first. In the same way, a calendar a condition names cannot be taken off the calendars list:
`calendar "calendar.north_hall" is read by condition(s): Group in`. A rule, look or music choice still
naming one removed some other way (an imported configuration, say) shows **(missing condition)** and
cannot tell ("the condition was removed"); the rules table and a chapter's music row write "a condition
that was removed" in the warning colour.

**From Home Assistant.** The `condition` command switches a condition by hand for a date, like the
Planner's switch (see *Switching a condition from Home Assistant* below).

### The Settings page

Settings has five tabs under the title: **General**, **Away**, **Light levels**, **Sensors** and
**System**. Each tab has its own address, so a link or a bookmark opens it.

There is one **Save settings** button, and **Discard** beside it once something has changed. They act
on every tab at once, and switching tab keeps your unsaved changes. A new light level or a new away
period that you have started but not added is not kept when you change tab. A small dot on a tab's name means
something on that tab is changed and not saved, and a dot on **Fine tuning** means something inside it is. Leaving Settings with changes not saved asks first,
whichever way you go (a link, the navigation, the browser's back button, closing the tab); moving
from one tab to another does not ask. If a check stops a save (an Away quiet-time row with no start or no minutes above zero, two rows that start
at the same time, or a light level with **Begins at** or **Fully reached at** left empty), the
message names the tab and takes you to it.

A save writes only what you changed on this page, onto the settings as they are stored now. So a
rule, a default template or a light level added elsewhere while Settings was open is kept, unless you
changed that same setting here. A list changed here (the light levels, the quiet-time rows, the sensor
groups, the calendars, the conditions) is stored as you left it. Two things do not wait
for the button: away periods and storylines are saved as you add, change or remove them.

- **General.** **Safety** has **Dry run**; the add-on's own Dry run option is a second guard, and while
  it is on, nothing is sent even if this is off. **Behaviour** has **Fade Lutron scenes and
  lamps over each chapter's fade time**, the switch described under *Slow fades for Lutron scenes*.
  What a change by hand does is on each chapter's page, not here. **Send the look again after an outage**
  is a number of minutes, or empty for never, and **And set right the lights that are left alone**, below it,
  works only with a number there (see *Send the look again after an outage*).
  **Default beneath every day** is the chapter that runs whenever no other does (see *Chapters that end, and the
  default beneath the day*).
  Under **Fine tuning** are **LED grace (s)**, how soon after Cadence fires a scene a keypad LED change
  is counted as Cadence's own (each chapter's fade time is added to it), and **Tick (s)**, how often
  Cadence checks the building, at least 5 seconds.
- **Away.** The Away template, the sensor, the fade-back time and the quiet-time rows, then the away
  periods (see *Away mode*). A sensor group made on the Sensors tab can be chosen here once it has
  been saved.
- **Light levels.** The **Lux sensor**, **Without a sensor use**, the light levels and the live
  reading (see *Sky*); the same sensor and **Judge the reading over** time decide a start by light (see
  *Starting sooner, by light*). Under **Fine tuning** are the three sun angles and the four times the section
  on the sky describes: **Dark below sun °**, **Light by sun °**, **Dawn and dusk end at sun °**,
  **Judge the reading over**, **Stay at least**, **No change in the last minutes of a chapter** and
  **Stale after**.
- **Sensors.** **Sensor groups**, then **Building senses**: **Motion** and **Building asleep**.
- **System.** **Connections** (the **Weather** entity shown on the Now page, the **SpotifyPlus
  player** and the **Calendars**), **Conditions**, with their calendar words (see *Conditions*), **Starter
  configurations** and
  **Access**, which shows how you
  are signed in and whether Google login is set up. **Add missing** and **Replace** reload the
  settings, so with changes not saved they ask "Discard the changes to Settings?" first; **Keep
  editing** cancels the import. Neither changes the site's name. At the end are the **Storylines** (see
  *Storylines*), saved at once.

With more than one storyline, each part says whose it is: **Whole site**, or the name of the storyline you
are looking at.

**Fine tuning** is closed each time a tab opens. The **default template** and **Rules may take today
until** are not on Settings: they are on the Templates page (see *The Templates page*).

## Storylines

A **storyline** is a set of lights with its own day: its own templates, scenes, rules and on/off switch, running
beside the others. A building starts with one, and many need no more. A second is worth having when some
lights keep other hours than the rest: "Exterior", with its own evening, its own late night and its own
dark morning, whatever the rooms inside are doing.

| Each storyline has its own | The whole site shares |
| --- | --- |
| Templates, chapters, scenes, lamp groups and lamp scenes | The light sensor, the light levels and their fine tuning |
| Planned days, rules, the default template, the default beneath every day, **Rules may take today until** | The calendars, and the conditions with their calendar words and what is switched by hand |
| Its switch, on or off, and the manual hold | The sensor groups |
| **Motion** and **Building asleep** | The away periods |
| The Away set-up: template, sensor, quiet times | The weather entity, the SpotifyPlus player and **Tick** |
| **Fade Lutron scenes and lamps**, **LED grace**, **Send the look again after an outage** and the switch below it | The whole site's dry run |

One storyline that runs into trouble does not stop another.

Keep each light in one storyline. A lamp can be in only one lamp group on the whole site, and saving it in
a second is refused. A keypad scene can be used by two storylines, but then each sees the other's change
as somebody at a wall control.

### Adding one, and its dry run

Under **Settings → System → Storylines** type a name and press **Add storyline**. It is there at once, with
nothing in it, and nothing of the first storyline changes. **Open** goes to its Now page. It is
switched on, so it runs as soon as it has a day. The starter configurations are for the first storyline
only.

It starts **in a dry run of its own**: Cadence works everything out and writes in Activity what it would
send, and sends nothing for this storyline. The others are not touched by it. From there to its lights, above
all when another automation runs them today:

1. **Build its lamps and its scenes.** In a dry run **Test now**, **Try it** and the preview send nothing. To
   try them on the lights, switch its **Dry run** off in the list for now (**Go live**): while it has no
   template it runs nothing, and only what you press is sent.
2. **Switch its dry run on again**, before it has a template.
3. **Give it its day:** chapters, templates, and a template as its default or picked by a rule. A rule no
   longer takes today after **Rules may take today until** (12:00 unless you change it), so on its first
   afternoon give it a default template, or pick today's in its Planner.
4. **Watch it for some days** in its Activity: what it would send, and when. What the other automation does to
   the lights can read there as changes by hand, and begin a manual hold.
5. **Switch the other automation off.**
6. **Go live:** switch its **Dry run** off in the list and press **Go live**. Nothing is sent at that moment.
7. **Press Re-apply current chapter** on its Now page to put its lights right at once (it starts the chapter's
   music again too), or wait for its next chapter. It picks the look as for a day that is not occupied, with nobody seen
   and nobody asleep: where the chapter's looks go by any of these, press the look itself.

What to know of its dry run:

- **A manual hold begun in it ends when you go live:** nothing real was being held. Activity says "Manual hold
  released: it began in the dry run, which is over". A hold from before the dry run stays.
- What a chapter began during the dry run and is not finished goes on for real: a volume fade still under
  way, music that was to start after a delay. So does a slow lamp fade that began before the dry run was
  switched on, if it has not ended yet.
- The whole site's dry run (**Settings → General → Safety**) and the add-on's option still stop every
  storyline. The first storyline has no dry run of its own: its switch is the whole site's.

**Its name** is changed in its row: type, then Enter or leave the field; Escape puts the old one back. Two
storylines cannot have the same name, capitals aside, and a name has at most 60 characters. The first
storyline's name is the site's name. **Its colour** is the dot beside the name in the picker. Everything in
this list is saved at once; the **Save settings** button is not for it.

### Choosing the one you see

With more than one storyline a picker stands under the title, at the top of the screen on a phone. Every
page then shows the storyline picked. The choice is in the page's address, so the back button works, a
bookmark opens the same storyline, and two tabs can show two. Picking another asks first about edits that
are not saved, and then loads the page afresh.

In **Settings**, each part says whose it is: **Whole site**, or the storyline's name. A change to something
of the whole site is a change for every storyline, whichever one you were looking at.

**Activity** shows the lines of the storyline picked; the first storyline's include the site's own
("Connected to Home Assistant", an away period added or ended). The **Whole site** switch shows everybody's,
each line with the name of its storyline.

A page left open on a storyline that is removed goes to the first and says "That storyline was removed".

### After an outage

Each storyline has its own number of minutes for sending its look again after an outage: 10 in a new one, off
in the first until you set it (see *Send the look again after an outage*, before this chapter). Whether the
lights left alone are set right too is each storyline's own as well, and off in a new one.

### Away with several storylines

Away periods are the whole site's; what a storyline does in one is its own (see *Away mode*). A storyline
with an Away template of its own runs it while its own sensor sees nobody. One with no Away template runs as
usual through the period and says nothing of it. One that has the template but not the rest (no sensor, no
quiet time) warns in Activity, as the first storyline does.

A period can be added from any storyline's **Settings → Away**, once one of them is set up. **End away** ends
it for the whole site. **Away lights now** works in every storyline that has a visit.

### Removing one

**Remove**, in the list, says first what goes: how many templates, chapters, scenes, lamp groups, lamp scenes
and planned days. They cannot be brought back. The red button must be pressed twice, and if what goes has
changed since you opened the question, it shows you first. When the storyline you are looking at is the one
to go, save or discard the changes on the Settings page first: until then the red button is off. The first
storyline cannot be removed.

- **Its lights stay as they are.** Nothing is sent. A slow fade of Lutron lights that Home Assistant is
  already running goes on to its end, and the keypad button's light may then stay dark.
- Its entities go from Home Assistant, and so do the Home Assistant scenes made of its lamp scenes. If Home
  Assistant cannot be reached at that moment, the entities stay until it restarts.
- Activity keeps its lines: the **Whole site** switch shows them, and with one storyline left they are among
  the rest. If you later add a storyline of the same name, it gets the same id, and the old lines are among
  its own again.

A row that reads **Not running** is a storyline that could not be started; Activity says why. It can only be
removed. Its entities, if it ever ran, may then stay in Home Assistant until that restarts.

### In Home Assistant

Each storyline has an **id**, made from the name it was added with: lower-case letters, digits and
underscores, 32 at most ("Car park, north" becomes `car_park_north`). It never changes, whatever the
storyline is called later. You see it in the address of its pages (`#/s/car_park_north/now`) and in its
entities.

| Entity | As the first storyline's |
| --- | --- |
| `sensor.cadence_<id>_status` | `sensor.cadence_status` |
| `sensor.cadence_<id>_chapter` | `sensor.cadence_chapter` |
| `sensor.cadence_<id>_days` | `sensor.cadence_days` |
| `sensor.cadence_<id>_sky` | `sensor.cadence_sky` |

They carry the same attributes, and their names say whose they are: "Cadence (Exterior)".

A command for it names it in `storyline`, by its id:

```yaml
event: cadence_command   # an action that fires the event
event_data:
  command: template
  storyline: exterior
  template_id: exterior_late   # one of that storyline's templates, by its id or its name
```

Every command takes it. Without it, a command is for the first storyline. The answer is in `last_command` on
the storyline's own status entity; for an id that no storyline has it is on `sensor.cadence_status`
("Unknown storyline 'extrior'"). Away periods and conditions are the whole site's, whichever storyline is
named. `script.cadence_command` takes `storyline` too when it is the script in the card repository's README
from `cadence-card` 1.4.0 on. An older one drops it, and the command then goes to the first storyline: put the
newer script in, or fire the event itself, as above.

The dashboard cards show the first storyline unless they are told otherwise. From these versions they can show
another one, beside the first or alone, and send it commands: `cadence-card` 1.4.0, `station-cadence-view`
1.14.0, `station-cadence-tablet` 1.2.0. How is in that README (*More than one storyline*). They need the newer
script as well; with an older one they say so and send nothing to the other storyline. An older card file does
not know `storyline:` or `storylines:`: it shows the first storyline, and its buttons are for that one. So put
the script in first, then update the card files, and only then name a storyline on a dashboard.

## A helper sensor you will want

Cadence reads plain Home Assistant entities. One that most buildings do not have yet is a template sensor
that says when the building is asleep. Create it under **Settings → Devices & services → Helpers →
Template**, or in YAML:

```yaml
template:
  - binary_sensor:
      # Building asleep: no motion in the common areas for 30 minutes, evenings only.
      - name: "Building Asleep"
        unique_id: building_asleep
        delay_on:
          minutes: 30
        state: >
          {% set quiet = is_state('binary_sensor.building_motion', 'off') %}
          {% set late = now().hour >= 21 or now().hour < 5 %}
          {{ quiet and late }}
```

Point **Settings → Sensors → Building senses → Building asleep** at `binary_sensor.building_asleep`.

## Dashboard card

The dashboard cards live in their own repository,
[`cadence-card`](https://github.com/BWilky/cadence-card): **cadence-card**, a tile for any dashboard
with a sheet (phones) or dialog (tablets) showing the switch, the current chapter, today's ribbon,
away mode, and controls for all of them; **station-cadence-view**, a phone view that wraps a
dashboard's light zones and opens them up while Cadence is switched off; and **station-cadence-tablet**, which
does the same on wall tablets. Installation, options and the
`script.cadence_command` script they use are in that repository's README. They show the first storyline; newer
versions can show another as well (see *In Home Assistant*, under *Storylines*).

This version needs `cadence-card` 1.6.0, `station-cadence-view` 1.17.0 and `station-cadence-tablet` 1.4.1, or
later. Older card files show Cadence as off whatever it does. Put the new files in when you update Cadence, and
reload every screen.

Cadence publishes these entities, for it and for your own automations:

| Entity | State | Useful attributes |
| --- | --- | --- |
| `sensor.cadence_status` | `running`, `hold`, `idle` or `off` (see below) | `paused` (only while Cadence is switched off), `chapter`, `variant`, `next`, `hold`, `timeline`, `dry_run`, `template`, `template_id`, `templates`, `day_detached`, `presence`, `away`, `last_command`, `events`, `events_dropped`, `sky`, `sky_mode`, `sky_sensor`, `weather`, `transition`, `tomorrow`, and, from 0.24.0, `after_midnight` (only when today has chapters that start after midnight), and, from 0.30.0, `closing` (only while the chapter fades out because the building is quiet: `until`, when that is over) |
| `sensor.cadence_chapter` | current chapter name, or `none` | `variant`, `since`, `next`, `next_at`, `template`, `template_id` |
| `sensor.cadence_days` (from 0.19.0) | how many of the coming days have a template chosen by hand | `days`, `dropped` (see *The coming days* below) |
| `sensor.cadence_sky` (from 0.30.0) | `dark` or `light` outside, as Cadence's looks read it (`unknown` until there is a level) | `level`, `level_key`, `lux`, `elevation`, `source`, `since` (see *Dark or light outside* below) |
| `sensor.cadence_playlists` (from 0.35.0, once a chapter has a playlist) | how many chapters play something from Spotify | `chapters` (see *Changing what a chapter plays* below) |

The states of `sensor.cadence_status`:

| State | Meaning |
| --- | --- |
| `running` | Cadence is on and a chapter, or the default beneath the day, is running. |
| `hold` | A manual hold is in force. |
| `idle` | Cadence is on and no chapter is running. |
| `off` | Cadence is switched off, whatever else is so. Then, and only then, `paused` is there: `since`, when it was switched off, and `until`, when it comes back by itself, or `null` when somebody has to switch it on. |

They are state-only entities: they are not in the entity registry, so they cannot be renamed,
and they reappear as soon as Cadence reconnects after a Home Assistant restart.

Three attributes say what the light level is (the smoothed reading and the live reading move every
tick, so they are on the Now page and not in the entity):

| Attribute | Meaning |
| --- | --- |
| `sky` | The light level now, by its key: `dark`, `cloudy` or `sunny` to begin with, or the key of any level you add. |
| `sky_mode` (from 0.12.0) | `night`, `dawn`, `day` or `dusk`, from the sun. |
| `sky_sensor` (from 0.12.0) | `live` (also while it settles after coming back), `waiting` (not answering, and the level kept for the **Judge the reading over** wait), `offline` (not answering, and the sun followed), `none` (no lux sensor chosen) or `unknown` (Home Assistant has not answered yet). |

A `timeline` row whose chapter waits on a condition (asleep, motion, a sensor) has `pending: true` and, when
the chapter has a latest start, `latest`: the time it starts whatever the condition says (it can be
after midnight). `latest` is `null` on every other row.

A row whose chapter starts by the sun with a light level (from 0.25.0) also has `light_from`: when it may
start by light. Until the chapter starts, its `start` is the sun time, the latest it starts; after it has
started by light, `start` is the time it started and `light_from` stays on the row, so a card tells the two
apart by the clock. The key is on no other row; the chapters of `tomorrow` and the rows of `after_midnight` carry it too
where they have one. It never changes with the light, only with the day.

Each row of `timeline` is one of today's chapters, and its `music` lists the music actions that
chapter runs: zones, fades and inputs first, then what plays (an empty list when it runs none), so a
dashboard can show which chapters start music, what plays and how the zones fade. A row whose music
comes from one of the chapter's music choices also has `music_name`, the music choice's name
("Christmas"); the key is absent when the chapter's own music plays.

| Key | On | Meaning |
| --- | --- | --- |
| `kind`, `entity_id` | every action | What it does (`spotify_context`, `volume_fade`, `mute`, …) and the media player it targets |
| `label`, `image` | `spotify_context`, `play_playlist` | Name and cover art of what plays |
| `device`, `shuffle` | `spotify_context` (`shuffle` also on `play_playlist`) | Spotify Connect device and shuffle |
| `volume` | `volume_fade`, `volume_set` | Target level, 0 to 1 |
| `from_volume`, `from_zero`, `minutes` | `volume_fade` | Where the fade starts and how long it takes |
| `source` | `source` | The source selected |
| `failed`, `error` | an action Home Assistant refused | `true`, and what Home Assistant answered (cut to 200 characters) |

A key appears only when it is set. The list is the music the chapter gets on the day: its own, or
that of the first music choice that holds. For the chapter running now it is the music that was
started.
From 0.34.0 a row has `music_new: true` when its music would put an end to what is playing now, and the entity has
`music_change` while a change of music is under way: `state` (`waiting` or `changing`), the `chapter` it is of, and, while it waits,
`until` when at the latest. Both need the speaker chosen in Settings.
`failed` appears on today's row of the chapter that ran the action, once it has run, and goes
when that action works on a later try: the chapter is started again by hand, or the `template`
command runs its music again. It says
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
| `transition` | A slow fade of a minute or more while it runs, of the Lutron lights or the lamps: `since`, `until`, `what` and `label`. Otherwise `null`. |
| `tomorrow` | Tomorrow's template and chapters as the Planner predicts them now, or `null` when tomorrow has no template and no chapters (also when the default beneath every day will run). |

The events:

| `type` | Fields | Recorded when |
| --- | --- | --- |
| `state` | none | The band changed with no other event to carry it. The day's first event, and the first after Cadence starts and has connected to Home Assistant, is a `state` event when nothing else happened at that moment, so the day always opens with its band. A restart adds one, unless it records something else, such as a chapter that started while Cadence was stopped. |
| `chapter` | `id`, `name`, `color`, `by` | The running chapter changed, or its name or colour did (a template change to a copy that keeps the chapter ids, or the chapter renamed). A chapter that started while Cadence was stopped is recorded when it starts again. `by` says what started a chapter that waits on a condition: a sensor's name, `motion`, `asleep`, or `hard start` when its latest start came first; `light` for a chapter that started sooner by light (from 0.25.0); and `hand` for one that somebody started early (from 0.33.0). It is left out for a chapter that starts at its time. |
| `lights_on` | `cause` or `by_hand: true` | *Run only when occupied*: the building came into use, seen by the sensor named in `cause`, or a light was switched on or changed by hand. From 0.30.0 also when somebody seen (`cause`) brings back the look of a chapter that was fading out. |
| `fading_off` | `quiet`, `fade` | It was quiet for `quiet` minutes and the fade to off began, over `fade` minutes; from 0.30.0 also the fade to the default beneath, of a chapter that ends when the building is quiet. |
| `empty` | `quiet` or `by_hand: true`, both optional | The building is empty and its lights are off: `quiet` when the timeout fired the off scene directly, `by_hand` when everything was switched off by hand, neither when a fade-off ended. |
| `hold` | `reason`, `until` | A manual hold began. `reason` is the sentence Cadence shows for it; `until` is when it ends, left out when it has no end time. |
| `hold_released` | `why` | A manual hold ended: `resume` (released from the app or the `resume` command), `chapter` (the next chapter), `timeout`, `away` (an Away change of look), `template` (a template change), `in_use` (the building came into use, or somebody was seen while a chapter faded out), `quiet` (a chapter began to fade out because the building is quiet, from 0.30.0), `empty` (it emptied) or `other` (a look applied by hand). |
| `variant` | `from`, `to` | The running chapter changed variant. Both are variant labels. |
| `chapter_hold_released` | `name`, `why` | A chapter that was holding the following ones back let go: `sensor_cleared` or `hard_end`. |
| `applied` | `name`, `variant` | A chapter was applied by hand; `variant` is the label of the variant applied. |
| `template` | `name`, `when` | Today's template changed. `when` (`now` or `next_chapter`) is there when the `template` command or a template picked in the Planner made the change, and left out when a rule did, or the Planner's Reset or Undo. |
| `pause` (from 0.31.0) | `off` | Cadence was switched off (`true`), or is on again (`false`), by somebody or by itself. |
| `music_failed` | `entity_id`, `label`, `error` | Home Assistant refused one of a chapter's music actions (see `failed` above). |
| `away` | `what`, `cause` | A step of an away period: `started` (the away lights), `visit` (someone is in; `cause` is what saw them), `returning` (fading back to the away lights) or `ended` (`cause` says why, such as `ended early` or `the period is over`). A period that begins with someone in starts with `visit`, without a `started`. |
| `sensor` | `which`, `down` | The *Run only when occupied* sensor (`presence`), the Away sensor (`away`) or the light sensor (`sky`, from 0.12.0) became unavailable (`down: true`) or came back (`down: false`). The light sensor's events are not published in `events` yet: the phone view would show them as the presence sensors. Cadence's Activity page shows them, and `sky_sensor` says `offline` while the light sensor is. The light sensor's `down: true` is recorded once Cadence has begun to follow the sun, after the **Judge the reading over** wait, so a dropout shorter than that records nothing. |

`band` is the state the building is in once the event has happened, until the next event. Cadence
stamps it within a few seconds, and an event is published only once it has its band. Nothing is
recorded while Cadence is starting up, until it has connected to Home Assistant.

| `band` | The building is |
| --- | --- |
| `lit` | on its chapter's look, run by Cadence (during an Away visit too) |
| `hold` | on a manual hold |
| `fading` | fading off (*Run only when occupied*), fading out to the default beneath, or fading back to the away lights |
| `empty` | empty, with its lights off (*Run only when occupied*) |
| `off` | not run by Cadence: it is switched off, or no chapter is running |
| `away` | on the away lights |

A day keeps at most 60 events: when another comes, the oldest goes and `events_dropped` counts it.
An event that repeats the latest one of its type, with the same fields, less than a minute after it
is not recorded. A sensor's trouble is recorded once, when it first becomes unavailable, and it is
recorded as back only once it has stayed available for a whole minute, so a sensor that flaps is one
`down: true` and one `down: false`. A `down: false` can come with no `down: true` before it when the
trouble began the day before. Minutes (`quiet`, `fade`) are whole numbers when they are whole.

`transition` is set while Cadence has a fade of a minute or more under way through Lutron Scene Fade
(see *Slow fades for Lutron scenes*), or a lamp fade (see *Lamps*), or both; a lamp fade alone is
enough. `what` is `template` when a template change or Away set the
fade's length, `variant` for a variant change and `chapter` otherwise; `label` is the chapter's name
(the variant's label for `variant`). It is never set in a dry run, for a look applied by hand or
brought up for someone walking in (those are instant), for the fade back to the away lights after a
visit (the band says `fading`, as it does for a fade-off), or when the integration took none of the
scenes and no lamp had far to go. It is cleared once `until` has passed, and earlier when the next
look is applied, a manual hold begins, a fade-off begins, the building empties, a scene is tested,
Cadence starts, or the connection to Home Assistant drops or comes back. A lamp fade carries on
through a restart or a reconnect, and its `transition` stays with it.

`tomorrow` has `date`; `template` and `template_id` (`null` on a day with its own chapters);
`template_kind` (`default`, `rule`, `custom` for a template chosen for that day, `own`, or `away`);
`pending` (true while a rule may still change the template); `away` (true on a day inside an away
period, when the chapters are the Away template's: what an empty building runs; `template_kind` is
then `away` and `pending` false); and `chapters`, the enabled ones, with `id`, `name`, `color`,
`kind`, `nominal` (when it starts; its earliest time, for a chapter that waits on a condition),
`latest` (as on `timeline`), `light_from` (as on `timeline`, only on a chapter with a light level) and
`fade` (minutes).

Home Assistant's recorder stores no attributes at all for a state whose attributes pass 16,384
bytes, so Cadence keeps those of `sensor.cadence_status` under 14,000. On a day that carries more,
things go in this order until they fit: `light_from` (`start` is true without it),
the `error` of music actions that failed (`failed` stays),
cover art (`image`), all but the newest 20 events, `tomorrow` (it becomes `null`), `music` on every
`timeline` row, and the rest of the events. Events cut this way are counted in `events_dropped`.
Today's chapters and `transition` are never cut. Should the attributes still be over after all of
that, Cadence logs a warning with their size, once until they fit again.

Automations can drive Cadence with the `cadence_command` event (or the script):

```yaml
action: script.cadence_command
data:
  command: resume    # switch | resume | apply | schedule | template | away | condition | playlist | recompute | show
```

The `condition` command needs the event form, not the script: see *Switching a condition from Home
Assistant* below.

The event returns nothing to whoever fired it, so the outcome of the latest command is published
as `last_command` on `sensor.cadence_status`: `command`, `ok`, a `message` fit to show a person
("Today switched to Occupied Day", or the reason it was refused), `at` and `user_id`.

### Switching Cadence from Home Assistant

The `switch` command (from 0.31.0) is the switch of the Now page (see *Switching Cadence off*):

```yaml
action: script.cadence_command
data:
  command: switch
  mode: off_today        # on | off | off_today
```

| `mode` | Cadence is then |
| --- | --- |
| `on` | on: the look that is right now comes up at once. |
| `off` | off until somebody switches it on. |
| `off_today` | off for the rest of today. |

`on` and `off` written without quotes, which YAML reads as true and false, are taken as on and off. Any other mode
is refused. With several storylines the command is for the first unless `storyline` names another. The outcome is
in `last_command`: "Cadence is off until 06:46", or "Cadence is off for Exterior until 06:46" on a site with more than
one storyline. Sending the same mode again changes nothing. To follow it in an automation, watch for the state `off` of
`sensor.cadence_status`.

### Starting a chapter early from Home Assistant

The `apply` command starts a chapter of today that is still to come (see *Starting the next chapter early*, under **Music**), and
`schedule` takes that back:

```yaml
action: script.cadence_command
data:
  command: apply
  chapter_id: evening
  fade_minutes: 5    # from 0.33.0; left out: at once
  music: auto        # from 0.33.0
```

| Field | Meaning |
| --- | --- |
| `chapter_id` | The `id` of its row in `timeline`. Left out, or the chapter that is running: its look is sent again, which also finishes a fade under way. |
| `variant_key` | One of its looks. Left out: the look that is right for it. |
| `fade_minutes` | How long the lights take. A fade under a minute goes at once. |
| `music` | `auto`: the chapter's music starts unless it is on already. `now` and `after_song` (0.34.0) do the same, and say whether it waits for the song to end, whatever the chapter says. Left out: it starts again. |

While a chapter that was started early runs, `chapter` has `by: hand`; in `timeline` its `start` is when it was started and its
`nominal` its own time, and the chapters it jumped over have `enabled: false`. The answer is in `last_command`: "Evening started early, fading over 5 min", "Back to schedule", or why not.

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
today's chapters come from the new template. Picking a template in the Planner runs this same
command, so the two always agree.

| Field | Values | Default | Meaning |
| --- | --- | --- | --- |
| `template_id` | id or name | required | Names are matched without regard to case. `default` or empty hands the day back to its rule or the default template (a template whose own id is `default` is chosen instead; send empty to clear). |
| `when` | `now`, `next_chapter` | `now` | `now` applies the new template's current chapter at once, even when it has the same chapter id as the one running. `next_chapter` changes nothing visible until the next chapter starts. |
| `fade_minutes` | number, 0 or more | the chapter's own fade | For `when: now`. `0` is instant. Lutron keypad scenes fade over this time (under a minute they fire directly); other scenes use their own transition. |
| `music` | `auto`, `now`, `keep`, `restart` | `auto` | `auto` starts the new chapter's music only when it differs from the music that is on. `now` (0.34.0) does the same without waiting for the song to end. `keep` leaves music alone. `restart` runs the chapter's music as on entry. |
| `replace_own` | `true`, `false` | `false` | A day with its own chapters is refused unless this is true; true drops them (and the day's chapter tweaks) and keeps its notes and occupancy. |
| `date` | `YYYY-MM-DD` | today | Sets another day's template. Stored only: nothing is applied. |

A hold is released, because the person asked for the change (unless the switch is into a template
that runs only when occupied and nothing is sent; see below). While Cadence is switched off the choice is
saved and nothing is applied; `last_command` says so, with the time it comes back when it does so by itself
("Today switched to Occupied Day (saved, Cadence is off until 06:46)"), and the new look comes up when
Cadence is on again. With `when: next_chapter` the message names the new template's next chapter today
and its time ("it takes over at its next chapter, Evening, at 18:30"), since that is where the
change shows; a chapter still waiting on a sensor has no time yet. When today is left with no template there is
no such chapter: "the lights stay as they are until the next chapter". And after midnight, while an evening of
yesterday's is still on and today has no chapter to come, the message says so: "Evening runs on from yesterday
until it ends". The swap applies exactly the
chapter Cadence would be running on that template right now: a chapter still waiting for its sensor
is never forced, and a chapter being held back stays held.
Before the new template's first chapter of the day nothing is applied; it starts at its own time, and
until then a chapter of yesterday's that is still on goes on as if nothing had been changed.
Later in the day `when: next_chapter` waits through changes of sky or motion as well. Tweaks made in the Planner to
chapters the new template also has are kept; the rest are dropped. Every field may be sent empty,
which counts as not given.

With *Run only when occupied*: swapping away from such a day ends the mode and brings the new
template's look up, even in an empty building.

Swapping into one lets the sensors decide (from 0.19.0). The switch itself does not count as someone
being there, so it never lights a building nobody is in. With `when: now`:

| The building | What happens |
| --- | --- |
| The sensor sees someone, or today already ran only when occupied and counted the building as in use (its quiet time has not run out) | The new template's look comes up, with the fade asked for. |
| Nobody is seen and the lights are off | Nothing is sent. Whoever walks in gets the new look at once. |
| Nobody is seen, lights are on, and today did not run only when occupied before the switch | Nothing is sent, and the lights are left as they are. The first person the sensor sees gets the new look at once; if nobody is seen, the lights fade off after the quiet time. |
| Already fading off | The fade-off carries on. |

In the last three cases a manual hold is not released, and the message says why the lights stayed as
they were ("nobody is in the building, so the lights stay off until someone comes in"). Whoever comes
in gets the new template's music as well as its look. Lights switched on or changed by hand at the
moment of the switch are the exception: they stay as they were set, as hand-set lights always do,
even when someone is then seen ("lights were set by hand, so they stay as they are until the quiet
time runs out"). With
`when: next_chapter` nothing is sent, as on any template, and someone walking in before the next
chapter gets the new template's look. Before 0.19.0 such a switch counted as someone arriving: the
look came up even in an empty building, and the quiet time started from the switch.

`templates` on `sensor.cadence_status` lists every template (`id`, `name`, `color`, `description`,
`default`) for a picker, `template_id` is the one today runs (`null` on a day with its own
chapters), and `day_detached` says when to ask before sending `replace_own`. From 0.19.0 each entry of
`templates` also has `occupied_only`: `true` when the template runs only when occupied, so that a picker can
say, before it sends, that nothing comes on until somebody is there. It changes only when a template or the
settings do.

### Changing what a chapter plays

The `playlist` command (from 0.35.0) gives a chapter another Spotify playlist or album, for good. The cards' **Change playlist** sends it:

```yaml
action: script.cadence_command
data:
  command: playlist
  chapter_id: coffee                                # as sensor.cadence_playlists has it
  media_id: spotify:playlist:37i9dQZF1DX4sWSpwq3LiO   # or spotify:album:…
  media_title: Peaceful Piano                       # the name Cadence shows; optional
```

| Field | Meaning |
| --- | --- |
| `chapter_id` | The chapter, by the `id` in `sensor.cadence_playlists` |
| `choice` | Which of its playlists: empty for its own, else the `choice` of a line, for its other music |
| `media_id` | The playlist or album, as a Spotify URI |
| `media_title`, `media_image` | Its name, and the address of its cover (`https://`). Without a name Cadence shows the URI |

It plays from the next time the chapter starts, in every template that uses the chapter; what is playing plays on. Only a chapter that
plays something from Spotify already can be changed, and nothing but the playlist changes.

`chapters` of `sensor.cadence_playlists` has an entry for each chapter a template or today uses that plays something from Spotify: `id`,
`name`, `color`, `rows` (its places in today's `timeline`, by their `id`; empty when it is not on today) and `lines`, one for each
playlist: `choice`, `name` (empty for the chapter's own), `label`, `image`, `entity_id` (the player) and `today` (it is the one for
today). A chapter kept in one day alone is not in it.

### Switching a condition from Home Assistant

The `condition` command (from 0.26.0) switches a named condition by hand for a date, exactly as the
Planner's **On for this day**, **Off for this day** and **From its own rules** do (see *The Planner*
and *Conditions*):

```yaml
event: cadence_command   # an action that fires the event
event_data:
  command: condition
  name: Group in       # the condition's name, exactly as in Settings
  value: "on"          # on | off | auto
  date: "2026-12-25"   # optional: today when left out
```

`script.cadence_command` takes `name`, `id` and `value` too when it is the script in the card repository's
README from `cadence-card` 1.4.0 on. An older one does not pass them on: put the newer one in, or fire the event
itself, as above.

| Field | Values | Default | Meaning |
| --- | --- | --- | --- |
| `name` | text | | The condition's name, matched exactly (capitals included). Refused when no condition has it, or when two have it ("send the id of the one you mean"). |
| `id` | id | | Instead of `name`: the condition's id. It is made from the name when the condition is first saved, in lower case with underscores ("Group in" becomes `group_in`, or `group_in_2` when that is taken), and never changes, even when the condition is renamed. The pages do not show it; `/api/settings` lists it. Used when both are sent. |
| `value` | `on`, `off`, `auto` | required | `on` and `off` switch it for the date; `auto` puts it back to its own rules. Capitals do not matter, and `on` and `off` written without quotes (which YAML reads as true and false) are taken as on and off. |
| `date` | `YYYY-MM-DD` | today | Any day ahead, or up to seven days back. Today is the building's today; sent without a date before Cadence knows where the building is, the command is refused ("send a date"). |

It acts for the whole site: every storyline sees the switch. The outcome is in
`last_command` ("Group in: switched on by hand for Dec 25", or why it was refused), and Activity says
the same; a refused command adds a warning, "Condition command refused: …". Sending the same value
again changes nothing.

### Dark or light outside

`sensor.cadence_sky` (from 0.30.0) says `dark` or `light`, by the same answer the looks go by: `dark` is the
first light level, `light` any other. Use it for what Cadence does not run itself, such as a sign or a blind,
so that everything agrees on when it is dark:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.cadence_sky
    to: dark
```

| Attribute | Meaning |
| --- | --- |
| `level`, `level_key` | The light level by its name and by its key |
| `source` | `sensor` while the light sensor is followed, `sun` while it is not (offline for longer than the **Judge the reading over** wait, or none is chosen) |
| `lux`, `elevation` | The outside light and the sun's height **when the answer last changed** |
| `since` | When that was. After a restart of Cadence it is the start |

It is posted only when the answer, the level or the source changes, not with every reading, so it does not fill
Home Assistant's recorder. For the light as it is now use the light sensor itself.

### The coming days

`sensor.cadence_days` (from 0.19.0) lists the four weeks after today, so a dashboard can show and
change what a coming day runs. Today is not in it: `sensor.cadence_status` has today, and `tomorrow`
has tomorrow's chapters. To give a coming day a template, send the `template` command with its
`date`. The phone card's *Coming days* list, which reads this entity, comes with the card's next
version.

Its state is how many of those days have a template chosen by hand. Its `days` attribute has one entry
per day, tomorrow first:

| Key | Meaning |
| --- | --- |
| `date` | `YYYY-MM-DD` |
| `template`, `template_id` | The template the day is expected to run, as the Planner predicts it now. `null` on a day with its own chapters, or when nothing runs. |
| `kind` | How it was decided: `custom` (chosen for that day), `rule`, `default`, `own` (the day's own chapters) or `none` (no template: nothing runs, or the default beneath every day alone). |
| `pending` | `true` while a rule that cannot be judged yet may still take it: one that reads a sensor, so can only be judged on the day, or one that reads a calendar that cannot be read and of which nothing it said before still counts (see *Conditions*). |
| `away` | `true` when the day is inside an away period (and Away is set up). The entry still names the day's own template, which is what someone walking in gets. |
| `holds` (from 0.26.0) | The names of the named conditions that hold that day, in the order of the list in Settings (one switched on by hand or by a calendar pick counts; one that cannot tell does not). The key is there only on a day where one holds, so a site with no named condition posts what it did before. |

The list is worked out again whenever a plan, a template or the settings are saved, when the date
changes, and otherwise once a minute, and it is posted only when it has changed. Calendar rules can
decide days up to four weeks out, so Cadence keeps that whole stretch of calendar events fresh, not
only today's. Its attributes are kept under the same limit as those of `sensor.cadence_status`;
should they ever pass it, `holds` goes first, a day at a time from the far end, then days are cut from
the far end and `dropped` counts them.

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
Cadence's **Settings → System → Connections → Calendars**. Events appear in the planner columns and pane. To make a template
follow them, add a rule under **Templates → Rules** with a calendar condition ("title contains
camp, retreat"); the rule editor's preview shows which upcoming days it would take. For a kind of day
used in several places (a group in, a wedding), make a named condition once and use it in rules, looks
and music choices (see *Conditions*). Two folds under the rules show what they make of an event and of the
coming days (*The Templates page*, "Checking the rules").

**Saying it in so many words.** An event titled `Cadence: Vacant` can switch a condition for its dates,
whatever else is on the calendar: a **calendar pick** (see *Conditions*). It is also an event like any
other, so put picks on a calendar that no rule for "any event" reads, or give such a rule words to look
for.

**Which days an event counts for.** The dates it covers on the building's own clock. An all-day event
from Friday to Sunday counts for the three days. A booking from 18:00 to 23:00 counts for that day, one
from 22:00 to 01:00 for both days, and one that ends at midnight only for the day before that midnight:
from 18:00 on Friday to 00:00 is a booking for Friday, not for Saturday. One written in another time zone
counts for the dates it has here.

**How often.** Cadence reads the calendars for yesterday to four weeks ahead, again once a read is 15
minutes old. So a change made on the calendar shows in Cadence within about a quarter of an hour, and
for today it counts until **Rules may take today until** (see *The Templates page*).

**When a calendar cannot be read,** because Home Assistant did not answer for it, or it is unavailable
or unknown there, it is not taken as an empty calendar. Cadence goes by what it last said, for up to 48
hours, in memory only (see *Conditions*, "As last known"), and asks for the calendars again once a
minute while a condition reads one that is out. Activity says so once, in a storyline that uses a
calendar: `The calendar "calendar.north_hall" could not be read` for one among others that answer, and
"The calendars could not be read: …" when the call itself fails, as it does when none of them can be
reached. When one is back it says `The calendar "calendar.north_hall" is being read again`, or "The
calendars are being read again" after all of them were out. If only some come back then, that one line
is said, and a calendar still out is named once it is back too. A restart of Home Assistant may write
such a pair of lines, while its calendars are loading.

## Local development

```bash
cd cadence/backend && pip install -e ".[dev]" && pytest
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<token> CADENCE_DEV_NO_AUTH=1 \
  CADENCE_DATA_DIR=./.data CADENCE_STATIC_DIR=../frontend/dist python -m cadence
cd ../frontend && npm ci && npm run dev   # proxies /api to :8199
```
