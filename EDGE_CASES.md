# Edge cases

This file keeps two kinds of entry:

- **Fixed**, every section but the last: things that went wrong, or would have, and the rule that now stops each one. Each entry has
  **the scenario**, **the catch** (what went wrong or would have), **the rule now**, and the test that guards it.
- **Known and accepted**, the last section: things that can still go wrong and are left. Each has **the case**, **what it needs**, a
  score by **likelihood** and **effect**, **why it is not fixed**, and when to **look again**. (Some older entries of the other
  sections still end with a "Known" of their own. Those have no score yet.)

Read the section for the part of Cadence you are changing before you build, and add an entry when a review or the building finds a
new one.

## How to use this file

- Before a feature: read the sections it touches and ask whether your change reopens any entry.
- In review: a finding that is a new scenario gets an entry here in the same change as its fix.
- A finding that is not fixed gets a scored row in "Known and accepted", in the same change.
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
9. **An empty building.** Anything new that sends must be stopped by "run only when occupied", an away period, Cadence
   switched off, a hold and dry run, exactly as a look is.
10. **A new way a chapter can stop being current, or a current chapter that is in no template.** Since 0.23.0 a chapter
    can end, and the default runs under the id `default:<chapter id>`, which no template or plan holds. Everything that
    reads "the current chapter" by id, date or place (holds, the hand watch, the night for the lamps, the journal, the
    music, previews, the status) must be asked what it does when nothing is current, and when the current chapter is
    the default (see "Chapters that end" and "The default").
11. **A row that starts on another date than its own day.** Since 0.24.0 a start can be marked after midnight: the row
    starts on D+1 and belongs to D. Anything keyed or dated by "the day the row starts" (a look's date, a music key, a
    lamp night, `ended`, `triggered` and `released`, a hold's hard end, the journal) must use the row's own `day`, and
    anything that reads "yesterday's last chapter" must ask what it does for a night with a marked row (see "The night
    after midnight").
12. **Something of a storyline that outlives it, or something of the site's that goes with it.** Since 0.27.0 a storyline is
    removed while the others run. Every task, listener, document and entity an engine makes must go with it, and nothing it
    shares with the others may (see "Storylines that come and go").
13. **A test that goes by the machine's speed.** The checks of a lamp burst are timed, and the store writes in the loop: with
    every write 20 ms slower two or three looks of a check came due together, a lamp was sent to again before its first send
    had been answered, and a test that counts the calls failed, on a slow machine only. Shorten those checks with
    `conftest.quick_lamp_checks` (or `slow_checks`), never with `CHECK_AT` alone, and wait for what happens, not for a time.
14. **An answer kept where the question should have been.** The first build of "as last known" (0.29.0) kept what the rules had
    made of a day, and each round of review found one more case it lost: a switch taken back, a second calendar, two rules.
    What a calendar said is now kept, and the rules are judged on it afresh. Keep what was observed, not what was concluded.
15. **A copy of the present, read later as if it were still so.** The first design of "someone has just been seen" (0.30.0) kept, with
    the look that is on, whether somebody was there when it was chosen. People come and go without the look changing, so the copy was
    wrong both ways: whoever walked in after dark got a slow fade, and a cloud made a full hall jump. It now asks what the last tick
    saw. Before storing a fact beside another, ask what changes the one and leaves the other.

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

### A page left open from before the default and the ends
- **Scenario:** a Templates page (or a Planner pane) loaded before 0.23.0 stays open across the update and saves a
  template or a day with its own chapters. It sends no `default_chapter`, no `unnamed_lamps` and no `end` on any place.
- **Catch:** a save that wrote the body as sent would drop the default, the lamps choice and every end, silently: the
  night's lights would stop going out and nobody would know why. A chapter's own page cannot do this: an end belongs
  to the place, not to the shared chapter.
- **Rule now:** a key not sent (read from `model_fields_set`) keeps what is stored: the default and the lamps choice on
  the document, and each place's end by place id, whole chapters written out in full included, and the chapters a day
  adds to its template (`extra_chapters`) as well as a day's own. A key sent as `null`
  removes it, and a place new to the document has nothing to keep. A default naming no shared chapter is refused (400
  `unknown chapter: <id>`), unless it is the one already stored. A chapter that is a template's or a day's default
  cannot be deleted (409).
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_page_from_before_keeps_the_default_the_lamps_choice_and_the_ends`,
  `::test_a_day_keeps_its_own_default_from_an_old_page`, `::test_a_days_added_chapters_keep_their_ends_from_an_old_page`,
  `::test_null_removes_them`, `::test_an_unknown_default_is_refused`,
  `::test_a_chapter_that_is_a_default_cannot_be_deleted`, `tests/test_old_documents.py::test_a_template_a_plan_and_a_place_from_before_load`.

### A page left open from before a start could be marked after midnight
- **Scenario:** a Templates page or a Planner pane loaded before 0.24.0 stays open across the update and saves a template or
  a day whose starts include one marked after midnight (marked by a current page earlier, or by hand). Its starts carry no
  `after_midnight` key.
- **Catch:** a start is stored whole, so the save would have written every start with the mark off, and the chapter would
  have started in its own date's small hours the next morning.
- **Rule now:** a save that does not send the key keeps the stored one (`routes._keep_start_keys`, by place id, places that
  use a shared chapter included, and for a day's `chapter_overrides[].start` by chapter id; from `model_fields_set`); `false`
  sent clears; a new place keeps nothing. The stored mark is kept only when the sent start equals the stored one, or may
  carry the mark (rules in `_why_not_after_midnight`); otherwise the start is saved unmarked with no error: an old page
  cannot know of the mark, and a chapter moved past noon from one silently loses it (which is what moving it there means).
  A refusal (400, `"<chapter>" cannot start after midnight: <why>`) is only ever for a mark the page itself sent. A stored
  start that already breaks the rules still loads and saves unchanged, and an unmarked document saves untouched. A mark on an
  end is neither refused nor kept. The current pages send the key on every start, so they never rely on this rule.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_page_from_before_keeps_the_mark`, `::test_false_clears_the_mark`,
  `::test_a_new_place_keeps_nothing`, `::test_a_days_own_chapters_and_an_override_keep_the_mark`,
  `::test_a_mark_the_rules_do_not_allow_is_refused`, `::test_a_stored_start_that_breaks_the_rule_still_saves_unchanged`,
  `::test_a_changed_start_with_no_key_is_kept_marked_only_if_it_may_be`, `::test_a_days_own_chapters_do_the_same`,
  `::test_a_mark_sent_true_with_13_is_still_refused`, `::test_a_document_with_no_mark_saves_untouched`,
  `::test_a_mark_on_an_end_neither_refuses_nor_is_kept`, `::test_the_same_place_with_another_ref_keeps_the_mark`,
  `::test_a_new_override_for_a_chapter_not_on_the_template`; `tests/test_old_documents.py::test_a_start_from_before_loads_unmarked`.

### A page left open from before a start could carry a light level
- **Scenario:** a Templates page or a Planner pane loaded before 0.25.0 stays open across the update and saves a template or a
  day whose starts include one by the sun with a light level (set by a current page earlier). Its starts carry neither
  `light_lux` nor `light_not_before`. Or a page that sends only one of the two. Or an old page that changes a sunset into a
  clock time.
- **Catch:** a start is stored whole, so the save would have written every start with no light level, and the chapter would
  have started only at its sun time from then on, with nobody told. Or the save would have been refused for a level the
  page never sent.
- **Rule now:** a save that sends neither key keeps the stored pair (`routes._keep_start_keys`, by place id, and for a day's
  `chapter_overrides[].start` by chapter id; from `model_fields_set`), kept or dropped together, and only when neither is sent:
  kept when the sent start is otherwise the same as the stored one, or is still `kind == "sun"`; otherwise dropped with no
  error (an old page that moves the chapter to a clock time means it). A page that sends one key only is taken at its word. A
  place new to the document keeps nothing. `null` clears. A refusal (400, `"<chapter>" cannot start by light: <why>`) is only
  ever for a level the page itself sent, and only for a start that is new or changed, so a stored start that breaks the rule
  still saves unchanged. NaN and infinity are refused (the route does it, not the model, so stored documents still load). An end
  with a level is neither refused nor kept. The current pages send both keys on every start (null for none, never `""`), so they
  never rely on this rule. A stored start from 0.24.0 loads with no level.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_a_light_start_is_stored_and_read_back`,
  `::test_a_page_from_before_keeps_the_light_keys`, `::test_a_page_from_before_that_changes_the_kind_drops_them`,
  `::test_null_clears_the_light_level`, `::test_a_days_own_chapters_and_an_override_keep_them`,
  `::test_a_light_start_the_rules_do_not_allow_is_refused`, `::test_a_light_level_that_is_not_a_finite_number_is_refused`,
  `::test_zero_and_a_not_before_alone_are_stored`, `::test_an_end_with_a_light_level_neither_refuses_nor_is_kept`,
  `::test_a_stored_light_start_that_breaks_the_rule_still_saves_unchanged`,
  `::test_the_mark_and_the_light_keys_are_kept_together`; `tests/test_old_documents.py::test_a_start_from_before_has_no_light_level`.

### A page left open from before named conditions
- **Scenario:** a Settings page, a Chapters page, a template's page or a Planner pane loaded before 0.26.0 stays open across
  the update while a current page adds named conditions and uses them in a rule or a look. The old page then saves: the
  settings with no `named_conditions` key, or a chapter whose looks have a `when` with no `conditions` key (or no `when`).
- **Catch:** the settings and a chapter are stored whole, so the save would have wiped the list of conditions (and the rules
  using them would then name conditions that no longer exist) and every look's conditions, and the save of a chapter in use
  would have been refused as stale for a difference the page never made.
- **Rule now:** a settings save without the key keeps the stored list (`model_fields_set`); a list sent, even empty, is taken
  at its word. A look sent without `conditions`, or without `when`, keeps the stored look's conditions by its key
  (`routes._keep_look_conditions` in `PUT /chapters/{id}`, `_keep_chapters_conditions` for the chapters written out in full in
  template and day saves), and this happens before `_check_uses` compares a shared chapter, so an old page is not refused. A
  look new to the chapter, or under another key, keeps nothing; `[]` sent clears. A document stored by 0.25.0 loads with
  empty lists and is not rewritten at start.
- **Guarded by:** `tests/test_named_conditions_api.py::test_a_save_without_the_list_keeps_it`,
  `::test_a_chapter_save_without_a_looks_conditions_keeps_them`, `::test_a_new_look_and_a_look_with_another_key_keep_nothing`,
  `::test_a_template_and_a_day_from_an_old_page_keep_a_looks_conditions`;
  `tests/test_old_documents.py::test_a_document_from_before_named_conditions_loads_with_empty_lists`,
  `::test_starting_on_a_0_25_document_does_not_rewrite_it`.

### A page left open from before the outage setting
- **Scenario:** a Settings page loaded before 0.27.0 saves after someone has set "Send the look again after an outage".
- **Catch:** the settings are stored whole, so the save would have switched it off, in the first storyline or in another.
- **Rule now:** a save without `resend_after_minutes` keeps what that storyline has stored; null sent clears it; less than a
  minute, or no number, is refused.
- **Guarded by:** `tests/test_storylines_api.py::test_an_old_page_keeps_when_the_look_is_sent_again`,
  `::test_an_outage_shorter_than_a_minute_is_refused`.

### A page left open from before a light could be left on, and door lights set right
- **Scenario:** a Chapters or a Settings page loaded on 0.27.0 is still open after the update to 0.28.0 and saves, after somebody
  has switched on **Leave on a light that somebody switches on** or **And set right the lights that are left alone**.
- **Catch:** both are plain switches whose default is off, so a save that wrote the body as sent would have switched them off.
- **Rule now:** a save without the key keeps what the chapter, or that storyline, has stored; a page that sends it changes it.
- **Guarded by:** `tests/test_leave_on.py::test_a_page_from_before_the_switch_keeps_it`,
  `tests/test_storylines_api.py::test_an_old_page_keeps_whether_the_lights_left_alone_are_set_right`.

### A page left open from before the calendar words, and from before "as last known"
- **Scenario:** a Settings page loaded on 0.28.0 is still open after the update to 0.29.0 and saves, after somebody has given
  "Group in" its calendar words. Or a Planner pane from before saves a day that was taken as last known.
- **Catch:** the conditions are stored whole, so the save would have emptied both lists of words, and `Cadence: Vacant` would
  have switched nothing from then on, with nobody told. The day would have lost the mark that it is still to be judged again.
- **Rule now:** a condition sent without `on_words` or `off_words` keeps what is stored under its id, each list on its own
  (`routes._keep_condition_words`); `[]` sent clears, and a condition new to the list keeps nothing. This comes before the list
  is checked, so a word kept in one list and sent in the other is refused like any other (400, `"Group in": "Occupied" is in
  both lists`). A stored word in both lists still loads and saves. The day's decision is the server's (below), its mark with it.
  A condition stored by 0.28.0 loads with no words, and is not rewritten at start.
- **Guarded by:** `tests/test_named_conditions_api.py::test_a_page_from_before_the_words_keeps_them`,
  `::test_a_word_in_both_lists_is_refused`, `::test_a_stored_word_in_both_lists_still_loads_and_saves`,
  `tests/test_calendar_last_known.py::test_a_page_from_before_this_release_keeps_the_mark`,
  `tests/test_old_documents.py::test_a_named_condition_from_before_the_words_loads_with_none`.

### A page left open from before an end could wait for a quiet building, and before the storyline's default
- **Scenario:** a Settings page loaded on 0.29.0 is still open after the update and saves, after somebody has picked a
  default beneath every day. Or a Templates page or a Planner pane from before saves a template whose Evening ends when
  the building is quiet.
- **Catch:** the settings and the places are stored whole, so the save would have taken the default from every day, or the
  end from the evening, whose lights would then have stayed on all night.
- **Rule now:** a settings save without `default_chapter` keeps what that storyline has stored; null clears it, and an
  empty choice is stored as null. A place sent with no `end` keeps the stored one, its quiet minutes with it (as before:
  "A page left open from before the default and the ends"). A document from before loads, and is stored as it was:
  `quiet_minutes` is a key only where it is set.
- **Guarded by:** `tests/test_storyline_default.py::test_a_settings_save_without_the_key_keeps_the_stored_default`,
  `::test_an_empty_choice_is_stored_as_none`, `::test_settings_from_before_have_none`,
  `tests/test_quiet_end_api.py::test_a_page_that_sends_no_end_keeps_the_stored_quiet_end`,
  `tests/test_old_documents.py::test_a_start_from_before_quiet_ends_loads_with_no_minutes`.

### An upgrade that takes something away and says what it was
- **Scenario:** 0.31.0 has no auto mode. The hours, the switch in Home Assistant, a day's and a rule's own choice, and "Off today" are
  stored in the settings of each storyline, in planned days, in the runtime record and in the journal.
- **Catch (would have):** the settings are written from the model at the first start, and the model no longer knows the fields: the
  hours would have gone before anything could name them. Another storyline's settings are in a document of its own, which has no
  version; and as soon as the fields are no longer a storyline's own, its view shows the first storyline's hours as if they were its.
- **Rule now:** the step (`migrate._v2_to_v3`) comes before the settings are read or written by anything else, reads the documents as
  they are stored, and takes every storyline in turn, the first one first, through its own view. Each storyline's Activity says what was
  taken out of it: the hours and the switch, today and the days to come, the rules; one that always drove is told nothing. Nothing of
  it is stored afterwards.
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_the_upgrade_says_once_what_it_removed_for_each_storyline`,
  `::test_the_upgrade_names_every_day_and_rule_that_loses_its_choice`, `::test_a_storyline_that_always_drove_is_told_nothing`,
  `::test_nothing_of_auto_mode_is_stored_after_the_upgrade_or_after_an_old_pages_save`,
  `tests/test_old_documents.py::test_documents_of_0_30_load`.

### That upgrade stopped half-way
- **Scenario:** the add-on is stopped, or the disk is full, after some of the documents were rewritten.
- **Catch (would have):** said first, the lines would have been said again at the next start; said last, the days already rewritten
  would never have been named.
- **Rule now:** the documents and the lines go into the store in one transaction (`Store.together`), the settings' new version among
  them: an upgrade that was stopped has not begun. Once the version is there the step never runs again; a settings file put back from
  before is upgraded again, and what is in it is said again.
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_an_upgrade_stopped_half_way_ends_as_a_clean_one_and_says_it_once` (stopped
  at each of its writes), `::test_a_store_already_upgraded_is_not_touched`,
  `::test_only_what_holds_something_of_it_is_written_and_where_it_was`,
  `::test_a_settings_file_put_back_from_before_is_upgraded_again`, `::test_a_stored_value_that_makes_no_sense_stops_nothing`.

### The next version's upgrade, on a store that has had that one
- **Catch (would have):** the step ran whenever the store was not at the newest version, and not only from a version below its own. At
  the next change of the settings' shape it would have run on a store without auto mode, and told every storyline that auto mode had
  nothing to go by there.
- **Rule now:** each step asks for its own version (`if version < 3`), as the two before it do.
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_the_next_version_does_not_run_this_step_again`.

### Hours that counted for nothing
- **Scenario:** a storyline was set to go by its switch in Home Assistant and had hours but no switch; or by its hours, and had a switch
  but no hours.
- **Catch (would have):** auto mode never came on there by itself, and now Cadence drives its lights all day; but it was told only that its
  hours were removed: that was judged by whether it had anything, not by what it went by.
- **Rule now:** judged by the source: hours for "schedule", the switch for "entity", one of the two for "either". Such a storyline is told
  both: what was removed, and "Auto mode had nothing to go by here, so by itself it never switched this storyline on. Cadence now drives
  its lights all day." The first wording was "never drove its lights", which the upgrade cannot know (see "Known and accepted").
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_what_a_storyline_is_told_goes_by_what_it_had` (every combination).

### "Off today" in force at that upgrade
- **Scenario:** somebody pressed "Off today" at 19:00, and Cadence is updated at 22:00.
- **Catch (would have):** dropped with the rest, the lights would have come on in the middle of what it was pressed for. And the date
  it was for is the building's: told in UTC, "today" is over in the evening.
- **Rule now:** it becomes the switch, off for the rest of today, from the moment of the upgrade, by the building's clock (the
  runtime record's `place`). It comes back by itself as that does (the first fixed change of the next morning, not midnight). One for
  another date, and "on", mean nothing any more and go.
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_off_today_in_force_at_the_upgrade_is_still_off`,
  `::test_a_second_storyline_off_today_is_still_off_and_comes_back`.

### A page, a card or a script from before auto mode went
- **Scenario:** a page left open saves the settings, a day or a rule with the old fields; a card or a script sends the command `auto`.
- **Rule now:** the save goes through and the fields are not stored. The command and the route `/engine/auto` are unknown like any
  other: "Unknown command 'auto'", in Activity and as the last command's answer, and nothing is switched.
- **Guarded by:** `tests/test_upgrade_from_auto_mode.py::test_a_page_from_before_saves_settings_a_day_and_a_rule_without_harm`,
  `::test_the_old_command_and_route_are_unknown`.

### Going back a version
- **Scenario:** 0.19 cannot read templates saved by 0.20.
- **Rule now:** none in code. The changelog says so, and an update is installed with a backup.
- **0.24.0 to 0.23.0:** 0.23.0 loads everything and ignores `after_midnight`, so a chapter marked after midnight starts on its
  own date's small hours instead of the next day's; Resume only ends the hold again. Nothing is lost on the way back.
- **0.25.0 to 0.24.0:** 0.24.0 loads everything and ignores `light_lux` and `light_not_before`, so a chapter with a light level
  starts at its sun time; a template or a day saved while on 0.24.0 loses the two keys; and the fault of "A row of last night
  that its night's hold kept waiting past midnight" comes back (on a template with both a start marked after midnight and a
  chapter hold). A chapter running that started by light is not replayed by 0.24.0 (it replays `triggered` onto rows that wait,
  and this one does not), so 0.24.0 reads it as not started until its sun time: the chapter before it comes back, with its look sent
  once, until then (read from the code, not tried).
- **0.26.0 to 0.25.0:** a rule that uses a named condition stops 0.25.0 from starting: its settings do not read (`kind:
  "named"` is not a kind it knows), so the engine is not built. A template or a day whose chapter has a music choice using one
  does not read either, and every tick fails while that template is the day's. A look's `conditions` are ignored, so the
  look is chosen by the rest of its `when`, and one with only named conditions counts as a look with no condition (the
  default, when it is the last such), and a chapter saved while on 0.25.0 loses them. The list of conditions,
  `by_hand/main`, the runtime's `hand_seen` and a decision's `ahead` and `set` are ignored (the settings, the runtime record
  and a day drop theirs when 0.25.0 next writes them; `by_hand/main` stays as it is). So take every named condition
  out of rules and music choices before going back. Read from the code and tried on an export of 0.25.0 (a stored named rule
  and a stored music choice), not on a building.
- **0.27.0 to 0.26.0:** everything loads, storylines made in the app included. 0.26.0 does not know a storyline's own dry run,
  so one that is in it **goes live** there with its next look: remove it, or put the whole site in dry run, first. (The key
  stays on the document, so coming forward again it is in dry run again.) `resend_after_minutes`, `runtime/alive` and
  `applied.fade_ends` are ignored, and the first is dropped when 0.26.0 next saves the settings. Tried on an export of
  0.26.0 with a storyline in dry run, with the site in dry run, and with the storyline removed; not on a building.
- **0.28.0 to 0.27.0:** everything loads. `leave_on`, `resend_left_alone`, the lamps' `left_on` and `theirs`, and `up` and `cut` in `runtime/alive`, are
  ignored, and each is dropped when 0.27.0 next writes the document it is in. So after coming forward again the switch of every
  chapter saved meanwhile, and that of the settings if they were saved, is off. A lamp that was left on stays changed by hand
  until the next look. Tried on an export of 0.27.0, with two storylines; not on a building.
- **0.29.0 to 0.28.0:** everything loads. The calendar words are ignored: `Cadence: Occupied` is an event like any other, and a
  condition by hand only goes by its switch alone. They are **gone** once 0.28.0 saves the settings, from whatever page (a rule
  moved is enough), so after coming forward again they have to be typed again. A day a calendar pick had taken is judged again
  on 0.28.0's first tick when it is still open, and goes to what its rules say without the pick (Activity says so); when it is
  fixed it stays, its reason still naming the pick. A day taken as last known stays until the calendar answers, without the
  words. `calendar_says` and `judged_on` are dropped when 0.28.0 next writes the runtime record, a decision's `last_known` when
  it next writes that day. Tried on an export of 0.28.0 with the tests' Home Assistant, a day open and fixed, with and without a
  save of the settings; not on a building.
- **0.30.0 to 0.29.0:** a template with an end when the building is quiet **does not load** there, nor does a day whose own chapters
  have one: `quiet` is no kind 0.29.0 knows. One such template is enough, also one that no day runs, because the templates of a storyline
  are read together: from the start of the day's last chapter on every tick fails before it sends anything; while the day may still
  change every tick fails after it has sent; the storyline's entities are not posted, and the Templates page and the Planner cannot load.
  So give every such chapter another end, or none, before going back. The default beneath every day is ignored, and gone once 0.29.0
  saves the settings. A chapter that was fading out reads as on, at the default's level, until the next chapter. Tried on an export of
  0.29.0 with the tests' Home Assistant; not on a building.
- **0.31.0 to 0.30.0:** **put the settings saved before the update back first** (the backup taken with it), or set Auto mode again in
  0.30.0's Settings, for each storyline. Everything loads without that, but **Cadence there drives nothing on ordinary days** until it is
  done: the hours, the switch and the "always" are gone, and with none of them auto mode is off, except on days that run only when
  occupied and in away periods. Nothing is kept for the way back, as the owner accepted. The switch (`pause`) is ignored, and dropped
  when 0.30.0 next writes the runtime record: a storyline that was off is on once auto mode is. Coming forward again the upgrade runs
  once more if 0.30.0 has saved the settings meanwhile. Tried on an export of 0.30.0 with the tests' Home Assistant; not on a building.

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

### Resume left the changed light as it was
- **Scenario:** a chapter holds until the next chapter; one light is switched off from the lighting system's own app and
  Cadence holds; a few minutes later someone presses Resume on a card. Seen on a building on 2026-12-22.
- **Catch:** Resume only cleared the hold. Nothing was sent, and the light stayed off until the next chapter.
- **Rule now:** a person's Resume (the `resume` / `release` command from Home Assistant and the cards, and **Resume
  automation now** on the Now page, both through `look_back.resume`) ends the hold as before and asks the next tick to
  put the running chapter's look back at once, as a look applied by hand is (`Send.quick`): by the branch of the
  tick a timed hold's fade back takes when its minutes are up, with all its limits (Cadence switched off, an empty or emptying
  building, a look only noted, a template change waiting, no chapter running: nothing is sent, nor tried again later; a
  dry run logs; the music is left as it is; a lamp left alone stays left). A timed hold's own fade back keeps the
  chapter's fade. The first build of 0.24.0 sent Resume's look over the chapter's fade (20 minutes on most chapters of the
  building it was made for): a light switched off and then resumed crept back, and staff would have taken it for nothing
  having happened. Activity says "Resumed: back to '`<chapter>`' · `<look>`" after the
  "Manual hold released from …" line; the journal's `hold_released` with `why: "resume"` is as before. `hold.release`
  itself is unchanged: every other way a hold ends (the next chapter, a timed hold's own minutes, Away, a template
  change, the building coming into use or emptying, a look applied by hand) does what it did. A release with no hold in
  force asks for nothing. The look is the one the tick finds running: a chapter carried from yesterday or marked after
  midnight is dated by its own day, the default's is the default's.
- **Guarded by:** `tests/test_resume.py` (`::test_resume_puts_the_chapters_look_back_at_once`,
  `::test_resume_from_the_panel_does_the_same`, `::test_resume_does_not_start_the_music_again`,
  `::test_resume_sends_nothing_while_cadence_is_off`, `::test_resume_sends_nothing_into_a_building_fading_off`,
  `::test_resume_sends_nothing_after_a_lamp_switched_on_in_an_empty_building`, `::test_resume_in_a_dry_run_only_logs`,
  `::test_the_look_put_back_is_not_a_change_by_hand`, `::test_a_hold_that_ends_at_the_next_chapter_is_as_before`,
  `::test_a_timed_hold_running_out_is_as_before`, `::test_a_release_by_code_is_not_a_resume`,
  `::test_resume_with_no_hold_sends_nothing`, `::test_resume_pressed_twice_puts_the_look_back_once`,
  `::test_resume_on_a_chapter_carried_from_yesterday_puts_its_look_back`,
  `::test_resume_on_a_chapter_after_midnight_puts_its_look_back`,
  `::test_resume_under_the_default_puts_the_defaults_look_back`, `::test_resume_with_nothing_running_sends_nothing`,
  `::test_resume_on_one_storyline_leaves_the_other` (the main engine, with no hold, ticked first, sends nothing: the
  request is not shared by the engines), `::test_the_command_event_with_a_storyline_resumes_that_storyline`,
  `::test_resume_on_a_timed_hold_with_minutes_left_puts_the_look_back_once`,
  `::test_resume_just_after_a_timed_holds_own_fade_back_sends_nothing`, `::test_resume_on_a_chapter_that_carries_on_sends_nothing`,
  `::test_resume_on_a_chapter_that_puts_its_lights_back`, `::test_a_lamp_left_alone_stays_left_across_resume`), and
  `tests/test_hold_for.py` for the timed hold's own fade back.

### The keypads answering Resume's look
- **Scenario:** another keypad scene pressed at the wall holds the chapter; Resume puts the look back at once; the keypads
  answer (the other scene's LED goes dark, the look's lights) and the lights report in the press's context.
- **Catch (would have):** an LED change after Cadence's own press read as a change by hand would begin a new hold at once.
- **Rule now:** Resume's look sets the keypad LEDs' grace as any look does, `max(override_grace_seconds, the chapter's
  fade + 60 s)` from the press, the same as a look applied by hand; the press's light reports carry Cadence's own
  context. Once the look's LED has landed, a real change is a change by hand again.
- **Guarded by:** `tests/test_resume.py::test_a_wall_press_then_resume_with_the_keypads_answering`,
  `::test_the_reports_after_resumes_look_fall_in_the_grace_of_a_look_applied_by_hand`.

### Something else between Resume and the tick that puts the look back
- **Scenario:** Resume is pressed, and before the tick that would put the look back: a look is picked by hand, the lights are
  changed by hand again, or the next chapter starts.
- **Catch:** the look asked for would have been sent over the look someone had just picked, over a new hold, or as
  the old chapter's look in place of the new chapter's entry.
- **Rule now:** a look applied by hand drops the request (`by_request.look`); a hold in force on that tick stops the look
  as it stops any look, and the request is dropped (that hold then ends as any hold does); when the
  chapter changed, the new chapter comes up as at any chapter change, its look once over its own fade, and nothing says
  "Resumed". Resume a second before the next chapter, its tick in that second: the old chapter's look at once, then the
  new chapter's at its start, each once.
- **Guarded by:** `tests/test_resume.py::test_a_look_applied_by_hand_after_resume_stands`,
  `::test_a_hold_begun_again_before_the_tick_stands`, `::test_resume_as_the_next_chapter_starts_sends_only_its_look`,
  `::test_resume_one_second_before_the_next_chapter`.

### Resume while Home Assistant is not connected
- **Scenario:** Resume on the Now page while Home Assistant is not answering (a card's Resume comes through Home
  Assistant, so it cannot arrive then).
- **Rule now:** the hold ends at once, as before; the look waits for the first tick connected to Home Assistant and is
  sent once then, as a timed hold's end waits; if the chapter has changed by then, the new chapter's look comes up instead.
- **Guarded by:** `tests/test_resume.py::test_resume_while_home_assistant_is_away_puts_the_look_back_once_it_is_back`.

### A restart between Resume and the tick
- **Scenario:** Cadence stops or restarts after Resume was pressed and before the next tick (the press wakes the tick, so
  the window is a moment).
- **Rule now:** accepted (see "Known and accepted"). The release is saved; the look asked for is kept in memory only and is lost. The lights
  stay as they are, as Resume left them before 0.24.0, and the next look the schedule sends replaces them.
- **Guarded by:** `tests/test_resume.py::test_a_restart_between_resume_and_the_tick_leaves_the_lights`.

### Resume during the chapter's own fade in
- **Scenario:** the hold began while the chapter was still fading in; Resume a few minutes later.
- **Rule now:** the chapter's look at once (the hold stopped the first fade); no slow fade is under way afterwards. A timed
  hold's fade back in the same case takes the chapter's whole fade again, from where the lights are.
- **Guarded by:** `tests/test_resume.py::test_resume_puts_the_chapters_look_back_at_once` (the hold begins during the
  look's 20-minute fade in; the look goes out at once), `tests/test_hold_for.py` for the timed hold.

### Resume on the lights found on as run only when occupied started
- **Scenario:** run only when occupied starts with the lights on and nobody on the sensors; Cadence holds them (a hold that
  is not a change by hand and is never timed), and someone presses Resume.
- **Rule now:** when the chapter's look was never sent (only noted), nothing is sent, as before; when it was sent before
  the mode started, the look is put back at once: a person asked, the building is in use and its lights are on. The quiet
  time goes on as before either way.
- **Guarded by:** `tests/test_resume.py::test_resume_on_lights_found_on_with_nothing_sent_yet_sends_nothing`,
  `::test_resume_on_lights_found_on_after_the_look_was_sent_puts_it_back`.

### A change before the first tick has got through
- **Scenario:** an LED of a keypad lights while the engine hears Home Assistant and has not got through a tick yet: a storyline just added
  to a running site, a first tick that comes late or takes long, or every tick failing since the start.
- **Catch:** what runs is not worked out yet, so the change would have been judged against nothing and begun a manual hold until the next
  chapter. Until 0.30.0 it was passed over by the way: the question whether Cadence drives, which 0.31.0 took out, also answered no
  while there was no tick yet. In 0.31.0's making such a change began a hold for a while.
- **Rule now:** it is said for itself: until a tick has got through Cadence is not running the look (`overlays.why_not`: "Cadence has
  only just started"), and nothing is judged. At an ordinary start this covers nothing: the first tick is through before Home Assistant
  has connected. What is left open then is under "Known and accepted".
- **Guarded by:** `tests/test_restart_watch.py::test_a_change_before_the_first_tick_after_a_start_is_nobodys`.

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
  change waits for the next chapter (one of today's: see "Today's template is changed while yesterday's evening runs on"
  and "Today's template is changed while the default runs").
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
  chapters hold for 30 minutes after a change by hand: it fails when the rule (`by_hand and` in `hold.begin`) is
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
  start); with a waiting end that can come first, "until the chapter ends" (`until` none). A chapter with no end is
  announced as before, a past start of a held chapter included (a known quirk of holds, left as it was).
- **Then:** the next chapter's hard start was named even when the running chapter's own chapter hold could keep it back
  past that: Day (08:00 to 12:00) holds while the lounge is on, Lunch is armed from 10:00 with a hard start of 11:00, and a
  change at 10:30 was announced "until 11:00", though the hold ended only at 12:00 (or later, at a hold's own end).
- **Rule now, too:** while the running chapter has a chapter hold of its own, an armed next chapter's hard start bounds
  nothing: the end is named ("holding until 12:00"), as before hard starts were counted.
- **Guarded by:** `tests/test_chapter_ends.py::test_a_hold_is_announced_until_the_end_when_that_comes_first`,
  `::test_a_hold_with_no_end_in_sight_is_announced_as_before`,
  `::test_a_hold_ends_by_the_hard_start_of_a_next_chapter_waiting_for_its_condition`,
  `::test_a_hold_names_the_end_while_the_chapters_own_hold_can_keep_an_armed_next_back`.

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
  chapter", and the default's takeover ends it on the next tick: true between ticks only, see "Known and accepted").
  The tick works out the hold's end before anything in it can begin a hold.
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

### The keypad lights move while a look is still being sent
- **Scenario:** a chapter changes, or an evening begins to fade out to the default, whose look has two keypad scenes. The
  lights leave the old look with the first call, and its keypad light goes off before Home Assistant has answered the last.
- **Catch:** the look's keypad lights were expected to move only once every call had been answered. One that moved before
  that was judged as a change by hand: a manual hold began, which stops every fade. At a chapter change the building was held
  on the look just sent until the next chapter. In a fade-out the lights stood part-way for the fade's whole time. Older than
  the fade-out: any look could meet it, the new look's own light coming on quickly as well.
- **Rule now:** a look's keypad lights, those that go off and those that come on, are expected before its first call goes
  out. Another scene's keypad pressed in that moment is still someone's, and begins a hold. So does a light of the coming
  look that is lit and goes off in that moment: see "Known and accepted".
- **Guarded by:**
  `tests/test_hand_changes.py::test_the_keypads_answering_while_the_next_look_is_sent_begin_no_hold`,
  `tests/test_quiet_end.py::test_the_looks_own_keypad_light_going_off_while_the_fade_out_is_sent_is_not_a_change_by_hand`,
  `::test_a_fade_out_over_two_keypad_scenes_goes_on_when_the_looks_light_goes_off_between_them`, and for another scene's
  press `::test_a_timed_holds_end_or_a_resume_during_a_fade_out`.

### One press, two LED changes
- **Scenario:** pressing another scene drops the current look's LED and lights the other's.
- **Rule now:** one judging, one message.
- **Guarded by:** `tests/test_hand_changes.py::test_one_press_one_message`.

## Cadence switched off

One switch for each storyline, on or off, and off until somebody switches it on or "for the rest of today" (0.31.0). The tests are in
`tests/test_off_today.py`.

Entries elsewhere say of a Resume, a timed hold's fade back and the look after an outage that what Cadence being off stops is not
tried again later. That holds of each of them. The look comes all the same once Cadence is switched on, because switching it on
brings the look that is right then, by a rule of its own ("Switched on after another chapter has started").

A change to the rule for a night's end must visit `pause.fixed_changes` too: see "The end of a night is stated twice" under "Known and
accepted".

### Switched off in the middle of a tick
- **Scenario:** a chapter starts and its look is being sent; Home Assistant answers slowly; somebody switches Cadence off.
- **Catch (would have):** half the tick would have gone by "on" and half by "off", and the fades the tick began after the press would
  have run on, twenty minutes of them, with Cadence off.
- **Rule now:** the switch takes the lock the tick holds. It waits until the tick is through and then stops what that has begun.
  Within a tick there is one answer, judged before any step asks (`switch.paused`).
- **Guarded by:** `::test_a_press_in_the_middle_of_a_tick_waits_for_it_and_stops_what_it_began`.

### Lights changed between the press and the next tick
- **Catch (would have):** whether a change by hand is judged went by the last status, which still said that Cadence was driving: a
  light switched off a second after the press would have begun a manual hold.
- **Rule now:** what judges a change by hand asks the switch itself. A change waiting to be put back is not put back: "…: not put
  back, Cadence is off".
- **Guarded by:** `::test_a_change_by_hand_is_not_judged_from_the_press_on`,
  `tests/test_put_back.py::test_no_restore_when_cadence_no_longer_runs_the_look`,
  `tests/test_put_back_lamps.py::test_a_wait_that_ends_without_a_restore_leaves_the_lamp_by_hand`.

### Switched off while something fades, or waits
- **Scenario:** the evening is coming up over 20 minutes, with its lamps and its music, or its music waits for a delay, when
  Cadence is switched off.
- **Catch:** until 0.30.0 switching Cadence off for the day let a fade run on, though the cards said that everything stays as it is.
- **Rule now:** the fades of the keypad scenes, the lamps and the music's volume stop where they are, as under a manual hold, and
  music that waits for its delay is not started.
- **Guarded by:** `::test_it_stops_a_fade_under_way`, `::test_music_that_waits_for_its_delay_is_not_started`,
  `::test_run_only_when_occupied_stops_where_it_is`.

### Switched off while the evening fades out to the default
- **Scenario:** the building has been quiet, the evening is fading out, and Cadence is switched off half-way. Then people come back.
- **Catch (would have):** the fade was stopped, but the record went on saying that the evening was fading out: it would have ended
  when that fade was due, "the building stayed quiet", with a full hall, and switching Cadence on would have brought the night.
- **Rule now:** the mark of the fade-out goes with the fade: the evening runs on. Switched on again its look comes back, or, in a
  building that is still quiet, it fades out from where the lights are.
- **Guarded by:** `::test_switched_off_while_the_evening_fades_out_the_chapter_goes_on`,
  `::test_switched_on_in_a_quiet_building_the_evening_fades_out_from_there`.

### Lights stopped half-way down, and a template changed before the next tick
- **Scenario:** a building that runs only when occupied is fading off; somebody switches Cadence off and at once changes the template
  "from the next chapter".
- **Catch:** such a change puts lights that were stopped half-way back to where they were, and did not ask whether anything may be
  sent.
- **Rule now:** not while Cadence is switched off. Nothing is sent then.
- **Guarded by:** `::test_a_template_changed_before_the_next_tick_puts_no_light_back`.

### Switched on after another chapter has started
- **Scenario:** off in the afternoon, switched on at 20:00, in the evening's chapter.
- **Catch (would have):** the branch a person's Resume takes leaves a chapter that has changed to its own fade. After hours that is
  the usual case: whoever switches Cadence on would have seen nothing for 20 minutes.
- **Rule now:** switched on by hand, the look that is right then goes out at once, whichever chapter it is, and a chapter that
  started meanwhile starts its music. Coming back by itself a chapter takes its own fade, as every morning.
- **Guarded by:** `::test_ended_by_hand_the_look_comes_back_at_once`,
  `::test_a_chapter_that_started_meanwhile_comes_on_at_once_with_its_music`,
  `::test_off_today_sends_nothing_until_the_morning_and_then_the_chapter_comes_up`.

### Back by itself, and no chapter starts
- **Scenario:** a storyline that runs its default all day, with no chapter; or a morning whose first chapter is kept back by the
  hold of last night's. "The rest of today" is over and the chapter running is the one that ran when Cadence was switched off.
- **Catch (would have):** nothing is new to the tick, so nothing would have been sent, and what somebody changed meanwhile would have
  stayed: until the next chapter, or for good.
- **Rule now:** whenever Cadence is on again the look that is right goes out.
- **Guarded by:** `::test_a_day_with_nothing_fixed_ends_it_as_the_day_ends_and_the_look_comes_back`,
  `::test_a_morning_kept_waiting_by_last_nights_chapter_brings_that_ones_look_back`.

### Which morning ends "the rest of today"
- **Scenario:** pressed at 22:00, or at 00:30 with the evening still on; outside, where the day's first chapter is at dusk and what
  switches the lights off in the morning is the end of the night's chapter.
- **Catch (would have):** "the next day's first chapter" would have kept the lights outside on until the next dusk; and, pressed at
  00:30, the whole new day off, some 30 hours. The first build took a day's first fixed change for its morning's: where that is
  dusk, "for the rest of today" pressed at 10:00 brought the lights back the same evening. And with the first change after the press,
  whichever it is, a press at 10:00 on a day with chapters at 06:46, 07:30, 08:30 and 11:45 would be over at 11:45. Whether the
  morning had begun was then read from the timetable: a chapter that came by light at 06:50, twenty minutes before its sun time, or
  one that a sensor had started, did not count, and a press at 07:00 was over the same morning. And a chapter that waits has its hard
  start recorded by the first tick after it, at the time it was due: pressed at 07:00:20, before that tick, the page said "off until
  11:45", and a few seconds later the morning after.
- **Rule now:** the first fixed change of the next morning, that is, before noon: a start by the clock or the sun, or such an end of
  the chapter that runs on after midnight. It is still this day's own morning when none of the day's chapters had started since
  midnight, by the clock, by light or by a sensor, as they really started; one that waits has started by its hard start, whether or not
  a tick has recorded it. What starts after the press moves nothing. With nothing fixed before noon on either day, midnight: the rest
  of today, and no more. A chapter that another takes over from does not end by its end, and an end at 00:00 is the evening's.
- **Guarded by:** `::test_when_a_pause_ends`, `::test_what_a_fixed_change_is`, `::test_pressed_after_midnight_it_ends_that_same_morning`,
  `::test_outside_it_ends_at_the_sunrise_that_ends_the_night`,
  `::test_outside_pressed_by_day_the_lights_stay_off_that_evening`,
  `::test_its_end_goes_by_the_days_own_chapters_on_away_lights_too`, `::test_tomorrows_template_changed_during_it_moves_its_end`,
  `::test_a_press_between_a_hard_start_and_the_tick_that_records_it_says_what_that_tick_says`.

### A hard start after midnight that never comes, and "the rest of today"
- **Scenario:** Breakfast at 06:46, Evening at 18:30 with a set end at 02:00, and Late, which waits for a sensor from 21:00 with a
  hard start at 01:00 and is not marked **After midnight**. The sensor stays quiet. "For the rest of today" is pressed at 22:00.
- **Catch:** the switch said "off until 06:46", but at 02:00 the evening ended, and with Cadence off its look stayed on all night.
  The forecast took a chapter that waits as started by its hard start, whenever that is; the tick starts one on its own date only
  (see "A marked start, a waiting start that is not marked, and a marked start on a change of clock"). So Late, which never came,
  was taken to take over from the evening before its end. With a set end of its own at 06:00 it was Late's end that counted: at
  06:00 Cadence was back on, and the evening's look went out until Breakfast.
- **Rule now:** a chapter counts as started by its hard start only where the tick would start it: before the midnight that ends its
  day, or marked after midnight. One answer (`pause._started_by`) says so for the day's own chapters, for which chapters are of the
  night, and for which takes over from which. The two say "off until 02:00" and "off until 06:46".
- **Guarded by:** `::test_when_a_pause_ends`, `::test_what_a_fixed_change_is`,
  `::test_a_hard_start_after_midnight_that_never_comes_changes_nothing_of_the_night`.

### Off for days, then "for the rest of today"
- **Catch (would have):** counted from the first press, the rest of that day was over long ago: Cadence would have come back on at once.
- **Rule now:** a change of the way it is off counts from then. Nothing is sent by it.
- **Guarded by:** `::test_the_rest_of_today_counts_from_when_it_was_asked_for`,
  `::test_off_can_be_changed_to_off_for_today_and_back_without_anything_sent`.

### A restart while it is off, or over its end
- **Rule now:** it is stored, only while it is off. The first tick, before Home Assistant has answered, already finds it off; when the
  morning came while Cadence was stopped it says "Cadence is back on" and the look goes out on the first connected tick. A stored
  switch that cannot be read is on, and so is one whose time is in no time zone: every tick would have failed on comparing it.
- **Guarded by:** `::test_it_survives_a_restart`, `::test_one_whose_end_came_while_cadence_was_stopped_is_over_on_the_first_tick`,
  `::test_switched_off_without_today_it_stays_off_over_two_midnights_and_a_restart`,
  `::test_a_stored_switch_that_cannot_be_read_is_on`.

### A day whose template cannot be read, while Cadence is off
- **Scenario:** a stored template is damaged: today's as somebody switches Cadence off, or tomorrow's while it is off for the rest of
  today.
- **Catch (would have):** the page was answered with an error and nothing was switched off; and every tick failed on tomorrow, which
  the tick does not otherwise ask for as long as a chapter of today's is still to come. The first answer to that passed over whatever
  went wrong, a fault in Cadence's own working out of the day included: "off until 00:00", and nobody would have known why.
- **Rule now:** a day that cannot be read has no fixed change (`switch._own_rows`): a document that does not read, and nothing else. A
  fault in choosing the template or in working out the rows comes out, with nothing half switched. A damaged
  document never keeps Cadence from being switched off; the rest of today is then over at midnight, until the template can be read
  again. The page and the cards are answered by the same code (`switch.use`). (The tick itself does fail on
  such a tomorrow, once today's last chapter has started: see "A template for tomorrow that cannot be read" under "Known and accepted".)
- **Guarded by:** `::test_it_can_always_be_switched_off`,
  `::test_a_template_of_tomorrows_that_cannot_be_read_does_not_stop_the_ticks`,
  `::test_a_day_whose_plan_is_no_document_has_no_fixed_change_either`,
  `::test_a_fault_of_the_code_is_not_taken_for_a_day_that_cannot_be_read`.

### The switch asked for with true or false
- **Scenario:** a script or a page sends `mode: off` without quotes, which is `false`.
- **Catch:** the command took it as off; the route refused it with a 422 of its own, before the switch was asked.
- **Rule now:** the route lets any value through (`SwitchBody`), and none, and `switch.use` judges it for both, in the same words.
- **Guarded by:** `::test_the_command_and_the_route`.

### Whose switch it was
- **Scenario:** a site with an indoor and an outdoor storyline; somebody switches one of them off from a card, or changes its template
  while it is off.
- **Catch:** the answer was "Cadence is off" whichever it was, though each has a switch of its own; and the pages, which had begun to
  name the storyline by a rule of their own, said it otherwise than the server. The first words for it, "Exterior is off", read as the
  lights outside being off, when they stay as they are.
- **Rule now:** what is off is always Cadence. The server words how the switch stands, in one place (`switch.words`): "Cadence is
  off until 06:46", and on a site with more than one storyline that runs "Cadence is off for Exterior until 06:46". The pages say it by
  the same rule (`CadenceSwitch.tsx`). On the cards the storyline's name stands beside the words. Activity names none: its lines are
  kept and shown for each storyline.
- **Guarded by:** `tests/test_site_storylines.py::test_the_switchs_answers_name_the_storyline_when_the_site_has_more_than_one`.

### The second press of a double-click on "For the rest of today"
- **Scenario:** on Now, on a phone, the switch is pressed and then **For the rest of today** is tapped twice.
- **Catch:** the first tap closed the question, which stands at the middle of the window, and the second landed on what was beneath
  it: **Re-apply current chapter**, a look, **Resume automation now**. Scenes went out and music started again, or a hold ended, with
  Cadence just switched off. The switch had a guard of its own, which knew only its own place on the page.
- **Rule now:** a pop-up that closes by a press on it (`Dialog`: a choice, the X, the backdrop) has the page swallow every press for
  half a second, as a change of page does, by the same listeners (`swallowPresses` in `api.ts`). So it holds of every pop-up.
- **Guarded by:** by hand: in headless Chrome at 390 pixels, with **Re-apply current chapter** scrolled under the choice, two presses
  80, 200 and 350 ms apart sent the look before and send nothing now.

### Switched off "until I switch it back on", in front of a wall tablet
- **Scenario:** Cadence is switched off from a phone, until somebody switches it on. The wall tablet's page has the tablet card and its
  toggle, and no other Cadence tile.
- **Catch:** the toggle said "Off", and there was nothing to press: nobody at the wall could end it.
- **Rule now:** while Cadence is off the toggle offers **Switch on**, which asks nothing, as Resume. It is sent and waited for as every
  press on a card is, and a refusal, or no answer in six seconds, is said on the tile (`station-cadence-tablet` 1.4.1).
- **Guarded by:** the checks of `test/harness-tablet.html` in the cards' repository.

### A command that said the opposite
- **Catch (would have):** the first build called the command `pause`, so `pause` with `on` switched Cadence off. The cards and
  anybody's scripts would have been written against that.
- **Rule now:** the command, the route and the code are named for what Cadence then is: `switch` with `on`, `off` or `off_today`.
- **Guarded by:** `::test_the_command_and_the_route`, `::test_there_is_no_command_that_says_the_opposite`.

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
  a new look or chapter, Cadence switched off, the building emptying, Home Assistant away or back, and a stop.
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

### Somebody wants light where the look has none
- **Scenario:** in the small hours somebody switches on a lamp the chapter has off, at its own switch, on a chapter that puts its
  lights back.
- **Catch:** it was put out ten seconds later, and again the next two times: they stood in the dark until Cadence gave up. The
  put-backs were used up as well, so the next change to anything else was not put back.
- **Rule now:** a switch on the chapter (`leave_on`, off by default). With it such a lamp is left on and marked as on a chapter
  that carries on, until the next look; nothing is counted, also past the limits. Only a lamp that went from off to on, and
  whose target is off: one the look has on is put back whatever was done to it, one that never went off when it was asked to
  and is then dimmed is put back, and one still fading to off is put back on its way.
- **Guarded by:** `tests/test_leave_on.py::test_a_light_the_look_has_off_is_left_on`, `::test_the_next_look_takes_it`,
  `::test_a_light_only_the_default_beneath_has_off`, `::test_under_the_default_itself`,
  `::test_it_is_left_on_past_the_limits_too`, `::test_a_lamp_the_look_has_on_is_put_back`,
  `::test_a_lamp_the_look_has_on_that_stayed_off_is_put_back`,
  `::test_dimmed_while_it_was_to_be_off_is_not_switched_on`, `::test_a_lamp_on_its_way_to_off_is_put_back_on_its_way`,
  `::test_a_lamp_that_is_off_all_along_is_left_on_during_the_fade`,
  `::test_without_the_switch_it_is_put_back_and_counted`.

### A light left on, then switched off again
- **Catch:** marked by hand until the next look, it would not have been looked at the next time somebody switched it on, and
  Activity would have said nothing.
- **Rule now:** off, it is where the look has it, so its mark goes: at its report, when the change is judged (switched on and off
  within the two seconds: nothing is said), and at a reconnect. Which lamps were left on is saved, so a restart changes nothing.
  A Try or a preview makes the mark the press's own, and the next look forgets which were left on: a lamp it has on is then
  put back when somebody switches it off.
- **Guarded by:** `tests/test_leave_on.py::test_switched_on_as_often_as_people_like`, `::test_on_and_off_again_at_once_is_nothing`,
  `::test_a_look_that_has_it_on_takes_it_whole`,
  `::test_switched_off_again_while_cadence_could_not_hear`, `::test_across_a_restart`,
  `::test_a_press_in_the_app_makes_it_the_presss_own`.

### Switched on a moment after Cadence put it out
- **Catch:** the judging looks at the three seconds before a change, and found Cadence's own switching off in them: from on, to
  off, to on read "changed", which is not "switched on", and the lamp would have been put out again.
- **Rule now:** the report that marks the lamp says whether it went from off to on, not the judging's summary of those seconds.
- **Guarded by:** `tests/test_leave_on.py::test_switched_on_just_after_cadence_put_it_out`.

### A light left on while another is put back
- **Rule now:** it is in no wait, so no put-back sends to it, whichever came first, and it does not make the wait longer.
- **Guarded by:** `tests/test_leave_on.py::test_another_lamps_put_back_does_not_touch_it`,
  `::test_a_keypad_scene_is_put_back_as_before`.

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
- **Catch:** the hand watch reads the lamp groups to watch their switches, and `sender.send` asks for it after the keypad
  scenes are pressed and before the look is recorded. The error escaped `sender.send`, the look was never recorded, and the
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

## Who a sensor sees

### A sensor that has nothing to say
- **Scenario:** a motion sensor, or every sensor of a group, becomes unavailable; or Home Assistant goes away while the
  last thing the sensor said was "on", or "off".
- **Catch:** 0.29.0 went by what it had. Becoming unavailable is a change of the sensor, so with nothing remembered it
  read as motion for the chapter's minutes; and while Home Assistant was away a chapter could start on a stale "on", or
  end on a stale "off".
- **Rule now:** one reader (`sensors.seen`) answers seen, not seen, or no opinion. Unavailable, unknown, an empty or
  missing group, a group with no member that can be read, and any sensor while Home Assistant is not connected: no
  opinion. Motion remembered from before still counts for the chapter's minutes. Beyond them a look by motion, a start on
  motion and an end on motion wait for the connection, or for their latest time. What a sensor says while Home Assistant
  is not connected is not remembered. A ruled change for every building.
- **Guarded by:** `tests/test_quiet_end.py::test_an_entity_that_is_on_off_or_gone`,
  `::test_a_group_with_nothing_to_read_has_no_opinion`, `::test_home_assistant_not_connected_has_no_opinion`,
  `::test_a_motion_sensor_that_has_just_gone_unavailable_has_no_opinion`,
  `::test_an_end_on_motion_waits_while_home_assistant_is_not_connected`,
  `::test_what_a_sensor_says_while_home_assistant_is_not_connected_is_not_remembered`.

### A group as the sensor that sees people
- **Scenario:** a chapter's motion sensor, or the sensor of an end when the building is quiet, is a group: the hall
  cleared at 21:00, the lounge at 21:40. Or the group is on only when all its sensors are.
- **Catch:** a chapter's motion read the group's id as if it were an entity, which Home Assistant does not have, so there
  was never any motion; its members did not wake the tick, and a visit that began and ended between two ticks was missed.
  Quiet counted from any one member would come too soon.
- **Rule now:** the group is read by its own rule (any, or all), and it has been quiet since the latest change of any member.
  (For "all" that can be a member that has just come on, which errs towards staying longer.) Its members
  are watched, and someone seen is remembered under the group, only when the group as a whole is on. People read the name
  of the first member that is on.
- **Guarded by:** `tests/test_quiet_end.py::test_quiet_is_counted_from_the_latest_change_of_any_member`,
  `::test_a_group_of_mode_all_is_off_when_one_member_is`, `::test_a_chapter_whose_motion_sensor_is_a_group_sees_motion`,
  `::test_with_nothing_remembered_a_groups_hold_counts_from_its_last_change`,
  `::test_someone_seen_by_a_group_between_two_ticks_wakes_the_tick_and_is_remembered`,
  `::test_one_member_of_a_group_of_mode_all_is_not_motion`, `::test_a_default_whose_motion_sensor_is_a_group_sees_motion`,
  `::test_the_presence_cause_is_worded_as_before`.

### One sensor of a group drops out
- **Scenario:** the lounge has been empty since 20:00. Somebody is in the hall, and at 22:00 the hall's sensor becomes
  unavailable. Or, at 02:00 in a dark building and with nobody remembered since a restart, a sensor's battery dies.
- **Catch:** the group was read from the lounge alone, "quiet since 20:00", so the lights began to go down on whoever was in
  the hall at once, without the quiet minutes. (Found by the simulation of a night that ends when the building is quiet.)
- **Rule now:** a sensor that drops out changes state at that moment and counts from then: the group is quiet since the latest
  change of any of its members, readable or not, so the quiet minutes begin at 22:00. Whether somebody is seen still goes by
  the members that can be read. A chapter's motion does not take the dropping out for somebody seen: with nothing remembered
  it counts from the members that can be read, so no look for motion comes up for a dead battery. (A sensor that keeps
  dropping out and coming back: see "Known and accepted".)
- **Guarded by:** `tests/test_quiet_end.py::test_a_sensor_that_drops_out_counts_from_when_it_did`,
  `::test_quiet_is_counted_from_the_latest_change_of_any_member`,
  `::test_with_nothing_remembered_a_sensor_that_drops_out_of_a_group_is_not_motion`.

### Someone seen between two ticks
- **Scenario:** somebody passes the sensor and has gone again before the next tick: under yesterday's evening, whose
  sensor no chapter of today names; or the sensor is the building's presence sensor or the Away sensor as well.
- **Catch:** a sighting was remembered only for the building's own sensor and today's chapters, and not at all when "run
  only when occupied" or Away took the report first. The visit was lost, and the look by motion never came.
- **Rule now:** `wakes.heard` goes through the motion sensors once, the building's, those of today's and yesterday's
  chapters and of the defaults, before anything returns. A ruled change for every building.
- **Guarded by:** `tests/test_quiet_end.py::test_someone_seen_between_two_ticks_under_yesterdays_chapter_is_remembered`,
  `::test_a_motion_sensor_that_is_the_buildings_presence_sensor_too_is_remembered`,
  `::test_a_motion_sensor_that_is_the_away_sensor_too_is_remembered`.

## Chapters that end

### A restart after a waiting end fired
- **Scenario:** a chapter's end waits on a sensor (a door going quiet), the end comes at 10:00 and the chapter's look is
  gone. The door is open again and someone walks by when Cadence restarts.
- **Catch:** a chapter whose end is only "the sensor is quiet now" would be current again, with its motion look, as soon
  as the sensor said otherwise: an ended chapter brought back by a restart.
- **Rule now:** an end that came is remembered in the runtime record (`ended`, keyed like `triggered`, kept for today
  and yesterday) and replayed onto the row at every resolve. A restart sends nothing for the chapter. A chapter with the
  same id on the template the day moves to stays ended that day, as a started chapter stays started, and an end
  remembered for one chapter is no end of another that has none.
- **Guarded by:** `tests/test_chapter_ends.py::test_an_end_that_fired_survives_a_restart`,
  `::test_ended_is_kept_for_today_and_yesterday_only`, `::test_an_end_that_came_stays_through_a_template_change`,
  `::test_an_end_that_came_does_nothing_to_a_chapter_with_no_end`.

### A start beats an end
- **Scenario:** a chapter's end waits on a sensor, and the next chapter starts at 12:00 while it has not come.
- **Catch:** the old chapter's end armed after the next one has started would end the wrong chapter, or fire a line in
  Activity for a chapter that is not running.
- **Rule now:** an end is armed only for the chapter that is current, and only from its `earliest`. A start that comes
  first takes over and the end is never used.
- **Guarded by:** `tests/test_chapter_ends.py::test_a_start_beats_an_end`,
  `::test_a_waiting_end_is_not_armed_once_the_next_chapter_starts`.

### Re-applying the current chapter after an end
- **Scenario:** Day ends at 12:00, there is no default, and nothing is current until Evening at 18:00. Someone presses the
  Now page's "apply again" button, or a card sends the `apply` command naming no chapter.
- **Catch:** a look applied by hand with no chapter named took the latest chapter started today, which knows nothing of
  ends: the ended chapter's look was sent again, and its music started.
- **Rule now:** with no chapter named, the chapter applied is the one running at that moment: one of today's, yesterday's
  after midnight, or the default. After an end with no default there is none, and the answer is the one before a day's
  first chapter: "Nothing to apply", nothing sent, no music.
- **The same, just after the end, before the next tick** (up to `tick_seconds`, 15, later): a press that went by what the last
  tick had found sent the ended chapter's look and its music once more, and the next tick, which finds nothing current,
  undid neither. The cause was two answers to "what runs now", the tick's and the press's. There is one now,
  `timetable.what_runs`: the tick asks it, and so does the press, afresh, under the lock. It holds for a start, an end that
  waits, midnight and the time before the first tick as well.
- **Guarded by:** the `just_after` tests, `::test_a_quiet_end_is_judged_as_the_tick_judges_it` and
  `::test_a_press_and_a_tick_at_one_moment_give_one_answer` in `tests/test_apply_by_hand_after_midnight.py`;
  `tests/test_chapter_ends.py::test_apply_again_after_an_end_finds_nothing_to_apply`,
  `::test_apply_again_with_no_ends_answers_as_before`, `tests/test_schedule.py::test_a_row_with_no_end_resolves_as_before`.

### An end at or before the start, and a hard end already past
- **Scenario:** an evening chapter that starts at 23:30 ends at 02:00, or at sunrise; a waiting end's `earliest` is
  21:00 on a chapter that starts at 23:00; a chapter that waits for the building to be asleep starts at 22:30 although
  its hard end was 22:00.
- **Catch:** an end read on the chapter's own date falls before the start, and the chapter would never run, or end
  before it began.
- **Rule now:** an end (and an `earliest` or `latest` of one) at or before the chapter's start, or its nominal time while
  the start is not known, is the next day's. A hard end that passed before the chapter began ends it as it begins.
- **Guarded by:** `tests/test_schedule.py::test_a_clock_end_at_or_before_the_start_is_the_next_day`,
  `::test_a_sunrise_end_on_an_evening_chapter_is_tomorrows_sunrise`, `::test_a_waiting_end_is_pending_with_its_latest`,
  `tests/test_chapter_ends.py::test_an_earliest_at_or_before_the_chapter_is_the_next_morning`,
  `::test_a_hard_end_passed_before_a_late_start_ends_it_as_it_starts`.

### An end after midnight, on yesterday's last chapter
- **Scenario:** an evening that started at 23:30 ends at 00:30 and carries into the new day; or its end waits on a sensor,
  or yesterday's chapter ended before midnight.
- **Catch:** today's rows hold neither yesterday's chapter nor its end: the carried chapter would run for ever, or a
  restart would forget an end that came after midnight, or the carry-over line would run on past the end.
- **Rule now:** the carried chapter is judged by yesterday's row, and a waiting end that comes after midnight is
  remembered under yesterday's date. A carry-over that ended before midnight is none, and one that ends today is cut to
  the end. Yesterday's end counts when today has no chapters of its own that could carry it.
- **Then:** the Planner's days (`GET /days`) carried a chapter whose end waits on into the next day until that day's first
  start, past the end's hard latest; the tick, which judges the carried chapter by its own end, was right.
- **Rule now, too:** on the Planner's days a waiting end that has not come stops the carry at its hard latest (none at
  all when that is before midnight).
- **Guarded by:** `tests/test_chapter_ends.py::test_yesterdays_chapter_ends_after_midnight`,
  `::test_a_carry_over_that_ended_last_night_is_none`, `::test_yesterdays_waiting_end_is_remembered_under_yesterday`,
  `::test_yesterdays_end_counts_when_today_has_none`, `::test_the_planners_day_after_a_waiting_end_carries_it_no_later_than_its_latest`.

### An end that cannot be read
- **Scenario:** a waiting end names a sensor that is unavailable, or a motion sensor that is not set.
- **Catch:** "unknown" read as "quiet" would end the chapter in the middle of the evening.
- **Rule now:** a sensor or motion that cannot be read ends nothing; the hard end still comes at its time.
- **Guarded by:** `tests/test_chapter_ends.py::test_a_sensor_that_cannot_be_read_ends_nothing`,
  `::test_a_motion_end_waits_while_motion_cannot_be_read`, `::test_a_waiting_end_fires_at_its_latest`.

### A chapter that becomes current as its holder ends
- **Scenario:** a chapter's hold keeps the next one waiting, the holder's end comes, and the chapter that was waiting has
  an end of its own (already due, or waiting on a sensor that is already quiet); or several holders end in a chain.
- **Catch:** the chapter that became current was not judged until the tick after, so its look was sent and its end came a
  tick late; with a chain, one tick per link.
- **Rule now:** the tick works out the day again after an end that ends a hold and judges the chapter that is now
  current as any: one bounded loop, at most the day's rows plus one passes (cannot happen more; then the next tick
  goes on, and says so in the log).
- **Guarded by:** `tests/test_chapter_ends.py::test_the_chapter_a_holder_hands_to_has_its_own_end_judged_on_the_same_tick`,
  `::test_the_same_chapter_released_by_its_holders_sensor_ends_as_it_starts`,
  `::test_a_chain_of_holders_that_end_settles_on_one_tick`, `::test_settling_the_ends_is_bounded`,
  `::test_the_carry_over_on_the_tick_a_carried_holder_ends_is_the_next_ticks`.

### The clock before Home Assistant has said where the building is
- **Scenario:** a first start (a new install, a new storyline, a store with no runtime record), so no place is saved,
  and the first tick runs before Home Assistant has answered, with the clock in UTC. At 18:00 in the building that clock
  reads 01:00 the next day: past an evening's hard end, past a fixed end, or a time at which another chapter, or the
  default, would be running.
- **Catch:** the end released the manual hold of a chapter, as every chapter boundary did before 0.15.1. And a waiting
  end found its hard latest "passed" and was remembered as come, and saved, so a restart did not undo it: that evening
  never ran (with a default, the default ran in its place). The default could take over on that tick, and the chapter it
  found was noted for the night, so the real chapter, once Home Assistant had answered, read as a change to or from the
  default and ended the night for the lamps left alone. And a chapter's fixed end, passed by that clock, ended its chapter
  hold on the next chapter, and that was saved: Day (08:00 to 17:00, holding while the lounge is on) had its hold ended
  at 10:00 in the building, so Evening (16:00) came at 16:05 with the lounge still on.
- **Rule now:** until the place is known (`place.known()`) nothing about an end or the default is judged: no waiting end
  is armed, judged or remembered, a fixed end that has passed by that clock releases no manual hold, ends no chapter
  hold and says nothing (the status shows nothing current for that tick, as before), the default does not take over, and
  the chapter found is not noted for the night. A chapter hold's own release, by its sensor or its hard end, is judged on
  that tick as it always was. Nothing is sent on that tick in any case (it is not connected).
- **Guarded by:** `tests/test_chapter_ends.py::test_an_end_keeps_a_hold_before_home_assistant_has_said_where_the_building_is`,
  `::test_a_first_tick_on_utc_judges_no_waiting_end`, `::test_a_first_tick_on_utc_does_not_end_a_chapter_hold_at_the_chapters_end`,
  `tests/test_default_chapter.py::test_the_default_does_not_take_over_before_home_assistant_has_said_where_the_building_is`,
  `::test_a_first_tick_on_utc_notes_no_chapter_for_the_night`.

### A template with no ends
- **Scenario:** a template with no default and no chapter that ends, run for a whole day, after yesterday.
- **Catch:** the new step in the tick, or a default's id read where a chapter's was, changing what a building that uses
  neither sees: the sends, the `applied` record, the journal, the status, the entities.
- **Rule now:** every new branch of the tick is behind "a row has an end" or "the template picked a default": for
  such a day `timetable._chapter_ends` is not entered, `lamp_night.at_change` returns when neither chapter is a default, and nothing
  new is posted (`beneath` and a row's `end` are left out of the entities, not nulls).
- **Also:** until this release's final review the two whole-day tests below compared the day with the new step forced
  off, not with 0.22.0 itself, and were named as if they did. Days recorded from 0.22.0 were then kept and compared; since
  0.31.0 the record is one made on 0.30.0 with Cadence driving round the clock, which said the same of these days.
- **Guarded by:** `tests/test_as_before.py::test_a_day_with_no_default_and_no_ends_runs_as_on_0_22` (three whole days,
  compared with their record step by step: the calls, the Activity lines, `applied`, the journal, what is stored, the hold,
  the status and the posted entities),
  `tests/test_chapter_ends.py::test_with_no_ends_the_ends_step_is_never_entered_and_nothing_ended_is_saved`,
  `tests/test_default_chapter.py::test_with_no_default_the_default_takes_over_nowhere_and_ends_no_night`,
  `::test_a_template_with_no_default_sends_its_lamps_as_before`,
  `::test_a_one_storyline_site_with_no_default_publishes_as_before`.

### The sky near an end
- **Scenario:** a chapter ends at 22:00, with a look that follows the light, and the light changes at 21:50.
- **Catch:** the "quiet before the chapter ends" rule counted only the next start, so the look moved ten minutes before
  the default took over.
- **Rule now:** the quiet time counts from whichever comes first, the fixed end or the next start; another default
  taking over at midnight counts too. An end that comes after the next start does not count (the start ends the
  chapter first, and the end is never used). A waiting end is not known until it
  comes, so it does not quiet the sky (see "Known and accepted").
- **Guarded by:** `tests/test_sky_quiet.py::test_the_quiet_time_counts_from_the_end`,
  `::test_the_quiet_time_does_not_count_from_an_end_a_start_comes_before`, `::test_a_waiting_end_does_not_quiet_the_sky`.

### Ends and the default on a status over the size limit
- **Scenario:** a day with many chapters and long events, over `MAX_ATTR_BYTES`.
- **Catch:** a new key on every row pushes a status that fit over the limit, and the recorder then stores no attributes
  at all.
- **Rule now:** a row's `end` and `end_pending` and the status's `beneath` are posted only when there is one, and are
  the last things trimmed, after the events; the rows are then as cards before ends knew them.
- **Guarded by:** `tests/test_publish.py::test_the_rows_ends_and_the_default_go_last`,
  `::test_trimming_order`, `tests/test_default_chapter.py::test_the_status_entity_names_what_is_beneath`.

### Another storyline's ends and default
- **Scenario:** two storylines; one has a chapter that ends with the default beneath it, the other the same chapter id.
- **Catch:** `ended`, the default's id and the lamps it switches off are keyed by storyline or they are shared.
- **Rule now:** each engine keeps its own `ended`, reads its own storyline's chapters for a default, switches off only
  its own lamp groups, and names its own default on its own entities.
- **Guarded by:** `tests/test_chapter_ends.py::test_an_end_is_the_storylines_own`,
  `tests/test_storylines.py::test_each_storyline_runs_its_own_default`,
  `::test_an_empty_default_switches_off_only_its_own_storylines_lamps`,
  `tests/test_default_chapter.py::test_each_storylines_status_entity_names_its_own_default`.

### An evening that runs on into a day with no chapters
- **Scenario:** an evening ends at 01:00, or when the building is quiet, and the next day has no template, one with only a
  default, one whose chapters are all switched off, or chapters of its own with nothing in the list.
- **Catch:** "a day that runs nothing carries nothing": the evening was cut off at 00:00 with people in it, and that day's
  default came on. The rule stood in several places, the Planner's own copy among them, and the first change to it left the
  Planner drawing nothing where the building ran the evening until 01:00.
- **Rule now:** one rule, `schedule.runs_on_into`, for the tick, the night's step, the ends step and the Planner. A
  chapter with an end of its own always runs on to it. One with none runs on only into a day with a chapter of its own to
  take over, since nothing else would ever stop it; so into a day with no template, or only a default, it is not carried,
  as before. (A template with no default whose chapters are all switched off still carries it, all day, as 0.29.0 did.)
- **Guarded by:** `tests/test_carried_day.py::test_a_chapter_with_an_end_carries_into_a_day_with_no_template`,
  `::test_a_chapter_with_an_end_carries_into_a_day_whose_template_has_only_a_default`,
  `::test_a_chapter_with_an_end_carries_into_such_a_day_on_a_night_with_a_chapter_after_midnight`,
  `::test_a_chapter_with_no_end_is_not_carried_into_either`,
  `::test_a_chapter_with_no_end_is_carried_all_day_into_a_template_whose_chapters_are_all_switched_off`,
  `::test_the_planner_draws_what_is_carried_into_a_day_with_no_chapters`,
  `::test_the_planner_draws_what_is_carried_into_a_day_with_a_chapter_as_before`.

### Whose occupancy settings count after midnight
- **Scenario:** an evening with an end runs on from an occupied day into a vacant one that runs only when occupied, with
  nobody on the sensor; or the other way round. Or a look of the evening asks whether the day is occupied.
- **Catch:** at 00:00 the new day's settings took over in the middle of the evening: the lights of an occupied evening
  faded off a quarter of an hour into the vacant day, and an evening that runs only when occupied stopped doing so. The
  first fix asked whether yesterday's last chapter has an end, which is also true once that chapter has ended and its
  default runs on: an occupied night's lights would then have stayed on until the vacant day's first chapter.
- **Rule now:** "run only when occupied" and whether the day is occupied are the chapter's own day's for exactly as long
  as the chapter running is yesterday's and has an end of its own. One with no end, and the default, which never has one,
  take the new day's at 00:00, as in 0.29.0: nothing else would end them.
- **Guarded by:**
  `tests/test_carried_day.py::test_an_evening_from_a_day_that_runs_only_when_occupied_keeps_that_after_midnight`,
  `::test_an_evening_from_an_occupied_day_is_not_emptied_by_a_vacant_day_at_midnight`,
  `::test_the_occupied_answer_is_yesterdays_while_yesterdays_chapter_runs`,
  `::test_what_has_no_end_takes_the_new_days_occupancy_settings_at_midnight`.

### What the status says of an evening carried from yesterday
- **Scenario:** at 00:30 the evening of an "Occupied" day still runs, until 04:00 at the latest, and today's template is
  "Vacant", with its first chapter at 06:45.
- **Catch:** the status named today's template beside yesterday's chapter, and said that the evening runs until 06:45.
- **Rule now:** the carry-over is until the sooner of the day's first chapter and the chapter's own end, an end that waits
  counting as its latest time, and it names the template it is from. The name is on the app's status alone: posted, it
  would have been a new key every night on an entity whose readers do not know it.
- **Guarded by:** `tests/test_carried_day.py::test_the_carry_over_names_yesterdays_template_and_the_latest_time`,
  `::test_the_carry_over_runs_until_todays_first_chapter_when_the_latest_time_is_after_it`,
  `::test_the_template_it_is_from_is_not_posted`, `::test_a_carry_over_with_no_template_dumps_as_before`.

### Today's template is changed while yesterday's evening runs on
- **Scenario:** at 00:20 yesterday's evening is still on, and today is given another template, by a person ("now" or "from
  the next chapter") or by a rule, when a booking is read. That template's first chapter is at 07:00. Or the same with
  Cadence switched off, or while Home Assistant is away. Or today's old template had a chapter on since 00:00, and only the
  change brings yesterday's evening back. Or yesterday's day runs only when occupied, and the building is empty and dark.
- **Catch:** the tick wrote down that the chapter running waits for the next one and that its look was never sent, as it does
  for a change "from the next chapter" by day. By day that is said of the new template's chapter. Here it was said of
  yesterday's, whose look was on: the evening no longer faded out when the building was quiet and stayed lit until its
  latest time, it stopped following the light outside, a Resume or a change to put back sent nothing, and after a restart
  its keypad was not watched. When nothing could be sent, the record was forgotten instead: once Cadence could act again
  the evening's look went out once more, over a manual hold, and its music started again. The first fix, for a change in
  the middle of a fade-out, kept the fade-out's mark on the untrue record, and the evening that was not fading yet was
  found only later. The next one, "nothing is written about a chapter of yesterday's", was too wide: with a chapter on
  since 00:00 the evening is not on, and its look would have come up at 00:20, asked for by nobody. And the one after,
  "the record names the chapter that runs", took a record for a look: in an empty building it is of a look never sent, or
  of one that has been taken off since. The change ended "run only when occupied", and the next change of light outside
  lit the dark building, which 0.29.0 left dark.
- **Rule now:** a template change that does not apply now never rewrites or forgets the record of a chapter it is not about
  and whose look is on, and it is not about one of yesterday's. (Nor about a default that stays the day's default: see
  "Today's template is changed while the default runs".) Whether a look is on has one definition, for whatever in the engine asks it (`overlays.look_is_on`): the record is the
  chapter's, the look was really sent, and the building was not empty or fading off as the tick began, before the change
  could end the mode that knew. The evening goes on as if nothing had been changed, until today's first chapter starts and
  takes over as at any chapter change. One whose look is not on, in an empty building or because only the change brings it
  back, still waits, and nothing is sent until today's first chapter, also after a second change. (When nothing could be
  sent at the change, the first or a later one, it comes up once Cadence can act, as after any such change.) A move of
  Away's is about yesterday's chapter too. When a record is untrue, stop writing it; do not teach its readers to doubt it.
  (What this leaves is under "Known and accepted".)
- **Guarded by:**
  `tests/test_template_change_after_midnight.py::test_yesterdays_evening_fades_out_as_if_nothing_had_been_changed`,
  `::test_yesterdays_evening_still_follows_the_light_outside`,
  `::test_todays_first_chapter_starts_as_one_of_the_new_template`,
  `::test_after_a_restart_the_look_that_is_on_is_watched_again`,
  `::test_a_manual_hold_on_yesterdays_evening_stays_until_the_building_is_quiet`,
  `::test_a_chapter_after_midnight_goes_on_when_a_rule_replaces_todays_decision`; when nothing can be sent
  `::test_nothing_of_yesterdays_evening_is_sent_again_when_cadence_can_act_again`,
  `::test_a_quiet_evening_of_yesterdays_still_fades_out_when_cadence_can_act_again`; and for what the rule is not about
  `::test_an_evening_of_yesterdays_that_only_the_change_brings_back_waits`,
  `::test_a_second_change_while_an_evening_waits_is_as_the_first`,
  `::test_an_empty_building_stays_dark_until_todays_first_chapter`,
  `::test_a_look_never_sent_is_not_on_in_a_building_in_use_either` (and `::test_an_evening_on_in_a_building_in_use_goes_on`),
  `::test_a_move_of_aways_is_about_yesterdays_chapter_too`,
  `::test_a_chapter_of_todays_waits_for_the_next_one_as_before`,
  `::test_a_chapter_of_todays_comes_up_when_cadence_can_act_again_as_before`,
  `tests/test_template_command_review.py::test_f2a_now_before_first_chapter_applies_nothing`,
  `::test_f2b_next_chapter_before_first_chapter_changes_nothing`.

### A building in which no chapter with an end runs on past midnight
- **Scenario:** a vacant day and the occupied day after it, whose chapters have no end, someone on the sensor all along.
- **Catch:** the rules above, taken as widely as they were first written, changed what such a building sends and says at
  00:00.
- **Rule now:** it sends, posts, says and stores what 0.29.0 did, compared step by step with two days recorded from it.
- **Guarded by:** `tests/test_carried_day.py::test_two_days_that_carry_a_chapter_with_no_end_post_and_send_as_before`.

## An end when the building is quiet

Evening ends when the hall and the lounge have been quiet for 15 minutes, no sooner than 21:00 and at the latest 23:30. The
default beneath is Nightlight, which fades over 10 minutes. The scenarios below are of that evening unless they say otherwise.

### People leave, and somebody comes back
- **Scenario:** the last people leave at 21:40, the lights begin to fade to Nightlight at 21:55, and at 21:58 somebody
  comes back in. Perhaps several times in one evening.
- **Catch:** an end that simply came at 21:55 would be over at once, and a chapter that has ended does not come back:
  whoever walks in at 21:58 would stand in a room going dark until tomorrow.
- **Rule now:** the chapter fades out first, and ends when the fade is over (22:05). Until then somebody seen brings its
  look back at once, not at a fade's pace, and the quiet minutes start again, as often as it happens. The day's journal
  has a `fading_off` and a `lights_on` each time and one change of chapter, when it has really ended. The music is not
  touched.
- **Guarded by:** `tests/test_quiet_end.py::test_what_a_quiet_end_does`,
  `::test_quiet_for_the_minutes_fades_to_the_default_and_then_ends`,
  `::test_the_journal_says_when_it_fades_out_and_when_the_default_takes_over`,
  `::test_someone_seen_during_the_fade_out_brings_the_look_straight_back`,
  `::test_it_can_fade_out_and_come_back_any_number_of_times_with_one_chapter_in_the_journal`,
  `::test_someone_seen_during_the_fade_out_leaves_the_music_as_it_is`, `::test_the_sensor_of_a_quiet_end_wakes_the_tick`,
  `::test_a_quiet_end_is_laid_out_as_the_other_waiting_ends_are`.

### A lull before "no sooner than"
- **Scenario:** nobody passes the sensors from 19:00 on, during a long dinner.
- **Catch:** with no such time a long dinner would go dark at 19:15. Counted only from 21:00 on, the lights would stay up
  another quarter of an hour for nobody.
- **Rule now:** nothing happens before 21:00. The quiet from before counts once that time has come, so the lights begin to
  fade at 21:00.
- **Guarded by:** `tests/test_quiet_end.py::test_a_lull_before_no_sooner_than_does_nothing`.

### The sensor goes unavailable in the evening
- **Scenario:** both sensors are unavailable from 20:00.
- **Catch:** taken for quiet, the lights would go down on a full room; taken for somebody there, they would stay on all
  night.
- **Rule now:** a sensor that cannot be read neither holds the chapter nor counts as quiet. The latest time ends it.
- **Guarded by:** `tests/test_quiet_end.py::test_a_sensor_that_cannot_be_read_neither_holds_nor_ends`.

### The latest time comes, with people in or in the middle of the fade
- **Scenario:** people are still in at 23:30; or the lights began to fade at 23:25 and somebody comes in at 23:32.
- **Catch:** cut off at 23:30, a fade-out under way would jump from half-way to the default's look; and a look brought
  back after it would keep the chapter running past its latest time.
- **Rule now:** at the latest time the chapter ends whatever the sensor says, as every waiting end does, and the default
  comes in over its own fade; there is no fade-out then, and motion does not bring the chapter back. A fade-out that is
  already under way runs to its own end (23:35), and from the latest time on somebody seen does not stop it.
- **Guarded by:** `tests/test_quiet_end.py::test_at_the_latest_it_ends_and_motion_no_longer_brings_it_back`,
  `::test_at_the_latest_time_a_fade_out_under_way_runs_to_its_end`,
  `::test_with_no_latest_someone_seen_brings_it_back_at_any_time`.

### Nothing to fade to
- **Scenario:** no default is beneath; or the default's fade is under a minute; or slow fades are switched off.
- **Catch:** a fade-out of no length would begin on one tick and be over on the next, with somebody seen in between
  bringing back a look that had never left.
- **Rule now:** the chapter ends as soon as it has been quiet for its minutes, and has then ended: nobody brings it back.
  With no default nothing is sent and the lights stay as they are, which the page warns of ("With no default beneath,
  nothing changes when this chapter ends.").
- **Guarded by:** `tests/test_quiet_end.py::test_with_nothing_to_fade_to_it_ends_when_quiet`,
  `::test_with_no_default_beneath_it_ends_when_quiet_and_sends_nothing`, `::test_with_slow_fades_off_it_ends_when_quiet`.

### Quiet while nothing can be sent
- **Scenario:** Cadence is switched off, or Home Assistant is away, when the 15 minutes are up.
- **Catch:** noted as fading out all the same, the chapter would have ended ten minutes later over lights that never
  changed.
- **Rule now:** that it is quiet is only asked, and nothing is remembered by the asking. The fade-out begins on the first
  tick that can send, over its whole time.
- **Guarded by:** `tests/test_quiet_end.py::test_quiet_while_nothing_can_be_sent_begins_when_it_can`.

### An outage or a restart in the middle of the fade-out
- **Scenario:** Home Assistant goes away, or Cadence restarts, at 21:58, and is back at 22:00, or only at 22:10. The look
  is set to be sent again after an outage. Or somebody came in while Cadence was stopped.
- **Catch:** the step that sends the look again after an outage sent Evening's into the quiet building, over what was left
  of the fade-out, which it read as the look's own; and the lights then faded out once more.
- **Rule now:** nothing is sent again during a fade-out. That it is under way is saved with the look that is on, so the
  chapter ends when it was due, however late the first tick comes, and the default's look goes out then. Somebody found
  there at the first tick, before that time, gets Evening back at once.
- **Guarded by:** `tests/test_quiet_end.py::test_an_outage_during_the_fade_out_sends_nothing_and_it_ends_when_it_was_due`,
  `::test_a_fade_out_that_ends_while_home_assistant_is_away_ended_when_it_was_due`,
  `::test_a_restart_during_the_fade_out_ends_it_when_it_was_due`,
  `::test_someone_seen_just_after_a_restart_still_brings_the_look_back`.

### A manual hold, or a Resume, around the fade-out
- **Scenario:** somebody dims the lights at 21:30, Evening holds, and the building empties. Or another scene's keypad is
  pressed in the very moment the fade-out is being sent. Or Resume is pressed just before the fade-out, or during it.
- **Catch:** a hold until the next chapter would keep an empty building lit all night. And a hold of a few minutes that
  ran out in mid-fade, or a Resume, put Evening's look back into the quiet building, which then began to fade out again.
- **Rule now:** a hold is released as the fade-out begins ("Manual hold released: the building is quiet"). None begins
  during it, but in the moment of sending: for a press of another scene, and for a keypad light of the default's look that is
  lit and goes off then (see "Known and accepted"). The evening's keypad light going off and the default's coming on are
  expected then: see "The keypad lights move while a look is still being sent" under Holds. Neither such a hold's end nor a
  Resume sends anything until the chapter has ended. Somebody seen releases such a hold, as somebody who walks into an empty
  building does.
- **Guarded by:** `tests/test_quiet_end.py::test_a_manual_hold_is_released_as_the_fade_out_begins`,
  `::test_someone_seen_during_the_fade_out_ends_a_manual_hold_too`,
  `::test_a_timed_holds_end_or_a_resume_during_a_fade_out`.

### Lights changed by hand in the middle of the fade-out
- **Scenario:** a keypad is pressed, a lamp or a door light is switched, or a light the fade is stepping is dimmed at the
  wall, on a chapter that holds or one that puts its lights back.
- **Catch:** the keypad lights change by themselves as the look goes: judged as ever, the fade-out itself would read as
  somebody's doing. And putting back would mean sending Evening's look into it.
- **Rule now:** nothing is judged during a fade-out: no hold begins and nothing is put back. The light stays as it was set
  until the chapter ends, and then goes with the rest, a door light that is otherwise left alone too, since the default
  taking over ends the night. From then on changes are judged as ever. A change from just before, which still waits to be put
  back as the fade-out begins, is left as set too ("not put back, the chapter is fading out"): a restore asks what a
  judging asks, from one list. It had a list of its own, which did not know of a fade-out and was only stopped by the look
  on record being another, so with the same scene beneath it would have been sent.
- **Guarded by:** `tests/test_quiet_end.py::test_a_keypad_change_during_the_fade_out_is_not_judged`,
  `::test_a_change_that_waits_to_be_put_back_is_left_as_set_once_the_fade_out_begins`,
  `::test_a_lamp_changed_by_hand_during_the_fade_out_goes_off_when_the_chapter_ends`,
  `::test_a_light_let_go_of_during_the_fade_is_taken_by_the_defaults_look_at_the_end`.

### The light outside changes around the fade-out
- **Scenario:** Evening has a look for a bright evening and one for a dim one, and it gets dark at 21:57. Or the next
  chapter is close, so that the look on is held at the light level it was chosen with.
- **Catch:** the dim look would have gone out in the middle of the fade-out. And the held level would have been used for
  the look the lights fade to, and for the one that comes back, though neither is on yet.
- **Rule now:** no look of the chapter goes out while it fades out. The look it fades to, and the one brought back, are
  for the light there is. While a fade-out cannot begin (Cadence switched off) the level is held as ever.
- **Guarded by:** `tests/test_quiet_end.py::test_the_sky_changing_during_the_fade_out_sends_no_look_of_the_chapter`,
  `::test_the_looks_of_a_fade_out_are_for_the_sky_as_it_is`,
  `::test_the_sky_is_held_as_ever_while_a_fade_out_cannot_begin`.

### The end is taken off, or changed, in the middle of the fade-out
- **Scenario:** at 21:57 somebody opens the template and gives Evening an end at 23:00, or none.
- **Catch:** only a quiet end acted on a fade-out, so with that end gone it lasted for ever: the lights at Nightlight's
  level, the status "fading out until 22:05" at midnight, nobody brought anything back, and no change by hand was judged,
  until the next chapter.
- **Rule now:** a fade-out belongs to a quiet end. When the chapter has none any more its look comes back at once
  ("'Evening' no longer ends when the building is quiet: back to 'Evening' · On"). Nobody was seen, so it waits for a
  manual hold, also for one that begins on that very tick.
- **Guarded by:** `tests/test_quiet_end.py::test_a_fade_out_whose_end_is_gone_brings_the_look_back`,
  `::test_a_fade_out_whose_end_is_gone_brings_nothing_back_under_a_manual_hold`,
  `::test_a_fade_out_whose_end_is_gone_waits_for_a_hold_that_begins_on_the_same_tick`.

### The template is changed in the middle of the fade-out
- **Scenario:** today's template is changed at 21:58, at once or from the next chapter. Or after midnight, while
  yesterday's Evening fades out, today's is changed by a person, or by a rule when a booking is read.
- **Catch:** a change that waits for the next chapter wrote a new record of what is on, without the fade-out, though
  nothing was sent: the lights went down, nobody brought them back, and the chapter ran on at Nightlight's level until its
  latest time or the next chapter. After midnight a booking could do that with nobody at the app.
- **Rule now:** a change at once sends the new template's look, and that ends the fade-out. A change that waits leaves it
  as it is for as long as the chapter that fades out is still the one that counts as current: it ends when it was due, and
  somebody seen brings back the look the new template has for it. A chapter that waits for the next one and is not fading
  out neither fades out nor comes back: its look was never sent. (What this leaves is under "Known and accepted".) After
  midnight today's change does not touch yesterday's Evening at all: see "Today's template is changed while yesterday's
  evening runs on".
- **Guarded by:** `tests/test_quiet_end.py::test_a_template_change_during_the_fade_out_ends_it`,
  `::test_a_template_change_from_the_next_chapter_made_during_a_fade_out`,
  `::test_a_change_of_todays_template_leaves_yesterdays_fade_out_under_way`,
  `::test_a_rule_that_replaces_todays_decision_leaves_yesterdays_fade_out_under_way`,
  `::test_a_chapter_that_waits_for_the_next_one_neither_fades_out_nor_comes_back`.

### The next chapter starts first
- **Scenario:** Late starts at 22:00, half-way through the fade-out, or at 22:05, when it would have been over. Or people
  stay in all night, and the morning's first chapter starts before the evening's latest time.
- **Catch:** the evening remembered as ended though the next chapter came first, or two looks sent on one tick.
- **Rule now:** a start beats an end: the new chapter takes over with its own fade, the fade-out is gone, and the evening
  is not remembered as ended.
- **Guarded by:** `tests/test_quiet_end.py::test_a_chapter_that_starts_during_the_fade_out_takes_over`,
  `::test_todays_first_chapter_takes_over_from_an_evening_people_are_still_in`.

### A look applied by hand in the middle of the fade-out
- **Scenario:** somebody presses Evening on a card at 21:57, from another building; nobody is seen.
- **Catch:** with the default's look on record as the one that is on, Evening's playlist would have been started again.
- **Rule now:** the look applied ends the fade-out, and the record names Evening and its music throughout, so nothing
  plays again. The building is still quiet, so the lights fade out again from the next tick, over the whole time.
- **Guarded by:** `tests/test_quiet_end.py::test_a_look_applied_by_hand_ends_the_fade_out`,
  `::test_the_chapters_music_is_still_its_own_during_the_fade_out`.

### The evening fades out after midnight
- **Scenario:** with 04:00 as its latest time Evening fades out at 00:35, or from 23:55 to 00:05. Nightlight has a look
  for a condition that holds today and did not yesterday. Or Late, marked after midnight at 02:00, is still to come. Or
  Late is let go, on that tick, by the end of the chapter that held it back.
- **Catch:** kept under the date on the clock, the end would have been that of today's Evening, which would then not have
  run at 18:30. A look chosen for the wrong day changes again when the fade is over.
- **Rule now:** the fade-out and the end are kept under the chapter's own day. The default the lights go to is the one
  that takes over if the chapter ended now: today's, or while a chapter of the night is still to come the night's own; and
  its look is chosen for the day that default is of.
- **Guarded by:** `tests/test_quiet_end.py::test_yesterdays_evening_fades_out_after_midnight_under_yesterdays_key`,
  `::test_the_look_it_fades_to_is_for_the_day_the_default_is_of`,
  `::test_in_a_night_with_a_chapter_still_to_come_it_fades_to_that_nights_default`,
  `::test_the_nights_last_chapter_let_go_by_its_holders_end_fades_to_the_new_dates_default`.

### A chapter that may start by light, in a building that is already quiet
- **Scenario:** Late may start by light from 03:30 and ends when the building is quiet, which it has been since 02:00.
- **Catch:** a chapter whose own end is already due does not start by light. Asked with the new date's default, of which
  there was none, the end was due at once, and Late never started.
- **Rule now:** an end that would fade out first is not due. The asking goes by the default the ends step would use, and
  leaves nothing behind.
- **Guarded by:** `tests/test_quiet_end.py::test_a_chapter_of_the_night_that_would_fade_out_starts_by_light`,
  `::test_a_start_by_light_asks_a_quiet_end_and_writes_nothing`.

### A dry run, and another storyline
- **Scenario:** the evening of a site in a dry run; or a second storyline with a chapter under the same id, on a sensor of
  its own.
- **Catch:** kept by the chapter's id alone, the fade-out of one storyline's Evening would have been the other's as well.
- **Rule now:** a dry run says the fade-out, ends the chapter when it is due, and sends nothing. Each storyline goes by
  its own sensor and its own record, also after a restart.
- **Guarded by:** `tests/test_quiet_end.py::test_a_dry_run_says_the_fade_out_and_ends_it_all_the_same`,
  `::test_a_second_storyline_with_the_same_chapter_id_is_not_faded_out`.

### A stored end that lacks something, or stands where it may not
- **Scenario:** a document written by hand, or damaged, has such an end with no quiet minutes, an absurd number of them, a
  sensor or a group that is gone, no latest time, or on a template that runs only when occupied; or a start of this kind.
- **Catch:** an absurd number of minutes cannot be counted with, and would have failed every tick. The default's look
  would have gone out into a building that is empty and dark.
- **Rule now:** a stored document always loads. The minutes have one reader (`quiet_for`), which takes a day at most and
  otherwise says that there are none; without them, or without a sensor, the end comes at its latest time alone, and
  without a latest time only when it is quiet. A start of the kind comes at its latest. Nothing is sent into an empty
  building that runs only when occupied. Unchanged, such a document can still be saved.
- **Guarded by:** `tests/test_quiet_end.py::test_how_long_it_must_be_quiet_has_one_reader_and_one_limit`,
  `::test_with_no_time_to_be_quiet_for_it_ends_only_at_the_latest`,
  `::test_a_stored_end_with_something_missing_comes_at_its_latest_alone`,
  `::test_a_stored_end_with_no_latest_time_comes_only_when_quiet`,
  `::test_a_stored_start_of_the_quiet_kind_starts_at_its_latest`,
  `::test_a_stored_quiet_end_sends_nothing_into_a_building_that_runs_only_when_occupied_and_is_empty`,
  `tests/test_quiet_end_api.py::test_a_stored_quiet_end_with_no_latest_still_saves_unchanged`,
  `::test_a_stored_quiet_end_with_more_than_a_day_of_quiet_minutes_still_saves_unchanged`,
  `::test_a_stored_start_when_the_building_is_quiet_still_saves_unchanged`,
  `::test_a_quiet_end_stored_with_run_only_when_occupied_still_saves_unchanged`.

### What a save refuses of it
- **Scenario:** somebody saves such an end without a sensor, without its minutes, with more than 1440 of them, or without
  a latest time; gives a start this kind; or has such an end on a template, or a day with its own chapters, that runs only
  when occupied.
- **Catch:** without a latest time a sensor that has died keeps the building lit for ever. "Run only when occupied" fades
  the lights off by itself: two that do would work against each other. And the two can come together from either side:
  "run only when occupied" switched on over an end that is stored, or a day given chapters of its own, which is when the
  day's setting begins to count.
- **Rule now:** each is refused (400) with the chapter's name and the reason, on a template, among a day's own chapters,
  among those it adds, and for a start a day moves (`routes._check_quiet`). Only what is new or changed is judged, and a
  stored end when the save switches "run only when occupied" on over it.
- **Guarded by:** `tests/test_quiet_end_api.py::test_a_start_when_the_building_is_quiet_is_refused`,
  `::test_a_quiet_end_with_no_sensor_is_refused`, `::test_a_quiet_end_with_no_number_of_quiet_minutes_is_refused`,
  `::test_a_quiet_end_with_more_than_a_day_of_quiet_minutes_is_refused`,
  `::test_a_quiet_end_with_no_latest_time_is_refused`, `::test_a_quiet_end_where_it_runs_only_when_occupied_is_refused`,
  `::test_switching_run_only_when_occupied_on_over_a_stored_quiet_end_is_refused`,
  `::test_giving_a_day_its_own_chapters_switches_its_run_only_when_occupied_on`,
  `::test_a_quiet_end_saves_and_reads_back_with_its_minutes`.

### A fade-out on a status over the size limit
- **Scenario:** a day with many chapters, while the evening fades out.
- **Catch:** one more key pushes a status that fitted over the limit, and the recorder then keeps none of its attributes.
- **Rule now:** `closing`, until when it fades out, is on the status entity only while it does, and is trimmed with the
  rows' ends and the default.
- **Guarded by:** `tests/test_publish.py::test_the_status_entity_names_a_fade_out_only_while_there_is_one`.

### A template with no such end
- **Scenario:** a chapter that ends at a time, by a sensor, when motion is quiet or when the building is asleep, or not at
  all.
- **Catch:** a building that uses none of this would have seen a change.
- **Rule now:** nothing asks a sensor whether the building is quiet, and nothing of a fade-out is stored or said.
- **Guarded by:** `tests/test_quiet_end.py::test_a_template_with_no_quiet_end_never_reads_a_sensor_for_one`.
## The default

### The default across midnight
- **Scenario:** the default runs at 00:00 and today's template picks the same chapter, or a template whose chapters
  are all switched off runs its default for several days.
- **Catch:** a chapter's run is keyed by its id and its date, so a new date alone would read as a chapter change: the
  look sent again, a manual hold released, a journal line, the put-back count reset.
- **Rule now:** the default's id carries no date, and a default that was running at midnight, when the new day's
  template picks the same chapter, keeps the date it took over on (see "The same default after a day that ran
  nothing" for when it does not). Nothing at midnight is then a chapter change.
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
  noted, once per change (`lamp_night.at_change`); the apply does not end it.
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
- **Then:** under a default that had run since before yesterday (a template with only a default, or days none of whose
  chapters started), the tick worked the run's date out again from `applied`. Once a chapter's look had been applied by
  hand (or `applied` was cleared by a template change that could not be applied), the record was not the default's, so
  the run was dated from yesterday instead: the tick saw another date, a change, ended the night, and the default's look
  went to a door light a guest had set. And a default first found on the day after a day on which no chapter started was
  dated yesterday 00:00, in `applied` and in its start.
- **Rule now, too:** the run is judged by what the tick itself last found: when the last tick found this default running,
  its start then (`gaps.took`) is kept whatever has been applied since; only after a restart is it read from
  `applied` (00:00 of its date). A run first found with no chapter ended yesterday to say when it took over is dated 00:00
  of the day it is found.
- **Guarded by:** `tests/test_default_chapter.py::test_a_look_applied_by_hand_under_the_default_neither_ends_nor_begins_a_night`,
  `::test_a_chapter_applied_by_hand_under_the_default_still_ends_the_night_when_it_starts`,
  `::test_a_look_applied_by_hand_under_a_long_running_default_ends_no_night` (one midnight and two),
  `::test_a_default_first_found_after_a_day_that_started_nothing_is_dated_the_day_it_is_found`.

### A default that cannot be read
- **Scenario:** a template picks a shared chapter that was deleted, does not read, or belongs to another storyline.
- **Catch:** an empty default would be a look with no scenes, or "every lamp off".
- **Rule now:** no default at all: nothing is sent, the status names none, and Activity warns once per start, no lamp is
  switched off because of it, and the lamps choice "take the default" acts as "leave". A chapter that a template or a day
  names as its default cannot be deleted (409), so this is a stored document that was damaged or written by hand.
- **Guarded by:** `tests/test_default_chapter.py::test_a_missing_default_chapter_is_no_default`,
  `::test_a_missing_default_never_switches_lamps_off`,
  `tests/test_shared_chapters_api.py::test_a_chapter_that_is_a_default_cannot_be_deleted`.

### A day with its own chapters
- **Scenario:** a date is given chapters of its own in the Planner (or copied, or detached), the template having a
  default and a lamps choice; its chapters then end; and a page that does not know the default saves it.
- **Catch:** a day with its own chapters reads neither a template's default nor its lamps choice, so the default would
  stop running on that date, and the lamps beneath would be left, as soon as the day was customised.
- **Rule now:** a day given its own chapters takes the template's `default_chapter` and `unnamed_lamps` as it takes the
  occupancy settings; resetting the day, or a template picked over it, clears them. The day's own settings decide for
  its chapters (`defaults.day_pick`), and its chapters can end. A save from a page that does not send them keeps them.
- **Guarded by:** `tests/test_shared_chapters.py::test_a_day_given_its_own_chapters_takes_the_templates_default`,
  `tests/test_chapter_ends.py::test_a_day_with_its_own_chapters_can_end_them`,
  `tests/test_default_chapter.py::test_a_day_with_its_own_chapters_says_for_itself`,
  `tests/test_shared_chapters_api.py::test_a_day_keeps_its_own_default_from_an_old_page`.

### A template with a default and no chapter switched on
- **Scenario:** a template picks a default and has no enabled chapter, and yesterday ended in an evening chapter with
  no end.
- **Catch:** yesterday's last chapter carried into the day would run for ever and the default never would.
- **Rule now:** such a template runs its default from 00:00 all day, and a chapter of yesterday's with no end is not carried into it, as
  it is not into a day with no chapters. (One with an end of its own is, until it ends: since 0.30.0, "An evening that runs on
  into a day with no chapters".)
- **Guarded by:** `tests/test_default_chapter.py::test_a_template_with_a_default_and_no_chapter_switched_on_carries_nothing_into_its_day`,
  `::test_a_default_with_no_chapters_runs_all_day`.

### A restart while the default runs
- **Scenario:** the default is current, a manual hold is on, and Cadence restarts, once before and once after midnight.
- **Catch:** the default is a chapter that is in no template, and a restart reading the saved `applied` record against
  today's date would call it a chapter change: the look sent again, the hold released.
- **Rule now:** the default's `applied` record is read as it is for any chapter: nothing is sent and the hold is kept,
  across midnight too (one run). What is only in memory (when it took over after more than one midnight, whether a hold
  was announced "until the chapter ends", the chapter the night was last judged against) reads as in "Known and accepted".
- **Guarded by:** `tests/test_default_chapter.py::test_a_restart_under_the_default_sends_nothing`.

### The default is a chapter to what follows
- **Scenario:** under the default, someone changes a light by hand, the sensors empty the building, a look is applied by
  hand, or someone walks in.
- **Catch:** code that finds "the chapter" in a template by id would find none for `default:<id>`, and a hold, a pickup
  or a fade-off would do nothing, or the wrong thing.
- **Rule now:** the default is the current chapter with its own choice for a change by hand, its motion sensor and its
  looks; a pickup and the fade-off treat it as a chapter; a look applied by hand goes to it when it is current
  (`by_request.look` with no chapter id), laid over every lamp off, and ends no night.
- **Guarded by:** `tests/test_default_chapter.py::test_a_change_by_hand_under_the_default_follows_its_choice`,
  `::test_a_pickup_and_the_fade_off_under_the_default_are_a_chapters`,
  `::test_a_hand_applied_look_goes_to_the_default_when_it_runs`, `::test_the_default_applied_by_hand_sends_the_rest_off`,
  `::test_the_defaults_looks_follow_motion`.

### The default when a holder's end settles with nothing current
- **Scenario:** a chapter's hold keeps the next chapter (Wind down) waiting; the holder's end comes, and Wind down's own
  end is already due, so once the day is worked out again nothing is current. The template has a default.
- **Catch:** the default would take over only on the next tick, and the one before it could send Wind down's look, or
  nothing.
- **Rule now:** the default is judged after the ends are settled, on the same tick: its look is the one thing sent,
  never Wind down's, and both ends are remembered as of that tick.
- **Guarded by:** `tests/test_default_chapter.py::test_the_default_is_current_on_the_tick_a_holders_end_settles_with_nothing`.

### What the status says of the default and the end
- **Scenario:** a chapter with an end runs, and the default will follow it; the template picks none; tomorrow's default is
  another.
- **Catch:** cards that name "next" read the next chapter's start (07:00) while the default takes over at the end
  (22:00), and nothing said which chapter was beneath.
- **Rule now:** `next_chapter` names whichever comes first, the default at the end, or the next chapter; `beneath` is on
  the status only when the day has a default that can be read, its template's or the storyline's; each timeline row carries its end; the
  default is never a row of the timeline.
- **Then:** after a waiting end the default was next with no time and no `pending` (`{at: None, pending: None}` on the
  entities), so a card could say neither when nor that it waits.
- **Rule now, too:** it is shown as a chapter waiting for its start is: `at` is the end's earliest (the chapter's start
  when it has none) and `pending_condition` is true; on the entities `pending` is always true or false.
- **Guarded by:** `tests/test_default_chapter.py::test_next_names_the_default_at_the_end`,
  `::test_next_after_a_waiting_end_is_shown_as_a_waiting_start`,
  `::test_the_status_entity_names_what_is_beneath`, `::test_the_chapter_entity_reads_the_defaults_name`,
  `::test_tomorrow_on_the_status_names_its_default_and_ends`, `::test_the_planners_days_carry_them`,
  `tests/test_chapter_ends.py::test_the_timeline_rows_carry_their_ends`,
  `tests/test_shared_chapters_api.py::test_the_preview_carries_the_default_and_the_ends`.

### A lamp left alone under the default, by day
- **Scenario:** a chapter ends at noon, the default runs, a left-alone lamp is changed at 15:00, and the next chapter
  starts at 16:30 on the same date.
- **Catch:** a lamp left alone stays so until a later night, and the date has not changed, so the next chapter would
  leave it alone.
- **Rule now:** the default's look passes no night, and the takeover and the first chapter after the default each end
  the night, at the chapter change (see "A chapter that starts on an empty building under the default" for a look only
  noted).
- **Guarded by:** `tests/test_default_chapter.py::test_a_lamp_marked_under_the_default_is_taken_by_the_next_chapter`,
  `::test_taking_over_ends_the_night_for_left_lamps`.

### Lamps no look names when the default takes over
- **Scenario:** the exterior's default is empty. At the end of its last chapter every lamp must go off: those the
  evening's look had on, one no look names that someone switched on, and a door light someone changed.
- **Catch:** the lamp runner sends only the lamps it is given targets for, so a lamp no look names would stay on, and a
  door light left alone is sent nothing until its night ends.
- **Rule now:** the default's look is laid over 0 for every lamp of the storyline's own lamp groups (`look_lamps.for_look`), and
  the takeover ends the night (`lamp_night.at_change`) before the look goes out, so the door light is sent too. Another
  storyline's lamps are never among them.
- **Guarded by:** `tests/test_default_chapter.py::test_an_empty_default_switches_every_lamp_off`,
  `::test_the_default_sends_off_to_a_lamp_its_look_does_not_name`, `::test_the_default_takes_over_over_its_own_fade`,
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
- **Rule now:** what picks the default of the day the chapter is of decides (`look_lamps._beneath`): yesterday's template for a
  chapter carried over, the Away template on away lights, the day's own setting for a day with its own chapters (none: they are
  left). The day's forced look is the chapter's alone; the default's look is chosen as its own.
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
  that time. After a restart it reads 00:00 of the day it took over on (see "Known and accepted").
- **Guarded by:** `tests/test_default_chapter.py::test_a_default_over_two_midnights_started_when_it_took_over`.

### A default set to None, then picked again
- **Scenario:** a template's default is set to None on the template page, with "Take the default's level" chosen for
  the lamps a look does not name; later a default is picked again.
- **Catch:** the choice stayed in the stored document while there was no default, unseen (the page shows it only with a
  default), and came back with the next default picked: lamps no look names would take that default's level though the
  page never showed the choice being made.
- **Rule now:** setting the default to None sets the lamps choice back to "Leave them as they are", so a default picked
  later starts from leaving lamps alone. Not while the storyline has a default beneath every day (0.30.0): that one is then
  the template's, the page goes on showing the choice, and it stays.
- **Guarded by:** the front end's type check and build only (the front end has no test runner); the server side of a
  null default is `tests/test_shared_chapters_api.py::test_null_removes_them`.

### A day's own default when the day goes back to a template
- **Scenario:** a day with chapters of its own (and a default of its own) is sent a template with `replace_own`, or is
  put back on its template.
- **Catch:** nothing pinned it (a review's mutation survived): a day that kept them would run its own default under the
  template it was sent, a default that template does not pick.
- **Rule now:** the day's default and its lamps choice go with its chapters; the day then follows the template's.
- **Guarded by:** `tests/test_template_command.py::test_replace_own_drops_the_days_own_default_with_its_chapters`,
  `tests/test_shared_chapters.py::test_a_day_given_its_own_chapters_takes_the_templates_default`.

### Away lights tomorrow
- **Scenario:** tomorrow is inside an away period and has chapters and a default of its own.
- **Catch:** nothing pinned it (a review's mutation survived): tomorrow on the status could name the day's own default,
  which the away lights do not run.
- **Rule now:** on away lights the Away template runs, so tomorrow on the status shows the Away template's default.
- **Guarded by:** `tests/test_default_chapter.py::test_tomorrow_on_away_lights_shows_the_away_templates_default`.

### The default's first look after an outage
- **Scenario:** a chapter ends while Home Assistant is away; the default takes over (the night ends) and sends nothing.
  A door light is set by hand meanwhile, and the reconnect finds it changed and leaves it alone.
- **Catch:** nothing pinned it (a review's mutation survived): were the default's look to carry its date as a night, its
  first look after the reconnect would end the night again and send the door light the default's level.
- **Rule now:** the default's look carries no night, so its first look after the reconnect begins none: the door light
  stays as it was set and is sent nothing.
- **Guarded by:** `tests/test_default_chapter.py::test_the_defaults_first_look_after_an_outage_leaves_a_lamp_marked_since_the_takeover`.

### A default beneath every day, and who may choose otherwise
- **Scenario:** the storyline has a default (Night). One template picks none, another picks its own (Glow), a day has
  chapters of its own; the next day has no template at all.
- **Catch:** the same default had to be picked on every template, and a day with no template had none: the building stood
  at the evening's look all day. And a second place that says which default a day has would soon have said something else.
- **Rule now:** what a template, or a day with its own chapters, picks is its default; where it picks none the storyline's
  is. One function says so (`defaults.picked`), so all that reads a default follows it: the run across midnight, a gap in the
  night, a quiet end's fade-out, the Planner and a template's page. On a day with no template, or with none of its
  chapters switched on, the storyline's runs all day, or from the end of an evening that is carried into it. Nothing can
  choose to have none while the storyline has one, the Away template included.
- **Guarded by:**
  `tests/test_storyline_default.py::test_a_template_that_picks_none_runs_the_storylines_default_after_an_end`,
  `::test_a_template_that_picks_its_own_keeps_its_own`,
  `::test_the_storylines_default_takes_over_at_midnight_from_a_templates_own`,
  `::test_a_day_with_chapters_of_its_own_takes_it_when_it_picks_none`,
  `::test_a_day_with_no_template_runs_the_storylines_default_all_day`,
  `::test_an_evening_with_an_end_carries_into_such_a_day_and_the_default_follows_it`,
  `::test_a_quiet_evening_fades_out_to_the_storylines_default`,
  `::test_it_fills_a_gap_of_the_night_as_a_templates_own_does`, `::test_the_planner_and_a_templates_page_draw_it`.

### The storyline's default cannot be read, or is another storyline's chapter
- **Scenario:** the chapter is gone from the store; or a document names a chapter of another storyline. Or a template's
  own pick is gone while the storyline has a default.
- **Catch:** an empty default would read as "every lamp off". And with the storyline's in its place, nobody would learn
  that a template's own pick is gone.
- **Rule now:** it is no default, and Activity says so once per start ("The storyline's default chapter cannot be read:
  running without one"). A template whose own pick cannot be read runs without one, and does not fall back on the
  storyline's: it has picked. A save refuses a chapter the storyline does not have (400 `unknown chapter: <id>`; one
  already stored is let through), and the chapter that is the storyline's default cannot be deleted (409). Each storyline
  has its own.
- **Guarded by:** `tests/test_storyline_default.py::test_a_storyline_default_that_is_gone_is_no_default_and_is_said_once`,
  `::test_a_template_that_picks_its_own_keeps_its_own`, `::test_a_default_that_is_no_chapter_of_the_storyline_is_refused`,
  `::test_the_storylines_default_cannot_be_deleted`, `::test_each_storyline_has_its_own`.

### The lamps a look does not name, on a template that picks no default
- **Scenario:** a template gives the lamps its looks do not name the default's level, and picks no default of its own; the
  storyline has one.
- **Catch:** read with the template's own pick alone, the choice would have meant "leave them" without a word.
- **Rule now:** its looks are laid over the storyline's default: every lamp off, the default's look, then the chapter's. A
  template that leaves such lamps as they are sends the look's own alone.
- **Guarded by:** `tests/test_storyline_default.py::test_the_lamps_a_look_does_not_name_go_by_the_storylines_default`.

### What a day with no template is called
- **Scenario:** in the Planner a day is put back on the rules, and no rule and no default template takes it. Or a rule gives a
  day no template, loses such a day to another rule, or would now give one to a day that is fixed.
- **Catch:** the answer and every one of those Activity lines said "nothing", while the storyline's default came on. The first
  fix put the words right in the answer alone, by building the whole default, which could also warn in the middle of a change.
- **Rule now:** one place words it, `defaults.day_called`: "no template, with Night beneath", never in quotation marks. It reads the
  default quietly. A storyline with no default, or one that is gone, runs nothing, and every line is word for word as before.
  What a fixed day says is worked out again when the storyline's default becomes another, since the words name it.
- **Guarded by:** `tests/test_storyline_default.py::test_a_change_to_no_template_says_that_the_storylines_default_runs`,
  `::test_a_rule_that_gives_a_day_no_template_says_that_the_storylines_default_runs`,
  `::test_a_fixed_day_names_another_default_once_it_is_chosen`.

### Today's template is changed while the default runs
- **Scenario:** at 00:20 the storyline's default, Nightlight, is on in the dark building. It has a look for somebody seen.
  Today is given another template "from the next chapter", or a booking is read, or cancelled, and a rule replaces today's
  decision. Somebody walks in at 02:00. Or two templates pick the same default, and one takes the place of the other.
- **Catch:** the tick wrote down that Nightlight waits for the next chapter and that its look was never sent, though it was
  on, and the change had left it the day's default. From then on none of its looks was sent until a chapter started:
  whoever walked in at 02:00 stood in the dark until 07:00. When nothing could be sent at the change the record was forgotten
  instead, and Nightlight's look went out once more, over a manual hold. The same fault as with yesterday's evening: its cure
  had asked for the chapter's date, not for what the change is about.
- **Rule now:** the same rule, with the same condition (`keeps_record` in `unsent.py`): a template change that does not apply now
  is not about a default whose look is on and which is still the day's default after it, whoever picks it. Its record stays
  and it goes on, until the next chapter starts. A default that the change replaces with another waits as before, and so does
  one whose look is not on. A change that applies at once sends the default's look, as before. A move of Away's that cannot
  apply is not about it either: a chapter with the same id in two templates can have two looks, a default is the same shared
  chapter in both.
- **Guarded by:**
  `tests/test_template_change_after_midnight.py::test_a_default_that_stays_the_days_default_goes_on`,
  `::test_a_booking_cancelled_at_night_leaves_the_storylines_default_on`,
  `::test_nothing_of_that_default_is_sent_again_when_cadence_can_act_again`,
  `::test_a_move_of_aways_is_not_about_the_storylines_default`; and for what stays as it was
  `::test_a_default_that_the_change_replaces_with_another_waits_as_before`,
  `::test_a_default_with_one_look_sends_says_and_posts_what_it_did`.

### Today is left without a template while last night runs on
- **Scenario:** at 00:20, with yesterday's Evening running until 01:00, today is given no template, or one with no chapter
  switched on. Or today is given no template "from the next chapter", at any hour.
- **Catch:** the answer said "its first chapter has not started yet" of a day that has none, and "from the next chapter" where
  none is left today: the default's look does not come up either, since nothing is sent before a chapter starts.
- **Rule now:** the first says "Evening runs on from yesterday until it ends" (without the last words for the default that
  fills a gap of the night), the second "the lights stay as they are until the next chapter". A template with a chapter still
  to come today is answered as before, and so is a storyline with neither a default nor a carried chapter with an end.
- **Guarded by:** `tests/test_storyline_default.py::test_leaving_today_without_a_template_while_yesterdays_evening_runs_on_says_so`,
  `::test_the_answer_names_what_runs_on_from_yesterday_only_when_today_has_no_chapter_to_come`,
  `::test_leaving_today_without_a_template_in_a_gap_of_last_night_says_what_runs_on`,
  `::test_no_template_from_the_next_chapter_says_that_the_lights_stay_until_then`.

### The same template on two days, after midnight
- **Scenario:** at 00:30 yesterday's Evening still runs, and today has the same template, so today's Evening has the same id.
- **Catch:** the Now page's track and the Planner's today went by the id alone, and outlined the Evening of 18:00 to come as
  the one running. With an evening that ends when the building is quiet that is every night two such days follow each other.
  The latest time of the wrong Evening would have been read too, for what a fade-out says.
  0.30.0 told the two apart by the row's start. That was still wrong for a chapter marked after midnight that both days have:
  tonight's, started by hand early (at 20:00, say), was taken for last night's, which the status still names as carried over
  though it has long ended, and the block at the top of the day was outlined.
- **Rule now:** the status says whose the running chapter is (`carried`, from the tick, which knows it), and the pages go by
  that. The carried block is outlined only while it runs, and then none of today's is.
- **Guarded by:** `tests/test_carried_day.py::test_the_status_says_when_what_runs_is_yesterdays_and_only_then`; the pages were
  looked at in a browser on 0.30.0, at 00:30, during the fade-out and after it, and at 20:00 (the front end has no tests).

### Today's default, asked for from many places
- **Scenario:** one tick asks for today's default to carry last evening on, to end a chapter, to fade it out, and to run
  it.
- **Catch:** it was worked out three times in one pass, and read twice. Each new reader added one more, and tests that
  count what a tick reads made it tempting to hand the settings to some and not to others.
- **Rule now:** what picks today's default and that default are worked out once and handed on, with all else that is known of
  today (`Today`); so are yesterday's, where the default itself is read only when something asks for it. What picks it is
  stated in one function (`defaults.pick_from`), for the tick and for every other day. A storyline with no default reads none.
- **Guarded by:** `tests/test_quiet_end.py::test_the_tick_works_out_todays_default_once`,
  `tests/test_storyline_default.py::test_with_none_set_nothing_is_read_or_sent_that_was_not_before`.

## The night after midnight

### The day's night, and a mark that would never run
- **Scenario:** Overnight (23:30) and Late (marked, 01:00) on a template whose new date has its own first chapter at 07:00; or
  a chapter marked at 08:00 on a template whose own first chapter is at 07:00; or the new date's own chapter and a marked one
  both at 00:00.
- **Catch:** the rows of the night before were read as yesterday's, so a marked row (which starts on tomorrow's date) was
  read as a row of today at its D+1 time (the old lines would have run Late at 01:00 as today's chapter, and named it next).
- **Rule now:** last night's rows, marked ones included, run in order until the new date's first own chapter starts (the bound);
  from then only the new date's chapters start. A marked row that would start at or after the bound never runs: nothing is sent
  for it, and the editor warns under Starts. A tie at 00:00 goes to the new date. A marked row of today is not today's chapter
  in today's small hours (`timeline` leaves it out; it is `after_midnight`). On a new date that runs no template, or only a
  default, a marked row with an end runs to its end and one with no end is not carried. Away lights win from midnight, and a
  template change by hand waits for the day's first own chapter, as for any carry-over.
- **Guarded by:** `tests/test_after_midnight.py::test_overnight_carries_until_the_tail_then_the_tail_runs`,
  `::test_the_new_dates_own_chapter_stops_the_night`, `::test_a_tie_at_midnight_goes_to_the_new_date`,
  `::test_todays_own_tail_does_not_run_in_todays_small_hours`, `::test_a_day_that_runs_nothing_carries_no_endless_tail`,
  `::test_away_lights_win_from_midnight`, `::test_a_template_change_waits_for_the_first_own_chapter`,
  `::test_next_and_carry_over_name_the_night`. The editor's two warnings are drawn by `PlaceEditor.nightWarnings`: no test
  (the front end has no test runner); looked at in a browser on a scratch copy when the pages were built.

### A restart at 00:30 with a chapter still to come, and at 01:30 with it running
- **Scenario:** Cadence restarts at 00:30 (Late marked, 01:00, still to come) and at 01:30 (Late running), at 16:00 and 21:30 too.
- **Catch:** the night is read from the lists and the clock, nothing about it is stored (only `applied`, `triggered`, `released`
  and `ended`, which carry Late's own day), so a restart must come up on the same chapter, dated by Late's day, and send nothing.
- **Rule now:** as stated. After the restart nothing is sent, `active_leds` are taken up again, and a marked waiting start or
  end remembered under its own day is not lost. The one thing kept in memory is which tick found the night over mid-gap (see
  "A chapter of the night still to come is switched off…").
- **Guarded by:** `tests/test_after_midnight.py::test_a_restart_before_and_during_the_tail`,
  `::test_a_waiting_end_on_a_tail_is_remembered_across_a_restart`,
  `::test_a_marked_waiting_start_is_reached_after_midnight` and, for the lamps, `tests/test_lamps_left.py::test_a_days_night_begins_at_its_first_chapter` (restarts at 16:00, 21:30 and 00:30).

### The first tick of a new install: nothing marked starts on a UTC clock
- **Scenario:** a first start (nothing saved), so the first tick reads UTC until Home Assistant has said where the building is.
- **Catch:** by that clock a row marked after midnight can already have started (or its hold, end or waiting start can have
  come), and it would be recorded and saved before it is true.
- **Rule now:** before the place is known last night's rows are read as a list with no mark: no marked row is carried, armed,
  started, judged, held, ended or recorded. Yesterday's own rows are judged as they always were (see "Known and accepted").
- **Guarded by:** `tests/test_after_midnight.py::test_no_tail_starts_on_the_utc_tick`,
  `::test_no_tails_hold_is_judged_on_the_utc_tick`,
  `::test_the_first_tick_with_no_place_known_ends_releases_and_triggers_nothing_of_the_night`.

### A marked start, a waiting start that is not marked, and a marked start on a change of clock
- **Scenario:** a chapter marked at 00:00 or 11:59; at sunrise or a rising sun angle (and a day with no crossing); a waiting
  start (asleep, motion, a sensor) marked with its earliest and latest before noon; the same start not marked; a marked start
  on a daylight-saving change day.
- **Catch:** a marked start must be read on the next calendar day in every kind (a waiting start's two times on D+1, no extra
  day on a marked `latest`), an end counted from the start's own date (at or before the start: the day after it), and an unmarked
  waiting start must still not be reached after midnight (the day recorded from 0.22.0 pins it).
- **Rule now:** `schedule.resolve_day` resolves a marked row on D+1 and gives every row its `day` and `tail`; `resolve_end` and
  `hold_end(…, tail=True)` count from the start's own date; unmarked rows resolve exactly as before (checked for every seed
  template on 53 dates against 0.23.0's resolver). `hold_end` takes `tail=` as a keyword so an unmarked waiting row that fired
  after midnight keeps the hard end it always had.
- **Guarded by:** `tests/test_schedule.py::test_a_marked_clock_start_is_the_next_days`,
  `::test_a_marked_clock_start_at_midnight_and_just_before_noon_is_the_next_days`, `::test_a_marked_sunrise_is_tomorrows_sunrise`,
  `::test_a_marked_sun_start_with_no_crossing_falls_back_on_the_next_day`, `::test_a_marked_rising_sun_angle_is_the_next_mornings`,
  `::test_a_marked_waiting_start_reads_both_times_on_the_next_day`,
  `::test_a_marked_start_on_a_daylight_saving_change_day_reads_that_days_clock`, `::test_a_tails_end_counts_from_its_own_start`,
  `::test_a_tails_hold_counts_from_its_own_start`, `::test_unmarked_rows_resolve_as_before`, the `of_the_night` tests, and
  `tests/test_after_midnight.py::test_an_unmarked_waiting_start_is_not` and `::test_a_tails_hold_counts_its_hard_end_from_its_own_start`.

### A chapter moved past noon on a page
- **Scenario:** a marked start is dragged, duplicated or moved with "Move start to" to 12:00 or later, or a time of day is typed
  through noon.
- **Catch:** spreading a marked clock start and changing only the time kept the mark, and the server then refused the save.
- **Rule now:** the pages clear the mark in the same change (`movedStart`, `settled`); a start dropped below 24:00 on the grid is
  marked. An empty clock time while being typed keeps the mark until there is a time to judge. A refusal from the server stays
  the answer for a mark a page should not have sent.
- **Guarded by:** nothing in the repository (the front end has no test runner). Looked at in a browser on a scratch copy when
  the pages were built (a drag past noon clears the mark and the save is accepted); a debt.

### A hold on a chapter marked after midnight, before Home Assistant has said where the building is
- **Scenario:** a first start (no place saved) at 18:00 in the building, so the first tick's clock reads 01:00 the next
  day in UTC. Last night's template has Late, marked after midnight at 00:30, holding the next chapter back while the
  lounge is on, and Owl, marked at 00:50. The lounge is off.
- **Catch:** by that clock Late had started and Owl was due, so Late's hold was judged on that tick: released, remembered
  under Late's own day, saved and logged ("'Late' hold released"). On its real night, with the lounge on, Late's hold was
  already gone and Owl came at 00:50.
- **Rule now:** the night's step judges the holds only of last night's chapters that may run, and none marked after
  midnight runs before the place is known. So no hold of one is judged, remembered, saved or logged by the UTC clock.
- **Guarded by:** `tests/test_after_midnight.py::test_no_tails_hold_is_judged_on_the_utc_tick`; in the gap and during a
  chapter marked so (no end, release or start judged): `::test_the_first_tick_with_no_place_known_ends_releases_and_triggers_nothing_of_the_night`.

### A chapter after midnight held back by a hold of the night
- **Scenario:** Overnight (23:30) holds the next chapter back while the lounge is on; Late is marked after midnight at
  01:00. The lounge goes off at 01:30. The same with Late holding Owl (00:50, marked) until 02:00.
- **Catch:** a hold of last night's rows was judged by the day's rule (a release on another date than the holder's day
  lets go), so after midnight it no longer held: at 01:00 the status said no chapter held, while Late waited; and the
  end step's pass judged the holder against the new date's first start (07:00), not against Late.
- **Rule now:** in a night with a chapter marked after midnight, last night's holds defer a row only until the bound (the
  new date's first chapter of its own); a release at or after it lets go. The end step re-runs the night's step after
  an end, so last night's holds are judged first. Late starts at 01:30 (Owl at 02:00), from the release.
- **Guarded by:** `tests/test_after_midnight.py::test_a_tail_held_back_starts_when_the_hold_lets_go_after_midnight`,
  `::test_a_tail_held_back_by_a_tail_starts_when_the_hold_lets_go`, `::test_a_tail_held_back_until_the_bound_never_runs` and
  (a release exactly at the bound: the new date's chapter wins) `::test_a_hold_that_lets_go_exactly_at_the_bound_leaves_the_tail_unrun`.

### A hold of a chapter after midnight keeps the morning waiting
- **Scenario:** Late (marked, 01:00) holds the next chapter back while the lounge is on, until 09:00 at the latest; the
  new date's Morning is at 07:00. The lounge goes off at 07:30.
- **Catch:** the carry-over's `until` was cut to the bound (07:00), though Late ran on past it, holding Morning back (the
  chapter and its hold were shown).
- **Rule now:** the carry-over runs until the new date's first start the holds leave, as a carried holder's does with no
  mark (the same `until` as the same night unmarked). The status says Late holds and Morning waits; Morning starts at
  07:30, and the carry-over on that tick is the next tick's.
- **Guarded by:** `tests/test_after_midnight.py::test_a_tails_hold_keeps_the_mornings_first_chapter_waiting`.

### An end that ends a held chapter after midnight starts the next on the same tick
- **Scenario:** Late (marked, 00:30) holds the next chapter back while the lounge is on and ends when the door goes off;
  Owl (marked, 00:50) waits. The door goes off at 01:30 with the lounge still on.
- **Catch:** Late's hold was not shown after midnight (judged by the day's rule), and the end step's pass recomputed
  today's rows only, so it did not see Owl as the row the end lets run.
- **Rule now:** a chapter's end ends its hold; the end step re-runs the night's step, so Owl starts on that tick, from
  the end. The end is remembered under Late's own day.
- **Guarded by:** `tests/test_after_midnight.py::test_a_tail_with_a_hold_and_a_waiting_end`.

### A waiting end's earliest on a chapter after midnight
- **Scenario:** Late starts at 01:00 (marked); its end waits for the door to go off from 00:45. The door goes off at 01:30.
- **Catch:** the earliest was read on Late's own day (the evening before), so it had long passed and the end came at
  01:30, though the earliest is before the start.
- **Rule now:** a waiting end's earliest on a row marked after midnight is read on the date it starts, as the schedule
  reads it: an earliest at or before the start is the next night's, and nothing ends Late tonight.
- **Guarded by:** `tests/test_after_midnight.py::test_a_tails_waiting_end_counts_its_earliest_from_its_own_start`;
  remembered across a restart: `::test_a_waiting_end_on_a_tail_is_remembered_across_a_restart`.

### The default in a gap of the night, and after its last chapter
- **Scenario:** Dusk ends at 23:00 and Late (marked, 01:00) ends at 03:00 (or at sunrise); the new date's template picks
  another default (Glow). Or Overnight ends at 00:30 before Late; or Late and Owl (marked, 03:00) with a gap between. Or
  the new date runs a template with only a default, an empty one, or none.
- **Catch:** at 00:00 the new date's default (Glow) took over in the gap, a chapter change in the middle of the night,
  dated by the new date, so the night's lamps saw a new night. The first fix then kept the night's own default after
  its last chapter too, so a day after an event night sat on the event day's default until its first chapter; and it
  left the gap to the new date's default (or to nothing, the status idle) when the new date had no chapter of its own.
- **Rule now:** while a chapter of the night is still to come before the new date's first chapter of its own (a later
  one, or one armed that waits for its condition; on a new date with no chapter of its own, the ones with an end, as
  nothing bounds them), the default in the gap is the night's own day's (one run with the one at midnight, or from an
  end after midnight), carried and dated by that day, and ends no night. "Another default at 00:00" is not said while
  it runs into such a night; the status names the chapter of the night next. Once none is to come (the night's last
  chapter has ended), the new date's default takes over from that end, dated by the new date, and ends the night, even
  when it is the same chapter; the status names the new date's first chapter next. When the new date picks no default,
  nothing is current from that end until its first chapter (nothing is sent, the status is idle), as after any end on a
  day with none. When the night's own day picks no default, nothing is current in the gap either (nothing is sent, the
  status is idle and names the chapter of the night next): the new date's default takes over only after the night's
  last chapter that runs has ended.
- **Guarded by:** `tests/test_after_midnight.py::test_a_gap_in_the_night_is_filled_by_the_default`,
  `::test_two_days_with_different_defaults_the_nights_in_its_gap_then_the_new_days`,
  `::test_an_end_after_midnight_before_a_tail_is_followed_by_the_nights_default`,
  `::test_a_tail_ends_at_sunrise_and_the_default_takes_over`,
  `::test_after_the_nights_last_chapter_a_day_with_no_default_runs_nothing_until_its_first`,
  `::test_a_new_date_with_no_chapter_of_its_own_leaves_the_nights_gaps_to_its_default`,
  `::test_an_armed_tail_waiting_for_its_condition_is_still_to_come` and (the night's day with no default: nothing in
  the gap) `::test_a_day_that_runs_nothing_carries_no_endless_tail`.

### A chapter of the night still to come is switched off while the default fills the gap
- **Scenario:** Dusk ends at 23:00 and the night's own default fills the gap before Late (marked, 01:00). At 00:20 the
  day is told to skip Late. Both days pick the same default, or the new date another.
- **Catch:** with nothing of the night to come, the gap went on as a night with no mark: the same default ran on as one
  run dated by the night's day (so the night never ended until the new date's first chapter), or the new date's default
  took over with a start of 00:00, a time that had passed.
- **Rule now:** from the tick that finds none of the night to come, the new date's default takes over, from that tick,
  dated by the new date, and the night ends then (the door light is taken back), also when it is the same chapter. This
  is kept in memory: after a restart in that gap the default is as for a night with no mark.
- **Guarded by:** `tests/test_lamps_left.py::test_a_tail_switched_off_in_the_gap_ends_the_night_then`.

### A gap between the day's own chapters on a night with a chapter after midnight
- **Scenario:** a guest changes the door light at 20:30. Evening ends at 21:00, Overnight runs 22:00 to 00:30, and Late
  (marked, 01:00) runs to sunrise; the default fills the gaps.
- **Catch:** only a default whose next chapter was the one marked after midnight kept the night: the default taking over
  at 21:00 ended it (the door light was sent the default's look), and so would Overnight starting under the default.
  The first fix then kept the night from the start of the day: a door light changed by hand at 15:00, under the default
  before the day's first chapter, stayed left through Dusk and the whole night, where the same template with nothing
  marked takes it back at Dusk. The second fix still kept a later chapter of the same day from ending the night with
  nothing after midnight to come: on a day after a marked night that marks nothing itself, and on a day whose chapter
  after midnight its plan switches off, a door light changed in a gap was not taken back by the next chapter, as with
  nothing marked it is.
- **Rule now:** a chapter marked after midnight never ends a night by starting. While a list holds one, a day's night
  begins at its first own chapter. Before that first chapter all is as with no mark: the first chapter starting under
  the default ends the night, and so does a change of default. From it, while a chapter marked after midnight of the day
  of the chapter before is still to come (tonight's, one the new date lets run; after midnight, last night's), neither
  the default taking over nor a later chapter of that same day ends the night. With none of that day to come, all is as
  with no mark again; and a chapter of a later day starting under the default ends it. Whether a day's first chapter has
  started is read from the lists and the clock, so a restart at any hour reads the same. A day and a day before that mark
  nothing end it as before.
- **Guarded by:** `tests/test_lamps_left.py::test_a_gap_between_the_days_own_chapters_on_a_night_with_a_tail_ends_no_night`,
  `::test_a_days_night_begins_at_its_first_chapter` (with the same template unmarked, and restarts at 16:00, 21:30 and
  00:30), and against the twin with nothing marked:
  `::test_a_day_after_a_marked_night_with_none_marked_of_its_own_runs_as_unmarked`,
  `::test_a_day_whose_chapter_after_midnight_is_switched_off_runs_as_unmarked` and
  `::test_a_change_of_default_before_the_days_first_chapter_ends_the_night_as_unmarked`.

### The default in a gap of the night leaves the lamps' night alone
- **Scenario:** a guest changes the door light at 20:30 (a group left alone once changed). Dusk ends at 23:00, the
  default fills the gap, Late (marked, 01:00) ends at sunrise.
- **Catch:** a change to or from the default ends the night, so at 23:00 the door light was taken back.
- **Rule now:** as in the entry above. The default after the night's last chapter ends the night (it is the new date's,
  dated by it): the door light is switched off there, with the rest, or sent the default's level when both days pick
  the same default, and not before.
- **Guarded by:** `tests/test_lamps_left.py::test_a_door_light_stays_left_through_a_gap_the_default_fills`,
  `::test_the_default_after_the_nights_last_chapter_ends_the_night`,
  `::test_the_same_default_on_both_days_still_ends_the_night_after_its_last_chapter` and
  `::test_a_door_light_stays_left_through_the_tail`.

### The status and the entities on a night with a chapter after midnight
- **Scenario:** Dusk ends at 23:00, Late is marked after midnight at 01:00 (ends 03:00), and the day's default (Night) fills the
  gap; the new date picks another default (Glow). The cards in buildings read `timeline`, `tomorrow`, `carry_over`, `next` and
  `chapter`, and know nothing of a chapter that starts after midnight.
- **Catch:** a row dated tomorrow in `timeline` or `tomorrow.chapters` is drawn at the left of the day, sorted first and tagged
  "Done" (so none is put there). At 00:30 the status said no carry-over (the gap's default is Night, from yesterday) and
  `beneath` named Glow, the default that runs only after Late; once Late started, the carry-over named Late for the whole of
  00:00 to 07:00 on the cards.
- **Rule now:** today's rows marked after midnight are the status's `after_midnight` (rows as `timeline`'s, each with its own
  `day`), a key present only when there are any, and the last thing trimmed for size, after the rows' ends and the default (and
  trimmed like the rows until then). In a gap the default of the day the night belongs to is the carry-over (until the night's
  next row or today's first chapter) and the `beneath`; during a chapter after midnight the carry-over names it, with `since`,
  the time it began (a key only a row that began after 00:00 has). What the cards in buildings draw is what they draw for any
  carry-over: one column from 00:00 to today's first chapter named for it, and "<name> from yesterday runs until <time>" while
  that time is ahead; they cannot be told `since`, so that column is under Late's name from 00:00 once Late has started,
  though before 01:00 it was the default's (at 00:30 the entity says Night). A day and a day before that mark nothing post
  exactly the keys, order and values they always did on the posted entities (`carry_over` has no `since`, the status no
  `after_midnight`). The in-process status (`/status` and the WebSocket) and the API answers are another matter: a row whose
  end waits for a condition and has a hard latest and an earliest gains `end_earliest`, for any template, marked or not (the
  pages need it so as not to work out a waiting end's morning themselves; additive, never posted). `day` and `tail` are on the
  rows of the previews and `GET /days` for every template; `since` and `after_midnight` only where a night has them.
- **Guarded by:** `tests/test_publish.py::test_a_one_storyline_site_with_no_mark_publishes_as_before`,
  `::test_tails_are_published_apart_from_the_timeline`, `::test_the_tails_go_last_in_the_trim`;
  `tests/test_after_midnight.py::test_tails_are_published_apart_from_the_timeline`,
  `::test_the_gap_says_the_nights_default_runs_and_what_is_beneath_it`,
  `::test_a_default_that_began_after_midnight_is_carried_from_then`,
  `::test_the_nights_day_with_no_default_leaves_nothing_beneath_its_gap`,
  `::test_what_is_next_is_the_same_on_the_entities` and `::test_a_day_with_no_tail_publishes_no_after_midnight`; the keys the API answers gain: `tests/test_shared_chapters_api.py::test_the_preview_and_the_days_carry_each_rows_day_and_its_ends_earliest`.

### A template change names a chapter after midnight only when it runs
- **Scenario:** at 23:45 the day is switched, from the next chapter, to a template whose only later row is marked after midnight
  (Owl, 01:00); tomorrow's own first chapter is at 00:30. Or at 00:30, during the carry-over, today is switched to a template
  with a marked row only. And "Apply again" is pressed at 23:45, 00:30 and 01:30.
- **Catch:** the answer said "it takes over at its next chapter, Owl, at 01:00" though tomorrow's 00:30 chapter comes first and
  Owl never runs.
- **Rule now:** the answer names a row marked after midnight only when tomorrow lets it run (the status's own rule); else it says
  "from the next chapter". Apply again applies the chapter running: Overnight at 23:45 and at 00:30 (the carry-over), Late at
  01:30, and the default where it fills a gap, each dated by the night's day (see "A look applied by hand while yesterday's
  chapter runs on").
- **Guarded by:** `tests/test_after_midnight.py::test_a_template_change_names_a_chapter_after_midnight_only_when_it_runs`,
  `::test_a_template_change_after_midnight_names_no_tail_of_the_new_template`,
  `::test_apply_again_answers_for_the_night_as_for_a_carried_chapter` and
  `::test_apply_again_in_a_gap_the_default_fills_applies_the_default`.

### The Planner's carry-over on a night with a chapter after midnight
- **Scenario:** Overnight (23:30) runs past midnight and Late is marked at 01:00; or Overnight ends at 00:30; or Late is marked at
  00:00 and ends at 03:00 into a day that runs only a default.
- **Catch:** the Planner read the day before's last row, which is Late: carried from 00:00 though it starts at 01:00, until the
  day's first chapter.
- **Rule now:** a day's carry-over is the row of the day before that covers 00:00 (`of_the_night`), until the first of its end,
  the night's next row after midnight and the day's first chapter of its own; a day with no chapter of its own carries only such
  a row that has an end (since 0.30.0 by the tick's own rule, `runs_on_into`). A day and a day before that mark nothing are read
  in `day_views._carried_into`, by the same rule.
- **Guarded by:** `tests/test_after_midnight.py::test_the_planners_carry_over_follows_the_night`,
  `::test_the_planners_carry_over_is_cut_where_the_night_has_its_rows_end`, and for days that mark nothing
  `::test_the_planners_carry_over_for_days_that_mark_nothing_is_what_it_was` and
  `::test_the_planners_carry_over_for_the_seed_template_for_a_week`.

### A row of last night that its night's hold kept waiting past midnight
- **Scenario:** a template with a start marked after midnight (Late, at 08:00) and a chapter hold: last night's Dusk holds
  while a meeting sensor is on, keeping Overnight (23:30, not marked) waiting past midnight; the meeting ends at 05:30.
- **Catch:** wrong in the previous release. Overnight was entered again on every tick from 05:30 (a new "Entering
  'Overnight'" line and its scene sent each tick), a manual hold begun under it was released on the next tick as at a chapter
  change, and after a restart it was entered again. `sender.send` dated a marked row by its own day and every other row by
  its start's date, so this row was dated 05:30's date while the tick read it as last night's: every tick saw a new chapter.
  No building ran into it: it needs both a mark after midnight and a chapter hold.
- **Rule now:** a row of last night that the night's step carries is of its own night, like the marked rows it runs beside:
  its look, its music and the lamps' night are dated by its own day (`Running.of_the_night`, true only when the night's
  step ran and the row is carried, so a template that marks nothing is as before). It is entered once, gives way to the
  day's first chapter or ends as usual, survives a restart, and a manual hold under it lasts.
- **Guarded by:** `tests/test_after_midnight.py::test_a_row_its_nights_hold_kept_waiting_is_entered_once`,
  `::test_a_row_its_nights_hold_kept_waiting_is_not_entered_again_after_a_restart`,
  `::test_a_row_its_nights_hold_kept_waiting_gives_way_to_the_days_first_chapter`,
  `::test_a_row_its_nights_hold_kept_waiting_ends_as_usual`,
  `::test_a_manual_hold_under_a_row_its_nights_hold_kept_waiting_lasts`.

### The night's last chapter is let go and is over on the same tick
- **Scenario:** Overnight (23:30) keeps Late (marked, 01:00 to 01:30) waiting while the lounge is on, and ends when the
  door goes off, at 02:00. Late starts then, and its own end has passed. A guest had changed the door light under
  Overnight.
- **Catch:** a fault of 0.29.0: the ends step worked the night out again, and the rest of the tick went on with the night
  as it was before the end. So a chapter of the night still seemed to come: the night did not end, and the door light
  stayed on under the new date's default. (With an end when the building is quiet it also faded to the old day's default.)
- **Rule now:** the ends step hands back the night it finished with, and the tick goes by that. The night ends on that
  tick and the door light goes off with the rest. A ruled change; it needs a chapter after midnight, a chapter hold and an
  end.
- **Guarded by:** `tests/test_after_midnight.py::test_the_night_ends_on_the_tick_its_last_chapter_is_let_go_and_is_over`,
  `tests/test_quiet_end.py::test_the_nights_last_chapter_let_go_by_its_holders_end_fades_to_the_new_dates_default`.

### A chapter of the night that never comes, or is skipped, with one default beneath every day
- **Scenario:** Late waits for the door to go off, which it does not. Or at 00:20 somebody skips it. Both days have the
  storyline's default.
- **Catch:** with the same default on both sides of the handover, the night might never have been handed over, or the
  default been entered again on every tick.
- **Rule now:** a chapter that only waits stays "still to come": the night's default runs on until the morning's first
  chapter and nothing is sent. When it is skipped, the tick that finds the night over hands it to the new day, though the
  default is the same ("A chapter of the night still to come is switched off while the default fills the gap"): its look
  is sent once more, a manual hold is released and the lights left alone for the night are taken back. Once. With a
  default beneath every day this is met more often, as both days then have the same one.
- **Guarded by:**
  `tests/test_storyline_default.py::test_a_night_whose_last_chapter_never_comes_runs_on_until_the_mornings_first`,
  `::test_a_night_with_nothing_more_to_come_hands_over_to_the_new_day_though_the_default_is_the_same`.

### A look applied by hand while yesterday's chapter runs on
- **Scenario:** Evening (18:30, no end) still runs at 00:31. Somebody presses "Re-apply current chapter", or picks one of
  Evening's looks in the app or on a card, which send its id only. Today has an Evening too, at 18:30. The same under Late
  (marked, 01:00), and under a row last night's hold let go after midnight.
- **Catch:** a look applied by hand knew today's rows only. "Re-apply" found nothing to apply. The look picked was taken for
  today's Evening and dated today: its music started again with the press, and the next tick found yesterday's Evening not
  on and entered it again, with its own look, over its fade, and its music once more.
- **Rule now:** with no chapter named, or the id of the one running, the look goes to the chapter running at that moment
  (`timetable.what_runs`), with its row and its own day: the record, the music and the lamps beneath the look are that day's, and
  the tick finds it on. One id on two rows is the one running, so today's Evening cannot be started before its time while
  yesterday's runs. Any other id is looked up among today's rows, as before. With no look picked its music starts again,
  once, as by day.
- **Guarded by:** `tests/test_apply_by_hand_after_midnight.py`,
  `tests/test_after_midnight.py::test_apply_again_answers_for_the_night_as_for_a_carried_chapter`.

## A look because someone has just been seen

Nightlight has two looks: Lit while it is dark and somebody is in the hall, else Quiet, and fades over 10 minutes.

### Somebody walks into the dark hall
- **Scenario:** at 22:00 somebody comes into the hall. The same after others were there in daylight and have left.
- **Catch:** Lit came up over ten minutes: whoever walked through had gone before it was light.
- **Rule now:** a change of look inside the running chapter goes at once, keypad scene and lamps, when somebody is seen
  now, nobody was at the last tick, and with nobody seen the look would be another. On every chapter, and with no setting.
- **Guarded by:** `tests/test_motion_look.py::test_a_look_that_changes_because_someone_is_seen_comes_on_at_once`,
  `::test_its_lamps_go_in_one_burst`,
  `::test_whoever_walks_in_in_the_dark_gets_it_at_once_though_others_left_in_the_light`.

### The look changes for another reason while people are there
- **Scenario:** it gets dark, or light, with somebody in the hall all along; a cloud passes over a full hall; motion
  stops; Nightlight comes on with somebody there; somebody applies Quiet by hand from the hall.
- **Catch:** the first design kept with the look whether somebody was there when it was chosen, and went by that. At dusk,
  and under a cloud, the whole building would have jumped with people in it, and the look applied by hand would have been
  undone at once on the next tick.
- **Rule now:** it asks what the last tick saw, and whether being seen is what changes the look. All of these take the
  chapter's fade, and so does a chapter that comes on. A look that does not depend on motion never goes at once, whoever
  comes, also on the tick on which the light changes. Nothing is stored for any of it.
- **Guarded by:** `tests/test_motion_look.py::test_when_it_gets_dark_with_someone_already_there_the_lit_look_fades_in`,
  `::test_when_it_gets_light_outside_the_lit_look_fades_off_with_someone_there`,
  `::test_a_cloud_with_people_there_changes_the_look_at_the_chapters_pace`,
  `::test_it_fades_off_at_the_chapters_pace_when_motion_stops`,
  `::test_entering_a_chapter_with_someone_there_takes_the_chapters_fade`,
  `::test_a_look_applied_by_hand_with_someone_there_goes_back_at_the_chapters_pace`,
  `::test_looks_that_do_not_depend_on_motion_never_change_at_once`,
  `::test_a_change_of_look_with_nobody_seen_is_as_before_and_stores_no_new_key`.

### The last tick could not tell
- **Scenario:** Cadence starts, or Home Assistant comes back, or the sensor answers again, with somebody in the hall.
- **Catch:** "not known" taken for "nobody" would have sent the look at once at every restart: in the add-on the first
  tick runs before Home Assistant answers.
- **Rule now:** only a tick that found nobody counts. Somebody found by the first tick that can tell gets the look at the
  chapter's pace, and once a tick has found nobody whoever comes next gets it at once. Across a restart somebody who was
  there already changes nothing.
- **Guarded by:**
  `tests/test_motion_look.py::test_someone_found_by_the_first_tick_that_can_tell_is_faded_to_at_the_chapters_pace`,
  `::test_after_a_restart_whoever_comes_once_a_tick_has_found_nobody_gets_it_at_once`,
  `::test_a_sensor_that_answers_again_with_someone_there_changes_the_look_at_the_chapters_pace`,
  `::test_after_a_restart_someone_who_is_there_already_changes_nothing`.

### The tick on which they come breaks, or cannot send
- **Scenario:** sending the look fails on the tick on which somebody walks in; or a manual hold is in force then, and ends
  a minute later.
- **Catch:** what the tick saw was remembered before it sent. After a tick that broke while sending they had no longer
  just come, and the look took ten minutes. Read from the posted status, it would have gone with any change to that.
- **Rule now:** it is a value of its own, remembered once the tick is through what it sends: the next tick still sends the
  look at once. A tick that gets through without sending remembers it too, so somebody seen while nothing could be sent
  gets the look at the chapter's pace (see "Known and accepted").
- **Guarded by:**
  `tests/test_motion_look.py::test_whoever_comes_on_a_tick_that_breaks_while_sending_gets_the_look_at_once_on_the_next`,
  `::test_whoever_comes_while_nothing_can_be_sent_gets_the_look_at_the_chapters_pace_when_it_can`,
  `::test_the_tick_does_not_read_who_was_there_from_the_status`.

### "Run only when occupied" and an away period
- **Scenario:** the building is in use, or a visit is on, and the light outside changes; a look is applied by hand in an
  empty building; either mode begins, or ends, with somebody on the sensor.
- **Catch:** there "motion" means the building in use, or somebody visiting. Compared from tick to tick, a mode that ended
  with "empty" as its last word read as somebody just walking in, and the look jumped.
- **Rule now:** in both modes nobody asks the chapter's own sensor, and what was seen is not known. Whoever walks in gets
  the look at once by those modes' own way, as before, and every other change takes the chapter's fade, as before.
- **Guarded by:** `tests/test_motion_look.py::test_in_a_building_that_runs_only_when_occupied_only_walking_in_is_at_once`,
  `::test_during_a_visit_the_light_outside_changes_the_look_at_the_chapters_pace`,
  `::test_a_look_only_counted_as_on_changes_at_the_chapters_pace_after_a_resume`,
  `::test_a_look_applied_by_hand_in_an_empty_building_goes_back_at_the_chapters_pace`,
  `::test_run_only_when_occupied_starting_with_someone_there_is_as_before`,
  `::test_run_only_when_occupied_stopping_with_someone_there_changes_the_look_at_the_chapters_pace`,
  `::test_an_away_period_starting_with_someone_there_is_as_before`,
  `::test_an_away_period_ending_with_someone_there_changes_the_look_at_the_chapters_pace`.

## Dark or light outside, as an entity

### What it says, and how often
- **Scenario:** a site's own automation waits for `sensor.cadence_sky` to say `dark`. The light sensor reports every few
  seconds, drops out for a minute, or for an hour, or there is none.
- **Catch:** a post with every reading would be a row in Home Assistant's recorder every few seconds. And an answer worked
  out apart from the looks could say light while Nightlight's dark look is on.
- **Rule now:** dark or light is what a look's condition reads. It is posted when that answer, the level, or whether the
  light sensor is followed or the sun, changes, with the light and the sun as they were then and since when. A short
  dropout that is waited out is still the sensor's.
- **Guarded by:** `tests/test_sky_entity.py::test_the_entity_says_dark_for_the_first_level_and_light_for_any_other`,
  `::test_it_says_what_the_looks_go_by`, `::test_it_is_built_again_only_when_its_answer_changes`,
  `::test_it_says_sun_while_the_sensor_is_not_followed`, `::test_with_no_light_sensor_it_is_the_suns_answer`.

### It comes and goes with the others
- **Scenario:** Home Assistant restarts; a storyline is added, renamed or removed; Cadence stops; the entity cannot be
  built.
- **Catch:** built outside the guard the others have, one that failed stopped the whole tick.
- **Rule now:** it is posted again as it was after a reconnect, is `unavailable` after a stop, and goes with its
  storyline. Each storyline has its own, on the one light sensor. One that cannot be built stops neither the tick nor the
  other entities, and is there as soon as it can be.
- **Guarded by:** `tests/test_sky_entity.py::test_a_reconnect_posts_it_again_as_it_was`,
  `::test_another_storyline_has_its_own_under_its_own_id`,
  `::test_it_is_unavailable_after_a_stop_and_removed_with_its_storyline`,
  `::test_one_that_cannot_be_built_stops_neither_the_tick_nor_the_other_entities`.

## A start by light

### A template with no start by light
- **Scenario:** every building today: no start carries a light level.
- **Catch:** the new step runs on every tick, and from the night's step; any line of it past its first test could change what
  such a building sends, saves or says.
- **Rule now:** `starts._arm_light` returns at once unless a row it is given has `light_from`; the replay in `rows.resolve` reads
  only rows with `light_from`. The recorded day replays unchanged.
- **Guarded by:** `tests/test_start_by_light.py::test_a_template_with_no_light_start_never_arms_one` (the seed template through a
  day with a restart, a day carried into the morning, and the night template with a restart: no line past the first test runs),
  `tests/test_as_before.py`.

### A reading that is not to be trusted
- **Scenario:** the engine restarts in the window with the light already low; Home Assistant drops and comes back; the sensor
  died three hours ago after saying 0 lx and the sun is below +3 degrees, so the sky counts the old reading as live.
- **Catch:** after a restart or a dropout the smoothed value is a median of one reading, and the sky's own "usable" does not wait
  after a restart; a dead sensor that last said 0 would start Dusk the moment the window opens.
- **Rule now:** a chapter starts by light only on a tick where the reading is `steady` (live on every reading for a whole
  smoothing time since the tracker was created, loaded, held or last read nothing live) and `fresh` (the sensor reported within
  the smoothing time, or within the stale time when smoothing is off, and never longer ago than the stale time, whatever the
  sun's height), Home Assistant is connected and the place is known. Otherwise the sun time is the start, as before.
- **Guarded by:** `tests/test_start_by_light.py::test_a_restart_before_it_fired_waits_for_a_steady_reading`,
  `::test_nothing_starts_by_light_while_home_assistant_is_away`, `::test_a_dead_sensor_that_last_said_zero_starts_nothing`,
  `::test_no_sensor_starts_at_the_sun_time`, `::test_a_short_dip_is_not_enough`.

### A sensor that has gone silent, its last value sampled again and again
- **Scenario:** a storm: the light sensor says 20 lx every minute until 16:15, then nothing. Dusk's window opens at 16:43.
  Or the sensor goes silent inside the window while a hold keeps Dusk waiting; or it only reports every 20 minutes.
- **Catch:** at the window's opening the last report was 29 minutes old, inside the stale time (30 minutes), so the sky still
  read it live and steady, and its 15-minute median was 20 lx: the tracker samples the same old value on every tick. Dusk
  started by light three hours before its sun time on a sensor that had said nothing for half an hour. "Fresh" was the stale
  time, twice the smoothing time.
- **Rule now (the controller's ruling):** for a start by light the sensor must have reported within the smoothing time
  (`SkyReading.fresh`: the last report's age at most `min(stale, smooth or stale)` minutes; the stale time when smoothing is
  off). The smoothed value then rests on reports made inside the time it smooths over. Nothing else the sky decides changes:
  the level, `live`, `usable` and `steady` are as they were. A sensor that reports every 20 minutes can start a chapter by
  light only in the 15 minutes after a report.
- **Known remaining strip (ruled to stand):** a sensor's last word is believed for one smoothing time (the pages' "judging
  time"), before the window and inside it alike. Silent from 16:34, its last report is 10 minutes old at the window's first
  tick (16:44), and Dusk starts by light there. Inside the window: bright every minute until 16:59, one report of 5 lx at
  17:00, then silence: the tracker samples 5 lx again on every tick, its 15-minute median turns dark at 17:07, and Dusk starts
  by light then, on a report 7 minutes old. So a sensor that goes quiet after a dark report can start the chapter within a
  smoothing time of that report: when the window opens, at the "not before" time, or about half a smoothing time after the
  report. Home Assistant counts a report only when the value changes (the engine reads `last_updated`), so a sensor that
  repeats the same number is silent to Cadence.
- **Guarded by:** `tests/test_start_by_light.py::test_a_sensor_silent_since_before_the_window_starts_nothing_by_light`,
  `::test_a_sensor_silent_for_less_than_the_smoothing_time_can_still_start_it` (the strip, pinned),
  `::test_a_sensor_that_goes_quiet_in_the_stretch_is_believed_for_a_judging_time` (the 17:00 / 17:07 case, pinned),
  `::test_a_sensor_that_goes_silent_in_the_window_is_trusted_only_for_the_smoothing_time`,
  `::test_a_slow_sensor_starts_it_only_within_the_smoothing_time_after_a_report`, `::test_with_smoothing_off_the_stale_time_is_the_limit`,
  `tests/test_sky.py::test_fresh_is_a_report_within_the_smoothing_time`, `::test_fresh_has_no_allowance_for_a_low_sun`,
  `::test_a_reading_live_only_by_the_low_sun_can_be_steady_and_not_fresh`.

### The first tick before the building's place is known
- **Scenario:** a first start; connected, but Home Assistant has not yet said where the building is, so the clock reads UTC and
  there is no sun: a start by the sun falls back to 12:00 by that clock, and its window can hold `now`.
- **Catch:** it would start, be recorded and be saved by a clock that is not the building's.
- **Rule now:** nothing is judged, recorded or started by light while the place is not known.
- **Guarded by:** `tests/test_start_by_light.py::test_nothing_starts_by_light_on_the_utc_tick`.

### Remembered as a waiting start is
- **Scenario:** a restart after Dusk started by light, with the light back up; a chapter that waited for a condition, started at
  21:00, and was then changed to a start by the sun with a light level on the same day.
- **Catch:** without a record the row would read as not started (its start is the sun time) and the restart would send the
  previous chapter's look; a record of a waiting start after the sun time would move a sun start later.
- **Rule now:** the start is kept in `triggered` under the row's own day's key, saved, and pruned as a waiting start's is.
  `rows.resolve` replays it onto a row with `light_from` only when it is before the sun time; one at or after it is ignored and the
  sun time stands.
- **Guarded by:** `tests/test_start_by_light.py::test_a_restart_after_it_fired_keeps_it_started`,
  `::test_a_record_at_or_after_the_sun_time_is_not_a_start_by_light`.

### What looks ahead before and after it starts
- **Scenario:** a manual hold begun under Daytime, announced until Dusk's sun time; the status's next chapter; a waiting end on
  Dusk; Dusk in a dry run.
- **Catch:** a start by light is unannounced: until it fires everything ahead must still see the sun time, and on the tick it
  fires nothing may still say Dusk starts at its sun time, nor keep a hold that was until then.
- **Rule now:** until it fires the row is a plain sun start (not pending, `start` the sun time). The step runs before the current
  chapter is chosen, so on the tick it fires Dusk is the current chapter, the hold is released at the chapter change, the next
  chapter is the one after Dusk, and Dusk's waiting end with no earliest counts from the time it started. Activity says
  `'Dusk' started by light: N lx (the sun time was HH:MM)` before the usual line; the journal's chapter event has `by: "light"`.
  In a dry run it is recorded and said as for real and its look is only logged.
- **Guarded by:** `tests/test_start_by_light.py::test_dusk_starts_sooner_when_it_is_dark_enough`,
  `::test_a_chapter_started_by_light_can_be_held_and_ended_by_a_waiting_end_with_no_earliest`,
  `::test_a_dry_run_records_the_start_by_light_and_sends_nothing`.

### A chapter placed between the window and the sun time
- **Scenario:** Daytime 08:00, Afternoon 18:00, Dusk by light (sun time 19:43), dark from 17:45; or Afternoon waits for a
  sensor from 17:00 (at 18:30 at the latest); or Afternoon is itself by light at sunset; or, in the night, Owl marked at 04:00
  before Late marked at dawn by light.
- **Catch:** rows keep their order by the sun time, so Dusk started at 17:45 stayed current past 18:00 and Afternoon never ran,
  while the status still named Afternoon at 18:00 next and a hold begun at 17:50 was announced "until 18:00" and not released then.
- **Rule now (the controller's ruling):** a chapter starts by light only as the next chapter: not while another switched-on row of
  its list is still to come before its sun time (a start at or after now, so one starting on this very tick counts; or a row that
  waits for its condition from before that time and has not started), judged on the rows as they stood when the step began. Once
  that chapter has started, the light start may start on a later tick in its window. A row switched off for the day is not waited
  for. In the night's step the list is last night's rows marked after midnight; the bound is kept as before.
- **Guarded by:** `tests/test_start_by_light.py::test_a_chapter_by_light_waits_to_be_the_next_one`,
  `::test_a_chapter_between_switched_off_for_the_day_is_not_waited_for`, `::test_a_chapter_between_that_waits_is_waited_for`,
  `::test_two_chapters_by_light_in_a_row_start_one_after_the_other`,
  `::test_a_marked_chapter_by_light_waits_for_the_nights_chapter_before_it`,
  `::test_a_marked_dawn_chapter_starts_by_light_in_the_night` (the bound).

### Last night's chapter still to come
- **Scenario:** last night's Late is marked after midnight at 05:00; today's first chapter, Morning, starts by sunrise once the
  light is above 200 lx, and it is from 03:50 (a porch lamp near the sensor). Or Late waits for the building to be asleep.
- **Catch:** the next-chapter rule looked only at today's list: Morning started by light at 04:05, became the night's bound,
  and Late never ran, while the status had named Late next.
- **Rule now (the controller's ruling):** for today's list, "only when it is next" also counts last night's switched-on rows
  marked after midnight that the night will still run: before today's first own start as the rows stand without the early
  start, while that is ahead. A waiting one counts until it starts or its latest passes; one the night's hold keeps waiting
  counts until the hold lets it start (see "A chapter hold before it"). Once Late has started, Morning may start by light on a
  later trusted tick. A row switched off for the night, or one at or after an own chapter that has already
  bounded the night, is not waited for.
- **Guarded by:** `tests/test_start_by_light.py::test_a_chapter_by_light_waits_for_last_nights_chapter_still_to_come`,
  `::test_last_nights_chapter_switched_off_is_not_waited_for`, `::test_last_nights_waiting_chapter_is_waited_for_until_it_starts`,
  `::test_last_nights_chapter_the_day_has_taken_over_from_is_not_waited_for`,
  `::test_last_nights_waiting_chapter_the_day_has_taken_over_from_is_not_waited_for`.

### A chapter hold before it
- **Scenario:** Daytime keeps the next chapter waiting while a meeting is on; it is dark and trusted from 17:45, the meeting
  ends at 18:30 (or at 20:00, after the sun time). Daytime's hold keeps Afternoon (15:00) waiting until 17:50, and Afternoon
  has a hold of its own, until 17:30 at the latest (from a start pushed to 17:50: tomorrow's 17:30). Yesterday's Evening holds
  into the morning, keeping today's Early (05:00) waiting; last night's Overnight holds, keeping Late (marked at 05:00) or its
  own rows waiting, while a start by light of the morning or of the night is in its window.
- **Catch (history of the review rounds, not the code as it is):** the step first ran before the holds were applied: Dusk was
  recorded and said "started by light" at 17:45 and then held back. An earlier attempt re-derived the hold rules in a helper
  (`_holds_now`, since removed) from the starts before the holds had pushed them: a holder's hard end read from 15:00 instead
  of 17:50 let Dusk be recorded and said by light while Afternoon held it, and its row kept `by: "light"` when it started at
  the hold's release; and a row a hold had kept waiting looked started, so on the tick the hold let go the start by light
  jumped Afternoon, Early or Late, which never ran.
- **Rule now (the controller's rulings):** the start by light is decided after the holds, from the rows as the holds left them,
  before the current chapter is chosen. A row a hold keeps waiting is a row still to come, and the chapter running must not have
  started on this tick (since the last tick's time), so a row a hold let go is entered, sent and seen first and the start by
  light comes on a later trusted tick. Last of all, only when nothing else stands in the way (trusted, past the number, in
  the window, nothing to come, nothing started this tick), the chapter running's own hold, if it has not let go, is asked of
  `chapter_holds.release` itself with `ask=True`: the same rules, read only (nothing recorded in `released`, saved, logged or sent).
  While it holds nothing happens. When it would let go, its release is recorded through `chapter_holds.release` as at any start of the
  next chapter and the chapter starts by light on that same tick: the hold kept only this chapter, nothing between. So a hold
  is never changed by a later chapter's light level on a tick nothing starts. A hold the holds found active is always the
  running row's, as every row after it waits. Nothing is recorded, said or marked `by: "light"` unless the chapter is the
  current chapter at the end of that tick; every test of `tests/test_start_by_light.py` checks this on every tick
  (`_a_start_by_light_is_the_chapter`).
  A hold past the sun time follows the usual hold rules, and the chapter it lets start is not by light.
- **Guarded by:** `tests/test_start_by_light.py::test_a_chapter_hold_before_it_keeps_a_start_by_light_from_coming`,
  `::test_a_chapter_hold_that_lasts_past_the_sun_time_follows_the_hold`,
  `::test_a_hold_that_has_let_go_does_not_keep_a_start_by_light_waiting`,
  `::test_a_hold_released_earlier_in_the_day_does_not_keep_a_start_by_light_waiting`,
  `::test_a_hold_of_a_chapter_after_it_does_not_keep_a_start_by_light_waiting`,
  `::test_yesterdays_chapter_holding_into_the_morning_keeps_a_start_by_light_waiting`,
  `::test_last_nights_hold_keeps_a_marked_start_by_light_waiting`,
  `::test_a_chapter_a_hold_kept_waiting_runs_before_a_start_by_light` (with its twin with no light level),
  `::test_a_hold_pushed_with_its_chapter_keeps_a_start_by_light_waiting`,
  `::test_a_chapter_yesterdays_hold_kept_waiting_runs_before_a_start_by_light`,
  `::test_yesterdays_hold_pushed_with_its_chapter_keeps_a_start_by_light_waiting`,
  `::test_last_nights_chapter_its_own_hold_kept_waiting_runs_before_a_start_by_light` (and `::..._with_no_light_level`),
  `::test_last_nights_own_chapter_its_hold_kept_waiting_runs_before_a_start_by_light`,
  `::test_last_nights_own_chapter_its_hold_kept_waiting_runs_before_a_marked_start_by_light`,
  `::test_a_chapter_between_by_light_after_a_hold`, `::test_a_restart_on_the_tick_after_a_hold_let_go`,
  `::test_by_light_only_on_a_chapter_that_started_by_light`, `::test_nothing_starts_by_light_on_the_utc_tick` (a first tick by
  the building's clock enters Daytime first),
  `::test_asking_a_hold_records_nothing_when_nothing_starts_by_light` (the twin with no light level, tick by tick),
  `::test_a_hold_that_would_let_go_lets_dusk_start_by_light_on_that_tick`,
  `::test_a_hold_that_holds_then_lets_go_lets_dusk_start_by_light`, `::test_asking_whether_a_hold_would_let_go_records_nothing`.

### An end between a start by light and the sun time
- **Scenario:** Dusk (sun time 19:43) ends at 19:00, or at 21:00, or waits for the building to be asleep from 19:00 or from
  21:00; it starts by light at 17:45 one day and at its sun time another.
- **Catch:** read against the time it started, an end at 19:00 would end Dusk at 19:00 on a dark day and run on to the next
  day's 19:00 on a clear one: the same template meaning two things.
- **Rule now (the controller's ruling, as built):** an end is read against the chapter's sun time, whatever moment it started by
  light: a time at or before the sun time is the next day's, one after it the same day's; a waiting end's earliest likewise.
  (A waiting end with no earliest counts from the time the chapter started.)
- **Guarded by:** `tests/test_start_by_light.py::test_an_end_is_read_against_the_sun_time`.

### A chapter hold's hard end on a chapter that started by light
- **Scenario:** Dusk (sun time 19:43) holds Night (22:00) back while a meeting is on, from 17:30, "until 19:00" (or "until
  21:00"); it starts by light at 16:44 one day and at its sun time another; Cadence restarts at 20:00 on the dark day.
- **Catch:** `chapter_holds.release` counted the hard end from the chapter's start: "until 19:00" was 19:00 the same day on the dark day
  (started 16:44), so Night was let through at 22:00, and 19:00 the next day on the clear day (started 19:44), so Night was
  held back: the same template meaning two things.
- **Rule now (the controller's ruling, the twin of the one for ends):** for a row that started by light (`by == "light"`, its
  `nominal` the sun time) the hard end is read against the sun time: a time at or before the sun time is the next day's, one
  after it the same day's. Every other row counts from its start, exactly as before. The ask (`ask=True`) takes the same path.
- **Guarded by:** `tests/test_start_by_light.py::test_a_chapter_holds_hard_end_is_read_against_the_sun_time` (dark and clear,
  "until" before and after the sun time), `::test_a_chapter_holds_hard_end_after_a_restart_is_read_against_the_sun_time`.

### A start by light whose own end is already due
- **Scenario:** Dusk ends when the building is asleep, with no earliest; the building is already asleep when it is dark enough
  at 17:45. Or the building wakes at 18:10; or it never wakes; or the end waits from 21:00; or Dusk has a fixed end.
- **Catch:** Dusk started by light and ended on the same tick: Activity said "started by light" then "ended by asleep", both
  were recorded, nothing was sent and no chapter was current at the end of the tick.
- **Rule now (the controller's ruling):** a chapter does not start by light on a tick where its own end would come at once.
  Its waiting end is asked of `ends.arm` itself with `ask=True` (the same rules, and nothing written: nothing in `ended`, on
  the row, saved or said, and for an end on motion not the time motion was last seen, which the motion read passes over when
  asked), before its hold is asked. Nothing is recorded or said; it may start by light on a later trusted tick when
  that is no longer so, or it starts at its sun time by the usual rules, exactly as with no light level. An end whose earliest
  is still to come does not hold it back. A fixed end never does: it is read against the sun time, so one at or before the
  sun time is the next day's and is never due inside the window.
- **Guarded by:** `tests/test_start_by_light.py::test_a_chapter_does_not_start_by_light_while_its_end_is_already_due`,
  `::test_a_chapter_whose_end_stays_due_starts_at_its_sun_time_as_before` (the twin with no light level, tick by tick),
  `::test_an_end_with_its_earliest_still_to_come_does_not_keep_a_start_by_light_back`,
  `::test_asking_whether_an_end_would_come_records_nothing`, `::test_an_end_is_read_against_the_sun_time` (a fixed end
  before the sun time, started by light), `::test_asking_an_end_changes_no_state_of_the_engine` (every outcome, the whole
  engine and its store compared).

### Asking a motion end leaves the motion it saw unremembered
- **Scenario:** Dusk is by light, with its own motion sensor and an end on motion going quiet for 5 minutes; Daytime holds
  while a meeting is on, until 20:00. It is dark from 17:45 and Dusk's motion is on until 19:58. The start by light asks
  Dusk's end on every tick of its window (motion on: the end would not come), then the hold keeps it waiting.
- **Catch:** the motion read behind the ask remembered each time it saw the sensor on (last at about 19:42 on the review's
  clock). At 20:00 the hold let Dusk start by light and its end came on the same tick, from that remembered time: `ended` at
  20:00 and nothing current, where the twin with no light level kept Dusk on.
- **Rule now:** an ask writes nothing, the motion cache included: `sensors.motion(..., ask=True)` answers without remembering, and
  only `ends.arm(..., ask=True)` passes it. Every other call reads and remembers as before. The asks' other reads (the hold's
  hard end, the chapter key, the hold and end sensors and groups, the settings) were checked and write nothing.
- **Guarded by:** `tests/test_start_by_light.py::test_asking_a_motion_end_does_not_change_a_later_end` (the light twin and
  the twin with no light level, tick by tick from the release), `::test_asking_an_end_changes_no_state_of_the_engine[motion
  on]`, `::test_asking_a_hold_changes_no_state_of_the_engine`.

### Cadence switched off when it fires
- **Scenario:** Cadence is switched off, Dusk's light comes at 17:45, and somebody switches it on at 18:00.
- **Catch:** a start recorded with nothing sent could be told twice, or its look sent twice when Cadence drives again.
- **Rule now:** as a waiting start is: recorded, saved and said at 17:45 with nothing sent; switched on at 18:00, Dusk's look comes up once.
- **Guarded by:** `tests/test_start_by_light.py::test_a_start_by_light_while_cadence_is_off_is_recorded_as_a_waiting_start_is`.

### A start by light on the Away template
- **Scenario:** away lights are on and the Away template's evening chapter starts by the sun with a light level.
- **Catch:** a record under the day's own key would start the day template's chapter of the same id.
- **Rule now:** it starts by light as any chapter does, recorded under the Away template's own key (`away:<id>`).
- **Guarded by:** `tests/test_start_by_light.py::test_a_start_by_light_on_the_away_template`.

### A day's override of a start by light
- **Scenario:** Dusk switched off for the day; its look forced for the day; its start replaced for the day by one with another
  light level.
- **Catch:** the template's own start is not what the day runs: its level would be the wrong one.
- **Rule now:** a row switched off never starts; the level and its way (falling or rising) are read from the start as the day's
  overrides leave it (`apply_overrides`, as `resolve_day` reads it).
- **Guarded by:** `tests/test_start_by_light.py::test_a_disabled_or_overridden_light_start`.

### A chapter of the night that starts by light
- **Scenario:** a dawn chapter marked after midnight with a light level; or the new date's own first chapter (the bound) comes
  before the light does.
- **Catch:** it must be armed after midnight, under its own day's key, and not once the night is over.
- **Rule now:** the night's step arms last night's marked rows by light once the night's holds are applied, only while the night runs
  (`now` before the bound), under yesterday's key with today's prune (so today's records are kept).
- **Guarded by:** `tests/test_start_by_light.py::test_a_marked_dawn_chapter_starts_by_light_in_the_night`,
  `::test_a_marked_start_by_light_keeps_todays_records`.

### Two storylines on one light sensor
- **Scenario:** main and the exterior each have a start by light, with different levels, on the site's one sensor.
- **Catch:** a start, a record or a trusted reading shared between engines would start one storyline by the other's light.
- **Rule now:** each engine has its own sky tracker, `triggered` and Activity.
- **Guarded by:** `tests/test_storylines.py::test_each_storyline_starts_by_light_on_its_own`.

### What a start by light posts
- **Scenario:** a chapter by light is on today's rows, a row after midnight and tomorrow's; the cards installed in buildings read
  the posted rows and know nothing of it.
- **Catch:** a key on every row, or one that changes with the light, would change what every building posts; a card that read
  `light_from` as "starts from" would draw a started chapter as still waiting; trimming it by popping keys in place would
  also change the engine's own `tomorrow`.
- **Rule now:** `light_from` is posted only on a row that has one (after `latest`), and stays there once the chapter has started:
  `start` is the sun time until it starts and the time it started after, so a reader tells them apart by the clock. `by` is not
  posted (the journal's event says it); the status the pages read says `by: "light"` on a row it started. Nothing here moves
  with a reading. It is the first thing the size trim takes (no card reads it, and `start` is true without it), from today's rows,
  the rows after midnight and tomorrow's, and the trim copies tomorrow before it changes it.
- **Guarded by:** `tests/test_start_by_light.py::test_a_template_with_no_light_start_publishes_as_before`,
  `::test_a_light_start_publishes_when_its_window_opens`, `::test_the_row_shows_the_time_it_started_by_light`,
  `::test_a_start_at_the_sun_time_shows_the_sun_time_and_no_by`, `::test_a_light_start_after_midnight_publishes_apart_with_its_window`,
  `tests/test_publish.py::test_light_from_goes_with_the_other_optional_keys_in_the_trim`.

### What the pages draw for a start by light that has come, or is tomorrow's
- **Scenario:** the Planner shows yesterday, where Dusk has a light level; the Now page late in the evening, when the next
  chapter is tomorrow's Morning, a start by light (today's Morning, by the same id, is long past).
- **Catch:** a past day drew "or sooner" and the hatched stretch for a start that had already come; the Next row looked the
  chapter up by id in today's rows only, found today's Morning, past, and showed tomorrow's sun time with no "or sooner".
- **Rule now:** `lightFrom` (`Track.tsx`) answers null for a date before today, so a past day draws neither, except for a row
  whose own start has not come yet: after midnight, last night's column keeps "or sooner" and the
  stretch on a dawn chapter after midnight until its sun time (0.26.0; before, it lost them at midnight). The Planner and the
  slate (`DayColumn`) cut the sun time and the stretch's start to the minute while it may start by light, as the Now track
  does (before 0.26.0 they rounded them, so 15:43:40 read 15:44 there and 15:43 on the Now page). The Now page reads
  the next chapter from today's row only when its time is the row's; otherwise from the rows after midnight and tomorrow's
  (`tomorrow.chapters` carries `light_from`), by id and time. Last night's rows, next while the night runs, are on no list
  the status carries, so their time reads without "or sooner". A template with no start by light draws exactly as before.
- **Guarded by:** looked at in a browser (the front end has no tests).

### The editor asks for the light before anything has been read
- **Scenario:** the start editor opens on a building just started, with no sensor set, or on a storyline whose tracker has not read.
- **Catch:** a route that ticked the engine to answer, or answered from another storyline's reading, or named the sensor.
- **Rule now:** `GET /api/sky/reading` reads the engine's last reading and never ticks; with none it answers from the settings alone
  (`configured`, and `sensor` "unknown" or "none", the rest null or false); it never names the entity.
- **Guarded by:** `tests/test_shared_chapters_api.py::test_the_editor_can_read_the_light_now`.

## Named conditions in Settings

### A condition removed while a rule in another storyline uses it
- **Scenario:** "Group in" is used by the main storyline's look "Breakfast: Dark" and by the rule "Lights up" of a second
  storyline, Exterior. Someone removes it on the Settings page, or renames its id by hand in the settings.
- **Catch:** the save would have left a rule, a look or a music choice naming a condition that no longer exists: it cannot
  tell for good, so a rule above the winner would hold every day's decision back (rule 8) with nobody told why.
- **Rule now:** the save is refused (409) and names every user, of every storyline, the shared chapters and the chapters
  written out in full on templates and days: `condition "Group in" is used by rule(s): Lights up (Exterior); look(s):
  Breakfast: Dark`. A changed id counts as a removal. The same for a calendar a condition names: `calendar
  "calendar.north_hall" is read by condition(s): Group in`. A rename keeps the id, so it is not a removal. Two rules
  that share a name are both named (a rule is counted by its id, not its name).
- **Guarded by:** `tests/test_named_conditions_api.py::test_a_condition_used_by_a_rule_of_the_main_storyline_cannot_be_removed`,
  `::test_a_condition_used_by_a_second_storylines_rule_cannot_be_removed`,
  `::test_a_condition_used_by_a_look_or_a_music_choice_cannot_be_removed`,
  `::test_a_condition_used_in_a_second_storylines_chapter_is_named_with_it`,
  `::test_a_condition_used_in_a_templates_or_days_own_chapter_cannot_be_removed`,
  `::test_a_second_storylines_template_chapter_counts`, `::test_a_rename_keeps_the_id_and_a_changed_id_is_a_removal`,
  `::test_removing_a_calendar_a_condition_reads_is_refused`,
  `tests/test_named_wave.py::test_two_rules_sharing_a_name_both_show_in_a_refusal`.

### A reference to a condition that does not exist
- **Scenario:** a page, an import or a hand-made request saves a rule, a look or a music choice naming a condition id the
  site does not have; or a document already stored names one since removed (an import, a store edited by hand).
- **Rule now:** a new or changed reference is refused (400, `<what> uses a condition that does not exist: <id>`), in the
  settings, a chapter, a template and a day. The same reference stored in the same place still loads and saves, so an old
  document is not locked; it cannot tell ("the condition was removed") and the pages show "(missing condition)".
- **Guarded by:** `tests/test_named_conditions_api.py::test_a_rule_naming_a_missing_condition_is_refused`,
  `::test_a_look_and_a_music_choice_naming_a_missing_condition_are_refused`,
  `::test_a_templates_and_a_days_own_chapter_are_checked_too`,
  `::test_a_stored_reference_to_a_removed_condition_still_loads_and_saves`,
  `tests/test_named_wave.py::test_a_stored_reference_to_a_removed_condition_in_a_template_s_or_a_day_s_own_chapter_still_saves`.

## Calendars that cannot be read

### A calendar left out of Home Assistant's answer
- **Scenario:** one of the calendars set up is unavailable or gone; Home Assistant answers `calendar.get_events` for the others
  and leaves it out (it skips an unavailable entity; with none left the whole call fails).
- **Catch:** the day was kept as an empty list, so "no booking" read as a fact: a rule "nothing booked" took the day as
  vacant, and a music choice "not on the calendar" was chosen.
- **Rule now:** the cache keeps, per day, each calendar's events or that it was not read. A calendar left out, or whose state
  is `unavailable` or `unknown` (whatever it answered), is not read; a condition that reads it cannot tell (a rule goes
  pending; a music choice is passed over). A condition that reads several calendars holds as soon as one that was read has a
  match, and does not hold only when every one it reads was read with no match. Since 0.29.0 a calendar not read first counts
  as it last said (the next entry); this is what is left where nothing it said counts. Negated ("no matching event"), it is
  the other way round: it does not hold as soon as a calendar that was read has a match, and holds only when every one it
  reads was read with none; with no match yet and a calendar not read, it cannot tell.
- **Guarded by:** `tests/test_calendar_read.py::test_a_calendar_left_out_of_the_answer_is_not_read`,
  `::test_a_calendar_unavailable_or_unknown_is_not_read`,
  `::test_a_rule_that_cannot_tell_does_not_take_the_day_until_the_calendar_answers`,
  `::test_a_music_choice_that_cannot_be_told_is_passed_over`.

### What a calendar last said, for 48 hours
- **Scenario:** a group is in tonight and tomorrow night. The calendar stops answering at 23:00 and is back at 00:45.
- **Catch:** at 00:00 nothing could be told, so the booked day began on the default (vacant), and the lights of a building that
  runs only when occupied then went off at 00:15. With an early "decide by" the day stayed so.
- **Rule now:** what each calendar said of each day is kept when it is read (`calendars.last_read`), and counts in its place while
  it cannot be read, for 48 hours (`LAST_KNOWN_HOURS`, each calendar and each day for itself), then it cannot be told, as before.
  One reader gives it to everything that judges or shows (`calendars.day_read`): the rules, looks, music, the coming days, the
  Planner's conditions. The day is taken at 00:00 and says "as last known: the calendar could not be read"; the first good read
  while it is open clears the words, saying nothing, or replaces the decision. What is kept is what the calendars said, never
  what the rules made of it, so a switch in the app, a rule edited and what another calendar says count as they stand. One
  failed read just as a day begins is enough for the words. A coming day of which nothing is kept is as in 0.28.0.
- **Guarded by:** `tests/test_calendar_last_known.py::test_a_booked_night_that_begins_during_an_outage_stays_booked`,
  `::test_a_booking_gone_when_the_calendar_answers_while_the_day_is_open_is_replaced`, `::test_the_same_when_every_read_fails`,
  `::test_what_a_calendar_said_counts_for_48_hours`, `::test_the_48_hours_are_each_calendar_s_own`,
  `::test_the_coming_days_keep_what_was_known`, `::test_a_coming_day_no_rule_takes_says_it_too`,
  `::test_a_coming_day_of_which_nothing_is_kept_names_the_calendar`, `::test_a_day_never_read_is_as_before`,
  `::test_a_calendar_no_longer_set_up_counts_no_more`;
  `tests/test_calendar_last_known_switches.py::test_what_one_calendar_says_while_the_other_is_out_is_kept`.

### The 48 hours run out on a day that is open
- **Scenario:** the calendar has been out for two days. At 10:05 on the third what it last said no longer counts, and today may
  change until 12:00. Today was taken by a pick on that calendar.
- **Rule now:** the two directions differ, because with nothing kept a condition is told by its own conditions only while they
  hold (`rules.picked`). "Group in", switched on by the pick and not holding by itself, can no longer be told: the decision
  stays. "School day" (Monday to Friday), switched off by `Cadence: No school`, holds again by its weekdays: the day goes to the
  school day's template, with a line in Activity. This is while another calendar goes on answering, since each answer judges the
  day again. When every call fails there is no new read: a day a rule has stays until one is answered or the rules are saved.
  **Known:** the 48 hours are the limit the owner chose.
- **Guarded by:** the limit itself by
  `tests/test_calendar_picks.py::test_a_pick_counts_for_48_hours_while_its_calendar_cannot_be_read` and
  `::test_on_still_wins_while_its_calendar_cannot_be_read`; no test of the limit reached on a day already taken (tried by
  hand, both directions, with one calendar out and with every call failing).

### A restart during an outage
- **Scenario:** a group is in for two nights; the calendar cannot be read from 23:30, and Cadence restarts at 23:50 or at 00:10.
- **Rule now:** what a calendar last said is in memory only (the owner's ruling: no booking in the database or its backups), so
  after a restart nothing is known of it until it answers. After 00:00 the day was decided and stored: it keeps its decision and
  its words. Before 00:00 it was not: the day runs the default, as in 0.28.0, until the calendar answers. **Known:** with an
  early "decide by" (00:30, and the calendar back at 00:45) the booked day stays on the default all day; the page then says what
  the calendar would give. A later "decide by" lets the morning put it right; the manual says so.
- **Guarded by:**
  `tests/test_calendar_last_known.py::test_a_restart_during_the_outage_keeps_the_last_known_night_once_it_is_decided`,
  `::test_a_restart_during_the_outage_before_the_night_is_decided_is_as_before`, `::test_no_booking_is_ever_stored`,
  `::test_a_restart_while_no_calendar_answers_lets_no_sensor_in`.

### The clock put back, or put right, after a read
- **Scenario:** the calendars were read while the host's clock was some hours, or days, ahead; the clock is then put right.
- **Catch:** a read from a time still to come would have counted as fresh, or as within the 48 hours, until that time came.
- **Rule now:** a read stamped later than the clock now says is neither fresh (`calendars.cached`) nor within the 48 hours
  (`calendars._still_counts`): how long ago it was cannot be told. The calendars are read again at once. **Known:** a clock put back by some
  hours drops what the calendars said in those hours, so one that is out at that moment cannot be told until it answers. A clock
  that was ahead makes no day one that nobody could judge (below).
- **Guarded by:** `tests/test_calendar_last_known.py::test_what_was_read_under_a_clock_far_ahead_does_not_count_for_ever`,
  `::test_what_was_read_later_than_the_clock_now_says_does_not_count`,
  `::test_a_read_from_later_than_the_clock_now_says_is_not_fresh`, `::test_a_clock_that_was_ahead_makes_no_day_a_missed_one`.

### A booking that ends at midnight, or is written in another time zone
- **Scenario:** a group is in from 18:00 to 00:00. Or the calendar writes its times in another zone: 02:00 to 04:00 UTC is an
  evening here.
- **Catch:** the dates were taken as written, the end's included, so the empty day after the booking counted as booked, and an
  evening could count for the wrong date.
- **Rule now:** an event covers the local dates it touches and no other (`rules.event_days`): timed, both ends in the building's
  zone, and an end at midnight does not count the date that begins there; all day, the end is exclusive, as before. An event
  whose dates do not read covers none. This holds for rules, picks, looks, music and the events the Planner lists.
- **Guarded by:** `tests/test_calendar_picks.py::test_the_local_dates_an_event_covers`,
  `::test_the_first_and_last_date_of_an_event`, `::test_an_event_whose_dates_do_not_read_covers_none`,
  `::test_a_date_past_the_calendar_s_end_does_not_read`.

### "Cannot tell" that lasts, and a calendar gone for good
- **Scenario:** a calendar comes back a minute after it was left out; or it is gone for good and a rule reads it.
- **Catch:** a day read with a calendar missing lived its 15 minutes, so a rule waited up to 15 minutes for nothing. Asking
  again on every tick instead (the first build) made a calendar gone for good cost 17,280 calls a day per storyline, not 96.
- **Rule now:** while a condition that reads a calendar (one it lists, or any when it lists none) has been judged on a day of
  the stretch (yesterday to the 28th day) that calendar was not read for, the tick asks again at most once a minute, on the
  engine's own clock (`RETRY_UNREAD_S`, counted from that engine's last call), each storyline's engine for itself. A calendar
  gone for good costs a call a minute; one that comes back is judged within the minute. That holds as well while what it last
  said is what the condition goes by (0.29.0). A calendar not read that no judged
  condition reads, or one not read on a day outside the stretch, asks for nothing. The limit slows nothing else: a day never
  read or past its 15 minutes, a new date and the first tick after a reconnect are asked for at once, and the Planner's and
  the preview's own calls are made as before. A failing call caches nothing, so while some day of the stretch is stale it is
  tried again on every tick; while every day is still fresh from an earlier read and only an unread calendar is the reason,
  it is tried once a minute. A site that judges no calendar condition is never asked for
  again early.
- **Guarded by:** `tests/test_calendar_read.py::test_a_calendar_not_read_is_asked_for_again_once_a_minute_until_it_answers`,
  `::test_a_calendar_not_read_that_no_condition_reads_is_not_asked_for_again`, `::test_once_a_minute_slows_nothing_else`,
  `::test_each_storyline_keeps_its_own_minute`, `::test_a_day_beyond_the_coming_days_is_not_a_reason_to_ask`,
  `::test_nothing_is_asked_early_before_the_building_is_placed`,
  `::test_a_site_with_no_calendar_condition_calls_and_says_as_before`;
  `tests/test_calendar_picks.py::test_a_look_by_a_calendar_that_cannot_be_read_goes_on_asking_for_it`,
  `::test_an_unread_calendar_is_asked_for_once_a_minute_and_an_outage_said_once` (a condition by hand only that has words).

### Home Assistant not connected
- **Scenario:** the Planner or a rule preview asks for days while Home Assistant is not connected.
- **Catch:** every day asked for was cached as empty for 15 minutes, so rules read "no event" until it expired.
- **Rule now:** no call, nothing cached: every calendar is not read in the answer, and a day read before the connection was
  lost keeps what it read until its 15 minutes are up, and after them counts as the calendars last said (above). A day never
  read is "calendar not loaded", as before.
  Accepted, the one difference for a site with no rule: before, the Planner's month view opened while Home Assistant was away
  cached its days as empty, so the first call after it came back could wait up to 15 minutes; now that call is made on the
  first tick back. The number of calls, what is posted and Activity are the same.
- **Guarded by:** `tests/test_calendar_read.py::test_while_not_connected_nothing_is_asked_nor_kept_as_empty`,
  `::test_a_day_read_before_home_assistant_went_away_is_kept`.

### A failing call, every tick, and one calendar out among several
- **Scenario:** `calendar.get_events` fails for an hour. Or the call answers, and one of two calendars is left out of it.
- **Catch:** the call is tried on every tick, and the warning was written on every tick. Of the one calendar nothing was said at
  all: with bookings on a calendar of its own, an outage of just that one was silent.
- **Rule now:** still tried on every tick while a day of the stretch is stale (once a minute when the days are fresh and only
  a calendar not read asks for it, above); for a storyline that judges a calendar condition (an enabled rule's, or a music
  choice's) the warning `The calendars could not be read: <reason>` is said once per outage, by each storyline's engine, and
  `The calendars are being read again` once a call answers with at least one calendar set up read (not when every one came
  back unavailable or unknown). A storyline that judges none (a paused rule does not count) says the old line each time.
  Known: a music choice counts from the first time this engine judges it until the add-on restarts, even if it is removed
  meanwhile (reading every chapter's music afresh would read the store on every tick of an outage); such a storyline then
  says the new lines, once per outage, instead of the old one each time. Since 0.29.0 the same storylines name a calendar that a
  call which answered left out, or whose state is unavailable or unknown: `The calendar "calendar.north_hall" could not be read`,
  once an outage, and `… is being read again` (`calendars._say_out`). After an outage of all of them with only some back, one
  line is said, `The calendars are being read again`, and the calendar still out is said only when it is back too. One taken out
  of Settings meanwhile is not "back". **Known:** that one line is said as well when no call failed and each calendar had been
  named as out on a line of its own (one back, the other still out). A restart of Home Assistant may write such a pair of lines
  while its calendars load (reasoned from the code, not seen).
- **Guarded by:** `tests/test_calendar_read.py::test_a_failing_call_is_tried_each_tick_and_said_once_per_outage`,
  `::test_two_storylines_each_read_and_say_their_own`, `::test_a_site_with_no_calendar_condition_calls_and_says_as_before`,
  `::test_a_disabled_rule_is_no_calendar_condition`, `::test_back_is_said_only_once_a_calendar_is_read`,
  `::test_a_calendar_out_beside_one_that_answers_is_said_once_an_outage`.

### Calendars set up or removed since a day was read
- **Scenario:** a calendar is added in Settings within the 15 minutes; or a rule names a calendar no longer set up.
- **Rule now:** a calendar set up after the day was read is not read for it (and is asked for on the next tick a condition
  needs it); a calendar a condition names that is no longer set up reads as no event, as before (the Settings save refuses
  removing a calendar a named condition reads).
- **Guarded by:** `tests/test_calendar_read.py::test_a_calendar_no_longer_set_up_reads_as_before_and_one_newly_set_up_is_not_read_yet`.

### Every calendar answers
- **Scenario:** a site with calendar rules whose calendars always answer.
- **Rule now:** the rules are given the day's one list, in Home Assistant's order, exactly as before (not the per-calendar
  form, which would name the first match in the condition's order of calendars). Same calls, decisions and reasons.
- **Guarded by:** `tests/test_calendar_read.py::test_calendars_that_always_answer_are_read_as_before` (recorded at the commit
  before the change and run there too), `::test_the_rules_are_given_the_events_in_home_assistants_order` (the site lists its
  calendars in one order, Home Assistant answers in another).

## A day's decision and the calendar

### A booking added to today before the "decide by" time
- **Scenario:** a weekday rule took the day at 00:05; at 10:00 a booking is added to the calendar, and the storyline decides
  by 12:00.
- **Catch:** a decision was final once made: the day ran the empty-house template though the hall was now booked.
- **Rule now:** a decision made from calendars and dates alone (`TemplateDecision.ahead`) is judged again each time the
  calendars are read, until the "decide by" time that day. Another rule winning replaces it: what the old rule set is taken
  back, the new rule's extras are applied and recorded (`TemplateDecision.set`), and Activity says, once,
  `<day>: now '<template>' (<rule>), was '<old template>' (<old rule>): <why>, from the next chapter` (or `, at once`, below).
  On the day itself the new template comes in as a template changed by hand "from the next chapter" does (the tick's
  `swap`): nothing is sent then, a manual hold stays until the next chapter, and the journal records the change with
  `when: next_chapter`. The replacement is a decision of its own, with its own time (`at`). The same booking added after
  "decide by" changes nothing, and today says what it would have given ("A day that is fixed, and what the calendar would now
  give it", below).
- **Guarded by:** `tests/test_rejudge.py::test_a_booking_added_before_decide_by_replaces_the_decision_from_the_next_chapter`,
  `::test_a_booking_added_after_decide_by_changes_nothing`.

### A replacement whose template has nothing left to start today
- **Scenario:** "Booked" (Standard day) took the day; the booking is cancelled at 10:00 and "Weekdays" now wins: Vacant,
  whose one chapter began at 00:00. Or the decision is removed and the default has no chapter left today.
- **Catch:** "from the next chapter" waited for a chapter of the new template that never came today: the old template's
  09:00 look stayed on all evening and night, until 00:05 the next day.
- **Rule now:** the new template comes in from its next chapter today when it has one still to start (judged on it as it
  resolves for today at that moment: a chapter waiting for its condition that has not started counts, and so does one marked
  after midnight, but only when tomorrow lets it run, as the tick judges it (`lets_run`): tomorrow's first own chapter
  starts after it (a tie goes to tomorrow), or, when tomorrow has no chapter of its own switched on, it has an end); when it
  has none, at once, through the same "now" form of a template changed by hand: the hold is released
  and the look applied with the chapter's own fade, as that form always does. The same for a removal to the default. The
  Activity line ends `, from the next chapter` or `, at once`, and the journal records the same. A person's own change on
  the same tick, or a day put back to automatic, comes in as the person asked, and the line says so.
- **Guarded by:** `tests/test_rejudge.py::test_a_replacement_with_nothing_left_to_start_today_comes_in_at_once`,
  `::test_a_removal_to_a_default_with_nothing_left_to_start_today_comes_in_at_once`,
  `::test_a_chapter_waiting_for_its_condition_is_still_to_start`,
  `::test_a_booking_added_before_decide_by_replaces_the_decision_from_the_next_chapter` (from the next chapter, a hold kept),
  `::test_an_event_removed_before_decide_by_puts_the_day_back_on_the_default` (a removal, from the next chapter),
  `tests/test_named_wave.py::test_a_chapter_after_midnight_that_tomorrow_will_not_let_run_is_not_still_to_start` (a chapter after midnight that
  tomorrow's first chapter keeps from running is not waited for).

### A booking cancelled before or after "decide by"
- **Scenario:** the booking that took the day is deleted at 09:00, or at 13:00.
- **Rule now:** before "decide by", with no rule holding now, the decision is removed (and the plan with it when nothing
  else is on the day); Activity says `now '<default>' (the default), was …: <why the old rule no longer holds>`, and the
  default comes in from its next chapter (at once when it has none left today). After "decide by" the decision stays, and today
  says so (below). A rule that then takes the undecided day
  again before "decide by" (the booking made again) makes a first decision, as before: it comes in at once; only a decision
  replaced or removed waits for the next chapter.
- **Guarded by:** `tests/test_rejudge.py::test_an_event_removed_before_decide_by_puts_the_day_back_on_the_default`,
  `::test_an_event_removed_after_decide_by_leaves_the_decision`,
  `::test_a_day_put_back_on_the_default_is_taken_again_as_a_first_decision`,
  `tests/test_engine.py::test_calendar_rule_follows_the_calendar_until_decide_by`,
  `::test_calendar_rule_survives_event_removal_after_decide_by`.

### The Planner's Reset, then the booking cancelled
- **Scenario:** "Booked" (sets the day occupied and the note "Group in") took the day at 00:05; someone presses Reset in the
  Planner at 09:00; the booking is cancelled at 09:30.
- **Catch:** the Reset dropped the decision but kept the occupancy and the note the rule had written. The scan took the day
  again at once, but recorded nothing it set (those fields were no longer free), so when the cancellation replaced the
  decision there was nothing to take back: the day became "Every day" (Vacant) and stayed forced occupied with the note
  "Group in". Without the Reset, occupancy went back to automatic and the note went.
- **Rule now:** a Reset of today keeps occupancy and notes on the day, as before, but remembers what the dropped
  decision set (`rules_today.reset_set`, in memory). When the scan takes the day again, it first takes that back where the day still
  holds it (`take_back`: a field a person changed since is theirs and stays), then applies its own rule's and records
  them, so a later replacement takes them back. No rule taking the day again (a Reset after "decide by", a day with a
  template chosen and left so, no rule left) leaves them as before; a day with a template chosen that is put back to
  automatic is taken again by the scan, which takes them back then. Only today's Reset is remembered, and only for today:
  a Reset of a past day does not replace it, and the next day's decision takes back nothing. A restart between the Reset
  and the next tick (which the Reset wakes at once) forgets it, and the day is as before this fix. A Reset while the calendar
  cannot be read drops the decision too; the open day is then judged as any open day is, on what the calendars last said, and is
  as last known again (0.29.0; in 0.28.0 it ran the default until the calendar answered). The same for a template chosen for
  today and put back to automatic while the day is open; put back after "decide by" it is the default.
- **Guarded by:** `tests/test_rejudge.py::test_a_reset_before_decide_by_takes_back_what_the_rule_set_so_a_cancelled_booking_leaves_nothing`,
  `::test_a_reset_keeps_a_field_a_person_changed_since_the_decision`, `::test_a_reset_after_decide_by_keeps_what_the_rule_set`,
  `::test_a_reset_on_a_day_with_no_decision_keeps_occupancy_and_notes`,
  `::test_a_reset_of_a_day_with_a_template_chosen_is_taken_back_when_a_rule_takes_the_day_again`,
  `::test_a_reset_of_a_past_day_leaves_today_s_reset_to_be_taken_back`; the day still occupied straight after a Reset, until
  the tick: `tests/test_engine.py::test_detach_day_then_refine_and_copy`; during an outage:
  `tests/test_calendar_last_known.py::test_a_reset_during_the_outage_leaves_the_day_as_last_known`,
  `::test_what_is_read_after_a_reset_counts_again`, `::test_a_reset_before_the_day_is_taken_leaves_what_was_known`,
  `::test_a_day_planned_by_hand_and_put_back_during_the_outage`.

### A calendar that cannot be read on the evening of an occupied night
- **Scenario:** "Group in" (a calendar) above "Every day" (vacant); the night was decided "Group in"; in the evening, before
  a late "decide by", the calendar stops answering; or it is already unread at 00:05 the next night.
- **Catch:** the rule beneath would take the night as vacant, on no evidence.
- **Rule now:** since 0.29.0 the rules are judged on what the calendar last said (above): the decision of the evening stays,
  and the next night is taken by "Group in" at 00:00, as last known. In 0.28.0 the next night ran the default until the calendar
  answered. What is below is for a calendar of which nothing it said counts (never read since the start, or not for 48 hours).
  While a rule above the one that would win (any rule, when none would) cannot tell, because a calendar it
  reads was not read or a named condition in it cannot be told, no decision is made and one already made stays; with none,
  the day runs the default. A rule that waits only on a plain sensor with no answer is today's "pending" and holds nothing
  back, as before. The two are told apart by the kind of condition that cannot tell (`rules.cannot_tell`), never by the
  wording of a reason. A named condition above whose sensor does not answer goes on holding the day whether a calendar is out or
  not; once "decide by" has passed no sensor can take the day, and it is what the calendars last said if nobody could judge it.
- **Guarded by:** `tests/test_rejudge.py::test_a_calendar_that_cannot_be_read_holds_an_occupied_night` (both nights),
  `::test_a_named_condition_that_cannot_be_told_holds_the_day`, `::test_a_sensor_waiting_above_does_not_hold_the_day`,
  `::test_a_rule_below_the_winner_that_cannot_tell_does_not_hold_the_day`,
  `::test_cannot_tell_is_a_calendar_not_read_or_a_named_condition_not_told_never_a_plain_sensor`,
  `tests/test_calendar_last_known.py::test_a_day_never_read_is_as_before`,
  `::test_a_named_condition_whose_sensor_does_not_answer_still_holds_the_day`,
  `::test_such_a_sensor_that_answers_leaves_the_day_to_what_was_known`,
  `::test_a_day_held_by_both_is_what_was_last_known_once_decide_by_has_passed`.

### A day a rule has, while one calendar is out
- **Scenario:** "Wedding" (the north calendar, which is out) stands above "Choir" (the south calendar, which answers). Today was
  taken at 00:00. At 08:00 a booking for "Choir" is made, or cancelled; or a rule is paused; or "Movie" is switched on in the app.
- **Catch:** "Wedding" could not be told, so everything below it waited for the north calendar, all day if need be: the booking
  read on a calendar that answers, and the switch, changed nothing.
- **Rule now:** while the day is open "Wedding" is told by what its calendar last said, so the rest counts on the next tick: the
  decision is replaced, as last known, and its Activity line ends with the words. The words stay until the calendar that was out
  answers and the same rule still wins; nothing is said then. Rules (or conditions, or the calendars list) saved changed count
  also while no call is answered at all, once; nothing else is judged again without a read. A rule paused during the outage
  loses the day it has. After "decide by" nothing of this changes the day but a switch, which then waits (see "A rule above that
  cannot tell").
- **Guarded by:**
  `tests/test_calendar_last_known_switches.py::test_what_the_calendar_that_answers_says_on_the_day_counts_while_the_other_is_out`,
  `::test_a_day_whose_booking_is_cancelled_while_the_other_calendar_is_out_goes_to_the_default`,
  `::test_a_day_whose_booking_is_cancelled_while_the_other_calendar_is_out_goes_to_a_sensor_below`,
  `::test_a_switch_on_a_day_a_rule_has_counts_at_once_while_a_calendar_above_is_out`,
  `::test_an_edit_to_the_rules_counts_on_a_day_a_rule_has_while_the_calendars_are_out`,
  `::test_a_rule_paused_while_no_calendar_answers_loses_the_day_it_has`,
  `::test_the_mark_stays_until_the_calendar_that_was_out_answers`;
  `tests/test_calendar_last_known.py::test_a_booking_seen_on_another_calendar_still_counts`,
  `::test_a_rule_paused_during_the_outage_is_not_brought_back`,
  `::test_a_rule_edited_during_the_outage_counts_as_it_now_stands`.

### A decision as last known that read a sensor
- **Scenario:** "Wedding" (its calendar out) above "Guests" (a sensor). At 00:00 "Guests" takes the day, as last known. The sensor
  goes off at 08:00, and the other calendar is read every quarter of an hour.
- **Catch:** a decision that read a sensor is settled as soon as it is made. Judged again at every read on what the calendar last
  said, the day would have followed its sensor all morning.
- **Rule now:** such a decision is judged again once only, on the first good read while the day is open, since it was made without
  one; what a calendar last said does not judge it again. Then it is settled. The Planner says "May still change until 12:00."
  until then. A switch in the app counts on it at once, as on any decision.
- **Guarded by:**
  `tests/test_calendar_last_known_switches.py::test_a_last_known_day_a_sensor_gave_does_not_follow_the_sensor_during_the_outage`,
  `tests/test_calendar_last_known.py::test_a_sensor_rule_above_does_not_settle_a_last_known_day`,
  `::test_a_booking_gone_below_a_sensor_rule_is_replaced_at_the_good_read`.

### Nobody could judge the day while it was open
- **Scenario:** "decide by" is 00:30. From 23:30 to 00:45 the calendar is down, or Home Assistant is away, or Cadence is
  stopped. The earlier the owner sets that time, the likelier this is.
- **Catch:** once "decide by" had passed no rule was judged at all, so a booked day ran the default to its end though everything
  was back at 00:45.
- **Rule now:** the day is judged once more, on the first tick connected to Home Assistant after "decide by" (`rules_today._rules_for_today`),
  by calendars and dates alone: a sensor can no longer take today. With the calendar down the day has been taken as last known
  already, at 00:00. While Home Assistant is away an open day waits, since nothing can be sent and the first connected tick reads
  the calendars. What tells such a day is one stored date (`judged_on`). A day that was judged while it was open is never judged
  so, also after a restart: a booking made at 13:00 stays out. Nor is a day whose time had passed before the storyline had a rule
  that reads a calendar, a storyline with "decide by" at 00:00, or one whose rules read no calendar: there the day stays on the
  default. A booking cancelled meanwhile is gone, and made again later it changes nothing.
- **Guarded by:**
  `tests/test_calendar_last_known.py::test_a_day_that_nobody_could_judge_while_it_was_open_is_what_was_last_known`,
  `::test_a_calendar_that_first_answers_as_the_day_closes_still_decides_it`,
  `::test_home_assistant_back_while_the_day_is_open_reads_the_calendar_first`,
  `::test_a_booking_gone_by_the_first_tick_after_decide_by_stays_gone`,
  `::test_a_day_judged_while_open_is_not_judged_again_after_a_restart`,
  `::test_a_day_judged_while_open_and_taken_by_none_stays_on_the_default`,
  `::test_a_day_that_closed_before_anything_was_kept_is_as_before`, `::test_a_sensor_takes_no_day_that_nobody_could_judge`,
  `::test_a_storyline_that_leaves_no_time_to_decide_takes_no_day`,
  `::test_rules_that_read_no_calendar_any_more_are_as_before`,
  `::test_a_day_a_rule_had_and_that_was_emptied_after_decide_by_stays_empty`,
  `::test_the_date_judged_is_written_once_a_day_and_each_storyline_has_its_own`, `::test_a_date_that_does_not_read_is_none`.

### A power cut through the whole open time
- **Scenario:** "decide by" is 00:30; the power is off from 23:00 to 02:00. Home Assistant and Cadence start together, and Home
  Assistant answers before its calendars are loaded.
- **Rule now, known, not fixed:** the missed day is judged once, on the first connected tick. Nothing is kept of a calendar over
  the restart, so a calendar rule cannot be told on that tick, no rule takes the day, and it is fixed on the default, though the
  calendar may answer a minute later; the page then says what it would give. As in 0.28.0. A later "decide by" makes it unlikely.
- **Guarded by:** no test of this order; tried by hand. The parts by the entry above.

### A day that is fixed, and what the calendar would now give it
- **Scenario:** today is fixed at 12:00 on "Weekdays" (Vacant). A booking is made at 13:00; or the booking that took the day is
  cancelled at 14:00; or `Cadence: Vacant` is put on the calendar.
- **Catch:** nothing changed, rightly, and nothing said so: the page showed a booking on a day that ran as empty, with no word on
  what a person could do.
- **Rule now:** the day is held against what the calendar and the rules would now give it (`fixed_day.compare`). When that is another
  template, today in the Planner says "The calendar and the rules now give 'Standard day' (Booked); today stays as decided. To
  change today, choose a template here.", the week shows a ⚠, and Activity says it once for each change of that text. Nothing is
  decided, changed or sent. The same template by another rule says nothing. A rule edited after "decide by" shows too, in a
  storyline with a calendar rule, and so does another default. Sensors are not read: a sensor rule can no longer take today. A
  rule below the one that holds that waits on a calendar keeps nothing back; one above does, and then, and while Home Assistant is
  away, the text stays as it was. It goes when the calendar agrees again, when a person plans the day, when the day is opened
  again ("decide by" moved later), when no rule reads a calendar any more, and with the date. A restart neither loses it nor says
  it again. Said again when it went and came back, also after a day planned by hand was given back.
- **Guarded by:** `tests/test_day_is_fixed.py::test_a_booking_made_after_the_day_is_fixed_is_said_and_changes_nothing`,
  `::test_a_booking_cancelled_after_the_day_is_fixed_is_said_and_changes_nothing`,
  `::test_a_vacant_pick_at_13_00_changes_nothing_and_at_09_00_changes_the_day`, `::test_a_day_on_the_default_says_it_too`,
  `::test_the_same_template_by_another_rule_says_nothing`, `::test_a_rule_edited_after_the_day_is_fixed_shows_too`,
  `::test_one_line_for_each_change_of_what_it_would_give`, `::test_it_is_judged_once_for_each_read`,
  `::test_while_the_calendar_cannot_be_read_the_text_stays_as_it_was`,
  `::test_a_rule_below_that_waits_on_a_calendar_keeps_nothing_back`, `::test_a_sensor_rule_above_keeps_nothing_back`,
  `::test_nothing_is_said_while_the_day_is_open`, `::test_a_day_opened_again_or_rules_that_read_no_calendar_end_it`,
  `::test_nothing_is_said_of_a_day_planned_by_hand_or_decided_by_a_sensor`,
  `::test_nothing_is_said_of_a_decision_that_read_a_sensor`,
  `::test_a_day_put_back_on_the_default_is_compared_with_the_default`, `::test_it_goes_with_the_day`,
  `::test_nothing_is_compared_before_the_building_is_placed`, `::test_a_record_that_does_not_read_is_no_text`,
  `::test_a_storyline_whose_rules_read_no_calendar_is_never_compared`, `::test_each_storyline_says_its_own`.

### The night of a day that stays as decided
- **Scenario:** no rule took today, so it runs the default. A booking is made at 14:00, and the page says that today stays as
  decided. The default's last chapter runs on past midnight.
- **Catch:** a day a rule took is stored; one left on the default is not. Once it was yesterday its rules were judged again,
  on the calendar as it was by then, so at 00:00 the running night changed to the other template and its lights with it.
  0.28.0 did the same, but promised nothing. Found by the simulation of 0.29.0.
- **Rule now:** a past day with no decision, no template chosen and no chapters of its own is the default, and no rule is judged
  for it (`decision.past_day`): the night runs on as it was, and the Planner shows the day as "default". A day a rule took keeps its
  decision, as before.
- **Guarded by:** `tests/test_day_is_fixed.py::test_the_night_of_a_day_that_stays_as_decided_runs_on_as_it_was`,
  `::test_a_past_day_no_rule_took_is_judged_by_nothing`.

### A day nobody decided at all
- **Scenario:** a storyline with rules on dates alone is added at 14:00, or Cadence was stopped through its whole open time; or
  "decide by" is 00:00, where no rule takes a day by itself (only a switch in the app gives it one: see "Known and accepted").
- **Rule now:** the same rule: the day ran the default, so it is the default, also for the night past midnight and in the Planner
  afterwards. 0.28.0 changed the night to the rule's template at midnight, and showed the past day by a rule that never had it.
  Ruled so for 0.29.0. The day before a site's first tick reads "default" too.
- **Guarded by:** `tests/test_day_is_fixed.py::test_a_past_day_no_rule_took_is_judged_by_nothing`, and the recorded Planner
  answers of `tests/test_conditions_reported_as_before.py::test_a_site_with_no_named_condition_posts_and_answers_as_before`.

### A first decision part-way through a chapter, with the same chapter ids
- **Scenario:** the default runs only when occupied; at 08:00 the building is empty and dark. At 08:15 a booking is read and
  "Booked" takes the day, whose template was made from the default with **Duplicate** and is lit whoever is there.
- **Catch:** a first decision makes no template change: its look goes out because its chapter is another than the one on. A
  duplicate keeps the ids of its places, so Coffee (`coffee`) was taken for the Coffee already on, though it had only been noted
  in the empty building, or sent before everybody left, or was another shared chapter under the same id. Nothing was sent, and the
  booked building stayed dark until the next chapter.
- **Rule now:** then, and only then, the tick makes the template change a replaced decision makes, at once
  (`settling._passes_for_the_one_on`): when the new template's current chapter has the id of the one on for today, the template is
  another than the last tick ran, and its look is not on (`overlays.look_is_on`), that is, that chapter was only noted, or the
  building has emptied (or is fading off) and the new day does not itself run only when occupied; or the two places use
  different shared chapters. The same shared chapter already on is not sent again and a hold on it stays. A chapter not
  started yet, yesterday's under the same id, and one under another
  id come in as they did. A light switched on by hand in the empty building gives way: its hold ends and the new look is sent.
  A chapter waiting "from the next chapter" goes on waiting, a person's change on the same tick wins, away lights stay, and
  with Cadence switched off or Home Assistant away nothing is sent until Cadence can act again. **Known:** when what counts as on is
  the default beneath, only noted in an empty building, and both templates have the same default, nothing is sent until the
  next chapter, also when somebody comes in meanwhile (on a new day that runs only when occupied, whoever comes in gets the
  look). As in 0.28.0. Another default in the new template is another chapter, and its look is sent. As it was in
  0.30.0 too.
- **Guarded by:** `tests/test_first_decision.py::test_a_booking_read_in_an_empty_building_lights_the_new_day`,
  `::test_the_same_by_a_sensor_rule`, `::test_a_building_used_earlier_in_the_chapter_and_empty_again_is_lit`,
  `::test_a_building_that_is_fading_off_gets_its_look_back`, `::test_the_same_id_with_another_chapter_sends_the_new_look`,
  `::test_a_booking_read_on_the_first_tick_after_a_restart_sends_the_new_look`,
  `::test_lights_switched_on_by_hand_give_way_to_the_new_day`,
  `::test_they_give_way_to_a_new_day_that_runs_only_when_occupied_too`,
  `::test_a_day_taken_while_cadence_is_off_comes_up_when_it_is_on_again`,
  `::test_a_day_taken_while_home_assistant_is_away_comes_up_when_it_is_back`,
  `::test_the_same_chapter_already_on_is_not_sent_again`,
  `::test_a_day_that_also_runs_only_when_occupied_leaves_an_emptied_building_alone`,
  `::test_a_chapter_with_the_id_that_has_not_started_changes_nothing`,
  `::test_yesterdays_chapter_under_the_id_that_is_on_comes_in_as_before`,
  `::test_a_reset_that_gives_the_day_back_to_its_rule_changes_nothing`,
  `::test_a_day_waiting_for_its_next_chapter_goes_on_waiting`,
  `::test_a_person_s_change_on_the_same_tick_comes_in_as_they_asked`, `::test_the_away_lights_stay_when_a_rule_takes_the_day`;
  `tests/test_calendar_last_known.py::test_a_last_known_day_taken_part_way_through_lights_an_emptied_building`. No test of the
  default beneath (tried by hand).

### A Planner page opened before a replacement saves the day
- **Scenario:** the page was loaded at 09:00 with the day decided "Weekdays"; at 10:00 a booking replaces it with
  "Booked"; at 10:05 the page saves a note. The page sends the whole plan, its old decision and extras included.
- **Catch:** the old decision, occupancy and note overwrote the replacement: the template flipped back on the spot (the
  look sent at once, with no wait for the next chapter), and the next read replaced it again with a second Activity line.
  Harmless before 0.26.0, when a decision never changed once made.
- **Rule now:** a day's decision is the server's: `PUT /plans/{day}` keeps the stored one whatever the page sends (null
  included; a reset and a template change have routes of their own). A page whose decision is not the stored one (told by
  rule, template and time, so a page from before this release, which sends no `ahead` or `set`, holding the same decision is
  not stale) was loaded before it changed: occupancy still as the page's own decision left it (its
  `set`, else automatic) was not touched there and keeps the stored value; changed by the person it is theirs and
  wins. The page's old rule note is dropped and the stored decision's note line kept. A page holding the stored decision
  saves everything as sent, as before.
- **Guarded by:** `tests/test_rejudge.py::test_a_planner_page_opened_before_a_replacement_cannot_put_the_old_decision_back`,
  `::test_on_a_page_opened_earlier_a_person_s_own_change_wins`, `::test_a_page_that_is_not_stale_saves_as_before`,
  `::test_a_day_planned_by_hand_or_with_no_decision_saves_as_before`, `::test_a_page_from_before_this_release_saves_as_before`.

### A decision that read a sensor, and one stored by 0.25.0
- **Scenario:** the rule that won, or an enabled rule above it, reads a sensor, directly or through a named condition; or the
  decision was stored before this release.
- **Rule now:** `ahead` is False and the decision is settled, as every decision was before. A stored decision with no
  `ahead` loads as False. A paused (disabled) sensor rule above the winner does not count.
- **Guarded by:** `tests/test_rejudge.py::test_a_decision_that_read_a_sensor_is_never_judged_again`,
  `::test_a_sensor_rule_that_won_is_settled`, `::test_a_named_condition_with_a_sensor_settles_the_decision`,
  `::test_a_day_decided_before_this_release_is_settled`, `::test_a_disabled_sensor_rule_above_does_not_settle_the_decision`.

### What a replaced rule set, and a person's change since
- **Scenario:** the old rule set occupied and a note; a person then changed one of them by hand.
- **Rule now:** a rule only sets a field still at its default (occupancy automatic, its note not yet
  there), so `set` records the value it wrote and taking back puts the default again (its note line removed), but only where
  the day still holds exactly what the rule wrote. A field a person has changed since (another value, the note reworded or
  removed) is theirs and is left; the new rule then sets only what is still free. A person who sets the very value the rule
  had set cannot be told apart: that value is taken back.
- **Guarded by:** `tests/test_rejudge.py::test_what_the_rule_set_is_taken_back_and_the_new_rule_s_applied`,
  `::test_a_field_a_person_changed_since_is_not_taken_back`.

### A day planned by hand
- **Rule now:** a day with a template chosen or chapters of its own is never decided, judged again or changed, its stored
  decision included. Put back to automatic before "decide by", the day's decision is judged at once on a read made while the
  day was chosen (as a rule takes an undecided day at once there), so the change, its answer and its Activity line are about
  the template the day will run; the change comes in as the person asked (now, or from the next chapter), not as a replaced
  decision would. Known: when the calendars are due to be read on that very tick, the judging happens in the tick, after the
  answer was worked out: the answer and the "switched to" line then name the template from before it, and the rule's line
  that follows says what the day runs.
- **Guarded by:** `tests/test_rejudge.py::test_a_day_planned_by_hand_is_never_touched`,
  `::test_a_day_with_its_own_chapters_is_never_touched`,
  `::test_a_day_put_back_to_automatic_is_judged_on_what_was_read_meanwhile`,
  `::test_a_person_s_change_on_the_tick_that_replaces_keeps_what_they_asked_for`.

### Two storylines on one calendar
- **Rule now:** each storyline's engine keeps its own decisions, reads the calendars itself and judges again until its own
  "decide by": one booking can change one storyline's day and not another's, or change them a few minutes apart.
- **Guarded by:** `tests/test_rejudge.py::test_two_storylines_on_one_calendar_each_keep_their_own_decide_by`.

### A restart between the decision and the change, and the same answers read again
- **Rule now:** `ahead` and `set` are stored with the decision. What a decision was last judged on is remembered in memory
  (the cache's stamp, and the rules, named conditions and calendars as set up): a tick with nothing new judges nothing, and
  answers read again unchanged change, save and say nothing. After a restart the first tick judges once more; a change is
  made once.
- **Guarded by:** `tests/test_rejudge.py::test_a_restart_between_the_decision_and_the_change`,
  `::test_the_same_answers_read_again_change_nothing`.

### Before the building is placed, and while Home Assistant is away
- **Scenario:** a first start with nothing saved; a restart; Home Assistant away across midnight.
- **Rule now:** nothing is decided, judged again or replaced before the building's place is known: Home Assistant says it
  at the first connection, and it is saved, so after a restart it is known from the start (`Place._restore`). A first start
  with no saved place decides nothing until the first connection. A first decision needs the place, not the connection, as
  before: while Home Assistant is away the calendars cannot tell, nor does what they last said count (it may no longer be so, and
  nothing can be sent: a rule above the winner that reads one, for an event or a calendar pick, holds the day, and the day runs
  the default until the first connected tick), and sensors read as they last did, as before; a rule on
  dates alone with nothing uncertain above it takes the day at 00:00 during an outage. Judging a decision again needs the
  connection (fresh answers): a read made just before Home Assistant went away is judged once it is back.
- **Guarded by:** `tests/test_rejudge.py::test_nothing_is_decided_or_judged_again_before_the_building_is_placed`,
  `::test_while_home_assistant_is_away_a_decision_stays`, `::test_a_date_rule_takes_the_day_while_home_assistant_is_away`,
  `::test_a_calendar_rule_above_holds_the_day_while_home_assistant_is_away`,
  `::test_after_a_restart_the_day_is_decided_once_the_place_is_known`.

### A rule changed before "decide by", on any site
- **Scenario:** the rules are edited (a rule paused, changed, one added above) after a decision on calendars and dates, on a
  site with calendars or with none; or the named conditions or the calendars list are saved changed.
- **Catch:** first built, a site with no calendar never judged a decision again (it reads nothing), so an edited rule
  counted on one site and not on another.
- **Rule now:** one rule for every site: a decision with `ahead` is judged again until "decide by" when the calendars are
  read afresh, and when this storyline's rules, the site's named conditions or its calendars differ from what it was last
  judged with (`decision.judged_by`, compared on the Settings the tick reads anyway: no store read of its own), also while no
  calendar can be read (0.29.0: see "A day a rule has, while one calendar is out"). So a save
  that changes them judges the day once on the next tick, through the same path; a save that changes nothing else, or an
  edit that leaves the same rule winning as it decided, saves and says nothing (the winning rule's own edits: the next
  entry). Another storyline's rules saved judge only that storyline. A decision that read a sensor stays settled. After "decide by", nothing.
- **Guarded by:** `tests/test_rejudge.py::test_a_rule_changed_before_decide_by_counts_at_the_next_read`,
  `::test_on_a_site_with_no_calendar_a_rule_edited_before_decide_by_is_judged_again`,
  `::test_on_a_site_with_no_calendar_a_rule_edited_after_decide_by_changes_nothing`,
  `::test_an_edit_that_leaves_the_same_rule_winning_saves_and_says_nothing`,
  `::test_a_storyline_s_rules_saved_judge_only_that_storyline_again`.

### The winning rule itself edited before "decide by"
- **Scenario:** "Weekdays" took the day (Vacant, occupied off, the note "Quiet day"); at 10:00, before "decide by", Weekdays
  is set to run Standard day, or only its note or its occupancy is changed.
- **Catch:** the judging compared only which rule won: the same rule still won, so the day kept the old template and the
  old extras, with no line, though "a rule edited before decide by applies today".
- **Rule now:** the rule that wins is compared with the decision as made (`rules_today._as_decided`): the rule, its template,
  and what it sets beside it as it now stands against what the decision recorded (`set`). Any difference replaces the
  decision as another rule would: what the old version set is taken back, the new one applied, one line (`now 'Standard
  day' (Weekdays), was 'Vacant' (Weekdays): Tuesday, from the next chapter`; for extras only, the same template both sides
  and no "from" part, and nothing is sent). A field the decision did not set counts only when the rule now sets it and the
  day leaves it free, so a field a person had already set before the decision, or changed since, is not taken for the
  rule's edit. Known: a field a person had set before the decision (or the rule's note already on the day) and later cleared
  reads as the rule's edit at the next judging, and the rule then sets it, as a first decision would have. After "decide by", and for a
  decision that read a sensor, nothing changes, as before. The same comparison closes the switch's path: a switch that
  brings back the decided rule after it was edited brings the day up to date with the rule as it now stands.
- **Guarded by:** `tests/test_named_wave.py::test_the_winning_rule_s_template_edited_before_decide_by_replaces_the_decision`,
  `::test_what_the_winning_rule_sets_beside_it_edited_before_decide_by_replaces_the_decision`,
  `::test_nothing_edited_in_the_winning_rule_changes_nothing`, `::test_a_field_the_rule_found_taken_is_not_an_edit`,
  `::test_the_winning_rule_edited_after_decide_by_changes_nothing`,
  `::test_the_winning_rule_of_a_decision_that_read_a_sensor_edited_changes_nothing`,
  `::test_a_switch_that_brings_back_the_decided_rule_edited_since_brings_the_day_up_to_date`.

### A site with rules on dates and sensors only
- **Rule now:** the same decisions, reasons, times, conflicts, extras, Activity and posted entities as before (a date rule
  judged again keeps winning; a decision below a sensor rule is settled).
- **Guarded by:** `tests/test_rejudge.py::test_a_site_with_rules_on_dates_and_sensors_decides_as_before` (recorded at the
  commit before the change and run there too).

## A condition switched by hand

### Switched for today, before or after "decide by"
- **Scenario:** "Group in" is switched on at 09:30, or at 13:00 after the storyline's "decide by" (12:00); later off, then
  back to its own rules.
- **Catch:** a switch that only counted at the next calendar read would never reach a day after "decide by", nor a site
  with no calendar.
- **Rule now:** what is switched is the site's (`SwitchedByHand`, one document, read once and kept in memory). On its next
  tick every storyline whose enabled rules use a condition whose switch for today changed judges the switch by its own
  effect (`rules_today.switch_step`, then `rules_today._judge_switch`), whatever the time: when it changes the winner, the new
  template comes in as a replaced decision's does (from its next chapter, at once when it has none left today), with the
  rule line saying `switched on by hand`. The switch itself
  sends nothing and says one line in the site's main log: `<name>: switched on by hand for <date>`, `switched off`, `back
  to its own rules`, the date as Away writes it ("Sep 22").
- **Guarded by:** `tests/test_condition_by_hand.py::test_switched_on_off_and_back_for_today_through_the_route`,
  `::test_a_switch_after_decide_by_judges_the_day_again`.

### A decision that read a sensor, and a day no rule had taken
- **Scenario:** a sensor rule above settled the decision (`ahead` False); or no rule took the day and it runs the default,
  past "decide by"; or a person switched a condition off, which put the day back on the default, and then on again.
- **Rule now:** a person did it: the switch is judged whatever the day's decision, a settled one included, and on a day
  with no decision too, which a rule may then take after "decide by" (the line says `was '<default>' (the default)`). So a
  switch can always be undone. Before "decide by" a day no rule has taken is left to the ordinary scan: a switch that makes
  a rule hold is a first decision, made at once (`'Group' takes <date>: ...`), exactly as a booking making the same rule
  hold is, not a replacement from the next chapter.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_settled_decision_is_judged_again_by_a_switch`,
  `::test_a_switch_takes_a_day_no_rule_had_taken`,
  `::test_a_switch_on_an_undecided_day_before_decide_by_is_a_first_decision_at_once`.

### A rule above that cannot tell
- **Scenario:** after "decide by" a calendar read by a rule above stops answering; "Group in" is switched on.
- **Rule now:** the decision stays while that rule cannot tell (rule 8). The switch is not taken as judged: each tick
  tries again until the rules above can tell, then judges once. The same while Home Assistant is not connected or has not
  said where the building is. A restart meanwhile keeps it waiting (see "A restart"). Since 0.29.0 this is so only after
  "decide by": while the day is open the rule above is told by what its calendar last said, and the switch counts on the next
  tick. A fixed day goes by no calendar, so what one last said does not count for it either.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_switch_waits_while_a_rule_above_cannot_tell`,
  `::test_a_switch_pending_while_a_rule_above_cannot_tell_survives_a_restart`; while the day is open
  `tests/test_calendar_last_known_switches.py::test_a_switch_on_a_day_a_rule_has_counts_at_once_while_a_calendar_above_is_out`.

### A switch made or taken back while the calendar is out
- **Scenario:** a night is booked, and "Group in" is switched off for it in the app. The calendar goes out, and the switch is
  taken back. Or the switch is made and taken back during the outage. Or there are two calendars and two switches.
- **Catch:** the first builds of 0.29.0 kept what the rules had made of the day, the switch in it: taken back, the booked night
  stayed vacant, or ran the default until the calendar answered.
- **Rule now:** only what the calendars said is kept, never a switch. A switch counts as it stands when the day is judged;
  taken back, the day goes by what the calendar last said: the booked night is booked. (After a restart, with nothing kept, it
  waits for the calendar like any day.) A switch that alone made a day certain while Home Assistant was away is no judging of
  that day. A day as last known that a switch makes certain loses the words; a switch that changes nothing leaves them, and
  lets nothing else in.
- **Guarded by:**
  `tests/test_calendar_last_known_switches.py::test_a_switch_taken_back_during_the_outage_no_longer_decides_the_day`,
  `::test_a_booked_night_switched_off_stays_off_and_is_booked_again_once_taken_back`,
  `::test_a_switch_made_and_taken_back_during_the_outage_leaves_a_booked_night`,
  `::test_a_switch_made_and_taken_back_on_the_day_leaves_a_booked_day`,
  `::test_a_switch_made_and_taken_back_while_home_assistant_was_away_all_morning`,
  `::test_a_switch_taken_back_after_decide_by_brings_no_old_answer_back`,
  `::test_a_booking_read_on_one_calendar_while_a_switch_stands_for_the_other_is_kept`,
  `::test_a_booking_cancelled_on_one_calendar_while_a_switch_stands_for_the_other_stays_gone`,
  `::test_two_switches_for_two_calendars_taken_back_one_after_the_other`,
  `::test_a_night_switched_on_with_its_calendar_never_read_stays_on`,
  `::test_a_fixed_day_keeps_its_mark_when_a_switch_changes_nothing`,
  `::test_a_switch_that_changes_nothing_lets_nothing_else_in_while_its_calendar_is_out`,
  `tests/test_calendar_last_known.py::test_a_condition_switched_on_by_hand_makes_a_last_known_day_certain`.

### A switch on an undecided day that is held past "decide by"
- **Scenario:** "South booked" (its calendar unread all morning, and never read since the start, so that nothing it said
  counts) above "Group" (uses "Group in"); decide by 12:00. At 09:00 "Group in" is switched on; the calendar answers at 13:40
  with no booking. Also: "Group in" switched on two days ahead for a day held the same way; and Cadence off overnight, first
  ticking today at 14:00, with yesterday's switches the last it kept and a switch for today.
- **Catch:** before "decide by" a switch on a day no rule had taken was taken as seen at once, leaving the day to the scan,
  even while the scan was held; once "decide by" passed the scan never ran, so the switch was never judged: no decision,
  no Activity line, the day on the default, while the Planner showed "Group in" switched on by hand. The same switch made
  at 13:00 was judged. A day's first tick also took that day's switches as it found them, so a switch set days ahead, or
  one met first after "decide by", was lost the same way.
- **Rule now:** a switch counts as seen by a storyline only when its day has really been judged with it. Before "decide
  by", on a day no rule has taken, it is taken as seen only when the scan can take the day (no rule above cannot tell); held,
  it waits unseen, and after "decide by" it is judged by its own effect once the rules above can tell. Switches seen on
  another day count for nothing today: today's are new until judged (a day with nothing switched is as before). Answered
  before "decide by" with no booking, the scan makes an ordinary first decision at once; answered with a booking, the rule
  above wins and the switch changes nothing and is then seen. Since 0.29.0 a calendar that was read within the 48 hours holds no
  open day: the rule above is told by what it last said, the switch is judged at once, and a booking read after "decide by" does
  not come in through it.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_switch_on_an_undecided_day_held_past_decide_by_is_judged_once_the_rule_above_can_tell`,
  `::test_a_switch_held_before_decide_by_is_a_first_decision_once_the_rule_above_can_tell`,
  `::test_a_switch_held_by_a_rule_above_that_then_holds_changes_nothing_and_is_seen`,
  `::test_a_switch_set_days_ahead_waits_out_a_day_held_past_decide_by`,
  `::test_a_first_tick_after_decide_by_judges_today_s_switch_with_yesterday_s_kept`;
  `tests/test_calendar_last_known_switches.py::test_a_switch_judged_on_an_undecided_day_lets_nothing_in_once_the_day_is_fixed`.

### A date ahead
- **Rule now:** nothing is stored for that day (decisions are only ever today's): the switch is there when the day is
  judged, in the Planner's and `sensor.cadence_days`' predictions at once (every storyline's coming days are worked out
  again on its next tick), and at that day's first decision.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_switch_for_a_date_ahead_changes_nothing_stored_until_that_day`,
  `tests/test_named_wave.py::test_a_switch_for_a_date_ahead_shows_on_the_days_entity_at_the_next_tick` (its `holds` on the very next tick).

### A day planned by hand
- **Scenario:** "Group in" is switched on while today runs a template chosen by hand; hours later, after "decide by", the
  day is put back to automatic.
- **Catch:** left waiting, the switch judged the day on the first tick after "back to automatic": the answer named the
  stored decision's template, and a moment later another came in at once.
- **Rule now:** a day with a template chosen or chapters of its own is never touched by a switch, and nothing is tried on
  later ticks. Putting it back to automatic judges the switches made meanwhile there and then, by their own effect, as the
  tick would (`template_change.ask` calls `rules_today.switch_step` before the scan): the answer and its lines name the template that then
  runs, and the tick after changes nothing. A day given back another way (put back on its template, or saved from the
  Planner without its choice) is judged the same way on its next tick.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_day_planned_by_hand_is_never_touched`,
  `::test_back_to_automatic_after_a_switch_made_while_the_day_was_planned_by_hand`.

### A switch that changes nothing
- **Scenario:** "Group in" switched off on a day it does not hold anyway, while something else changed since the day was
  decided: a booking read after "decide by" for a rule above, the sensor of a settled decision, or the day put back on its
  template after "decide by" (no decision, on purpose). Also: the same value sent twice; a condition no rule of the
  storyline uses, or only a disabled one.
- **Catch:** judging the day live and comparing it with the stored decision let the booking, the sensor or a first decision
  in through the switch: the back door the "decide by" time closes.
- **Rule now:** a switch is judged by its own effect. The day is judged twice with everything else as it is now, once with
  the switches as this storyline last saw them and once with the new ones; when the two winners are the same (rule,
  template and what it sets beside it) only the switch's own line is said, and nothing is saved, sent or said by the rules.
  The same value again writes and says nothing. A switch of a condition no enabled rule of the storyline uses does not
  judge its day at all.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_switch_that_changes_nothing_says_only_its_own_line`,
  `::test_a_switch_that_changes_no_winner_lets_in_no_booking_after_decide_by`,
  `::test_a_switch_that_changes_no_winner_makes_no_first_decision_after_decide_by`,
  `::test_a_switch_on_whose_rule_sits_below_a_booking_after_decide_by_changes_nothing`,
  `::test_a_settled_decision_is_left_by_a_switch_that_changes_no_winner`,
  `::test_a_condition_used_only_by_a_disabled_rule_judges_nothing`.

### A booking read on the tick a switch with no effect is judged
- **Scenario:** before "decide by", a booking for "Booked" is read on the very tick "Group in" is switched off on a day it
  does not hold.
- **Catch:** had the switch's judging marked the day as judged on those answers, the booking read with it would never be
  judged: the day would keep "Weekdays".
- **Rule now:** a switch that changes no winner marks only the switch as seen, not the calendars' answers: the calendars'
  own judging still takes the booking, on that tick or the next.
- **Guarded by:** `tests/test_named_wave.py::test_a_booking_read_on_the_tick_of_a_switch_with_no_effect_is_still_judged`.

### A switch that changes the winner, after something else changed
- **Scenario:** after "decide by" a booking is read for "Booked", a rule BELOW "Group"; then "Group in" is switched on, and
  later off again.
- **Rule now:** with the old switches "Booked" would win, with the new ones "Group": the winners differ, so "Group" comes in
  as a replacement does. When a switch changes the winner, the day is brought up to date with everything as it is then:
  switched off again, the day goes to "Booked", the booking included, not back to the decision made in the morning, and the
  Activity line gives the booking's reason (`calendar: wedding`), not the switch's. The same for a settled decision whose
  sensor has changed.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_switch_on_whose_rule_sits_above_a_booking_after_decide_by_brings_the_day_up_to_date`,
  `::test_a_settled_decision_is_left_by_a_switch_that_changes_no_winner`,
  `tests/test_named_wave.py::test_a_switch_that_brings_back_the_decided_rule_edited_since_brings_the_day_up_to_date` (the decided rule edited
  since: brought up to date with its new template or note).

### A condition that is by hand only
- **Rule now:** it does not hold ("not switched on") on every date it is not switched on for.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_by_hand_only_condition_holds_only_when_switched_on`.

### Two storylines, one switch
- **Rule now:** the site gives every engine the same `SwitchedByHand`: one switch, made through any storyline's route or
  command, reaches both on their next tick, each judging its own decision by its own rules and saying so in its own log. The
  switch's line is said once, in main's log.
- **Guarded by:** `tests/test_condition_by_hand.py::test_one_switch_reaches_every_storyline_each_by_its_own_rules`,
  `::test_a_switch_through_another_storyline_is_the_site_s`.

### Old dates, bad dates, and a condition that was removed
- **Rule now:** a date more than seven days back is refused (400), as is one that is not a date; there is no limit ahead.
  Dates more than seven days back, and switches of conditions that no longer exist, are dropped when the document is next
  written. Until then a switch of a removed condition is left out of every answer, and the route and the command refuse
  it. Known: a condition removed and made again with the same id before the next write gets its old switches back.
- **Guarded by:** `tests/test_condition_by_hand.py::test_the_route_s_answers_errors_and_pruning`,
  `::test_a_switch_for_a_condition_that_was_removed_is_ignored_and_dropped`.

### The command from a Home Assistant script
- **Scenario:** a script sends `value: on` without quotes: YAML makes it `true`.
- **Rule now:** `true` and `false` are taken as on and off beside `on`, `off` and `auto`; a name is matched exactly, and a
  name two conditions share is refused, asking for the id; with no date while Home Assistant has not yet said where the
  building is, today cannot be told and the command is refused, asking for a date. A bad field is refused as other commands
  are (a warning line, and `last_command`). A blank `value` (the script sends `''` for a field left empty) is missing, as
  an absent one: `value is missing: send on, off or auto`. The route is strict: `value` is true, false or null; "true",
  "on" or 1 are refused (422), saying what was sent, and a missing value says it is missing.
- **Guarded by:** `tests/test_condition_by_hand.py::test_the_condition_command`,
  `::test_a_by_hand_only_condition_holds_only_when_switched_on`, `::test_the_command_refuses_a_name_two_conditions_share`,
  `::test_the_command_with_no_date_waits_for_the_building_s_place`, `::test_the_route_takes_true_false_or_null_only`,
  `tests/test_named_wave.py::test_a_blank_value_from_a_script_is_missing`.

### A restart
- **Scenario:** Cadence restarts while a switch for today waits (a rule above cannot tell, Home Assistant is not
  connected), or before the next tick has judged it (a settled decision, which the calendars never judge again).
- **Catch:** taken as judged at the first tick after the restart, the switch was lost.
- **Rule now:** the switches are stored; what each storyline has seen of today's switches is kept in its runtime record
  (`hand_seen`), written when it changes and only while it holds a switch. After a restart a switch already judged is not
  judged again, and one that was waiting, or not yet judged, is judged once it can be. With nothing kept, nothing was seen
  switched: whatever is switched for today is judged. Known: a storyline made today, after something was switched for
  today, judges that switch at its first tick.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_restart_keeps_the_switches_and_judges_nothing_twice`,
  `::test_a_switch_pending_while_a_rule_above_cannot_tell_survives_a_restart`,
  `::test_a_switch_pending_while_home_assistant_is_away_survives_a_restart`,
  `::test_a_switch_of_a_settled_day_before_decide_by_survives_a_restart_before_the_next_tick`,
  `::test_what_was_seen_of_the_switches_is_written_only_when_it_changes`,
  `tests/test_named_wave.py::test_a_switch_with_no_effect_then_a_restart_lets_no_booking_in` (a switch with no effect after "decide by", bookings
  read after it, then a restart: what was seen was saved, so the switch is not judged again from an old baseline and the
  bookings stay out).

### A site with no named condition
- **Rule now:** nothing can be switched, the switches are never read (`conditions.by_hand` answers nothing before reading,
  `rules_today.switch_step` returns first) and no document is written at start: the store reads over a hundred ticks are those of the
  commit before. The runtime record carries nothing of the switches until something is switched, on any site: the records
  written over a day, two restarts and the next midnight are the same with named conditions (in rules or not) as without.
- **Guarded by:** `tests/test_condition_by_hand.py::test_a_site_with_no_named_condition_reads_and_writes_nothing_more`,
  `::test_a_site_with_no_named_condition_starts_with_no_new_document`,
  `::test_a_site_that_switched_nothing_writes_no_more_runtime`.

## Calendar picks

An event titled `Cadence: <word>` switches a named condition for its dates (`on_words`, `off_words`, 0.29.0). It is part of
what the calendar says: read, kept and fixed with the day as any event, never a person's switch.

### The app's switch, a pick and the condition's own conditions
- **Scenario:** `Cadence: Vacant` is on the calendar for Friday; somebody switches "Group in" on in the Planner; a group is
  booked too. Or two calendars have `Cadence: Vacant` and `Cadence: Occupied` for the same day; or the same pick is there
  twice.
- **Rule now:** the app wins over a pick, a pick over the condition's own conditions, and of two picks "on" wins (an occupied
  building is not to go dark by a slip). All are shown: the day lists every pick for the condition with whether it is the one
  gone by (`DayCondition.picks`, `used`), the page says which wins where they disagree, and of two alike one is used. Above
  them stand a template chosen for the day and chapters of its own; the page then names the picks and says that what is chosen
  wins. Taken back, a switch leaves the pick. One pick reaches every storyline, each by its own rules.
- **Guarded by:** `tests/test_calendar_picks.py::test_the_app_s_switch_wins_and_both_are_shown`,
  `::test_two_picks_that_disagree_on_wins_and_both_are_shown`, `::test_of_the_same_pick_twice_one_is_used`,
  `::test_the_app_s_switch_taken_back_leaves_the_pick_last_read`, `::test_a_day_planned_by_hand_is_not_touched_by_a_pick`,
  `::test_one_pick_reaches_every_storyline_each_by_its_own_rules`;
  `tests/test_rules_named.py::test_picks_switch_on_and_off_and_on_wins`,
  `::test_which_pick_is_named_and_which_conditions_it_switches`; the pages were looked at in a browser.

### A pick read after "decide by"
- **Scenario:** `Cadence: Vacant` is put on the calendar at 13:00 for today, which is booked and fixed. Then somebody switches
  another condition in the app, or "Group in" itself off.
- **Catch:** taken for a switch, a pick would have changed a fixed day, or come in by the back door with the next switch.
- **Rule now:** a pick counts for today as an event does: until "decide by". After it the day stays, and says what the
  calendar would give. What a person switched is read apart from the picks (`conditions.by_hand`), and a switch is judged with
  the same picks before and after it. "Group in" switched off is then what the pick says already: no winner changes, so the
  day stays, as after a booking cancelled too late; choosing a template is what changes it. The record of the switches seen
  holds no pick, also over a restart.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_pick_read_after_decide_by_is_not_taken_for_a_switch`,
  `::test_an_app_switch_with_no_effect_lets_no_pick_in_after_decide_by`,
  `::test_an_app_switch_to_what_a_late_pick_already_says_changes_nothing`, `::test_a_pick_is_judged_once_over_a_restart`,
  `::test_a_pick_read_while_the_day_is_open_takes_it_as_an_event_does`,
  `::test_a_pick_read_while_the_day_is_open_puts_a_booked_day_on_vacant`,
  `tests/test_day_is_fixed.py::test_a_vacant_pick_at_13_00_changes_nothing_and_at_09_00_changes_the_day`.

### A pick whose calendar cannot be read
- **Scenario:** "School day" (Monday to Friday) is switched off for Wednesday by `Cadence: No school`; the calendar goes out
  on Wednesday at 09:00, or before midnight, or Home Assistant itself goes away. Or `Cadence: Occupied` is on the calendar
  that is out and `Cadence: Vacant` on the one that answers.
- **Catch:** nothing could be told of the pick, but the condition's own conditions could be: Wednesday is a weekday, so the school
  day came back at 09:00. The other way round, "off" was all that was left to read, and an occupied day turned vacant.
- **Rule now:** one rule for both directions (`rules.picked`): where what an unread calendar last said would switch the condition
  otherwise than what is read now does (on, off or not at all), the condition cannot be told on what is read now, whatever its own
  conditions say, and the judging goes on to what the calendars last said. So the pick stays, on or off, for the 48 hours, and a
  pick read now that says the same counts at once. A fixed day says nothing of a pick that cannot be read. While Home Assistant is
  away the new day waits, as it does for an event, and is judged on the first connected tick; the Planner's row for today then
  cannot tell either, and lists no pick.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_condition_switched_off_stays_off_while_its_calendar_cannot_be_read`,
  `::test_on_still_wins_while_its_calendar_cannot_be_read`,
  `::test_a_pick_is_untold_while_a_calendar_not_read_last_said_otherwise`,
  `::test_a_pick_stays_while_its_calendar_cannot_be_read`,
  `::test_a_pick_counts_for_48_hours_while_its_calendar_cannot_be_read`,
  `::test_a_fixed_day_says_nothing_of_a_pick_whose_calendar_cannot_be_read`,
  `::test_a_condition_switched_off_waits_for_home_assistant`, `::test_a_pick_waits_for_home_assistant_as_an_event_does`,
  `::test_while_home_assistant_is_away_a_pick_s_row_says_what_an_event_s_does`;
  `tests/test_calendar_last_known.py::test_a_calendar_pick_is_kept_as_an_event_is`.

### One calendar gone for good while another holds the bookings
- **Scenario:** "Group in" has words and looks for a booking on the north calendar. The south calendar was removed in Home
  Assistant and is still set up in Cadence, so it has never been read. A group is booked on the north one.
- **Catch:** a pick could be on any calendar set up, so taken strictly the condition could never be told again.
- **Rule now:** with no pick seen on what is read, and none known on what is not, the condition holds by its own conditions
  when they hold: the booking counts. Only "does not hold" becomes "cannot tell", naming the calendar, since a pick there
  could switch it on; then a rule on it holds the day back until the calendar answers or is taken out of Settings. The app's
  switch always answers.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_calendar_never_read_does_not_hide_a_booking_on_another`,
  `::test_a_calendar_never_read_leaves_the_condition_untold`, `::test_a_day_ahead_names_the_calendar_a_pick_could_be_on`,
  `tests/test_rules_named.py::test_a_pick_that_cannot_be_ruled_out`.

### A day decided on "no pick" while the calendar is out
- **Scenario:** the south calendar held no pick for tomorrow when it was last read, and is out at midnight. `Cadence:
  Occupied` is put on it meanwhile. "Group" reads the calendar through its picks alone; below it stands a weekday rule, or a
  sensor's.
- **Rule now:** "no pick" is what the calendar last said, so "Group" does not hold, and does not wait: the rule below takes
  the day at 00:00, as last known. The first good read while the day is open judges it again, also when the rule that has it
  reads a sensor, and "Group" takes it. Borne out, a decision by a sensor is then settled; one from dates goes on following
  the calendar.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_day_decided_on_no_pick_is_judged_again_when_the_calendar_answers`,
  `::test_a_rule_that_reads_the_calendar_only_through_picks_goes_by_the_last_read_and_does_not_wait`.

### A misspelt pick, and a title that only mentions one
- **Scenario:** `Cadence: Vacnt`; "Re: Cadence: Occupied"; "Occupied" alone; `Cadence: Occupied` in an event's description.
- **Rule now:** only the whole title counts (capitals and spaces aside), and a word no condition has switches nothing. It is
  found on the Templates page: **Try an event** says that no condition has the word, and the coming 28 days list the pick with
  "switches nothing". The day's conditions in the Planner do not mention it.
- **Guarded by:** `tests/test_rule_checks.py::test_a_pick_whose_word_no_condition_has_is_shown_as_switching_nothing`,
  `tests/test_calendar_picks.py::test_a_plain_event_is_no_pick`, `tests/test_rules_named.py::test_what_a_title_says_as_a_pick`,
  `::test_a_condition_s_words_are_tidied`.

### A pick is also an event
- **Scenario:** "Booked" takes any event on the north calendar, and `Cadence: Vacant` is put on that same calendar.
- **Rule now, as ruled:** the pick switches off the conditions that have the word, and is an event for every other rule and
  condition: "Booked" takes the day as a booking. A condition a pick switches is not told by its own conditions, so it is safe
  from its own pick. The manual advises a calendar no such rule reads, or words for the rule; **Try an event** says it when it
  is so. The coming list has such an event under the rule that takes it, and not under the rule whose condition it switches.
- **Guarded by:** `tests/test_rule_checks.py::test_a_pick_is_an_event_too_and_both_are_said`,
  `::test_a_pick_is_no_event_of_the_rule_whose_condition_it_switches`, `::test_a_rule_says_whether_the_event_counts_for_it`.

### A look, or music, by a pick, past midnight and through an outage
- **Scenario:** Late runs from 20:00 until past midnight with a look by "Group in", which a pick on its own day switched on.
  At 00:01 the calendars were last read for the new date.
- **Catch:** what was kept of yesterday was dropped at midnight, so the look went plain one tick after it.
- **Rule now:** what the calendars said of yesterday is kept as long as of any day: its last chapter may still run, or start
  after midnight, and is judged for its own day. A look and the music go by a pick, or an event, for the 48 hours of an
  outage, also on a day with a template chosen or after a Reset, and the calendar is asked for again meanwhile.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_look_by_a_pick_runs_on_past_midnight`,
  `::test_music_that_starts_after_midnight_follows_a_pick_on_its_own_day`, `::test_a_look_and_a_music_choice_follow_a_pick`,
  `::test_a_look_follows_the_calendar_for_48_hours_while_it_cannot_be_read`,
  `::test_music_follows_the_calendar_while_it_cannot_be_read`,
  `::test_a_day_a_person_has_in_hand_keeps_its_looks_during_an_outage`,
  `tests/test_calendar_last_known.py::test_what_is_kept_is_of_yesterday_and_the_days_after`.

### A pick taken off the calendar, and a condition with no words
- **Rule now:** a pick deleted a week ahead leaves nothing behind: it was never stored. A pick over several days counts on
  each. A site whose conditions have no words reads, asks, keeps and says what it did, `Cadence: …` on its calendar or not.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_pick_taken_off_the_calendar_a_week_ahead_leaves_nothing`,
  `::test_a_pick_counts_on_every_date_of_its_event`, `::test_with_no_words_nothing_new_is_read_kept_or_said`,
  `::test_a_condition_with_words_reads_every_calendar`.

## Checking the rules on the Templates page

### The two tools go by the rules, and leave nothing behind
- **Scenario:** a rule is tried on an event, or the coming days are listed, during an outage, with a paused rule, with a rule
  that reads a sensor, while a condition is switched in the app.
- **Catch:** a second way of judging would sooner or later say something else than the day does; and judging the rules sets
  the wish to ask a calendar again, which the tick would have acted on.
- **Rule now:** both judge with the engine's own judging and matcher (`decision.judge_rules`, `rules.rule_events`), read no sensor,
  ask the calendars nothing, and put the wish back as it was. A trial is a day with that event alone: no switch in the app,
  nothing that is really on the calendar. The list goes by what the calendars last said, marked "as last known", and names a
  calendar of which nothing counts. A paused rule is judged as if it were on, so that it can be checked first; it never wins,
  but one paused after it took today still has today. A rule that has a day through a pick alone says so (`by_pick`), but not
  a day the app's switch gave it, one a person planned, one a pick only left to it, or today when the pick was turned round
  after the day was fixed.
- **Known:** a rule a pick makes hold but that does not have the day (a higher rule has it, or it is paused) reads "No event
  matched." when no event of its own is there; the pick itself is under "Calendar picks". Today while Home Assistant is away
  is listed by what the calendars last said, where the Planner's row for today cannot tell.
- **Guarded by:** `tests/test_rule_checks.py::test_nothing_is_asked_written_or_left_to_ask`,
  `::test_the_app_s_switches_do_not_colour_a_trial`, `::test_a_paused_rule_is_shown_and_never_wins`,
  `::test_a_paused_rule_lists_what_it_would_match_and_takes_no_day`, `::test_a_rule_paused_after_it_took_today_still_has_it`,
  `::test_a_day_a_rule_has_through_a_pick_alone_is_said`,
  `::test_a_pick_turned_round_once_today_is_fixed_is_not_how_a_rule_has_it`,
  `::test_a_rule_that_reads_a_sensor_says_so_only_while_it_cannot_be_told`,
  `::test_while_a_calendar_cannot_be_read_what_it_last_said_is_listed_and_marked`,
  `::test_while_home_assistant_is_away_every_calendar_is_as_it_last_said`,
  `::test_before_anything_was_read_every_calendar_is_unread`,
  `::test_today_while_no_rule_has_it_yet_is_listed_with_no_sensor_read`,
  `::test_the_first_match_and_its_reason_are_as_before`, `::test_each_storyline_answers_with_its_own_rules`. The page itself
  was looked at in headless Chrome only: nobody has seen it on a real phone, in Safari or Firefox, through Home Assistant's
  ingress, or with a long calendar.

## Looks and music by a named condition

### A look whose named condition cannot be told
- **Scenario:** a look asks for "Group in" (an event on the north calendar), and that calendar is left out of Home
  Assistant's answer when the chapter comes on; or a sensor inside the named condition is unavailable.
- **Catch:** until 0.26.0 a look's `conditions` were stored and not judged: a look with only them always matched. Judged as
  "no event", the look would be decided on a guess.
- **Rule now:** a look's `conditions` must all hold, beside the rest of its `when` (`choices._holds`, called by
  `choices.look`). A calendar not read counts as it last said, for 48 hours (0.29.0); only where nothing it said counts can the
  condition not be told. "Cannot tell" does not hold: the look is passed over, the next is tried, the chapter's default is the
  fallback. Judged as a rule's calendars are, a look whose condition reads a calendar that was not read asks for the
  calendars again once a minute. A chapter that changes look while it runs takes the look on the tick the calendar answers,
  with the usual "Variant change" line and fade; nothing new is said about why.
- **Guarded by:** `tests/test_named_looks.py::test_a_look_that_cannot_be_told_is_passed_over_and_taken_on_a_later_tick`,
  `::test_a_sensor_inside_a_named_condition_is_read_as_it_is_now`.

### A chapter that picks its look once
- **Scenario:** the same, in a chapter whose looks do not change while it runs; or "Quiet week" switched on by hand at
  10:00, mid-chapter.
- **Rule now:** a look is judged again only where the chapter already changes look while it runs; no new re-evaluation is
  added. The chapter keeps the look it came on with until its next start, which takes the look. Known (as before for the
  sky): the status's `variant` names the look the chapter's conditions pick now, not the one on, while such a chapter runs.
- **Guarded by:** `tests/test_named_looks.py::test_a_chapter_that_picks_its_look_once_keeps_it_until_its_next_start`,
  `::test_a_switch_mid_chapter_in_a_chapter_that_picks_once`.

### A chapter carried past midnight, or marked after it
- **Scenario:** Night (22:00) runs on at 01:00 until Morning; Late is marked after midnight at 01:00. A booking is on the
  new date, or on the night's own day.
- **Catch:** judged by the wall clock's date, a booking for tomorrow would change last night's look at midnight, and one
  for tonight would be lost at midnight.
- **Rule now:** a look is judged for the chapter's own day: the tick passes `src_day` (yesterday for a carried row, the
  night's day for a row of last night, the default's own day for the default); `by_request.look` the same; the
  default laid beneath a chapter's lamps the chapter's `src_day`. A music choice is judged on the day the chapter's music
  is keyed by, as before.
- **Guarded by:** `tests/test_named_looks.py::test_a_chapter_carried_past_midnight_judges_its_own_day`,
  `::test_a_chapter_marked_after_midnight_judges_its_own_day`,
  `::test_the_default_beneath_a_chapter_judges_its_look_for_the_chapter_s_day`,
  `tests/test_chapter_music.py::test_a_chapter_marked_after_midnight_judges_its_music_for_its_own_day`,
  `tests/test_named_wave.py::test_starting_the_night_s_default_by_hand_after_midnight_judges_the_night_s_own_day` (the night's own default
  applied again by hand at 00:30 judges the night's day, not the new date).

### A calendar outage longer than the cache, mid-chapter
- **Scenario:** a chapter that changes look while it runs has "Group" on through a booking read at 09:00; at 10:00 the
  calendar call starts failing and keeps failing past 10:15. Or Home Assistant restarts with the calendar unavailable.
- **Catch:** in 0.28.0, once the day's read was 15 minutes old the condition could not be told, the look was passed over, and the
  chapter went to its default look and back again when the calendars were read.
- **Rule now:** the look goes by what the calendar last said, for 48 hours, and nothing is sent. After that, or after a restart of
  Cadence during the outage, the condition cannot be told: the look is passed over, the chapter goes to its default look ("Variant
  change"), and goes back when the calendars are read again. A chapter that picks its look once is not moved.
- **Guarded by:** `tests/test_calendar_picks.py::test_a_look_follows_the_calendar_for_48_hours_while_it_cannot_be_read` (by an
  event and by a pick); a restart during it is not tested for a look.

### A chapter with no default look
- **Scenario:** every look of a chapter has a condition, and the first is "Group"; "Group in" cannot be told, or does not
  hold, and no other look holds.
- **Rule now:** as before for any chapter with no default look: the first look is used, "Group" included, even though its
  own condition cannot tell or does not hold. Ruled to stay (it is the only behaviour such a chapter has, and the editor
  says "No default look: when no look matches, the first one is used."); the manual says so. Give the chapter a look with no
  condition to fall back to something else.
- **Guarded by:** no test of this case with a named condition; the fallback itself is the last line of `choices.look`.

### A condition removed while a look names it
- **Scenario:** an import, or a save past the guard, leaves a look naming a condition the site no longer has.
- **Rule now:** "cannot tell": the look is passed over, nothing is said, and the tick carries on. On the pages a look shows a
  warning chip "(missing condition)"; the rules table and a chapter's music row write "a condition that was removed" in the
  warning colour (`conditionsLine`), and a rule's or a choice's condition row says "This condition no longer exists".
- **Guarded by:** `tests/test_named_looks.py::test_a_look_naming_a_condition_that_does_not_exist_is_passed_over`,
  `::test_a_condition_removed_while_a_look_uses_it`; the pages were looked at in a browser (the front end has no tests).

### Switched by hand, for the day of the chapter
- **Rule now:** a look takes what is switched for its chapter's own day, which beats the calendar; a switch for another
  date does not reach it. The switch itself sends nothing: a chapter that changes look while it runs sees it on its next
  tick, one that picks once at its next start.
- **Guarded by:** `tests/test_named_looks.py::test_a_condition_by_hand_only_switched_on_for_the_day`,
  `::test_switched_off_by_hand_beats_the_calendar`.

### A failing calendar call, on a storyline whose only calendar condition is in a look
- **Rule now:** a look judged with a condition that reads a calendar counts, as a judged music choice does: the failing
  call is said once per outage (`The calendars could not be read`), and once back. Known, as for music: it counts from
  the first tick that judges such a look, in memory until the add-on restarts, so a failure on the very first tick after a
  start is said the old way once.
- **Guarded by:** `tests/test_named_looks.py::test_a_look_that_reads_a_calendar_says_a_failing_call_once`,
  `::test_a_look_that_reads_no_calendar_asks_for_none_again`.

### Before the building is placed
- **Rule now:** on a first start, before Home Assistant has said where the building is, a look's conditions are not judged
  (the clock is not the building's): the look is passed over, and nothing is sent anyway.
- **Guarded by:** `tests/test_named_looks.py::test_nothing_is_judged_before_the_building_is_placed`.

### A music choice by a named condition
- **Scenario:** "Group music" asks for "Group in"; the calendar is not answered when the chapter's music is due, then
  answers; or the condition is switched on by hand mid-chapter.
- **Rule now:** judged once, when the chapter's music is due, with the switches and the calendars for the chapter's day (one not
  read as it last said, for 48 hours: `tests/test_calendar_picks.py::test_music_follows_the_calendar_while_it_cannot_be_read`);
  "cannot tell" passes the choice over and the chapter's own music plays. Nothing judges it again while the chapter runs.
  The Planner's days ahead name the choice from the calendars read ahead and the switches for that day.
- **Guarded by:** `tests/test_chapter_music.py::test_a_music_choice_that_cannot_be_told_is_passed_over_and_not_judged_again`,
  `::test_a_switch_by_hand_mid_chapter_leaves_the_music_until_the_next_start`,
  `::test_the_planner_names_a_day_ahead_s_music_by_its_named_condition`.

### A site whose looks use no named condition
- **Rule now:** a look with no `conditions` is chosen exactly as before on every path: nothing more is read, judged or
  asked for. Over a simulated day with the sky, motion and the building asleep changing, what is chosen, sent and said,
  the calendar calls and the store's reads by kind are those of the commit before, with and without a named condition
  used by a rule. Two storylines share the site's named conditions and switches, each choosing among its own looks.
- **Guarded by:** `tests/test_named_looks.py::test_a_site_whose_looks_use_no_named_condition_chooses_as_before`,
  `::test_two_storylines_share_the_site_s_named_conditions`.

## What is reported of named conditions

### A condition with a sensor, on a day ahead
- **Scenario:** "Guests in" reads a sensor; the Planner shows tomorrow; or the condition also reads a calendar that could
  not be read.
- **Rule now:** sensors are read only for today. On any other day the condition cannot be told, and the day says why: `it
  reads a sensor, so it can only be told on the day` (`ON_THE_DAY`); when a calendar it reads could not be read either, that
  calendar's reason instead, since it can be put right. A calendar or date in it that does not hold still makes it "does not
  hold". Switched by hand for that date, it is what the switch says.
  Today the sensor is read: one that is unavailable says `<sensor> is not answering`, not that it is told on the day. The
  days entity, all days ahead, never reads a sensor: a sensor condition names itself there only on a day it is switched on
  for, and the entity is not posted again as the sensor changes.
- **Guarded by:** `tests/test_conditions_reported.py::test_each_day_says_which_conditions_hold_which_do_not_and_which_cannot_be_told`,
  `::test_a_condition_with_a_calendar_not_read_and_a_sensor_says_the_calendar_ahead`,
  `tests/test_named_wave.py::test_a_sensor_unavailable_today_says_it_is_not_answering`,
  `::test_the_days_entity_judges_a_sensor_condition_only_by_its_switch`.

### The Planner and the days entity ask for no calendar
- **Scenario:** the Planner is opened while a calendar that only a named condition reads (no rule, no look) is not
  answered.
- **Catch:** judging the conditions through the engine's calendar helper would have left the "ask again" wish set, and the
  tick would have called once a minute for a calendar nothing that runs the building reads.
- **Rule now:** a day's conditions are judged from the calendars as this storyline last read them (the Planner's own read made
  just before, or, when that call fails, the read cached before it; and the cache on the tick; today while Home Assistant is
  away, with none: see the next entry); the wish is left as it was. No call is added, for any site. Since 0.29.0 a calendar
  not read counts there as it last said, as it does for the rules: a day was taken "as last known" by a condition whose row
  said "cannot tell". **Known:** the row names the event it goes by and does not say "as last known"; the day's reason does.
  And while a calendar is out a day's reason can name an event that is not in the day's list of events, which is what was read
  now.
- **Guarded by:** `tests/test_conditions_reported.py::test_conditions_are_judged_from_the_calendars_as_read_with_no_call_added`,
  `tests/test_calendar_last_known.py::test_the_planner_s_word_on_a_condition_goes_by_what_was_kept_too`; no test of the last two.

### Today's conditions while Home Assistant is away
- **Scenario:** the calendars were read at 09:00 with a booking for "Group in"; Home Assistant goes away and the Planner is
  opened.
- **Catch:** today's chip said "holds" from the cached read while the tick's own judging (`rules_today.take`) said the day cannot be
  told: the page and the building disagreed.
- **Rule now:** today, while Home Assistant is not connected and calendars are set up, the conditions are judged with no
  calendar answer, as `rules_today.take` judges the rules: one that reads a calendar cannot tell (`calendar not loaded`, or `the calendar
  could not be read` where a calendar pick is what cannot be told); a switch, a
  date and a sensor still answer. Days ahead stay on the calendars as read, in step with the day predictions.
- **Guarded by:** `tests/test_named_wave.py::test_today_s_calendar_conditions_cannot_tell_while_home_assistant_is_away`,
  `tests/test_calendar_picks.py::test_while_home_assistant_is_away_a_pick_s_row_says_what_an_event_s_does`.

### Many conditions with long names on the days entity
- **Rule now:** `holds` is posted on a day only when a named condition holds there (switched on counts, "cannot tell" does
  not), and is the first thing trimmed: day by day from the far end, before any day is cut. A site with no named condition
  posts exactly what it posted before.
- **Guarded by:** `tests/test_publish.py::test_a_long_list_of_names_goes_before_any_day_and_keeps_the_days_entity_under_the_limit`,
  `::test_once_the_names_are_gone_the_days_are_cut_as_before`,
  `tests/test_conditions_reported_as_before.py::test_a_site_with_no_named_condition_posts_and_answers_as_before`.

### Until when a day's decision may change
- **Rule now:** a day says its storyline's "decide by" time (`open_until`) only while its decision, today's as stored or the
  one predicted for a day ahead, was made from calendars and dates alone, and "decide by" has not passed. A decision stored
  by 0.25.0 is settled (read from the decision, not worked out again from the rules); a day planned by hand, a decision that
  read a sensor, a day no rule takes, a past day and a site with no rule say nothing. Today's decision as last known says it too,
  one that read a sensor included, until a good read has settled it (0.29.0).
- **Guarded by:** `tests/test_conditions_reported.py::test_open_until_while_a_decision_on_calendars_and_dates_may_still_change`,
  `::test_no_open_until_for_a_decision_that_read_a_sensor`, `::test_no_open_until_for_a_decision_stored_before_this_release`,
  `::test_no_open_until_for_a_day_planned_by_hand`, `::test_no_open_until_and_no_conditions_on_a_site_with_no_rule`,
  `tests/test_calendar_last_known.py::test_a_sensor_rule_above_does_not_settle_a_last_known_day`.

### Where "as last known" is said
- **Scenario:** a day rests on what a calendar last said: a rule's day, a coming day, or a day on the default.
- **Rule now:** the reason ends with "as last known: the calendar could not be read" when what a calendar not read last said
  told the rule that has the day or one above it. A coming day is judged for it each time, and so is today on the default
  while it is open (it costs a storyline no extra judging unless a rule waits on a calendar). On a rule's day the words are
  put on when the decision is made or replaced, with the Activity line that says so. **Known:** a decision made on a good read
  whose calendar goes out afterwards stays without them, though it too is then judged again on what the calendar last said.
  And once today is fixed, a default that rested on it reads only "default": nothing judges the day any more, and nothing
  keeps it. The other way round, the words stay on a rule's day that is fixed, also after the calendar has answered and agreed
  (with an early "decide by", all day). When the default takes over because nothing is known, nothing is said at that moment:
  the line that the calendar could not be read came when the outage began.
- **Guarded by:** `tests/test_calendar_last_known.py::test_today_on_the_default_says_it_too`,
  `::test_today_on_the_default_with_nothing_kept_does_not_say_so`,
  `::test_today_is_judged_once_more_for_its_words_only_where_a_rule_waits_on_a_calendar`,
  `::test_a_coming_day_no_rule_takes_says_it_too`, `::test_a_coming_day_that_does_not_rest_on_what_was_kept_does_not_say_so`,
  `::test_a_day_that_is_certain_names_no_rule_by_what_was_kept`, `::test_a_last_known_day_that_is_fixed_stays_and_says_so`,
  `::test_the_mark_is_a_key_only_when_it_is_there`,
  `tests/test_calendar_picks.py::test_a_pick_stays_while_its_calendar_cannot_be_read` (decided on a good read: no words); no
  test of the default once it is fixed (tried by hand).

### A rule that cannot be told yet, in the Planner's day
- **Scenario:** a calendar rule above the default during a calendar outage (or Home Assistant away), or a rule using a
  named condition that cannot be told or was removed: the day's `pending_rules` lists it.
- **Catch:** the pane's line said "May still become: Camp days — sensor rules are checked on the day." for a rule that reads
  no sensor at all.
- **Rule now:** the line keeps those words when every pending rule waits on a sensor for the day, so a site with no rule, or
  whose pending rules all read sensors, sees the same page. Otherwise it says "— some rules cannot be told yet (calendar not
  loaded)", the server's own reasons each once, with "; sensor rules are checked on the day" when another pending rule waits
  on a sensor. The page tells them apart by the reason's words (`CANNOT_TELL` in `Planner.tsx`, the strings of
  `engine/day/rules.py`): a reason it does not know reads as a sensor's, with the sensor words. 0.25.0 already listed a calendar
  rule as pending with "calendar not loaded" when the day's events were not cached, and showed the sensor words for it; such
  a site now sees the new wording there.
- **Guarded by:** looked at in a browser (the front end has no tests); the page before and after compared element for
  element for a site with no rule and for one whose only pending rule reads a sensor.

## Storylines that come and go

### A storyline removed in the middle of something
- **Scenario:** a storyline is removed while one of its lamp fades is under way, a change by hand is being judged, a look
  just sent is being checked, a lamp scene is being written to Home Assistant or a post is on its way.
- **Catch:** a task that carried on would have sent to lights that are nobody's now, or written the storyline's runtime
  record back after its documents had gone, so that the storyline lived on in the store as an unnamed remnant.
- **Rule now:** everything the engine does ends at once (`Engine.leave`), with nothing sent: its own tasks are cancelled and
  no other storyline's, its listeners taken off, and its view of the store closed, so a write that comes later is passed
  over. Its lights stay as they are. Its entities are taken out of Home Assistant, and not posted again by a post that was
  under way.
- **Guarded by:** `tests/test_site_storylines.py::test_a_removal_stops_everything_under_way`,
  `::test_a_removal_takes_every_document_of_that_storyline_and_none_of_anothers`,
  `::test_a_state_change_during_the_removal_raises_nothing`, `::test_forgetting_a_storyline_is_all_or_nothing`;
  `tests/test_after_outage.py::test_a_removed_storyline_leaves_no_time_behind`;
  `tests/test_two_storylines_days.py::test_a_storyline_that_comes_and_goes_leaves_the_first_as_it_was`.

### What the others notice when one comes and goes
- **Scenario:** a second storyline is added on one day, goes live, lives through two nights, a restart of the add-on and an
  outage, and is removed on the third.
- **Catch:** none found. The storylines share a lock, a clock, one chain of scene writes, the calendars and the switches by
  hand, so this is where a leak would show.
- **Rule now:** the first storyline sends, posts, says and stores what it does alone, step by step.
- **Guarded by:** `tests/test_two_storylines_days.py::test_a_storyline_that_comes_and_goes_leaves_the_first_as_it_was`,
  `tests/test_site_storylines.py::test_a_new_storyline_changes_nothing_of_the_firsts`.

### A scene write cancelled in the middle of the chain
- **Scenario:** the first storyline is writing a lamp scene, a second storyline's write waits behind it, and a third job waits
  behind that; the second storyline is removed.
- **Catch:** each job waited only for the latest before it. With the middle one cancelled, the third would have started while
  the first was still writing: the fault of "Two storylines reconciling mirrored lamp scenes" again.
- **Rule now:** each job waits for every unfinished one before it. A removal cancels its own storyline's jobs only, and a
  reconcile then takes its scenes out of Home Assistant.
- **Guarded by:** `tests/test_site_storylines.py::test_a_removal_leaves_the_firsts_mirror_jobs_and_clears_its_own_scenes`.

### A press that was waiting when its storyline went
- **Scenario:** "Re-apply current chapter" or a Test is pressed on a page of a storyline in dry run; the request waits for the
  lock, and the storyline is removed first.
- **Catch:** the storyline's own dry run is in the document that has just been deleted, so the request, let go, would have
  read "not in dry run" and sent for real.
- **Rule now:** an engine that has left counts as in dry run, whatever its document says.
- **Guarded by:** `tests/test_site_storylines.py::test_a_press_on_a_page_waiting_when_its_storyline_goes_sends_nothing`.

### An away request that was waiting when its storyline went
- **Scenario:** "End away" is pressed on the page of a storyline while somebody removes it; the request waits for the lock.
- **Catch:** the periods, and the line that one ended, are the site's: the removed storyline deleted nothing (its store view is
  closed), yet the first storyline's Activity said "Away ended early".
- **Rule now:** once it has the lock, an away request of a storyline that has gone does nothing, says nothing in any Activity, and
  answers "This storyline was removed".
- **Guarded by:** `tests/test_site_storylines.py::test_an_away_request_waiting_when_its_storyline_goes_does_and_says_nothing`.

### A pass of the loop that had already begun
- **Scenario:** the site's pass has its list of engines and waits for the lock; the storyline later in the list is removed.
- **Rule now:** the pass looks again once it has the lock, and skips an engine that has gone.
- **Guarded by:** `tests/test_site_storylines.py::test_a_pass_that_had_begun_does_not_tick_a_storyline_that_went`.

### A removal that cannot be finished
- **Scenario:** the store refuses the delete (a full disk); or the line for Activity cannot be written; or the web request is
  cancelled half-way, as the server closes down; or Home Assistant refuses to give an entity up.
- **Catch:** an engine half in place: running with no documents, or gone while the pages still list it. A storyline added
  again at once could have had its new entities deleted by the first removal.
- **Rule now:** the documents go first, in one transaction; if that fails the storyline runs on as it was, and the error is
  shown. After that nothing stops the rest, and the lock is held until the entities are out, a cancelled request included.
  An entity that Home Assistant will not remove is passed over.
- **Guarded by:** `tests/test_site_storylines.py::test_a_removal_that_the_store_refuses_leaves_the_storyline_running`,
  `::test_an_activity_line_that_cannot_be_written_leaves_no_engine_behind`,
  `::test_a_removal_whose_request_is_cancelled_is_carried_through`,
  `::test_home_assistant_refusing_the_removal_of_an_entity_is_passed_over`.

### A storyline that cannot be started
- **Scenario:** a stored storyline's settings do not read, so at the start it gets no engine; or a new one's engine cannot be
  built, and then its documents will not go either.
- **Catch:** its name and its id stayed taken, and nothing in the app could remove it.
- **Rule now:** an addition that fails is undone and says why. A storyline with a document and no engine is listed as "Not
  running", with the reason, and can be removed; nothing else can be asked of it.
- **Guarded by:** `tests/test_site_storylines.py::test_a_storyline_left_out_at_the_start_can_be_removed`,
  `::test_a_storyline_that_cannot_be_built_is_taken_out_again`,
  `::test_a_storyline_that_can_neither_be_built_nor_taken_out_again_says_why_and_can_be_removed`,
  `::test_an_engine_that_cannot_be_stopped_is_taken_out_of_the_store_all_the_same`;
  `tests/test_storylines_api.py::test_a_storyline_that_could_not_be_started_is_listed_with_why_and_can_be_removed`.

### A storyline that was added, and an error all the same
- **Scenario:** the storyline runs, but the line for Activity or the word to the pages fails.
- **Catch:** the page would have said that nothing was added; pressed again, the name is taken.
- **Rule now:** once it runs it is added. That it could not be said is only logged.
- **Guarded by:** `tests/test_site_storylines.py::test_a_storyline_that_was_added_is_not_reported_as_failed`.

### A storyline added while Home Assistant is away
- **Scenario:** a storyline is added while the connection is down, or in the first seconds after a restart.
- **Catch:** its clock would have been UTC, and its first tick would have judged another chapter, or another day.
- **Rule now:** it takes the clock and the sun from the first storyline, keeps them for its own next start, and comes alive at
  the next connection. On a first start, when no storyline knows where the building is, it waits for that as the first does.
- **Guarded by:** `tests/test_site_storylines.py::test_a_storyline_added_while_home_assistant_is_away`,
  `::test_a_storyline_added_on_a_first_start_waits_for_the_place`.

### A name that is used again
- **Scenario:** a storyline is removed and one of the same name added; or a document of an old storyline was left behind by
  hand.
- **Catch:** the new one gets the old id, so anything still stored under it would be the new storyline's: a plan, a manual
  hold, a template.
- **Rule now:** a removal deletes every kind of document of its own, and an id that any document still speaks for is not used
  again (`exterior_2`). The activity log keeps the old lines: they show again among those of the new storyline, which has the
  same id. Accepted, as history.
- **Guarded by:** `tests/test_site_storylines.py::test_a_removed_name_can_be_added_again_and_starts_empty`,
  `::test_an_id_that_still_has_a_document_is_not_used_again`,
  `::test_an_id_of_a_storyline_that_is_not_run_is_not_used_again`.

### Two storylines that make one id
- **Scenario:** a scene "Exterior dusk" in the first storyline and a scene "Dusk" in Exterior both make the id
  `exterior_dusk`.
- **Rule now:** ids are the whole site's. The second save is refused (409) and nothing is overwritten; the message names the
  storyline that has the id as people know it, never `main`.
- **Guarded by:** `tests/test_storylines_api.py::test_an_id_from_another_storyline_is_409`,
  `::test_an_id_that_is_taken_names_its_storyline_as_people_do`,
  `::test_every_tagged_kind_answers_409_for_an_id_main_holds`.

### Whose dry run it is
- **Rule now:** a storyline sends only when neither the add-on's switch, the site's nor its own is on. Its own stops it alone. A
  new storyline starts in it; one stored before 0.27.0 has no such key and runs as it did. The first has none of its own, and
  its document is never asked for one. Switching it off sends nothing at that moment.
- **Guarded by:** `tests/test_site_storylines.py::test_a_storylines_own_dry_run_stops_it_alone`,
  `::test_the_first_storylines_document_is_never_asked_for_a_dry_run`,
  `::test_a_storyline_is_renamed_coloured_and_goes_live`.

### A hold begun in a storyline's dry run
- **Scenario:** a storyline is watched in its dry run while another automation still runs its lights. That automation switches a
  keypad light, which reads as a change by hand, and a manual hold begins. Then the storyline goes live.
- **Catch:** the hold went live with it. After a power cut the look was not sent again, as nothing is under a manual hold, and
  every light stayed as its hardware had it until the next chapter. Ending the hold alone would have sent something at the
  moment of going live: a look that had changed under it came out with the next tick.
- **Rule now:** a hold begun in a storyline's own dry run ends when that dry run goes off, and Activity says so once, in that
  storyline's log. It ends while nothing can be sent yet, and one more tick takes the look wanted by then as on, as a dry run
  does with every look. A hold begun before the dry run stays. The site's own dry run switch ends no hold, as before.
- **Guarded by:** `tests/test_site_storylines.py::test_a_hold_begun_in_a_storylines_dry_run_ends_with_it`,
  `::test_a_look_that_changed_under_that_hold_is_not_sent_as_it_ends`,
  `::test_every_other_hold_stays_when_a_dry_run_goes_off`, `::test_a_dry_run_ends_even_when_its_last_tick_fails`,
  `::test_settings_saved_while_a_dry_run_ends_are_kept`.

### A line that says something was sent, in a dry run
- **Scenario:** in a dry run somebody changes a lamp of the look at its own switch.
- **Catch:** Activity said "Cadence sent off, it reports on". Nothing had been sent, and whoever was checking what the dry run
  would do read that it had.
- **Rule now:** in any dry run the line says "Cadence would have it off, it reports on".
- **Guarded by:** `tests/test_lamps_left.py::test_in_a_dry_run_nothing_is_said_to_have_been_sent`.

### The coming days after a change made from another storyline's page
- **Scenario:** a setting of the whole site (a named condition, say) is saved from another storyline's Settings, or an away
  period is added, removed or ended there.
- **Catch:** only the storyline whose page it was worked its coming days out again at once. The others' entities were up to a
  minute behind.
- **Rule now:** every storyline's coming days are worked out again on the next pass, after any save of the settings and any
  change to an away period.
- **Guarded by:**
  `tests/test_site_storylines.py::test_a_setting_of_the_whole_site_counts_in_every_storylines_coming_days_at_once`,
  `tests/test_away_storylines.py::test_a_period_is_in_every_storylines_coming_days_at_once`.

### Whose a setting is, written in two places
- **Scenario:** a setting becomes each storyline's own on the server, or stops being so.
- **Catch:** the Settings page has a list of its own for saying "Whole site" or the storyline's name, and would have gone on
  saying the other.
- **Rule now:** a test reads the page's source and compares its list with the server's.
- **Guarded by:** `tests/test_storyline_store.py::test_the_app_and_the_server_agree_on_what_is_a_storylines_own`.

### A starter set-up imported over a site with a name
- **Catch:** **Replace** took every setting the set-up has, a name among them: "Example Hall" was "Cadence" again, in the
  picker and beside its lines in Activity.
- **Rule now:** a name is the building's. Neither **Add missing** nor **Replace** changes it.
- **Guarded by:** `tests/test_sky_settings.py::test_a_starter_set_up_keeps_the_sites_name`.

### A page opened on a storyline just added, during a pass
- **Scenario:** a page asks for the status of a storyline that no tick has looked at yet, while the site's pass runs.
- **Catch:** the route ticked the engine itself, outside the lock: two ticks at once. Older than storylines in the app, but it
  could only happen in the first moment after a start.
- **Rule now:** the first status is worked out under the lock, after looking again whether the pass has made one meanwhile.
- **Guarded by:** `tests/test_storylines_api.py::test_the_first_status_waits_for_the_pass_under_way`.

### The list changes while a page connects
- **Catch:** the first messages were read before the page was listening, so a storyline added or removed just then was never
  told to it.
- **Rule now:** the page listens first, and then the first messages are read.
- **Guarded by:** `tests/test_storylines_live.py::test_nothing_told_while_a_page_connects_is_missed`,
  `::test_open_pages_hear_a_storyline_come_and_go`.

## The look sent again after an outage

### An update in the evening, and a night without power
- **Scenario:** the add-on is restarted for an update and is back within a minute; or it was down for an hour.
- **Rule now:** under the storyline's minutes nothing is sent, as always. Over them the running chapter's look goes out once
  more, by the path a timed hold's end takes, with that path's limits: not under a manual hold, not while Cadence is off, not
  into an empty building, not for a look that was only noted. It is asked once: a limit that goes later brings nothing up.
  With the setting off nothing is kept and nothing sent.
- **Guarded by:** `tests/test_after_outage.py::test_a_short_stop_sends_nothing`,
  `::test_an_hours_stop_sends_the_look_again_once`, `::test_a_connection_lost_for_an_hour_does_the_same`,
  `::test_nothing_is_sent_under_a_manual_hold`, `::test_nothing_is_sent_while_cadence_is_off`,
  `::test_nothing_is_sent_to_an_empty_building`, `::test_nothing_is_sent_for_a_look_only_noted`,
  `::test_with_the_setting_off_nothing_is_kept_and_nothing_sent`, `::test_each_storyline_goes_by_its_own_setting`.

### Back before Home Assistant has loaded the keypads
- **Scenario:** after a power cut Cadence connects as soon as Home Assistant answers, which is before the keypads are there.
- **Catch:** a keypad scene that Home Assistant does not have yet does nothing, and the look is asked for once: the feature
  would have failed in the case it is for.
- **Rule now:** while the state of a keypad light of the look is not known the look waits, five minutes from the connection at
  most, and then goes out all the same. A chapter change, a hold, a Resume, a template change or any look sent meanwhile ends
  the wait. If the look wanted changes while it waits, the one wanted at the end goes out, once.
- **Guarded by:** `tests/test_after_outage.py::test_the_look_waits_until_the_keypads_are_known`,
  `::test_after_five_minutes_the_look_goes_out_all_the_same`, `::test_what_ends_the_wait`,
  `::test_a_look_that_changes_while_it_waits_is_sent_once_as_wanted_then`,
  `::test_every_keypad_scene_of_the_look_is_waited_for_and_no_other`.

### A host whose clock is behind after a power cut
- **Scenario:** a host with no clock battery starts with the time it was switched off at, and has the right time some minutes
  later, when it has reached the network. Cadence has judged by then.
- **Catch:** by that clock no time had passed, so there was no outage and nothing was sent: again the case the feature is for.
  The ticks before the correction also wrote times of their own over the one from before the power cut.
- **Rule now:** when, within ten minutes of the start, the clock has gone more than a minute further than the monotonic clock,
  the outage is judged once more: from the time the start found to its first connected tick, by the clock as it now is. The rest
  is as at the first judging: the same limits, the same five minutes for the keypads (counted from the connection, whatever the
  clock did), and what ends the wait ends this. A chapter that has changed by the right clock comes up by its own path, and
  nothing more is sent. The clocks going forward, a clock put back and a lost connection with no restart are none of this.
- **Guarded by:** `tests/test_after_outage.py::test_the_outage_is_judged_again_when_the_clock_is_put_right`,
  `::test_a_minute_is_what_a_clock_may_drift`, `::test_ten_minutes_after_the_start_the_clock_is_taken_as_it_is`,
  `::test_a_clock_put_right_is_judged_once`, `::test_a_clock_put_back_after_a_start_is_no_outage`,
  `::test_the_clocks_going_forward_after_a_start_are_no_jump`,
  `::test_a_clock_put_forward_with_no_start_before_it_is_no_outage`,
  `::test_a_chapter_that_changed_by_the_right_clock_comes_up_by_its_own_path`,
  `::test_the_wait_for_the_keypads_counts_from_the_connection_whatever_the_clock`,
  `::test_the_connection_lost_again_before_the_clock_is_right`,
  `::test_an_outage_seen_too_short_at_first_is_named_right_and_sent_once`, `::test_what_ends_the_judging_again`,
  `::test_a_limit_that_stopped_the_look_at_first_stops_it_for_good`, `::test_a_look_only_noted_is_not_judged_again`,
  `::test_a_look_that_went_out_before_the_first_judging_is_not_judged_again`,
  `::test_a_second_start_before_the_clock_is_right_still_finds_the_outage`,
  `::test_the_fade_left_is_told_by_the_clock_put_right`.

### Cut off again, or restarted, while the look waits
- **Rule now:** the time Cadence was last there is not moved while a look waits, so a restart finds the same outage again. Cut
  off again, the five minutes start again and the longer time away is the one Activity names. A look picked in the app with
  no connection reached no light, so it does not end the wait.
- **Guarded by:** `tests/test_after_outage.py::test_cut_off_again_while_it_waits`,
  `::test_a_restart_while_it_waits_finds_the_outage_again`,
  `::test_a_look_picked_while_cut_off_again_does_not_end_the_wait`.

### An outage in the middle of the look's fade
- **Scenario:** a forty-minute fade has run for ten minutes when the power goes for fifteen.
- **Catch:** the look was sent again over all forty minutes, from wherever the lights were, and arrived 25 minutes late.
- **Rule now:** it is sent over what is left of its own fade, and each lamp goes on from its place on its line. A fade that
  would be over by now is over: the look then comes up over the chapter's own fade, as any look sent again. A chapter with no
  look of its own, whose lamps come from the default beneath, is no different (it was: it began its whole fade again).
- **Guarded by:** `tests/test_after_outage.py::test_a_fade_still_under_way_ends_when_it_would_have`,
  `::test_a_fade_that_ended_meanwhile_is_a_look_like_any_other`,
  `::test_a_second_outage_in_the_same_fade_still_ends_it_when_it_would_have`,
  `::test_a_fade_from_before_the_setting_was_on_is_known_by_its_lamps`,
  `::test_the_fade_of_a_chapter_with_no_look_of_its_own_ends_when_it_would_have`;
  `tests/test_lamps_fade.py::test_a_look_sent_again_leaves_each_lamp_on_its_line`,
  `::test_a_look_sent_again_when_none_of_its_lamps_can_be_reached_still_fades`.

### A change by hand being judged as Cadence is back
- **Scenario:** on a chapter that puts its lights back, someone at a wall control changes a light in the seconds after the
  connection.
- **Rule now:** the look waits, inside the same five minutes, until the change has been judged: it does not undo what is still
  being looked at.
- **Guarded by:** `tests/test_after_outage.py::test_the_look_waits_while_a_change_by_hand_is_judged`.

### Something else on the first tick back
- **Scenario:** the first tick after an outage also has a template change to carry out, somebody walking in, an away period
  beginning or ending, a hold whose minutes ran out, or a Resume.
- **Rule now:** that goes by its own path, and there is one look, not two. A chapter that changed meanwhile comes up by its own
  path too.
- **Guarded by:** `tests/test_after_outage.py::test_what_else_the_first_tick_back_brings_goes_by_its_own_path`,
  `::test_a_resume_on_the_same_tick_wins`, `::test_a_timed_hold_that_ended_meanwhile_wins`,
  `::test_a_chapter_that_changed_meanwhile_comes_up_once_by_its_own_path`.

### A tick that connects half-way
- **Scenario:** a tick begins while Home Assistant is away, the connection comes during it, and it brings up the chapter that
  changed meanwhile.
- **Catch:** the next tick, the first whole one, would have found an hour gone and an unchanged chapter, and sent the look a
  second time.
- **Rule now:** any look that goes out while connected ends the judging of the outage before it.
- **Guarded by:** `tests/test_after_outage.py::test_a_look_sent_by_the_tick_that_connected_part_way_is_not_sent_twice`,
  `::test_a_tick_that_connects_part_way_does_not_judge_the_next_one_does`,
  `::test_a_look_picked_by_hand_just_before_that_tick_stands`.

### A stop that would have hidden the outage
- **Scenario:** Cadence is stopped while Home Assistant is away, or in the moment after it is back.
- **Catch:** writing the time of the stop would have said that Cadence was there until then, and the hour before would have
  been forgotten.
- **Rule now:** what is written is the time of the last tick that was connected, never the time of the stop.
- **Guarded by:** `tests/test_after_outage.py::test_a_stop_during_a_lost_connection_hides_nothing`,
  `::test_a_stop_just_after_the_connection_is_back_hides_nothing`,
  `::test_a_time_that_cannot_be_written_at_the_stop_does_not_stop_the_rest`.

### What only looks like an outage
- **Scenario:** the clocks go forward; the host's clock is set back; the ticks are further apart than the minutes given; the
  setting is switched off, and on again days later.
- **Catch:** two times of one zone are subtracted by their clock readings, so an hour's change of clocks read as an hour away.
- **Rule now:** the times are kept and compared in UTC, a clock that went backwards is no outage, only a start or a lost
  connection is judged, and switching the setting off forgets the time.
- **Guarded by:** `tests/test_after_outage.py::test_the_clocks_going_forward_is_no_outage`,
  `::test_a_clock_that_went_backwards_is_no_outage`, `::test_ticks_further_apart_than_the_limit_are_no_outage`,
  `::test_switched_off_and_on_again_later_is_no_outage`, `::test_switched_off_and_stopped_before_a_tick`,
  `::test_a_clock_set_back_does_not_lengthen_the_wait`.

### A lamp left alone, changed during the outage
- **Rule now:** it is not sent; its neighbours are. Other lamps changed by hand are taken back, as by any look. With
  `resend_left_alone` (0.28.0) a stop of Cadence is another matter: see the next entries.
- **Guarded by:** `tests/test_after_outage.py::test_a_lamp_left_alone_is_not_sent_while_its_neighbours_are`,
  `::test_without_the_switch_they_are_as_before`, `::test_a_lost_connection_is_no_power_cut`,
  `::test_a_stop_shorter_than_the_minutes_is_as_before`.

### Door lights after a power cut
- **Scenario:** the power goes at 23:50 for twenty minutes. The door lights, left alone once changed by hand, come back full on,
  or off, or as they were; with Cadence, or minutes after it.
- **Catch:** nothing is known of a lamp after a start, so each one away from its level was taken for a guest's doing and left
  until the night ended: on all night, or dark on a night with guests.
- **Rule now:** a setting (`resend_left_alone`, off by default). After a stop of Cadence longer than the outage minutes every mark
  that tells of nobody since the cut is forgotten just before the look goes out, whichever way it comes up, and for the rest
  of the night a left-alone lamp first seen since the start is sent its level however it comes back. A limit that stops the
  look leaves every mark. It is said once.
- **Guarded by:** `tests/test_after_outage.py::test_the_door_lights_are_right_after_a_power_cut`,
  `::test_what_is_said_of_a_power_cut`, `::test_what_stops_the_look_leaves_the_marks`,
  `::test_a_hold_begun_while_the_look_waits_leaves_the_marks`,
  `::test_a_chapter_that_changed_meanwhile_sets_them_right`,
  `::test_whatever_else_brings_the_look_up_sets_them_right`, `::test_door_lights_in_a_slow_fade`,
  `::test_a_door_light_the_look_does_not_name`, `::test_each_storyline_sets_its_own_lights_right`,
  `::test_the_clock_put_right_sets_them_right_too`, `::test_a_dry_run_says_what_would_be_set_right`,
  `::test_a_storyline_that_leaves_nothing_alone_says_nothing_of_it`.

### A guest at the door just after a power cut
- **Scenario:** Cadence is back and has seen the door light on; before the look goes out (the first tick, or up to five minutes
  while the keypads load, or until the clock is right) the guest switches it off.
- **Catch:** forgetting every mark as the look goes out would have undone that. Two ways to it stayed open at first: the guest
  switched it while Home Assistant was away a second time, which no report tells, and a lamp already marked was not compared at
  the reconnect; and Cadence was restarted before the look went out, which made every mark one from before the start.
- **Rule now:** a change of level of a lamp that has been seen since the start makes its mark somebody's, also when it was marked
  before the cut or found changed at the start, and also when it is only found so at a reconnect. Only the other marks are
  forgotten. Which marks are somebody's is saved, and that a power cut is still to be dealt with: a restart in the middle goes on
  where it was, and a later power cut forgets those marks with the rest.
- **Guarded by:** `tests/test_after_outage.py::test_a_change_before_the_first_tick_is_a_guests`,
  `::test_a_change_while_the_look_waits_is_a_guests`, `::test_a_guests_change_before_the_clock_is_right_stays`,
  `::test_a_change_nobody_heard_while_the_look_waits_is_a_guests`,
  `::test_a_guests_change_before_a_restart_while_the_look_waits`,
  `::test_a_change_from_before_the_cut_is_forgotten_whatever_follows`,
  `::test_whose_a_mark_is_is_stored_with_the_switch_on_only`.

### Said to be left alone, and then set right
- **Scenario:** eleven door lights are away from their level when Cadence is back after a power cut.
- **Catch:** Activity said of each that it was found changed and is left alone until the night ends, and within a tick that the
  lights left alone are set right: one of the two reads as untrue.
- **Rule now:** a lamp marked at its first sight after a power cut is not said to be left alone while it may still be set right; the
  one line for all of them says it. When it is clear that they are not (a limit, the switch off, a hold), the lines come then, and
  after a short stop at once, as ever. A guest's change in between says that lamp's line there and then. On a machine that has
  just booted, whose clock may be behind, the lines wait until the clock has been put right, or for ten minutes.
- **Guarded by:** `tests/test_after_outage.py::test_what_is_said_of_a_power_cut`, `::test_nor_is_one_seen_while_the_look_waits`,
  `::test_where_they_are_not_set_right_the_lines_come`, `::test_a_guests_change_before_the_look_goes_out_is_said`,
  `::test_a_machine_that_has_just_booted_may_have_the_wrong_time`.

### A dry run after a power cut
- **Catch:** the marks were forgotten though nothing was sent, so that a guest's light was taken by the first look after going
  live.
- **Rule now:** in a dry run Activity says what would be set right, and no mark changes.
- **Guarded by:** `tests/test_after_outage.py::test_a_dry_run_says_what_would_be_set_right`, `::test_a_dry_run_forgets_no_mark`.

### A power cut that no tick judges
- **Scenario:** the connection comes during the first tick, which brings up the chapter that changed; or somebody presses
  "Re-apply current chapter" before the first tick, or while the look waits for its keypads.
- **Catch:** any look that goes out while connected ends the judging of the outage, so the door lights would have been left as
  the power cut had them.
- **Rule now:** a look that goes out before the start has been judged judges it itself, for these lamps.
- **Guarded by:** `tests/test_after_outage.py::test_a_look_sent_by_the_tick_that_connected_part_way_sets_them_right`,
  `::test_a_look_applied_by_hand_as_cadence_is_back_sets_them_right`,
  `::test_a_chapter_that_changes_while_the_look_waits_and_the_connection_is_lost`.

### An update while Home Assistant is away
- **Scenario:** Home Assistant is away for an hour, the lights keep their power, and Cadence is restarted in that hour; or Cadence
  is restarted for a minute, and Home Assistant answers only a quarter of an hour later.
- **Catch:** the time Cadence was last connected is long ago when it is connected again, which reads as a long stop: a guest's
  change from before would have been forgotten. (The first rule took off only the time before the stop, not the time after the
  start.)
- **Rule now:** what counts is how long Cadence itself was stopped: from when it last ran to its start. With the setting on it
  writes when it last ran (`up`) while the time it was last connected stands still, and the time this process has run is taken off
  at every judging. Two short stops are two short stops; two starts in one power cut are one power cut, since the first says that
  it found one (`cut`). The look itself is still sent by the whole outage.
- **Guarded by:** `tests/test_after_outage.py::test_a_restart_during_a_lost_connection_counts_from_the_stop`,
  `::test_a_short_restart_is_no_power_cut_however_long_home_assistant_takes`, `::test_a_short_cut_counts_by_the_stop_alone`,
  `::test_a_short_stop_after_a_long_loss_while_the_look_waits`,
  `::test_a_clock_put_right_makes_no_power_cut_of_a_slow_start`,
  `::test_nor_does_a_look_applied_by_hand_before_the_first_tick`,
  `::test_two_starts_before_home_assistant_answers_are_one_power_cut`,
  `::test_a_restart_while_the_look_waits_sets_them_right_then`,
  `::test_a_restart_after_the_connection_was_lost_while_the_look_waits`,
  `::test_with_the_switch_off_no_time_is_kept_while_home_assistant_is_away`.

### A door light that comes back long after Cadence
- **Scenario:** its circuit, or its hub, is back hours later the same night; or Home Assistant restarts once more and it is there
  when that is over; or Cadence is switched off at that moment; or it is first seen the next day.
- **Rule now:** the same night, its first sight since the start is taken as a lamp that comes back as it went: sent its level, or,
  while Cadence does not run the look, once it does. A change after that is somebody's. From the next night on it is as before: a
  lamp found changed.
- **Guarded by:** `tests/test_after_outage.py::test_a_door_light_that_comes_back_hours_later_the_same_night`,
  `::test_a_door_light_first_found_at_a_later_connection`,
  `::test_a_door_light_back_while_cadence_does_not_run_the_look`,
  `::test_a_door_light_back_and_changed_while_cadence_does_not_run_the_look`, `::test_the_recovery_ends_with_the_night`,
  `::test_the_recovery_ends_when_the_default_takes_over`.

### A look picked in the app while Home Assistant was away
- **Rule now:** it never reached the lights, so it is sent when the connection is back, as the look that is on.
- **Guarded by:** `tests/test_after_outage.py::test_a_look_picked_while_home_assistant_was_away_is_sent_when_it_is_back`.

## Away over several storylines

### A period over a storyline with no Away template
- **Catch:** the periods are the site's, so every storyline saw one, and one with no set-up of its own warned "Away is
  scheduled but …" for it.
- **Rule now:** a storyline is covered by a period when its own set-up can run. Another storyline than the first with no Away
  template runs its day and says nothing; one with the template and not the rest warns, as the first always does.
- **Guarded by:** `tests/test_away_storylines.py::test_a_period_leaves_a_storyline_with_no_away_template_as_it_was`,
  `::test_a_period_can_cover_only_the_second`, `::test_a_storyline_with_a_template_and_no_more_warns`,
  `::test_a_lone_storyline_says_and_does_what_it_did`.

### A period added, ended or sent to from another storyline
- **Rule now:** one can be added from any storyline once one that runs is set up (one that cannot be read, or that was removed,
  does not count). Its end is every storyline's. "Away lights now" reaches every visit. What is said of the period itself is
  the site's, so it is in the first storyline's log, whichever page asked: it was in the log of the one that asked, where nobody
  who looks at the first storyline's Activity would have found why its lights changed.
- **Guarded by:** `tests/test_away_storylines.py::test_a_period_is_added_from_a_storyline_that_is_not_set_up`,
  `::test_a_storyline_whose_set_up_cannot_be_read_does_not_count`, `::test_a_storyline_that_was_removed_no_longer_counts`,
  `::test_the_end_from_either_ends_both`, `::test_now_from_either_reaches_both_visits`,
  `::test_what_is_said_of_a_period_is_the_sites_whichever_page_asked`.

## One page, several storylines

The front end has no tests: everything under this heading was checked by hand, with scripts that drive a browser and are not
in this repository. That is a debt. Go through these again when the router, the guard or the list of storylines changes.

### Another storyline chosen between a page's read and its write
- **Scenario:** Save is pressed, or a Duplicate is under way, and the picker is used before it has finished. Several pages read
  the settings and then write them.
- **Catch:** a page changed in place would have written one storyline's rules into the other.
- **Rule now:** a page shows one storyline for as long as it lives. Another storyline is another load of the page.
- **Guarded by:** by hand.

### The page being left still acts
- **Scenario:** the old page lives until the new one has loaded: the second press of a double-click on "Discard" or on the
  picker, a Duplicate that finishes just then, a browser that drops the load.
- **Catch:** the second press landed on whatever was under it; the Duplicate wrote its own address and undid the choice without
  a word; a dropped load left one storyline's page under the other's address.
- **Rule now:** a page on its way out takes no press and writes no address, the page that loads ignores a press for its first
  half second, and a load that was dropped is asked for again.
- **Guarded by:** by hand.

### A storyline removed while a page shows it
- **Scenario:** somebody removes it from another page, perhaps while this one has an edit not saved; or while this one was cut
  off (a phone asleep, an update).
- **Rule now:** the page goes to the first storyline without asking, as there is nowhere left to save, and says once "That
  storyline was removed". The address is replaced, so Back does not lead there again, and the first never goes anywhere, so
  there is no loop. Only a 404 that names the page's own storyline counts. The list is asked for again at every reconnect,
  since what was told meanwhile was missed.
- **Guarded by:** by hand; the server's side by `tests/test_storylines_api.py::test_a_removed_storyline_is_unknown_to_every_route`.

### The list never answers a page whose storyline is gone
- **Scenario:** the storyline shown is removed, and the request for the list, which tells why, hangs (a tunnel that holds a
  connection open, a server that is closing).
- **Catch:** the page had stopped answering for the storyline and waited for the list for ever: nothing in it worked, and
  nothing said why.
- **Rule now:** after ten seconds it goes to the first storyline as for one that was removed.
- **Guarded by:** by hand.

### A page open on a storyline that could not be started
- **Catch:** after a restart it answers the same 404 as one that was removed, and the page said "was removed", which was not true.
- **Rule now:** the list, asked for without naming a storyline, tells the two apart: "That storyline could not be started: see
  Activity".
- **Guarded by:** by hand.

### The list of storylines cannot be had
- **Scenario:** the server is starting, or busy, as the page loads.
- **Catch:** the picker stayed away until the next load, as on a site with one storyline.
- **Rule now:** it is asked for again until it is answered. Activity, which asks for other lines when there is more than one
  storyline, waits for the first answer, or for the first failure, and not for the tries after it.
- **Guarded by:** by hand.

### The last other storyline is removed
- **Catch:** its lines are still in the log, and with one storyline there is no switch that would show them.
- **Rule now:** with one storyline Activity shows every line, and asks for them as 0.26.0 did.
- **Guarded by:** by hand.

### A link under Home Assistant's own address
- **Catch:** a bare `#…` handed to `location.replace` or `replaceState` is read against the page's `<base href>`, which under
  ingress is another address: the page would have been loaded again somewhere else.
- **Rule now:** those two always get the whole address.
- **Guarded by:** by hand.

### A long name in a storyline with a long id
- **Catch:** the storyline's id, the name and a duplicate's time together passed the server's 64 characters, and the save was
  refused.
- **Rule now:** the name's part is cut, with room left for the time.
- **Guarded by:** by hand.

### Two questions for one press
- **Catch:** "Discard" on a change of storyline leads to a load of the page, at which the browser asks about unsaved edits again.
- **Rule now:** the browser's question stays silent once the page is on its way out.
- **Guarded by:** by hand.

### A name typed, then a press on another button of the row
- **Rule now:** leaving the field stores the name, and storing it switches nothing off, so the press is not lost. A name that is
  refused stays as typed, with the reason under it; Escape puts the stored one back.
- **Guarded by:** by hand.

### Dragging through the browser's colour picker
- **Catch:** dozens of colours a second, each one stored, waking every storyline and making every open page read the list.
- **Rule now:** only the colour it rests on is stored.
- **Guarded by:** by hand.

### What goes with a storyline is not known
- **Rule now:** when the count fails, the red button stays off: nobody removes what they were not told of.
- **Guarded by:** by hand.

### What goes with a storyline changes while the question is open
- **Scenario:** the question says "2 templates, 1 scene", and somebody adds a scene from another page before the red button is
  pressed.
- **Catch:** more would have gone than was said.
- **Rule now:** the first press of the two reads the counts again. When they are not the ones shown it shows them, says "This
  has changed since you opened the question.", and arms nothing: the two presses start again.
- **Guarded by:** by hand.

### The storyline shown is removed with settings not saved
- **Scenario:** on another storyline's Settings something is changed and not saved, and at the foot of the same page that
  storyline is removed.
- **Catch:** the page leaves for the first storyline without asking, as there is nowhere left to save, and the changes went with
  it. Those of the whole site could have been kept.
- **Rule now:** the red button is off while the page has changes not saved and the storyline shown is the one to go, and the
  question says "Save or discard the changes on this page first." Another storyline than the one shown can be removed: the page
  stays, and so do its changes.
- **Guarded by:** by hand.

### An away period seen from a storyline it does not cover
- **Catch:** a period of today read "Waiting to start" there.
- **Rule now:** "On now", and it can be ended there.
- **Guarded by:** by hand.

## From one playlist to the next (0.34.0)

### The speaker left turned down
- **Scenario:** in the middle of a change of music Cadence restarts, Home Assistant goes away, the speaker refuses a call, somebody
  pauses, Cadence is switched off, or another chapter starts.
- **Catch (would have):** the speaker stays at whatever the fade had reached; or the next change takes that for its level.
- **Rule now:** the level from before the *first* fade is kept (saved too) until the speaker has taken it back, and every tick tries again.
  A step that was refused is not counted as sent: the speaker's own level then looked like somebody's hand.
- **Guarded by:** `test_handover_days.py::test_the_level_always_comes_back`.

### A speaker that says its volume late
- **Scenario:** Home Assistant is busy, and hears of each step of the fade 5 or 10 seconds after it was sent.
- **Catch (did):** a level sent more than 4 seconds ago looked like somebody's hand. Cadence let go, and the speaker stayed turned down.
- **Rule now:** no time decides it. Late or not, levels are said in the order they were sent; only another one is somebody's hand.
- **Guarded by:** `test_handover.py::test_a_level_said_late_is_nobodys_hand`, `::test_a_hand_is_known_though_the_speaker_says_it_late`,
  `::test_someone_changes_the_volume_during_the_fade`.

### A pause for a speech while music waits
- **Scenario:** the music is to change when the song ends, and somebody pauses it.
- **Catch (would have):** silence reads as "nothing playing", and the new playlist starts over the speaker.
- **Rule now:** silent with more than 5 seconds of the song to come, it was paused, and the change is dropped. The chapter's music counts
  as started. Running out of songs is not a pause.
- **Guarded by:** `test_handover.py::test_a_pause_while_it_waits_drops_it`, `::test_a_pause_while_it_fades_down_drops_it`,
  `::test_running_out_of_songs_is_not_a_pause`.

### A speaker that does not say where its song is
- **Scenario:** no position, no length, no volume, or the speaker is not there.
- **Rule now:** with no length, or no speaker, nothing waits. With a length and no position, the time its title was seen to change stands in;
  the song that plays when a change begins was not seen to begin, so the one after it is waited for. With no volume, or muted, nothing fades.
- **Guarded by:** `test_handover.py::test_no_length_means_no_wait`, `::test_a_title_that_changed_stands_in_for_the_position`,
  `::test_a_speaker_that_is_gone`.

### Two people, two chapters, one song
- **Scenario:** Evening's music waits; somebody starts another chapter, or presses Back to schedule.
- **Catch (did):** Back to schedule, to a chapter with no music of its own, left Evening's playlist waiting, and it came at the end of the song.
- **Rule now:** the newest change takes the place of the one that waits. Back at the playlist that is on, nothing changes at all. What waits
  for a chapter started early goes when that start is taken back. A chapter with no music, or that only sets zones, otherwise lets the
  waiting playlist come.
- **Guarded by:** `test_handover_days.py::test_the_newest_change_wins`, `::test_back_to_the_playlist_that_is_on`,
  `::test_what_an_early_start_still_waits_for_goes_with_it`, `::test_a_chapter_without_music_leaves_the_wait_alone`, `::test_a_chapter_that_only_sets_the_zones_leaves_the_wait_alone`.

## A playlist changed from a card (0.35.0)

### A playlist is changed while its chapter runs
- **Scenario:** the coffee bar is open, and somebody gives it another playlist.
- **Catch (would have):** the chapter's music differs from what it started with, so it is started again over the people there.
- **Rule now:** a save starts nothing: a chapter's music runs once, when it comes on. The new one plays at its next start. Switching the
  day's template is such a start ("A template switched after its chapter's playlist was changed").
- **Guarded by:** `test_playlists.py::test_a_save_while_it_runs_sends_nothing`.

### The chapter or its other music went while the card was open
- **Scenario:** a phone shows a chapter's playlists; somebody takes its December music out in Cadence; the phone then changes that line.
- **Catch (would have):** the chapter's own playlist is changed, or a music choice comes back.
- **Rule now:** the command names the chapter and the choice, and is refused in words when either is gone or plays nothing from Spotify.
- **Guarded by:** `test_playlists.py::test_what_it_refuses`.

### A command script from before
- **Scenario:** the cards are new and `script.cadence_command` is not: it drops `media_id` without a word.
- **Rule now:** the card looks for the field first, sends nothing without it, and says so. A change with nothing in it is refused too.
- **Guarded by:** `test_playlists.py::test_what_it_refuses`, and the card repository's `test/harness-view.html?scene=playlists&check=1`.

## A chapter started early

### A chapter started by hand did not stay
- **Scenario:** dinner is early: at 16:41 somebody starts Dinner, which the template has at 17:00. Or a chapter that the one before it
  keeps waiting.
- **Catch (did):** its look went out, and the next tick, seconds later, found another chapter running by the clock and sent that one's
  look again, over its fade.
- **Rule now:** the press is remembered (`Remembered.early`) and applied where the day's rows are made (`DayRows._start_early`): the row
  starts at the press, and the rows before it that had not started are switched off for that day. So there is still one answer to what
  runs, and everything that reads the rows (next, holds, ends, music, the cards) goes by it. A hold before it counts no more.
- **Guarded by:** `test_skip_ahead.py::test_the_clock_passes_what_was_skipped`, `::test_a_hold_does_not_keep_an_early_chapter_back`,
  `::test_a_jumped_chapters_hold_holds_nothing`, `::test_a_waiting_chapter_started_early`.

### The same skip pressed twice
- **Scenario:** a phone and a wall tablet both ask "Skip to Evening?", and both are answered. Or "Now" is pressed during the fade.
- **Catch (would have):** the second press finds Evening running, and a chapter applied by hand starts its music again: the playlist
  would begin anew.
- **Rule now:** the cards send `music: auto`, which leaves the chapter's own music that is on (`Send.music` "once").
- **Guarded by:** `test_skip_ahead.py::test_a_second_press_leaves_the_music`, `::test_now_during_the_fade`.

### A restart after a skip
- **Scenario:** Cadence is restarted while the chapter started early runs.
- **Catch (would have):** the clock's chapter would come back.
- **Rule now:** `early` is stored, only while there is one, and forgotten with the other starts of the day before yesterday.
- **Guarded by:** `test_skip_ahead.py::test_an_early_start_outlives_a_restart`, `::test_early_starts_are_kept_only_while_there_are_any`.

### Another template after a skip
- **Scenario:** Evening was started early; then today is given another template, at once.
- **Catch (would have):** the new template's Evening, if it has one, would count as started, and what comes before it would be switched off.
- **Rule now:** a person's change at once forgets the day's early starts (`Remembered.forget_early`, as Back to schedule does). A change
  "from the next chapter" keeps them: the chapter that is on is to stay.
- **Guarded by:** `test_skip_ahead.py::test_a_template_change_at_once_ends_it`.

### Back to schedule, after midnight
- **Scenario:** the day's last chapter was started early, and runs on past midnight.
- **Catch:** the cards went on offering Back to schedule until the morning, and a press only said that nothing was started early today.
- **Rule now:** the status says `by: "hand"` only of a chapter of today.
- **Guarded by:** `test_skip_ahead.py::test_after_midnight_there_is_no_schedule_to_go_back_to`.

## Known and accepted

What can still go wrong and is left as it is, the highest score first. A case that is fixed leaves this table for the section it
belongs to, in the same change.

- **Likelihood**, in a building in ordinary use: 1, it needs several unusual things at once, or a set-up few buildings have; 2, it
  can happen a few times a year; 3, it happens most weeks.
- **Effect:** 1, a wrong word or drawing, with nothing sent wrongly; 2, lights or music wrong for a while, and put right by Cadence
  itself; 3, lights or music wrong until a person acts, or people left in the dark.
- **Score:** the one times the other. Where a number could not be settled the higher one is given, and the row says so.
- **Look again when** names what would change the case. Three of these are planned releases. *"Run only when occupied" and Away are
  rebuilt*: the two become one. *The calendar reads leave the tick*: what is fetched goes into an object of its own, and a tick takes one
  frozen copy of it, so nothing that lands while a tick waits counts half. *One function decides the day*: its template, its chapter and
  the reason.

A name that is a link leads to the case in full, below the table.

| Case | Needs | Likelihood | Effect | Score | Why not fixed | Look again when |
|---|---|---|---|---|---|---|
| [Music plays on after the evening has ended](#music-plays-on-after-the-evening-has-ended) | A chapter that starts music and an end when the building is quiet, with nothing after it that stops the music: every such evening. Not settled whether effect 2 or 3: a next chapter with music of its own puts it right, else somebody has to | 3 | 3 | 9 | The default beneath has no music to set. A pause among the extra actions of its scene stops it without a change to Cadence | It is decided whether an end can stop the music |
| [A replaced decision's looks wait for the next chapter](#a-replaced-decisions-looks-wait-for-the-next-chapter) | A day a rule had taken, given to another before "decide by" (a booking added or cancelled). People are left in the dark when the old template runs only when occupied, nobody is in, and somebody comes before the next chapter. Not settled how often: 1 or 2 | 2 | 3 | 6 | Ruled for a lit building, where a booking is not to change the light over people. That an empty one stays dark for whoever comes was seen only now | "Run only when occupied" and Away are rebuilt |
| [A template picked "from the next chapter" for an empty, dark building](#a-template-picked-from-the-next-chapter-for-an-empty-dark-building) | Today on a template that runs only when occupied, nobody in, a template that is lit whoever is there picked with those words, and people before its next chapter. Not settled how often: 1 or 2 | 2 | 3 | 6 | A look that is not on waits, by the rule for every such change. "Now", or a fade, lights the building. Whether the choice should be offered then is an open question | "Run only when occupied" and Away are rebuilt |
| [The day's music, when its chapter passed while Cadence was off](#the-days-music-when-its-chapter-passed-while-cadence-was-off) | Cadence off over the start of the one chapter that starts the music: "Until I switch it back on" overnight, and switched on later in the morning | 2 | 3 | 6 | A chapter that has passed is not made up for, and cannot be started by hand | A building reports it |
| [A look applied by hand is chosen without what the tick knows](#a-look-applied-by-hand-is-chosen-without-what-the-tick-knows) | "Re-apply current chapter" on a chapter with a look for an occupied day, for motion or for people asleep. It stays so on a chapter that picks its look once. (A chapter started early, and "Now" during its fade, go through the tick and are right: 0.33.0) | 2 | 3 | 6 | Tried and taken back: what the look was chosen by is in the recorded days, which hold this release to the last one and are not to be changed in it | The recorded days are made again, or the calendar reads leave the tick |
| [Nothing after the day's last chapter to skip to](#nothing-after-the-days-last-chapter-to-skip-to) | Somebody who wants to end the evening's chapter early, or tomorrow's first chapter tonight; or, after midnight, one of last night's chapters still to come | 2 | 1 | 2 | Not asked for: forward, and within today. The switch, or a scene, turns the lights off | A building asks for it |
| A chapter that another one holds back is jumped over by a skip. The cards name it as next, held, until the hold lets go; the lights are right | A chapter with a hold that is holding, and a skip of two or more ahead | 1 | 1 | 1 | Holds are judged after the rows are made; what runs goes by the order of the rows | A card names it wrongly for somebody |
| A skip says that it is fading, and the scene comes at once | The fade integration is off or does not know the scene, or the cards' `skip_fade` is under a minute | 1 | 1 | 1 | Only the words | A building without the integration uses it |
| A calendar rule changes the day after a skip | A booking that is added or cancelled within the day, after somebody skipped ahead, and a new template with a chapter of the same id: it goes on as started early | 1 | 2 | 2 | A person's change ends the skip; Back to schedule does so here | A building reports it |
| "Now" is no longer offered during a skip's fade | Cadence restarted, or Home Assistant's connection lost, within those minutes | 1 | 1 | 1 | The lights go on fading by themselves | A building reports it |
| ["For the rest of today", with a chapter at 00:00](#for-the-rest-of-today-with-a-chapter-at-0000) | A template with such a chapter, as every site has that kept the starter's, and a press by day: its look is sent at midnight to a building that was switched off for the day | 3 | 2 | 6 | It is the rule, and the time is said as it is pressed | A building reports it |
| An app that talks to the Lutron system directly, and the repeater's own timeclock, read as a wall control. | Somebody who uses that app, or a timeclock left on in the Lutron system. On a chapter that puts its lights back, what was set that way is undone | 2 | 2 | 4 | No call passes through Home Assistant, so nothing tells it from a keypad | A building reports it |
| [A light sensor that reports seldom](#a-light-sensor-that-reports-seldom) | A start by light, a sensor that reports less often than every 15 minutes, and an evening that is dark early. Not settled how common such a sensor is: 1 or 2 | 2 | 2 | 4 | The chapter then comes at its sun time, as with no light level; an old reading would be worse | A building reports it |
| [A power cut of the lights alone, or a short one](#a-power-cut-of-the-lights-alone-or-a-short-one) | Left-alone lights that come back changed, after a cut the host did not have or one shorter than the minutes | 2 | 2 | 4 | Cadence cannot know that the power was out | A building reports it |
| [A look applied by hand in a quiet building](#a-look-applied-by-hand-in-a-quiet-building) | An end when the building is quiet, nobody seen for its minutes, and a look applied from the app or a card | 2 | 2 | 4 | A quiet building is to go dark; somebody seen brings the look back | A building reports it |
| [A sensor that keeps dropping out](#a-sensor-that-keeps-dropping-out) | An end when the building is quiet, and one sensor of its group that drops out more often than the quiet minutes | 2 | 2 | 4 | It errs towards light, and the latest time ends the chapter | A building reports it |
| [Somebody comes while no look can be sent](#somebody-comes-while-no-look-can-be-sent) | A look by motion, and somebody there as a hold ends or as Cadence, Home Assistant or the sensor comes back | 2 | 2 | 4 | Whether somebody was there a moment before is not known then, so nobody counts as having just come | A building reports it |
| [The look the lights fade out to goes by the evening's sensor](#the-look-the-lights-fade-out-to-goes-by-the-evenings-sensor) | A default with a look for motion and a sensor of its own, on which somebody is seen while the end's sensor is quiet. Not settled how common: 1 or 2 | 2 | 2 | 4 | The default's own sensor counts from when it takes over; its look for motion follows then | A building reports it |
| [The keypad light of a look that a fade-off takes down](#the-keypad-light-of-a-look-that-a-fade-off-takes-down) | Run only when occupied, and that report before Home Assistant has answered the first call. Not settled how often: 1 or 2 | 2 | 2 | 4 | The lights go off all the same when the fade's time is up | "Run only when occupied" and Away are rebuilt |
| [Cadence switched on with lights on and nobody seen](#cadence-switched-on-with-lights-on-and-nobody-seen) | A day that runs only when occupied, lights on, nobody on the sensors, and the switch used from a phone | 2 | 2 | 4 | That mode starts afresh, and leaves lights it finds on alone. Re-apply brings the look | "Run only when occupied" and Away are rebuilt |
| [A morning that runs only when occupied, after a night off](#cadence-switched-on-with-lights-on-and-nobody-seen) | "For the rest of today" pressed with lights on, a next day that runs only when occupied, and nobody on the sensors as Cadence comes back | 2 | 2 | 4 | The mode starts afresh as Cadence comes back, and leaves lights it finds on alone. Re-apply brings the look | "Run only when occupied" and Away are rebuilt |
| [A hard start after midnight never comes](#a-hard-start-after-midnight-never-comes) | A chapter that waits (for people asleep, for motion, for a sensor) with a hard start after midnight, not marked **After midnight**, and what it waits for not come by then | 2 | 2 | 4 | Only a tick of its own date starts it, since 0.22.0, and the recorded day holds to that. Mark it **After midnight** | A building reports it |
| [The wait before connecting again stays long](#the-wait-before-connecting-again-stays-long) | The connection lost again, after a restart of Home Assistant that took a minute, or after some five losses, since Cadence started | 2 | 2 | 4 | It is half a minute at most, and what was missed is made up for | A building reports it |
| [A lamp changed while a look's check still waits on it](#a-left-alone-lamp-changed-while-a-looks-check-still-waits-on-it) | A lamp switched or dimmed by hand within 18 seconds of a look: it is set back once | 2 | 2 | 4 | Ending the check early would take a lamp that reports its level in steps for changed by hand | A building reports it |
| [A booking added just before "decide by"](#a-booking-added-just-before-decide-by) | A booking for the same day, added in the 15 minutes before that time | 1 | 3 | 3 | The calendars are read every 15 minutes. Today then says what the calendar would give, and a person can choose the template | The calendar reads leave the tick |
| [A switch that says what the calendar already says](#a-switch-that-says-what-the-calendar-already-says) | A booking cancelled after "decide by", and its condition then switched off in the app | 1 | 3 | 3 | The switch has no effect of its own; the page says to choose the template | One function decides the day |
| [A default's look by a calendar, on the third day](#a-defaults-look-by-a-calendar-on-the-third-day) | A default with a look by a calendar, and more than two days with no chapter above it. Not settled whether effect 2 or 3: the next chapter puts it right, which can be days away | 1 | 3 | 3 | A day before yesterday is no longer read | The calendar reads leave the tick |
| ["Decide by" at 00:00](#decide-by-at-0000) | Somebody who sets that time, and rules that were to take days | 1 | 3 | 3 | The field's help says that no rule then takes a day by itself, and today says what the calendar would give | One function decides the day |
| [The older end, "when motion is quiet"](#the-older-end-when-motion-is-quiet) | A chapter that uses it, and people who sit still: it ends on them, and nobody seen brings its look back | 1 | 3 | 3 | Kept for the chapters that have it; the editor offers the newer end beside it | It is taken out (a candidate, no release named) |
| [A template changed in a fade-out, to another chapter](#a-template-changed-in-a-fade-out-to-another-chapter) | A change "from the next chapter" in the minutes of a fade-out, and people who are there or come back | 1 | 3 | 3 | The change was asked for from the next chapter; one made at once lights the building | A building reports it |
| [The 0.31.0 upgrade: a storyline that had nothing to go by](#the-0310-upgrade-a-storyline-that-had-nothing-to-go-by) | An older or a hand-made storyline (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 3 | 3 | Its Activity says so; what the storyline did until then cannot be known | No building comes from 0.30.0 or earlier any more |
| [A fault in working out tomorrow, while Cadence is off](#a-fault-in-working-out-tomorrow-while-cadence-is-off) | A fault in Cadence's own code that shows in tomorrow's rows alone | 1 | 3 | 3 | Loud by choice: passed over, nobody would know why | A building reports it |
| [A template for tomorrow that cannot be read](#a-template-for-tomorrow-that-cannot-be-read) | A stored template or day that does not read: damaged, written by hand, or saved by a later version | 1 | 3 | 3 | No page saves one, and the log says it on every tick | A building reports it |
| [The one sensor that sees the people drops out](#the-one-sensor-that-sees-the-people-drops-out) | An end when the building is quiet, people whom one sensor of its group alone sees, and that sensor out for longer than the quiet minutes | 1 | 3 | 3 | The others say that nobody is there; waiting for a sensor that is gone would keep a building lit for a flat battery | A building reports it |
| The day's marked template in the Planner can still be pressed. On a day that a rule or the default gave, that makes it the person's own choice for the day, and a booking added later changes nothing. | A press on the row that is already marked, and a booking for that day after it | 1 | 3 | 3 | The answer says that the day already runs it; **Back to automatic** undoes it | One function decides the day |
| Every read of a template also reads the chapter list. | Nothing: every tick does | 3 | 1 | 3 | It costs a read; no light differs | Ticks are seen to be slow |
| [The Now page draws a waiting end up to its latest](#the-now-page-draws-a-waiting-end-up-to-its-latest) | A chapter with an end that waits: whenever one is on the track | 3 | 1 | 3 | The drawing alone; the template's slate and the Planner have it right | The Now page's track is next changed |
| [A start by light is not announced](#a-start-by-light-is-not-announced) | A start by light that comes before the sun time, as on any dull evening | 3 | 1 | 3 | When it will come cannot be known | A building reports it |
| [Words during a fade-out](#words-during-a-fade-out) | An end when the building is quiet: whenever it comes | 3 | 1 | 3 | The words only, for the minutes of the fade | A building reports it |
| [The default's look is sent twice](#the-defaults-look-is-sent-twice) | An end when the building is quiet with a default that has a fade beneath it: whenever it comes | 3 | 1 | 3 | The default takes over as after any end, and that sends its look | A building reports it |
| [A call nobody signed, on a light that is fading](#a-call-nobody-signed-on-a-light-that-is-fading) | Something other than an automation, a script or a person that sends to a light while Cadence fades it | 1 | 2 | 2 | It carries nothing that tells it from the fade's own step; it leans to a hold | A building reports it |
| After an add-on restart in the middle of a fade Cadence tracks no fade job; changes then lean to a hold. | A restart in the middle of a fade, and a change by hand after it | 1 | 2 | 2 | Which fade is Cadence's is kept in memory only; it leans to a hold | A building reports it |
| Another storyline's look changing a light of this storyline's look reads as a wall control. | Two storylines whose looks share a keypad light | 1 | 2 | 2 | The keypad scene changes the light on the Lutron side, with nothing to say whose it was. Keep a light in one storyline's looks | A building reports it |
| A lamp changed in colour only is not put back. | A chapter that puts its lights back, and a lamp whose colour is changed by its own app or remote | 1 | 2 | 2 | Only the brightness is compared; the next look sets the colour | A building reports it |
| [Dimmed by hand in very small steps after a Try](#dimmed-by-hand-in-very-small-steps-after-a-try) | A left-alone light, a Try, a Test or a preview on it, and then dimming in steps of two points or fewer | 1 | 2 | 2 | A step within the tolerance is not told from the light's own rounding | A building reports it |
| "Hold for a set time" has no give-up limit: something that keeps changing a light is undone each time the minutes run out, all chapter. | A chapter that holds for a set time, and something that keeps changing one of its lights | 1 | 2 | 2 | Only putting the lights back has a limit; a hold until the next chapter does not meet it | A building reports it |
| [What a rule set stays on a day put back on the default](#what-a-rule-set-stays-on-a-day-put-back-on-the-default) | A day put back by hand whose rule had set occupancy or a note, and no rule that takes the day again | 1 | 2 | 2 | It counts as the person's; the Planner shows it, and it can be cleared there | A building reports it |
| [A change to or from the default made while Cadence was stopped](#a-change-to-or-from-the-default-made-while-cadence-was-stopped) | Cadence stopped as the default takes over or gives way, and a light left alone before it | 1 | 2 | 2 | The chapter last found is kept in memory only; it leans to leaving a light alone | A building reports it |
| [A lamp added to a group while a look is on](#a-lamp-added-to-a-group-while-a-look-is-on) | Set-up work: a lamp added while the default, or a look with the default's lamps beneath it, is on | 1 | 2 | 2 | A look's targets are worked out as it is applied; the next look has the lamp | A building reports it |
| [A door light marked in a dry run, then changed in an outage](#a-door-light-marked-in-a-dry-run-then-changed-in-an-outage) | A light changed by hand in a dry run, an outage soon after going live, and another change during it | 1 | 2 | 2 | It can happen once, just after a dry run | A building reports it |
| Pressing Resume has no limit on how late its look can arrive after an outage within one chapter (the same as a timed hold's end). | Resume pressed while Home Assistant is away, for long, within one chapter | 1 | 2 | 2 | The look is what was asked for, only late | A building reports it |
| [A restart between a Resume and the next tick](#a-restart-between-a-resume-and-the-next-tick) | A restart within one tick (15 seconds) of a Resume, of Cadence switched on, or of Cadence coming back by itself; or later, while Home Assistant is still away | 1 | 2 | 2 | The wish is kept in memory only; Re-apply brings the look | A building reports it |
| [Yesterday's chapter hold on a very first start](#yesterdays-chapter-hold-on-a-very-first-start) | A first start with no place stored, and a chapter hold of yesterday's | 1 | 2 | 2 | From the second start on the place is stored, and the clock is right | A building reports it |
| [A door light changed by day stays left until after midnight](#a-door-light-changed-by-day-stays-left-until-after-midnight) | A left-alone light changed by day, a chapter in the morning, the default after it, and a chapter marked after midnight | 1 | 2 | 2 | The night is one stretch from the day's first chapter; it leans to leaving a light alone | A building reports it |
| [A day with only chapters after midnight](#a-day-with-only-chapters-after-midnight) | A template that holds only such chapters, and a left-alone light changed by hand | 1 | 2 | 2 | There is no first chapter for its night to begin at | A building reports it |
| [A light sensor's last word is believed for a while](#a-light-sensors-last-word-is-believed-for-a-while) | A start by light, and a sensor that goes quiet just after a dark report | 1 | 2 | 2 | Ruled to stand; the report is at most one smoothing time old (15 minutes unless it was changed) | A building reports it |
| [No start by light just after a restart](#no-start-by-light-just-after-a-restart) | A restart, or Home Assistant coming back, in the hours before the sun time | 1 | 2 | 2 | One reading is not enough to start a chapter; at the latest it comes at its sun time | A building reports it |
| When a start's sun event does not happen that day (the noon fallback), a start by light still gets a window, from the fallback time. | A place where the sun does not rise or set that day | 1 | 2 | 2 | The start is at noon then in any case | A building reports it |
| [Looks and music go by the calendar after the day is fixed](#looks-and-music-go-by-the-calendar-after-the-day-is-fixed) | A look or a music choice with a condition that reads a calendar, and a change there after "decide by" | 1 | 2 | 2 | Only the template is fixed with the day | The calendar reads leave the tick |
| [A switch that also brings in a late booking](#a-switch-that-also-brings-in-a-late-booking) | A switch in the app after "decide by" that changes which rule wins, and something else that changed since | 1 | 2 | 2 | The day is judged once, with everything as it is then; Activity says what it became | One function decides the day |
| [What was begun in a dry run goes on for real](#what-was-begun-in-a-dry-run-goes-on-for-real) | A dry run switched off while music fades or waits, or a lamp fades | 1 | 2 | 2 | The site's own dry run has always done this; nothing is sent at the moment of switching | A building reports it |
| [A change by hand in the last moments of a dry run](#a-change-by-hand-in-the-last-moments-of-a-dry-run) | A change at a wall control within a minute of switching the dry run off, or one through Home Assistant within two seconds | 1 | 2 | 2 | The change is a real one, and is treated as one from then on | A building reports it |
| [A clock put right late after a power cut](#a-clock-put-right-late-after-a-power-cut) | A host with no clock battery whose clock is put right more than ten minutes after the start, or in steps | 1 | 2 | 2 | The next chapter puts the lights right | A building reports it |
| A host that is frozen for an hour and goes on without losing the connection is not seen as an outage: only a start or a lost connection is judged. | A host that stands still and goes on | 1 | 2 | 2 | Nothing tells Cadence so; the next chapter puts the lights right | A building reports it |
| After a power cut a change made by hand before Cadence has seen the light for the first time is taken for the light's own doing. | A change by hand in the first moments after a power cut | 1 | 2 | 2 | At first sight nothing tells the two apart | A building reports it |
| [A light that comes back in two steps after a power cut](#a-light-that-comes-back-in-two-steps-after-a-power-cut) | The lights left alone set right too, a cut longer than the minutes, and a light whose first report is not its last | 1 | 2 | 2 | It cannot be told from somebody's change; once the look has gone out its check covers it | A building reports it |
| [A second start before a light has come back](#a-second-start-before-a-light-has-come-back) | Cadence started twice around one power cut, and a left-alone light that is slow to come back | 1 | 2 | 2 | That it was awaited is not saved | A building reports it |
| [A look that goes out before the host's clock is right](#a-look-that-goes-out-before-the-hosts-clock-is-right) | A host with no clock battery, and a look in the minutes before its clock is put right | 1 | 2 | 2 | The look that went out ends the judging; the left-alone lights wait for the night to end | A building reports it |
| On a chapter set to carry on, a light changed by hand before an outage is taken back when the look is sent again. | A chapter that carries on, a light changed by hand, and then an outage longer than the minutes | 1 | 2 | 2 | On such a chapter whatever is sent next replaces the change | A building reports it |
| [An outage while a template change waits](#an-outage-while-a-template-change-waits) | A change "from the next chapter", and an outage before that chapter | 1 | 2 | 2 | Nothing is to be sent until then, and that chapter puts the lights right | A building reports it |
| [A template change cancels a look that waits after an outage](#a-template-change-cancels-a-look-that-waits-after-an-outage) | A booking read, or a template changed, on the first ticks after an outage at night | 1 | 2 | 2 | The next look puts the lights right | A building reports it |
| [An emptied building lit after a template change at night](#an-emptied-building-lit-after-a-template-change-at-night) | Several things together, which the text names | 1 | 2 | 2 | What would tell it belongs to the mode that is to be rebuilt | "Run only when occupied" and Away are rebuilt |
| [A fade-out that crosses midnight](#a-fade-out-that-crosses-midnight) | Two days with different defaults, and a fade-out just before midnight | 1 | 2 | 2 | The new day's default follows when the fade is over | A building reports it |
| [A template changed in a fade-out, to the same chapter](#a-template-changed-in-a-fade-out-to-the-same-chapter) | A change "from the next chapter" in the minutes of a fade-out, to a template whose chapter has the same id and no quiet end | 1 | 2 | 2 | The chapter has no quiet end any more, so its look comes back | A building reports it |
| [A look that comes back before its keypad light has gone out](#a-look-that-comes-back-before-its-keypad-light-has-gone-out) | Somebody seen in the first moments of a fade-out, and that look switched off by hand later on | 1 | 2 | 2 | Older than the fade-out; the next change is judged | A building reports it |
| [A restart in a fade-out, and somebody comes back](#a-restart-in-a-fade-out-and-somebody-comes-back) | A restart in the minutes of a fade-out, and somebody seen before it is over | 1 | 2 | 2 | As for any fade after a restart: Cadence no longer knows of it | A building reports it |
| [Occupancy settings that change over and back in one night](#occupancy-settings-that-change-over-and-back-in-one-night) | A chapter after midnight with an end, a gap before it, and two days of which one runs only when occupied | 1 | 2 | 2 | The default in the gap has no end of its own, so it goes by the new day, as in 0.29.0 | "Run only when occupied" and Away are rebuilt |
| [An away period that ends at midnight](#an-away-period-that-ends-at-midnight) | An away period, then a day that runs only when occupied, and an evening before it with an end of its own that does not | 1 | 2 | 2 | The evening ends by itself | "Run only when occupied" and Away are rebuilt |
| [A waiting end with no latest time, into a day with no chapters](#a-waiting-end-with-no-latest-time-into-a-day-with-no-chapters) | An end that waits for something other than quiet, with no latest time, and a next day with no chapters | 1 | 2 | 2 | Only yesterday's chapter is ever carried; a latest time avoids it | A building reports it |
| [No template can do without the storyline's default](#no-template-can-do-without-the-storylines-default) | A default beneath every day, and a template, a day or the Away template that should have nothing beneath it | 1 | 2 | 2 | Built so. Whether Away should be an exception is an open question | "Run only when occupied" and Away are rebuilt |
| ["Re-apply" in the seconds after an end](#re-apply-in-the-seconds-after-an-end) | A press within one tick (15 seconds) of an end or of a start, and a left-alone lamp changed by hand before it; after an end a default as well | 1 | 2 | 2 | The next look puts the lamp right | A building reports it |
| [A press in the seconds after midnight](#a-press-in-the-seconds-after-midnight) | A day a rule is to take, and a press within one tick (15 seconds) of midnight | 1 | 2 | 2 | The tick is what has the rules decide the day, and it comes within those seconds | A building reports it |
| [A keypad light that is lit already when its look is sent](#a-keypad-light-that-is-lit-already-when-its-look-is-sent) | A look with two keypad scenes that share lights, or one keypad scene and something else that moves its lights | 1 | 2 | 2 | Such a light going off is not told from a press | A building reports it |
| ["For the rest of today", with an end in the small hours](#for-the-rest-of-today-with-an-end-in-the-small-hours) | A chapter with a set end after midnight, and a press before it | 1 | 2 | 2 | It is the rule, and the time is said as it is pressed | A building reports it |
| ["For the rest of today", with nothing fixed in the morning](#for-the-rest-of-today-with-nothing-fixed-in-the-morning) | No fixed change before noon on either day, and an evening that runs past midnight | 1 | 2 | 2 | With no morning to wait for, the day's end is all that is left; the time is said | A building reports it |
| ["For the rest of today", then another template](#for-the-rest-of-today-then-another-template) | Switched off in the morning, and then a template whose first chapter is still to come that morning | 1 | 2 | 2 | The day is taken as it now is; the page says the new time | A building reports it |
| [Music that waited when Cadence was switched off](#music-that-waited-when-cadence-was-switched-off) | Switched off within the music's delay, or while it waits for a song to end, and on again before the next chapter | 1 | 2 | 2 | It counts as started; starting the chapter by hand starts it | A building reports it |
| [What a change of music cannot tell](#what-a-change-of-music-cannot-tell) | A favourite or a file as playlist; music on another speaker than the one chosen; a pause within seconds of a start; two storylines with music; an outage during the wait | 1 | 2 | 2 | None is set up on the building, or a start or a pause by hand puts it right | A building reports it |
| [A chapter that starts while the music is paused](#a-chapter-that-starts-while-the-music-is-paused) | Music paused by hand, and a chapter with a playlist of its own starting before it is played again | 1 | 3 | 3 | How long a pause counts is for the owner to decide | A chapter in the middle of the day gets music |
| [A template switched after its chapter's playlist was changed](#a-template-switched-after-its-chapters-playlist-was-changed) | The playlist of the chapter that is on changed, and before it ends today's template switched to one with the same chapter then | 1 | 2 | 2 | The switch starts the chapter, with what it plays now; "Keep music as is" in the same sheet leaves it | Somebody is surprised by it |
| [A playlist changed from a card while its chapter is open in Cadence](#a-playlist-changed-from-a-card-while-its-chapter-is-open-in-cadence) | Somebody in the chapter's editor at that moment, who then saves | 1 | 3 | 3 | So it is for two people who edit one chapter; the card shows what is stored | The editor saves only what was changed |
| [Another playlist for music that waits already](#another-playlist-for-music-that-waits-already) | The playlist changed in the minutes its chapter's music waits for a song to end | 1 | 2 | 2 | What waits is what the chapter came on with; the next start is right | A building reports it |
| [A chapter that starts playlists on two players](#a-chapter-that-starts-playlists-on-two-players) | One chapter with two Spotify players | 1 | 1 | 1 | The card changes the first; the other is changed in Cadence | A building has one |
| [A volume fade that begins just after the switch](#a-volume-fade-that-begins-just-after-the-switch) | A press in the moment Home Assistant takes to answer the fade's first call | 1 | 2 | 2 | The fade is not there yet to be stopped; it ends at the volume it was to reach | A building reports it |
| [A fade from before a restart, and the switch](#a-fade-from-before-a-restart-and-the-switch) | A restart in the middle of a fade, and Cadence switched off before it is over | 1 | 2 | 2 | Cadence no longer knows of it, as for a manual hold | A building reports it |
| [The 0.31.0 upgrade: a storyline that was off for the day](#the-0310-upgrade-a-storyline-that-was-off-for-the-day) | An update in the small hours, with that pressed after midnight (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 2 | 2 | It is over with the morning, as every "rest of today" | No building comes from 0.30.0 or earlier any more |
| [The 0.31.0 upgrade: no place stored](#the-0310-upgrade-no-place-stored) | A runtime record that never had a place, a storyline off for the day, and an evening west of Greenwich (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 2 | 2 | With no place there is no other clock to go by | No building comes from 0.30.0 or earlier any more |
| [A keypad light that lights just after a start](#a-keypad-light-that-lights-just-after-a-start) | The seconds between the first tick and the first connected one, at the end of a fade that ran across the restart | 1 | 2 | 2 | Which keypad lights are expected is kept in memory only | A building reports it |
| ["For the rest of today", before a late first chapter](#for-the-rest-of-today-before-a-late-first-chapter) | A day whose first chapter starts late in the morning, before noon, and a press before it | 1 | 2 | 2 | The same rule lets a press at 00:30 last until that same morning; the time is said as it is pressed | A building reports it |
| [The end of a night is stated twice](#the-end-of-a-night-is-stated-twice) | A chapter that holds the next one back, still holding at midnight, with a set end of its own in the small hours; or a change to the rule for a night's end that visits only one of the two | 1 | 2 | 2 | The switch has to know the time ahead, from the rows as they are planned; the tick judges the end as it comes, with the holds applied | The rule for a night's end is changed |
| [What a rule sets is named in five places](#what-a-rule-sets-is-named-in-five-places) | A third such field, or a change to one of the two, made in some of the five only | 1 | 2 | 2 | The two that there are agree in all five | "Run only when occupied" and Away are rebuilt |
| [An away period that begins while Cadence is off](#an-away-period-that-begins-while-cadence-is-off) | The first day of a period, and Cadence off on it | 1 | 2 | 2 | As it was before 0.31.0: a period is not stepped while Cadence is off | "Run only when occupied" and Away are rebuilt |
| A double tap on a card's confirm box: in the phone view the second tap can land on a zone's row once the zones have opened. Read, not tried. | *Switch off* on the phone view, and a choice tapped twice | 1 | 2 | 2 | The zones open only once Cadence has answered, which most double taps are over by | The cards are next changed |
| A scene can be deleted that only a day with chapters of its own still names: its look then sends nothing for it. | A planned day with chapters of its own, and a scene of its deleted before it | 1 | 2 | 2 | Chapters and templates are asked before a delete, planned days are not | A building reports it |
| [A chapter with no default look uses its first when none holds](#a-chapter-with-no-default-look) | A chapter whose looks all have a condition, and none that holds | 1 | 2 | 2 | Ruled to stay; the editor and the manual say so | A building reports it |
| [A timed hold announced for longer than it lasts](#a-timed-hold-announced-for-longer-than-it-lasts) | A chapter that holds for a set time, changed by hand less than those minutes before the next chapter | 2 | 1 | 2 | The next chapter's start is not always known, and a hold must never outlast its minutes | A building reports it |
| [A look may change just before a waiting end's latest time](#a-look-may-change-just-before-a-waiting-ends-latest-time) | A chapter that follows the light outside, and an end that waits | 2 | 1 | 2 | When it comes is not known; the look is right for the light | A building reports it |
| [A change by hand after an end with no default](#a-change-by-hand-after-an-end-with-no-default) | A chapter that ends with nothing beneath it, and a keypad pressed after it | 2 | 1 | 2 | Nothing would be sent then in any case, and the next chapter ends the hold | A building reports it |
| ["Outside now" on a start's panel is not live](#outside-now-on-a-starts-panel-is-not-live) | A panel left open while the light changes, or a switch turned on with no number | 2 | 1 | 2 | It is a help beside the field; opening the panel again reads it | A building reports it |
| [The "not before" warning knows one day only](#the-not-before-warning-knows-one-day-only) | A time that leaves a stretch of light in one season and none in another | 2 | 1 | 2 | It says which day it speaks of | A building reports it |
| After a power cut the outage can read up to a minute longer than it was: the time is written once a minute. | A power cut | 2 | 1 | 2 | A minute is near enough to judge an outage by | A building reports it |
| [A day with no template counts as vacant](#a-day-with-no-template-counts-as-vacant) | A storyline with a default beneath every day, and days with no template | 2 | 1 | 2 | Nothing on such a day says otherwise | "Run only when occupied" and Away are rebuilt |
| [Pages looked at in one browser only](#pages-looked-at-in-one-browser-only) | Another browser, a phone, or Home Assistant's own window. What 0.31.0 changed on the pages was looked at in headless Chrome only, too. Not settled what a look would find | 2 | 1 | 2 | No fault is known | Somebody has looked at them there |
| [The 0.31.0 upgrade is said in Activity alone](#the-0310-upgrade-is-said-in-activity-alone) | A storyline that had hours, a switch, or a day or a rule of its own (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 2 | 1 | 2 | The changelog says it too | No building comes from 0.30.0 or earlier any more |
| [The 0.31.0 upgrade: hours that had no effect](#the-0310-upgrade-hours-that-had-no-effect) | Whoever tried "always" and left the hours (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 2 | 1 | 2 | They are removed all the same; the words only | No building comes from 0.30.0 or earlier any more |
| ["Off until 06:46" does not say which day](#off-until-0646-does-not-say-which-day) | "For the rest of today" pressed by day, or just after midnight | 2 | 1 | 2 | The time is right; the status has the date | A building reports it |
| "Off until 6:46 AM" on a card does not say that it is tomorrow's. | "For the rest of today" pressed by day, and a look at a card | 2 | 1 | 2 | The time is right; `paused.until` on the status has the date | The cards are next changed |
| Between the answer to a press on the switch and the next status, the pages show the old control for a moment. | Any press on the switch | 2 | 1 | 2 | The pages go by the status alone, and the answer is shown at once | A building reports it |
| [The word for how Cadence stands is worked out in three places](#the-word-for-how-cadence-stands-is-worked-out-in-three-places) | A day with nothing scheduled: the pages' chip says "Running" where the entity and the cards say idle | 2 | 1 | 2 | A word of its own on the status would be a new key, which the recorded comparison of this release does not take | The status carries the word (planned with: the calendar reads leave the tick) |
| [The wall tablet switches on one storyline](#the-wall-tablet-switches-on-one-storyline) | A page with the tablet card and no toggle; or another storyline beside the first one that is off. And no other Cadence tile there | 2 | 1 | 2 | The panel is view-only, and a line for each storyline that is off would take room from the day for as long as it is | The cards are next changed |
| An away period of one day reads "Away from Fri, Jan 1 to Fri, Jan 1" on Now. | A period of one day that is still to come | 2 | 1 | 2 | The words only; older than 0.31.0 | "Run only when occupied" and Away are rebuilt |
| The Planner does not show a change made elsewhere until it reads the days again. | A day changed from a card or another browser while the Planner is open | 2 | 1 | 2 | It reads them when it opens and after a change of its own | A building reports it |
| A template picked "from the next chapter" with no chapter left today is answered with those words alone. It never takes over: tomorrow's first chapter is of tomorrow's template. | Such a pick in the evening, after the day's last chapter has started | 2 | 1 | 2 | The words only; nothing would have changed today | A building reports it |
| A double-click on a day's sheet slower than 350 ms opens the day's pane and closes it again. | Somebody who clicks slowly | 2 | 1 | 2 | One click opens the pane; it has to wait for a second one somehow | A building reports it |
| A dragged chapter let go over its own block opens the pane on it. | A short drag in the Planner or in a template | 2 | 1 | 2 | The click that follows the drag goes to the block. Nothing is lost | A building reports it |
| The "Words" field of a rule drops a comma as it is typed: a second word can only be pasted in. | A rule with more than one word for a calendar event | 2 | 1 | 2 | It is seen as it happens; the calendar words in Settings do not do it | The rule editor is next changed |
| [The status names the look a chapter would pick now, not the one on](#a-chapter-that-picks-its-look-once) | A chapter that picks its look once, and a condition of its looks that changes while it runs | 2 | 1 | 2 | The lights are as they should be; the status and the Now page name the other look | A building reports it |
| [A default that cannot be read across midnight, and comes back](#a-default-that-cannot-be-read-across-midnight-and-comes-back) | A default's chapter that stops reading before midnight and reads again after it, with the same id | 1 | 1 | 1 | The look that is on is that default's, so nothing wrong is to be seen | A building reports it |
| [When the default took over, after a restart](#when-the-default-took-over-after-a-restart) | A default that has run across more than one midnight, and a restart | 1 | 1 | 1 | When in that day it took over is not saved; only the status shows it | A building reports it |
| [A hold until a time already past, in an empty building](#a-hold-until-a-time-already-past-in-an-empty-building) | Run only when occupied, an end with a default after it, and a hold the tick begins on that very tick | 1 | 1 | 1 | The words only; the building is empty | "Run only when occupied" and Away are rebuilt |
| [Cards from before chapters after midnight](#cards-from-before-chapters-after-midnight) | A card file older than `cadence-card` 1.4.0 or `station-cadence-view` 1.14.0, and a chapter marked after midnight | 1 | 1 | 1 | The later card files read `since` and `after_midnight` | No building has such a card file any more |
| [What is beneath a gap of the night, on the status](#what-is-beneath-a-gap-of-the-night-on-the-status) | A night with a chapter after midnight, between two days with different defaults | 1 | 1 | 1 | It says what runs | A building reports it |
| [Two readings of yesterday on a night with a chapter after midnight](#two-readings-of-yesterday-on-a-night-with-a-chapter-after-midnight) | A chapter marked after midnight, and a default that cannot be read or a day with only such chapters | 1 | 1 | 1 | A line in Activity a tick early, and one missing in the Planner; no light differs | A building reports it |
| A day with no chapters of its own that is sent a `default_chapter` stores it and ignores it. | A day saved with a default and no chapters of its own | 1 | 1 | 1 | It does nothing | A building reports it |
| A manual hold announced "until the chapter ends" reads "until the next chapter" after a restart (the words only: the hold ends at the same moment). | A hold on a chapter whose end waits, and a restart during it | 1 | 1 | 1 | The words only | A building reports it |
| [A hold announced past the next chapter's hard start](#a-hold-announced-past-the-next-chapters-hard-start) | A chapter hold whose sensor stays clear, a next chapter that waits for its condition, and a change by hand | 1 | 1 | 1 | The words only; the sensor could still have kept the next chapter back | A building reports it |
| [A key left over from an end that was removed](#a-key-left-over-from-an-end-that-was-removed) | Ends tried, and taken off again | 1 | 1 | 1 | It is harmless, and goes with the next end or waiting start | A building reports it |
| [A chapter after midnight switched off in the gap before it](#a-chapter-after-midnight-switched-off-in-the-gap-before-it) | That change made in the gap itself, and a restart before the morning | 1 | 1 | 1 | The same default runs either way; only since when is told otherwise | A building reports it |
| [A start that sets, at a light level of 0](#a-start-that-sets-at-a-light-level-of-0) | That number typed by somebody, or the smoothing time set to 0 | 1 | 1 | 1 | The start then comes at its sun time, as with no level | A building reports it |
| A row of last night released after midnight by its own night's hold has no `carry_over.since` (it is set only for marked rows). Older than 0.25.0. | A chapter hold of last night's that lets go after midnight | 1 | 1 | 1 | Only what a card draws | A building reports it |
| `light_lux` takes `true` and `"40"` by pydantic's lax numbers, as the other numbers do, and `-0.0` is stored as `-0.0`. | A template written by hand or by a script | 1 | 1 | 1 | As every other number of a template | A building reports it |
| [A branch that no test reaches](#a-branch-that-no-test-reaches) | Nothing reaches it today | 1 | 1 | 1 | A first tick never has a steady reading | The start by light is next changed |
| [A fixed day that read a sensor says nothing of the calendar](#a-fixed-day-that-read-a-sensor-says-nothing-of-the-calendar) | A day taken by a rule with a sensor, and a calendar that would now give another | 1 | 1 | 1 | The calendar alone cannot be held against it | One function decides the day |
| [A storyline removed during a keypad fade](#a-storyline-removed-during-a-keypad-fade) | A removal in the minutes of such a fade | 1 | 1 | 1 | Stopping it would mean sending | A building reports it |
| [Entities of a removed storyline stay for a while](#entities-of-a-removed-storyline-stay-for-a-while) | A removal while Home Assistant cannot be reached, or of a storyline that had no engine | 1 | 1 | 1 | Home Assistant drops them when it restarts | A building reports it |
| [A host suspended just after the start](#a-host-suspended-just-after-the-start) | A suspension within ten minutes of the start | 1 | 1 | 1 | It is right: Cadence was stopped | A building reports it |
| [Lines about lights left alone that are never said](#lines-about-lights-left-alone-that-are-never-said) | A stop while they are kept back, and a next start that sets nothing right | 1 | 1 | 1 | The words only | A building reports it |
| The site's name saved through `PUT /api/settings` by hand could give two storylines one name: the app never sends one there. | A request made by hand | 1 | 1 | 1 | The app never sends one | A building reports it |
| [A hold begun as a fading chapter's end is taken off](#a-hold-begun-as-a-fading-chapters-end-is-taken-off) | An edit of the template and a hold on the same tick of a fade-out | 1 | 1 | 1 | The words only | A building reports it |
| [A quiet end among a day's added chapters](#a-quiet-end-among-a-days-added-chapters) | A day written by hand: no page makes `extra_chapters` any more | 1 | 1 | 1 | An empty building is sent nothing all the same | "Run only when occupied" and Away are rebuilt |
| [A default taken away in a gap of the night](#a-default-taken-away-in-a-gap-of-the-night) | A default removed and another that cannot be read, both in a gap of one night | 1 | 1 | 1 | The status only | A building reports it |
| A sky entity that fails to build on every tick writes a traceback in the add-on's log on every tick, as a status entity that does always has. | A fault in Cadence's own code | 1 | 1 | 1 | The log only, and it is loud | A building reports it |
| [Settings saved while a tick waits](#settings-saved-while-a-tick-waits) | A save of the settings, a day's plan, a template or a shared chapter within the moment a tick waits | 1 | 1 | 1 | The next tick has them | The calendar reads leave the tick |
| [The Away template chosen while a tick waits](#the-away-template-chosen-while-a-tick-waits) | A save of the Away template within the moment a tick on the away lights waits | 1 | 1 | 1 | The next tick has both | The calendar reads leave the tick |
| [A change of dark or light while Home Assistant is away](#a-change-of-dark-or-light-while-home-assistant-is-away) | The light changing during an outage or a restart, and an automation that reads since when | 1 | 1 | 1 | The moment itself was not seen | A building reports it |
| ["Last ran" for a template that never took over](#last-ran-for-a-template-that-never-took-over) | A template change "from the next chapter" taken back the same day, under a default both templates share | 1 | 1 | 1 | Only that column shows it | A building reports it |
| ["For the rest of today", with an evening that ends at 09:00](#for-the-rest-of-today-with-an-evening-that-ends-at-0900) | A first chapter that waits for a sensor, and an evening before it with a set end in the morning | 1 | 1 | 1 | Cadence is back when it said it would be | A building reports it |
| ["For the rest of today" on a very first start](#for-the-rest-of-today-on-a-very-first-start) | The first seconds of a new install | 1 | 1 | 1 | From the first connection on the clock is right | A building reports it |
| [Away lights asked for while Cadence is off](#away-lights-asked-for-while-cadence-is-off) | An away period with somebody there, Cadence off, and that button | 1 | 1 | 1 | As before 0.31.0; nothing is sent while Cadence is off | "Run only when occupied" and Away are rebuilt |
| [The 0.31.0 upgrade: a storyline that was not used](#the-0310-upgrade-a-storyline-that-was-not-used) | A storyline document with a mistake of its own at the first start (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 1 | 1 | That it is not used is said at every start | No building comes from 0.30.0 or earlier any more |
| [The 0.31.0 upgrade: back to 0.30.0 and forward again](#the-0310-upgrade-back-to-0300-and-forward-again) | Going back, a choice made there, and no save of the settings (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 1 | 1 | What is ignored is gone in 0.31.0 in any case | No building comes from 0.30.0 or earlier any more |
| [The 0.31.0 upgrade: an old settings document put back](#the-0310-upgrade-an-old-settings-document-put-back) | A document put back by hand, and a second storyline (see [Upgrades and stored documents](#upgrades-and-stored-documents)) | 1 | 1 | 1 | The line only | No building comes from 0.30.0 or earlier any more |
| A card takes the answer to the same command word, sent from another screen within six seconds, for its own: the answer carries no request number. | Two screens that send the same command within six seconds | 1 | 1 | 1 | The switch checks the state as well: where that is not as it was asked for, the card shows the add-on's own sentence | A request number is added to the answer |
| The cards say "Cadence" for the first storyline whatever the site is called, unless the card has a `name`; and while the site still has the name it came with, the pages and the answers say "Cadence is off for Cadence". | A second storyline, and a card with no `name` or a site that nobody named | 1 | 1 | 1 | A `name` on the card, and one for the site, cure it | A building reports it |
| Until the pages know the storylines (the list has not come, or cannot be had), the switch's words name none on a site with more than one. | A press in the first moment of a page, or while that list fails | 1 | 1 | 1 | The answer to the press names it, and so do the words once the list is there | A building reports it |
| A card that finds the state not as it was asked for shows the add-on's own sentence: with the time in 24 hours, and possibly no longer true. | Two screens that press the opposite within the same tick | 1 | 1 | 1 | The card's own words are said only of a state that stands | A request number is added to the answer |
| A new wall tablet card with an old phone view file: the panel's column is empty while Cadence is on. The zones' rows work. | `station-cadence-tablet.js` replaced, and `station-cadence-view.js` not | 1 | 1 | 1 | The files of a release go in together, and the changelog says so | The cards are next changed |
| A double tap on the wall tablet's **Switch on** can land on the toggle that takes its place: the zone tiles show and not the day. Read, not tried. | Cadence's answer between the two taps | 1 | 1 | 1 | One more tap, or some minutes untouched, bring the day | The cards are next changed |
| A long refusal is cut after three lines on a narrow toggle of the wall tablet (whole under a pointer, and on the console). | A refusal of more than some fifty letters: a script from before `storyline`, say | 1 | 1 | 1 | A tile has no more room; "Cadence did not answer" fits | The cards are next changed |
| What a screen itself was told about the pop-up opening when Cadence goes on or off (*This screen*) is not carried over from an older card file. | A screen where that was switched on | 1 | 1 | 1 | It is kept in the browser under the old key. Off unless somebody switched it on; it has to be told again | The cards are next changed |
| For about two seconds after a very first start the status can name the wrong chapter: the clock reads UTC until Home Assistant is connected. | A first start, with no place stored | 1 | 1 | 1 | Nothing is sent, and no end is judged, before the place is known | A building reports it |
| The pages load their letters from Google Fonts: without the internet they are drawn in the browser's own. | A building, or a phone, with no internet | 1 | 1 | 1 | The looks of the page only | A building reports it |

The cases in full, in the order they were found:

### A call nobody signed, on a light that is fading
A parentless, userless call on a light Cadence is fading, from something that is neither an automation nor a script, cannot
be told from a fade step. It ends in a hold, never a restore.

### Dimmed by hand in very small steps after a Try
A door light dimmed by hand after a Try, a Test or a preview, in steps of two points or fewer per report, is not heard as a
change: each report is compared with the one before it, within the brightness tolerance.

### A timed hold announced for longer than it lasts
A "Hold for a set time" hold can announce an end time later than the next chapter, which ends it first. The announced time is
not shortened, because the next chapter's start is not always known (a chapter that starts on a condition, such as bedtime, a
sensor or the sun, may start later than its earliest time), and a hold must never outlast its minutes.

### A default that cannot be read across midnight, and comes back
A default that cannot be read across a midnight and then comes back with the same chapter id is kept as one run with the run
before it: nothing is sent again, a hold begun meanwhile stays on, and the status's start is still the old one. The look that
is on is that same default's.

### What a rule set stays on a day put back on the default
Putting a day back on the default (`reset_day`) drops its decision but keeps what that decision's rule set beside the
template (occupancy, its note): they stay on the day as the person's.

### A change to or from the default made while Cadence was stopped
The first tick after a start ends no lamp night: a change to or from the default made while Cadence was stopped leaves the
lamps left alone as they are, until the next change to or from the default, or a chapter of a later night. On a day whose
template marks a chapter after midnight, once the day's night has begun (its first chapter has started) and while a chapter
marked so is still to come, the next change to or from the default does not end it either: the lamps stay left until the
night's last chapter marked after midnight has ended.

### A lamp added to a group while a look is on
A lamp added to a lamp group while a look is on, the default's among them, is sent nothing until the next look is applied:
the look's targets, the default's "every other lamp off" included, are worked out when the look is applied.

### When the default took over, after a restart
After a restart, a default that has run across more than one midnight reads as started at 00:00 of the day it took over on:
when in that day it took over is not saved.

### A door light marked in a dry run, then changed in an outage
A door light marked by hand in a dry run has no press noted: if it is then changed during an outage after the run goes live
and before the next look, that change is not found, and the light can be switched back on once.

### A hold until a time already past, in an empty building
A hold the tick itself begins on the tick the default takes over, in an empty building that runs only when occupied, keeps a
time already past ("until 12:00") until the next chapter, as a hold begun on any chapter's start does. A hold begun between
two ticks is released by the takeover on the next tick.

### The Now page draws a waiting end up to its latest
The Now page's track works out for itself that a waiting end's `earliest` at or before the chapter's start is the next
morning, and draws a waiting end up to its latest with a mark, not a tail: it passes no earliest. (The template's slate and
the Planner no longer do: since 0.24.0 they read the row's `end_earliest`, which the app computes; only the Ends help line in
the editor still says "the next morning" of a draft time, which is help, not drawing.) A row whose end waits but has no hard
latest carries no `end_earliest`, and the pages fall back to the chapter's own earliest on its own date.

### Cards from before chapters after midnight
The dashboard cards installed today draw `carry_over` as one column from 00:00 to today's first chapter named for the running
row. On a night with a chapter marked after midnight, from the moment that chapter starts the column is under its name from
00:00, so the first hour after midnight reads as that chapter though the default (or the evening's last chapter) ran then;
the "runs until" line is true. `since` and `after_midnight` are for the card release.

### What is beneath a gap of the night, on the status
On the status, `beneath` in a gap of a night says what is running: the night's own day's default, or none when that day picks
none, though the new date picks one (nothing is beneath that night).

### A restart between a Resume and the next tick
A restart between a Resume and the next tick loses the look: the release is saved, the lights stay as they are until the next
look (see "A restart between Resume and the tick" under Holds). The same holds of Cadence switched on, or back by
itself, and a restart before the next tick connected to Home Assistant: that it is on is saved, that its look is to go out is not.
The chapter that was on stays as people left it; one that has started since comes all the same, over its own fade. Read, not tried.

### Two readings of yesterday on a night with a chapter after midnight
Reading yesterday's default for a marked row (`Today.ydflt`) can journal "default cannot be read" a tick earlier on a marked
night; and after a day with only marked rows the Planner's carry-over for the next day is None while the live tick says the
row runs from 01:00 (it is listed on its own day).

### A hold announced past the next chapter's hard start
A hold begun while the running chapter has a chapter hold of its own, with the next chapter armed and waiting for its
condition, is announced until the chapter's end even when that hold's sensor stays clear: the next chapter then starts by its
hard start, which ends the hold earlier than announced (the words only; nothing more is sent).

### A look may change just before a waiting end's latest time
A waiting end with a hard latest does not quiet the sky, as a fixed end or a next chapter armed with a hard start does: its
time is not known until it comes, so a look may change in the minutes before it.

### A change by hand after an end with no default
After an end with no default, a keypad change still begins a hold until the next chapter, as before a day's first chapter.
With the default after it, the default's own choice for a change by hand applies.

### A key left over from an end that was removed
`ended` keys of days older than yesterday are pruned only when an end or a waiting start fires (as `triggered`): a building
that tried ends and removed them keeps a harmless key in its saved record.

### Yesterday's chapter hold on a very first start
On a first tick before Home Assistant has said where the building is (the clock reads UTC), a chapter hold of yesterday's own
chapters is judged by that clock, and a release is remembered and saved, as it was before chapters could be marked after
midnight (see "The clock before Home Assistant has said where the building is"). Only chapters marked after midnight are kept
out of it.

### A door light changed by day stays left until after midnight
On a day whose template marks a chapter after midnight, the day's night begins at its first own chapter. When that chapter is
in the morning (Morning 06:00 to 09:00, Dusk 17:00, Late marked 01:00), a door light changed by hand at 10:00, under the
default after Morning, is left until the night's last chapter marked after midnight has ended (or a chapter of the next day
starts): neither the default at 09:00 nor Dusk at 17:00 takes it back, as each would with nothing marked. Guarded by
`tests/test_lamps_left.py::test_a_lamp_changed_by_day_after_the_first_chapter_stays_left_until_the_night_ends`.

### A day with only chapters after midnight
A day whose template holds only chapters marked after midnight has no first chapter for its night to begin at, and a chapter
marked so never ends a night by starting: from the end of the night before (or 00:00) nothing ends the day's night until the
default after its last such chapter. A door light changed at 10:00 or at 20:30 is left through the day and through Late,
until the default after sunrise. Guarded by
`tests/test_lamps_left.py::test_a_day_with_only_a_chapter_after_midnight_ends_its_night_only_after_it`.

### A chapter after midnight switched off in the gap before it
When a chapter marked after midnight that was still to come is switched off (or its template changed) while the night's own
default fills the gap, the new date's default takes over from the tick that finds it so, not from the moment of the change,
and that is kept in memory only: after a restart in that gap the default beneath is as for a night with nothing marked (the
same default runs on as one run, or the new date's from 00:00). Guarded by
`tests/test_lamps_left.py::test_a_tail_switched_off_in_the_gap_ends_the_night_then`.

### A light sensor's last word is believed for a while
A sensor's last word is believed for one smoothing time (`fresh` is a report within the smoothing time), before the window of
a start by light and inside it: having last said it was dark and then gone quiet, it can start the chapter when the window
opens, at the "not before" time, or about half a smoothing time after the report, on a report up to that old. A sensor that
repeats the same value is quiet to Cadence (Home Assistant moves `last_updated` only on a change). Pinned by
`tests/test_start_by_light.py::test_a_sensor_silent_for_less_than_the_smoothing_time_can_still_start_it` and
`::test_a_sensor_that_goes_quiet_in_the_stretch_is_believed_for_a_judging_time`.

### A light sensor that reports seldom
A sensor that reports less often than the smoothing time (only on a change, or every 20 minutes) is believed only within the
smoothing time after each report, so it can start a chapter by light only then; a sensor that says nothing in steady light is
not believed in between. Guarded by
`tests/test_start_by_light.py::test_a_slow_sensor_starts_it_only_within_the_smoothing_time_after_a_report`.

### A start that sets, at a light level of 0
A start that sets, with a light level of 0, can never start by light: the smoothed light is never below 0. (A rising start
with 0 starts on any light above 0.) With the smoothing time set to 0, one reading is enough: `steady` is true on the first
live reading. Guarded by `tests/test_sky.py::test_steady_with_no_smoothing_is_true_on_the_first_live_reading` and
`tests/test_start_by_light.py::test_with_smoothing_off_the_stale_time_is_the_limit`.

### A start by light is not announced
A start by light is unannounced: until it fires the row is a plain sun start, so the status's next chapter, a manual hold's
announced end and the sky's quiet time before a chapter all count from the sun time. A hold begun in the window is announced
"until" the sun time and released by the start by light when it comes. Guarded by
`tests/test_start_by_light.py::test_a_chapter_started_by_light_can_be_held_and_ended_by_a_waiting_end_with_no_earliest`.

### No start by light just after a restart
After a restart (or Home Assistant coming back) nothing starts by light for a whole smoothing time; a chapter already started
by light stays started. Guarded by `tests/test_start_by_light.py::test_a_restart_before_it_fired_waits_for_a_steady_reading`
and `::test_a_restart_after_it_fired_keeps_it_started`.

### "Outside now" on a start's panel is not live
The start editor's "Outside now" is the smoothed light read when the panel opens or the switch is turned on, not live, and it
does not say whether Cadence would believe the reading at that moment. Saving with the switch on and the number empty stores
the start with no level, as the panel says ("Give a light level. Without one this is saved as off.").

### The "not before" warning knows one day only
The "not before" warning on the start's panel is judged on the one day drawn (today in a template, the day in the Planner),
and says so with that day's sun time: a time that closes the stretch in winter may leave one in summer.

### A branch that no test reaches
The first-tick branch of "the chapter running started on this tick" in `starts._arm_light` (no previous tick) is covered by no test:
a first tick never has a steady reading, so it never decides anything.

### A booking added just before "decide by"
A booking added to today's calendar within the last 15 minutes before "decide by" can be read only after it, and then changes
nothing: the calendars are read every 15 minutes (a read at exactly the "decide by" time is already past it). Found by the
0.26.0 simulation; the 15-minute read is as before.

### Looks and music go by the calendar after the day is fixed
A look or a music choice by a condition reads the calendar and the calendar picks as they are when it is judged, also after
today's template is fixed: `Cadence: Occupied` read at 14:00 changes the look of a chapter that changes look while it runs,
though the day stays as decided. As in 0.28.0.

### A switch that also brings in a late booking
A switch in the app after "decide by" that changes which rule wins brings the day up to date with everything as it is then, a
late booking or calendar pick included. As in 0.28.0 (see "A switch that changes the winner, after something else changed").

### A switch that says what the calendar already says
After "decide by", switching a condition in the app to what the calendar already says changes nothing: a booking cancelled at
13:00, then "Group in" switched off. The switch has no effect of its own (`rules_today._judge_switch`). As in 0.28.0; choosing the
template does it, and the page says so. Guarded, for a late pick, by
`tests/test_calendar_picks.py::test_an_app_switch_to_what_a_late_pick_already_says_changes_nothing`.

### A fixed day that read a sensor says nothing of the calendar
A fixed day whose decision read a sensor says nothing of the calendar: the calendar alone cannot be held against it. Guarded
by `tests/test_day_is_fixed.py::test_nothing_is_said_of_a_decision_that_read_a_sensor`.

### A default's look by a calendar, on the third day
A template's default that runs for days with no chapter above it is dated by the day it began on. That day is no longer read
once it is before yesterday, so its look by a calendar event or a calendar pick is lost on the third day, with every calendar
answering (tried by hand). An event's was lost so in 0.28.0. As it was in 0.30.0 too.

### "Decide by" at 00:00
With "decide by" at 00:00 no rule takes a day by itself, by a calendar, a date or a sensor. A switch in the app still does
what it does after any "decide by" (`rules_today._judge_switch`), made for today or days ahead: when it changes which rule wins, the day
goes to the rule that then wins, as the day begins or on the next tick. "Group in" switched on with nothing booked gives the
day to "Group"; with a group booked already it changes no winner, and the day stays on the default. As in 0.28.0 (tried by
hand on both). The coming days still show what the rules would give; and with a rule that reads a calendar, today says on
every such day that the calendar and the rules would give something else.

### A replaced decision's looks wait for the next chapter
A replaced decision's looks wait for the new template's next chapter, while the rest of the day changes at once: the new
template's "run only when occupied" is taken on that tick, as for a template changed by hand "from the next chapter", and
what the new rule sets beside the template (occupancy, its note) is written to the day when the decision is replaced and
counts at once. Found by the 0.26.0 simulation, where no rule set anything and what changed at once was the new template's
"run only when occupied"; as ruled. Tried for its score: the old template runs only when occupied and the building is empty
and dark at 08:15, when a booking replaces the day's decision with a template that is lit whoever is there. That mode is over
at once, and no look goes out before the new template's next chapter, so whoever walks in at 08:20 has no light until then
(18:00 there). A first decision does not do this: it comes in at once ("A first decision part-way through a chapter, with the
same chapter ids").

### What was begun in a dry run goes on for real
What a storyline began in dry run and has not finished goes on for real when the dry run goes off: a music volume fade still
under way, music that waits for its delay. A lamp fade begun before the dry run was switched on goes on too, if it has not
ended. The site's own switch has always done this. Nothing is sent at the moment of switching.

### A change by hand in the last moments of a dry run
On a chapter that puts its lights back, a change at a wall control that is still being judged, or still waits to be put back
(a minute at most), when a storyline's dry run goes off is put back for real. A change made through Home Assistant that is
still being judged then (two seconds) begins its hold just after the dry run has ended, so that hold is a real one, until the
next chapter. No test guards either.

### A storyline removed during a keypad fade
A Lutron fade already handed to Home Assistant runs to its end when its storyline is removed, and the keypad button may not
light: stopping it would mean sending.

### Entities of a removed storyline stay for a while
The entities of a removed storyline stay in Home Assistant until it restarts when Home Assistant cannot be reached at the
removal, and when the storyline had no engine (one that could not be started).

### A clock put right late after a power cut
A host with no clock battery whose clock is put right more than ten minutes after Cadence started, or in more than one step,
may miss the outage or name it too short. The next chapter puts the lights right.

### A host suspended just after the start
A host suspended (a virtual machine, say) within ten minutes of Cadence's start reads as a clock put forward: the clock that
nothing puts forward stands still meanwhile. The outage is judged once more, with that time in it. That is right: Cadence was
stopped.

### A power cut of the lights alone, or a short one
A power cut of the lights alone, or one shorter than the minutes, is not recognised: door lights that come back changed are
taken for somebody's, as before 0.28.0. The minutes are those of the cut, not of the outage: nine minutes without power on a
machine where Home Assistant answers six minutes after Cadence are nine.

### Lines about lights left alone that are never said
When Cadence is stopped while it keeps back that door lights are left alone, and the next start finds that nothing sets them
right, those lines are never said; the lights are left alone all the same.

### A light that comes back in two steps after a power cut
After a power cut a door light that is first seen at one level and reports another a moment later, before the look has gone
out (hardware that comes up in steps, an integration that shows an old state first), is taken for changed by somebody, and
left alone. Once the look has gone out its check covers that.

### A second start before a light has come back
When Cadence is started again before a door light has come back after a power cut (and after the look went out), the light is
taken as found changed: that it was awaited is not saved.

### A look that goes out before the host's clock is right
When a look goes out in the minutes before a host's clock is right (a chapter that starts, or one applied by hand), the
outage is not judged again, and the door lights stay as the power cut left them, until the night ends.

### An outage while a template change waits
While a template change waits for the next chapter, nothing is sent after an outage. (One made while a chapter of yesterday's
is on, or a default that stays the day's default, leaves it as it was: its look is sent again.)

### A template change cancels a look that waits after an outage
A template change cancels a look that waits to be sent again after an outage, also for a chapter of yesterday's or a default,
which the change is not about: a booking read on the first tick after a power cut at night does it. The look that is on is
then not sent again; the next one puts the lights right. No test.

### An emptied building lit after a template change at night
After a template change at night a building that "run only when occupied" had emptied can be lit before today's first
chapter, where 0.29.0 kept it dark. It needs all of this: yesterday runs only when occupied and today does not; yesterday's
last chapter has no end and is still the one running; its look was sent, and the building emptied, before the mode ended at
00:00; and today's template is changed before its first chapter. The mode's state is gone by then, so the look counts as on.
The next change of light then sends that chapter's look for it into the dark building (only a chapter that changes look while
it runs and has another look for the new level), and so does an outage, on a storyline that sends the look again after one.
With no template change both are as in 0.29.0, which lit the building too. To be settled where "run only when occupied" is
rebuilt: a mark on the record for a look that was sent and then taken off by the mode, written as the mode ends and read by
`overlays.look_is_on`. Not `noted`, a look never sent: a Resume would then bring nothing back. No test.

### The older end, "when motion is quiet"
The older end "when motion is quiet" stays beside the end when the building is quiet, and the two overlap. It ends the
chapter at once, on the chapter's own motion sensor and its minutes, with nothing for somebody seen to bring back. A
candidate for a later release to remove.

### A look applied by hand in a quiet building
In a building that is still quiet a look applied by hand is faded out again from the next tick. Guarded by
`tests/test_quiet_end.py::test_a_look_applied_by_hand_ends_the_fade_out`.

### A fade-out that crosses midnight
A fade-out that begins before midnight goes to the old day's default, though it ends after it: the new day's then comes in at
the end, over its own fade.

### Words during a fade-out
While a chapter fades out the status goes on naming the default as next, waiting, and a carry-over whose latest time passes
during the fade says an "until" that is already past for the minutes the fade has left (`closing` has the right time).

### A template changed in a fade-out, to the same chapter
A template changed "from the next chapter" in the middle of a fade-out, to one whose chapter has the same id and no quiet
end: that chapter's look comes up on the next tick, not at the next chapter, as when an end is taken off. Guarded by
`tests/test_quiet_end.py::test_a_template_change_in_mid_fade_to_the_same_chapter_with_no_quiet_end_comes_up_at_once`.

### A template changed in a fade-out, to another chapter
A template changed "from the next chapter" in the middle of a fade-out, to one whose chapter at that hour has another id: the
lights go on to the default's look and stay there until the next chapter, also when somebody is seen. Guarded by
`tests/test_quiet_end.py::test_a_template_change_in_mid_fade_to_another_chapter_leaves_the_lights_at_the_defaults_look`.

### A look that comes back before its keypad light has gone out
A look that comes back before the keypad light of its scene has gone out goes on expecting that light to go out, until it
next does, however much later. So the first time somebody switches such a look off is taken for that and not judged, and so
is the default's keypad light coming on; the next change is judged. Older than the fade-out: any look that leaves and comes
back so quickly. Guarded by `tests/test_quiet_end.py::test_a_look_that_comes_back_within_its_grace_time`, and
`::test_a_look_whose_keypad_light_went_out_before_it_comes_back_is_judged_as_ever` for the rest.

### A restart in a fade-out, and somebody comes back
After a restart of Cadence in the middle of a fade-out, a look that comes back does not stop the fade that still runs in Home
Assistant, since Cadence no longer knows of it. As for any look after a restart; that fade lets go of each light the keypad
scene moves. Read, not tried.

### A hold begun as a fading chapter's end is taken off
A manual hold that begins on the very tick on which the end of a chapter that is fading out is found gone can be announced
until a time already past. The words only. No test.

### A quiet end among a day's added chapters
An end when the building is quiet among the chapters a day adds to its template (`extra_chapters`, which no page makes any
more) is not checked against that template's "run only when occupied". An empty building is sent nothing all the same.

### Occupancy settings that change over and back in one night
On a night with a chapter after midnight, between two days with different occupancy settings, those settings change over and
back: the default in the gap has no end, so it takes the new day's at 00:00, as in 0.29.0, and the chapter after midnight,
when it has an end, its own day's again. So with nobody there the gap of an occupied night fades off a quarter of an hour
into a vacant day, and the chapter after midnight still comes on. The reason beside "occupied" on the status changes in the
same way. Guarded by
`tests/test_carried_day.py::test_the_gap_before_a_chapter_after_midnight_goes_by_the_new_days_occupancy_settings` and
`::test_the_occupied_reason_is_the_nights_own_while_its_chapter_after_midnight_runs`.

### An away period that ends at midnight
An away period that ends at midnight asks only whether today runs only when occupied, and leaves an empty building to that
mode when it does. When an evening of yesterday's that has an end of its own, and whose day does not run only when occupied,
is then carried on, that mode is not in force yet: the evening's look comes up over its own fade and stays until it ends.
Read, not tried.

### A sensor that keeps dropping out
One sensor of a group that drops out and comes back every few minutes keeps the building from counting as quiet, since each
drop-out and each return is a change: when they come closer together than the quiet minutes no fade-out begins, and the
chapter ends at its end's latest time, which a save requires (Activity: "'Evening' ended at its latest time"). It errs
towards light. Tried by hand; no test.

### A waiting end with no latest time, into a day with no chapters
An end that waits and has no latest time, carried into a day with no chapters, stops at the next midnight all the same: only
yesterday's chapter is ever carried. Read, not tried.

### No template can do without the storyline's default
While the storyline has a default beneath every day, no template can choose to have none, nor can a day, nor the Away
template: its gaps, the time before its first chapter included, run that default. And whatever a chapter brings with it holds
then, where nothing was current before: its choice for a change by hand, a manual hold, the look sent again after an outage.

### A day with no template counts as vacant
A day with no template counts as vacant while the storyline's default runs, which that default's looks can read, and
`tomorrow` on the status stays null for such a day: the cards read null as "no template". Guarded by
`tests/test_storyline_default.py::test_a_day_with_no_template_runs_the_storylines_default_all_day` for the default.

### Somebody comes while no look can be sent
Somebody who comes on a tick that can send no look (a manual hold, Cadence switched off, a change to put back being judged, a
look waiting to be sent after an outage, a fade-out past its latest time, Home Assistant away) has not just come on the next
one: the look by motion then takes the chapter's fade. The first look after a start, a lost connection or a sensor that was
unavailable fades too, when somebody is there already. (Not when Cadence is switched on by hand: that brings the look at
once, whoever is there.) Guarded, for a manual hold, by
`tests/test_motion_look.py::test_whoever_comes_while_nothing_can_be_sent_gets_the_look_at_the_chapters_pace_when_it_can`.

### A default taken away in a gap of the night
While the night's own default fills a gap, that default is taken away and today's cannot be read: nothing is current. When
today's can be read again it takes over with a start of 00:00 on the status, not of the moment the night was found over; or,
where the night had been found over once before, of that earlier moment (`gaps.night_went` is let go of only where the ends step
runs). The status only. Found by reading; no test.

### "Re-apply" in the seconds after an end
"Re-apply current chapter" pressed in the few seconds between an end and the tick that finds it applies the default that
follows. A lamp left alone for the night then stays as it was until the next look: a look applied by hand never takes such a
lamp, and the tick, which ends the night, finds the default's look on and sends nothing. It needs a default, a lamp of a
left-alone group changed by hand that evening, and the press within `tick_seconds` (15) of the end. Tried by hand; no test.

In the seconds after a start it is the same: the look applied by hand stands in for the chapter's own entry. The chapter comes up at
once and not over its fade, Activity says "Manual apply" and no "Entering", and a lamp left alone for the night before stays so until
the next look. Read, not tried.

### A press in the seconds after midnight
A press between midnight and the first tick after it goes by the new day's template as it stands: the tick is what has the
rules decide the day. It needs a day a rule is to take, and the press within `tick_seconds` (15) of midnight. Read, not
tried.

### Settings saved while a tick waits
Settings saved while a tick waits (for the calendars before it settles what runs, for Home Assistant while it sends) count
from the next tick: another default template, another default beneath every day, the slow fades switched off. A tick goes by
the settings it began with; before 0.31.0 some of its steps read them again, and it could be half the one and half the other.
What picks the default, read when the tick settled what runs, stands for its looks too: another choice for the lamps a look
does not name counts from the next look sent, as after any save while a look is on. What is read as it is used counts at
once, in the middle of an apply too: a single option, the dry run first of all; and whether the lights left alone are set
right too after a power cut, which the lamp runner asks as it saves and says what it marks (`keeps_whose`,
`outage.may_be_set_right`, which read the minutes of **Send the look again after an outage** and the switch below them), while the
look under way goes by the answer the tick began with. It needs a save within the moment a tick waits. Guarded, for the
default template, by `tests/test_engine.py::test_settings_saved_while_a_tick_waits_count_from_the_next_tick`; the lamp
runner's question was read, not tried.

A day's plan, a template or a shared chapter saved in that moment is the same: the tick goes on with what it has read. But why the
day runs its template, tomorrow, and yesterday's default are read at its end, or when something asks, and are then the new ones; and
the light levels of **Settings → Light** reach the tracker as they are saved (`save_settings`). So one status can be
half of each, until the next. Read, not tried.

### The Away template chosen while a tick waits
The Away template is the exception to "Settings saved while a tick waits": it is read from the settings wherever it is asked
for (`away_mode.look`). One chosen or cleared while a tick on the away lights waits for the calendars counts on that tick for
what the building runs, while Away's own step went by the settings before it. The next tick has both. Read, not tried.

### The look the lights fade out to goes by the evening's sensor
The look the lights fade out to when the building is quiet is chosen with the ending chapter's motion answer; the default's
own motion sensor counts from when the default takes over. It needs a default with a look for motion and a sensor of its own,
on which somebody is seen (in the yard, say) while the end's sensor is quiet: the lights fade to the look for nobody and,
when the chapter has ended, over the default's fade to the one for motion.

### The default's look is sent twice
When the fade-out is over the default's look is sent once more, over its whole fade, and its keypad light comes on only then.
It needs no more than an end when the building is quiet, with a default beneath it that has a fade.

### Music plays on after the evening has ended
The default beneath never touches music, so an evening's music plays on after the evening has ended by quiet. It needs a
chapter that starts music, and nothing else that stops it. Tried by hand: nothing is sent to the player after the end. A
pause among the extra actions of the default's scene stops it as the fade-out begins, and is sent once more when that is
over; somebody who brings the evening back in between does not bring the music back.

### A change of dark or light while Home Assistant is away
A change of dark or light while Home Assistant is away is found by the first tick after it is back: the sky entity's `since`,
light and sun are then that tick's, not those of the moment it changed. After a restart of Cadence they are the first tick's
in any case.

### Pages looked at in one browser only
What 0.30.0 and 0.31.0 changed on the pages was looked at in headless Chrome only. Nobody has looked at them through Home
Assistant's own window, on a phone, in Safari or in Firefox. (On a second storyline: the switch of 0.31.0 was looked at, what 0.30.0
changed was not.)

### The keypad light of a look that a fade-off takes down
The fade-off of "run only when occupied" expects its keypad lights only once its fade has been asked for: the look's own
light going off before that begins a manual hold in the building that is emptying, as any look could until 0.30.0 (see "The
keypad lights move while a look is still being sent"). It needs that report to come before Home Assistant has answered. Older
than this release, and left to where that mode is rebuilt. Tried by hand; no test.

### A keypad light that is lit already when its look is sent
A keypad light of the coming look that is already lit when the look is sent counts as the look's own from before the first
call (`look_watch.expect`), so its going off during the sends is judged as a change by hand and can begin a manual hold. In the
sends of a fade-out that hold stops the fades just begun. With two keypad scenes that share lights, the first scene's call
puts out the second scene's light, or the second's call the one the first has just lit. So it was in 0.29.0. With one keypad
scene it needs something else in the look that moves that scene's lights: an extra call, or an ordinary scene. That is new in
0.30.0 where the scene's light is already lit and the look replaces another: 0.29.0 began no hold there. Where the look's
first call lit it, or the look that is on is sent again, 0.29.0 began one too. A look with one keypad scene and nothing else
that moves its lights cannot meet it. All tried by hand; no test.

### "Last ran" for a template that never took over
A template change "from the next chapter" that is taken back before the new template's first chapter starts (a condition
switched on and off again the same afternoon, say) can leave that template recorded as having run that day, though none of
its own chapters came on. It needs a default beneath that is running with its look on, or since an earlier day, and is the
default of both templates, and a tick between the two changes: a default that is on counts as its template running, so
`template_runs.note` notes the new template on the tick after the change. With a default that took over that same day 0.29.0 recorded
nothing; with one from an earlier day it did the same. A person who takes the change back by choosing the old template for
the day has that one recorded once more, at that time. Only the stored runs and "Last ran" on the Templates page show it: no
light, no line in Activity and nothing posted differs. Tried by hand on both versions; no test.

### "For the rest of today", with an end in the small hours
"Off for the rest of today" where a chapter of the night has a set end in the small hours, 01:00 say, switched off before it:
Cadence is back at 01:00, not in the morning. Nothing of the night is left to send then but what is beneath. The time is
said. Pinned by `tests/test_off_today.py::test_when_a_pause_ends`.

### "For the rest of today", with a chapter at 00:00
On a template with a chapter at 00:00, as the starter's, "for the rest of today" pressed by day ends at midnight, when that
chapter starts, and its look goes out then, in a building that somebody switched off for the day. This is the rule and not a
fault: that start is the next morning's first fixed change. The page shows "off
until 00:00", and switching Cadence off for the day did the same until 0.30.0. Pinned by
`tests/test_off_today.py::test_when_a_pause_ends`.

### "For the rest of today", with an evening that ends at 09:00
A morning whose first chapter waits for a sensor, after an evening with a set end at 09:00: switched off in the night,
Cadence is back at 09:00, as it said, though the sensor has brought that chapter earlier and the evening's end no longer
comes. Pinned by `tests/test_off_today.py::test_when_a_pause_ends`.

### "For the rest of today" on a very first start
"For the rest of today" pressed on a first start, before Home Assistant has ever said where the building is: `switch.judge`
reads the clock in UTC until then, and can end it early or name another time. Read, not tried.

### "For the rest of today", with nothing fixed in the morning
Where nothing is fixed before noon on either day, "the rest of today" is over at midnight, and an evening that is still on
then comes up at once, in the middle of the night. Read, not tried.

### "For the rest of today", then another template
Whether this day's morning has begun is asked of the day as it now is. When today's template is changed after the press to
one whose first chapter of the morning is still to come, that one ends "the rest of today", the same day. Read, not tried.

### Cadence switched on with lights on and nobody seen
Cadence on again on a day that runs only when occupied, with lights on and nobody on the sensors, sends nothing: that mode
starts afresh and holds the lights it finds on, as whenever it starts, until they fade off after the quiet time. With
somebody on the sensors the look goes out at once. What to do about it: "Re-apply current chapter" brings the look at once;
Resume does too while the chapter is the one that was on when Cadence was switched off. Walking in does not, for the hold
stays; once the lights have faded off, whoever walks in gets the look. When Cadence comes back by itself, that meets the
morning's first chapter: it is only noted, the lights of the evening before stay on, and whoever walks in before they have
faded off has them until the next chapter. The hold then names the start of the chapter that has just begun as its end
("holding until 06:46", at 06:46), though it lasts until the next one: `hold.begin` reads the next chapter of the tick
before. (0.30.0 was on again at midnight, so by the morning those lights had faded off.) Left to where that mode is rebuilt.
Tried by hand, and seen in the simulation of 0.31.0; no test.

### Music that waited when Cadence was switched off
Music that waited for its delay, or for a song to end, when Cadence was switched off counts as started: switched on again in the same
chapter, it does not start. Read, not tried; for a song, `test_handover_days.py::test_switched_off_while_it_waits`.

### What a change of music cannot tell
Each is unlikely, and puts right what it can. A playlist started as a favourite or a file (`play_playlist`) is not known to be the one
that is on, and starts again. A chapter that plays on another speaker than the one chosen is checked on the wrong one: it is started
twice, and said not to play. Somebody who pauses within seconds of a start is answered with one more start. Two storylines with music on
one speaker do not know of each other's changes. After more than 20 minutes away, music that waited is not started. A pause in the last 5
seconds of a song looks like the end of the songs, and the new playlist starts. A speaker that goes away during the wait is waited for, 10
minutes at most. Another automation that turns the speaker down and back during the 45 seconds of a fade gives back the level it found in
the middle of it: Cadence takes that for somebody's hand.

### A playlist changed from a card while its chapter is open in Cadence
The chapter's page saves the chapter whole, so saving there puts back the playlist it was opened with. Needs somebody in the editor at that
moment; the card shows what is stored, and it is changed again in seconds. The same holds of two people editing one chapter.

### A template switched after its chapter's playlist was changed
Coffee is on and is given another playlist; then today is switched to a template with Coffee at the same time. The switch starts the new
template's chapter, and leaves the music alone only when it is what plays already: now it is not, so the new playlist starts.

### A chapter that starts playlists on two players
The card lists and changes the first of them (`models.spotify_action`).

### Another playlist for music that waits already
The chapter has come on and its music waits for a song to end; the change then still is to the playlist from before. 10 minutes at most,
and the next start is right.

### A chapter that starts while the music is paused
Somebody pauses the music for a speech, and a chapter with a playlist of its own starts meanwhile: the playlist starts over them, as it
did before 0.34.0. (A pause while a change already *waits* drops the change: "A pause for a speech while music waits".) Silence alone
cannot decide it: a speaker paused the evening before is still "paused" in the morning, when the music must start. Under consideration: a
pause of the last 30 minutes keeps the new playlist quiet until somebody presses play. Not decided; it matters once a chapter in the
middle of the day has music.

### A volume fade that begins just after the switch
A volume fade whose first call Home Assistant has not answered yet when Cadence is switched off, or a manual hold begins,
starts after it. Read, not tried.

### A fade from before a restart, and the switch
After a restart of Cadence in the middle of a fade, switching it off does not stop that fade, which Home Assistant still
runs: Cadence no longer knows of it, as for a manual hold. Read, not tried.

### Away lights asked for while Cadence is off
"Go to the away lights now", asked for while Cadence is off, answers that it is going and does nothing, then or later. As
before 0.31.0, switched off for the day. Read, not tried.

### The 0.31.0 upgrade: a storyline that had nothing to go by
A storyline that had nothing to go by to drive its lights (no hours, no switch in Home Assistant, not "always") has them
driven all day since 0.31.0, from the first start. Its Activity says so (the words are in "Hours that counted for nothing"),
and nothing asks first. What it did until then the upgrade cannot know, and does not say: it was driven all the same on a
day, or by a rule or a person, that switched it on; on a day given hours of its own; on a day that runs only when occupied;
and in an away period. Every storyline made in the app started with "always" and in a dry run, so it needs an older or a
hand-made one. The line is pinned by `::test_what_a_storyline_is_told_goes_by_what_it_had`, in the test file that "An upgrade
that takes something away and says what it was" names, as are the others of that upgrade below.

### The 0.31.0 upgrade is said in Activity alone
What 0.31.0 took out is said in Activity alone, among all its other lines, and nothing on a page points at it.

### The 0.31.0 upgrade: hours that had no effect
Hours that "always" passed over are named as removed too: they had no effect, and the line reads as if they had. Pinned by
`::test_what_a_storyline_is_told_goes_by_what_it_had`.

### The 0.31.0 upgrade: a storyline that was not used
A storyline document that is not used (its own mistake, said at every start) when 0.31.0 is first started is passed over by
the upgrade. Put right later it runs, and what it still holds of what 0.31.0 takes out is ignored, and gone at its next save;
that is not said. Read, not tried.

### The 0.31.0 upgrade: back to 0.30.0 and forward again
Back on 0.30.0 and forward again, without the settings saved in between: the version is still there, so the upgrade does not
run, and what a day or a rule was given there of what 0.31.0 takes out is ignored without a word. Read, not tried.

### The 0.31.0 upgrade: an old settings document put back
A pre-upgrade settings document put back by hand, as it was stored, makes the upgrade of 0.31.0 run again. A second storyline
that was set to "always" is then told that there was nothing for it to go by: its "always" is in its own document, and was
taken out the first time. Only the line is wrong. Pinned by `::test_a_settings_file_put_back_from_before_is_upgraded_again`.

### The 0.31.0 upgrade: a storyline that was off for the day
A storyline switched off for the day under 0.30.0 is off for the rest of today from the moment of the upgrade. Pressed after
midnight and upgraded before that day's first chapter, it is over at that morning's first fixed change, where it would have
lasted to midnight. Read, not tried.

### The 0.31.0 upgrade: no place stored
With no place stored in the runtime record (Home Assistant has never said where the building is) the upgrade tells "today" by
UTC, so that a storyline switched off for the day would come on again, in an evening west of Greenwich. The date by UTC is
pinned by `::test_a_stored_value_that_makes_no_sense_stops_nothing`.

### A fault in working out tomorrow, while Cadence is off
While Cadence is off for the rest of today, a fault in its own working out of tomorrow's rows fails every tick of that
storyline: the status goes stale and it does not come back by itself; switched on by hand it does. With Cadence on it is a
warning in the log, until today's last chapter has started. Loud by choice: passed over, it would say "off until 00:00" with
nobody knowing why. That it comes out is pinned by
`tests/test_off_today.py::test_a_fault_of_the_code_is_not_taken_for_a_day_that_cannot_be_read`.

### A keypad light that lights just after a start
A keypad light that lights after the first tick of a start and before the first tick connected to Home Assistant is judged as
a press. When it is the look that was still fading in as the add-on stopped, that begins a manual hold until the next
chapter: which LEDs are expected is kept in memory only. As it was for a building that always drove. Tried by hand; no test.
(See "A change before the first tick has got through".)

### "For the rest of today", before a late first chapter
The day of the press counts as long as none of its own chapters has started. So with a first chapter at 11:00, "for the rest
of today" pressed at 10:00 is over at 11:00 the same day, an hour later. It is the rule (`ends_at` in `engine/overlays/pause.py`), and
the page shows the time: "off until 11:00". Pinned by `tests/test_off_today.py::test_when_a_pause_ends`.

### A template for tomorrow that cannot be read
Once today's last chapter has started the tick asks tomorrow what comes next. When tomorrow's template or plan cannot be
read, every tick of that storyline fails from then on until it is mended, with Cadence on or off: the look of that last
chapter does not go out, the status goes stale, and after midnight it is today that cannot be read. Older than 0.31.0. (The
switch itself does not fail on it: see "A day whose template cannot be read, while Cadence is off".) Tried by hand; no test.

### The day's music, when its chapter passed while Cadence was off
The chapter that starts the day's music begins while Cadence is off. Switched on in a later chapter, that one's look comes
up, and with no music of its own there is none, all day. The first chapter is over, so it is no longer started by hand either (0.33.0): the
music is started where it plays. With "for the rest of today" Cadence is back for the
morning's first fixed change. Seen in the simulation of 0.31.0, and tried by hand; no test.

### Nothing after the day's last chapter to skip to
A chapter can be started early only while it is one of today's own and still to come. In the day's last chapter there is none, so the
cards show no button, though tomorrow's first is next. After midnight, while last night's chapter still runs, it is today's chapters that
can be started, not one of last night's marked after midnight that is still to come: `still_to_come` reads today's rows alone. Read, and
the first half tried in `tests/test_skip_ahead.py::test_still_to_come`.

### A template picked "from the next chapter" for an empty, dark building
Today runs only when occupied and the building is empty and dark. Another template, lit whoever is there, is picked "From the
next chapter": the mode is over at once, and no look goes out before that chapter. Whoever walks in meanwhile has no light,
which the old template would have given them. The pop-up says "Lights stay as they are until then". The same as in "A
replaced decision's looks wait for the next chapter", by a person's hand. Tried by hand: picked at 08:15, dark until 18:00;
no test.

### The one sensor that sees the people drops out
An evening that ends when the building is quiet, late enough that it may, with people whom one sensor of the group alone
sees. That sensor drops out and stays out: the quiet minutes begin then ("One sensor of a group drops out"), and when they
are up the lights fade out on the people. Nothing brings the look back until another sensor sees them. With every sensor out
nothing counts as quiet, and the evening goes on to its latest time. Read, not tried.

### The end of a night is stated twice
`pause.fixed_changes` forecasts which set end of the night really comes, for the time at which "the rest of today" is over.
That is a second statement of the rule the tick goes by (`timetable._chapter_ends`, `schedule.carried_until`), and it reads the rows as
they are planned, before the chapter holds have been at them. So the two differ where a hold is still in force at midnight: Evening
at 18:30, with a set end at 02:00, holds Late (21:00) back while the lounge is on. "For the rest of today" pressed at 22:00 says
"off until 06:46", since Late should have taken over; the evening ends at 02:00, and its lights stay on until the morning, with
Cadence off. Tried by hand; no test. (A chapter that waits and never comes was the same, and is fixed: "A hard start after midnight
that never comes, and "the rest of today"".) And a change to the rule that misses one of the two would do it elsewhere.

### What a rule sets is named in five places
What a rule sets beside the template, whether the day is occupied and a note, is named one by one in five places: `rules_today._winner`,
`rules_today._as_decided`, `apply_extras` and `take_back` (`engine/day/`), and `_keep_decision` in the routes. A new one that is
missed in one of them would stay on a day that has lost the rule, or be lost by a save in the Planner. A debt of structure:
no fault is known.

### An away period that begins while Cadence is off
An away period whose first day comes while Cadence is off is not started until Cadence is switched on. Until then the Now
page shows it as a coming one ("Away from … to …"), with no **End away**. Read, not seen on the page.

### "Off until 06:46" does not say which day
The pages, the answer to the press and Activity say "off until 06:46", and no day. It can be tomorrow's: pressed at 10:00 it
is the next morning's, and pressed just after midnight, on a day with nothing fixed in its own morning, it is some 30 hours
away.

### A look applied by hand is chosen without what the tick knows
"Re-apply current chapter" picks the look as if nobody were seen, nobody were
asleep and the day were not occupied (under "run only when occupied": as if somebody were seen). `by_request.look` makes up what a look
is chosen by for itself, where the tick works it out. On an occupied day, with one look for that and one for a vacant day, Activity
says "Manual apply 'Evening' · Vacant". The next tick puts it right, over the chapter's fade, but not on a chapter that picks its look
once: that one keeps the wrong look until the next chapter. What to do about it: press the look itself. Older than 0.31.0; tried by
hand.

One function for both was written and taken back. It changes nothing in the recorded days but what a look was chosen by, which
Activity keeps with the line: motion, asleep and occupied, unknown until now, become what they are. Two recorded scenarios pin the
old values, both in `tests/data/as_always_0_30.json`, each at its one "Re-apply": `seed` at 11:00
(`tests/test_as_before.py::test_a_day_with_no_default_and_no_ends_runs_as_on_0_22`) and `outside` at 23:00 on the third day
(`tests/test_as_always.py::test_a_storyline_outside_with_a_default_beneath_it_does_what_it_did`). The looks, the lights and every other
test were as before.

### A hard start after midnight never comes
A chapter that waits, for people asleep, say, from 21:00 with a hard start at 01:00, and is not marked **After midnight**: when what it
waits for has not come by midnight, it does not start at 01:00 either, for the tick starts a chapter that waits on its own date only.
The evening before it runs on until the morning's first chapter. Older than 0.31.0: since 0.22.0 (see "A marked start, a waiting start
that is not marked, and a marked start on a change of clock"). Pinned by
`tests/test_after_midnight.py::test_an_unmarked_waiting_start_is_not`.

### The word for how Cadence stands is worked out in three places
Off, on hold, idle or running: the status entity's state has it (`publish.status_state`), the pages work it out from the status
(`stateOf`), and so does `cadence-card` where it reads the add-on's own API. The pages know no idle: on a day with nothing
scheduled their chip says "Running" where the entity and the cards say that nothing is scheduled.

### The wall tablet switches on one storyline
On a wall tablet **Switch on** stands on the toggle tile, for the storyline whose status entity that has: the first one's, unless its
`entity` names another's. Another storyline that is off beside the first one says so in the panel, with nothing to press; and a page
with the tablet card and no toggle has no **Switch on** at all. A `cadence-card` tile on the page has it for either.

### The wait before connecting again stays long
When the connection to Home Assistant is lost, or a try to connect fails, Cadence waits before it tries again: a second, then two,
four and so on, up to 30. The wait does not go back to one second after a connection that held (`HAClient._run`). So once Home
Assistant has been away for a minute, or the connection was lost some five times, every later loss costs half a minute, until Cadence
itself is started again. What came due meanwhile is done on the first tick after. Read, not tried.
