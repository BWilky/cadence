# Changelog

## 0.35.0

- **A chapter's playlist can be changed from a card.** In the phone card's or a wall tablet's menu, **Change playlist** lists what each
  chapter plays from Spotify. Press one, search for another playlist or an album, and the chapter plays it from the next time it starts.
  What is playing now plays on.
- A chapter with other music for some days has a line for each of its playlists, and today's is marked.
- Only what a chapter plays changes: its speaker, its volumes, shuffle and the days of its other music stay. A chapter that has no
  playlist gets its first one in Cadence, as before.
- For automations: a new command, `playlist`, and a new entity, `sensor.cadence_playlists`, which is there once a chapter has a playlist.
- The menu line needs the cards that go with this release, `station-cadence-view` 1.21.0 and `station-cadence-tablet` 1.7.0, and the new
  command script of their README. Install Cadence first. The cards you have go on working.

## 0.34.0

- **One playlist gives way to the next.** A chapter's music can wait for the song that is playing to end: the speaker fades down
  over its last seconds, the playlist changes, and the speaker fades back up to where it was. Lights and lamps do not wait.
- **It does nothing until you choose the speaker:** Settings → System → Connections, **Speaker that plays the music**. With none
  chosen, a chapter's music starts at once, as before. Beside it is **Fade between playlists**: 20 seconds to begin with, 0 for none.
- It waits 10 minutes at most. A chapter that should not wait has **Change the music at once** on its place in a template or a day.
- With a speaker chosen, a playlist that is playing already plays on, and a zone that is at its volume already is left alone.
- Somebody who pauses the music while it waits keeps it paused. Somebody who turns the volume during the fade keeps that volume.
- Music that does not stay on after it is started is started once more. If that fails too, the timeline says so.
- For automations: `music` of `apply` takes `now` and `after_song`, and that of `template` takes `now`.
- The question "When this song ends, or now?" needs the cards that go with this release: `cadence-card` 1.8.0 and
  `station-cadence-view` 1.19.0. Install Cadence first. The cards you have go on working.

## 0.33.0

- **A chapter can be started early, and stays on.** Lunch over sooner, dinner sooner than planned: press **Skip to …** on
  the phone card or a wall tablet, or start a chapter from the Now page or the Planner. The lights change now, or over a few
  minutes; while they fade, one more press finishes the change at once. The chapter runs until the one after it starts, and those
  it jumped over do not run that day. Until now such a chapter was gone again within seconds.
- **Back to schedule** takes it back, at once.
- Its music comes with it: its playlist and volumes, or, when it has none, what is playing is left alone.
- Only a chapter still to come can be started. Pressing one that is over used to flash its lights and start its music; it is now
  refused, with the reason.
- For automations: `apply` takes `fade_minutes` and `music: auto`, and there is a new command, `schedule`.
- The buttons need the cards that go with this release: `cadence-card` 1.7.0, `station-cadence-view` 1.18.0 and
  `station-cadence-tablet` 1.5.0. Install Cadence first. The cards you have go on working.

## 0.32.0

- **Nothing you see or set changes.** This release tidies the part of Cadence that decides what your lights do and when.
  That was one file of nearly 8,000 lines; it is now about 500, which read from top to bottom, with the rest in smaller
  files of one job each. The same chapters start at the same times, and the same looks, lamps and music go out in the
  same order. If something does behave differently after this update, that is a fault: please report it.
- There is nothing to set up, and nothing in what is stored changes. The known faults of 0.31.0 are still there; they
  come next.

## 0.31.0

- **Auto mode is gone. Cadence drives around the clock, and has one switch.** The hours, the switch in Home
  Assistant that Cadence could go by, a day's and a rule's own auto mode choice, **Force on today** and **Off
  today** are taken out, with the Auto mode tab in Settings. In their place each storyline has one switch, at the top
  of **Control** on the Now page and on the dashboard cards: Cadence on or off. With more than one storyline the
  storyline's name stands beside it, and Cadence says whose switch it was: "Cadence is off for Exterior until 06:46".
  Switching one off leaves the others as they are.
- **Switching off asks until when.** **Until I switch it back on** lasts over midnights and restarts, until somebody
  does. **For the rest of today** comes back by itself at the first set change of the next morning: the start of a
  chapter by the clock or the sun, or the set end of the night's chapter, before noon. Pressed at 22:00, or in the morning
  once a chapter has started after 00:00, that is tomorrow's. Pressed at 00:30, or at any time before the day's
  first chapter after 00:00 has started, it is that same morning's as long as a set change is still to come before noon;
  otherwise tomorrow's. The start of a chapter marked after midnight does not
  count, nor one that waits for a sensor. While it is off for the rest of today the page says until when: "Cadence is off
  until 06:46. Nothing changes by itself until then." When the next morning has no set change it is over at the coming
  midnight. So it is, pressed by day, on a template with a chapter at 00:00, which is the new day's first, as "Off today"
  was; pressed in the small hours it goes by that morning's changes there as anywhere. (*Switching Cadence off* in the
  manual has the whole rule, with examples.)
- **Off stops what is under way.** A slow fade, of the lights, the lamps or the music, stops where it is; "Off today" let
  it run on. While Cadence is off nothing is sent by itself, and a change by hand begins no hold and is not put back. Lights
  that are on stay on, all night too, in an empty building as well: whoever wants it dark switches them off. The day goes on
  in Activity, and what you press yourself still goes out.
- **Switching on gives the look back at once,** the one that is right at that moment, also when another chapter has
  started meanwhile. Before, nothing came until the next change. When Cadence comes back by itself in the morning, that
  morning's chapter comes on over its own fade. (On a day that runs only when occupied, lights that are still on with nobody
  seen are left as they are first, until their quiet time is up or the next chapter starts.)

**If your building had hours**

- **Cadence now changes chapters all night.** A chapter at 00:00 that switches the lights off was never sent on a
  building whose hours ended at 23:30; now it is, also with people still up. Look at every template for chapters that
  start outside the old hours.
- **The look that was sent when the hours began is not sent any more.** With hours from 06:00, Cadence sent the running
  chapter's look at 06:00 whatever the lights were doing. Now a look goes out when its chapter starts, and not again in the
  morning.
- **What to set up instead:** a night look as the **Default beneath every day** (Settings → General), and an evening that
  ends **when the building is quiet**; then take the night's own places out of the template. Both are in 0.30.0's
  notes below, and can be set up before this update, with auto mode on *always*.

**What the update does and says**

It takes everything of auto mode out of what is stored, once, for every storyline, and says in that storyline's Activity
what was there. A storyline that was set to *always* and had nothing else is told nothing.

- `Auto mode is gone: Cadence now drives all day. Removed here: hours on 7 days, the switch input_boolean.site_open.
  Cadence has one switch now: on, off, or off for the rest of today.`
- `These days lose their own auto mode choice and will run: 2026-12-31, 2027-01-01`
- `These rules no longer switch auto mode: Closed on Mondays`
- `Auto mode had nothing to go by here, so by itself it never switched this storyline on. Cadence now drives its lights all
  day.` This is for a storyline whose setting had nothing to go by: set to its hours with none entered, to its switch with
  none chosen, or to either with neither. If its lights should stay as they are, switch it off.

"Off today" in force at the update becomes "for the rest of today", from the moment of the update.

**For dashboards, automations and scripts**

- **Update the dashboard cards in the same sitting,** and reload every screen: `cadence-card` 1.6.0,
  `station-cadence-view` 1.17.0 and `station-cadence-tablet` 1.4.1, or later. An older card file shows auto mode as off
  whatever Cadence does.
