# Cadence architecture

How the Cadence add-on works inside, for someone (a person or an agent) who has to change it and has not seen the code before. `cadence/DOCS.md` is the manual for people who use Cadence; this file is about the code.

Written on 2026-12-21 against Cadence 0.19.0. Names of files, classes and functions are given so you can search for them; line numbers are left out because they drift. If you change how a part works, change its section here in the same commit.

This repository is public. Keep the details of any one site (host names, addresses, dashboard names) out of this file.

## Contents

1. What Cadence does
2. Words
3. The system around it
4. Repository map
5. The process
6. What is stored
7. The data model
8. The engine
9. Lutron keypad scenes and slow fades
10. Lamps
11. Music
12. Talking to Home Assistant
13. The web API
14. The front end
15. Dashboard cards
16. What survives a restart
17. Rules the code keeps
18. Tests
19. Build and release
20. Before you change something
21. Known quirks
22. Further reading

## 1. What Cadence does

Cadence gives a building a daily storyline. A day is a list of **chapters** (Coffee Bar, Breakfast, Daytime, Evening, Nightlight). Each chapter has one or more **looks**, and Cadence picks the look that fits the moment: how light it is outside, whether anyone is moving, whether the building is asleep or occupied. Applying a look presses Lutron RadioRA 2 keypad scenes and sets ordinary Home Assistant lamps. The chapter itself carries the music, which starts once, when the chapter comes on.

Cadence does not hold the Lutron light levels. Those live in the keypad scenes on the Lutron repeater; Cadence chooses which scene to press and how slowly to arrive at it. Lamps are the exception: their levels are kept in Cadence as lamp scenes.

It also steps back when people take over. If someone presses a keypad or changes a lamp, Cadence holds off until the next chapter. It can leave an empty building dark and bring the look up when someone walks in, and it can run a separate Away template while the site is closed.

A building can have more than one **storyline**: parallel days that run side by side, each with its own templates, scenes, plans and chapters. Everything described below is one storyline, `main`, which always exists. A site that has only `main` behaves as it did before storylines existed. Another storyline is added by writing a `storyline` document (section 6); the app has no page for that yet. Which storylines run is read from those documents at start, so adding, removing or fixing one needs a restart. A document that does not validate, or is stored under a key that is not its id, is not used and is named in the activity log.

## 2. Words

| Word | Meaning | Model |
|---|---|---|
| Cadence Scene | A named look: Home Assistant scenes to turn on (each with an optional keypad LED switch), lamp scenes, extra service calls. It holds no music. | `CadenceScene` |
| Lamp | Any `light.` or `switch.` entity: a Wi-Fi bulb, a Lutron zone, a plug. A switch has two levels (0 off, anything else on), no tone, colour or floor (`SWITCH_CAPS`). A lamp is in one group on the whole site. A switch that is a scene link's `led_entity` cannot be a lamp. | – |
| Lamp group | A set of lamps with a shared floor, the lowest brightness at which they still work, and `leave_alone`: once a lamp of the group is changed by hand, Cadence sends it nothing until the night ends (section 10). | `LampGroup` |
| Left alone | A lamp of a `leave_alone` group that was changed by hand: marked in `LampRunner.left` until the night ends. Not the same as a lamp in no group, which Cadence never sends anything. | – |
| Lamp scene | A brightness and optional colour per lamp, plus an optional tone for the whole scene. | `LampScene` |
| Shared chapter | One entry in a storyline's list of chapters: its name, colour, note, variants, fade, motion sensor, sky timing, music and what a change made by hand does (`on_hand_change`: hold until the next chapter, hold for a set time (`hold_minutes`), carry on or put back; hold until the next chapter when unset, as every chapter behaved before). Stored once and used by any number of templates and days; a change to it reaches every one. | `ChapterDef` |
| Chapter | A block of the day: how it starts, an optional hold, a fade time, its music, its variants. On a template or a day it is a use of a shared chapter (`ref`): the place holds how it starts, its hold and whether it is switched on, and the rest comes from the shared chapter. A chapter with no `ref` is written out in full, as every chapter was before 0.20; it still runs. | `Chapter` |
| Chapter music | What a chapter plays (`plays`) and how the zones are set (`setup`), plus its music choices. | `ChapterMusic` |
| Music choice | Other music for the days that pass its conditions ("Christmas"). The manual says *condition*. | `MusicChoice` |
| Variant | One look of a chapter: a condition and the Cadence Scenes it applies. The one with no condition is the default. The code says *variant*; the manual says *look*. | `Variant`, `VariantCondition` |
| Template | A whole day's chapters, plus optional "run only when occupied" settings. | `Template` |
| Day plan | What is different about one date: a chosen template, moved starts, forced variants, or the day's own copy of the chapters. | `DayPlan` |
| Detached day | A date that runs its own copy of the chapters (`DayPlan.chapters` is set). | – |
| Rule | Conditions that give a date its template (calendar event, weekday, date range, sensor). | `TemplateRule` |
| Light level | How bright it is outside, as a position in the owner's list (Dark, Cloudy, Sunny to begin with). | `SkyLevel` |
| Sensor group | A named set of binary sensors, referenced as `group:<id>`. | `SensorGroup` |
| Manual hold | Cadence has seen a hands-on change and is leaving the lights alone: until the next chapter, or for the chapter's `hold_minutes` (`timed`). | `ManualHold` |
| Chapter hold | A chapter that stays on, and keeps later chapters waiting, while a sensor is in a state. | `ChapterHold` |
| Auto mode | Whether Cadence is driving the building right now. | – |
| Tick | One pass of the engine's loop. | `Engine.tick` |
| Storyline | A parallel day with its own templates, scenes, lamp groups, lamp scenes, plans and runtime state. `main` always exists. Settings are shared, except the fields in `STORYLINE_FIELDS`. | `Storyline` |
| Site | All the storylines' engines, run one after another under one lock. | `Site` |

## 3. The system around it

```
                         Home Assistant
        ┌──────────────────────────────────────────────────────┐
        │  lutron integration ── RadioRA 2 repeater ── lights  │
        │  Lutron Scene Fade (custom integration)              │
        │  light.*, switch.* lamps  media_player.*, SpotifyPlus│
        │  sensors, sun.sun, calendars                         │
        │  sensor.cadence_status, _chapter, _days         ◄──┐ │
        │  event bus: cadence_command ─────────────────────┐ │ │
        └───────────▲──────────────────────────────────────┼─┼─┘
        WebSocket + │ REST (Supervisor proxy)               │ │
        ┌───────────┴──────────────────────────────────────▼─┴─┐
        │  Cadence add-on (one Python process, port 8099)      │
        │   HAClient ── Engine ── Store (SQLite)               │
        │                 │                                    │
        │   FastAPI: /api, /api/ws, the built web UI           │
        └───────────▲──────────────────────────────────────────┘
                    │ ingress (or the optional Google-login port)
              the web UI in a browser

        Dashboard cards (separate repository) read sensor.cadence_status
        (and, from their next version, sensor.cadence_days)
        and send cadence_command events. They never talk to the add-on,
        except one admin-only fallback (section 15).
```

Three things outside this repository matter:

- **Lutron Scene Fade**, a Home Assistant custom integration (`github.com/BWilky/lutron_scene_fade`). It fades a keypad scene over minutes. Cadence works without it but then every look arrives at the keypad button's own programmed fade.
- **SpotifyPlus**, an integration Cadence uses to search Spotify and start playback.
- **The dashboard cards** (`github.com/BWilky/cadence-card`), which show Cadence on phones and wall tablets.

## 4. Repository map

```
repository.yaml               add-on repository manifest
README.md                     install, layout, how to run and release
ARCHITECTURE.md               this file
.github/workflows/build.yml   tests, then multi-arch images to GHCR
cadence/                      the add-on
  config.yaml                 add-on manifest: version, ingress, options
  Dockerfile  run.sh          node build of the UI, python runtime
  DOCS.md  CHANGELOG.md       the manual; what changed per version
  translations/en.yaml        labels for the add-on options
  backend/
    pyproject.toml            version, dependencies, pytest and ruff settings
    cadence/
      __main__.py  main.py    start uvicorn; wire everything; serve the UI
      config.py               add-on options and environment
      store.py                SQLite document store
      storylines.py           one storyline's view of the store
      models.py               every data shape (pydantic)
      migrate.py              settings schema versions; music moved from scenes to chapters
      seed.py  seed_data/     starter configurations
      ha/client.py            Home Assistant WebSocket and REST client
      api/                    auth.py, routes.py, lamps.py, ws.py
      engine/
        engine.py             the engine (about 3,300 lines)
        site.py               the engines of every storyline, and the loop that ticks them
        schedule.py           chapters to times
        rules.py              template rules
        suntimes.py           sunrise, sunset, sun elevation (astral)
        sky.py                the light level tracker
        actions.py            Executor: scenes, music actions, Lutron fades
        lamps.py              lamp arithmetic (pure)
        lamp_runner.py        sending lamps their levels, fades, checks
        ha_scenes.py          lamp scenes mirrored as Home Assistant scenes
        presence.py           the quiet-time lookup
        journal.py            the day journal
        publish.py            the three status entities
    tests/                    pytest; conftest.py has the fake Home Assistant
  frontend/                   React 18 + TypeScript + Vite
    src/App.tsx  api.ts  types.ts  styles.css
    src/pages/                Now, Planner, Templates, Scenes, Lamps, Settings, Log
    src/components/           editors and shared pieces
```

## 5. The process

`run.sh` runs `python -m cadence`. `__main__.py` reads the options, sets up logging and starts uvicorn on `cadence.main:app`, port 8099.

**Wiring.** `main.py` builds everything at import time, in this order: options, the WebSocket `Broadcaster`, the `Store` (`<data_dir>/cadence.db`), the `HAClient`, the `Site`, the `Auth` object. `Site.__init__` builds the `main` engine first, then one engine for each `storyline` document that is used (a valid one stored under its own id; a hand-written one that is not is left out and named in the activity log). A storyline whose engine cannot be built is left out and named in the activity log; it does not stop the others. `Engine.__init__` loads the saved runtime state and registers its listeners on the client. The primary engine (`main`) also runs the settings migration and the music migration.

**Start-up** (`lifespan`): load the starter seed if there are no templates at all, start the client, start the site's loop. **Shutdown:** stop the site, which stops each engine (each marks its three status entities unavailable), stop the client, close the store.

**Options** (`config.py`, from `/data/options.json` and the environment):

| Option | Default | Meaning |
|---|---|---|
| `dry_run` | `true` | Work everything out and log it, but call no Home Assistant service. |
| `log_level` | `info` | |
| `external_url`, `google_client_id`, `google_client_secret`, `allowed_emails`, `session_secret` | empty | The optional Google-login address for the planner. |
| `CADENCE_DATA_DIR` | `/data` | Where the database and options file live. |
| `CADENCE_STATIC_DIR` | `/app/static` | The built web UI. |
| `CADENCE_PORT` | `8099` | |
| `HA_URL`, `HA_TOKEN` | unset | Development: talk to a Home Assistant directly. Otherwise the Supervisor proxy and `SUPERVISOR_TOKEN` are used. |
| `CADENCE_DEV_NO_AUTH` | unset | `1` lets every request in as "Developer". |

There are two dry-run switches: the add-on option and `Settings.dry_run` in the app. Either one makes `Engine.is_dry_run()` true.

**Who gets in** (`api/auth.py`, checked in this order): development no-auth; a request from the Supervisor's ingress proxy address that carries the ingress header (Home Assistant has already signed the user in); a signed session cookie from a Google login whose email is on the allow list. `/api/health` and `/auth/*` are open. Everything else under `/api/` answers 401, and pages redirect to the login.

**Serving the UI.** `main.py` serves the built files and falls back to `index.html` for any other path. On the way out it injects `<base href>` and `window.__CADENCE__` (base path, version, user) into the page, which is how one build works both under the ingress path and at `/`.

## 6. What is stored

Scenarios that went wrong while changing what is stored, and the rules that now stop them, are in `EDGE_CASES.md` ("Upgrades and stored documents" and "Saving from the app"); read them before changing a stored shape.

Everything is a JSON document keyed by `(kind, id)` in one SQLite table, `docs`. A second table, `log`, holds the activity log (the newest 5,000 or so rows). `store.py` only moves JSON on and off disk; the pydantic models give documents their shape.

Each engine reads and writes through a view of the store (`storylines.py`, `StorylineStore`) that shows only its storyline's documents. `Store.keyed` (documents with their keys) is not reachable through a view: only `storylines.py` reads `storyline` documents that way, from the plain store. `tests/test_storyline_store.py::test_every_kind_the_engine_stores_is_placed` reads the `KIND_*` names defined in `engine/engine.py` (not every stored kind: a kind stored under a name that is not a `KIND_*` constant there is not seen by it) and fails when one is in neither of `storylines.py`'s two sets nor the test's shared list. For `main` the view is the plain store: the same keys, and no `storyline_id` added. Every view, `main`'s included, joins shared chapters into templates and plans (first row below). For another storyline, the rest of the table:

| Kind | What the view does |
|---|---|
| `template`, `plan` (every storyline) | A get or a list fills each chapter that has a `ref` with the fields of its shared chapter (`chapters.join`, `SHARED_FIELDS`); the chapter documents are read only when some document returned has a `ref`. A chapter whose shared chapter is gone reads as `(missing chapter)` with one empty look, no music and no fade: it loads and sends nothing. A save stores each such chapter as its place alone (`chapters.strip`, `PLACE_FIELDS`: `id`, `ref`, `enabled`, `start`, `hold`), so a reader always sees whole chapters and the store never holds a second copy. A chapter without a `ref` is read and written as it is. |
| `scene`, `template`, `lamp_group`, `lamp_scene`, `chapter` | Lists and gets only documents whose `storyline_id` is the storyline's (no `storyline_id` means `main`). A save adds `storyline_id`. A save over an id that belongs to another storyline is refused with `StorylineConflict` (the API answers 409). A delete of one deletes nothing and returns `False` (the API answers `{"deleted": false}`). |
| `plan` | Kept under the kind `plan:<id>`, because plans are keyed by date. |
| `runtime` | Kept under the kind `runtime:<id>`. |
| `settings` | One flat view: the site's fields from `settings/main`, and the storyline's own fields (`STORYLINE_FIELDS`) from its `storyline` document. A save is split the same way. |
| log | Rows carry the storyline's id in a `storyline` column. `main`'s rows leave it empty. |
| everything else (`away`, `storyline`) | The plain store. |

The kinds of document, and what each holds:

| Kind | Id | Holds |
|---|---|---|
| `settings` | `main` | The `Settings` model: default template, rules, auto mode, sensors, sky, sensor groups, Away settings, and so on. |
| `scene` | the scene's id | A `CadenceScene`. |
| `template` | the template's id | A `Template`. A chapter that uses a shared chapter is stored as its place only. |
| `chapter` | the chapter's id (a slug) | A `ChapterDef`: one shared chapter. |
| `plan` | the date, `YYYY-MM-DD` | A `DayPlan`. Removed when it holds nothing. Its own chapters are stored as places, as a template's are. |
| `lamp_group` | slug | A `LampGroup`. |
| `lamp_scene` | slug | A `LampScene`. |
| `away` | short random id | One `AwayPeriod` each. Kept apart from settings so a card adding a period and a Settings save cannot overwrite each other. |
| `runtime` | `state` | What the engine must remember across a restart (below). |
| `runtime` | `journal` | Today's journal. |
| `runtime` | `template_runs` | When each template ran and what picked it; newest first, 20 kept. |
| `storyline` | the storyline's id | A `Storyline`: name, colour, order, and its own settings. Never one for `main`. |
| `plan:<id>`, `runtime:<id>` | as `plan`, `runtime` | Another storyline's plans and runtime records. |

`template_runs` is its own document, not a key of the runtime record: the tick rewrites `state` whenever the engine's memory changes, and the runs change only a few times a day, so they are written only when a run is added or a template is deleted (`Engine._save_runs`). Keeping them apart means the tick does not rewrite them along with the state.

**The runtime record** is written whole by `Engine._persist_runtime` and read in `Engine.__init__`:

| Key | What |
|---|---|
| `applied` | The look that is on: `date`, `chapter_id`, `variant_key`, `at`, `scenes`, `music` (the music that is on, see section 11), `sky` (the light level it was chosen with). `noted` marks a chapter counted as current without being sent (empty building); `deferred` marks one waiting for the next chapter after a template change. |
| `hold` | The manual hold: `active`, `since`, `until`, `reason`, and `timed` (it ends at `until`; a record without it ends at the next chapter). |
| `hand` | The latest change by hand Cadence judged (8.9): `at`, `text`, `outcome` (`hold`, `carry_on`, `put_back` or `gave_up`). Shown as `EngineStatus.hand_change`. A record without it loads as none. A change that ended with nothing done, and a restore in a dry run, leave it as it was. |
| `auto_override`, `auto_override_date` | Today's auto on/off chosen by hand. |
| `triggered` | When a conditional chapter started: `"<date>\|<chapter id>"` to an ISO time. |
| `released` | When a chapter hold let go, same keys. |
| `music_failed` | Music actions Home Assistant refused, per chapter. |
| `presence` | Where "run only when occupied" stands (`PresenceRuntime`). |
| `away` | Where the away period stands (`AwayRuntime`). |
| `transition` | A slow fade under way: `since`, `until`, `what`, `label`. |
| `lamps` | The lamps' targets, those changed by hand, and a fade's plan; and, only while some lamp is left alone, `left` (each such lamp with the target the look had for it, or null) and `night` (the ISO date the marks belong to). With none left alone the record has exactly the three older keys, so a site that uses no left-alone group writes what 0.21.0 did. |
| `sky` | The light level tracker's state. |
| `place` | The building's `time_zone`, `latitude`, `longitude` and `elevation`, as Home Assistant last gave them. Read at start, so the clock and the sun are the building's before Home Assistant has connected. |

Keys for the Away template's chapters carry an `away:` prefix (`Engine._ck`), so a chapter that shares an id with one on the day's template does not start with it. `triggered`, `released` and `music_failed` are pruned to today and yesterday.

**Settings have a schema version** (`migrate.py`, `CURRENT = 2`). `migrate_settings` runs once at start. Each step must be safe to run twice and must never raise on a stored value. Settings are always written at the current version (`Engine.save_settings`, `load_seed`). Only settings have a schema version.

**Music moved from scenes to chapters in 0.13** (`migrate_music`, also run once at start, before anything reads a template). It needs no version number: a chapter saved before 0.13 has no `music` key at all, and one saved since always has one (`null` when it has no music), so a chapter is moved once and an owner who later removes a chapter's music does not get it back. For each such chapter, in templates and in detached days, `lift_chapter_music` collects the music of each look's scenes. If the looks agree the chapter gets it; if not, it gets the music of the look with the most actions (the default look on a tie) and a note is written to the activity log. A scene that held only music is taken out of the looks. The scene documents keep their old `music` key until they are next saved, which is what lets a second run find nothing to do. A template's off scene (section 8.10) keeps what it did to the music: `_as_extra` turns its music actions into `extra_actions`, marked `music_as_extra` so it happens once.

