# Edge cases

Things that went wrong, or would have, and the rule that now stops each one. Read the section for the part of
Cadence you are changing before you build, and add an entry when a review or the building finds a new one.

Each entry: **the scenario**, **the catch** (what went wrong or would have), **the rule now**, and the test that
guards it.

## How to use this file

- Before a feature: read the sections it touches and ask whether your change reopens any entry.
- In review: a finding that is a new scenario gets an entry here in the same change as its fix.
- An entry without a guarding test is a debt: say so in the entry.

## What these have in common

Most entries are one of a few mistakes. Check a new feature against each.

1. **A fix with no test that fails without it.** Remove the fix; if nothing goes red, the test guards nothing. A
   later change can also empty a test that was real (see "A tap elsewhere" below). Run the check again whenever a
   rule next to the fix changes. A second example: "only a hold begun by a change by hand is timed" (see "A hold
   that is not a change by hand") was tested on a chapter left at the default, where nothing is timed whatever the
   rule says; removing the rule left every test green. Test a rule where it makes a difference.
2. **A test stand-in that does not send what the real system sends.** Tests passed while the real fade
   integration's step calls broke the feature, because the fake sent none. When a feature depends on what Home
   Assistant or an integration emits, make the fake emit it first.
3. **Something that waits, then sends.** By the time it sends, the chapter, the look, a hold or the building may
   have changed. Take the engine's lock, check again, then send.
4. **A stored shape changed, a reader missed.** List every reader and writer of the document, including checks
   such as "is this scene used", migrations, seeds and the front end's helpers.
5. **A page left open across an update.** It holds the old shape and will save it. Decide what the server does
   with it: accept, convert, or refuse with a reload message. Never silently drop or fork.
6. **A restart at the worst moment.** Before, during and just after each new timer or pending action: what is
   stored, what is lost, what is sent at the first tick. And what lives only in memory: it is empty after every
   start, so whatever reads it must still be right then (see "A change just after a restart").
7. **Guessing who did something.** When Cadence cannot tell, it leans toward leaving the building alone: a hold,
   never a send.
8. **Cadence mistaking its own actions for someone else's**, or someone else's for its own: its sends, its fade's
   steps, another storyline's sends, a restore's own LED change.
9. **An empty building.** Anything new that sends must be stopped by "run only when occupied", an away period,
   auto mode off, a hold and dry run, exactly as a look is.

---

## Upgrades and stored documents

### An upgrade in the middle of a running chapter
- **Scenario:** the add-on updates while a chapter is on, with music playing, a manual hold in force, or a day
  that has its own arrangement.
- **Catch:** a change to how chapters are stored could have made the first tick see "a different chapter" and
  send the look or restart the music.
- **Rule now:** a use keeps its id through the upgrade; the runtime record still names the same chapter.
- **Guarded by:** `tests/test_shared_chapters.py::test_migration_keeps_the_running_chapter`, `::test_the_upgrade_keeps_a_running_chapter_and_its_music`, `::test_the_upgrade_keeps_a_manual_hold`.

### A restart half-way through an upgrade
- **Scenario:** the add-on stops after some documents were rewritten and before others.
- **Rule now:** every migration is safe to run again and ends in the same state as a clean run.
- **Guarded by:** `tests/test_shared_chapters.py::test_an_upgrade_stopped_half_way_ends_as_a_clean_one`, `::test_migration_is_safe_to_run_twice`.

### A page left open from before chapters were shared
- **Scenario:** a browser tab loaded on the old version saves a template after the update.
- **Catch:** its chapters had no link to the shared list, so the save quietly made a renamed copy, and could pin a
  template to content the owner had since changed.
- **Rule now:** a chapter sent whole for a place the stored document holds as a use is refused (409, "reload").
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_page_from_before_the_upgrade_cannot_change_a_look`, `::test_a_page_from_before_the_upgrade_cannot_pin_a_template_to_old_content`, `::test_a_day_page_from_before_the_upgrade_is_told_to_reload`.

### A shared chapter that cannot be read
- **Scenario:** a stored chapter document is malformed.
- **Catch:** every template that used it failed to load, and the engine loads all templates together.
- **Rule now:** it reads as "(missing chapter)", which sends nothing.
- **Guarded by:** `tests/test_shared_chapters.py::test_a_chapter_that_does_not_read_is_missing`.

### Deleting a chapter an old day still uses
- **Scenario:** a chapter used only by a date long past is deleted; later that date is opened and saved.
- **Catch:** the save was refused as "unknown chapter", so the old day could never be saved again.
- **Rule now:** an unknown chapter is refused only when it is new to the document.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_an_old_day_whose_chapter_is_gone_can_still_be_saved`.

### Two chapters that look like a rename of each other
- **Scenario:** the upgrade merges equal chapters, and renames different ones that share a name by adding a
  bracket. An owner's own chapter is called "Coffee Bar (weekend)".
- **Catch:** any name of the form "X (…)" was taken as "X, renamed by an earlier run", so it swallowed a plain
  "Coffee Bar" with the same content.
- **Rule now:** only the forms the upgrade writes count: a number, a date, or a stored template's name.
- **Guarded by:** `tests/test_shared_chapters.py::test_promote_keeps_an_owners_own_bracketed_name_apart`.

### Saving a note on an old day
- **Catch:** any save of a day promoted its written-out chapters into the shared list, filling it with history.
- **Rule now:** days older than the upgrade's window keep the copy they have.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_an_old_day_keeps_its_own_copy_when_saved`, `::test_a_day_inside_the_window_is_still_shared`.

### A migration that never finishes
- **Scenario:** a migration acts while a stored setting has a certain value, and the page that could change that
  setting is removed in the same release.
- **Rule now:** the migration writes the setting back so it acts once.
- **Guarded by:** `tests/test_hold_for.py::test_migration_gives_chapters_the_buildings_minutes` (it checks the setting is written back and a second run changes nothing).

### Two migrations in the wrong order
- **Catch:** the hold-length migration, run after the chapter-sharing one, would have found only new documents
  already holding the default, and lost the building's minutes.
- **Rule now:** it runs first, and reaches chapters still written inside templates and plans.
- **Guarded by:** `tests/test_hold_for.py::test_migration_reaches_chapters_not_yet_shared`.

### A Chapters page left open across the update
- **Scenario:** a Chapters page loaded on 0.20 is still open after the update to 0.21, and a chapter is saved from it.
- **Catch:** the old page sends no `on_hand_change` or `hold_minutes`, so the model filled in "hold" and 60 and
  overwrote the chapter's choice without a word.
- **Rule now:** each of the two not sent keeps what the stored chapter has; a page that sends them changes them.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_page_from_before_the_choice_keeps_it`,
  `::test_a_page_that_sends_the_choice_changes_it`, `::test_a_new_chapter_from_an_old_page_holds`.

### Going back a version
- **Scenario:** 0.19 cannot read templates saved by 0.20.
- **Rule now:** none in code. The changelog says so, and an update is installed with a backup.

## Saving from the app

### Pointing a use at a different chapter
- **Catch:** a helper that protects music from very old pages copied the *previous* chapter's music onto the use,
  which the server then refused as "this page is out of date".
- **Rule now:** that helper passes over any chapter that is a use.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_place_can_change_its_chapter`.

### A list on the page that is older than the server's
- **Scenario:** an action makes the server create something (a chapter), and the page shows it from a list it
  loaded earlier.
- **Catch:** the new chapter showed as "(missing chapter)" and invited a "repair".
- **Rule now:** the list is reloaded after any action that can create.
- **Guarded by:** by hand (the front end has no tests).

### Links inside a pane that is not a route
- **Catch:** the Planner's day pane gained links that leave the page; unsaved edits vanished without a question.
- **Rule now:** the pane uses the unsaved-changes guard for leaving the Planner; closing the pane does not ask.
- **Guarded by:** by hand.

### A drag grip under a text row
- **Catch:** giving text `position: relative` put it above an earlier positioned grip, so short blocks could not
  be dragged, in the Planner as well as the new slate.
- **Rule now:** grips have their own stacking level.
- **Guarded by:** by hand: drag a 30-minute chapter by the middle of its top edge on both pages.

## Holds

### A hold lost at a restart
- **Catch (0.15.0):** the first tick ran before Home Assistant had given the time zone, read the clock as UTC, saw
  "another chapter" and released the hold.
- **Rule now:** the place is stored and read back at start; with none stored, a chapter boundary does not release
  a hold before the connection.
- **Guarded by:** `tests/test_activity.py::test_a_restart_that_ticks_before_home_assistant_connects_keeps_the_day`, `::test_a_restart_keeps_a_manual_hold`, `::test_the_upgrade_from_a_version_that_did_not_save_the_place_keeps_a_manual_hold`. Seen working on a live installation 2026-12-21.

### A timed hold that ends by lighting an empty building
- **Scenario:** on a day that runs only when occupied, a lamp is switched on in the empty building; the hold
  that follows is timed; nobody is ever seen.
- **Catch:** when the minutes ran out, the "fade back to the chapter's look" sent the whole look into the empty
  building. The older guard relied on "the look wanted is the look on", which the fade back bypassed.
- **Rule now:** no fade back when the look was only noted and never sent.
- **Guarded by:** `tests/test_hold_for.py::test_a_lamp_switched_on_in_an_empty_building_gets_no_fade_back`, `::test_a_template_switch_that_waits_with_a_hold_by_hand_gets_no_fade_back`, `::test_a_light_touched_during_the_fade_off_on_the_switchs_tick_gets_no_fade_back`, `::test_nothing_fades_back_into_a_building_fading_off`.

### A restart exactly as a timed hold ends
- **Catch:** the hold was released on a tick that could not send, and no later tick saw anything to do.
- **Rule now:** a timed hold whose time has passed waits for a connected tick.
- **Guarded by:** `tests/test_hold_for.py::test_a_restart_across_the_end_still_fades_back`, `::test_home_assistant_dropping_across_the_end_still_fades_back`.

### A change just after a restart
- **Scenario:** the add-on restarts or is updated with a look on; a moment later someone switches one of its lights
  off at a wall control.
- **Catch:** the list of the look's lit buttons (`active_leds`) lives in memory and starts empty, and only a button in
  it going dark is read as a change, so nothing was noticed until Cadence next sent a look. On 0.20 that was a missed
  hold; with "Put them back" it meant a chapter put nothing back after every update. A first fix then missed two
  cases: on a chapter that does not change look while it runs, conditions that had moved (the sky, motion) made the
  recorded look "not the look wanted", though it is the look on all chapter; and on a host restart the Lutron
  integration can still be loading when Cadence connects, its buttons unavailable, so nothing was taken.
- **Rule now:** once per start, on a tick connected to Home Assistant from its beginning, the lit buttons of the look
  in `applied` are taken as the look's, as if just seen to land, and its lights are asked for: only when the record
  is a look really sent (not only noted, not deferred) for the day and chapter running now, and, on a chapter that
  changes look while it runs, for the look it picks now (one that does not keeps the recorded look). While any of
  its buttons has no known state the next tick tries again; anything that sends the buttons (a look, a restore, a
  fade-off) ends the watch. Nothing is sent, held or said by it. A button already dark is not taken, so a change made
  while Cadence was stopped is not judged; a reconnect takes nothing again; everything that stops a judging still
  does. Still not watched until the next look: a look changed before the restart, and the old look while a template
  change waits for the next chapter.
- **Guarded by:** `tests/test_restart_watch.py` (`::test_after_a_restart_a_light_switched_off_holds`,
  `::test_after_a_restart_a_wall_change_is_put_back`, `::test_an_led_that_is_off_is_not_taken`,
  `::test_a_look_no_longer_wanted_is_not_taken`, `::test_a_chapter_that_changed_while_down_is_applied_as_usual`,
  `::test_a_chapter_that_keeps_its_look_is_watched_whatever_its_conditions_pick_now`,
  `::test_an_led_not_known_yet_is_waited_for`, `::test_a_look_sent_while_waiting_ends_the_wait`,
  `::test_a_tick_that_began_before_the_connection_takes_nothing`, `::test_it_happens_once`,
  `::test_an_empty_building_still_judges_nothing`, `::test_a_hold_across_the_restart_is_kept`, and the rest of the
  file). The check that the record was not only noted or deferred has no test of its own: such a record has no
  scenes, so nothing could be taken from it anyway.

### A hold that is not a change by hand
- **Scenario:** a template switch that waits finds the lights on and starts a hold of its own.
- **Catch:** were that hold timed, its minutes could run out before anyone was seen, and the fade back would send a
  look into a building nobody was in.
- **Rule now:** only a hold begun by a change by hand follows the chapter's "hold for X minutes".
- **Guarded by:** `tests/test_template_waits.py::test_the_hold_a_waiting_switch_began_does_not_time_out`, whose
  chapters hold for 30 minutes after a change by hand: it fails when the rule (`by_hand and` in `_begin_hold`) is
  removed, and when the presence path passes `by_hand=True`. (Until the fix wave after the whole-branch review it ran
  on chapters left at the default, and guarded nothing.)

### A waiting end on a chapter whose hold keeps the next one waiting
- **Scenario:** a chapter has a hold that keeps the next chapter waiting while a sensor is on, and an end that waits
  (motion going quiet, say), with looks that follow motion. The next chapter is due and held; then motion goes quiet.
- **Catch:** the holds are worked out before the end is armed. In the first build, the chapter stayed current for that
  tick and the next tick started the waiting chapter. On that one tick its look was chosen again, and the "quiet" look,
  which its conditions pick exactly when the end comes, was sent a moment before the next chapter's.
- **Rule now:** an end ends its own chapter's hold. When a waiting end comes on the chapter whose hold is the active
  one, the day's rows and holds are worked out again in the same tick with the end in place: the chapter kept waiting is
  current at once, starting at the end, and nothing of the ended chapter is chosen or sent.
- **Guarded by:** `tests/test_chapter_ends.py::test_a_waiting_end_on_a_holder_sends_nothing_of_the_ended_chapter`,
  `::test_a_waiting_end_ends_the_chapters_own_hold_on_the_same_tick`, `::test_an_end_ends_the_chapters_own_hold`.

### A hold begun while the chapter's end comes first
- **Scenario:** a chapter ends at 23:00 (or when a door goes quiet) and the next one starts at 07:00; someone changes
  the lights at 21:00. Or the chapter's own hold keeps the next chapter waiting past its start, and it has an end.
- **Catch:** a hold that is not timed was announced "until" the next chapter's start, read from the status: 07:00,
  though the end ends it at 23:00; and, while the next chapter is kept waiting, its start, which has passed. For a
  waiting end the time is not known at all.
- **Rule now:** with an end, the hold is announced until whichever comes first, the fixed end or the next start, and a
  next start already past is never named (a next chapter armed and waiting for its condition counts from its hard
  start); with a waiting end that can come first, "until the chapter ends" (`until` none). A chapter with no end is announced as before, a past start of a held chapter included (a known quirk of
  holds, left as it was).
- **Guarded by:** `tests/test_chapter_ends.py::test_a_hold_is_announced_until_the_end_when_that_comes_first`,
  `::test_a_hold_with_no_end_in_sight_is_announced_as_before`,
  `::test_a_hold_ends_by_the_hard_start_of_a_next_chapter_waiting_for_its_condition`.

### A change by hand just after an end, before the next tick
- **Scenario:** Day ends at 12:00 and Evening starts at 18:00, with no default. The last tick ran at 11:59:58; the
  lights are changed by hand at 12:00:03. Or, run only when occupied, a light is switched on in the empty building and
  the tick that finds it is the first after the end.
- **Catch:** in the first build, the hold's end was the last tick's: "holding until 12:00", a time already past. The next
  tick did not release it (it began after the end, and nothing was current, so there was no chapter change): the cards
  showed "until 12:00" until Evening, six hours on. The hold the tick itself begins read the last tick's value too.
- **Rule now:** a hold's end as the last tick found it is used only while it is still ahead (a waiting end only while
  its hard latest is). Otherwise the hold is announced as for a chapter with no end, until the next chapter, and that is
  when it ends; a next start already past is not named either (with the default after the end, "until the next
  chapter", and the default's takeover on the next tick ends it). The tick works out the hold's end before anything in
  it can begin a hold.
- **Guarded by:** `tests/test_chapter_ends.py::test_a_hold_begun_just_after_an_end_is_not_announced_until_a_time_already_past`,
  `::test_a_hold_the_tick_begins_as_an_end_passes_is_announced_as_after_it`,
  `tests/test_default_chapter.py::test_a_hold_begun_just_after_an_end_with_the_default_after_it_names_no_past_time`.

### A second change while the first is being judged
- **Scenario:** lights changed; the hold released within two seconds (Resume); lights changed again inside the
  same two seconds.
- **Catch:** the second change was only added to the pending judging and began no hold.
- **Rule now:** a change that finds no hold in force begins one, and the pending judging speaks for it.
- **Guarded by:** `tests/test_hand_changes.py::test_a_second_change_after_the_hold_ended_holds_again`.

### A hold nobody was told about
- **Catch:** the Activity line is written two seconds after the hold begins; a stop in between left a hold with no
  line.
- **Rule now:** the stop path and the failure path write the line.
- **Guarded by:** `tests/test_hand_changes.py::test_a_stop_inside_the_wait_still_says_the_hold`,
  `::test_a_failure_while_acting_still_says_the_hold`.

### One press, two LED changes
- **Scenario:** pressing another scene drops the current look's LED and lights the other's.
- **Rule now:** one judging, one message.
- **Guarded by:** `tests/test_hand_changes.py::test_one_press_one_message`.

## Telling who changed a light

### Cadence has no user of its own
- **Catch:** every add-on talks to Home Assistant as the same Supervisor user, so "not Cadence's user" would have
  called another add-on's change Cadence's own.
- **Rule now:** Cadence knows its calls by the context id Home Assistant returns for each.
- **Guarded by:** `tests/test_hands.py::test_cadences_own_look_is_not_a_cause`.

### A tablet that presses a Lutron scene
- **Scenario:** a dashboard card presses a keypad scene through Home Assistant.
- **Catch:** the lights change on the Lutron side and carry no trace of the press, so they read as a wall control.
- **Rule now:** a scene, switch or button press on anything of the Lutron system, a moment before, is the cause.
- **Guarded by:** `tests/test_hands.py::test_a_scene_pressed_through_home_assistant`.

### The device lists cannot be read
- **Catch:** without them nothing "belongs to the Lutron system", so the tablet's scene press read as a wall
  control.
- **Rule now:** until they are read, every scene, switch and button counts.
- **Guarded by:** `tests/test_hands.py::test_registries_that_cannot_be_read`, `::test_unread_registries_lean_through_home_assistant`, `::test_not_yet_read_registries_lean_the_same_way`.

### A tap elsewhere in the building
- **Catch:** a tap on another room's light within five seconds was blamed for a change here.
- **Rule now:** a `light` call is a cause only for the lights it names.
- **Also a lesson:** this narrowing emptied the test of another fix (fade steps skipped during a wait): it still
  passed with that fix removed. The test was rewritten with a scene press.
- **Guarded by:** `tests/test_hands.py::test_a_light_call_reaches_only_the_lights_it_names`,
  `::test_a_call_elsewhere_is_not_blamed_on_a_step`.

### The fade's own steps
- **Scenario:** a look arrives by a 20-minute fade, which the fade integration sends as many `light` calls with
  no user and no parent.
- **Catch:** Cadence did not know them as its own: a wall change during a fade read as "through Home Assistant",
  and during a put-back wait Cadence held against its own fade.
- **Rule now:** while Cadence's fade is stepping a light, such a call on it is Cadence's own.
- **Guarded by:** `tests/test_put_back.py::test_a_restore_during_the_entry_fade_fades_on`,
  `tests/test_hands.py::test_what_is_not_a_cadence_fades_step`.

### Another storyline's sends
- **Rule now:** what is Cadence's own is shared by every storyline in the process.
- **Guarded by:** `tests/test_hands.py::test_storylines_share_what_is_cadences_own`.

### Remembering for less time than the longest wait
- **Catch:** 30 seconds of history against a wait of up to 60: an early tablet change could be forgotten and
  undone.
- **Rule now:** the history covers the longest wait.
- **Guarded by:** `tests/test_put_back_lamps.py::test_the_watch_keeps_the_longest_wait` (the memory, `hands.KEEP_S`, must cover the longest wait), `::test_a_dashboard_change_to_a_waiting_lamp_long_before_the_restore_is_seen`, `::test_a_dashboard_change_to_a_look_light_long_before_the_restore_is_seen`.

### Just started, or nothing seen
- **Rule now:** not known means "through Home Assistant": never a put-back.
- **Guarded by:** `tests/test_hands.py::test_unknown_is_through_home_assistant`,
  `tests/test_put_back.py::test_no_restore_when_cadence_cannot_tell`.

## Put them back

### A restore that meets a chapter change
- **Catch:** the wait came due while a new chapter was being applied, saw the old look as still on, and pressed
  it over the new one.
- **Rule now:** the last checks and the send run under the engine's lock, and are made again once it is held.
- **Guarded by:** `tests/test_put_back.py::test_a_restore_waits_for_a_look_being_applied`.

### A slow, patient fight
- **Catch:** "three in ten minutes" never trips for a change every five minutes: a person or a timer was fought
  all evening.
- **Rule now:** also at most ten put-backs in one chapter.
- **Guarded by:** `tests/test_put_back.py::test_gives_up_after_ten_in_a_chapter`, `::test_the_chapter_count_starts_again_whenever_the_chapter_changes`.

### A tablet change during the wait
- **Catch:** during the wait the look's LED is already off, so a second change is never judged; the restore undid
  a change someone made on purpose.
- **Rule now:** before restoring, anything that changed through Home Assistant since the wait began turns the
  restore into a hold.
- **Guarded by:** `tests/test_put_back.py::test_a_change_through_home_assistant_during_the_wait_holds`; for lamps `tests/test_put_back_lamps.py::test_a_lamp_changed_from_a_dashboard_during_the_wait_is_left_as_set`.

### Cadence's own restore read as a new change
- **Rule now:** a restore tells the LED watcher what to expect.
- **Guarded by:** `tests/test_put_back.py::test_restore_is_not_a_hand_change` (it fails when the expectation is
  removed; an earlier version of the test did not).

### A restore that does not land
- **Scenario:** a hand still on the dimmer, or a press that was lost.
- **Rule now:** a check that the restore landed runs on its own, apart from the wait. If the look's LED is still not
  lit when its time is up, it counts as one more change, so it goes through the wait and the limits again; a dry
  run, which can never relight an LED, is not checked. A change of lamps alone never ends the check, whatever the
  wait is doing and even past the limits; what ends it is a keypad change by hand, a newer restore's check, a hold,
  a new look or chapter, auto mode off, the building emptying, Home Assistant away or back, and a stop.
- **Guarded by:** `tests/test_put_back.py::test_a_look_that_will_not_land_gives_up`,
  `::test_dry_run_logs_the_restore`; `tests/test_put_back_lamps.py::test_a_restore_that_landed_is_not_tried_again`,
  `::test_a_second_lamp_change_after_the_lamp_wait_keeps_the_landing_check`,
  `::test_a_lamp_change_while_the_keypad_restore_is_sent_keeps_its_landing_check`,
  `::test_a_lamp_change_past_the_limits_keeps_the_landing_check`, `::test_a_keypad_change_ends_the_landing_check`,
  `::test_a_new_look_ends_the_landing_check`, `::test_a_hold_ends_the_landing_check`,
  `::test_stopping_ends_the_landing_check`.

### A restore during a fade-in
- **Catch:** pressing the scene jumped the lights to their final levels; then, once the fade was restarted
  instead, a check at the fade's end could undo a later tablet change.
- **Rule now:** the restore restarts the fade over the time left; during a fade the integration's "someone took
  this light" event is the signal, and a restarted fade gets no end-of-fade check.
- **Guarded by:** `tests/test_put_back.py::test_a_restore_during_the_entry_fade_fades_on`, `::test_a_light_let_go_of_is_no_longer_under_the_fade`, `::test_a_restore_that_fades_on_is_not_checked_for_landing`.

### The off button
- **Scenario:** on a day that runs only when occupied, its off scene is how people leave.
- **Rule now:** that scene stands; every other off press is put back. Every light switched off one by one lights
  the same LED and so also stands.
- **Guarded by:** `tests/test_put_back.py::test_the_templates_off_scene_stands`,
  `::test_another_off_button_is_put_back`.

### Home Assistant refuses the restore
- **Rule now:** it is said as "could not be put back" and not counted.
- **Guarded by:** `tests/test_put_back.py::test_a_restore_that_home_assistant_refuses_is_not_counted`; for lamps `tests/test_put_back_lamps.py::test_a_lamp_whose_send_is_refused_is_not_put_back`.

### A lamp changed just after a keypad restore
- **Catch:** the lamp's change replaced the wait and with it the check that the keypad restore had landed, so a
  restore that did not land was never noticed. (A first fix kept the check inside the wait, and a second lamp
  change after the lamp wait still ended it.)
- **Rule now:** the check is its own task, apart from any wait; a change of lamps alone never ends it (see "A restore
  that does not land" above).
- **Guarded by:** `tests/test_put_back_lamps.py::test_a_lamp_change_keeps_a_keypad_restores_landing_check`,
  `::test_a_second_lamp_change_after_the_lamp_wait_keeps_the_landing_check`.

### A lamp's late report of Cadence's own send
- **Catch:** it could be marked by hand and then "put back", using up the limit.
- **Rule now:** a report that carries one of Cadence's own contexts is not put back and does not count toward the
  limits; the lamp is left as it is until the next look, and Activity writes the usual "changed by hand" line.
- **Guarded by:** `tests/test_put_back_lamps.py::test_a_late_report_of_cadences_own_send_is_not_put_back`,
  `::test_cadence_own_lamp_sends_are_its_own`.

### A dry run counted as a restore
- **Scenario:** dry run is on, on a chapter that puts its lights back.
- **Catch:** nothing was sent, yet Activity said "put back", the restore counted toward the limits (so a few dry
  changes ended in a hold), and a lamp's "by hand" mark was cleared before the dry-run check.
- **Rule now:** Activity says "`<text>`: would be put back (dry run)"; nothing counts toward either limit, no lamp
  mark changes, and the latest change kept for the Now page stays as it was.
- **Guarded by:** `tests/test_put_back.py::test_dry_run_logs_the_restore`, `::test_a_dry_run_counts_no_restore`;
  `tests/test_put_back_lamps.py::test_a_dry_run_leaves_the_lamp_as_set`,
  `::test_a_dry_run_leaves_a_lamp_out_of_the_lamps_fade`.

### A look light changed alone during the wait
- **Scenario:** Hall Pots is switched off at a wall control; during the wait, Porch Pendant is switched off too.
- **Catch:** the look's scene button is already dark, so the second change makes no keypad change and nothing judges
  it. The restore put it back with the rest, but the line named only Hall Pots.
- **Rule now:** just before the restore, the look's lights changed at a wall control since the wait's first change
  are added to the line (a change that names no lights, such as a scene pressed, is left as said). Which lights are
  restored does not change.
- **Guarded by:** `tests/test_put_back.py::test_a_look_light_changed_alone_during_the_wait_is_named`,
  `tests/test_hands.py::test_at_a_wall_since`.

### A restart during a wait
- **Rule now:** nothing about a wait is stored; nothing is sent afterwards.
- **Guarded by:** `tests/test_put_back.py::test_restart_drops_a_pending_restore`.

## Lamps left alone

### A damaged record of the lamps left alone
- **Scenario:** the saved lamp record has an entry for the lamps left alone until the night ends that cannot be read
  (a wrong type, a level that is not a number, a list where a map belongs).
- **Catch:** it was read in the same step as the look's targets and the lamps changed by hand, so one bad entry
  dropped the whole record: after the restart Cadence had no targets, no lamp changed by hand and no fade, and the
  next look sent to lamps people had set.
- **Rule now:** the lamps left alone are read after the rest, entry by entry; one that cannot be read is dropped alone
  (a lamp of it that was saved changed by hand stays so until the next look), and a night that is not a date is none.
  The targets, the lamps changed by hand and the fade stand.
- **Guarded by:** `tests/test_lamps_left.py::test_a_damaged_left_record_costs_only_its_own_entries`,
  `::test_a_damaged_left_entry_leaves_the_good_ones`, `::test_a_night_that_is_not_a_date_is_none`.

### A preview through the level a lamp was left at
- **Scenario:** a door light is switched off by a guest and left alone for the night; someone drags its group's slider
  in the lamp editor, through the look's level, and back down.
- **Catch:** a preview has no check, so the lamp's own report of the preview reached the rule that frees a lamp put
  back where Cadence had it by whoever changed it. The lamp was freed, and the next look of the same night switched
  the guest's light on. A Try or an activated scene could do the same with a report that came after its check ended.
- **Rule now:** a lamp left alone that a preview, a Try or an activated scene has sent to since it was marked is never
  freed by its own reports for the rest of that night. The note goes when the lamp stops being left alone (a later
  night, the night ending, its group no longer left alone); it is not saved, so after a restart such a lamp can be
  freed again by being put back.
- **Guarded by:** `tests/test_lamps_left.py::test_a_preview_through_the_kept_level_does_not_end_a_mark`,
  `::test_a_try_does_not_end_a_mark_even_after_its_check`, `::test_an_activated_scene_does_not_end_a_mark_after_its_check`,
  `::test_the_note_of_a_send_goes_with_the_mark`.

### A page left open from before left-alone groups saves a group
- **Scenario:** a Lamps page loaded on 0.21 is still open after the update to 0.22; a group that was set to be left
  alone is saved from it.
- **Catch:** the old page sends no `leave_alone`, so the model filled in "no" and the group quietly stopped being left
  alone, with nothing to say so.
- **Rule now:** a save with no `leave_alone` key keeps the stored value; a page that sends it changes it. A new group
  from such a page is not left alone.
- **Guarded by:** `tests/test_lamps_api.py::test_a_save_from_an_old_page_keeps_left_alone`,
  `::test_a_save_can_switch_left_alone_off`, `::test_a_new_group_from_an_old_page_is_not_left_alone`.

### A group loses the flag, or a lamp leaves it, during the night
- **Scenario:** a lamp is marked left alone; later in the same night its group is saved without the flag, or the lamp
  is moved to another group.
- **Catch:** the mark outlived the choice that made it, so Cadence kept off a lamp that was no longer meant to be left
  alone, until the night ended.
- **Rule now:** `left` is cut to the lamps still in a left-alone group at every look and when the record is loaded; the
  lamp is taken by the next look. The note of a preview or Try goes with the mark.
- **Guarded by:** `tests/test_lamps_left.py::test_a_lamp_whose_group_lost_the_flag_is_taken_back`,
  `::test_a_record_naming_a_lamp_no_longer_left_alone_loads_without_it`.

### A restart in the night
- **Scenario:** Cadence restarts or is updated after a lamp was left alone, and before the night is over.
- **Catch:** marks or the night they belong to kept only in memory would be lost: the next look of the same night would
  send to a lamp a guest had switched off, or the first look after the restart would take every mark back.
- **Rule now:** the marks and the night are saved with the lamps' record, only while some lamp is left alone (with none,
  the record is as 0.21.0 wrote it). With none saved, the night is the date of the stored look (a real date only). A
  look of the same night leaves the lamp; the first look of a later night takes it.
- **Guarded by:** `tests/test_lamps_left.py::test_the_marks_and_the_night_survive_a_restart`,
  `::test_a_restart_in_the_night_keeps_the_door_light_left`, `::test_a_restart_with_no_marks_still_knows_its_night`,
  `::test_the_first_chapter_of_the_next_day_takes_it_back`.

### A change made while Cadence was away
- **Scenario:** a guest switches off a left-alone door light while Cadence is stopped (an update) or cut off from Home
  Assistant. Cadence hears nothing, and Home Assistant's states are replaced with no report at the connection.
- **Catch:** nothing marked the lamp, so the next send of the look switched the guest's light back on. The opposite
  mistake: marking every lamp not at its level would leave alone one that only missed its send.
- **Rule now:** at a start or a reconnect each left-alone lamp away from the look's level (and not in a fade under
  way, nor waited on by a check) is compared with where it was last seen. Changed, or not seen since the start: marked
  and left. As it was last seen: it only missed its send, so it is sent its level when Cadence runs the look, and left
  owed when it does not. In a dry run nothing is marked.