- `sensor.cadence_status` (and each storyline's own) says `running` where it said `auto`. `hold`, `idle` and `off` are as
  they were, but `off` now means only that somebody switched Cadence off: it no longer comes every night when the hours
  end. While it is off, and only then, there is the attribute `paused`, with `since` and `until` (`null` when it does not
  come back by itself).
- The command is `switch`, with `mode` `on`, `off` or `off_today`. The command `auto` is gone and is answered "Unknown
  command 'auto'".
- Gone from `sensor.cadence_status`: `auto_active` (from `sensor.cadence_chapter` too), `auto_reason`, `auto_override`,
  `auto_mode`, `auto_source`, `auto_entity` and `auto_windows`, and `auto_now` and `auto_at` on each entry of `templates`. In
  `events`, `pause` with `off` (true or false) takes the place of `auto`.
- In a card's `popup:` on a dashboard, `auto:` is now `switch:`. The old key is refused: the tile shows an error that names
  it. Change the word on the dashboard first (an older card file ignores `switch:`), then put the new files in.
- A helper made only to tell Cadence when to drive can be deleted.

**Going back to 0.30.0.** **Put the settings saved before this update back first,** from the backup taken with it, or set
Auto mode again in 0.30.0's Settings for every storyline. Until you do, 0.30.0 loads everything and drives nothing on
ordinary days: the hours, the switch and the *always* are gone from what is stored. A storyline you had switched off is on
again there once auto mode is. Take a backup before updating.

**Fixed, and changed on the way**

- **"Re-apply current chapter" after midnight.** While yesterday's evening was still running it answered "Nothing to apply",
  and picking one of its looks started its music again and was undone a moment later. A look applied by hand now goes to
  the chapter that is running, whoever's day it is.
- **"Re-apply" in the seconds between a change and Cadence's next check** goes by what runs at that moment. It could
  apply the default beneath the day though a chapter had just started, or find nothing to apply though the default had.
- **Settings saved in the middle of a check** count from the next one, seconds later, whole. Before, one check could go
  half by the old settings and half by the new.
- A keypad light that comes on before Cadence's first check after a start, or in a storyline just added, begins no manual hold,
  as before. The reason given is "Cadence has only just started", no longer "auto mode is off".
- The second press of a double-click on a button of a pop-up no longer lands on what is beneath it, now that the pop-up
  has closed.
- On a night with the same template on both days, the page no longer marks last night's block as the running one when
  tonight's chapter after midnight was started early by hand.

## 0.30.0

- **Whoever walks in has light at once.** A look that changes because somebody has just been seen now comes
  on at once, keypad scene and lamps, on every chapter. Before, it took the chapter's fade: with a
  Nightlight that fades over five minutes, whoever crossed the hall at night was through it before the
  light was up. It applies where a chapter has a look for motion and a motion sensor is set, for the
  chapter or for the storyline (**Settings → Sensors → Building senses**). With no motion sensor chosen you
  will see no difference. A day that runs only when occupied already lights at once for whoever walks in.
  Every other change of look still takes the chapter's fade: when nobody is seen any more, when it gets
  dark outside while people are there, or when a chapter comes on. Somebody who is there already when
  Cadence starts, or who came while a manual hold was on or auto mode was off, gets the look over the fade.
- **New to set up: an evening that lasts as long as people stay.** A chapter in a template has a new choice
  under **Ends**: **Ends when the building is quiet**. You give it a sensor or a sensor group, for how many
  minutes nobody must have been seen (15 to begin with), a time before which it does not end (21:00) and one
  at which it ends whatever the sensor says (04:00). Once it has been quiet for that long the lights fade
  out to the default beneath the day, over the default's own fade. Somebody seen during that fade brings the
  look straight back, as often as it happens; when the fade is over the chapter has ended. The Now page
  says "Quiet: fading out until 22:05.", and Activity says each step and who was seen. A light changed by
  hand during the fade stays as it was set, and goes with the rest at the end. A manual hold ends when the
  fade begins. It cannot be used on a template that runs only when occupied, which fades the lights off by
  itself.
- **New to set up: a default beneath every day.** **Settings → General → Default beneath every day** is one
  chapter, Nightlight say, that runs whenever no other does: beneath every template that picks no
  default of its own, and all day on a day with no template or no chapters. So it is chosen once, not on
  each template. It is None until you choose one, and each storyline has its own. While it is set no
  template can have none, and it fills the gaps of the Away template as well.
- **To let a night follow people,** choose Nightlight as the default beneath every day, let the evening chapter
  end when the building is quiet, and take the Nightlight places out of the template. Give Nightlight a
  look for *dark outside* and *motion* for whoever is up at night, and a motion sensor. Auto mode has to be
  on through the night: with a weekly schedule that stops at 23:30 nothing is sent after that.
- **An evening that runs on past midnight stays its own day's.** A chapter with an end is carried on until that
  end also into a day with no chapters, where it used to be cut off at midnight. And until it ends, *run only
  when occupied* and whether the day counts as occupied are those of its own day: an evening of an occupied
  day is no longer switched off a quarter of an hour into a day that runs only when occupied. The Now page
  says "From yesterday's Occupied" beside it, and until when it can run.
- **Dark or light outside, for your own automations.** `sensor.cadence_sky` says `dark` or `light` by the same
  answer the looks go by, with the light level, and the light and the sun as they were when that answer last
  changed. Every storyline has one (`sensor.cadence_<id>_sky`). It is there from the update on.

**Changed from 0.29.0, also where none of the new things is set up**

- **A motion sensor that says nothing is no longer taken at its last word.** When it has just become
  unavailable, or while Home Assistant is away, 0.29.0 could still count it as motion, or as quiet, and
  start or end a chapter by it. Now a look for motion, and a start or an end on motion, wait until the
  sensor answers, or for their latest time.
- **A visit of a moment counts in two more places.** Somebody seen between two of Cadence's checks now also counts
  under an evening still running after midnight, and on a motion sensor that is the *run only when occupied*
  or the Away sensor as well.
- **Fixed: a night that ended late.** With a chapter after midnight that an earlier chapter's hold kept waiting,
  and that was over as soon as that earlier chapter ended, the night went on: a light left alone for the night
  stayed as a guest had set it, though the new day had begun. It now goes with the rest at that moment.
- **Fixed: a template changed after midnight.** When today's template was changed, by you or by a booking, while
  yesterday's evening was still running, that evening no longer followed the light outside or motion, and a light
  switched at the wall was not put back, until today's first chapter. With auto mode off at that moment its look
  and its music started again later. The evening now goes on as it was. So does the default beneath the day, at any
  hour, when it is still the day's default after the change.
- **Fixed: a manual hold that nobody began.** When a keypad light went off, or on, while a new look was still being sent, it
  could be taken for a press at the wall: Cadence held the lights and stopped the fade it had just begun.
- **The change at midnight above** reaches every chapter that already has an end and runs past midnight. On a
  night with a chapter after midnight, between an occupied day and one that runs only when occupied, the
  settings change over at midnight for the gap before that chapter and back again for the chapter itself.
- **Smaller things.** On a day with no template the pages say which default runs beneath it, where they said
  "nothing runs", and so do Activity's lines, a rule's too, and the answer when you leave today without a template
  (only with a default beneath every day). That answer also says so when an evening of yesterday's runs on first. A
  sensor group chosen for motion is named on the Now page. A message that a save was refused is no longer cut off on a phone.

**What did not change**

- A storyline in which none of the new things is set up sends, posts, says and stores what it did in
  0.29.0, but for what is named above. The update rewrites nothing that is stored, and adds one empty
  setting.
- *Run only when occupied*, Away and the older end **when motion is quiet** work as they did.
- The dashboard cards draw the day as before. While a chapter fades out they go on naming it as the one that
  runs. `sensor.cadence_status` has one new key then, `closing`, which says until when.
- A page left open from before the update keeps the new settings when it saves.
- **Not yet:** ending an evening early by hand.

**Going back to 0.29.0.** A template with an end when the building is quiet **does not load in 0.29.0**, nor
does a day with its own chapters that has one. One such template is enough to stop that storyline,
also one that no day runs: Cadence then cannot be relied on to send anything, and the Templates page and the
Planner stay empty. So before you go back give each such chapter another end, or none. Everything else loads.
The default beneath every day is ignored there, and forgotten when 0.29.0 next saves the settings.
Take a backup before updating.

## 0.29.0

- **The calendar can switch a condition.** Under **Settings → System → Conditions** each condition has
  two new fields, **Calendar words that switch it on** and **… that switch it off** (words separated by
  commas). An event titled `Cadence: Occupied`, on any calendar set up in Cadence, then switches the
  condition that has the word "Occupied" on for the dates of the event, and `Cadence: Vacant` switches it
  off. This is a **calendar pick**. A switch in the Planner wins over it, and of two picks on one day "on"
  wins; where they disagree, the Planner's day shows both and says which wins. A pick is also an event: a
  rule for any event on that calendar takes `Cadence: Vacant` for a booking, so keep picks on a calendar
  that no such rule reads, or give the rule words to look for (*Conditions* in the manual).
- **When today is decided has not changed, and a fixed day now says what it leaves out.** Today follows the
  calendar and the rules until **Rules may take today until**; after that a booking made, moved or
  cancelled does not change it. New is that Cadence tells you: when the calendar and the rules would now
  give another template, today in the Planner says "The calendar and the rules now give 'Vacant'
  (Weekdays); today stays as decided. To change today, choose a template here.", the week shows a ⚠, and
  Activity says it once.
- **A calendar that cannot be read no longer empties a booked day.** Cadence keeps what each calendar
  last said of each day, and goes by that for up to 48 hours while the calendar cannot be read. Before,
  the next day ran the default template until the calendar answered. A day that rests on it says so in
  its reason: "as last known: the calendar could not be read". It is kept in memory only, so a restart
  of Cadence forgets it, and nothing of a booking is stored for it (the title that took a day stays in
  that day's reason, as before). A day already decided keeps its decision over a restart.
- **Two ways to check the rules,** closed folds on the Templates page. **Try an event**: type a title
  and see what each rule makes of it, which template the day would run, and what a calendar pick would
  switch. **On the calendar, the coming 28 days**: the events each rule matched, and the calendar picks,
  a misspelt one ("switches nothing: no condition has this word") among them. A paused rule is listed
  too, as if it were on, so a new rule can be checked before it takes a day. Both only read.
- **A booking until midnight no longer takes the next day.** An event counts for the dates it covers on the
  building's clock, and one that ends at 00:00 does not count for the day that begins there.
- **Fixed: a day taken part-way through a chapter could leave the lights as they were.** When a rule took a
  day that no rule had, and its template had been made from the default with **Duplicate**, Cadence could
  take the chapter that is now due for the one already on, and send nothing until the next chapter: a
  building that was empty stayed dark, although the new day lights it whoever is there. The new look now
  comes up at once.

**Changed from 0.28.0**

- **While a calendar cannot be read:**
  - Rules, looks, music choices, the conditions in the Planner, the coming days and `sensor.cadence_days` go
    by what it last said, for 48 hours. In 0.28.0 all of them read "cannot tell" once the last read was 15
    minutes old: a look by a booking went back to the default look, for example, and now it stays.
  - On a day a rule already has, while the day may still change, a booking on another calendar that does
    answer, and a condition switched in the Planner, count at once. In 0.28.0 they waited while a rule
    above them read the calendar that was out. Rules saved changed count too, also while no calendar
    answers.
  - A **Reset** of today judges the day on what the calendars last said, where it gave the default.
- **A day that nobody could judge while it was open,** because the calendar, Home Assistant or Cadence
  itself was away the whole time, is judged once when Home Assistant is back, by the calendar and dates.
  In 0.28.0 it stayed on the default. This is for a storyline with a rule that reads the calendar.
- **A day no rule took stays on the default after midnight.** In 0.28.0 its rules were judged again once
  it was yesterday, so a night still running could change to another template after midnight, for a
  booking made in the afternoon, say. Now that night runs on as it was, and the Planner shows the past
  day as "default". The same goes for a storyline's first day when it was added after **Rules may take
  today until**, and, where no rule reads a calendar, for a day that Cadence was stopped through until
  then. With that time at 00:00 no rule takes a day by itself (only when a condition is switched in the
  Planner), so nights no longer change to a rule's template after midnight there either.
- **Activity names a calendar that is out while others answer:** `The calendar "calendar.north_hall" could
  not be read`, once, and `… is being read again` when it is back. In 0.28.0 only a failure of them all
  was said. Only a storyline that uses a calendar says it.
- **A storyline in which nothing reads a calendar** (no rule, no look and no music choice) sends, posts,
  says and answers what 0.28.0 did, but for three things above: the fault put right, a past day no rule
  took, and an event until midnight, which the Planner no longer lists on the next day. One where only a
  look or a music choice reads a calendar has the 48 hours for those as well, and the new lines in
  Activity. Each condition is stored with two more lists, empty, once the settings are saved.
- **A Settings page left open from before the update** keeps the calendar words when it saves.
- **Going back to 0.28.0.** Everything loads. 0.28.0 does not know the calendar words: `Cadence:
  Occupied` is an event like any other there. It forgets the words when it next saves the settings (from
  any page: a rule moved is enough), so write them down first, and type them again when you come back to
  0.29.0. Today, when a calendar pick had taken it and it may still change, goes back to its rules as soon
  as 0.28.0 runs and has read the calendars: the lights follow from the next chapter, or at once when no
  chapter is left to start today. A day that is fixed stays as it is. The note on a fixed day, the words
  "as last known" and what the calendars last said are not there.

## 0.28.0

- **A light somebody switches on can stay on.** A chapter that is set to **Put them back** has a new
  switch, **Leave on a light that somebody switches on** (on the chapter's page, **Motion &
  behaviour**). With it on, a lamp the chapter has off that somebody switches on at its own switch is
  not put out again ten seconds later: it stays on until the next look or the next chapter, or until
  somebody switches it off. Activity says "Chandelier switched on by hand: left on", and it does not
  count toward the put-back limits. Everything else is put back as before: a lamp the chapter has on,
  however it was changed, and a keypad scene. It is off in every chapter until you set it.
- **Door lights set right after a power cut.** Under **Settings → General → Behaviour**, below **Send
  the look again after an outage**, is a new switch: **And set right the lights that are left alone**.
  The lamps of a group that is left alone once changed by hand come back from a power cut at whatever
  their hardware decides, and Cadence took that for somebody's doing and left them so until the night
  ended. With the switch on, when Cadence itself was stopped for longer than the minutes above, those
  marks are forgotten, the ones from before the cut too, and these lamps get the look with the others,
  also one that comes back only later that night. What somebody changes once Cadence has seen the
  light again is left alone. Activity says "Back after 42 minutes: the lights left alone are set right too". A lost
  connection to Home Assistant does none of this, nor does a short restart of Cadence, however long
  Home Assistant then takes to answer. It is off in every storyline until you set it,
  and is greyed while the minutes are empty.
- **With both switches off everything is as in 0.27.0.** A Chapters or Settings page left open from
  before the update keeps them as they are when it saves.
- **Smaller things.** An away period can no longer be reported as ended early by a press on the page of
  a storyline that was being removed in that same moment.
- **Going back to 0.27.0.** Everything loads. 0.27.0 does not know the two switches: a chapter puts out
  again what somebody switches on, and lights left alone stay as a power cut left them. It forgets each
  switch when it next saves that chapter or the settings, so look at them again when you come back to
  0.28.0. A lamp that was left on when you went back stays on until the next look.

## 0.27.0

- **Storylines in the app.** A building can have more than one storyline: a set of lights with its
  own day, running beside the others. "Exterior" beside the rooms inside, say, with its own
  templates, chapters, scenes, lamps, rules, planned days and auto mode. **Settings → System** ends
  with a new section, **Storylines**: type a name, press **Add storyline**, and it runs at once, with
  no restart. Until now a second storyline could only be written into Cadence's storage by hand. A
  building that adds none sees this section, and the outage line under **General** (below), and
  carries on as it was.
- **A new storyline starts empty, and in a dry run of its own.** Its **Dry run** switch is on its row
  in the list: Cadence logs what it would do and sends nothing for that storyline, while the others
  run for real. Switching it off asks "Go live?" first and sends nothing at that moment: its lights
  follow from its next chapter, or from **Re-apply current chapter** on its Now page. A manual hold
  begun in that dry run ends with it. The manual has the steps for taking lights over from another
  automation (*Adding one, and its dry run*). The whole site's dry run and the add-on's still stop
  everything. A new storyline's auto mode is set to always, so it runs as soon as it has a day to run.
- **A picker for the storyline shown.** With more than one, a picker under the title (at the top of
  the screen on a phone) chooses whose pages you see. The choice is in the page's address, so the
  back button, a link and two open tabs each keep their own. Changing it asks about unsaved edits
  first and then loads the page afresh. In Settings each part then says whose it is: **Whole site**,
  or the storyline's name. Activity shows the storyline's own lines; its **Whole site** switch shows
  everyone's, each with the name of its storyline.
- **Names, colours, removing.** A storyline's name is changed in its row, and its colour is the dot
  in the picker. The first storyline's name is the site's name, as before. **Remove** says first what
  goes with it (its templates, chapters, scenes, lamp groups, lamp scenes and planned days) and must
  be pressed twice. Its lights stay as they are, its entities are taken out of Home Assistant, and
  Activity keeps its lines. The first storyline cannot be removed.
- **Send the look again after an outage.** A new line under **Settings → General → Behaviour**. After
  a power cut the lights come back as their own hardware decides, not as the chapter has them. If
  Cadence was stopped, or cut off from Home Assistant, for longer than the minutes you give, it sends
  the running chapter's look again when it is back, and Activity says "Back after 42 minutes:
  'Evening' · Dark". It goes out over the chapter's own fade, or over what is left of that fade when
  it was still under way, and the music is left as it is. It waits up to five minutes for Home
  Assistant to load the keypads. On a machine that starts with an old time after a power cut, it asks
  again once the clock is right. Nothing is sent under a manual hold, with auto mode off, or into an
  empty building on a day that runs only when occupied. A lamp of a left-alone group that somebody
  has changed is not touched. Empty is off. It is off in the first storyline, so nothing changes
  there until you set it, and 10 minutes in a new one.
- **Away covers the storylines set up for it.** Away periods are the whole site's. Each storyline has
  its own Away set-up (template, sensor, quiet times): one that has an Away template runs it during a
  period, and one that has none runs as usual. A period can be added from any storyline's page once
  one of them is set up; ending it ends it for all; **Away lights now** acts on every storyline where
  somebody is in. That a period was added, removed or ended is said in the first storyline's Activity.
- **In Home Assistant** a storyline has three entities of its own, `sensor.cadence_<id>_status`,
  `sensor.cadence_<id>_chapter` and `sensor.cadence_<id>_days`, where the id is made from the name it
  was added with ("Car park" is `car_park`) and never changes. The `cadence_command` event takes a
  `storyline` field with that id; without it a command is for the first storyline, as before. The
  dashboard cards still show the first storyline only.
- **A site with one storyline** sends, posts, says and answers what 0.26.0 did, but for one line of
  Activity in a dry run: a lamp changed by hand reads "(Cadence would have it off, it reports on)", no
  longer "(Cadence sent off, it reports on)", as nothing was sent. Its settings gain one key, empty,
  for the new outage line.
- **A site that already had a second storyline,** written in by hand, finds it in the list and runs
  as before: it is not in a dry run and does not send its look again after an outage. One difference:
  with no Away template it no longer warns during a period that Away is not set up for it. It simply
  runs its day.
- **Smaller things.** Saving a scene, a template or a lamp under an id that another storyline has is
  still refused, and the message now gives that storyline's name in place of its id. The starter
  set-ups are offered in the first storyline only, and **Replace** no longer changes the site's name.
  A Settings page left open from before the update keeps the outage setting when it saves.
- **Going back to 0.26.0.** A storyline that is in a dry run of its own **would go live**: 0.26.0
  does not know that switch. Before you go back, remove such a storyline, or put the whole site in
  dry run (**Settings → General → Safety**) and leave it there. Everything else loads as it is,
  storylines included, though 0.26.0 has no page for them. It does not send a look again after an
  outage, and forgets that setting when it next saves the settings. Take a backup before updating.

## 0.26.0

- **Conditions you name once.** **Settings → System** has a new list, **Conditions**: "A condition you
  name once and use wherever Cadence chooses: a kind of day such as Group in, Wedding or Christmas."
  Each has a **Name**, a **Description**, and either conditions that must all hold (anything a rule can
  test: a calendar event, a day of the week, a date range, a sensor on or off, a number above or below;
  never another named condition) or **By hand only**, which holds only on the dates it is switched on in
  the Planner. The list starts empty, so nothing changes until you add one. A condition with no
  conditions that is not by hand only cannot be saved ("No conditions yet: add one, or make it by hand
  only."). Renaming one keeps every place it is used. The conditions are the whole site's: every
  storyline sees the same list.
- **Four ways to tell a kind of day.** Any event on a calendar that day (a **Calendar event** condition
  with no words: "empty = any event"); an event whose title contains words you choose ("group, retreat");
  a calendar of its own (pick only that calendar under **Calendars**); or by hand (**By hand only**).
  They can be mixed: every condition listed must hold.
- **Used in rules, looks and music choices.** A rule, a chapter's look and a music choice can each use a
  condition by its name, or its opposite: "must not" in a rule, "does not hold" on a look, so a rule can
  read "summary contains camp & Group in & not Sunday service". The add buttons and the pickers list
  the conditions first, then the other kinds. On a look, **+ Condition** offers each condition with
  **holds** and **does not hold**. A condition still used cannot be removed: the save is refused and
  names every user, with its storyline when it is not the main one (`condition "Group in" is used by
  rule(s): Camp days; look(s): Breakfast: Dark`). Nor can a calendar a condition names be taken off the
  calendars list (`calendar "calendar.north_hall" is read by condition(s): Group in`).
- **Three answers: holds, does not hold, cannot tell.** A condition cannot tell when a calendar it reads
  was not answered for by Home Assistant, is unavailable or unknown, or has not been read in the last 15
  minutes, or when a sensor inside it is unavailable or unknown. While Home Assistant is not connected,
  the rules that decide a day count every calendar as cannot tell. One that reads
  several calendars holds as soon as one that was read has a matching event, and does not hold only
  when every one was read. The opposite of "cannot tell" is "cannot tell". What it does:
  - In a rule, a rule that cannot tell neither takes the day nor gives way. While a rule above the one
    that would take the day cannot tell, the day's decision waits: one already made stays, and with none
    the day runs the default template until it can be told.
  - On a look, the look is passed over (the next look, or the default look, comes on). A chapter that
    changes look while it runs takes it once it can be told; a chapter that picks its look once at its
    start keeps the look it picked. A look is judged for its chapter's own day, so a chapter carried
    past midnight judges the day it belongs to.
  - A music choice is judged once, when the chapter comes on, as before: one that cannot tell is passed
    over (the chapter's own music plays) and is not tried again during the chapter.
  - A condition with a sensor in it can only be told on the day; one made of calendars, dates and days
    of the week can be told for days ahead.
- **Switched on or off by hand for a date.** In the Planner, each condition has **On for this day**,
  **Off for this day** and **From its own rules**. A switch is for the whole site, every storyline, and
  overrides the whole condition, sensors included. It can be made for any day ahead and up to seven days
  back, and past dates are forgotten after a week. For today, each storyline whose rules use the
  condition looks at its day again on its next tick, also after **Rules may take today until**,
  because a person did it: the template changes only when the switch changes which rule takes the day,
  from the new template's next chapter, or at once when it has none left to start today. A switch that
  changes no winner changes nothing else either: it cannot let in a booking made after that time. A day
  whose template was chosen by hand is never touched; **Back to automatic** then takes the switch into
  account. Activity says `Group in: switched on by hand for Dec 25` (or `switched off by hand`, `back
  to its own rules`). Automations can do the same with the new `condition` command, fired as the
  `cadence_command` event (`name`, exactly, or `id`; `date`; `value` `on`, `off` or `auto`).
- **What the Planner shows.** A day's pane has a **Conditions** section after **Template for this
  day**: each condition with **holds**, **does not hold** or **cannot tell**, why ("calendar: Group
  visit", "switched on by hand", "not switched on", "it reads a sensor, so it can only be told on the
  day", or the calendar that could not be read), and the switch (a past day shows no switch). The week's
  day heads carry a small ring when something is switched by hand for the date, and their tooltip says
  what. While a day's decision may still change, the pane says "May still change until 12:00." under
  the templates. `sensor.cadence_days` entries carry `holds`, the names of the conditions that hold that
  day, only on a day where one does; it is the first thing cut when the attributes grow too large. A
  site with no condition sees none of this: only the empty list in Settings.
- **The two changes for a site with rules and no condition.**
  - **A day decided from calendars and dates alone follows the calendar until "Rules may take today
    until".** A decision made with no sensor in the rule that took the day, nor in any rule above it, is
    looked at again each time the calendars are read, until that time. If another rule now takes the
    day, or none does, the decision is replaced: what the old rule set beside the template (occupied,
    auto mode, its note) is taken back where the day still holds it, the new rule's is applied, and
    Activity says what changed and why (`2026-12-24: now 'Standard day' (Booked), was 'Vacant'
    (Weekdays): calendar: Group visit, from the next chapter`). A booking added at 10:00 for today, with
    the time at 12:00, changes the day; the same booking at 13:00 does not. A day planned by hand, and a
    decision that read a sensor, stay as they are.
  - **A calendar that cannot be read is "cannot tell", not "no event".** Before, a calendar Home
    Assistant did not answer for read as an empty day, so a rule such as "nothing booked" took the day as
    vacant on no evidence. Now such a rule cannot tell, and while a rule above the one that would take the
    day cannot tell, the decision waits (one already made stays). In the Planner such a rule shows
    under "May still become", with why it cannot be told yet ("some rules cannot be told yet (calendar
    not loaded)"); a rule that waits only for a sensor still reads "sensor rules are checked on the day".
- **Other things a site with rules will notice.**
  - A replaced decision's template comes in from its next chapter today, or at once when it has no
    chapter left to start today, rather than waiting for a chapter that will not come today.
  - A rule edited before "Rules may take today until" applies today to a day decided from calendars and
    dates, as do conditions or calendars saved changed. Before, a decision once made stayed whatever was
    edited. This includes the rule that took the day: when its template, or what it sets beside the
    template, is edited before that time, the day is changed to match, with one line in Activity.
  - A Planner day pane opened before a decision was replaced cannot put the old decision back when it
    saves: the day's decision is Cadence's. What a person changed on that page (occupied, auto mode, the
    notes) still saves.
  - A first decision waits until Cadence knows where the building is (after a first start, until Home
    Assistant first answers), so it is never made on the wrong clock. It still does not need the
    connection: a date rule takes the day at 00:00 during an outage, while a calendar rule above it
    holds the day.
  - A calendar that did not answer is asked for again once a minute while a condition reads it, not
    after 15 minutes, so a rule waiting on it is decided within a minute of the calendar answering.
  - A calendar call that keeps failing is now warned about once per outage, not on every tick: a
    storyline with a calendar condition says `The calendars could not be read: <reason>` once, and `The
    calendars are being read again` when they are; a storyline with none says the old line each time, as
    before.
- **A music choice that reads a calendar, on any site.** A music choice on a calendar event (as 0.25.0
  allowed) now follows the three answers too. When a calendar it reads has not answered, the choice
  cannot tell and is passed over, so the next choice that holds plays, or the chapter's own music;
  before, the day read as having no event, so a choice such as "not on the calendar" was chosen. While
  that calendar stays unanswered, Cadence asks for the calendars again once a minute. Once such a choice
  has been judged, a calendar call that keeps failing is warned about once per outage (`The calendars
  could not be read: <reason>`, then `The calendars are being read again`), not on every tick. This
  holds until the add-on restarts, even if the choice is removed.
- **A site with a calendar, no rule and no music choice that reads a calendar** sends, posts and says the
  same as before. The one difference: after an outage during which the Planner was opened, the first
  calendar read comes on the first tick back, where it could wait up to 15 minutes before.
- **A site with neither a rule nor a condition, and no music choice that reads a calendar,** behaves
  exactly as 0.25.0: the same is sent to Home Assistant, posted, saved and said, byte for byte.
- **Fixed on the pages (from 0.25.0).** After midnight, a chapter after midnight that may start by light
  and has not started yet keeps "or sooner" and its stretch in last night's column of the Planner. The
  Planner and a template's slate write a start by light's time cut to the minute, as the Now page does
  (a sun time of 15:43:40 read 15:44 there and 15:43 on the Now page).
- **A page left open from before the update** keeps what this version stores when it saves: a Settings
  save that does not mention the conditions keeps the list, and a chapter, template or day saved from
  such a page keeps each look's conditions.
- **Going back to 0.25.0.** A site that has used a condition in a rule, a look or a music choice must
  take it out first: 0.25.0 cannot read such a rule and will not start with one stored. It cannot read a
  template or a day whose chapter has a music choice using one either: every tick fails while that
  template runs, and nothing is sent. A look's conditions it ignores, so the look is chosen by the rest
  of what it asks for, and one that asked only for conditions counts as a look with no condition; a
  chapter saved while on 0.25.0 loses them. A site
  that never made a condition can go back freely. 0.25.0 ignores the list of conditions and the new
  marks on a day's decision, and drops them when it next saves the settings or that day; what is
  switched by hand it neither reads nor removes. Take a backup before updating.

## 0.25.0

- **A start by the sun can begin sooner, by light.** On a chapter that starts by the sun (sunset, dusk,
  sunrise, dawn or a sun angle), the start's panel has a new switch, **Or sooner by light**. Switch it
  on and give a number of lux: a start that sets (sunset, dusk, an angle on the way down) begins sooner
  when the outside light **falls below** the number, and one that rises (sunrise, dawn, an angle on the
  way up) when it **rises above** it. An overcast afternoon then brings the evening chapter on when the
  room needs it, and a clear one leaves it at the sun time, as always. The sun time is still the latest
  the chapter starts. It never starts more than three hours before the sun time (fixed, not a
  setting), and an optional **not before** time on the same panel keeps it later still: the chapter can
  start by light from the later of the two until the sun time. A **not before** time at or after the
  sun time leaves it no time at all, and the panel warns: "With this "not before" time it would not
  start by light today (the sun time is 19:43)." (In the Planner: "… on this day".) It is judged on
  that one day's sun time, which moves with the seasons, so a time that closes the stretch in winter
  may leave one in summer. Only a start by the sun can have a light level: never a clock time, a start
  that waits, or an end. A save that puts a light level on any other kind of start, gives a level below
  0, or gives a **not before** that is not a time is refused, naming the chapter.
- **When the light sensor is believed.** A start by light reads the light sensor chosen under
  **Settings → Light levels**, the one every storyline reads, and the smoothed light (the middle value
  of the readings over the judging time, **Judge the reading over**, 15 minutes to begin with), so a
  passing cloud is not enough. It trusts the sensor only when both are true: the sensor has been live on
  every reading for a whole judging time (since Cadence started, since Home Assistant came back, or
  since the sensor last dropped out), and it has reported within the last judging time (within **Stale
  after** when the judging time is 0, and never longer ago than that). With no light sensor set, a
  sensor that last reported more than a judging time ago, Home Assistant not connected, or the
  building's place not yet known, nothing starts by light and the chapter starts at its sun time, as
  before. After a restart a chapter waits a whole judging time before it can start by light. Known and
  accepted: a sensor's last word is believed for one judging time. Cadence samples its last value
  again on every tick, so a sensor whose last report said dark and that then goes quiet can still start
  the chapter within a judging time of that report: when the stretch opens, at the **not before** time,
  or about half a judging time after the report (bright every minute, one report of 5 lx at 17:00, then
  nothing: the chapter starts by light at 17:07). Home Assistant counts a report only when the value
  changes, so a sensor that repeats the same number is quiet to Cadence, and one that reports less often
  than the judging time can start a chapter by light only within a judging time after each report. A
  start that sets with a level of 0 never starts by light, since the light is never below 0; and with
  the judging time set to 0 a single reading is enough.
- **Only when it is next.** A chapter does not start by light while another chapter is still to come
  before its sun time, today's or last night's that will still run after midnight, so a start by light
  never jumps over a chapter you placed before it. Nor does it on the tick that another chapter starts
  or is released from a hold, nor while an earlier chapter's hold keeps it waiting, nor while its own
  end is already due. It then starts by light on a later tick if the light still says so, or at its sun
  time.
- **Remembered and said.** A chapter that started by light is remembered as a start that waits is: a
  restart keeps it started and sends nothing again. Activity says `'<chapter>' started by light: 35 lx
  (the sun time was 17:29)`, before the usual "Entering …" line; the number is the smoothed light. The
  day's journal gives the chapter event `by: "light"`. With auto mode off it is recorded and said, with
  nothing sent, as a start that waits is, and the look comes up once when auto mode returns.
- **Ends and holds.** An end is read against the chapter's sun time, whatever moment it started by
  light, so a template means the same on a dark day as on a clear one: an end at 19:00 on a chapter
  whose sun time is 19:43 is the next day's on both. A chapter hold's "until" time on such a chapter is
  read the same way. A manual hold begun before a start by light is announced until the sun time, and
  ends when the chapter starts by light.
- **What the pages and cards show.** Until it starts, the Now page, the status, the cards, the Planner
  and tomorrow show the sun time, with "or sooner" beside it in the app, and the app draws the stretch
  from when it may begin up to the sun time, hatched, as it does for a start that waits. A day already
  past draws neither. Once the chapter has started by light, today shows the time it started: the Now
  page says "Started 15:37 · by light", and the block's tooltip says "started by light; the sun time
  was 17:29". On the start's panel, **Outside now: 1,240 lx** shows the smoothed light, and a line says
  when there is no light sensor set (**Settings, Light levels**) or the sky has no live reading at all
  (the sensor quiet past **Stale after**, or unavailable).
  The two Home Assistant sensors Cadence posts gain a key, `light_from` (when the stretch opens), only
  on a chapter that has a light level; it is the first thing left out when the attributes are too
  large. Nothing else is posted. The app has a new answer, `GET /api/sky/reading`, for the panel.
- **A template with no start by light sees nothing new.** It sends the same to Home Assistant, keeps
  the same record, shows the same on the pages and cards and posts the same, byte for byte, through a
  whole day, midnight, a restart and a manual hold, apart from the one fix below. The update converts
  nothing: no template or day is changed. A template or a day saved from the new pages stores every
  start (and end) with both keys, the light level and **not before**, empty where unused. A page left
  open from before the update does not mention them when it saves: such a save keeps the stored light
  level while the start is still a start by the sun and is never refused for it.
- **Fixed (a fault of 0.24.0).** On a template that has both a start marked **after midnight** and a
  chapter that holds on a sensor, a chapter of last night that the hold kept waiting past midnight, and
  that was released after midnight, was entered again on every tick: its look was sent again and again,
  and a manual hold begun under it was dropped each time; a door light left alone was also sent again on
  every tick. It is now entered once, dated by the night it belongs to, and a restart does not enter it
  again. A template that has not both cannot meet this.
- **Going back to 0.24.0 keeps running.** 0.24.0 ignores the light level, so the chapter starts at its
  sun time. Stored starts carry the two settings (the light level and **not before**), which 0.24.0
  ignores; a template or a day saved while on 0.24.0 loses them. The fault above comes back. Going back
  while a chapter that started by light is running makes 0.24.0 read it as not yet started: the chapter
  before it comes back, its look sent once, until the sun time. Take a backup before updating.

## 0.24.0

- **Resume puts the look back.** When someone presses **Resume automation now** on the Now page, or
  Resume on a dashboard card, the running chapter's look is now put back at once, as **Re-apply current
  chapter** does. Until now Resume only ended the hold and sent nothing: a light switched off by hand
  stayed off until the next chapter. This is the one change that every building sees, whether or not it
  uses anything else in this version. An automation or a script that sends the `resume` or `release`
  command now puts the look back too. A hold for a set time that runs out still fades back over the
  chapter's own fade, as before. The music is not started again, and a lamp that is left alone stays
  left alone. Activity says `Resumed: back to '<chapter>' · <look>`, after the line "Manual hold
  released from …", which is as it was. Pressing Resume again does nothing: no hold is on. Resume sends
  nothing while auto mode is off, into an empty building on a day that runs only when occupied, in a dry
  run (Activity says what it would send), when no chapter is running, when the chapter's look was never
  sent (it was only noted, as in an empty building), or while a template change waits for the next
  chapter; in each case the hold still ends, and the look is not tried again later. If Resume is
  pressed just as the next chapter starts, only the new chapter's look is sent, over its own fade. If
  Home Assistant is not connected at the press, the look goes out once it is connected again, unless the
  chapter has changed by then. A restart in the moment between the press and the look loses the look;
  the lights then stay as Resume found them, as before this version. Every other way a hold ends is as
  it was.
- **A start can be marked "after midnight".** A chapter that should come on in the small hours, such as
  a Nightlight at 01:00, can now start on the next calendar day and still belong to the day it is on.
  On a start's panel, a switch, **After midnight, as the end of this day's night**, appears where it can
  be used. The chapter runs until the next day's first chapter of its own starts. If both start at
  00:00, the new day's wins. A chapter marked to start at or after that first chapter would never run,
  and the template's page and the Planner's day say so under **Starts**: "This starts after the next
  day's first chapter (`<name>`, `<time>`), so it would never run." The marked chapter's clock time, or
  the **or earlier, from** time of its start that waits, is compared with the next day's first chapter
  of its own; a start by the sun is not compared, as the page cannot know the sun's time. On a
  template's page the next day is the template itself, its own chapters taken the same way; in the
  Planner's day it is the next day at the times the Planner shows for it, and nothing is said while that
  day is not loaded. A marked chapter with no end on a day whose next
  day has no chapter of its own is warned of too ("This has no end, and the day has no chapter of its
  own to stop it, so it would not be carried into the night."), and drawn dimmed. A start that waits
  (asleep, motion or a sensor) and is not marked is not reached after midnight, as before.
- **Which starts can be marked.** A clock time from 00:00 to 11:59; a start by the sun that rises
  (sunrise, dawn, or a sun angle on the way up); and a start that waits (asleep, motion or a sensor)
  whose **Hard start at** and **or earlier, from** times are both set, both before noon, the hard start
  after the earlier time. Anything else is refused when you save, with the reason. Moving a marked start past noon on
  the pages takes the mark off.
- **The night.** A day's night begins at that day's first chapter of its own. From then, while a chapter
  marked after midnight is still to come, a gap that the default fills does not end the night (the
  default there is the day's own, or nothing when that day picks none), a later chapter of the same day
  starting under it does not end it, and a chapter after midnight starting never ends it. So a lamp in
  a group that is left alone, which a guest switched off at 20:30, stays as they left it through an
  evening that ends at 23:00, a Nightlight at 01:00 and on to sunrise. When the night's last chapter has
  ended, the new day's default takes over and ends the night, and the lamps are sent the look again.
  Before the day's first chapter everything is as in 0.23.0. Two cases are known and accepted: a
  template whose first chapter is in the morning keeps a light changed by hand at 10:00 until the night
  is over; and a day whose template has only chapters after midnight keeps changes by hand until the
  default after the last of them.
- **Ends and holds on such a chapter.** An end at or before the chapter's start is the day after its
  start. A chapter held back by an earlier one's hold starts when the hold lets go, also after midnight,
  up to the next day's first chapter of its own; a hold that lets go after that never runs it. A manual
  hold begun during one lasts until its end, and a restart at any hour comes up on the right chapter,
  dated by the day it belongs to, and sends nothing.
- **A template that marks nothing sees nothing new, except Resume.** It sends the same to Home
  Assistant, keeps the same record, shows the same on the pages and cards and posts the same to Home
  Assistant, through a whole day, the carry-over from yesterday, a restart and a manual hold. A whole
  day recorded from 0.22.0 is still kept with the tests and compared step by step. The update converts
  nothing: no template or day is changed. A template or a day saved from the new pages carries the mark
  on each start (switched off unless you switch it on), which 0.23.0 ignores. A page left open from
  before the update does not mention the mark when it saves: such a save keeps a stored mark when the
  start, as saved, can still carry one, and drops it without an error when the page moved the chapter
  to where a mark cannot apply (past noon, say). A save is never refused for a mark the page did not
  send.
- **What the pages show.** A chapter after midnight is drawn below a **Midnight** line at the foot of
  its own day, with "+1" after its time (24-hour, as the pages write times: "01:00 +1"), on the template's
  slate and in the Planner, whose columns all grow to the same height. The slate and the Planner no
  longer work out for themselves where a waiting end falls: the app tells them. On the Now page the
  carried chapter is drawn from when it began, and today's chapters after midnight appear as one quiet
  line, "After midnight". The Now page's track still has its own rule for a waiting end.
- **What the dashboard cards show until their own release.** Today's chapters after midnight are not in
  the cards' timeline: they are under a new status key, `after_midnight`, which the cards do not read
  yet, so the cards do not draw them as chapters of today. The cards draw the hours from midnight to
  today's first chapter as one column named for the chapter carried over. On a night with a chapter
  after midnight, once that chapter has started the column carries its name from 00:00, so the first
  hour after midnight is drawn with the after-midnight chapter's name although the default (or the
  evening's last chapter) ran then. The line "runs until" is true. The carry-over now also carries
  `since`, the time it began, which the card release will read. The tile's chapter name is right
  throughout. The app's own status and Planner answers carry each chapter's `day` and `tail` (whether
  its start is marked after midnight), and `end_earliest` on a chapter whose end waits for a condition
  and has both a "no sooner than" and an "at the latest" time (also for a template that marks nothing);
  what is posted to Home Assistant gains nothing for such a template.
- **Removed.** The example configuration of one particular site is no longer shipped with the add-on. A
  system that has imported it is not affected: what it imported is stored in its own database and stays,
  and nothing picks that file by name at start-up.
- **Going back to 0.23.0 keeps running.** 0.23.0 ignores the mark, so a chapter marked after midnight
  runs at the same clock time, but as a chapter of the new date (in its own date's small hours, not the
  next day's): where every day has the same template the same chapter comes on at the same time, and
  where they differ it is the new date's. Its start then ends the night for lamps that are left alone,
  as any chapter's start does in 0.23.0. Going back while such a chapter is running sends its look once
  more and releases a manual hold. A template or a day saved while on 0.23.0 loses its marks. Stored
  starts carry the new key, which 0.23.0 ignores. Resume only ends the hold again. Take a backup before
  updating.

## 0.23.0

- **A chapter can end.** On a template's page, the panel for a chapter has a new setting, **Ends**. It
  is set the ways a start is: a clock time, the sun, when the building is asleep, when motion is quiet,
  or when a sensor changes, with a "no sooner than" and an "at the latest" time for the kinds that
  wait. A chapter with no end runs until the next one starts, as it always has. If the next chapter
  starts first, the end is never used. An end at or before the chapter's own start is the next day's:
  an evening that ends at 02:00 ends the morning after. A day with its own chapters can give them
  ends too. A restart does not bring an ended chapter back. After an end with no default nothing is
  sent, and the lights stay as they are until the next chapter starts; **Re-apply current chapter**
  then answers "Nothing to apply". On a first start, before Home Assistant has said where the
  building is, no end is judged and the default does not start: that waits for the connection.
- **The default beneath the day.** A template can now pick one chapter from the list as its
  **Default beneath the day**. It runs whenever the template runs and no chapter does: before the
  day's first chapter (when nothing carries over from yesterday), and from the end of a chapter until
  the next one starts. While it runs it is the current chapter: its name is on the Now page and the
  tile, its looks follow the sky and motion as any chapter's do, and a change by hand does what the
  chapter says. Its music is not used. Going to it ends a manual hold, as a new chapter does, and it
  ends the night for lamps that are left alone, which are then sent the look again. A chapter that
  starts while the default runs begins a new night too. If the default is the same chapter on both
  sides of midnight it is one run: nothing is sent and no hold is released. A run that goes on for
  days stays one run when a chapter's look is applied by hand meanwhile: it ends no night, and lamps
  left alone stay as they were set. A day that runs
  only when occupied treats it as any other chapter. If the chosen chapter is deleted or cannot be
  read, the template runs as if it had none, and Activity says so once.
- **Lamps a look does not name.** A template with a default has a second choice, **Lamps a look does
  not name**. **Leave them as they are** is how it has always been. **Take the default's level** lays
  the chapter's look over the default's, lamp by lamp: a lamp the chapter names gets the chapter's
  level, one it does not name gets the default's, and a lamp neither names is switched off. This is
  for lamps only; a keypad scene sets all its zones. When the default itself runs, every lamp in the
  groups of that storyline is switched off unless the default's look names it, so an empty default
  is "everything off". A lamp that is left alone stays left alone under a chapter, whatever names it.
- **A template with no default and no chapter that ends sees nothing new.** It sends the same to
  Home Assistant, shows the same on the pages and cards, and keeps its record as before; a whole day
  recorded from 0.22.0 is kept with the tests and compared step by step. A template or a day saved
  after the update is stored with the two new settings, empty, which 0.22 ignores. **The update
  converts nothing**: no template, day or chapter is changed, and both new settings start empty.
- **Converting a template by hand.** For a template that has a Nightlight chapter at both ends of the
  day (late in the evening, and again early in the morning):
  1. Open the template. Under **Default beneath the day**, pick the Nightlight chapter.
  2. Open the evening chapter, the one that runs before the late Nightlight. Under **Ends**, choose
     the condition the late Nightlight's start had (for example "Ends at" the same time, or "Ends when
     the building is asleep" with the same times).
  3. Remove both Nightlight places from the template (**Remove from template** in the panel), and
     save. The chapter stays in the list: it is now the default.
  If the template must also set the lamps a look does not name, choose **Take the default's level**.
- **What a manual hold says.** When the chapter that is running will end before the next one starts,
  a hold is announced until the end ("holding until 22:00") instead of until the next chapter. When
  the end waits on a condition and may come first, it says **until the chapter ends**. A next chapter
  waiting for a sensor counts from its hard start, unless the running chapter's own hold can keep it
  waiting past that: then the end is named.
  The quiet time before a chapter ends, in which the sky does not move the lights, counts from the
  end too, when that comes first (a waiting end, whose time is not known, does not count).
- **The pages.** The slate and the Planner draw the default as a grey band beneath the day, named once,
  and a chapter's block stops at its end. An end that waits is drawn as a hold's hatched tail is,
  from its earliest to its latest time. The Now page shows the default's name with a quiet **default**
  tag, and "Next" names the default when a chapter's end comes first; after an end that waits, it is
  shown as a chapter waiting for its start: from the end's "no sooner than" time, waiting. The
  Planner carries a chapter whose end waits into the next morning no later than the end's "at the
  latest" time. Setting a template's default to **None** sets **Lamps a look does not name** back to
  leaving them as they are. A chapter's row on the Chapters page says when it is the default of a
  template, and it cannot be deleted while it is.
- **What the dashboard cards show until their own release.** The chapter name on the tile is right:
  the default's name while it runs. The timeline on the cards does not know about ends yet, so it
  draws an ended chapter until the next one starts. The status carries the new information for the
  next card release.
- **Going back to 0.22 keeps running, but loses the defaults and the ends** at the next save of a
  template or a day: 0.22 ignores what it does not know and then writes without it. Until then 0.22
  runs the chapters as if none ended. A template converted by hand (above) starts cleanly on 0.22 but
  knows neither its default nor its ends: an evening with an end runs on until the next chapter
  starts, and there is no Nightlight until its places are put back in the template.
- **Also from 0.22.0's review.** A light switched off by a guest during a lost connection to Home
  Assistant, after it had been pressed by a Try, a Test or a preview, is now noticed when the
  connection returns, in a group that is left alone. A damaged lamp group no longer fills Activity
  with one warning for each light that changes. A saved lamp group with no name or no id no longer
  confuses the check that keeps a lamp in one group.

## 0.22.0

- **Any light or switch can be a lamp.** A lamp group now takes switches as well as lights: an outdoor
  light on a plug, a fan, a pump. A switch is on or off, so a lamp scene shows **on** and **off** for it
  instead of a slider, with no tone, colour or lowest level. It is switched when a look comes, and in a
  slow fade a switch going on is switched at the start and one going off at the end. A lamp that is
  not reachable when a look is sent is switched when it comes back, as a light is.
- **A Lutron zone can be a lamp too.** The manual used to say it could not. Cadence steps it like any
  other lamp, a little at a time. If a keypad scene also sets that zone, the two will pull against each
  other: see the warning below.
- **A lamp is in one group, on the whole site.** Saving a group with a lamp that another group holds,
  in this storyline or another, is refused, and the message names that group (and its storyline, when
  it is another's). Groups that already share a lamp keep working; only a save is refused. A
  switch that is the light on a keypad button of a Cadence Scene's keypad scene cannot be a lamp: those
  switches are how Cadence reads the keypads. The message names the Cadence Scene.
- **Groups that are left alone.** A lamp group has a new switch, **Once changed by hand, leave alone
  until the night ends**. It is for lights people switch for themselves, such as a light outside a
  guest room. Once anyone changes one of these lamps, Cadence does not send it anything again that
  night: no look, no fade, no re-send, and a chapter set to **Put them back** does not put it back.
  Lamps in other groups are unchanged.
- **What counts as by hand is anything Cadence did not do**: the lamp's own switch, its maker's app, a
  dashboard, a tablet, another automation, or a lamp scene that Cadence wrote into Home Assistant
  being activated by something else. A look applied by hand in the app does not take a left-alone lamp
  back. **Try it** and the preview on the Lamps page, and **Test now** on a Cadence scene, do send to
  one, and it stays left alone. The same presses on a lamp that is not left alone do not leave it alone
  for the night: the next look takes it, as before. A lamp in a group that is left alone, pressed this
  way and then changed by someone, is left alone from then on. What it reports in the 20 seconds after a
  press, or at the level the press sent, is the press's own.
- **When a left-alone lamp is let go.** At the first chapter that starts on a later date than the one
  the lamp was changed on, the look takes it again. A lamp that whoever changed it puts back where
  Cadence had it is let go sooner, and nothing is sent to it. If the look has moved on since, it stays
  left alone: a light switched off at dusk is not switched off again, and one switched on at two in
  the morning is not switched off. A lamp the look gives no level is left alone too when it is switched
  on or off.
- **After a restart, an update or a lost connection** to Home Assistant, a left-alone lamp found
  changed is left alone. One found as it was last seen (it only missed its send) is sent its level. A
  lamp that was away when Cadence started cannot be compared, so it counts as changed, unless it comes
  back at its level. The lamps left alone, and the night, are kept through a restart. In a dry run no
  lamp is left alone for the night: a change counts as by hand until the next look, as for any lamp.
- **The Lamps page** shows a **Left alone** column in the Groups table, and a **Left alone tonight**
  chip on a lamp that is. On a day that runs only when occupied, a left-alone lamp that is on does not
  stop the building counting as dark, and the off scene and its fade leave it as it is.
- **A warning for lamps a keypad scene also sets.** The group page names any lamp that a keypad scene
  used by a Cadence Scene also sets, in this storyline or another. It is only a warning: nothing is
  refused. Without the Lutron Scene Fade integration there is no warning.
- **If you add no switch to a lamp group and mark no group "left alone", you will see nothing new.**
  Nothing stored is rewritten by the update.
- **Going back to 0.21 needs every switch taken out of your lamp groups first, or restore the backup
  made with this update.** Going back also forgets which lamps were left alone, so the next look may
  switch one back on.
- **Also fixed:** two storylines saving lamp scenes at the same moment could remove each other's
  mirrored Home Assistant scene; they now share one queue. The warning that a status is over the size
  limit names the sensor it is about. A saved scene link that cannot be read no longer stops a lamp
  group from being saved, nor does a saved group with no name. A lamp group that cannot be read still
  never stops a look: the keypad scenes go out and the look is kept.

## 0.21.0

- **What happens when the lights are changed by hand is now each chapter's choice.** On a chapter's
  page, under **When the lights are changed by hand**, pick one of four: **Hold until the next
  chapter**, **Hold for a set time**, **Carry on**, or **Put them back**. Every chapter starts on
  **Hold until the next chapter**, which is what Cadence did before, so nothing changes until you
  change a chapter's choice, apart from the clearer message below and that a change made just after a
  restart or an update is now noticed too.
- **Settings no longer has "Manual hold behaviour".** The choice is on each chapter's page instead.
  A building that held for a set time has that time moved onto each of its chapters, as **Hold for a
  set time**, at the first start; nothing it was doing changes.
- **Hold for a set time.** When the minutes are up the lights fade back to the chapter's look, over the
  chapter's own fade. The music is not started again. Nothing fades back into an empty building or
  while auto mode is off, and it is not tried again later. The hold still ends early at the next
  chapter, on Resume and so on. A hold's length is fixed when it begins: editing the chapter during a
  hold changes the next one.
- **Carry on.** The change is left and Cadence keeps running. The next look or chapter replaces it. For
  a sky or motion change to replace it before the next chapter, the chapter needs **Change look while
  the chapter runs** on.
- **Put them back.** A change made at a wall control (a keypad or dimmer; the Lutron app and the
  repeater's own timeclock count the same) is put back once the lights have been still for about ten
  seconds. A change from a tablet, a dashboard, a person in Home Assistant, an automation or a script is
  left alone and holds until the next chapter. Cadence gives up and holds after three put-backs in ten
  minutes, or ten in one chapter. On a day that runs only when occupied, that day's own off scene
  pressed at a wall keypad stands, and so does every light switched off one by one; any other off
  button is put back. Lamps are put back too. Cadence's own controls always work.
- **The message says which lights, what happened, and who or what did it.** "Hall Pots and Hall
  Pendant switched off at a wall control", "... by Sam from Home Assistant", "... by the automation
  Evening Routine". Activity then says what Cadence did: "holding until 23:00", "carrying on", "put
  back", "left as set, holding until 23:00", "could not be put back", or "keeps being changed, so
  Cadence has stopped putting it back". A lamp changed with nothing in Home Assistant behind it reads
  "by hand".
- **The Now page** shows one row under the chapter for a change that was carried on, put back or given
  up on. A hold shows on the hold card, as before, and while one is in force the row is not shown.
- **After a restart or an update**, Cadence watches the look that was on again as soon as it has
  reconnected to Home Assistant (and, if the Lutron integration is still loading, as soon as it can see
  the keypad buttons): a light switched off by hand just after it is noticed and handled by the
  chapter's choice, and on a chapter set to **Put them back** it is put back. Two things are still not
  watched until Cadence next sends a look (the next change of look, the next chapter, or **Re-apply
  current chapter**): a look that was already changed before the restart (its button on the keypad
  already out), and the old look still on while a template change waits for the next chapter.
  Another scene pressed is noticed at once.
- **"Hold until the next chapter" now also holds for a change made just after a restart or an
  update.** Before, a light switched off after Cadence started again was not noticed until Cadence
  next sent a look, and began no hold.

## 0.20.0

- **Chapters are kept once, on a new Chapters page.** Until now each template held its own chapters,
  so the same Nightlight might be written out in four templates and changed four times. Now there is
  one list of chapters, and a template **uses** them. A chapter holds its name, colour and note, its
  looks with their conditions, **Change look while the chapter runs**, its motion sensor and hold
  time, its own sky timing, its fade and its music. A template decides, for each use, how it starts,
  its hold, whether it is on, and which chapter it is. The same chapter can be used more than once
  in a template.
- **A change to a chapter reaches every template and date that uses it**, today's running day too. A
  changed look is sent the next time the look is applied, as with any change to a template.
- **There are no exceptions per template.** To make one template differ, duplicate the chapter and
  use the copy there.
- **A chapter that a template uses, or that a date uses from yesterday onward, cannot be deleted.**
  The Chapters page says what uses it. A Cadence Scene that any chapter's look uses cannot be
  deleted either, also a chapter that no template uses.
- **A template's page is a 24-hour slate.** The chapters are blocks on a day. Pick a block to change
  its start, hold and on/off in the side panel, drag a block's top edge to move a clock start, and
  add a chapter from the **Add chapter** button or by right-clicking the slate. A hold is drawn as a
  tail past the next chapter's start, up to its hard end. A start that waits for a condition is drawn
  with the span in which it may start. The time before the first chapter is greyed, as carried over
  from the day before. Chapters switched off are listed under the slate. Blocks can be reached with
  Tab and opened with Enter.
- **In the Planner, a date's own arrangement is made of chapters from the list.** You choose the
  chapters and their times for that date. Looks and music cannot be changed for one date any more;
  forcing a look for a date still can.
- **The phone's tab bar slides sideways**, as there are now eight pages.
- **The upgrade happens once, at the first start, and changes nothing the building is doing.** Every
  chapter in every template moves to the Chapters page. Chapters that are the same in everything a
  chapter holds become one. Two different chapters with the same name both stay, the later one
  renamed with its template's name in brackets (or a number). Dates from two days ago onward are
  moved the same way; older dates keep the copy they have. Look through the Chapters page afterwards:
  where two chapters are near-duplicates, point the uses at one and delete the other. The Activity
  page says what was renamed.
- **A renamed chapter shows its new name everywhere.** Where the upgrade renamed a chapter, that
  name (such as "Daytime (2)") is what `sensor.cadence_chapter` and the timeline show from then on.
  Check any automation or dashboard that matches a chapter by its name.
- **The upgrade is one way.** Version 0.19 cannot read templates saved by 0.20, so going back needs a
  backup taken before the update. Take one first.
- **Reload any open page after the update.** A page left open from before the update is refused when
  it saves a template or a date, and asks to be reloaded.

## 0.19.0

- **Switching today into a template that runs only when occupied no longer lights an empty
  building.** This changes what the `template` command did. Before, the switch counted as someone
  arriving: the new look came up even with nobody there, and the quiet time started from the switch.
  Now the sensors decide. The new look comes up as asked when the sensor sees someone, or when today
  already ran only when occupied and counted the building as in use (its quiet time not yet run out).
  Otherwise nothing is sent: a dark building stays dark until someone walks in; lights that are on stay
  as they are and fade off after the quiet time, unless the sensor sees someone first, who then gets
  the new look at once; a fade-off already under way carries on. In those cases a manual hold is not
  released, and whoever comes in gets the new template's look and its music. This holds for the
  Planner, the dashboard cards and automations alike.
- **The answer to a switch says what it did.** For *from the next chapter*, it names the new
  template's next chapter and its time. When auto mode is off, it says until when, if the schedule
  says. When nothing was sent to an empty building, it says why.
- **In the Planner, a day's template comes first.** A day's pane opens with a list of every template,
  the one the day runs marked with how it was decided. A pick saves at once, with nothing else about
  the day changed; there is no need to press **Save day**. **Back to automatic** hands a day chosen by
  hand back to the rules and the default. On a day with its own chapters, a pick asks you to press
  again, because it replaces them. The old drop-down is gone.
- **Switching today asks how**, with the phone's choices: **Now**, **Fade over N minutes** and
  **From the next chapter**, and **Keep music as is**. It warns when the template runs only when
  occupied, and when auto mode would be off under it, so the switch would change nothing yet; then it
  offers one button, **Set for today**.
- **Save day never changes the template.** It keeps the one picked. Unsaved changes to auto mode and
  the notes stay in the pane when you pick a template.
- **Refining a day sits in a fold**, **Refine this day's times and chapters**, at the foot of the
  pane: the chapters, **Customise**, **Reset** and the *Run only when occupied* switch of a day with
  its own chapters. It starts open when the day has its own chapters or was opened from a chapter.
- **One click on a day's sheet in the week opens the day.** A double-click still shows its chapters,
  and does not open the day.
- **Escape on a pop-up over a day's pane** closes the pop-up and leaves the pane open. It could close
  both.
- **A new entity, `sensor.cadence_days`**, lists the four weeks after today: each day's expected
  template, how it was decided, whether a rule may still take it, and whether it is in an away
  period. It is posted only when it changes. The phone card's *Coming days* list, which reads it,
  comes with the card's next version.
- **Each template on `sensor.cadence_status` says what a switch to it would do now**: whether it runs
  only when occupied (`occupied_only`), whether Cadence would be driving under it (`auto_now`) and,
  if not, when the schedule turns auto mode on today (`auto_at`).
- **Calendar events are kept fresh four weeks ahead**, not only for yesterday to tomorrow, so
  calendar rules can decide the coming days.
- The activity log says whether a template change came from the app or from Home Assistant.
- In the Planner, **Customise**, **Reset** and the occupancy buttons wait while a template pick is on
  its way. The switch pop-up says that, into a template that runs only when occupied, lights that are
  on fade off after the quiet time if nobody is seen; and that, out of one while auto mode is off,
  lights that are on stay on.

## 0.18.1

- **Saving, pausing, resuming, moving or deleting a rule no longer undoes rule changes made on
  another device.** Before, a Templates page that had been open for a while put back its own older
  list of rules: a rule added elsewhere was dropped, and an edit made elsewhere was reverted. Each
  action now changes only its own rule, in the list as it is stored.
- **Pause, Resume and Move on a rule that was deleted elsewhere** say that the rule no longer exists.
  Saving such a rule from its own page puts it back at the end of the list.

## 0.18.0

- **Settings in six tabs.** General, Auto mode, Away, Light levels, Sensors and System, each with its
  own address, in place of one long page. Every setting on Settings is still there with the same label
  and limits, except the two that moved to Templates, below.
- **Fine tuning.** The numbers that rarely need changing sit under a closed **Fine tuning** at the
  foot of General and of Light levels. A small dot on **Fine tuning** shows that something inside it is
  changed and not saved.
- **One Save for all the tabs.** Switching tab keeps your unsaved changes. A small dot on a tab's name
  shows that something on it is changed and not saved.
- **Leaving Settings with changes not saved asks first**, on every way out: a link, the navigation,
  the browser's back button or closing the tab. Moving between the tabs does not ask.
- **A save no longer undoes a change made elsewhere.** It writes only what you changed on Settings,
  so a rule, a default template or a light level added meanwhile on another page or device is kept.
- **The default template is set and cleared on Templates only.** The field is gone from Settings. On
  the default template's row, **Stop using as default** (press again) clears it, and its menu says
  that days no rule takes will then run nothing. When there is no default template, the Templates page
  says so under the table.
- **Rules may take today until is on Templates**, under the rules table. It saves when you leave the
  field.
- **Starter configurations ask first** before they drop changes to Settings that are not saved.
- **"Sky" is now "Light levels"** on Settings, the name the chapter's pop-up already used.
- The **Story** note is gone from Settings. What it said about rules and the default template is on
  Templates and in the manual.
- **The manual has a part on Settings**, and every place that says where to find a setting names the
  new tab.

## 0.17.1

- **A new scene, template or rule no longer replaces one of the same name made on another device.**
  Before, a page that had been open for a while did not know about the other one and saved over it.
  Both are kept now, as with a new lamp scene.
- **A new rule no longer drops rules made on another device** since the page was opened.

## 0.17.0

- **Two tables on the Lamps page.** Lamp scenes and groups each have a table now, with a **⋮** menu
  on every row. The list on the left with the editor on the right is gone from this page, the last
  one that had it.
- **A page of its own for each.** A lamp scene or a group opens on its own page, with a back link to
  Lamps. The editors are the same as before; they just have the whole page.
- **Leaving with unsaved edits asks first**, on every way out: a link, the navigation, the browser's
  back button or closing the tab. Before, the browser's back button was missed for a lamp scene, and
  a group's edits were dropped without a word.
- **A new lamp scene is saved as soon as it is named**, as a new template or scene is, and opens on
  its page.
- **Used by.** A new column shows which Cadence scenes use each lamp scene. **Delete** is unavailable
  for one that a scene uses, and the menu says which scene.
- **In lamp scenes.** The groups table shows how many lamp scenes hold lamps of each group, and the
  note on **Delete** says what deleting the group would do.
- **Try it in the menu needs a second press**, so a slip cannot change the lamps. On the lamp
  scene's own page it still takes one press. It always sends the lamp scene as it is saved now.
- **"Press again" in a row's menu ignores a second press that comes in the same instant as the
  first**, so a double-tap cannot confirm by accident.
- **Inspect** shows a lamp scene's tone, the level of each lamp it holds and which Cadence scenes use
  it.
- **Duplicate** is new for lamp scenes: it makes a copy and opens it.
- **A press in the first moment after a page opens is ignored, on every page**, so a double-click on
  a row cannot press a button, or move a slider, on the page it opens.
- **On a phone the page scrolls inside the window**, so the table headers, the tab strip and the save
  bar stay put.
- **A scene's Inspect shows each chapter's start** beside the chapter's name.
- **Delete on a scene's own page is greyed out, with the reason**, when a template uses the scene.

## 0.16.0

- **A table on the Scenes page.** Scenes are listed in a table now, with a **⋮** menu on every row
  (**Edit**, **Inspect**, **Test now**, **Duplicate**, **Delete**). The list on the left with the
  editor on the right is gone from this page.
- **A page of its own for each scene.** A scene opens on its own page, with a back link to Scenes.
  The editor is the same as before; it just has the whole page.
- **Leaving with unsaved edits asks first.** If you change a scene and then use a link, the
  navigation, the browser's back button or close the tab, Cadence asks whether to discard the
  changes. Before, picking another scene dropped them without a word.
- **Used by.** A new column shows which templates use each scene. **Delete** is unavailable for a
  scene a template uses, and the menu says which template.
- **Test now in the menu needs a second press**, so a slip cannot change the lights.
- **Inspect** shows what a scene holds and every template, chapter and look that uses it.
- **Duplicate** is new: it makes a copy of a scene and opens it.
- **In the Templates and Scenes tables the name is a link**, so a template, a rule or a scene can be
  opened in a new tab.

## 0.15.1

- **A restart no longer lets go of a manual hold.** When Cadence restarted or was updated in the
  afternoon or evening, a hold that someone had started by changing the lights by hand was released,
  and Cadence went back to changing the lights at the next change of look. The hold now lasts until
  its own end, as it does without a restart.
- Cadence now remembers the building's time zone and position, so it reads the right time from the
  moment it starts and not only once Home Assistant has answered. The first start after this update
  has nothing remembered yet; a hold is kept through that one too.

## 0.15.0

- **Two tables on the Templates page.** Templates and rules each have a table now, with a **⋮** menu
  on every row. The list on the left with the details on the right is gone from this page.
- **A page of its own for each.** A template or a rule opens on its own page, with a back link to
  Templates. The editors are the same as before; they just have the whole page. After a delete, a
  new template or rule, or a duplicate, you land where you would expect.
- **Leaving with unsaved edits asks first.** If you change a template or a rule and then use a link,
  the navigation, the browser's back button or close the tab, Cadence asks whether to discard the
  changes.
- **Last ran, and Inspect.** The templates table has a **Last ran** column ("Today 05:32",
  "Yesterday 22:10", "3 Dec", "Not yet"). **Inspect** in a template's menu shows when it last ran
  and what picked it (the default, a rule, a choice for the day, or Away mode), its last ten runs,
  what uses it and its chapters.
- **Cadence begins keeping track with this version.** Nothing earlier was recorded, so every template
  reads "Not yet" until it next runs. A run is counted when one of the template's chapters comes on
  while Cadence is driving the lights (auto mode on). A day when auto is off, the hours before the
  first chapter and a template that was chosen but replaced before any chapter started do not count.

## 0.14.0

- **Nothing changes for your building yet.** The same chapters, looks, music and lamps run as in 0.13,
  and no page looks different.
- **Underneath, Cadence can now run more than one storyline.** Each storyline is a parallel day with
  its own templates, scenes, lamp groups and plans, and its own status entities. Later versions will
  let you add one from the app. Until then there is only the one you already have.
- **Activity lines remember which storyline wrote them.** A line from another storyline is saved with
  that storyline's id; the Activity page does not show it yet. Your own storyline's lines stay as
  they are.

## 0.13.0

- **Music belongs to the chapter.** A chapter's music is set once, in the chapter editor under
  **Music**, and no longer in each Cadence Scene. Every look of a chapter plays the same thing, and
  there is one place to change it.
- **It starts once.** The music starts when the chapter comes on. A change of look, someone walking
  back into an empty building or a look picked by hand leaves it playing. The *Start/stop music only
  when entering the chapter* switch is gone: it is simply how music works now. A chapter with no
  music leaves whatever is playing alone, as before.
- **Two halves.** A chapter's music is **what plays** (a Spotify playlist, resume, pause, stop) and
  its **zones, fades and inputs** (fade or set a volume, mute, unmute, select a source). Both are
  edited in one pop-up.
- **Conditions.** **Add a condition** makes a chapter play something else on some days: a Christmas
  playlist from `12-01` to `12-26`, something quieter on a Sunday, something else while a calendar
  event runs or a sensor is on. The chapter's own music becomes the **Default**. A condition has its
  own *what plays* (or the chapter's) and uses the chapter's zones, fades and inputs unless you
  untick the box on its line, which opens the editor on a copy to change. Conditions are checked top
  to bottom when the chapter comes on; the first that holds is used.
- **Looks as a list of decisions.** A chapter with one look shows just that look. **Add a look** and
  the first becomes the **Default**; every other look has an **If** line. **Show as a flow** opens a
  picture of the chapter: its music and its looks, each as a question and what follows.
- **Light levels from the chapter.** A **Light levels** button in the chapter editor opens the
  building's light levels in a pop-up: add a level, change its numbers, set how long the reading is
  judged over and how long a level is kept. **+ Condition → New light level…** on a look makes a
  level and uses it as that look's condition. The levels are still shared by every chapter and are
  saved at once. Choosing a named level on a look now replaces a plain *dark outside* / *light
  outside* there, which used to leave two conditions that could contradict each other.
- **A chapter's own sky timing.** Under **Motion & behaviour**, **Sky timing: same as the building**
  can be turned off to give a chapter its own **keep a light level at least** and **no change in the
  last minutes of the chapter**. A long daytime chapter can hold a look for an hour while an evening
  chapter follows the sky closely. The levels themselves stay the building's.
- **The Default look is the last resort.** A look with no conditions is used only when no look with
  conditions matches, wherever it sits in the list. Before, a look with no conditions placed above
  the others hid them.
- **By hand.** Starting a chapter by hand (*Apply now*, *Re-apply current chapter*, a card's start
  button) starts its music again. Picking one of the running chapter's looks changes the lights
  only.
- **The `template` command's `music: auto`** now compares the new chapter's music with the music
  that is on, not the looks' scenes.
- **`music_name`** is a new key on a `timeline` row of `sensor.cadence_status`, present only when a
  music condition applies on the day. `music` keeps its shape (zones, fades and inputs now come
  before what plays), so the dashboard cards need no change.
- **On upgrade** Cadence moves the music out of your scenes onto the chapters that used them, once,
  and writes what it did to the Activity log. Where every look of a chapter had the same music, the
  chapter gets it. Where the looks differed, it gets the music of the look that had the most, and
  the log names the chapter: check it. A scene that held only music is taken out of the looks and
  left on the Scenes page for you to delete. The scene a template turns on when the building empties
  keeps what it did to the music, as extra service calls.
- The Scenes page no longer has a music section.
- Saving a rule or making a template the default no longer puts back settings changed elsewhere
  since the Templates page was opened.

## 0.12.0

- **Looks follow the sky.** The building now has **light levels**: Dark, Cloudy and Sunny to begin
  with, set under **Settings → Sky**, where you can rename them, change their numbers and add more
  (a level between Cloudy and Sunny, say: type its name beside **Add a light level**, then give it a
  band between theirs; saving puts the levels in order of **Begins at**). A chapter's variants can
  pick any level. Where a level
  begins and where it is fully reached are set per level, so a passing cloud no longer makes the
  lights flap.
- **Bands.** A level has a **Begins at** and a **Fully reached at**, in lux. Going brighter,
  Cadence moves up once the light is past the top of the band; going dimmer, down once it is below
  the bottom; in between the look stays. 0.11 thresholds are converted: Dark below 30 becomes a band
  of 10 to 90, Sunny above 400 a band of 300 to 500. Nothing to do on upgrade.
- **A smoothed reading.** The light is judged on its middle value over the last **Judge the reading
  over** minutes (15), not on one reading, and a level is kept at least **Stay at least** minutes
  (30) in the middle of the day.
- **Dawn and dusk.** While the sun is low, the level moves one way only: up in the morning, down in
  the evening, so a low bright sun or a dark horizon does not send the lights back and forth. The
  sun decides when it is dawn or dusk (**Dark below sun °**, **Dawn and dusk end at sun °**). A
  morning whose dawn Cadence did not see (it or Home Assistant was down through the night or
  through dawn) counts as a morning too.
- **Change with the sky.** A band can be set to *Change with the sky* or *Change when it is
  reached* at dawn and dusk. For now *Change with the sky* changes the look once, at the middle of
  the band (about 30 lux for Cloudy's 10 to 90, about 387 for Sunny's 300 to 500); sliding between
  two looks comes with Lutron Scene Fade 0.2. A band left half-crossed at the end of dawn is still
  crossed at its middle later that day.
- **Two quiet rules.** A new level does not move the lights during a slow fade Cadence started on
  purpose (a chapter's fade, a change of look within a chapter, a change of template, the fade back
  to the away lights; it follows as soon as the fade has landed), nor in the last **No change in the last
  (min) of a chapter** minutes (30, or the chapter's own fade if longer) before the next chapter,
  which is about to change them anyway. A next chapter waiting on a sensor counts from its hard
  start; with no hard start, or while a chapter is held past the next one's start, the rule does not
  apply. The Now page says it is holding only when the new level would bring another look, and not
  while *Run only when occupied* has the lights off.
- **The light sensor going offline.** Cadence keeps the level as it is for the **Judge the reading
  over** time, so a sensor that drops out for a moment changes nothing; if it is still offline, it
  follows the sun instead, never brighter than **Without a sensor use** (Cloudy). Night is dark at
  once, as always. Once the wait is over and Cadence has begun to follow the sun, it writes "light
  sensor offline, following the sun" in the Activity log, and "light sensor back" when the sensor
  returns (a shorter dropout writes nothing); it then waits until the readings cover the judging time
  before following them again. Both are journaled as a `sensor` event (`which: sky`), which the
  phone view does not list yet: the status entity leaves it out of `events` until a card release
  knows it, and `sky_sensor` says `offline`.
- **No light sensor at all.** 0.11 gave a building with no light sensor its Sunny looks whenever the
  sun was above 15°. The sun alone now goes no brighter than **Without a sensor use** (Cloudy), so
  such a building no longer gets Sunny from the sun.
- **Restarts and Home Assistant.** While Home Assistant is not answering, the level is kept as it is
  and this is not counted as the light sensor going offline; when it answers again the readings
  start afresh. After a Cadence restart the saved level and time of day are kept, and the sensor is
  not followed again until its readings cover the judging time: a restart changes nothing by itself.
  A light sensor already offline before either is not waited for again, nor said offline twice.
- **Older pages.** A Cadence page left open from 0.11 can still save its settings without resetting
  the light levels; reload it to see them.
- **Settings and the Now page.** **Settings → Sky** has the levels and every number above, and
  shows the level, the reason for it and the mode right now, with a warning when the sensor is offline. A light level that a chapter still
  uses cannot be removed: the save is refused and names the chapters. The chapter editor and the
  Now page show levels by their names.
- **`sensor.cadence_status`** gains `sky_mode` (`night`, `dawn`, `day` or `dusk`) and `sky_sensor`
  (`live`, `waiting`, `offline`, `none` or `unknown`; `waiting` while the level is kept for the
  **Judge the reading over** wait); `sky` is the key of the current level.
- Existing templates keep working unchanged. A variant with *Light: dark* matches the first level,
  and the fallback variant takes every other level, until you add looks for the levels in between.
  Two settings that 0.11 had (the hysteresis and the minimum dwell time) are replaced by the bands
  and **Stay at least**.
- **Music carries on when the look changes.** A change of look inside a chapter no longer starts a
  **Play on Spotify** action again, and no longer runs a **Fade volume** that starts from zero
  (which dropped the zone to silence and faded it up again). Both now run only when the chapter is
  entered, like playlist starts, pauses and stops already did. Set volume, mute, source and fades
  from the current level still follow the look. A chapter with **Start/stop music only when
  entering the chapter** turned off runs all of its music on every change, as before. This matters
  for a chapter with music and **Switch variant mid-chapter** on, such as a morning chapter that
  follows the daylight.
- **The app's Tablet page is gone.** The full-screen wall view at `#/tablet` (the building photo
  with zone glows) is removed, with its link in the sidebar, **Tablet zones** in Settings and the
  glow levels in the scene editor. Wall tablets use the `station-cadence-tablet` dashboard card. A
  tablet still pointed at `#/tablet` now opens the Now page. The saved zone list and glow levels
  are no longer read, and are dropped the next time settings or a scene is saved.

## 0.11.0

- **Lamp scenes.** Ordinary Home Assistant lights (Wi-Fi bulbs in floor and bookshelf lamps, say)
  can now be part of the looks. A new **Lamps** page holds lamp groups (a set of lamps and the
  lowest level they can dim to) and lamp scenes (a brightness per lamp, and a tone or colour where
  the lamp can show it, with one tone or colour for all lamps if you like). A Cadence scene gains
  **Lamp scenes** (`lamp_scene_ids`), and its lamps then go wherever it is applied: chapter starts,
  variant and template changes, Away, someone walking in, **Apply now**, **Test now**.
- **Slow fades for lamps.** A fade of a minute or more moves the lamps in small steps over the same
  time as the Lutron lights, and carries on through a restart. Everything else (a shorter fade,
  someone walking in, a look applied by hand) is one burst, sent with the keypad scene, then
  checked at 3, 7 and 15 seconds: a lamp that is not there is sent its level again, and any still
  wrong after that is named in the Activity log. **Settings → Lighting fades** is now **Slow fades**
  and covers lamps too; the fade-off of *Run only when occupied* fades them whatever it says.
- **Lamps are left to people.** A lamp changed by hand stays as it is until the next look. On its
  own it does not hold the rest of the building, except on a day that runs only when occupied, in an
  empty building or during the fade-off, where it starts a manual hold as a light does. A lamp
  switched off at its own switch is sent its level when it comes back.
- **Run only when occupied** fades the off scene's lamps off with the Lutron lights and brings them
  back with them. The building now counts as dark only when the off scene's LED is lit and none of
  the lamps that scene turns off is on, so a lamp switched on in an empty building counts as a light
  switched on by hand.
- **Lamp scenes in Home Assistant.** Each lamp scene is also a Home Assistant scene, "Lamps: *name*",
  kept in step by Cadence, so a script (an Off button, say) can call it beside a keypad scene. When
  something else activates it, Cadence checks the lamps get there and then leaves them alone.
- **The editor** grabs what the lamps are doing now, previews changes on the real lamps, tries a
  lamp scene before it is saved, and shows every lamp's before and after for review before saving.
- **Tidier scene and template editors.** A music action is one line that opens to its form, and
  one **Add music** menu replaces the three buttons. A chapter variant shows only the scenes it
  activates and the conditions that are set, each with a menu to add more. *Run only when occupied*
  folds to a line saying what it does. Moving and removing a chapter sit in a menu on its row.
  Colours are one dot that opens the palette and takes any hex colour, and the tone sliders show
  the tones they pick, warm to white. Longer explanations wait
  behind a small "i". The list on the left stays in view beside a long editor.
- `transition` on `sensor.cadence_status` is also set while only a lamp fade runs.
- For a building that adds no lamps, nothing changes: existing scenes load as they are, and there is
  nothing to set up.

## 0.10.0

- **The day's events on the status entity.** `sensor.cadence_status` gains `events`: what happened
  today, oldest first (chapters starting, holds and their release, the building coming into use,
  fading off and going empty, variant changes, looks applied by hand, template and auto mode
  changes, music that did not start, the steps of an away period, sensors dropping out), each with
  its time and the state it left the building in: `lit`, `hold`, `fading`, `empty`, `off` or
  `away`. A day keeps at most 60; `events_dropped` counts the older ones that went. A dashboard can
  draw the day's activity from it.
- `transition` is a slow fade of a minute or more while it runs (when it started, when it ends, and
  whether a chapter, a variant or a template change started it), else `null`. `tomorrow` is
  tomorrow's template and chapters as the Planner sees them now, or `null` when nothing is planned.
- Should a day carry so much that the attributes near the 16 kB the recorder keeps, music errors
  and cover art still go first, then all but the newest 20 events, then `tomorrow`, the music and
  the rest of the events. Today's chapters are never cut. See the entity table in the documentation.
- Nothing changes in what the building does, and there is nothing to set up.

## 0.9.2

- **Run only when occupied: a sensor that keeps the building awake.** A template can name a second
  sensor or sensor group for rooms with their own lighting, such as a kitchen or a meeting room
  (Templates → *Run only when occupied* → *Keeps it awake*). Activity there keeps a building that
  is in use from fading off and brings the look back during the fade-off, but never lights an empty
  building. An unavailable keep-awake sensor counts as quiet. `presence` on `sensor.cadence_status`
  gains `kept_awake_by`, and `active` is true while that sensor holds the lights on.

## 0.9.1

- Each row of `timeline` on `sensor.cadence_status` gains `latest`: when a chapter that waits on a
  condition (asleep, motion, a sensor) starts at the latest. Dashboards can now say that the chapter
  before it "ends by" that time instead of counting down to the waiting chapter's earliest time,
  which left the count empty once that time had passed (cadence-card 1.2.0).

## 0.9.0

- **Away mode.** For stretches when nearly everyone is gone: during an away period the building
  runs a small Away template while it is empty, so it does not look vacant. When a sensor (or
  sensor group) sees someone, the day's own template takes over at once on its current chapter;
  once it has been quiet for a timeout that depends on the time of day, the building fades back to
  wherever the Away template is by then. Periods are whole days, can be queued and ended early, and
  run around the clock. Set it up under **Settings → Away mode**; periods can be added there, from
  the dashboard cards, or with the new `away` command on `cadence_command`
  (`action: add | remove | end | now`, `start`, `end` or `days`). `sensor.cadence_status` gains
  `away`: whether it is set up, the queue, and whether the building is on the away lights, has
  someone in it, or is fading back. *Run only when occupied* is set aside for the length of a
  period. The Planner marks away days. See *Away mode* in the documentation; the command script
  has new fields to pass through.
- The dashboard cards moved to their own repository, `github.com/BWilky/cadence-card`.
- A template change with a fade longer than the chapter's own no longer risks reading the keypad
  LEDs that move during it as a change made by hand.

## 0.8.3

- **Music that did not start is marked.** When Home Assistant refuses one of a chapter's music
  actions (a playlist that cannot start, a zone level that cannot be set), that action carries
  `failed: true` and the `error` on the chapter's row of `sensor.cadence_status` → `timeline`, so a
  dashboard can say the music did not start instead of showing it as playing. The mark goes when
  the action works on a later try, and it is kept through a restart for the rest of the day.
  See the entity table in the documentation for what is and is not reported.

## 0.8.2

- **Chapter music on the status entity.** Every row of `sensor.cadence_status` → `timeline` now
  has `music`: the chapter's music actions in order (what plays, with its name and
  cover art, and how each zone's volume fades), or an empty list. A dashboard can use it to show
  which chapters start music. The running chapter's row follows the variant that was applied.
  See the entity table in the documentation for the keys.
- The planner's music strip now also shows music on days that have their own chapters.

## 0.8.1

- **Change today's template from Home Assistant.** A new `template` command on the
  `cadence_command` event (and `script.cadence_command`) swaps the template today runs on and
  applies its current chapter at once, over a fade you choose, or from the next chapter. It works
  even when both templates run a chapter with the same id, releases a hold, leaves music playing
  when the new look plays the same thing, and can set a future day. `sensor.cadence_status` gains
  `templates`, `template_id` and `day_detached` for a picker, and `last_command` with the outcome
  of the latest command of any kind. See *Changing today's template* in the documentation; the
  command script in `card/README.md` has new fields to pass through.
- **Run only when occupied**, a new mode on a template. On its days the lights are off while the
  building is empty; the current chapter's look comes up within seconds when a sensor (or sensor
  group) sees someone; and once it has been quiet for a timeout that depends on the time of day,
  everything fades to an off scene over a set time. Movement during that fade brings the light
  straight back, and a light changed by hand stops it. Lights switched on by hand in an empty
  building get the same timeout, so the mode doubles as an occupancy shutoff. It runs around the
  clock regardless of the weekly auto schedule. The tablet, the Now page, the Activity log and
  `sensor.cadence_status` show *Empty*, *In use · off at …* or *Fading off*. Days refined in the
  Planner keep the mode, with a switch to turn it off for that date. See *Run only when occupied*
  in the documentation.

## 0.6.0

- Lutron keypad scenes fade over each chapter's **Fade (min)**. With the
  [Lutron Scene Fade](https://github.com/BWilky/lutron_scene_fade) integration installed in Home
  Assistant, Cadence hands it the scene at a chapter start or variant change, then fires the scene
  itself when the fade time is up so the lights land on their exact levels and the keypad LED
  lights. A light changed by hand during the fade is left alone; a manual hold or a new look stops
  the fade. Looks applied by hand, fades under a minute and non-Lutron scenes fire directly, as
  does everything when the integration is missing. **Settings → Lighting fades** turns it off.

## 0.5.4

- Planner: the month popover opens leftward from the calendar button instead of running off the
  right edge of the page (which added a horizontal scrollbar).

## 0.5.3

- Planner: a day that simply follows its template sits behind a translucent sheet — its chapters
  are faint and not clickable — until you double-click (or double-tap) the day's template label or
  the sheet itself; double-click again to put the sheet back. A day you have refined (own chapters)
  is always shown plainly.

## 0.5.2

- The planner, Now page and tablet show every time in the building's timezone (the engine's), not
  the browser's. A browser an hour off from the site used to draw every chapter an hour early and
  land drags an hour away from where they were dropped; the first chapter of the day could wrap to
  the previous evening and hide the next chapter's title.

## 0.5.1

- Planner: chapter starts land on quarter hours — dragging a handle keeps the edge exactly under
  the pointer and snaps it to the nearest 15 minutes, as do "Move start to" and the clock-time
  field. The chapter stays where it was dropped while the day saves instead of jumping back to its
  old time. The week grid is taller by default (a quarter hour is one 24px row) with quarter-hour
  guide lines; ctrl+wheel still zooms. Chapters too short to read are drawn one line tall over the
  start of the next chapter, which moves its text down out of the way; edges and drag handles stay
  at their true times.

## 0.5.0

- Cadence publishes its status to Home Assistant as `sensor.cadence_status` (auto, hold, off or
  idle, with today's chapters, auto windows, variant, next chapter, hold and senses as
  attributes) and `sensor.cadence_chapter` (the current chapter's name). Every account can read
  them, so dashboards no longer need the admin-only ingress panel. Only changes at chapter,
  variant and mode boundaries are posted, to keep the recorder quiet; the entities read
  `unavailable` while the app is stopped and come back after a Home Assistant restart.
- Cadence listens for a `cadence_command` event: `auto` (on, off or schedule for today),
  `resume`, `apply` a chapter (optionally a variant), `recompute`, and `show`, which asks screens
  running the Cadence card to pop it up.
- New Lovelace card in `card/`: a tile for any dashboard and a phone sheet / tablet dialog with
  the day ribbon, the auto-mode band, auto mode for today, hold resume and chapter starts. Opens
  from the tile, `#cadence` links, JavaScript, or on its own when auto mode changes, someone
  takes over by hand, a chapter starts or Home Assistant asks.

## 0.4.2

- Zoom the Now page's 24-hour strip with the mouse wheel or a trackpad (pinch, or two-finger
  scroll up to zoom in and down to zoom out), anchored on the cursor; two-finger horizontal
  scrolling pans it; double-click or the reset chip returns to the whole day. Pinch (ctrl +
  wheel) on the week grid changes its hour height.
- Dragging a chapter edge in the week grid now lands exactly where the handle is released,
  and the grid no longer selects text while dragging.
- The tracked egg-info folder is gone from the repository (it shadowed the package version on
  dev checkouts).

## 0.4.1

- The backend reports the version from its package metadata, so the sidebar and startup log
  no longer show a stale number after a release.

## 0.4.0

- New look for the planner pages, matching the Tablets / Audio sheets on the dashboards: a left
  sidebar with icon navigation and a status chip, tinted sections instead of bordered cards,
  icon action tiles, chips, pill buttons, tile-style sliders and toggles, Roboto, Material
  Design icons, light and dark themes mirroring Home Assistant's defaults. daisyUI removed.
- Calendar-style timelines: chapters in the week grid and the 24-hour strip are soft cards
  tinted from the chapter colour with the colour as title ink and the start time beneath;
  conditional, held and carried-over chapters use an outline. One "now" line runs across the
  whole week with a time flag in the hour gutter; today's column is tinted.
- Phones get a top title bar and a bottom tab strip; the day pane opens as a bottom sheet.
- The wall tablet view is unchanged.

## 0.3.0

- Template rules: apply a template to days automatically from the calendar (title / location /
  description contains, exact or regex; all-day or timed; per calendar; or "no event"), days of
  the week, date ranges (absolute or recurring every year), a binary sensor or sensor group, or a
  numeric sensor above / below a value. Rules have a validity window and can set the day's
  occupancy, auto mode and a note. Checked top to bottom, first match wins; the planner flags days
  where more than one rule matched.
- One default template runs on any day no rule or manual choice takes (or nothing). Today's
  default is provisional: sensor rules keep checking until a cut-off time and the first to match
  takes the day, recording the decision on that date so later changes don't flip it.
- Templates have a colour; planner columns are tinted by the template that runs, headed by how it
  was chosen (rule, chosen, default), italic for predicted future days. Day pane shows the
  deciding rule and an Undo; rules editor with a 90-day preview on the Templates page; tablet
  shows the template name.
- Removed the guest-day / vacant-day templates, calendar keywords and occupied-sensor settings;
  existing installs are migrated into equivalent rules on first start.
- A day that runs nothing no longer carries the previous day's last chapter forward.

## 0.2.3

- Fainter drag handles on chapter tiles; only the handle in use shows while dragging.

## 0.2.2

- Week grid: a small gap between chapter tiles, and a pill handle on both edges. The top handle
  moves the chapter's start; the bottom handle moves the next chapter's start (the finish).

## 0.2.1

- Cleaner chapter tiles in the week grid: coloured top bar, time in the chapter colour, pill drag
  handle on hover. Music is no longer drawn on the grid; the day pane lists each chapter's fade
  and music actions instead, grouped across zones.

## 0.2.0

- Planner is now a week view: seven vertical day columns, hours down the page, week paging, a
  month popover with occupancy dots, and a slide-over day pane instead of the side inspector.
- Occupied vs vacant days: guest-day and vacant-day templates; evidence from calendar keywords,
  the occupied sensor (remembered per date) or the + button. Vacant days are drawn faint and run
  the vacant template or nothing.
- Refining a day gives that date its own copy of the chapters (never a template); reset to
  template; copy a day and paste it onto any number of other days.
- Engine refreshes calendar events itself so occupancy works without the planner open.

## 0.1.0

- Initial release: chapter engine (clock / sun / motion / asleep triggers), sky classification
  from lux + sun elevation, Cadence Scenes mapping to RA2 phantom scenes, HA scenes and music
  actions, manual-override hold via keypad LED tracking, dry-run mode, planner UI with per-date
  overrides and calendar overlay, tablet "Light Story" view, ingress + optional Google login.