**Chapters became shared in 0.20** (`migrate_chapters`, run by `Site.share_chapters` from `main.py`'s `lifespan`, once for each storyline, after `ensure_starter` and before the first tick). It needs no version number either: a chapter that has been moved has a `ref`, so a second run finds nothing to do, and a template put back from before the upgrade is moved again onto the chapters it had. It is not run in `Engine.__init__` because the starter seed is loaded after the site is built, and because the engines the tests build keep their chapters written out in full, which is what the tests describe. Every template is moved, then every day from two days ago onward (`SHARE_DAYS_BACK`, which `PUT /plans/{day}` uses too); older days keep the copy they have. `chapters.promote` does the work for each document: a chapter equal to a stored one in everything but its name, and named as it is or as an earlier run renamed it, uses that one. An earlier run's rename is the name followed by a bracket holding a number (`Night (2)`), a date (`Coffee (2026-09-22)`) or the name of one of the storyline's templates (`Coffee (Quiet day)`; `promote` reads the template names once per call, `_same_name` compares). Any other bracket is the owner's own name: "Coffee Bar (weekend)" and "Coffee Bar" stay two chapters even when they are equal. Any other chapter becomes a new chapter document under its own id made safe (`_2`, `_3` when the id is taken, in this storyline or another). Two different chapters with one name both stay: the later is renamed after its template (`Coffee (Quiet day)`) or its date, or numbered (`Night (2)`) when both are in one template, and a note says so in the activity log. The places keep their ids, so the chapter that is running stays the running one and the building sees nothing. A chapter that does not read as a chapter is left written out, with a note. `lift_chapter_music` passes over a chapter with a `ref`: its music, if any, is the shared chapter's.

**How long a hold lasts moved to the chapter after 0.20** (`migrate_hold_length`, run by `Site.share_chapters` for each storyline, just before `migrate_chapters`). It needs no version number: it acts only when the storyline's settings say `hold_mode: "timeout"`, and only on chapters with no `on_hand_change` key, each of which gets `"hold_for"` and the building's `hold_timeout_minutes` (60 when it is missing or not a positive number); a chapter that has the key has chosen. Then it writes the storyline's own stored `hold_mode` back as `"next_chapter"` (through the view, so another storyline's own setting is the one changed): it acts once, and a chapter written later without the key (a seed imported, a page left open) stays on "hold". It reaches the stored chapter documents and the chapters still written out in full in templates and in days from `SHARE_DAYS_BACK` days ago onward. It runs before `migrate_chapters` so that a building upgrading from before shared chapters keeps its minutes: the chapter documents `promote` makes are written whole, `on_hand_change` included, and could not be told from a chapter that chose "hold". Its one note ("Chapters now hold for N minutes after a change by hand, as the building's setting did") goes to the storyline's activity log. `Settings.hold_mode` and `hold_timeout_minutes` stay on the model, so stored settings load; nothing else reads them.

**Seeds** (`seed.py`, `seed_data/*.json`) are packaged starter configurations: scenes, templates and a settings patch. `starter` loads by itself on an empty database. Importing a seed writes only what is missing unless `replace` is asked for.

## 7. The data model

All in `models.py`. The front end mirrors them by hand in `frontend/src/types.ts`.

```
Settings ──► rules: TemplateRule[] ──► template_id
         ──► default_template_id
         ──► sky: SkyConfig ──► levels: SkyLevel[]
         ──► away: AwayConfig ──► template_id
         ──► sensor_groups, auto_schedule, ...

Template ──► chapters: Chapter[]
         ──► presence: PresenceConfig ──► off_scene_id

Chapter ──► ref ──► ChapterDef   (the shared chapter: name, looks, fade, music, ...; filled in by the store view)
        ──► start: ChapterStart   (clock | sun | motion | asleep | sensor)
        ──► hold: ChapterHold
        ──► enabled
        ──► pace: ChapterPace   (its own stay and end-of-chapter quiet time)
        ──► on_hand_change: hold | hold_for | carry_on | put_back   (what a change by hand does; `hand_mode(chapter)`; "hold" with no chapter)
        ──► hold_minutes   (how long a "hold_for" hold lasts; 60 by default)
        ──► music: ChapterMusic ──► plays, setup: MusicAction[]
                                ──► choices: MusicChoice[] ──► when: RuleCondition[]
                                                           ──► plays, setup, inherit_plays, inherit_setup
        ──► variants: Variant[] ──► when: VariantCondition
                                ──► scene_ids ──► CadenceScene

CadenceScene ──► ha_scenes: SceneLink[]   (scene entity, LED switch, transition)
             ──► lamp_scene_ids ──► LampScene ──► levels per lamp
             ──► extra_actions: HAAction[]

DayPlan (per date) ──► template_id | chapters (own copy) | chapter_overrides
                   ──► decision: TemplateDecision (the rule that took the day)
                   ──► auto, occupied, notes, presence
```

Things worth knowing:

- **Chapter starts.** `clock` has a time. `sun` has an event (sunrise, sunset, dawn, dusk, or an elevation with a direction), an offset and a fallback time. `motion`, `asleep` and `sensor` wait for a condition between `earliest` and a hard start, `latest`; a `latest` at or before `earliest` means the next morning.
- **Variant conditions.** `sky` (a list of light level keys), `light` (`dark` is the first level, `light` is any other), `motion`, `asleep`, `occupied`. Every set field must match. An empty condition is the default look: the last resort, wherever it sits in the list.
- **`Chapter.reevaluate`** ("Change look while the chapter runs") decides whether a change of sky or motion swaps the look while the chapter runs. The music is not part of a look, so such a swap never touches it.
- **`ChapterMusic`** has two halves, and a validator puts each action in the half its kind belongs to (`PLAY_KINDS`): `plays` is what starts or stops something (`spotify_context`, `play_playlist`, `play`, `pause`, `stop`), `setup` is everything else (volumes, fades, mute, source, a custom service). A `MusicChoice` has the same two halves, a list of conditions that must all hold (the `RuleCondition` of template rules: calendar, weekday, date range, sensor, number) and two switches: `inherit_plays` (default off) and `inherit_setup` (default on) take that half from the chapter. `ChapterMusic.actions(choice)` returns what runs, set-up first, each with a `ref` such as `/setup#0` or `<choice id>/plays#0` that names its place.
- **`Chapter.pace`** (`ChapterPace`, or `None` for the building's) gives a chapter its own `stay_minutes` and `quiet_end_minutes` for following the sky (section 8.6). It changes how soon the chapter acts on a light level, never what a level is.
- **`Chapter.fade_minutes`** is the real length of the fade into the chapter, for Lutron scenes and lamps alike.
- **`DayPlan.extra_chapters`** is legacy. New edits detach the day instead. The code still honours it.
- **Views built for the API**, not stored: `ResolvedChapter` (a chapter with its times for one date), `DayView` (a date as the planner shows it), `EngineStatus` (the live status).

## 8. The engine

`engine/engine.py`, class `Engine`. It decides what the building should be in, applies it, and watches for people changing things.

### 8.1 The loop

The loop belongs to the site (`Site._run`). Each pass ticks every engine in turn, each under the one shared lock, then waits for `tick_seconds` (15 by default, never less than 5, taken from `main`'s settings) or until any engine calls `wake()`. They share one wake event. A failed tick is logged and the loop carries on with the next engine, so a storyline that fails does not stop another. The engines' own `Engine.run` is not started when a site runs them; with a lone `Engine` it works as before.

`wake()` is called when a watched entity changes (`_on_state`), when the connection to Home Assistant comes or goes, after a command, and after most saves. So a person walking into a dark building does not wait for the next 15-second tick.

`_on_state` is the single state-change listener. It decides whether the entity matters: a lamp in a group (a `light.` or a `switch.`), a mirrored lamp scene, a keypad LED, a presence or Away sensor, the lux, motion, asleep or auto entity, `sun.sun`, a sensor a rule or chapter reads.

`_on_connection` runs on every connect and disconnect. On connect it takes the building's time zone and position from Home Assistant, builds the `Sun`, lets the journal record and resumes a lamp fade. Only the primary engine rewrites the mirrored lamp scenes and writes the "Connected to" and "Lost connection to Home Assistant" lines (and the light sensor's offline and back lines). It saves the time zone and position in the runtime record (`place`) when they differ from what is saved, and `Engine.__init__` reads them back (`_restore_place`), so after a restart the clock and the sun are right from the first tick. Only on a first start, with nothing saved, is the engine's clock UTC until the first connect.

### 8.2 One tick

`Engine.tick`, in order:

1. Load settings. Take any template change waiting to be carried out (`_swap`).
2. Refresh the calendar cache from yesterday to the last of the coming days (`DAYS_AHEAD`, 28, after today), with one fetch for the lot when any day in it is stale (`_refresh_calendar`). The cache's 15-minute life is unchanged.
3. `_scan_rules`: if today is still open and a rule matches now, record that it takes the day.
4. `_away_step`: advance Away mode. It may ask for a move to another template, which the tick then treats as a template change.
5. `_resolve(day, live=True)`: the template the building runs right now, the day plan, and the chapters with their times.
6. Senses: the light level (`SkyTracker.update`), asleep, occupied.
7. `_arm_conditional`: start chapters whose condition has come true or whose hard start has passed.
8. Resolve yesterday too. `_apply_holds` works out chapter holds, yesterday's last chapter included.
9. The current chapter is the latest one started today, or yesterday's last chapter carried over if nothing has started yet. The next chapter is found too.
10. "Run only when occupied": find the day's settings and work out auto mode. Record chapter, template and auto changes in the journal. `_presence_step` advances empty / in use / fading off and may return a *pickup*: someone just walked in.
11. Build the context: `sky`, `light`, `motion`, `asleep`, `occupied`. Apply the sky's quiet rules (8.6). `choose_variant`.
12. In an empty building, or under a pending hands-on hold, note the chapter as current without sending anything (`_note_current`). A template change that waits for the sensors notes the new template's chapter afresh, whatever its id (8.10).
13. Settle a template change that cannot be applied now (auto off, disconnected, "from the next chapter").
14. Release a manual hold at a chapter boundary, or a timed one when its minutes are up; the latter asks step 15 for a fade back.
15. Apply, by the first case that fits: a template change into a day that runs only when occupied that must wait for the sensors (nothing is sent; the swap's outcome says why, 8.10); a template change; a pickup (at once, no fade); otherwise, if no hold is active and the building is in use: a fade back after a timed hold (8.9), or, when the look wanted is not the look applied, apply it when the chapter changed, or the chapter allows switching mid-chapter, or nothing has been applied yet. Then, after a start and until something sends the keypad LEDs, the look that is on is watched again (`_watch_the_look_on`, section 16).
16. Tell the lamp runner whether Cadence is running the look, and keep a lamp fade stepping.
17. Build the status, settle the journal, work out tomorrow and, when due, the coming days (`_days_step`, section 12), push the status to the web UI, publish the entities.

Nothing is sent unless `can_apply`: auto mode is on, there is a current chapter, and Home Assistant is connected.

### 8.3 Which template a day runs

`Engine._decide`, in this order:

1. The day's own chapters (a detached day).
2. A template chosen by hand for the date (`DayPlan.template_id`).
3. A rule that already took the day (`DayPlan.decision`).
4. For other dates, a prediction from the rules that can be judged ahead.
5. The default template, or nothing.

Rules are in `rules.py`. `match_rule` answers true, false or "cannot tell yet". Calendar, weekday and date-range conditions can be judged for any date. Sensor conditions (`entity`, `numeric`) can only be judged live, on the day.

**Today is provisional.** Until `Settings.rule_scan_until` (12:00 by default) `_scan_rules` checks the rules live every tick. The first to match takes the day: the decision is written onto the day plan with the rule's extras (occupied, auto mode, a note), and nothing changes it afterwards.

While the building is on away lights, the "live" template is the Away template on every day, and the day's own plan plays no part (`_away_look`, `_resolve(live=True)`).

### 8.4 From chapters to times

`schedule.py` is pure. `resolve_day` takes the template (or the day's own chapters), applies the day's overrides, and gives each chapter a `start` (a time, or none while it waits on a condition) and a `nominal` time to sort by.

The engine then adjusts the result:

- **Conditional starts** (`_arm_conditional`). From its `earliest` time a waiting chapter is armed. It starts when its condition comes true, or at `latest`. The start is remembered in `triggered`.
- **Chapter holds** (`_apply_holds`, `_hold_release`). When the next chapter comes due and the holding chapter's sensor is still in its state, later chapters wait. They start when the sensor clears or the hold's hard end passes. The release is remembered in `released`. Yesterday's last chapter can hold into this morning.
- **Carry-over.** Before today's first chapter starts, yesterday's last chapter is still the current one. A day that runs nothing carries nothing: Cadence leaves the building alone.

### 8.5 Auto mode

`Engine._auto_state` answers "is Cadence driving right now?", by the first that applies:

1. Today's override, set from the Now page or a command. It lasts the day.
2. The day plan's `auto`: on or off.
3. "Run only when occupied" or Away is running: on, all day.
4. `Settings.auto_source`: `always`; `schedule` (the weekly windows, or the day's own); `entity` (a switch in Home Assistant); `either`.

`_auto_state` does one write: an override left from an earlier day is cleared and saved. The deciding is in `_auto_decision`, which writes nothing, so it can be asked about a template the day is not running. `Engine.template_outlook(s, now)` does that for every template: `occupied_only` (the template has "run only when occupied" set up and able to run, by `_presence_check`, which writes nothing; `_presence_config`, the tick's, adds the once-only warning and its latch `_presence_warned`, so the outlook never logs), `auto_now` (`_auto_decision` with `presence` set to that and `away` to `_away_on`, whether an away period covers this moment, as the tick does) and `auto_at`. `auto_at` is the first start of today's windows after now, as `HH:MM`, and only when auto is off, no override is set for today, the day's mode is `windows` (`auto_windows_for`) and `auto_source` is `schedule` or `either`; otherwise `None`. Only the starts of today's own windows are looked at, never tomorrow's. The outlook feeds the `templates` entries on the status entity (section 12), `GET /api/template-outlook` (section 13) and the auto-off answer of `swap_template` (8.12).

### 8.6 Senses

**The sky** (`engine/sky.py`, `SkyTracker`). Once a tick the engine gives it the lux reading, the reading's age, the sun's elevation and whether the sun is rising. It gives back the light level.

- The sun sets a mode: night (below `dark_elevation`), dawn or dusk (up to `window_elevation`), day.
- The reading is smoothed: the median over `smooth_minutes`.
- Each level but the first has a band. Going up, a level is taken above the top of its band; going down, it is left below the bottom. Between the two nothing moves.
- At dawn the level only goes up, and at dusk only down. A band marked `slide` is crossed at its middle then (the geometric mean of its two ends). Such bands are *armed* when a morning begins and stay crossed at the middle later that day.
- In the day a level is kept at least `min_stay_minutes`. A chapter with a pace of its own (`Chapter.pace.stay_minutes`) replaces that number while it runs: the engine passes it to `SkyTracker.update(min_stay=…)`. The tracker runs before the tick knows the current chapter, so the engine remembers the running chapter's stay at the end of each tick (`_chapter_stay`, in memory only) and a new chapter's stay counts from the tick after it came on.
- A sensor that drops out is waited for (`smooth_minutes`); after that the sun leads, never past `no_sensor_level`. Once the sun leads it leads until the sensor is live again.
- While Home Assistant is not answering, `held()` keeps the level and nothing is read.
- The level and the armed bands are held by key, so editing the level list never points them at another level.

**Two quiet rules** (`Engine._sky_quiet`). A new level does not move the lights during a fade Cadence started on purpose, or when the next chapter can start within `quiet_end_minutes` (the chapter's own `pace.quiet_end_minutes` if it has a pace, else the building's; or within the chapter's own fade, if longer). The tick does this by putting the level from the `applied` record back into the context, so the same variant is chosen. Only the sky is held; motion, asleep and occupied still act at once. A look that is not on yet is never held.

**Motion** (`_motion`). The chapter's own motion entity, else the global one. It stays true for the chapter's `motion_hold_minutes` after the sensor clears. With "run only when occupied" running, motion means "the building is in use"; in an away period it means "someone is visiting".

**Asleep.** `Settings.asleep_entity`, if set.

**Occupied** (`_occupancy`). Forced in the planner, or set by the rule that took the day; otherwise a day is occupied whenever something runs on it.

### 8.7 Choosing the look

`Engine.choose_variant`: a variant forced for the day wins. Otherwise the first variant with a condition that matches the context, top to bottom. Otherwise the default: the last variant with an empty condition. Otherwise the first variant. The chapter editor draws the same order (`ordered()` in `ChapterEditor.tsx`): looks with conditions as "If" lines, the default last.

### 8.8 Applying a look

`Engine.apply`:

1. Log it ("Entering", "Variant change", "Manual apply", or a prefix such as "Template change").
2. Work out the fade: the chapter's `fade_minutes`, but none for a look applied by hand or a pickup, and none when `Settings.lutron_fade` is off. A template change can give its own.
3. Stop any Lutron fade still running.
4. Send the lamps their targets (`LampRunner.apply`); it returns at once.
5. For each Cadence Scene, `Executor.apply_scene`: the Home Assistant scenes (through Lutron Scene Fade when the fade is a minute or more), the extra service calls.
6. Note which keypad LEDs should now light and which should go dark (`_expect_leds`), with a grace time as long as the fade plus a margin.
7. Set `transition` if a slow fade really started.
8. Start the chapter's music if it is due (`_start_music`, section 11).
9. Write the `applied` record, with the music that is on.

A Cadence Scene id that no longer exists is skipped without an error.

### 8.9 Hands-on changes and the manual hold

Scenarios that went wrong here, and the rules that now stop them, are in `EDGE_CASES.md` ("Holds", "Telling who changed a light" and "Put them back"); read them before changing anything below.

Cadence learns that a look has landed, and that someone has pressed a keypad, from the keypad LED switches.

- `expected_leds` holds the LEDs waiting to change, each with a grace time. `active_leds` holds the LEDs of the look that is on.
- **After a start** both are empty. On the first tick connected to Home Assistant from its beginning on which the look's LEDs all have a known state, `_watch_the_look_on` takes the lit LEDs of the look in `applied` into `active_leds`, as if they had just landed, and asks for the look's lights: only when `applied` is a look really sent that is the look on now (on a chapter that does not change look while it runs, the recorded look, whatever its conditions pick now), and only until something sends the LEDs (`_expect_leds` ends it: a look, a restore, a fade-off). Section 16 has the rules. So the look's own LED going off just after a restart or an update is judged like any other change, and only where it could be after an apply: everything below that stops a judging still does. An LED that is off then is not taken: a change made while Cadence was stopped is not judged.
- `_check_led` runs on every LED change. A change that matches what was expected means the look landed. A change inside the grace time is ignored. Nothing is judged while auto mode is off, in an empty or emptying building, or on the way back to the away look. Any other change (the active look's LED going off, or another scene's LED coming on) is someone's doing, and goes to `_hand_changed`.
- Those conditions (a look is on, auto mode is on, the building is in use, not on the way back to the away look) are `_running_the_look()`; a restore asks the same (below).
- **Decided at once.** `_hand_changed` runs in the WebSocket reader and never waits. It calls `_by_hand` (8.10), then reads the chapter's choice, `hand_mode(_hold_chapter)` (section 7). On `"hold"` or `"hold_for"` (`HOLDING_MODES`) `_begin_hold(reason, said=False)` starts the manual hold in that same call, as before 0.21: music volume fades, Lutron fades and lamp sends stop, and Cadence sends nothing until the hold ends. The reason it begins with names the look: "The lights of Evening — Dark were changed by hand" (the names of the applied look's Cadence Scenes; "The lights were changed by hand" with none). `said=False` leaves the Activity line to the judging; the day journal's `hold` event is written now, as before. A hold already in force stays as it is and the change is not judged. A change while a judging waits begins a hold too when none is in force and the chapter holds (the first change's hold ended in the two seconds, by Resume, a chapter change or a look applied by hand, or the first change was carried on and the chapter now holds); the judging then speaks for that hold.
- **Judged two seconds later.** `_hand_changed` spawns `_judge_hand_change`, one at a time per engine (`_hand_task`); a second LED change while it waits (one press lights one LED and puts out another) adds to what it waits with (`_hand_pending`), so one press is one Activity line. After `hands.SETTLE_S` it asks `HandWatch.judge` (below) with the look's lights (`_look_lights`) and the scene `pressed`, if an LED came on (the Home Assistant scene of that LED's link, named by its Cadence Scene). `HandChange.words` gives the text; when it names nothing, the look's words above. If the judging fails, the failure is logged and the change counts as made through Home Assistant and not known.
- **The outcomes.** Hold (`"hold"`, `"hold_for"`): `_set_hold_reason(text)` gives the hold, and its journal event, the judged reason, and Activity says "`<text>`: holding until HH:MM" (or "…the next chapter"), a warning of kind `override` with every light in the detail. When the hold the change began has already ended, Activity says "`<text>`: the hold had already ended" and `hand_change` is left as it was. A hold begun with `said=False` always gets its line: when the judging is cancelled (the engine stopping, `Engine.stop`) or fails before it writes one, `_say_unsaid_hold` writes "`<reason>`: holding until HH:MM" with the reason the hold has. Carry on (`"carry_on"`): no hold is begun and nothing is sent; Activity says "`<text>`: carrying on". Whatever Cadence sends next replaces the change: a change of look on a chapter that changes look while it runs (`reevaluate`), the next chapter, a fade-off. Put back (`"put_back"`): below. In every case `hand_change` (`{at, text, outcome}`, outcome `hold`, `carry_on`, `put_back` or `gave_up`) is kept in the runtime record under `hand` and shown on the status; a change that ends with nothing done leaves it as it was. The hold's `reason` never says how long it lasts: the pages add the end. A restart inside the two seconds leaves the hold with the look's words.
- **Put them back** (`"put_back"`). No hold begins in `_hand_changed`; the judging decides, in `_act_put_back`:
  - Through Home Assistant, or not known (`HandChange.through_ha`): a hold begins then (`_begin_hold(text, said=False)`, until the next chapter, never timed), two seconds later than on a chapter that holds, and Activity says "`<text>`: left as set, holding until HH:MM". The template's own off scene pressed at a wall keypad on a day that runs only when occupied (its LED among those that came on; the tick keeps the off scene in `_presence_off` while presence runs): a hold too, said "`<text>`: holding until HH:MM", as on a chapter that holds, and the presence logic does what it does today (8.10: with nobody on the sensors, "Everything was switched off by hand" empties the building). Either hold begins only while `_running_the_look()` and the look the change was made to is still on (`_look_key`); otherwise Activity says "`<text>`: left as set" and nothing begins. Since the off scene's LED also lights when every light it covers is switched off one by one, that too stands.
  - A wall control, including any other off button and lights switched off one by one: `_wall_change`. A wait under way for the same look (`_look_key`) takes it in (`_folded`: one wait, one message, its lights those changed since the first); a wait for another look ends ("`<text>`: not put back, the look changed") and the change is a fresh one. Cadence stops putting the lights back when `RESTORES` (3) restores were sent in the last `RESTORES_WITHIN_S` (600) seconds, or `RESTORES_PER_CHAPTER` (10) since the chapter began (`_chapter_restores`: the tick starts it again at 0 whenever the chapter it finds running differs from the one it found last (`_chapter_on`), so leaving a chapter and coming back to it the same day starts it again too; it is not saved), so that something changed only every few minutes, by a person or by a machine on the Lutron side, is not fought all chapter: `_begin_hold("<text>: keeps being changed, so Cadence has stopped putting it back")`, Activity the same with ": holding until HH:MM", outcome `gave_up`. Otherwise a new wait, `_put_back_when_still`, a spawned task (`_put_back_task`, one per engine; `_put_back` is what it waits with).
  - **The wait** lasts until `HandWatch.last_change(_look_lights)` and the latest change taken in are `STILL_S` (10) seconds old, and no longer than `STILL_MAX_S` (60) from the first change (`_still_for`), and, past that, while a newer change is still being judged (`_judging_now`: its outcome, a fold or a hold, counts first). Before each sleep and when it ends, `_wait_ends` asks `_put_back_stops` why no restore may be sent: a hold has begun since the change (`_holds_begun` counts every hold, so one begun and ended meanwhile counts), Home Assistant is not connected or has reconnected since the first change (`HandWatch.blind_since`: what it did meanwhile is not known), auto mode is off, the building is empty or fading off, the away lights are coming back, the chapter or the look (`_look_key`: day, chapter, variant, Cadence Scenes) is not the one the change was made to. Then Activity says "`<text>`: not put back, `<why>`" and nothing is sent.
  - **A change through Home Assistant during the wait.** The look's LED is already off, so a dashboard, a tablet or an automation changing a look light makes no LED change and is never judged; only the owner's rule, that Cadence fights back against the physical light only, says what to do with it. `_wait_ends` asks `HandWatch.through_ha_since(_look_lights, first)`: a change kept of any look light after the wait's first change whose cause, by `judge`'s own rules (`_cause`: a call in the `BEFORE_S` before it, not Cadence's own and not deliberate, a look applied or a fade's step, that reached it by `_reaches`), is a call through Home Assistant. The changes a Cadence fade's steps make are not looked at: during a slow fade the look's lights change every few seconds, and a call to anything of the Lutron system nearby, other than a `light` call (a scene, switch, button or `homeassistant` call, or one to the fade integration), would reach such a change. When there is one, nothing is restored and, under the lock (below) with every check made again, a hold begins with that change's words (`_begin_hold(text, said=False)`), Activity says "`<text>`: left as set, holding until HH:MM", outcome `hold`, and the wait then ends "…: not put back, a hold began".
  - **The lock.** The last checks, the hold for a change through Home Assistant meanwhile, and the restore run under `_lock`, the lock the tick holds (and the template swap, the away command, a look applied by hand): a restore cannot interleave with a look being applied or a fade-off starting. Every check is made again once the lock is held, and the wait goes on if the lights moved or another change came meanwhile. Nothing that holds the lock waits for the put-back task, so this cannot deadlock. Last, before anything is sent, `_name_the_rest` adds to the wait's change the look's lights `HandWatch.at_wall_since` finds changed since the first change with no call through Home Assistant behind them, and that it does not name yet (a second look light switched at the wall during the wait makes no keypad change, since the look's LED is already off, so nothing judged it): the line names what the restore puts back. Only for a wait with a keypad change whose change names lights; it changes the words, not what is restored.
  - **The restore**, `_restore_look`, is its own entry point, never `apply`: it puts back the keypad scenes of the look that is on (the Cadence Scenes in `applied`). While the look's own slow fade is under way (`transition`, with `MIN_LUTRON_FADE_S` or more left, `_fade_left`), the fades still running are stopped and each link that had a Lutron fade job running for it when the restore began is faded again from where the lights are now over the time the fade has left (`Executor.fade_lutron_scene`, the path `apply` uses, which presses the scene when the fade ends), so the chapter still arrives when it would have; `transition` is kept as it was, and the page still shows the fade. Otherwise (a look whose `transition` is only the lamps' fade, say), or for a link the Lutron Scene Fade integration will not fade, the link is pressed (`scene.turn_on` with the link's own `transition`) after a fade still running is stopped; with no fade restarted `transition` ends, unless a lamp fade runs. `_expect_leds` expects the LEDs as `apply` does: by the fade's end plus a minute when a fade was restarted, never sooner than the usual grace (`override_grace_seconds`), so the restore's own LED changes are never judged. Nothing else: no extra actions, no music, no day journal entry, no lamp touched and no lamp's "by hand" mark cleared. The lamps changed at their own switch that the wait holds are put back beside it, just before, by `LampRunner.put_back`, and the scenes are pressed only when a keypad change is part of the wait (section 10). Dry run is honoured by the executor (the would-be calls are logged). Activity says "`<text>`: put back", outcome `put_back`. In a dry run nothing was sent: Activity says "`<text>`: would be put back (dry run)" (detail outcome none), nothing is counted toward either limit, `hand_change` is left as it was, and `LampRunner.put_back` changes no lamp's mark and no fade's dropped lamps; it only says what it would send. A restore in which Home Assistant refused every call is neither said as put back nor counted: Activity says "`<text>`: could not be put back" (a warning) and the wait ends; the next change is judged as usual. With lamps in the wait, `_said_put_back` says what was put back and what was not: "`<lamps>`: put back; `<keypad lights>`: could not be put back" (counted once).
  - **A restore that does not land.** A restore that restarted a fade is not checked: its LED lights only when the fade ends, and a light someone changes during the fade makes no keypad change and is let go of by the integration, so the fade ends without its press; taking that for a restore that did not land would undo a change minutes after it was made. During a fade the change is the integration's override (next). For a restore that pressed its scenes, whether it landed is checked by a task of its own (`_check_landing`, `_landing_check`, kept in `_landing`, one at a time: a newer restore's check replaces it), apart from any wait: when its grace time ends, a restored LED still expected on and not lit means the restore was undone or did not land: it is one more wall change with the same words (the keypad lights' only, when lamps were put back with them), through the limits and a new wait. Only these end the check: its own result; a keypad change by hand (`_drop_landing`, in `_wall_change`: the change's own wait presses the scenes again, and its restore's check replaces any check a restore still being sent then starts); what stops any restore (`_put_back_stops`, asked when the grace ends: a hold began, the look or chapter changed, auto mode off, the building emptying, Home Assistant away or reconnected), which ends it saying nothing more; and the engine stopping. A change of lamps alone never ends it, whatever the wait is doing or if the limits are reached: the lamp paths do not touch it. Three that do not land end in the same hold. In a dry run nothing is checked: it cannot light an LED. One that landed and is changed later is an ordinary change, judged as any other.
  - **A light let go of during the look's slow fade.** While a fade runs, the look's LED is not lit yet, so a change to a look light makes no keypad change. The integration says so: `lutron_scene_fade_released` with reason `override` for the light. `_on_lutron_released`, on a chapter that puts its lights back, while `_running_the_look()` and no hold is in force, for a light of the look (`_look_lights`, or the job's lights), takes it as a change by hand of that light (`_hand_changed`, with no scene pressed): judged for its source as any other (a wall control: the wait and a restore that restarts the fade; through Home Assistant or not known: a hold, "`<text>`: left as set, holding until HH:MM"), and counted in the limits. The fade-off of an emptying building keeps what it does (8.10). On a chapter that holds, holds for a while or carries on, an override does what it did before: the integration leaves the light alone and the fade's end does not press the scene.
  - **While it is judged** (`_hand_pending` with mode `put_back`), the tick sends no new look of the chapter and `lamps.running` is false, as under the hold a chapter that holds would have begun; a new chapter, a template change or a pickup still apply, as they would end that hold. Steps of a fade already under way (a Lutron Scene Fade job, a lamp fade, a music volume fade) carry on for those two seconds; a hold that begins after them stops them.
  - Nothing about a wait is saved, nor the restore counts. `Engine.stop` cancels it and says "`<text>`: not put back, Cadence stopped"; after a restart nothing is sent for it.
- **The look's lights.** `apply` asks, in a spawned task, for the lights and switched loads of the look's keypad scenes (`Executor.lutron_scene_lights`, Lutron Scene Fade's `get_scene`) and keeps them in `_look_lights`, and the switches among them in `HandWatch.watch`. They are `None` until the answer comes, when the scenes are not Lutron keypad scenes or the integration is missing, and after a restart until the look is watched again (`_watch_the_look_on`, section 16, asks as an apply does); while they are `None` the judging asks for them itself, from the `applied` record's scenes, before it judges. An answer for a look no longer on is dropped (`_look_asked`).
- Other holds (the pending presence holds of 8.10) begin with `said` left true: Activity says "`<reason>`: holding until HH:MM".
- How long it lasts is the chapter's choice, the chapter being the one the tick last found running (`_hold_chapter`). On a chapter whose `on_hand_change` is `"hold_for"`, a hold begun by a change by hand ends after the chapter's `hold_minutes` (`until`, `timed`), or at the next chapter if that comes first. Its `until` is always the minutes' end, even when the next chapter comes sooner: the next chapter's start is not always known (one that starts on a condition), and a hold must not outlast its minutes. Any other hold ends at the next chapter (`until` is its start; `timed` false). `_begin_hold(reason, by_hand=…)`: `_check_led` and the tick's pending presence holds for a light switched on in the empty building or changed during a fade-off are by hand; the hold begun when "run only when occupied" starts on lights that are on (`LIGHTS_FOUND_ON`) is not, and is never timed, so it cannot run out and send a look into a building nobody was seen in. A hold's length and kind are fixed when it begins: editing the chapter during a hold changes the next one, not this one. A hold record from before the move has no `timed` and ends at the next chapter. `Settings.hold_mode` and `hold_timeout_minutes` are no longer read (section 6).
- **The fade back.** When a timed hold's minutes are up and Home Assistant is connected, step 14 of the tick releases it ("Manual hold timeout elapsed", journal `hold_released` with `why: "timeout"`) and step 15's last branch applies the current chapter's current look again, even though it is the look applied: the chapter's own fade, `music="keep"` (nothing of the chapter's music starts again), the prefix "Hold over after N minutes: fading back to " on the look's Activity line, and `entering_chapter=True`, so the journal writes no look change and a slow fade shows as the chapter's. A chapter that does not change look while it runs goes back to the look it had. There is no fade back when the `applied` record is `noted`: that look was never on (an empty building where a light was switched on by hand, a template change that waited for the sensors), so there is nothing to go back to; the hold ends and nothing is sent. While Home Assistant is not connected, a timed hold whose time has passed stays as it is, and is released and fades back on the first tick where it is connected; the first tick after a start runs before it is, so a restart or a dropped connection across the hold's end does not lose the fade back (a chapter change still ends it as always). It goes only through that branch, so whatever stops a look stops it: auto mode off, Home Assistant not connected, an empty or emptying building, a template change waiting for the next chapter. A swap or a pickup on the same tick applies its own look instead. When auto mode is off at the hold's end, the hold ends and nothing is sent or tried again later.
- A hold also ends on a resume command, a look applied by hand, a template change (not one into a day that runs only when occupied that waits for the sensors, 8.10), an away period, the building going empty, or, for the hold a waiting template change began on lights found on, the first person the sensor sees (8.10).

Lamps have their own version of this: a lamp whose state stops matching what Cadence sent is marked *by hand* and left alone until the next look (until the night ends, for a lamp of a `leave_alone` group: section 10); on a chapter that puts its lights back, one changed at its own switch is put back in the same wait (section 10).

**Where a change came from** (`engine/hands.py`; `_judge_hand_change` above is what asks). `Engine.hands` is a `HandWatch`: it keeps the last `KEEP_S` (90) seconds of what Home Assistant did (longer than the longest wait to put the lights back, `STILL_MAX_S` plus `SETTLE_S` and `BEFORE_S`, so a change made at a wait's start is still known when it ends; a test holds it to that), and judges a change. It is pure: no Home Assistant, store or engine, and its time is the clock it is given. The engine feeds it:

- `note_call`: every `call_service` event on the bus (domain, service, the target keys the call named, its context).
- `note_started`: `automation_triggered` and `script_started` (the name, the context id).
- `note_state`: every `light.*` change (on, off, or the level while on; not to or from unreachable), with the context on the new state, and the same of a `switch.*` that `watch` was given (the switched loads of the look that is on).
- `note_own`: every call the executor makes that Home Assistant took, with the context id it answered and whether it was *deliberate* (section 9).
- `fading`: the lights of the Lutron Scene Fade jobs Cadence tracks, each time they change (`Executor.on_fades`, `Engine._fades_changed`, section 9); `let_go`: a light such a job let go of (`Engine._on_lutron_released`).
- `connected`: every connect.

**Cadence's own calls are shared.** The context ids noted as Cadence's own live in one registry for the whole process (`hands._OWN`, cut to `KEEP_S` and `MAX_KEPT` like the rest; `hands.forget_own` empties it, and the tests do before each test), not in each watch: every storyline's engine has its own watch, and one storyline's sends are not "someone else" to another. A call is Cadence's own when its context id is in it, or its parent id is (a call made in answer to one of Cadence's own).

**A Lutron fade's steps are Cadence's own.** The integration steps each light of a fade with `light.turn_on` or `light.turn_off` in a context of the job's own (one for the whole job, with no user and no parent). So while a job Cadence started runs, and for `FADE_AFTER_S` (5) seconds after it is stopped or lands, a `light.turn_on` or `turn_off` call (`switch.turn_on` or `turn_off` for a switched load) whose context has no user and no parent, that no automation or script started with, and whose target is only `entity_id` naming only lights of such a job, is noted as Cadence's own and not deliberate, with a mark that it is a fade's step (`_fade_step`); its context covers the rest of the job's steps. `fading` also looks back `BEFORE_S` for a step heard before Cadence knew of the job (the integration may step before it answers). The changes a fade's steps make are left out of rule 2's lights, of `last_change` and of `through_ha_since`. A light the integration lets go of while the job runs (`lutron_scene_fade_released`, any reason) is out of the fade at once, with none of the `FADE_AFTER_S` a job's end leaves: `Engine._on_lutron_released` tells the watch (`HandWatch.let_go`), keeps the light in `_let_go` and leaves it out of what `fading` is told, so a job whose lights were all taken over does not leave them marked while it runs. A step of that job already on its way to the light is still the fade's: it carries the job's context, noted from the earlier steps. A light another job still steps stays under that one.

Each list is cut to `KEEP_S` whenever something is noted, and to `MAX_KEPT` entries however busy Home Assistant is. All of it runs inside the WebSocket reader, so none of it waits.

`judge(lights, at, pressed=…, lutron=…, expand=…, user_name=…)` answers a `HandChange`: the lights that changed (`"off"`, `"on"` or `"changed"`, in order), the scene `pressed`, the `source` (`wall`, `user`, `automation`, `script`, `home_assistant`), `by` (a name) and `known`. The engine hands it three lookups: `_lutron` (the entity's integration has "lutron" in its name), `_expand_target` (the entities a target names, and those of the areas, devices and labels it names) and `_user_name` (the `person.*` whose `user_id` it is). The first two read the entity and device registries, read in a spawned task at each connection; an answer that is not a list counts as a read that failed. `_expand_target` passes over a value it cannot read (a number, a nested list) and never raises. Until they are read (after each connection, and when they cannot be read) `_lutron` counts every `scene.`, `switch.` and `button.` entity as the Lutron system's, so a scene pressed through Home Assistant is never taken for a wall control: when unsure, a change leans towards "through Home Assistant". `_expand_target` then gives the named entities only. A read that fails is said once in Activity.

| Rule | |
|---|---|
| 1 | Less than `BLIND_S` (10 s) after a connect, or the look's lights not known and nothing pressed: not known, `home_assistant`, no lights. |
| 2 | The lights of the change: those of `lights` that changed between `at - AROUND_S` (3 s) and `at + SETTLE_S` (2 s), from where each was before its first change to where it is after its last; not the changes made by a Cadence fade's steps. |
| 3 | A call is a candidate (`_cause`) if it was heard in the `BEFORE_S` (5 s) up to `at`, it is not Cadence's own and not deliberate (a look applied, a fade's step), and it reaches the change: a `light`, `scene`, `switch`, `button` or `homeassistant` call whose target reaches a changed light, a `scene`, `switch`, `button` or `homeassistant` call whose target reaches anything of the Lutron system (a keypad scene, button or LED changes lights on the Lutron side without leaving its context on them), or any call whose context a changed light carries. A `light` call does not reach a change through another Lutron light it names: it names the lights it changes, and they carry its context. A target of `entity_id: all`, and a `light` call or a `homeassistant` `turn_on`, `turn_off` or `toggle` with no target at all, reach every light. Any `lutron_scene_fade` call reaches the change (it names its scene in its data, not as a target), except `get_scene`, which only asks (`READ_ONLY`; every engine asks it on every apply). Another call with no target reaches nothing that way. |
| 4 | With candidates, the latest says who: a deliberate Cadence call is `home_assistant` by "Cadence"; a call with a user Home Assistant names is `user`; one whose context id or parent id an automation or script started with is `automation` or `script`, with its name; anything else is `home_assistant`. |
| 5 | No candidate, but a light changed or a scene was pressed: `wall`. |
| 6 | No candidate and nothing seen: as rule 1. |

A Lutron light switched at a wall control changes with a context no call made. A light switched from a dashboard carries the context of that `light` call. A tablet card that presses a Lutron keypad scene through Home Assistant makes the lights change on the Lutron side, with no call's context on them: the scene call a moment before is the only sign, which is why a call to anything of the Lutron system counts. "A wall control" also covers anything else that talks to the Lutron system directly (the Lutron app, the repeater's own timeclock).

Cadence's own calls are known by the context id Home Assistant answers for each (`ha.client.context_id`), not by user: Cadence talks to Home Assistant with the Supervisor's token, as every add-on does, so the user would be shared with every other add-on. The lamp runner calls Home Assistant itself, not through the executor, and reports each call it took in the same way (`LampRunner.on_call`, section 10).

`HandChange.words(name_of, lamps)` says it plainly: "Hall Pots and Porch Pendant switched off at a wall control" (lamps, which have a switch, remote or app of their own, read "by hand" there: "Desk Lamp switched off by hand"; the engine passes the lamps of its lamp groups), "Hall Pots changed by Sam from Home Assistant", "… by the automation Evening Routine", "… by the script Kiosk", "… from Home Assistant", "… from the Cadence app"; "The scene All Off was pressed at a wall keypad" (or with the same endings); "The lights were changed by hand" when nothing is known. More than three lights read "A, B and 4 more".

### 8.10 Run only when occupied

Set per template (`Template.presence`) or per detached day. `PresenceConfig` has a sensor, quiet-time bands by time of day, an off scene, a fade-off time and an optional keep-awake sensor. The state is `Engine.presence` (`PresenceRuntime`), advanced by `_presence_step`.

```
            sensor on, or a light switched on by hand
   empty ───────────────────────────────────────────► in use
     ▲                                                   │ quiet for the
     │ fade ends,                                        │ timeout
     │ or everything was                                 ▼
     └──── switched off by hand ◄──────────────────── fading off
                                    sensor on, or a light touched:
                                    back to in use
```

- **Dark** means the off scene's LED is lit and none of the lamps the off scene turns off is on. A lamp in `lamps.left` is not counted (`_is_dark`): nobody asked Cadence to turn it off. `_off_lamps` itself still holds it, so its on/off still wakes the tick and the unreachable check still reads it.
- **Empty.** Nothing is sent. The current chapter is noted, not applied. When the sensor comes on, the tick applies the current look at once with no fade (a pickup). A light switched on by hand also brings the building into use, under a manual hold.
- **In use.** The sensor or the keep-awake sensor refreshes `last_activity`. After the quiet time for this hour (`presence.timeout_minutes`) the fade-off starts. A sensor that is unavailable never starts it.
- **Fading off.** The current levels are snapshotted, then the off scene is faded (Lutron Scene Fade and the lamp runner). If someone turns up, the fade stops: the look comes back, or the snapshot is restored when the lights had been set by hand. If someone touches a light during the fade, their lights stay and the rest go back. At the end the off scene is pressed as a backstop.
- The keep-awake sensor keeps a building that is in use from fading off and brings the light back during a fade-off. It never lights an empty building.

**A template change into such a day lets the sensors decide** (since 0.19.0; before, the tick called `_presence_in_use(now, "the template was changed")`, so a switch lit an empty building). The switch does not touch `self.presence`, `_presence_hold_pending` or the pickup. Just before `_note_current`, the tick works out `swap_waits` for a swap that would apply (`swap_applies`) while presence is running:

| Presence after `_presence_step` on this tick | `swap_waits` | The tick |
|---|---|---|
| `empty` | `"empty"` | Sends nothing; the new template's chapter is noted. A walk-in later is an ordinary pickup, which applies the current chapter of the template the day now runs, and its music. |
| `fading_off` | `"fading_off"` | Sends nothing. The fade-off carries on. |
| `in_use` with a hold pending this tick (`_presence_hold_pending`: lights found on when presence started, a light switched on in the empty building, a light touched during a fade-off) | `"quiet"` | Sends nothing. The pending hold begins as it would without the switch, so the lights stay as they are and get the usual quiet time. When the lights were found on as presence started on this tick (`started`: `self.presence` was `None` before `_presence_step`) and the template changed, `PresenceRuntime.awaits_arrival` is set (below). |
| `in_use`, no hold pending | `None` | Applies the swap as on any day, with the fade asked for, and releases a manual hold. A walk-in on the same tick lands here, because a pickup leaves the state `in_use` with nothing pending. |

When `swap_waits` is set, the first branch of the apply chain (step 15 of 8.2) puts it in `swap["outcome"]` and does nothing else, so a manual hold is not released. `swap_template` words the answer from it (8.12). Away's moves never meet this: presence is set aside during an away period (`pcfg` is `None`).

**The new template's chapter is noted afresh.** `_note_current` leaves a record for the same date and chapter id alone, and a template made with **Duplicate** keeps its chapter ids. So when `swap_waits` is set and the template changed, the tick passes `music` to `_note_current`, which then writes the record whatever was there: the new template's look (its `variant_key`), `noted`, and the music that is on with its `key` set to `None` (unsettled), or to the new chapter when the switch asked for `music: keep`. Without this the old template's record stood: a hold that timed out before the quiet time saw another look wanted and sent it to a building nobody was seen in, and the first person in found the chapter's music already settled.

**Someone seen after a `quiet` switch is an arrival** (the owner's ruling: "if the sensors see someone, the look comes up at once"). `PresenceRuntime.awaits_arrival` (saved with the rest of the record, `False` by default so older records load) says that the hold in force is the one a switch began on lights found on. In `_presence_step`, the first time the in-use sensor (not the keep-awake one) is on while it is set, the building is put in use afresh (`_presence_in_use`) and the cause is returned as a pickup, so the tick releases the hold and applies the new template's current look at once, with no fade, and its music. It is cleared by `_presence_in_use` (any arrival, a look applied by hand), `_start_fade_off` and `_presence_empty`, `apply` (any look that comes up, a chapter boundary's included), any later template change on the tick that takes it (set again only if that one also waits this way), the end of presence (`_presence_end` drops the record), and `_by_hand`, called by `_check_led` (through `_hand_changed`) whenever it reads a keypad change as someone's doing: a hold that a person began, or took over by pressing a keypad, is theirs. A hold pending because someone switched a light on in the empty building, or touched one during a fade-off, on the switch's own tick, never sets it; the answer then says the lights were set by hand. A resume leaves it set: nothing is sent then, and the next person seen still gets the look.

A building already `in_use` under a hold begun on an earlier tick, with nobody on the sensors right now, still takes a `when: now` switch (hold released, look sent): its lights are on already, so no dark building is lit. A switch no longer restarts the quiet time (`last_activity`), so a building in use with nobody seen for a while can fade off sooner after a switch than it did before 0.19.0.

Presence is set aside during an away period.

### 8.11 Away mode

`Settings.away` (`AwayConfig`: a template, a sensor, quiet-time bands, a fade-back time) and the away periods (whole days, store kind `away`). The state is `Engine.away` (`AwayRuntime`), advanced by `_away_step`.

| State | The building runs | Leaves when |
|---|---|---|
| `away` | The Away template. | The sensor comes on: `visit`, at once. |
| `visit` | The day's own template. | Quiet for the timeout, or "go to away lights now": `returning`. |
| `returning` | The Away template, fading in. | The fade ends: `away`. The sensor comes on: `visit`. |

"Go to away lights now" ignores the sensors for at least five minutes while people walk out. When the period ends, the building is handed back to the day's own template.

Every move is carried out by the tick as a template change, so it goes through the same code as any other.

### 8.12 Changing today's template

`Engine.swap_template(data, who=None, source="Home Assistant")` is the `template` command, and since 0.19.0 also the Planner's: `POST /api/plans/{day}/template` (section 13) calls it with `source="the app"`, so the phone and the Planner change a day by the same code. `source` only names where the change came from in the activity log lines ("… set to … from the app"). The route calls it directly, not through `handle_command`, so a change from the Planner does not overwrite the cards' `last_command`.

It writes the choice onto the day plan (`_save_plan`, which also marks the coming days stale, section 12), then, for today, runs a tick with `_swap` set. The tick does the applying, because only the tick knows which chapter is current. Options: `when` (`now` or `next_chapter`), `music` (`auto`, `keep`, `restart`; `auto` starts the new chapter's music only when its signature differs from the one in `applied.music`, section 11), `fade_minutes`, `replace_own`, `date`. For another date it only saves and answers "`<date>` set to `<name>`". A refusal (an unknown template, a bad value, a day with its own chapters without `replace_own`) answers `(False, message)` and changes nothing.

**The answer says what the switch did**, because the card and the Planner cannot work it out. The tick leaves `swap["outcome"]`, and `swap_template` adds a tail to "Today switched to `<name>`" (or "Today already runs `<name>`"):

| `outcome` | Set by the tick when | Tail |
|---|---|---|
| `applied` | The look was sent. | none |
| `next_chapter` | `when: next_chapter`. The tick also puts the new template's own next chapter today in `swap["next"]` (`next_after` over the new template's chapters, not the tick's `nxt`, which can fall back to tomorrow's template). | "; it takes over at its next chapter, `<name>`, at `<HH:MM>`" (no time for a chapter waiting on a condition), or " from the next chapter" when none is left today. |
| `auto_off` | Auto mode is off. | " (saved, auto mode is off until `<HH:MM>`)" with `auto_at` from `template_outlook` (8.5), or without "until" when it has none. |
| `empty`, `quiet`, `fading_off` | A switch into a day that runs only when occupied waited for the sensors (8.10). | Why the lights stayed as they were: they stay off until someone comes in; they fade off after the quiet time, and whoever comes in first gets the new look (`swap["arrival"]`, when `awaits_arrival` was set), or, when lights had just been set by hand (`swap["by_hand"]`), they stay as they are until the quiet time runs out; they carry on fading off. |
| `disconnected`, `not_started`, `nothing`, `away` | As before 0.19.0. | Unchanged. |

`request["next"]` stays inside the swap; it is not added to the log line's detail.

### 8.13 The activity log and the day journal

Two different records.

- **The activity log** (`Engine._log`, `Store.log`) is a line of text with a level, a kind and optional detail. It is stored in the `log` table and pushed to the web UI. It is what the Activity page shows.
- **The day journal** (`journal.py`, `Engine._event`) is today's list of typed events for the dashboard cards' timeline: `chapter`, `variant`, `template`, `auto`, `hold`, `hold_released`, `lights_on`, `fading_off`, `empty`, `away`, `sensor`, `music_failed`, `applied`, `chapter_hold_released`, `state`. Each is stamped with the *band* the building is in from then on (`lit`, `hold`, `off`, `empty`, `fading`, `away`). It keeps at most 60 events and counts the rest as dropped. `marks` holds what the journal last saw, so a restart compares with it.

The journal records nothing until Home Assistant has connected (`_journal_live`). On a first start the clock is UTC until then; after a restart it is the building's from the saved `place`, and the journal still waits for the connection.

### 8.14 Template runs

A *run* is one time a template's own chapters came on while Cadence was driving. `Engine._note_run`, called in `Engine.tick` right after the journal's step, notes it. Each run is a `TemplateRun` (`models.py`): `date` (the day whose chapters these were, `YYYY-MM-DD`), `at` (ISO, when Cadence first saw it), `via` (`default`, `rule`, `chosen` or `away`), `why` (for a rule, its name and what matched) and `rule_id`. `Engine.template_runs` maps a template id to its runs, newest first, at most `RUNS_KEPT` (20); `_add_run` writes the document, `_load_runs` reads it at start and drops any entry that does not read, and `forget_runs` removes a template's runs when it is deleted.

A run needs all of these on the tick: Home Assistant has connected (`_journal_live`; on a first start the clock is UTC until then), auto mode is on, there is a current chapter that is not carried over from yesterday, and a live template with an id. Dry run counts. `via` comes from `_decide` (`default`, `rule`, or `custom` for a choice for the day, stored as `chosen`), or is `away` while the Away look is on. The day's own chapters and a day that runs nothing record nothing.

A template chosen "from the next chapter" is recorded when that chapter starts, not when the choice is made: `_note_run` returns early while the change waits (its `waits` argument on the tick that takes the change, worked out from the swap as Away left it, and `applied["deferred"]` after). A run is not added when the template's newest run has the same `date` and `via`, so a restart or a second tick adds nothing; only the newest run is compared.

`_note_run` never stops a tick. It reads nothing from Home Assistant and catches everything, its own report included: a failure is logged once (`_runs_failed`), to the Python log with the traceback and then to the activity log as `runs`, and that second write is suppressed if it fails too, since it goes to the same store.

### 8.15 Status

`Engine._build_status` makes an `EngineStatus` every tick: the chapter, the variant, the next chapter, today's timeline, the sky, motion, hold, presence, Away, the journal's events, tomorrow's chapters. It is pushed to the web UI over the WebSocket and published to Home Assistant (section 12). The coming days are not part of it: they are worked out apart, at most once a minute, and published as their own entity (section 12).

## 9. Lutron keypad scenes and slow fades

A `SceneLink` names a Home Assistant scene and, for a Lutron keypad scene, the LED switch that is lit while the scene is active.

`Executor.apply_scene` (`engine/actions.py`) treats each link like this:

- A fade under a minute, a look applied by hand, or `lutron_fade` off: `scene.turn_on`. The button's own programmed fade does the rest.
- A fade of a minute or more: `Executor.fade_lutron_scene`.
  1. `lutron_scene_fade.get_scene` reads which lights the scene uses. If this fails (not a Lutron scene, the integration is not installed) the scene is turned on directly.
  2. `lutron_scene_fade.fade_to_scene` with the scene and the duration. The answer names the job and the lights it will move.
  3. If no light needs to move, the scene is turned on directly, which costs nothing and lights the LED.
  4. Otherwise the job is tracked in `Executor.lutron_fades`.

When the integration fires `lutron_scene_fade_finished`, `Executor._land` waits a few seconds and turns the scene on. That settles the exact levels and lights the keypad LED, which is how Cadence knows the look has landed. If a light was changed by hand during the fade (`lutron_scene_fade_released`, reason `override`), the scene is not pressed.

Lutron fades are not saved. After a Home Assistant restart or a reconnect they are forgotten.

`Executor.on_fades` is told whenever `lutron_fades` changes (a job tracked, stopped, landed or forgotten); the engine tells the hand watch which lights the jobs step (`HandWatch.fading`), so the integration's steps, made in the job's own context, are Cadence's own (8.9). On a chapter that puts its lights back, an override during the look's fade is a change by hand to judge (8.9, "A light let go of during the look's slow fade").

Every call the executor makes goes through `_ha_call`, which tells `on_call` (the hand watch's `note_own`, 8.9) the context id Home Assistant answered. Calls made inside `Executor.deliberate()` are reported as deliberate: someone's press in the app, not a look. `Engine.test_scene` (the Scenes page's Test) is one such press; the Lamps page's sends are the others (section 10). The mark is a context variable (`deliberate_now()` reads it), so a tick running meanwhile is not marked, and tasks started inside (a lamp burst's check and its re-sends) are.

## 10. Lamps

A lamp is a Home Assistant `light.` or `switch.` entity that Cadence sets itself: a Wi-Fi bulb, a plug, a Lutron zone (nothing refuses one; it is stepped like any lamp). Three modules:

- **`lamps.py`** is arithmetic with no I/O: what a lamp can do (`caps_of` for a light's attributes; `caps_for(entity, attributes)` is what callers use, and answers `SWITCH_CAPS` for a `switch.` entity whatever its attributes), what a set of lamp scenes asks of each lamp (`resolve`: later scenes win, a group's floor is applied, a lamp in no group is left out), the service call for a target (`command`), whether a lamp has arrived (`is_there`), and where a lamp should be part-way through a fade (`along`).
- **`lamp_runner.py`**, class `LampRunner`, does the sending. `apply(targets, seconds, night=None)` returns at once.
  - **A burst.** One `light.turn_on` or `light.turn_off` call per distinct set of values, and one `switch.turn_on` or `switch.turn_off` per domain (`_batches` keys by domain, service and payload, so a light and a switch never share a call; `_call(domain, …)`). Then a check at 3, 7 and 15 seconds: lamps that have not arrived are sent again, and any still wrong are named in the log.
  - **A slow fade** (a minute or more). Each lamp moves along a straight line from where it is to its target, stepped once a second but only when the next command would differ by a whole step. It lands with a burst. A switch has no line: one going on is switched at the start, one going off at the end. The plan is saved, so a fade carries on after a restart.
  - **Unreachable lamps** are *owed*: they are sent their level when they come back, while Cadence is running the look.
  - **Changed by hand.** A lamp that reports something Cadence did not send is left alone until the next look (`on_state` marks it in `by_hand`, says so in Activity, and answers `"by_hand"`; `Engine._lamp_by_hand` hears it). A lamp that goes unreachable is not changed by hand; one that comes back on against an off target is (someone asked for that light), and stays so on every chapter.
  - **Its calls are reported.** `_call` tells `on_call` (the hand watch's `note_own`, set by the engine) the context id of every call Home Assistant took, with `deliberate_now()` (section 9): a look's burst, its check's re-sends, a fade's steps, a put-back and a lamp coming back are Cadence's own and not deliberate, so a lamp switched at its own switch a moment after one is not taken for a change through Home Assistant. The Lamps page's sends are made inside `Executor.deliberate()`: Try (`Engine.lamp_try`), the editor's preview (`lamp_preview`), the lamps of a Scenes page Test (`test_scene`), and the check that follows a lamp scene's Home Assistant scene activated by something else (`_lamp_scene_activated`).
- **`ha_scenes.py`**, class `HASceneSync`, writes each lamp scene as a real Home Assistant scene (`cadence_lamps_<id>`), so scripts and dashboards can call it (a switch is held as `{"state": "on"|"off"}`, even with no state to read). Cadence never activates these itself. If something else does, the engine treats those lamps as changed by hand. It writes through Home Assistant's scene configuration API and falls back to `scene.create` when that is refused.

**What a lamp can be, and where one may live.** `LampGroup._v_entities` takes `light.` and `switch.` ids (anything else: "a lamp group holds lights and switches only"). Every engine's hand watch is `Engine._watch(lights)`: the look's lights plus every switch in this storyline's lamp groups, because the watch drops every entity it was not given (`save_lamp_group` and `delete_lamp_group` call it at once). `_watch` never raises: `apply` calls it (through `_learn_look_lights_soon`) before the look is recorded, so with lamp groups that cannot be read it watches the look's lights alone and logs why once (`_watch_failed`), and the look is kept as on 0.21. `lamps_live` gives a switch row `can == SWITCH_CAPS` reached or not. `save_lamp_group` reads the lamp groups of every storyline from `self.store.base` (`storyline_ids`, `scoped`), as raw documents (one with no name is named by its id, one whose `entities` is not a list is skipped), and refuses a lamp another group holds ("`<lamp>` is already in `<group>`", with the storyline's name when it is another's; a group that already overlaps inside `main` still loads, the refusal is on save), and a switch that is the `led_entity` of any scene link in any storyline ("`<lamp>` is the keypad light of `<scene>`: it cannot be a lamp"); `_readable_links(scene)` leaves out a stored link that does not validate, here and in `lamp_overlaps`, so one bad link stops neither. `lamp_overlaps` (the warning on the group page, a warning only) names, by lamp, the Cadence Scenes whose keypad scene (asked of the Lutron Scene Fade integration with `lutron_scene_lights`) also sets it, in any storyline, with `own` for this one.

**Left alone** (`LampGroup.leave_alone`, default false; the runner asks `groups()` each time, through `_left_alone()`). All of it is in `LampRunner`; nothing changes for a lamp of a group without the flag.

- **State.** `left: dict[entity, LampTarget | None]` is every lamp left alone, with the target the look had for it when it was marked (`None` when the look gave it none). `night` is the ISO date the marks belong to. `by_hand` always contains `left`'s keys (`apply` makes `by_hand |= left`), so a mark keeps the burst, the fade, the checks and `put_back`/`restore` away from the lamp; `restore` and `put_back` also skip `left` explicitly. `_seen` holds the last level each left-alone lamp was seen at while reachable; it is filled from every report and, at `resume`, from `ha.states`, and is not saved. `_pressed` holds, for left-alone lamps a press has sent to (a preview, a Try, a Test, an activated scene: `_note_presses`), what it last sent and when (`_Press`); it is not saved. For a lamp in `left` it means "sent to since it was marked" (see the put-back rule below); for a lamp marked by hand until the next look only, it tells the press's own reports from someone's (see what presses do).
- **When a mark ends.** `apply(targets, seconds, night)` empties `left` when `night` is later than `self.night` (the night only moves forwards, by string compare of dates); an earlier or equal night changes nothing, and `night=None` leaves marks and night as they are. `Engine.apply` passes the look's date (`applied_on`) unless the look was applied by hand (`manual`), so a look applied by hand never ends marks, not even one for a chapter picked after midnight; the off scene's and the fade-off's lamp calls pass none. So in 0.22.0 the night ends at the first chapter that starts on a later date than the marks' `night`. `left` is also cut to the lamps still in a `leave_alone` group at every `apply` and at `load` (a group that loses the flag, or a lamp that leaves it, takes the mark with it), and `_pressed` keeps only lamps still in `left` (a look takes back a lamp a press marked by hand, and the note with it; `restore` and `put_back` drop the note of each lamp they take, and a report of a lamp no longer left-alone drops its note). `end_night()` takes `left` out of `by_hand`, empties it and `_pressed`, and calls `on_change` (only when it removed something); nothing in 0.22.0 calls it. At start `Engine.__init__` gives the runner the date of the stored `applied` look (`_night_of`: a real ISO date only) when the runner loaded no night, so a site restarting after its last look of the night still knows it.
- **What marks one.** `on_state` answers `"by_hand"`, `"left"` or `None`. For a left-alone lamp a report that is not what Cadence sent marks it in `left` and answers `"left"` (`_mark`), whatever `judges_by_hand()` says; the runner always says it in Activity ("… left alone until the night ends"), and `Engine._on_state` hands `"left"` to `_lamp_by_hand(entity, reported=False)`, never to put-back. A lamp the look gives no level (`_unnamed_report`) is marked when its on/off changes; a lamp in a slow fade is marked only for a report that switches it against the fade's line (`_fade_report`). In a dry run none of this applies: a change is marked `by_hand` until the next look, as for any lamp (marks made before the dry run are kept and honoured).
- **Put back by whoever changed it** (`_left_report`). A lamp in `left` whose report changes its level and shows it at the target kept in `left`, outside any check's window, with `targets[entity]` still equal to that target, leaves `left` and `by_hand` and is sent nothing ("back where Cadence had it"). A look that has moved on, a kept target of `None`, or a lamp in `_pressed` (sent to since it was marked), keeps it marked.
- **The came-back rule.** A left-alone lamp that comes back from unreachable is compared with `_seen`: as last seen (on/off the same, within tolerance where it dims) and Cadence running the look (`running`), it is sent its target, on or off, as a burst of one and is not marked; changed since, or nothing seen (a restart), it is marked and sent nothing, unless it is at its target; as last seen with Cadence not running the look, nothing is sent or marked and an owed lamp stays owed. A lamp already in `left` never comes back unmarked. `RESUME_GRACE_S` (the 30 seconds in which a returning lamp is never counted as changed) does not apply to these lamps.
- **After a start or reconnect** `resume()` carries the fade on first, then calls `_found_changed()` in a guard of its own (lamp groups that cannot be read cost only that, never the fade's resume): each left-alone lamp with a target, not in `by_hand`, reachable, not in a fade under way nor waited on by a check, and not at its target, is marked, unless `_seen` (read before it is overwritten) says it is as it was last seen: then it is treated as a lamp coming back as it went (sent if Cadence runs the look, else left owed). A lamp with nothing in `_seen` (after a restart) is marked. In a dry run it marks nothing, though it still fills `_seen`.
- **What presses do.** `try_now` (a Try, and a Scenes page Test through `Engine.test_scene`) and `preview` send to a lamp in `left` and leave it marked, and note it in `_pressed`; sent to a lamp that is not in `left` they leave it `by_hand` until the next look, as before, not in `left`, and note what they sent and when. From then until the next look `on_state` hands that lamp's reports to `_handed_report` (not in a dry run): a change of level (from the report's old state; back from unreachable, from `_seen`, or none seen), outside any check's window, marks it in `left` with `targets.get(entity)` as the kept target, answers `"left"` and says the left-alone line with what the press sent ("Cadence sent 50%, it reports off"), unless it is the press's own: `is_there` the level the press sent, however late, or within `HANDED_SETTLE_S` (20 s) of the press, since a slider's previews report late and out of order. The note goes with the mark, so the lamp is from then on as any lamp in `left`. A lamp marked by hand with no note (in a dry run, or loaded at a restart) is marked by any such change. `activated` (a mirrored lamp scene activated by something else) puts each left-alone lamp it names into `left` (`setdefault`, keeping the look's target), then hands over as before; in a dry run it does nothing.
- **Saved** (`dump`): `left` and `night` only while `left` is not empty. `load` reads `targets` and `by_hand` first, then `left` entry by entry (`_load_left`: one that cannot be read is dropped alone, a lamp of it that was in `by_hand` stays there) and `night` only as a date (`_night_of`).
- **The building.** A lamp in `left` is not counted by `Engine._is_dark` and is skipped by the off scene's lamp targets and the fade-off, being in `by_hand`.

The lamp editor's endpoints are in `api/lamps.py`: live levels, preview while editing, try a scene, grab the current levels, and a diff of what a save would change.

**Put them back.** On a chapter whose `on_hand_change` is `"put_back"` (8.9), lamps follow it. `Engine._puts_lamps_back()`: that chapter is running (`_hold_chapter`), no hold is in force, and Cadence runs the look (`_running_the_look`). Then a lamp's own report that makes it changed by hand (not one coming back from unreachable, nor a Try, preview or activated scene handing it over) is judged: `_lamp_changed` spawns `_judge_lamp_change`, which waits `hands.SETTLE_S` (so a call of Cadence's own just before is known as its own by then) and asks `HandWatch.judge([lamp], …)`. A report carrying the context of one of Cadence's own calls that was not deliberate (`HandWatch.own_change`: a late report of a look's send, say) is nobody's doing: nothing waits and nothing is counted, and the lamp stays as the runner left it, said as on any chapter (`LampRunner.say_by_hand`). A lamp still being judged when Cadence stops stays marked by hand, and Activity says "`<lamp>` was changed by hand: not put back, Cadence stopped". The runner then leaves the saying to the engine (`LampRunner.judges_by_hand`, the same question), so a lamp put back is never said as "left as it is until the next look".

- **At its own switch** (a remote, a smart switch, anything with no Home Assistant call behind it): `_wall_change(…, lamps={lamp}, keypad=False)`, the keypad looks' wait (8.9), not a second one: folded into a wait under way for the same look, else a new wait, with the same conditions (`_put_back_stops`), the same lock and the same limits (`RESTORES` in `RESTORES_WITHIN_S`, `RESTORES_PER_CHAPTER`; a wait is one restore however many lamps and keypad lights are in it). The wait keeps `lamps` (re-sent when it ends) and `keypad` (a keypad change is part of it, so the look's keypad scenes are pressed); its still time counts the lamps' changes too (`_still_for`), and a lamp still being judged keeps it from ending as a keypad change being judged does (`_judging_now`). The lamp stays marked by hand while it waits, so a fade, a check or a lamp coming back sends it nothing. When the wait ends with a restore, `LampRunner.put_back` takes each lamp out of `by_hand` and sends it its target as a burst of the look, with its check (a hold stops it, as any look burst); a lamp in the look's slow fade rejoins it instead and is sent its point on the line now. A lamp that cannot be reached is owed its level, as a lamp unreachable when a look is sent is. `put_back` answers, once Home Assistant has, the lamps it took the call for; then the keypad scenes are pressed. Activity says "`<text>`: put back" with one line for the whole wait ("Hall Pots switched off at a wall control and Desk Lamp switched off by hand: put back"), outcome `put_back`. A lamp refused or owed is not put back (a refused one is marked by hand again, so the burst's check sends it nothing until the next look): alone, "`<text>`: could not be put back" and nothing is counted; with something else that was, "`<what was>`: put back; `<what was not>`: could not be put back", counted once (`_said_put_back`). A wait of lamps alone presses no keypad scene and is not checked for landing (the burst's check does that). A wait that ends with no restore (a hold began, the chapter or look changed, auto mode off, Cadence stopping) leaves the lamp marked by hand, as before. Past the limits a lamp's change begins no hold: Activity says "`<text>`: keeps being changed, so Cadence has stopped putting it back", outcome `gave_up`, and the lamp stays as it was set; a keypad change past them holds as always.
- **Through Home Assistant, or not known**: left as set, marked by hand, and no hold (lamps never begin one): "Desk Lamp changed by Sam from Home Assistant: left as set" (or "Desk Lamp was changed by hand: left as set" when nothing is known). A lamp waiting to be put back that is changed through Home Assistant meanwhile (`_lamps_left_as_set`, asking `HandWatch.through_ha_since([lamp], first)` each time the wait looks, and once more under the lock) leaves the wait with the same line; a wait with nothing left in it ends there. Only a wait with a keypad change in it asks about the look's keypad lights meanwhile (`_through_ha_meanwhile`): while only lamps wait the look's LED is lit, and a change to its lights is judged as any other.
- **The keypad restore leaves lamps alone.** `_restore_look` presses keypad scenes only: it re-sends no lamp and clears no lamp's by-hand mark; only the lamps of the wait are put back, by `put_back`.
- On a chapter that holds, holds for a while or carries on, and during a hold or with the look not running, a lamp changed by hand is left until the next look, said by the runner, as before.

## 11. Music

Music belongs to the chapter (`Chapter.music`, section 7), not to its looks or their scenes. `Executor.run_music_actions` takes the list from `ChapterMusic.actions` and `Executor.run_music` turns each `MusicAction` into a service call:

| Kind | Call |
|---|---|
| `spotify_context` | `spotifyplus.player_media_play_context` |
| `volume_fade` | A background task of `media_player.volume_set` steps |
| `volume_set`, `mute`, `unmute` | `media_player.volume_set`, `media_player.volume_mute` |
| `source` | `media_player.select_source` |
| `play_playlist` | `media_player.play_media` (and `shuffle_set` first) |
| `play`, `pause`, `stop` | `media_player.media_play`, `media_pause`, `media_stop` |
| `service` | Any service named in the action |

Each action runs as its own background task, after `delay_seconds` if set. A refusal is remembered in `music_failed` and shown on the timeline.

Volume fades run on the real clock in memory. They are not saved; a restart ends them.

**Which music.** `Engine._music_choice` walks the chapter's music choices top to bottom and takes the first whose conditions all hold; none means the chapter's own music. It is judged once, in `_start_music`, on the chapter's own date and with sensors as they are at that moment. For the planner and the timeline, `_enrich_music` judges it for any date; a condition on a sensor can only be read for today, and a choice that needs one is passed over for other dates. A choice with no conditions always holds.

**When it runs.** `Engine.apply` takes `music`:

| Mode | Used by | Runs the music |
|---|---|---|
| `once` (the default) | A chapter coming on, a change of look, a pickup in an empty building, a look picked by hand. | Unless this chapter's music is already the music that is on. |
| `run` | A chapter started by hand with no look named; a template change that should start music. | Always. |
| `keep` | A template change with `music: keep`, or `auto` when nothing differs. | Never. |

What is on is kept in the `applied` record as `music`: `key` (`"<date>|<chapter id>"`, the chapter whose music has been settled), `ran` (whether that chapter started music of its own), `choice` (the music choice it ran with) and `sig`. `sig` is `_music_signature`: a hash of the actions without their labels and cover art, so two chapters that play the same thing compare equal. A chapter with no music keeps the `sig` of what was already playing. An `applied` record written before 0.13 has `music_scenes` instead; `_music_on` reads it as "this chapter's music has been started", so an upgrade in the middle of a chapter does not start the music again.

Because the key is the chapter and not the look, a change of look never runs music, and a restart of the add-on does not either. A noted record carries the music on from the record before it, except for a template change that waits for the sensors: its noted record has `key: None` (or the new chapter with `music: keep`), so the pickup that brings the look up runs the new chapter's music (8.10).

## 12. Talking to Home Assistant

**The client** (`ha/client.py`, `HAClient`). One WebSocket. On connect it fetches the configuration and every state, subscribes to `state_changed` and to the event types the engine registered, then sets `connected`. It keeps `states`, a live copy of every entity's state, which the rest of the code reads through `state`, `attr`, `is_on` and `numeric`. Service calls go through `call_service`, which answers Home Assistant's result: `{"context": {"id", …}}`, with `"response"` when one is asked for; `context_id` reads the id from it (8.9). `command` sends any other WebSocket command once and answers its result. Two REST helpers exist: `set_state` (for the status entities) and `rest` (for the scene configuration API).

State listeners are awaited inline in the WebSocket reader. A listener that waits for a reply from Home Assistant would wait on the task that delivers it. That is why commands run in their own task.

When the connection drops, calls in flight fail with `HAError`, the engine is told, and the client retries with a delay that doubles up to 30 seconds.

**What Cadence publishes** (`engine/publish.py`). Three state-only entities for each storyline, posted over REST. `main` has `sensor.cadence_status`, `sensor.cadence_chapter` and `sensor.cadence_days`. Another storyline has `sensor.cadence_<id>_status`, `sensor.cadence_<id>_chapter` and `sensor.cadence_<id>_days` (`entity_ids`, `days_entity_id`), with friendly names "Cadence (<name>)", "Cadence chapter (<name>)" and "Cadence days (<name>)", and the same attributes as `main`'s. The three below are `main`'s:

- `sensor.cadence_status`: state `auto`, `hold`, `off` or `idle`, and attributes with everything a dashboard card needs (the chapter, the variant, the next chapter, today's timeline with music, hold, presence, Away, today's events, tomorrow, the templates, the last command's answer).
- `sensor.cadence_chapter`: the chapter's name, with a few attributes.
- `sensor.cadence_days` (since 0.19.0): the coming days, below.

**The templates on the status entity.** `templates` lists every template (`id`, `name`, `color`, `description`, `default`), sorted by name, for a card's picker. `Engine._publish` adds three keys to each entry from `template_outlook` (8.5): `occupied_only`, `auto_now` and `auto_at`, so a card can say what a switch would do before it sends one (that it would light nothing until someone is there; that auto mode would be off until a time). They change only when a template, the settings or today's auto mode change, or at a schedule boundary, so they add no recorder rows of their own. `templates` is never trimmed. The outlook has its own guard in `_publish`: a failure is logged once per distinct message (`_outlook_failed`) and the entries are posted without the three keys, so the status entity still goes out.

**The coming days** (`sensor.cadence_days`). `Engine._coming_days(day, s)` makes one entry for each of the `DAYS_AHEAD` (28) days after today, tomorrow first: `date`, `template`, `template_id`, `kind`, `pending`, `away`. `kind` and the template come from `_decide` (section 8.3), as the planner predicts the day now (`custom`, `rule`, `default`, `own`, `none`); `template` and `template_id` are `None` for `own`, `none`, and a template that no longer exists. `pending` is whether a rule judged only on the day may still take it. `away` is whether the date is inside an away period, counted only when `_away_setup` says Away can run; inside one the entry still names the day's own template, what someone walking in gets (unlike `tomorrow` on the status entity, which names the Away template). Today is not in the list: the status entity has it. `publish.build_days` turns the list into the entity: the state is the number of published entries whose `kind` is `custom`, and the attributes are `friendly_name`, `icon`, `days` and `dropped`. While the attributes are over `MAX_ATTR_BYTES`, entries are cut from the far end and counted in `dropped` (28 entries come to about 4 kB, so this does not happen in practice). There is no `storyline` attribute; the entity id carries it.

When it is worked out (`Engine._days_step`, called near the end of every tick):

- When there is no list yet, when the date has changed, when `_days_made` was cleared, or when `DAYS_EVERY` (one minute) has passed since the last time, by `Engine.now()` (a clock that went backwards counts as due). Otherwise the last list is kept, so the tick is not slowed down by 28 calls to `_decide`.
- `Engine.days_stale()` clears `_days_made`. It is called beside every save of a plan, a template or the settings: in `_save_plan` (so `swap_template`), `save_settings` (so `PUT /settings` and the seed import), `detach_day`, `reset_day`, `set_occupied`, `copy_day`, `away_add`, `away_remove` and `away_end` (the `away` key), and in the routes that write the store themselves (`PUT` and `DELETE /templates/{id}`, `PUT` and `DELETE /plans/{day}`). A new way of writing a plan, a template or the settings must call it too, or the entity shows the change up to a minute late.
- `_on_connection` calls it on every connect too, so a list worked out while Home Assistant was away (calendar-rule days read as `default`) is replaced on the first tick after it answers, before anything is posted.
- The built entity is kept in memory only (`_days_entities`, `_days_made`); after a restart the first tick works it out again.
- A failure is logged once per distinct message (`_days_failed`), keeps the last good entity, and still stamps `_days_made`, so a failure that lasts is retried once a minute, not every tick. It never stops the tick.

`_publish` adds the days entity to what it hands `Publisher.update`, so the rules below hold for it as for the other two: it is posted only when it differs from what was last posted, posted again after a reconnect, and marked `unavailable` when Cadence stops. Calendar rules decide future days, so `_refresh_calendar` keeps the whole stretch fresh (step 2 of 8.2).

Rules for these entities:

- Only things that change at chapter, variant or mode boundaries are published. Raw lux, motion timestamps and fade progress are left out, because every post with new attributes is a new row in Home Assistant's recorder. That is also why the coming days are an entity of their own: on the status entity they would ride along on every chapter and look change, and compete with today's timeline for the size limit.
- The attributes are kept under 14,000 bytes (`MAX_ATTR_BYTES`). The recorder stores none at all past 16 kB. When a day gets close, `_TRIMS` cuts in a fixed order: music details, older events, tomorrow, the music, the rest of the events. Today's chapters are never cut.
- State-only entities vanish when Home Assistant restarts, so they are posted again after every reconnect, and marked `unavailable` when Cadence stops.

**Commands to Cadence.** Home Assistant fires the bus event `cadence_command` with a `command` and its fields. An optional `storyline` field names the storyline it is for; none means `main`. Every engine hears the event and acts only on its own storyline. The primary engine answers `Unknown storyline '<id>'` for one that does not exist, and `Storyline '<id>' is not running` for one that is stored but has no engine. `Engine.handle_command` runs it and puts the answer in `last_command` on the status entity, because an event returns nothing to whoever fired it.

| Command | Fields | Does |
|---|---|---|
| `auto` | `mode`: `on`, `off`, `none` | Today's auto override. |
| `resume` | – | Release the manual hold. |
| `apply` | `chapter_id`, `variant_key` | Apply a chapter by hand. |
| `template` | `template_id`, `when`, `music`, `fade_minutes`, `replace_own`, `date` | Change a day's template (8.12). The Planner runs the same code through `POST /api/plans/{day}/template`. |
| `away` | `action`: `add`, `remove`, `end`, `now` | Away periods. |
| `recompute` | – | Tick now. |
| `show` | `tab`, `screens` | Ask the cards to open. |

Called directly (as the API's Away routes do) with no `storyline`, `handle_command` is for the engine it was called on.

Only admins may fire events from a browser, so the cards call a Home Assistant script, `script.cadence_command`, that fires the event for them. The script is defined in the card repository's README, not here.

Cadence also listens for `lutron_scene_fade_finished` and `lutron_scene_fade_released`, and, for the hand watch (8.9), `call_service`, `automation_triggered` and `script_started` (`hands.HAND_EVENTS`): registering a listener with `on_event` is what makes the client subscribe. `call_service` carries `{domain, service, service_data}` with the call's target (`entity_id`, `area_id`, `device_id`, `label_id`, a string or a list) merged into `service_data`; the two others carry `{name, entity_id}`; all three carry `context: {id, parent_id, user_id}`.

**The registries.** At each connection every engine reads `config/entity_registry/list` (`entity_id`, `platform`, `area_id`, `device_id`, `labels`) and `config/device_registry/list` (`id`, `area_id`) with `command`, in a spawned task. They are kept in memory only, for `_lutron` and `_expand_target`, and forgotten at each connection until read again (8.9 says what counts meanwhile). If they cannot be read, the primary engine says so once in Activity, until a read works.

**Mirrored lamp scenes.** `_mirror_all`, run from any engine, reconciles every storyline's lamp scenes in one pass, each storyline's scenes against its own lamp groups (`HASceneSync.reconcile` takes `(scenes, groups)` pairs). On connect only the primary engine does it, so the work is not repeated. The engines of a `Site` share one `HASceneSync`, and with it one chain of mirror jobs (`tasks`, `last`): a reconcile never runs beside another storyline's write, so it cannot remove a scene written after it read its list, and "scene configuration refused Cadence" is said once for the site (in `main`'s log). A lone `Engine` builds its own. `Engine.mirrored()` waits for the whole chain's pending jobs.

## 13. The web API

`api/routes.py` and `api/lamps.py`, all under `/api`. Read those files for the full list; the groups are:

Every handler takes an optional `storyline` query parameter, and no parameter means `main`. An unknown storyline is a 404. A save that meets an id held by another storyline is a 409 (`ConflictRoute` maps it in one place). `GET /api/storylines` lists the storylines that have an engine, as `id`, `name`, `color` and `order`. The log is the whole site's whatever storyline is named. Saving Settings checks every storyline's chapters before it lets a light level go.

| Group | Paths | Notes |
|---|---|---|
| Health and identity | `GET /health`, `GET /me` | `/health` is open. |
| Status | `GET /status`, `WS /ws` | The WebSocket sends the latest status on connect, then `status` and `log` messages. A message from another storyline carries `"storyline": "<id>"`; `main`'s messages are unchanged. The first message is `main`'s status. The page ignores other storylines' status messages. |
| Settings | `GET` / `PUT /settings` | A save that drops a light level a chapter still uses is refused (409). A page from before light levels keeps the stored ones. |
| Scenes | `GET /scenes`, `PUT` / `DELETE /scenes/{id}`, `POST /scenes/{id}/test` | A scene a shared chapter's look names cannot be deleted (409, `scene is used by chapter(s): …`), used by a template or not; that is checked first. Then a scene a template uses, in a chapter written out in full or as its off scene, cannot be deleted either. The page's Used by column repeats this test in `sceneUse.ts`, so a change to one needs the same change to the other. |
| Chapters | `GET /chapters`, `PUT` / `DELETE /chapters/{id}` | The storyline's list of shared chapters (`ChapterDef`). A stored chapter that does not read is left out of the list. A save with a name that is empty or only spaces is refused with 400 `a chapter needs a name` (the route checks it, not `ChapterDef`, so stored chapters and the upgrade still load). A save answers the chapter as stored, and reaches every template and day that uses it at the next tick. A delete is refused (409) while a template or a day from yesterday on uses the chapter, naming them: `chapter is used by template(s): A, B` and `chapter is used on: <dates>`, joined with `; ` when both apply. An older day that used it keeps its place, which reads as `(missing chapter)`. |
| Templates | `GET /templates`, `PUT` / `DELETE /templates/{id}`, `POST /templates/preview` | The default template, one a rule uses, and the Away template cannot be deleted. A delete forgets the template's runs (`Engine.forget_runs`). A chapter sent with no `music` or `pace` key at all (a page loaded before 0.13) keeps what is stored (`_keep_unsent`); `null` removes it. Two rules for a save, checked after that and before anything is written (`_check_uses`): a chapter with a `ref` must name one of the storyline's shared chapters that reads (400 `unknown chapter: <ref>`), and must not change it: a shared field it sends that differs from the stored chapter is a 409 telling the page to reload, since the store keeps only the place and the change would be lost. A place the stored document already has, with the same `id` and `ref`, is let through when its chapter is gone, with nothing to compare: an old day can lose its chapter by a delete and must still save, and the place keeps reading as `(missing chapter)`. `_keep_unsent` passes over a chapter with a `ref` (its music and pace are the shared chapter's), so a place that changes which chapter it uses is not refused. A chapter written out in full is made a shared one (`chapters.promote`, the template's name as the source; renames go to Activity, and a save that shares nothing says nothing). A page loaded before the upgrade sends its chapters written out in full, with no `ref`s: a chapter sent so whose `id` the stored document holds as a use (with a `ref`) is refused with the same 409, whether it was changed or not, since sharing it would make a changed one a renamed copy and could pin even an unchanged one to what the shared chapter was before someone changed it. A whole chapter whose id is new to the document, or whose stored chapter is written out in full too, is still shared. The answer is the template as stored, read through the view, so it carries the new `ref`s. All of this holds for a day's own chapters too (the date as the source), but for one thing: a day older than two days before `Engine.now()`'s date (`SHARE_DAYS_BACK`, the upgrade's window) stores its chapters written out in full as sent, so a note saved on an old day does not add its copy to the list. `POST /templates/preview` takes `{template, day}` (`day` none means today) and answers `Engine.preview_template`: `{date, chapters, sunrise, sunset}`, the chapters resolved as the Planner would draw that template alone on that day, with their music. Sensors are named as in the Planner. It writes nothing. |
| Template runs and outlook | `GET /template-runs`, `GET /template-outlook` | Every template's runs, `{template id: [run, …]}`, newest first. The outlook is `Engine.template_outlook` (8.5), `{template id: {occupied_only, auto_now, auto_at}}`, worked out at the moment of the request; the Planner fetches it each time a template is picked for today. Both read only. |
| Days | `GET /days`, `GET` / `PUT` / `DELETE /plans/{day}`, `POST /plans/{day}/detach` / `reset` / `occupied` / `template`, `POST /plans/copy` | `PUT /plans/{day}` stores the day as sent, template included; the Planner's Save day sends the template as stored, so it cannot undo a pick. `POST /plans/{day}/template` takes the `template` command's fields (`template_id`, which must be sent: `null`, empty or `default` hands the day back to the rules, and a body without the key is refused with a 422, so a malformed request cannot clear a day; `when`, `fade_minutes`, `music`, `replace_own`) with the date from the path, runs `Engine.swap_template(…, source="the app")` and answers `{ok, message, plan}`, `plan` being the day as stored afterwards (`null` when nothing is left of it). A refusal is a 400 with the engine's message as `detail`. It does not touch `last_command`. A `fade_minutes` that is not a number is refused by FastAPI with a 422 before the engine sees it. |
| Rules | `POST /rules/preview` | The dates a rule would take. |
| Away | `GET /away`, `POST /away/periods`, `DELETE /away/periods/{id}`, `POST /away/end`, `POST /away/now` | These go through `handle_command`. |
| Engine | `POST /engine/apply`, `/engine/hold/release`, `/engine/auto`, `/engine/recompute` | |
| Lamps | `/lamp-groups`, `/lamp-groups/overlaps`, `/lamp-scenes`, `/lamps/live`, `/lamps/preview`, `/lamp-scenes/try` / `grab` / `diff` | A lamp scene a Cadence scene lists cannot be deleted. `PUT /lamp-groups/{id}` with no `leave_alone` key keeps the stored value (a page left open from 0.21 does not switch it off); a new group from such a page is not left alone. `/lamp-groups/overlaps` answers, by lamp, which Cadence Scenes' keypad scenes also set it (`Engine.lamp_overlaps`: one `lutron_scene_lights` call per distinct link entity, none when no lamp is in any group of this storyline, a link or a call that fails skipped; empty without the integration). The page's Used by column repeats this test in `lampUse.ts`, so a change to one needs the same change to the other. |
| Home Assistant | `GET /ha/entities`, `GET /ha/state/{id}`, `GET /spotify/search`, `GET /spotify/devices` | For the pickers. |
| Log and seeds | `GET /log`, `GET /seeds`, `POST /seeds/import` | An import shares the seed's chapters (`migrate_chapters`) once it is loaded. |

Handlers call methods on `Engine`, which save and then `wake()` the loop. A handler that writes a plan or a template to the store itself also calls `Engine.days_stale()`, so `sensor.cadence_days` is worked out again on the next tick (section 12).

## 14. The front end

React 18, TypeScript and Vite in `cadence/frontend`. No router library, no state library, no tests. `npm run build` writes `dist/`, which the backend serves.

- **Routing** is by URL hash (`useHashRoute` in `api.ts`): `#/now`, `#/planner`, `#/templates`, `#/chapters`, `#/scenes`, `#/lamps`, `#/settings` and `#/log`. An unknown route shows Now. `App.tsx` is the whole shell. Only the selected page is mounted. A route can be one level deeper: `#/templates/<template id>`, `#/templates/rule/<rule id>`, `#/chapters/<chapter id>`, `#/scenes/<scene id>`, `#/lamps/<lamp scene id>`, `#/lamps/group/<group id>` and `#/settings/<tab>`. On Lamps one part after `lamps` is a lamp scene's id and two parts, the first `group`, are a group's; `Lamps` tells them apart by splitting its `path` (a lamp scene whose id is `group` is still one part, so it is not mistaken for a group). `App.tsx` matches the first segment to pick the page and hands the rest to it (`Templates`, `Chapters`, `Scenes`, `Lamps` and `SettingsPage` take it as `path`). `decodeId` in `api.ts` turns the id in a path back into the id; the four pages use it. `useHashRoute()` is called only in `App.tsx`, so there is one `hashchange` listener. A page that needs to change the route imports the plain `navigate(to)` from `api.ts`; it does not call the hook.
- **A press just after a page opens is ignored.** A click on a table row opens a page whose one-press buttons (Test now, Make default) can sit exactly where the row was, so the second press of a double-click or double-tap would land on them. `useHashRoute` registers capture-phase listeners on `document` for `SETTLE_MS` (500 ms) after a change of route it accepted: `click` gets `preventDefault` and `stopPropagation`, and the start of a press (`pointerdown` and `mousedown`) gets `stopPropagation` only, because a slider acts on that and a lamp scene's page shows sliders from first paint. So no button, link, row or slider sees the press. `DropMenu` applies the same time to its own confirmation: a second press on an armed item less than `SETTLE_MS` after the first does nothing. A change that the leave blocker refuses does not arm it, and neither does the first load. A scripted click (a by-hand check in a browser) must wait for it, about half a second after navigating. No editor keeps a guard of its own: `SceneEditor` used to ignore Test now for 500 ms after it mounted, and that is gone. The Planner's day pane is the exception, because opening it is not a change of route: `DayTemplateList` and `SwitchTodayDialog` (`components/DayTemplate.tsx`) each swallow a press within `SETTLE_MS` of mounting (`useSettle`, on `onClickCapture`), and the list also one within `SETTLE_MS` of the press before it. That makes three copies of the same pattern (the router, `DropMenu`, `useSettle`).
- **Leaving a page with unsaved edits.** `setLeaveBlocker` in `api.ts` sets a function that the `hashchange` listener asks before it accepts a new route; if it returns true, the old address is put back. The block is in the router because every way out passes through it (links, the navigation, `navigate()`, the browser's back button), and its listener is registered before any page mounts. `useUnsavedGuard(unsaved, name, within?)` in `components/unsaved.tsx` sets the blocker while `unsaved` is true and returns the "Discard the changes?" dialog to render, `leave(to)`, which goes without asking (after a delete), and `ask(run)`, for a button that acts before it navigates (Duplicate): with unsaved edits `run` waits for "Discard", and its own route change then goes through once unasked, until `run` fails. `within(to)` names the routes that belong to the same page (`to` is the route as the router parses it, without `#/`): a change of route to one of them goes through without asking and leaves the guard on; Settings passes `settings` and anything under `settings/`. The guard keeps `within` in a ref, so a new function each render does not reset the blocker. It also asks the browser before the tab closes. A new editor with unsaved edits uses it the same way `TemplateEditor`, `RuleEditor`, `SceneEditor`, `LampSceneEditor` and `LampGroupEditor` do.
- **Requests** go through `api.get/put/post/del` in `api.ts`. Paths are written without a leading slash so they resolve against the injected base path. A failure throws `ApiError` with the server's message; callers show it with `toast`.
- **Live status** comes from `useLive()`, called once in `App`: one `GET api/status`, then the WebSocket, with a reconnect delay that doubles up to 15 seconds. Pages take the status as a prop.
- **`types.ts`** mirrors `models.py` by hand. A change to a model needs the same change there.
- **Time** shown is the building's, not the browser's. The time zone arrives in the status; `wallClock` and `siteParts` in `api.ts` do the conversion.
- **Styling** is one stylesheet, `styles.css`, with plain class names. Tailwind is used for layout utilities only. Icons are Material Design paths from `@mdi/js`, drawn by `<Icon>`.
- **Shared pieces** are in `components/ui.tsx`: `Page` (with `back`, a link to the page above, before the title, and `sub`, a strip such as Settings' tabs that sits between the title row and the body in `.content-sub`, so it stays put while the body scrolls), `Section`, `Btn`, `Confirm` (press, then press again to confirm), `Field`, `EntityPicker`, `Dialog`, `toast`, and `Disclosure`, a fold that keeps its own open state and is closed each time it mounts unless `defaultOpen` is set (the Planner's day pane sets it; Settings does not). It is not `Fold`, the card whose caller holds the open state. `components/Table.tsx` has `Table` (columns, rows, an optional row click and a ⋮ menu per row, a header that stays in view) and `RowMenu`, the ⋮ button with its `DropMenu`. `Table` also takes `rowHref` (the address of a row's page) and a column can be marked `link`: its cell is then a real `<a href>`, so the name can be opened in a new tab, and with it the row is not a tab stop (the link is). Templates, Scenes and Lamps use both.
- **The shell scrolls the page body.** `.content` has `min-height: 0`. Under 768 px `.app` is a column, and without it `.content` grows to the height of its page, so the document scrolls and `.body` never does: the table headers, the tab strip and the save bar would scroll away. With it the page body is the scroller at every width.

| Page | Shows | Saves |
|---|---|---|
| Now | The current chapter, today's track, auto mode, hold, the sky. | At once (commands). |
| Planner | A week of days; a day's pane leads with its template, then a fold to refine its times and chapters; drag and right-click on the grid. | A template pick at once (`POST /plans/{day}/template`); grid edits, Customise, Reset and occupancy at once; the rest of the pane with "Save day". |
| Templates | Two tables, templates and rules; each opens on its own page. A template's page draws its day as a slate. | "Save template", "Save rule" on that page; moving, pausing and deleting a rule at once. |
| Chapters | A table of the shared chapters; each opens on its own page. | "Save chapter" on that page; a new chapter, a duplicate and a delete at once. |
| Scenes | A table of Cadence Scenes; each opens on its own page. | "Save scene" on that page. |
| Lamps | Two tables, lamp scenes and groups; each opens on its own page. | "Save group" on its page; a lamp scene through a review of what changes. |
| Settings | Six tabs: everything in `Settings` but the rules, the default template and the rules cut-off, plus away periods and seeds. | "Save settings" for all tabs at once; away periods at once. |
| Log | The activity log. | Read only. |

**The Templates page** (`pages/Templates.tsx`) loads templates, scenes, settings and `GET api/template-runs` together. The runs request may fail on its own without failing the page: the Last ran cell then shows a dash and Inspect says the runs could not be loaded. Every `<Page>` there is keyed by the route's path, so each page opens scrolled to the top (without the key React reuses the scroller and keeps its position). `components/TemplateEditor.tsx` is the template's editor (it was inside the page before) and `components/TemplateInspect.tsx` the read-only Inspect pop-up. The page hands the editor every template too (`templates`), for "used in N templates". `describeRunWhen` and `describeVia` in `api.ts` word a run for the table and the pop-up. A new template fetches the current list before it picks an id, so a stale table cannot make it overwrite one. A new rule fetches the settings and adds itself to the rules stored there, so it neither replaces a rule of the same id nor drops one made elsewhere. Every other rule action (save, pause or resume, move, delete, from the table's menu or the rule's page) goes through `changeRules`, which fetches the settings and applies the one change to the rules stored there, by the rule's id: a move swaps the rule with its neighbour in the stored order (`moveRule`). When the rule has gone meanwhile, a save puts it back at the end, a delete does nothing, and pause, resume and move say "This rule no longer exists." and change nothing; each of these also shows the page the stored settings. Two controls moved here from Settings. The default template's row menu (in the Templates table) has "Stop using as default" (`clearDefault`) in place of "Make default": its armed label is "Press again to stop", short enough not to be cut off in the 240 px menu, and a `{ note }` line under it, shown armed or not, says that days no rule takes will then run nothing. When `settings.default_template_id` is null, a quiet warning line (`.help.no-default`, with an alert icon) under the Templates table says so, with zero rules or with some, until a default is set. The only control in the Rules section is the time field under the rules table, "Rules may take today until" (`CutoffInput`): it saves `rule_scan_until` when it loses focus or Enter is pressed, with a new value, and a ref holding the value on its way keeps Enter followed by blur from saving twice. Each fetches the settings as stored now, changes that one field and writes them back (as "Make default" does), then reloads or takes the server's answer, so neither writes the page's older copy of the rules.

**The template editor** draws the template's day as a slate (`components/TemplateSlate.tsx`): an hour gutter (00:00 to 24:00) and a `DayColumn` at 40 px an hour, in a card that scrolls with the page, with a panel beside it for the picked chapter (below it under 900 px, `.slate-cols`; beside it the panel is sticky). The slate is fed by the server, not worked out in the page: `POST api/templates/preview` with the draft sent through `withPlaces` (`day: null`, today), at once on opening and again 250 ms after the draft's chapters last changed. Each request is numbered and an answer to any but the latest is dropped; while a request fails the last drawing stays and a quiet line under the slate says "The drawing could not be refreshed." With no drawing yet, an empty day is drawn without the "No chapters yet" text. The answer becomes a `DayView` (`dayOf`): no auto mode, no events, no plan, not detached, and, when the first chapter that runs starts after 00:00, a `carry_over` named "Carried over from the day before" up to that start, drawn greyed (a later step puts the default there). One view is made per answer (`useMemo`), because `DayColumn` keeps a dropped chapter where it was let go until a new view arrives. A use switched off is not drawn; it is listed under the slate ("Off in this template: Breakfast (07:30)") as chips that pick it. A press on a block, or Enter or Space on it (the slate passes `keyboard`), picks it (`DayColumn`'s `currentId` outlines it) and the panel shows `PlaceEditor` with a heading (swatch and name), "used in N templates" after the Edit chapter link (`PlaceEditor`'s `aside`; `chapterUses` over the stored templates with this one as drafted), and "Remove from template" (`Confirm`). Dragging a block's top edge sets a clock start, snapped as in the Planner; only clock starts have the grip, and the drop is applied only when the draft's start is still a clock start (the drawing can be a moment behind). "Add chapter" under the slate (`DropMenu`) and a right-click anywhere on the slate (`ContextMenu`, "Add a chapter at 15:30") list the shared chapters by name; a pick adds a use (its id is chosen with `freshId` against the chapters as the update applies) with a clock start at that time (12:00 from the button) at the end of `chapters` (the stored order is the order they were added; nothing reorders them), picks it, and on a narrow screen scrolls the panel into view (so does a press on a block). That list can be longer than the menu: `ContextMenu` closes on a scroll of the page but not on a scroll inside itself, and a menu's rows never shrink (`.menu > *`), so the last items are reached by scrolling it. The last item, "New chapter…", asks for a name in a `Dialog`, then saves a new shared chapter as the Chapters page does (`freshId` against the list fetched just then, `blankChapter`, `PUT api/chapters/{id}`), puts it in the editor's list and adds a use of it. A use removed, or gone after a Discard, is no longer picked. Save sends `withPlaces(template)` and then reloads `api/chapters`. "Edit chapter" is a plain link, so with unsaved edits the router's blocker asks first.

**The Chapters page** (`pages/Chapters.tsx`) loads the shared chapters, scenes and templates together; the templates may fail on their own, and "Used in" then reads Unknown and the server's refusal decides a delete. The table's Used in cell is `describeChapterUse(chapterUses(id, templates))` (`chapterUse.ts`). A chapter's page edits it with `ChapterEditor` on a draft, with `useUnsavedGuard`, lists the templates that use it with each use's start, and greys out Delete with `whyChapterKept` while any does. "New chapter" and Duplicate fetch the stored list first and pick an id none of it has (`freshId`), so a stale table cannot make them overwrite one; a new chapter is `blankChapter` (one empty look, 20 minute fade). A save reaches every template that uses the chapter. `chapterUse.ts` also holds the helpers the template editor and the Planner share: `useOf(def)` (what a use carries from its chapter: the shared fields and `ref`, so a draft shows the chapter before it is saved), `placeOf` and `withPlaces` (what is sent: each use as its place only, `{id, ref, enabled, start, hold}`; a chapter with no `ref` goes whole) and `byName`. `components/PlaceEditor.tsx` edits one use, in a template and in a day of the Planner: which chapter, its start, its hold, on or off, a summary and the Edit chapter link.

**The Settings page** (`pages/Settings.tsx`, with `settingsSave.ts`) is six tabs chosen by the route: `#/settings` is General, then `auto`, `away`, `light`, `sensors` and `system` after `settings/`. `SETTINGS_TABS` lists them in order with their paths and labels, and `tabFromPath` turns the `path` that `App.tsx` passes into a tab; a path that names no tab gives General. One draft (`s`) and the settings as loaded (`orig`) live in `SettingsPage`, above the tabs, so a change of tab (a change of route) keeps the edits; the tab's body is picked by `tab`, and the page is keyed by its route so each tab opens at the top and its `Disclosure` opens closed. The strip is a `Segmented` passed to `Page` as `sub`, and CSS lines it up with the body's centred column (`.content-sub > *`) and lets it scroll sideways on a narrow screen; a layout effect brings the chosen tab into view (it runs when the route changes and when the set of dotted tabs does, since a dot widens a tab), and, when the change came from a press on the strip (a ref set by the press), puts focus back on the chosen tab, because the keyed `Page` remounts the strip and focus would drop to the body; a direct load does not take focus. `changedTabs(loaded, draft)` says which tabs hold an unsaved edit, by the `TAB_OF` table from each `Settings` key to a tab (a new `Settings` key must be added there, or its tab shows no dot; the weather entity, inside `sky`, counts for System and the rest of `sky` for Light levels); the strip shows a dot for each. `TAB_OF` is typed `Record<Exclude<keyof Settings, NotShown>, SettingsTab>`, so a new `Settings` key with no tab fails `npm run typecheck`. The dot is `UnsavedDot` in `components/ui.tsx` (the `title` and visually hidden text "unsaved changes", class `.sr-only`). The guard is `useUnsavedGuard(dirty, "Settings", within)`, with `within` letting any route under `settings` through, so a tab change does not ask but every other way out does; Starter configurations' Add missing and Replace go through `guard.ask`, since an import reloads the page. `Disclosure` ("Fine tuning" on General and on Light levels) is a new component and not `Fold`: `Fold` is a card that its caller opens and closes, `Disclosure` keeps its own state, and takes `dot` to show the same dot on its head. Settings passes it from `foldChanged(tab, loaded, draft)`, which checks the fields listed in `FINE_FIELDS` in `settingsSave.ts` (two lists, General's two and Light levels' seven sky fields); the JSX fold carries a comment pointing at them. A new light level or away period that is started but not added is held in its own component and is not kept on a tab change.

`settingsToSave(loaded, draft, stored)` builds what Save sends. Settings is not the only writer of the settings document (Templates writes the rules, the default and the cut-off; a chapter's light levels pop-up writes `sky.levels`; another device may write anything), and a save that sent back the page's whole copy would undo those. So Save fetches the settings as stored now and lays on top only what the draft changed against `orig`: each top-level field, and inside `sky` and `away` each field one level down, so the lux sensor changed here does not send back the light levels. A list (`sky.levels`, `away.timeouts`, `sensor_groups`, `calendars`, `auto_schedule`) is one unit: changed here, it is sent whole. It never sends the page's own copy of `rules`, `default_template_id` or `rule_scan_until`: the body starts from the stored settings, so those three go back as just fetched. The levels and the quiet-time rows are tidied (levels in order, rows by start) only when they were changed here. The fetch and the write are two requests, so a change that lands between them can still be lost; the server was not changed. A save that the page's own checks refuse (`timeoutsProblem`, `levelsInOrder`) names its tab in the message and navigates to it. After a save the draft and `orig` are both the server's answer. Away periods are kept apart from the settings and save at once, as before.

**The Scenes page** (`pages/Scenes.tsx`) loads scenes, lamp scenes and templates together. The templates request may fail on its own without failing the page: Used by then shows "Unknown" (with a tooltip), and the server's refusal decides a delete; after a refused delete the page reloads, so the row shows what uses the scene. `sceneUse.ts` holds `sceneUses` (which templates use a scene, and through which chapters and looks, or as the off scene) and `describeSceneUse` (the cell's words). `whySceneKept` words why a scene in use cannot be deleted, for both the row menu and the editor. `sceneUses` must stay in step with `delete_scene` in `api/routes.py`: a look of a chapter counts whether or not the chapter is enabled, and an off scene whether or not presence is enabled. `components/SceneEditor.tsx` is the scene's editor on its page, with `useUnsavedGuard`, and `components/SceneInspect.tsx` the read-only Inspect pop-up. The page also loads the settings, only so that Inspect can word each chapter's start (`describeStart`, with the sensor groups' names); that request may fail on its own too, and a sensor start is then worded by its entity id. The page hands the editor `uses` (the result of `sceneUses` for the scene, or `null` when the templates could not be loaded), and the editor greys out Delete with `whySceneKept` while there are any. A save, and a test of a draft with edits (it saves first), set the draft to what the server stored, so the guard does not see the server's defaults as unsaved edits. A new scene fetches the current list before it picks an id, so a stale table cannot make it overwrite one. Every `<Page>` is keyed by the route's path, as on Templates.

**The Lamps page** (`pages/Lamps.tsx`) loads lamp groups, lamp scenes and Cadence scenes together. The Cadence scenes request may fail on its own without failing the page: Used by then shows "Unknown" (with a tooltip), and the server's refusal decides a delete; after a refused delete the page reloads. `lampUse.ts` holds `lampSceneUsers` (the Cadence scenes that list a lamp scene), `lampScenesHolding` (the lamp scenes that hold a level for a lamp of a group) and the words for the cells and notes. `lampSceneUsers` must stay in step with `Engine.delete_lamp_scene` (the refusal that `delete_lamp_scene` in `api/lamps.py` answers with a 409). The editors are `components/LampSceneEditor.tsx` and `components/LampGroupEditor.tsx`, each on a page of its own and each with `useUnsavedGuard`; `components/LampSceneInspect.tsx` is the read-only Inspect pop-up, and the pop-up closes when the route changes. The lamp scene editor holds its own draft of the scene, saves it through the review (`LampReview`) unless only the name, description or colour changed, and polls `lampsApi.live()` every 2 seconds only while it is mounted; an answer older than one already shown, or one that arrives after it has gone, is dropped. Try it and Duplicate in the row menu fetch the stored lamp scene first and act on that, not the table's copy (if it has gone, a message and a reload). A new lamp scene or group fetches the current list before it picks an id, so a stale table cannot make it overwrite one. A new lamp scene is saved at once (`createScene` puts it, then navigates to its page), so it is also written to Home Assistant at once. Every `<Page>` is keyed by the route's path, as on Templates.

**The chapter editor** (`components/ChapterEditor.tsx`, used by Templates and by a day in the Planner) shows a chapter's music and its looks as two decision lists: "If" lines for music choices and for looks with conditions, then "Default". A chapter with one look and no music choices shows neither tag. `components/ChapterMusic.tsx` holds the music list and its pop-up editors; the same pop-up edits the chapter's own music and a choice's. `ChapterFlow` is the read-only "Show as a flow" picture. `components/SkyLevels.tsx` holds the light level editor that Settings shows, and `SkyLevelsDialog`, the same editor as a pop-up for anywhere a level is picked (the chapter editor opens it). The pop-up reads the settings when it opens and writes the levels and their two times onto the settings as they are when it saves; `invalidateSensorGroups` then hands the new levels to every open `useSkyLevels`. `Dialog` renders into `document.body` through a portal, so a pop-up opened from inside a pane or another pop-up is not clipped by it.

**The Planner** (`pages/Planner.tsx`) draws a week of `DayColumn`s (`components/DayColumn.tsx`) and opens one day at a time in `DayPane`, a slide-over pane. It loads the templates, the settings (only for the default template's id, `defaultId`) and the shared chapters (`GET api/chapters`) together, and loads all three again with the day after every change made from the pane (`onSaved`, which returns a promise) or from the grid (`editOwn`), so a template deleted or made the default elsewhere shows once a pick has been refused, and a chapter that a save made shared (a day kept from before chapters were shared) can be picked.

- **The pane leads with the template.** Its first section, "Template for this day", is `DayTemplateList` (`components/DayTemplate.tsx`): every template, the default first and then by name, the day's marked with how it was decided (`howDecided`, the words that were `runsHelp` in the pane), and "Back to automatic" only when `template_kind` is `custom`. The list only draws and reports a pick (`onPick(templateId | null)`); `busy` holds the id on its way (`AUTOMATIC`, the empty string, for Back to automatic), which spins that row and disables every row. On a detached day every row is a `Confirm`, since a pick replaces the day's own chapters (`replace_own`). The marked row can still be pressed: on a day set by a rule or the default, that makes the template the day's choice. The away, conflict, pending-rule and "Decided … by" lines stay in this section; the last now reads `view.plan`, not the draft.
- **A pick saves at once.** `DayPane.pick` sends `planApi.setTemplate` (`api.ts`, `POST api/plans/{day}/template`) for any day but today, toasts the engine's answer word for word, then `picked()` reloads the day and the list. A ref (`picking`) keeps a second pick out while one is on its way, a pick is ignored while Save day is saving, and Save day is disabled while a pick is busy, so the two cannot cross.
- **Today asks first.** "Today" is the live status's date at the moment of the press (`statusDate`, falling back to `todayISO()`), so a pane left open past midnight does not ask for yesterday. For a template, the pane fetches `planApi.outlook()` afresh (`GET api/template-outlook`) and opens `SwitchTodayDialog` with that template's entry, or `null` if the fetch failed; Back to automatic opens it with no outlook. The pop-up offers Now (`fade_minutes: 0`), Fade over N minutes (2, 5, 10 or 20, starting on 5) and From the next chapter (`when: "next_chapter"`, naming no chapter: the answer does), with Keep music as is (`music: "keep"`). With `occupied_only` it says the lights come on only when someone is there; on a detached day it says today's own chapters are replaced and sends `replace_own`. When `auto_now` is false it shows a notice in place of the choices ("auto mode is off until `auto_at`") and one button, Set for today, which sends only the template. The pop-up sends the switch itself (it takes `date`) and hands the answer to `onDone`; a refusal is toasted and the pop-up closes. The pick stays busy, rows locked and Save day off, until the pop-up is done or closed. A close is ignored while a send is in flight and within `SETTLE_MS` of opening, so the second press of a double-click on the row cannot close it from the backdrop.
- **The draft survives a pick.** When a new `view` arrives the pane's draft takes the stored plan, but keeps `auto`, `auto_windows` and `notes` wherever they differed from the stored plan before the change (a ref holds that plan). Other unsaved edits, such as a detached day's chapter edits or its "run only when occupied" switch, are replaced. Save day sends `template_id` as stored (`view.plan?.template_id`), never the draft's, so it cannot put back an older template.
- **Refining comes second.** The Chapters head (with Customise or Reset), the "Run only when occupied" switch of a detached day, the chapter list, the add-chapter tile and the hints sit in a `Disclosure`, "Refine this day's times and chapters", at the foot of the pane's body. It opens with `defaultOpen` when the day is detached or the pane was opened from a chapter (`focusChapter`). Closing it unmounts the chapter editors but loses nothing: every edit is in `plan` as it is typed, and the open chapter in `openCh`. There is no unsaved dot on its head yet. The first edit to a day on the grid detaches it: the template's chapters are copied onto the date, and the edit is made to the copy. In the pane, Customise does the same.
- **A date's own arrangement is made of chapters from the list.** A detached day's own chapters (it "has its own chapters", as the pane and the grid still say) are uses of the shared chapters, as a template's are: nothing in the Planner makes a chapter. The grid's right-click menu has "Add chapter here", whose chips are the shared chapters by name (`byName`); a pick detaches the day if needed (`editOwn`) and adds a use from the clicked time (`useAt`: `useOf(def)`, an id from `freshId(current, Date.now(), "own_")`, on, a clock start). "Duplicate here" adds another use of the same chapter (`dupPlace`: the same `ref`, a new id, the clicked time, the source's on/off and hold); it is offered only for a chapter with a `ref`. The pane's "+ Chapter" tile is a `DropMenu` of the same list, with swatches, and adds a use at 12:00 (`ADD_AT`) and opens it. With an empty list both menus show "No chapters yet", greyed, and "Chapters…", which goes to `#/chapters`; before the list loads the grid's item and the tile are greyed. Each own chapter's fold shows the force-look chips and `PlaceEditor` with `where="day"`, whose on/off reads "On this day". Picking another chapter in its Chapter select drops a look forced for that use (`withoutForcedLook`: the `variant_key` of its `chapter_overrides` entry; a moved start or on/off in the entry stays), since the new chapter's looks have other keys. A chapter in a day's list with no `ref` (a date kept from before chapters were shared) still shows, with `PlaceEditor`'s form for it (no Chapter select, no Edit chapter link); the next save makes it a shared chapter (`promote`, server side). Every `api.put` of a plan goes through `withPlaces`, so only places are sent.
- **Unsaved edits ask before the Planner is left.** `DayPane` calls `useUnsavedGuard(dirty, fmtDay(view.date))` and renders `guard.dialog`, as the editors do, so any change of route that leaves the Planner ("Edit chapter", "Chapters…", the browser's back button; the side menu lies under the pane's backdrop, so a press there closes the pane first) asks "Discard the changes to Fri, Dec 25?" while the draft differs from the stored plan. The pane is not a route: closing it (Escape, the close button, a press outside) does not ask and loses the draft, as before, and once it is closed the guard is gone. Nothing in the pane navigates after a save, so it never needs `guard.leave`; after Save day the reloaded view matches the draft and nothing is asked. While the question is open, Escape closes the question, not the pane (it is a `.dlg-layer`).
- **Escape.** The pane closes on Escape unless a `.dlg-layer` is open. Its listener is registered in the capture phase, so it runs before a pop-up's own listener; in the bubble phase it often ran second, after the pop-up had already closed, and closed the pane as well.
- **What a column draws besides the blocks** (`DayColumn`, for every caller, so the template slate too). A chapter that waits for its condition (`pending_condition`, with a `latest`) gets a hatched band inside the top of its block from its earliest time to its latest, or to the foot of the day when the latest is the next date; its title reads "Starts between 21:00 and 01:00, when its condition comes". A chapter with a `hold` gets a hatched tail in its colour from where the next chapter that runs starts to the hold's hard end (the foot of the day when that is not after the chapter's start, which means the next morning, or when there is none), with "can hold until 23:55" (or "can hold") at its foot. The tail lies over the blocks after it (`z-index` 2, under the sheet) and is faint by its colours, not its opacity, so the label stays legible; it has `pointer-events: none`, so a click or a right-click goes to the block under it. Nothing is drawn when the hold ends before the next chapter starts. It replaces the old `holdmark` stripe. The drag grips sit over the name row (`z-index: 1`), so a short block's top edge can still be dragged. With `keyboard` set each block drawn is also a button for the keyboard: `role="button"`, a tab stop, an `aria-label` of its name and start, and Enter or Space calls `onChapter` (Space does not scroll the page); the grips stay pointer-only. The template slate sets it; the Planner does not, so Tab does not stop on its week of blocks. A `carry_over` with no `chapter_id` (the slate's) has its name alone as its title.
- **The sheet.** A day that follows its template is drawn behind a sheet (`DayColumn`'s `sheet` prop: `label`, `onToggle`, `onOpen`). A double-click or double-tap on it (`doubleTapHandlers`) shows the chapters on the grid; a single click opens the pane, but only after `DOUBLE_TAP_MS` (350 ms, the window `doubleTapHandlers` uses, repeated as a constant) with no second press, so a double-click opens nothing. A double-click slower than that opens the pane, and its second click lands on the pane's backdrop and closes it. On touch the double tap is seen on the second tap's pointer-up and lifts the sheet before that tap's click arrives, so clicks on the sheet and on a chapter within 600 ms of the sheet lifting are ignored.

## 15. Dashboard cards

The cards live in their own repository (`github.com/BWilky/cadence-card`). They are plain JavaScript files loaded as Home Assistant dashboard resources:

| File | Card | For |
|---|---|---|
| `cadence-card.js` | `custom:cadence-card` | A tile that opens a sheet with Now, Today, Away. |
| `station-cadence-view.js` | `custom:station-cadence-view` | The phone view: the day's timeline, a template picker, Away. |
| `station-cadence-tablet.js` | `custom:station-cadence-tablet` and its toggle tile | The wall-tablet layout. |

They read `sensor.cadence_status` and send commands through `script.cadence_command` (or by firing the event, for admins). They show the answer from `last_command`.

What 0.19.0 adds is for the phone view's next version (1.13.0), which is not released yet: a "Coming days" list read from `sensor.cadence_days`, which gives a coming day a template with the `template` command and its `date`; and, on today's "how to switch" sheet, notices drawn from the `occupied_only`, `auto_now` and `auto_at` keys of each `templates` entry. The card versions out now read neither. The id of the days entity is meant to follow the status entity's (`sensor.cadence_status` to `sensor.cadence_days`), and a card that finds no such entity (Cadence before 0.19.0) is meant to work as before.

One exception: when the status entity is missing and the user is an admin, `cadence-card.js` reaches the add-on's own REST API through an ingress session (`api/status`, `api/days`, `api/settings`, and the Away and engine endpoints).

So three things in this repository are a contract with code that is not in it: the attributes of `sensor.cadence_status` (the three keys of each `templates` entry among them), the entity id and attributes of `sensor.cadence_days`, and those REST endpoints. The answers of the `template` command are shown to people as they come, so their words are part of what the cards show, though no card parses them.

## 16. What survives a restart

| Survives | How |
|---|---|
| The look that is on, so it is not sent again. | `applied` |
| A manual hold. | `hold` |
| The latest change by hand, for the Now page. | `hand` |
| The building's time zone and position, so the first tick reads the building's clock. | `place` |
| Conditional starts and hold releases. | `triggered`, `released` |
| Empty / in use / fading off, with the fade-off's snapshot. | `presence` |
| Where the away period stands. | `away` |
| A lamp fade: it carries on from where the clock says it should be. | `lamps` |
| The lamps left alone until the night ends, with the target the look had for each, and the night. The lamps changed by hand stay marked with them. | `lamps` (`left`, `night`, `by_hand`) |
| The light level and the sun's lead. The sensor is followed again once its new readings cover `smooth_minutes`. | `sky` |
| Today's journal. | `runtime/journal` |
| When each template last ran. | `runtime/template_runs` |

| Lost | What happens |
|---|---|
| Lutron fades. | Forgotten. The lights stay where the fade left them until the next look. |
| Music volume fades. | Ended where they were. |
| Keypad LED expectations (`expected_leds`). | Set again at the next apply. |
| Where each left-alone lamp was last seen (`_seen`), and what a press last sent each left-alone lamp, and when (`_pressed`). | Seen again from Home Assistant's states at the reconnect (`resume`). With nothing seen, a left-alone lamp found changed or coming back is marked; a marked lamp a preview had sent to can be freed again by being put back where Cadence had it; a lamp a press marked by hand until the next look is marked by any change of its level, the press's own late report included. |
| The keypad LEDs of the look that is on (`active_leds`). | Lost, taken up again at the first connected tick: the lit LEDs of the look in `applied`, from their states (below). |
| The look's lights (`_look_lights`), and a change by hand still being judged. | The lights are asked for again when the look is watched again (below), or by the next judging. A hold the change began keeps the look's words. |
| A change waiting to be put back, and the counts of restores for the limits. | Dropped: nothing is sent for it after the restart (8.9). |
| The motion memory. | Read again from the sensor's last change. |
| The coming days (`sensor.cadence_days`). | Worked out again on the first tick and posted once Home Assistant has connected. |

The first tick after a start runs before Home Assistant has connected. It sends nothing (`can_apply` needs the connection), and the sky tracker is not fed. It does step what the engine remembers (a manual hold, conditional starts, chapter holds, Away), so its clock has to be the building's: that is what the saved `place` is for. Before 0.15.1 that tick read the clock in UTC, saw another chapter or another day, and released a manual hold. On a first start, or the first start after an upgrade from 0.15.0 or earlier, nothing is saved and the clock is UTC until the connection; a chapter boundary does not release a hold on that tick (`self._place is None`).

**The look that is on is watched again** (`_watch_the_look_on`, since 0.21.0). `active_leds` lives in memory and starts empty, and `_check_led` reads the look's own LED going off as a change by hand only for an LED in it; before, a light switched off just after a restart or an update went unnoticed until the next look was sent (a missed hold, and on a chapter that puts its lights back, nothing put back). Now, once per start (`_look_unwatched`), the tick takes it up again after step 15, only on a tick that was connected to Home Assistant when it began (an earlier one has no states and may read the clock wrong; one that connects part-way leaves it to the next). The `applied` record must be a look really sent (not `noted`, not `deferred`) for the day and chapter the tick runs now, and, on a chapter that changes look while it runs (`reevaluate`), for the variant it picks now; on one that does not, the recorded look stays on all chapter (step 15 never sends another, and a timed hold's fade back goes to it too), so its variant is not compared. When it is not, nothing is taken and the watch ends. When it is, and every LED of the links of its Cadence Scenes has a known state, the LEDs Home Assistant reports on are added to `active_leds`, the look's lights are asked for in a spawned task as `apply` asks (`_learn_look_lights_soon`), and the watch ends. While any of those LEDs reads unknown or unavailable (the Lutron integration still loading after the host restarts), nothing is taken and the next tick tries again. Anything that sends the LEDs ends the watch at once (`_expect_leds`: a look applied by the tick or by hand, a restore, a fade-off), since it sets them for what is on then. Nothing is sent, no hold begins and nothing is written to Activity. An LED that is off is not taken: the look is not whole there, and nothing is judged about what happened while Cadence was stopped (a light switched off afterwards is noticed only once the next look is sent, as before). Still not watched until the next look: a look already changed before the restart (its LED off), and the old look still on while a template change waits for the next chapter (the record is `deferred`; without a restart its LEDs would still be in `active_leds`). A reconnect takes nothing again: `active_leds` is still in memory then. A hold in force across the restart stays as it is (a change during it is not judged); the LEDs are taken all the same. The conditions under which `_check_led` judges nothing are unchanged, so a taken LED going off can begin a hold or a restore only where one could after an apply.

## 17. Rules the code keeps

These hold across the engine. Keep them when you add to it.

- **The lamps never stop the lights.** Every call into the lamp runner from the tick or from `apply` is wrapped so that a failure is logged and the keypad scenes still go out. That includes reading the lamp groups on the look's path (`_watch`), and the runner's own `resume`, whose look for left-alone lamps changed meanwhile cannot stop the fade carrying on.
- **The journal never stops the lights.** `_event` and the journal steps in the tick swallow their errors.
- **Publishing never breaks a tick.**
- **A tick that fails is logged and the loop carries on.**
- **Dry run is honoured in one place per sender**: `Executor.call_error` for scenes, music and extra calls, and the lamp runner's burst and fade.
- **Only the tick applies the schedule.** Anything that wants the building to change (a template change, Away, a pickup) sets up state and lets the tick carry it out, so holds, presence and Away always agree.
- **A storyline that fails does not stop another.** The site ticks each engine in its own `try`, and builds each one apart from the rest.
- **An engine reads and writes its own documents only through its store view**, so it does not change another storyline's documents by mistake. It looks at the whole site only where it means to: the list of storylines (`storyline_ids`), to route and answer commands, and its own `storyline` document, to name itself; `_mirror_all`, which reads every storyline's lamp scenes and lamp groups; and `_mirror_one`, which checks whether another storyline holds a lamp scene's id before it removes that scene's mirror. The site's own kinds, `away` and `storyline`, pass through the view to the plain store, and there is one log for the site (the view adds the storyline's id to each row).
- **An unavailable presence or Away sensor never switches lights off.** It stops a fade-off from starting; it does not count as "nobody here". (The keep-awake sensor is the other way round: unavailable counts as nobody, so it can never hold the lights on.)

## 18. Tests

`cadence/backend/tests`, run with pytest (`asyncio_mode = auto`, so an `async def test_…` needs no marker).

```bash
cd cadence/backend
pip install -e ".[dev]"
ruff check . && pytest -q
```

`conftest.py` gives:

- **`FakeHA`**, a stand-in for `HAClient`. `set(entity, state, **attrs)` writes a state; `await fire(...)` writes it, with a `context` (the one given, or a fresh one as for a change no call made), and calls the engine's listener; `emit_event` delivers a bus event (with no context). Each service call gets a context of its own: its id is in the answer and kept in `call_contexts`, and lamps that obey the call carry it. `command` answers the registries from `registry_entities` and `registry_devices`. Every service call is recorded in `calls`; `failing` makes a service refuse. It also fakes the Lutron Scene Fade services, the scene configuration API, calendars and lamps that obey `light.turn_on`.
- **`make_engine(store, fake_ha, tmp_path, connect=True)`**. Calling it again on the same store is a restart. `connect=False` is the moment before Home Assistant answers.
- **Fixtures** `store`, `fake_ha`, `engine` (with the starter seed loaded).

Time is not frozen by a library. A test sets `engine.now = lambda: when` and calls `await engine.tick()`. Code that reads `time.time()` directly (LED grace times, the motion memory, lamp fades) is not moved by that.

Tests by area: `test_engine`, `test_schedule`, `test_rules`, `test_presence`, `test_away`, `test_sky*`, `test_lamps_*`, `test_lutron_fade`, `test_journal`, `test_activity`, `test_publish`, `test_template_command*`, `test_ha_client`, `test_ha_scenes`, `test_music_failed`, `test_template_runs` (the engine's record of runs and `GET /template-runs`), `test_chapter_music` (chapter music, music choices and the move out of scenes), `test_chapter_pace` (a chapter's own sky timing), `test_old_documents` (data saved by an earlier version still loads), `test_storyline_store` (one storyline's view of the store, and which `storyline` documents are used), `test_storylines` (two engines side by side: their looks, keypads, lamps, entities, commands and mirrored lamp scenes), `test_site` (building, ticking and stopping the engines), `test_storylines_api` (the `storyline` query parameter and the 409 for another storyline's id), `test_template_outlook` (`occupied_only`, `auto_now` and `auto_at`, and `GET /template-outlook`), `test_template_route` (`POST /plans/{day}/template`: another day, today with each `when`, clearing, refusals, a storyline, `last_command` left alone), `test_hands` (where a change came from: each rule of `HandWatch.judge`, the words, and the engine feeding the watch), `test_days_entity` (`sensor.cadence_days`: its entries against rules, chosen days, own chapters, away periods and `pending`; calendar rules four weeks out; when it is worked out and posted; the size limit; two storylines; a failure that does not stop the tick). "The sensors decide" and the answers of a switch are in `test_template_command*`; a switch that waits (templates sharing chapter ids, the three ways to `quiet`, someone seen afterwards, a restart in between) in `test_template_waits`. API tests build a bare FastAPI app with the routers and no auth gate.

The front end has no tests. `npm run typecheck` and `npm run build` are the checks.

## 19. Build and release

- The version is in two places: `cadence/config.yaml` and `cadence/backend/pyproject.toml`. Bump both and add a `CHANGELOG.md` entry.
- Pushing `main` runs `.github/workflows/build.yml`: ruff, pytest, the front end's type-check and build, then images for `aarch64` and `amd64` pushed to GHCR.
- The `image:` line in `config.yaml` is commented out, so the Supervisor builds the add-on on the Home Assistant host from the `Dockerfile` (a node stage builds the UI; a `python:3.12-slim` stage runs the backend).
- Home Assistant offers the update when the version in `config.yaml` changes.

## 20. Before you change something

| If you change | Also |
|---|---|
| Any feature or fix | Read the sections of `EDGE_CASES.md` it touches first, and add an entry for any new scenario a review or the building finds, with the test that guards it. |
| The shape of `Settings` | Add a step to `migrate.py` and raise `CURRENT` (safe to run twice, never raises). Change the default of `Settings.schema_version`, the seeds, `types.ts`, and `DOCS.md`. A migration that touches a field in `STORYLINE_FIELDS` must also reach the `storyline` documents, which hold those fields for every storyline but `main`. A new `Settings` field is the site's, shared by every storyline, unless it is added to `STORYLINE_FIELDS`. |
| What a lamp can be (`light.`, `switch.`, a Lutron zone) | `LampGroup._v_entities`, `lamps.caps_for` (every place that asks what a lamp can do: never `caps_of` with no entity id), `LampRunner._batches`/`_call` (one service per domain), `HASceneSync.scene_config`, `Engine._on_state` (the lamp prefixes), `Engine._watch` (the hand watch drops every switch it was not given), `lamps_live` and `lamp_diff`, and the checks in `save_lamp_group` (one group per lamp for the whole site; a switch that is a scene link's `led_entity` is refused). On the front end: `EntityPicker`'s `domains`, `LampRow`'s `dimmable`, the level words (`levelText` says on or off for a switch), `types.ts`. A new domain also needs `FakeHA` to answer its service, and `DOCS.md` and `CHANGELOG.md`. |
| Any model in `models.py` | `frontend/src/types.ts`. A stored document of the old shape must still load: give new fields defaults. A removed field needs no migration (unknown keys are ignored on load and dropped at the next save); add a case to `tests/test_old_documents.py`. |
| What the engine must remember | Add it to `_persist_runtime` and load it in `Engine.__init__`. |
| The attributes of `sensor.cadence_status` | The cards read them. Do not rename or remove one without a card release; that includes the `occupied_only`, `auto_now` and `auto_at` keys of each `templates` entry, which the phone view's next version reads. Publish nothing that changes every tick. Keep the size under the limit. |
| `sensor.cadence_days`: its id, its state or the keys of a `days` entry | The phone view's next version reads them (section 15). Do not rename or remove one without a card release. Keep `kind` in the words `_decide` uses and `template_kind` publishes. Keep it out of `sensor.cadence_status`, which is rewritten at every chapter and look change. |
| How a day's template is decided (`_decide`, rules, plans, the default) | `_coming_days` predicts 28 days with it, at most once a minute: keep it fast, and keep it free of writes and of live sensor reads for days other than today. |
| A new way to write a plan, a template or the settings | Call `Engine.days_stale()` beside it (an engine method that saves, or the route that writes the store), or `sensor.cadence_days` shows the change up to a minute late. A test that ticks twice at the same moment shows it (`test_days_entity`). |
| What the `template` command or `POST /plans/{day}/template` does | Both are `Engine.swap_template`; change it there, never in one caller. The route must not go through `handle_command` (it would overwrite the cards' `last_command`). A new outcome set by the tick needs its words in `swap_template`'s tail table, or the answer says nothing about it. |
| How a switch into a day that runs only when occupied behaves (`swap_waits` in `Engine.tick`) | `swap_waits` must be worked out before `_presence_hold_pending` is consumed a few lines below it. Each row of 8.10's table has a test in `test_template_command*` or `test_template_waits`; keep `DOCS.md` (*Changing today's template*) and its table in step. |
| `_auto_state` or what decides auto mode | Keep the deciding in `_auto_decision`, which writes nothing: `template_outlook` asks it about every template on every publish. `auto_at` repeats part of the logic (the day's mode, `auto_source`), so a new auto source needs a look there too. |
| The Planner's day pane | `DayTemplateList` only draws and reports; `DayPane` decides what a pick does. Save day must keep sending `template_id` as stored. A field that should survive a pick must be added to the draft merge in `DayPane`'s `view` effect. A pop-up opened over the pane should be a `Dialog`: the pane's capture-phase Escape listener stays open while a `.dlg-layer` is on the page. Today's "is it today" test reads the live status's date at the press, not when the pane opened. A day's own chapters are uses of the shared list: an add or a duplicate must add a use (a `ref`), never a whole chapter, every plan sent must go through `withPlaces`, and a chapter with no `ref` must still open and save. Swapping a use's chapter must drop a look forced for it. The pane's unsaved guard covers only leaving the Planner; closing the pane must not ask (it is not a route), and a new way out of the pane that follows a save should call `guard.leave`. |
| `/api/status`, `/api/days`, `/api/settings`, the Away and engine endpoints | `cadence-card.js` calls them in its admin fallback. |
| `EngineStatus` | `types.ts`, the pages that read it, and `publish.build_entities` if the cards should see it. |
| A new thing that sends to the building | Send it from the tick or from `apply`, honour dry run, and make sure a manual hold, an empty building and an away period all stop it. Send it through the executor, so the hand watch knows the call as Cadence's (8.9); one sent on someone's press in the app goes inside `Executor.deliberate()`. |
| What a restore sends | `_restore_look` only; it must stay free of extra actions, music and journal entries, and anything new a look sends must be considered for it. |
| A new state listener | It runs in the WebSocket reader. Do not await a Home Assistant reply there; spawn a task. `_check_led` and `_hand_changed` are such: the hold on a hand change begins there, and the waiting and judging run in `_judge_hand_change`. |
| What a chapter's music is or when it runs | `ChapterMusic.actions`, `Engine._start_music` and `_enrich_music` must agree: the timeline shows what `_start_music` would run. Keep `ref` stable, since refused actions are remembered by it. |
| Something keyed by a chapter | Use `Engine._ck`, so the Away template's chapters keep their own keys. |
| The light levels | Refer to a level by its key, never its position. |
| Something a second storyline must not share (a stored key, an entity id, a listener's reaction) | Give it the storyline in its key or id (see `storylines.py` and `publish.entity_ids`), act only on your own storyline's events, and let only the primary engine do what must happen once. Test it with two storylines. |
| Something that reads chapters out of a stored template or plan | Read through the engine's store view, which joins the shared chapter in; the plain store holds only the place. A new shared field goes in `SHARED_FIELDS`, `ChapterDef`, `types.ts` and the Chapters page. |
| A new page with a list of things | Use `Table` and a page per item with `useUnsavedGuard`, as Templates, Scenes and Lamps do. |
| Behaviour a user can see | `DOCS.md` and `CHANGELOG.md`, in plain words. |

Use `Engine.now()` for anything about the schedule. It is in the building's time zone and it is what the tests replace.

## 21. Known quirks

Found while writing this file, and true of 0.14.0; the six before the last two were found while 0.19.0 was built, and the last two while 0.22.0 was built. None is fixed yet.

- **The reconnect delay to Home Assistant never goes back to 1 second.** It doubles on every drop up to 30 seconds and stays there (`HAClient._run`).
- **`GET /api/status` can run a tick outside the engine's lock**, when no status exists yet.
- **Deleting a Cadence Scene checks templates only.** A detached day's own chapters may still name it. The missing scene is then skipped when the look is applied.
- **Storylines can only be added by writing a `storyline` document.** The app has no page for it yet. The documents are read at start, so a new one needs a restart. One that does not validate, or is stored under a key that is not its id, is not used and is named in the activity log.
- **The Planner does not refresh from the WebSocket.** A day changed from a card or another browser shows after the next fetch.
- **For about two seconds after a first start, the status can name the wrong chapter**, because the clock is UTC until Home Assistant connects. Nothing is sent. A restart reads the saved time zone and is right from the start.
- **The web UI loads its fonts from Google Fonts** (`index.html`).
- **`frontend/package.json` carries its own version number**, which nothing reads.
- **`sensor.cadence_days` can be up to a minute behind after a settings save made through one storyline's engine**, which marks only that engine's list stale, though the settings are shared.
- **A failure building the status entities also keeps `sensor.cadence_days` from being posted on that tick**: `_publish` returns before it adds the days entity.
- **A `when: next_chapter` switch with no chapter left today answers only "from the next chapter".** The new template never takes over visibly today, because tomorrow's first chapter belongs to tomorrow's template, and the answer does not say so.
- **The day's marked template in the Planner can still be pressed.** On a day set by a rule or the default, that pins the template as chosen for the day; for today it re-applies it. The phone card's current row cannot be pressed.
- **One click on a day's sheet opens the pane after 350 ms.** A double-click slower than that opens the pane, and its second click closes it again.
- **A drag released over the dragged chapter's own block opens the pane on that chapter**, because the click that follows the drag goes to the block. This is older than 0.19.0; it was noticed while the sheet's click was added.
- **A look's check still fights a change for up to 18 seconds** (found in 0.22.0). The check at 3, 7 and 15 seconds, and the last look 3 seconds after, send again any lamp not at its level; a change made to a lamp in that time is sent again, left-alone lamps included (`EDGE_CASES.md`, "A left-alone lamp changed while a look's check still waits"). Ending the check early would mark lamps that report their level in steps.
- **`Engine.stop()` cancels the whole site's mirror jobs** (`HASceneSync.tasks`, shared by every engine of a `Site`). That is right only while a site stops all its engines together, as `Site.stop` does; an engine stopped alone would cancel its neighbours' pending writes.

## 22. Further reading

| For | Read |
|---|---|
| What each feature does, in the owner's words | `cadence/DOCS.md` |
| What changed in each version | `cadence/CHANGELOG.md` |
| Scenarios that went wrong, and the rule that stops each | `EDGE_CASES.md` |
| The domain words | The top of `cadence/backend/cadence/models.py` |
| How the status entities are cut down | The top of `engine/publish.py` |
| The light level tracker's rules | The top of `engine/sky.py`, and `tests/test_sky.py` |
| The cards and the command script | The README of `github.com/BWilky/cadence-card` |
| Slow Lutron fades | The README of `github.com/BWilky/lutron_scene_fade` |