- **Guarded by:** `tests/test_lamps_left.py::test_a_door_light_found_changed_after_a_restart_is_left`,
  `::test_a_door_light_owed_and_back_after_a_restart_is_left`,
  `::test_a_door_light_owed_and_back_as_it_went_while_away_gets_its_level_at_the_reconnect`,
  `::test_a_door_light_back_as_it_went_while_away_and_the_look_not_run_stays_owed`,
  `::test_resume_leaves_a_door_light_its_check_still_waits_on`, `::test_resume_leaves_a_door_light_that_is_mid_fade` (a
  real restart: a new runner with nothing seen, so the fade's own guard is what keeps the lamp unmarked).

### A look applied by hand after midnight
- **Scenario:** a door light is left alone on the evening of the 22nd. At 01:00 on the 23rd someone applies a later
  chapter of the 22nd's day by hand (Apply now, or a chapter picked in the app).
- **Catch:** the look carried the date it was applied on, a later date than the marks, so it ended last night's marks
  and sent the guest's light its level.
- **Rule now:** a look applied by hand passes no night, so it never ends marks. The first chapter on the schedule that
  starts on a later date does.
- **Guarded by:** `tests/test_lamps_left.py::test_a_look_applied_by_hand_after_midnight_does_not_end_last_nights_marks`,
  `::test_a_look_applied_by_hand_leaves_the_door_light`.

### A stored night that is not a date
- **Scenario:** the stored look's date, or the night saved with the marks, is damaged ("later", an empty string, a
  number).
- **Catch:** nights are compared as text, so any string would have ended the marks, or been kept as a night nothing
  could ever be later than.
- **Rule now:** only an ISO date is a night; anything else is none. With no night the marks are kept by the first look
  that names one, and taken back by the next night's.
- **Guarded by:** `tests/test_lamps_left.py::test_a_stored_look_date_that_is_not_a_date_seeds_no_night` (the engine's
  start) and `::test_a_night_that_is_not_a_date_is_none` (the runner's load).

### A dry run leaving door lights marked for the night
- **Scenario:** dry run is on; a left-alone lamp is away from the look's level, whether it was changed or Cadence
  simply sent nothing.
- **Catch:** in a dry run Cadence has sent nothing, so a lamp away from the look was not changed against anything it
  set. Marking it left it alone until the night ended, in a dry run that sent nothing, and it stayed so after the dry
  run was turned off.
- **Rule now:** in a dry run no lamp is marked for the night: a change is by hand until the next look, as for any lamp,
  and the check at a start marks nothing. Marks made live before are kept and honoured.
- **Guarded by:** `tests/test_lamps_left.py::test_a_restart_in_a_dry_run_leaves_no_door_light_for_the_night`,
  `::test_a_door_light_changed_in_a_dry_run_is_by_hand_until_the_next_look`,
  `::test_a_mark_made_live_survives_a_look_in_a_dry_run`.

### A left-alone lamp changed while a look's check still waits on it
- **Scenario:** a look is sent; within the 18 seconds of its check (3, 7 and 15 seconds, and a last look) a guest
  switches a left-alone lamp the look gave a level.
- **Catch:** the check cannot tell the change from a lamp that has not arrived yet, so it sends the level again.
- **Rule now:** none: a known limit. Ending the check early would mark lamps that report their level in steps. After
  the check the lamp is marked as any change is. A start or a reconnect leaves a lamp its check waits on to the check.
- **Guarded by:** nothing for the limit itself; `tests/test_lamps_left.py::test_resume_leaves_a_door_light_its_check_still_waits_on`
  pins the reconnect half.

### A change after a Try, a Test or a preview
- **Scenario:** someone presses **Try it** or **Test now**, or drags a preview slider, and the press reaches a door light
  that is not left alone yet. Later the same night, after the press's check, a guest switches that light off at its
  own switch.
- **Catch:** the press leaves the lamp marked by hand until the next look only (someone's own press in the app must not
  leave a door light for the whole night), and every report of a lamp marked by hand was dropped. The guest's change was
  never heard, and the next look of the same night switched the light back on. A lamp marked by hand in a dry run did
  the same once the dry run ended.
- **Rule now:** for a left-alone lamp marked by hand until the next look, the runner notes what the press sent and when
  (not saved). A report from it, not in a dry run and outside any check's window, that changes its level (on to off,
  off to on, or brightness beyond the tolerance; back from unreachable, against where it was last seen) leaves it alone
  until the night ends, unless it is the press's own: at the level the press sent, however late, or within 20 seconds of
  the press (a slider's previews report late and out of order). With no note (a dry-run mark, or after a restart) any
  such change marks it. From then on it is as any lamp left alone. The note goes at the next look, at the end of the
  night, when the lamp is the look's again, and when it stops being left-alone. A lamp of a group that is not left alone
  is as before.
- **Guarded by:** `tests/test_lamps_left.py::test_a_change_after_a_try_or_a_preview_leaves_the_door_light_for_the_night`,
  `::test_a_change_after_a_scene_test_leaves_the_door_light_for_the_night`,
  `::test_a_previews_own_late_reports_inside_the_settle_time_mark_nothing`,
  `::test_a_report_at_the_level_a_press_sent_marks_nothing_however_late`,
  `::test_a_door_light_marked_in_a_dry_run_is_left_once_changed_after_it`, `::test_an_ordinary_lamp_after_a_try_is_as_before`,
  `::test_a_change_after_a_try_while_its_check_still_waits_is_the_checks`,
  `::test_a_tried_door_light_back_from_unreachable_is_compared_with_where_it_was_seen`.

### A change during an outage after a Try, a Test or a preview
- **Scenario:** a press reaches a door light that is not left alone yet, as above. Later, while the connection to Home
  Assistant is down, a guest switches that light off. Home Assistant's states are replaced at the reconnect with no
  report.
- **Catch:** the check at a reconnect looked only at lamps not marked by hand, and the press had marked this one by hand
  until the next look. The guest's change was never found, and the next look of the same night switched the light back
  on.
- **Rule now:** at the reconnect such a lamp (marked by hand by a press, with the press's note) is compared with where it
  was last seen before the gap. Changed (on to off, off to on, or brightness beyond the tolerance) and not at the level
  the press sent, it is left alone until the night ends, as a report would have left it, and the note goes. The 20
  seconds after a press are not applied: what Home Assistant has at the reconnect is where the lamp is. A lamp found at
  the look's level is marked too (someone set it there; a later look of the night may want another). After a restart
  nothing was seen and the press is forgotten, so whether it was changed is not known: it stays marked by hand until
  the next look. A lamp of a group that is not left alone is as before.
- **Guarded by:** `tests/test_lamps_left.py::test_a_change_during_an_outage_after_a_try_is_found`,
  `::test_an_outage_after_a_try_with_nothing_changed_marks_nothing`,
  `::test_an_outage_after_a_try_with_the_lamp_at_the_level_the_press_sent_marks_nothing`,
  `::test_a_change_during_an_outage_to_the_looks_level_after_a_try_is_found`,
  `::test_a_change_during_an_outage_soon_after_a_press_is_found`, `::test_a_restart_after_a_try_knows_nothing_and_marks_nothing`,
  `::test_an_outage_after_a_try_leaves_an_ordinary_lamp_as_before`.

### A late report of the previous look
- **Scenario:** a left-alone lamp the new look gives no level; a report of what the previous look sent arrives after the
  new look is applied.
- **Catch:** the report reads as a switch against nothing, and marks the lamp.
- **Rule now:** none: a known limit. The mark, if made, ends with the night like any other.
- **Guarded by:** nothing.

## Lamps across storylines and stored links

### Two storylines reconciling mirrored lamp scenes
- **Scenario:** two storylines save lamp scenes at the same moment, each engine with its own queue of Home Assistant
  scene writes.
- **Catch:** one storyline's reconcile read the list of mirrored scenes before the other's new scene was written, then
  removed the new scene as one no lamp scene owned.
- **Rule now:** the engines of a site share one `HASceneSync` and one chain of jobs, so a reconcile never runs beside
  another storyline's write. The refusal "scene configuration refused Cadence" is said once for the site.
- **Guarded by:** `tests/test_storylines.py::test_one_storylines_new_lamp_scene_survives_the_others_reconcile`,
  `::test_scene_configuration_refused_is_said_once_for_the_site`, `::test_a_lone_engine_keeps_its_own_mirror_chain`.

### A stored scene link that cannot be read
- **Scenario:** a stored Cadence Scene has a keypad link that does not validate (a missing entity).
- **Catch:** the lamp group page's warning route answered 500, and saving a lamp group, which reads every link to refuse a
  switch that is a keypad light, raised the same error, so no group could be saved.
- **Rule now:** a link that cannot be read is left out, once, by the one reader both use (`_readable_links`); the route
  answers, and a group of ordinary lamps saves, while a group holding a real keypad light is still refused.
- **Guarded by:** `tests/test_lamps_api.py::test_a_stored_link_that_cannot_be_read_is_skipped_not_an_error`,
  `tests/test_lamps_switch.py::test_a_stored_link_that_cannot_be_read_does_not_stop_a_group_being_saved`.

### A lamp group that cannot be read
- **Scenario:** a stored lamp group does not validate (an entity that is neither a light nor a switch, a level out of
  range), written by hand or by a fault.
- **Catch:** the hand watch reads the lamp groups to watch their switches, and `apply` asks for it after the keypad
  scenes are pressed and before the look is recorded. The error escaped `apply`, the look was never recorded, and the
  tick pressed the keypad scene again at every tick. After a reconnect, the look for left-alone lamps changed meanwhile
  ran before the saved lamp fade was carried on, so the same group stopped the fade's resume.
- **Rule now:** the lamps never stop the lights. The hand watch watches the look's lights alone when the groups cannot be
  read, and logs why once; the look is applied once and recorded, and the lamps' own failure is said as before. The
  saved fade is carried on first, and the look for changed lamps runs in a guard of its own. A light's or a switch's
  change while the groups cannot be read is not handled as a lamp's, and why is logged once for each reason, not at
  every change (a review of 0.22.0 found a warning with its whole trace for each one).
- **Guarded by:** `tests/test_lamps_left.py::test_a_lamp_group_that_cannot_be_read_never_stops_a_look`,
  `::test_a_saved_fade_is_resumed_although_the_groups_cannot_be_read`,
  `tests/test_lamps_engine.py::test_an_unreadable_lamp_group_is_logged_once_not_per_change`.

### A stored lamp group with no name or no id
- **Scenario:** a stored lamp group's document has no `name`, or no `id` in its body (written by hand or by a fault),
  and a group is saved beside it, or it is saved again itself.
- **Catch:** the refusal of a lamp another group holds named such a group "another group" when it was another
  storyline's, and a group whose stored body had no `id` was refused for holding its own lamps when saved again.
- **Rule now:** stored groups are read with the key each is stored under: one with no name is named by its key, and the
  group being saved is told from the others by that key.
- **Guarded by:** `tests/test_lamps_switch.py::test_a_nameless_stored_group_is_named_by_its_key_and_can_be_saved_again`,
  `tests/test_lamps_left.py::test_a_stored_group_with_no_name_is_named_by_its_key_not_an_error`.

## The default

### The default across midnight
- **Scenario:** the default runs at 00:00 and today's template picks the same chapter, or a template whose chapters
  are all switched off runs its default for several days.
- **Catch:** a chapter's run is keyed by its id and its date, so a new date alone would read as a chapter change: the
  look sent again, a manual hold released, a journal line, the put-back count reset.
- **Rule now:** the default's id carries no date, and while the same `default:` id is applied its run keeps the date it
  took over on. Nothing at midnight is a chapter change.
- **Guarded by:** `tests/test_default_chapter.py::test_one_run_across_midnight`,
  `::test_a_default_with_no_chapters_runs_all_day`.

### The same default after a day that ran nothing
- **Scenario:** the default runs all of one day, the next day runs no template, and the day after picks the same
  default.
- **Catch:** the run was kept whenever the same `default:` id was the last one applied, so the day after took over with
  nothing sent, no hold released and no journal line, and its start read two days back.
- **Rule now:** the run keeps its date only when that default was running at midnight (yesterday's default, the same
  chapter). Any other takeover is a chapter change.
- **Guarded by:** `tests/test_default_chapter.py::test_a_day_that_runs_nothing_breaks_the_defaults_run`.

### A chapter that starts on an empty building under the default
- **Scenario:** run only when occupied. A left-alone lamp is changed under the default by day, the building empties,
  and the next chapter starts with its look only noted; someone walks in later.
- **Catch:** the night was ended at the look's apply, judged by the record before it, and the noted chapter had already
  replaced the default's record, so the pickup kept the lamp left alone.
- **Rule now:** the tick ends the night at the chapter change to or from the default, whether its look is sent or only
  noted, once per change (`_night_at_change`); the apply does not end it.
- **Guarded by:** `tests/test_default_chapter.py::test_the_night_ends_when_a_chapter_starts_on_an_empty_building_under_the_default`,
  `::test_the_night_ends_once_for_a_change_that_waits_to_be_sent`.

### A look applied by hand under the default
- **Scenario:** the default runs, a left-alone lamp is changed, and a chapter's look is applied by hand; the next tick
  returns to the default. Later that chapter may start on the schedule.
- **Catch:** the night was judged against what was last applied, so the tick's return to the same run of the default
  read as a takeover: the night ended and the default's look took the lamp back, which a return to an ordinary chapter
  after a look applied by hand never does.
- **Rule now:** a look applied by hand neither ends nor begins a night. The tick judges a change against the chapter it
  last found current, so only a change the schedule makes (the default taking over, a chapter starting while the
  default is current) ends the night, once, including the start of a chapter whose look was applied by hand earlier.
- **Guarded by:** `tests/test_default_chapter.py::test_a_look_applied_by_hand_under_the_default_neither_ends_nor_begins_a_night`,
  `::test_a_chapter_applied_by_hand_under_the_default_still_ends_the_night_when_it_starts`.

### A default that cannot be read
- **Scenario:** a template picks a shared chapter that was deleted, does not read, or belongs to another storyline.
- **Catch:** an empty default would be a look with no scenes, or "every lamp off".
- **Rule now:** no default at all: nothing is sent, the status names none, and Activity warns once per start.
- **Guarded by:** `tests/test_default_chapter.py::test_a_missing_default_chapter_is_no_default`,
  `tests/test_storylines.py::test_each_storyline_runs_its_own_default`.

### A lamp left alone under the default, by day
- **Scenario:** a chapter ends at noon, the default runs, a left-alone lamp is changed at 15:00, and the next chapter
  starts at 16:30 on the same date.
- **Catch:** a lamp left alone stays so until a later night, and the date has not changed, so the next chapter would
  leave it alone.
- **Rule now:** the default's look passes no night, and the takeover and the first chapter after the default each end
  the night, at the chapter change (see the entry below for a look only noted).
- **Guarded by:** `tests/test_default_chapter.py::test_a_lamp_marked_under_the_default_is_taken_by_the_next_chapter`,
  `::test_taking_over_ends_the_night_for_left_lamps`.

### Lamps no look names when the default takes over
- **Scenario:** the exterior's default is empty. At the end of its last chapter every lamp must go off: those the
  evening's look had on, one no look names that someone switched on, and a door light someone changed.
- **Catch:** the lamp runner sends only the lamps it is given targets for, so a lamp no look names would stay on, and a
  door light left alone is sent nothing until its night ends.
- **Rule now:** the default's look is laid over 0 for every lamp of the storyline's own lamp groups (`_look_lamps`), and
  the takeover ends the night (`_night_at_change`) before the look goes out, so the door light is sent too. Another
  storyline's lamps are never among them.
- **Guarded by:** `tests/test_default_chapter.py::test_an_empty_default_switches_every_lamp_off`,
  `::test_the_default_sends_off_to_a_lamp_its_look_does_not_name`,
  `tests/test_storylines.py::test_an_empty_default_switches_off_only_its_own_storylines_lamps`.

### A chapter that takes the default for its lamps
- **Scenario:** a template whose lamps a look does not name take the default. Its default's look changes with the sky,
  the chapter's does not; or a lamp left alone under one chapter is named, under the next chapter the same night, only
  through the default; or the default is gone.
- **Catch:** choosing the default's look on every tick would send lamps under a chapter whose own look has not changed;
  the default's levels could reach a lamp left alone; a default that is gone could read as "every lamp off".
- **Rule now:** the default's look is chosen with the chapter's context only when the chapter's look is applied (by the
  schedule or by hand), and only its lamps are laid under the chapter's: its keypad scenes are not pressed. A lamp left
  alone stays so whatever names it. A default that cannot be read is no default: the look's own lamps alone are sent.
- **Guarded by:** `tests/test_default_chapter.py::test_take_the_default_lays_the_look_over_it`,
  `::test_the_look_beneath_is_chosen_with_the_chapters_context_at_its_apply`,
  `::test_a_left_lamp_is_not_sent_to_by_a_look_laid_over_the_default`, `::test_a_missing_default_never_switches_lamps_off`.

### Which day says what the lamps beneath get
- **Scenario:** yesterday's last chapter is carried into a day whose template says the other thing; a day has chapters
  of its own; the building is on away lights; the day forces a chapter's look.
- **Catch:** reading today's template would lay a carried chapter's look over a default its own template never picked
  (or leave lamps its template switches off); the day's template would speak for a day with its own chapters or for the
  Away template; the day's forced look could pick the default's look of the same key.
- **Rule now:** the day the chapter is of decides (`_day_pick(src_day)`): yesterday's template for a chapter carried
  over, the Away template on away lights, the day's own setting for a day with its own chapters (none: they are left).
  The day's forced look is the chapter's alone; the default's look is chosen as its own.
- **Guarded by:** `tests/test_default_chapter.py::test_a_carried_chapter_from_a_day_that_leaves_them_sends_no_zeros`,
  `::test_a_carried_chapter_from_a_day_that_takes_the_default_is_laid_over_it`,
  `::test_a_day_with_its_own_chapters_says_for_itself`, `::test_the_away_template_says_on_away_lights`,
  `::test_a_look_forced_for_the_day_is_the_chapters_alone`.

### Another default at midnight
- **Scenario:** the default runs in the evening, and tomorrow's template picks another default, with no chapter before
  it; or a chapter's end waits on a sensor and cannot come before the next morning.
- **Catch:** the status named the next chapter (07:00) as next, and a hold was announced until then, though the other
  default takes over at 00:00 and releases it; a waiting end that can only come tomorrow named today's default.
- **Rule now:** tomorrow's default, when it is another, is next at 00:00: a hold is announced until then and the sky is
  quiet before it, as before a chapter. An end, fixed or waiting, that cannot come before midnight is followed by
  tomorrow's default.
  Looking ahead to tomorrow's default says nothing: that it cannot be read is said by tomorrow's own tick.
- **Guarded by:** `tests/test_default_chapter.py::test_next_names_another_default_that_takes_over_at_midnight`,
  `::test_next_names_tomorrows_default_for_a_waiting_end_that_can_only_come_after_midnight`,
  `::test_a_look_ahead_to_tomorrows_default_says_nothing`.

### The default across several midnights: when it started
- **Scenario:** the default takes over at 23:00 and the days after run it all day.
- **Catch:** from the second midnight on, the status's start read 00:00 of the first day.
- **Rule now:** the engine remembers when the default last took over (in memory), and a run that keeps its date keeps
  that time. After a restart it reads 00:00 of the first day (below).
- **Guarded by:** `tests/test_default_chapter.py::test_a_default_over_two_midnights_started_when_it_took_over`.

## Known and accepted

- A parentless, userless call on a light Cadence is fading, from something that is neither an automation nor a
  script, cannot be told from a fade step. It ends in a hold, never a restore.
- After an add-on restart in the middle of a fade Cadence tracks no fade job; changes then lean to a hold.
- An app that talks to the Lutron system directly, and the repeater's own timeclock, read as a wall control.
- Every read of a template also reads the chapter list.
- Another storyline's look changing a light of this storyline's look reads as a wall control.
- A lamp changed in colour only is not put back.
- A door light dimmed by hand after a Try, a Test or a preview, in steps of two points or fewer per report, is not
  heard as a change: each report is compared with the one before it, within the brightness tolerance.
- A "Hold for a set time" hold can announce an end time later than the next chapter, which ends it first. The
  announced time is not shortened, because the next chapter's start is not always known (a chapter that starts on a
  condition, such as bedtime, a sensor or the sun, may start later than its earliest time), and a hold must never
  outlast its minutes.
- "Hold for a set time" has no give-up limit: something that keeps changing a light is undone each time the minutes
  run out, all chapter.
- A default that cannot be read across a midnight and then comes back with the same chapter id is kept as one run with
  the run before it: nothing is sent again, a hold begun meanwhile stays on, and the status's start is still the old
  one. The look that is on is that same default's.
- The first tick after a start ends no lamp night: a change to or from the default made while Cadence was stopped
  leaves the lamps left alone as they are, until the next change the schedule makes.
- A lamp added to a lamp group while a look is on, the default's among them, is sent nothing until the next look is
  applied: the look's targets, the default's "every other lamp off" included, are worked out when the look is applied.
- After a restart, a default that has run across more than one midnight reads as started at 00:00 of the day it took
  over on: when in that day it took over is not saved.
