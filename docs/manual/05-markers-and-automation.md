# Markers and automation

A mix is rarely the same from the first second to the last.  The voice
comes up for the last chorus of a song, the music steps back while
someone speaks, a microphone is only open when it is needed.  Changing a
value along the way is called *automation*.

In MixLab, automation is tied to *markers*, which are named places in the
project.  The project can be a song, a whole concert, a reading, or
anything else you mix.  You do not draw curves.  You say "from this marker
on, the volume is this", or "between these two markers, the reverb is
off".  When a marker moves, what is tied to it moves too.

This chapter documents all of it:

- [Markers](#markers): naming places, going to them, moving them.
- [The value of a parameter](#the-value-of-a-parameter): how MixLab finds
  the value to play at each moment.
- [Automations](#automations-from-a-marker-on): a value from a marker on.
- [Stretches](#stretches-from-a-marker-until-another): a value from a
  marker until another.
- [Scenes](#scenes): a named set of values, used in several places.
- [Where a change goes](#where-a-change-goes): what the volume keys and
  the others change, when several things could be changed.
- [The marker's screen](#the-markers-screen) and
  [the scenes' screens](#the-scenes-screens): seeing and changing what
  is there.

To learn by doing, see the lessons on [markers](../howto/04-markers.md),
[changes along the song](../howto/08-automation.md) and
[scenes](../howto/09-scenes.md).

## Markers

### What markers are for

- **Finding your way**: one key takes you to a marker from anywhere.
- **Holding automation**: every automated value starts at a marker.
- **Delimiting a passage**: recording a passage again, taking one out,
  playing one from another take or exporting a part of the project all work
  between two markers.

A marker has a number, a name, a time, and a quick key if you give it
one.

**Numbers** follow the time: the first marker after the start is number
1, the next is 2.  When you add, move or delete a marker, the others are
numbered again.  So a number is a place in the order, not a name.  What
is tied to a marker stays with it whatever its number becomes.

**Marker 0**, named Start, is always there, at the start of the project.
It cannot be moved or deleted.

### The current marker

The *current marker* is the last one the playback has reached: the
marker at the position heard, or else the closest one before it.  The
header shows its number and name.

Most of the commands of this chapter work from the current marker.  Look
at the header before you use them: if you are 3 seconds after marker 4,
Shift+A automates a value from marker 4, not from where you are.  To
start somewhere else, make a marker there first.

### Making a marker

The **new marker key** makes a marker at the position heard, playing or
not, at any speed, forward or backward.  The marker is named "Marker" and
its number, until you rename it.

The tracks view and the markers view name this key in the line of keys at the
bottom: "\ new marker", for instance.

**`:set-marker-key`** changes it.  Its screen says which key it is now: press
the one you want, or ESC to keep it.  The choice is saved for all the projects
on this machine.  A key is refused if it is the same on every keyboard, such as
Space, Enter, Tab, the arrows and the six keys above them, or if MixLab has a
use for it: the letters A to Z, digits, and `=`, `+`, `-`, `,`, `.`, `?`, `:`, `[` and `]`.
Letters with an accent, such as `é` or `ù`, can be chosen.

As long as you have not chosen one, the key depends on where MixLab runs:

- **On a Linux console**, it is the key just above Enter, whatever it types: `\`
  on a US keyboard, `<` or `à` on a Canadian French one, which has more than
  one standard layout.  Where Enter is two rows tall, often shaped like an L
  upside down, it is usually the key to the left of its lower part: `#` on a
  British or German keyboard, `*` on a French one.
- **In a terminal window**, MixLab cannot tell where a key is.  There, it is
  the key that types `\`, with AltGr if the keyboard needs it.

Once you have chosen a key, it is the same in both.  To go back to the first
one, choose it with `:set-marker-key`.

The key works in the four top views (tracks, markers, scenes, devices),
on a track's screen and in the list of its pieces.  It does not work on
the screen of an effect's parameters: press Left first.  It is one of
the few keys that also work while you record.

### Going to a marker

These keys work on every screen, except while you type, adjust a value or
record:

- **Tab** goes to the next marker, and **Shift+Tab** to the previous
  one.  Within 2 seconds after going to a marker, Shift+Tab goes to the
  one before it, even while playing.  Later than that, it goes back
  to the start of the passage you hear.
- **0 to 9** go to the marker that has that quick key.
- **g** asks for a marker: type its number or a part of its name, or choose
  it in the list with Up and Down, then press Enter.  It takes a time too:
  see [Moving in time](02-listening.md#moving-in-time).

In the markers view, Up and Down go from one marker to the next.

Going to a marker does not stop the playback: it plays on from there.

### The markers view

From the tracks view, press Right.  The view lists the markers in the
order of time, then a last row for the end of the project.  The marker
selected is always the current one: the selection follows the playback,
and moving the selection moves the playback.  Up does as Shift+Tab: while
playing, within 2 seconds after going to a marker, it goes to the one
before that marker, even if the playback has reached another since.

Each row shows the marker's number, its quick key, its name, its time,
how many automations it holds, and the stretches that start there.
`Talk -> 17` is the Talk scene until marker 17.  `-> 4` is a stretch
without a scene, until marker 4.

On a marker, these keys work:

- **Enter** opens [the marker's screen](#the-markers-screen).
- **b** then a digit puts a quick key on the marker.  If another marker
  had that key, it loses it.  The digit the marker already has removes
  it.  The Start marker has 0, but you can give 0 to another marker.
- **f** [fine-tunes its place by ear](#placing-a-marker-by-ear).
- **d** twice deletes it: see
  [Moving and deleting](#moving-and-deleting-markers).
- **`:rename`** changes its name.

### Placing a marker by ear

A marker made while playing is often a little late.  `f`, in the
markers view or on the marker's screen, opens a screen where you move the
marker while a short loop plays next to it.  If the project is stopped,
press Space to start the loop.  Then every move starts it again from the new
place, so you hear at once if the passage starts where it should.

- **Insert and Delete** move the marker 1 millisecond earlier or later.
- **Home and End** move it by 10 milliseconds.
- **PageUp and PageDown** move it by 100 milliseconds.
- **Left and Right** choose where the loop is: before the marker, across
  it, or after it.  It is after it at first.  Before the marker, you
  hear if the end of the last note is cut; after it, if the first note
  is whole.
- **`,` and `.`** make the loop shorter or longer, from a quarter of a
  second to 5 seconds.  It is 1 second at first.
- **Space** stops the loop and starts it again.
- **Backspace** plays the loop backward, then forward again.
- **Ctrl+Left and Ctrl+Right** play it slower or faster.
- **Tab and Shift+Tab** go on to the next or previous marker, so you can
  place several in one go.
- **u** puts the marker back where it was.
- **Enter** keeps every marker where you put it.
- **ESC** puts every marker back, not only the last one.

What is tied to the marker follows as it moves, so you also hear a
change of volume at its new place.  [Lesson 23](../howto/23-small-glitch.md)
uses this to remove a small glitch, shorter than a beat.

### Moving and deleting markers

Three ways to move a marker, all from its screen:

- **f**, by ear, as above.
- **h** moves it to the position heard.  The screen stays on the same
  marker while you go elsewhere in the project, so you can look for the
  right place, then press `h`.
- **Enter on its Time line** lets you type its time: seconds, `M:SS` or
  `H:MM:SS`, with decimals if needed.

Its automations and the ends of its stretches move with it.  A move that
would put the end of a stretch before its start is refused, and MixLab
says which stretch.  A marker can go past other markers that no stretch
ties to it: they are numbered again.

Deleting a marker deletes its automations and the stretches that start
there.  A stretch that ended there now ends at the next marker, or at the
end of the project if there is none.  Before you confirm with the second
`d`, the status line says how many of each will be touched.  If the export
was set to start or end at this marker, it goes back to the start or the end
of the project.  Ctrl+Z brings everything back.

Cutting a passage out of every track at once, or playing it again elsewhere,
moves the markers that follow: see
[Cutting a track into pieces](08-pieces.md).

## The value of a parameter

*Parameter* means here anything with a value: a track's volume or pan,
or a setting of an effect.

MixLab finds the value of a parameter at each moment in this order:

1. **The base value.**  It is the value the parameter has when nothing
   else says otherwise.  Without automation, it holds for the whole project.
2. **Automations** change it from a marker on.  The last one reached
   replaces what was there before it.
3. **Stretches** lie over all that, between two markers.  When a stretch
   ends, the value is again what the first two give.

For example, take a voice whose volume is 0 dB.  An automation makes it
+3 dB from marker 5, and a stretch makes it -6 dB between markers 4 and
6.  You hear 0 dB until marker 4, -6 dB from marker 4 to marker 6, then
+3 dB: the automation at marker 5 was hidden by the stretch, but it was
there.

### Automation or stretch?

- Use an **automation** when the value changes for good: from here on,
  this singer is louder.
- Use a **stretch** when the value comes back afterwards: louder for this
  verse only.  You could do it with a second automation that puts the old
  value back, but that one would be a copy.  If you change the base value
  later, the copy does not follow.  A stretch puts nothing back: it just
  ends.
- Use a **scene** when the same changes are needed in several places.

### What can be automated

Nearly everything: the volume and the pan of any track, bus or the master
mix, and any setting of their effects.  Two are made for this:

- The **On** setting of an effect switches it on or off along the way.
- The **Amplitude** effect takes a track down to complete silence, and
  back, without touching its volume: see
  [Turning a track off](04-effects.md#amplitude).

These cannot be automated:

- the settings of the limiter;
- the settings of a fade-in or a fade-out;
- how far ahead an envelope send moves;
- mute, solo, and switching an effect off with `b`.  They hold for the
  whole project.

When parameters are linked, automating one automates them all, each
through its own formula: see
[Linked parameters](06-links-and-ducking.md#linked-parameters).

### Which parameter the keys act on

Shift+A, Shift+U, Shift+E and Shift+X work on one parameter:

- On the screen of an effect's parameters, or while you adjust one, it is
  that parameter.
- Everywhere else, it is the volume of the current track, or its pan if
  the pan is what you last changed with `j`, `k` or `l`.  To come back to
  the volume, press `=` then `-`.

The status line names the parameter each time.

## Automations: from a marker on

### What Shift+A does

**Shift+A** makes an automation at the current marker, with the value the
parameter has now.  From then on, changing the parameter while you are
after that marker, and before the next marker that automates it, changes
the automation.  The base value no longer moves.

You can do things in either order:

- Press Shift+A, then adjust.  This is the usual way.  If you press Shift+A
  on the screen where you adjust a value, leave that screen with Enter: ESC
  would also remove the automation you just made.
- Adjust until it sounds right, then press Shift+A.  The value you found
  goes to the marker, and what you changed on the way is put back as it
  was.  This works as long as you have not gone past another marker in
  between.

If the marker already automates that parameter, Shift+A gives that
automation the new value.  A marker holds one automation at most for each
parameter.

### Steps, ramps and envelopes

An automation is of one of two types:

- **Step**, the type of any new automation.  The value holds until the
  marker, then changes to the new one.  The change is not instant, which
  could be heard as a click: it takes a short time, the *ramp*.
- **Envelope**.  The value moves in a straight line all the way from the
  previous automation to this one.  Use it for slow changes: a volume
  that rises over a whole verse needs an automation at the start of the
  verse, and an envelope at its end.  The marker before it can be a step
  or an envelope.  If nothing before it automates the parameter, there is
  no line to draw, and the value jumps at the marker.

The ramp of a step can be placed in two ways:

- **before**: it arrives at the marker.  At the marker, the new value is
  there already.  This is the default.
- **after**: it starts at the marker.  The value there is still the old
  one, and it changes from there.

For example, with a ramp of 0.2 seconds, a volume that goes from 0 to
+3 dB at a marker at 1:00:

- before: it starts to rise at 0:59.8, and is +3 dB at 1:00;
- after: it starts to rise at 1:00, and is +3 dB at 1:00.2.

If a second step starts while the ramp of the first is still under way, it
goes on from the value reached, without a jump.

You choose the type, the side and the length of the ramp on
[the marker's screen](#the-markers-screen).  On the screen of an effect's
parameters, `t` also changes the type of the automation in effect.

### The default ramps

An automation, a stretch or a scene whose ramp you have not set follows
the project's defaults.  **`:default-ramps`** opens a screen that shows
them, a line each.  A change there is heard at once everywhere the
default is used.

- **Ramp length**: 0.2 seconds in a new project.  Enter lets you type
  another one.  A length of 0 is an instant change.
- **Automation steps**: before the marker, or after it.  Enter goes from
  one to the other.  It is "before" in a new project.
- **Stretch entry ramp** and **Stretch exit ramp**: **i** puts the ramp
  inside the stretch and **o** outside, as explained in
  [The two ramps of a stretch](#the-two-ramps-of-a-stretch).  Enter lets
  you type a length for this ramp alone.  Leave the field empty to use
  the ramp length of the first line.

Left goes back.  These settings are saved in the project.

Once you choose the side or the length of a ramp on
[the marker's screen](#the-markers-screen) or on a scene's, that ramp
keeps it, and no longer follows the default.  You can give it back to the
default from the same screen.

### Removing an automation

Go where the automation holds the value, and press **Shift+X**.  The
status line says what was removed.  You can also remove it on the
marker's screen, without going there.

## Stretches: from a marker until another

### What Shift+U does

**Shift+U** gives the parameter the value it has now, from the current
marker until another one.  MixLab asks until which marker, in a [list
where you can hear each one](02-listening.md#choosing-a-place-by-ear).  The next
marker is selected: press Enter to accept it, or select another one.  The last line
is the end of the project.  Then adjust the value: the change stays within
the stretch.  As with Shift+A, you can also adjust first.

If you press Shift+U for several parameters between the same two markers,
they all go to the same stretch: it is one object, with as many values as
you give it.  If a [scene](#scenes) is already used between these two
markers, the value goes to that use of the scene.

A stretch does nothing to the parameters it has no value for.

### The two ramps of a stretch

A stretch comes in with an *entry ramp*, and goes out with an *exit
ramp*.  Each can be inside or outside the stretch:

- **outer** is outside.  An outer entry ramp ends at the first marker,
  and an outer exit ramp starts at the second.
- **inner** is inside.  An inner entry ramp starts at the first marker,
  and an inner exit ramp ends at the second.

By default, the entry is outer and the exit is inner.  So the
stretch's values are in place at its first marker, and what was there
before is back in place at its second.  A speaker's microphone is fully
open when they begin to talk, and the band is at its level when it begins
to play.

For example, a stretch from 1:00 to 1:30, with ramps of 0.2 seconds:

- 0:59.8: the value starts to move;
- 1:00: the stretch's value is reached;
- 1:29.8: the value starts to come back;
- 1:30: it is back.

If a stretch is shorter than its ramps, it does not reach its full value:
it comes back from where it got to.

The length and side of each ramp are set on
[the marker's screen](#the-markers-screen).

### Stretches that meet or overlap

- **One ends where the next starts**: if both set the same parameter, the
  value goes straight from the first to the second, without passing
  through what lies beneath them.
- **One inside the other**: the inner one wins.  So you can make an
  exception for a few seconds in the middle of a long stretch.
- **They overlap, neither inside the other**: the one that starts later
  wins.
- **They start together**: the shorter one wins.  If they start at two
  markers placed at the same time, the one that starts at the second marker
  wins.

This is decided for each parameter.  Where only one of them sets a
parameter, there is nothing to decide.

### Removing a stretch

**Shift+X** removes the value of one parameter from the stretch you are
in.  When its last value goes, the stretch goes too.  To remove a whole
stretch, use the marker's screen.

## Scenes

### What scenes are for

A *scene* is a set of values with a name, on any number of tracks and
effects.  In a concert, each time the singer talks between two songs, the
microphone comes up, its reverb goes off and the backing vocals are
closed.  Put this in a scene named "Talk", and use it at each talk.  When
you change the scene, every place that uses it follows.

A place where a scene is used is a stretch like any other: it goes from a
marker until another, with two ramps, and can overlap others.  Its values
simply come from the scene.

### Using a scene, or making one

**Shift+S** lists the scenes.  Choose one, then the marker where it ends,
as for Shift+U.  The last line, "New scene...", makes one: MixLab asks for
its name, then for the marker where this first use ends.

A new scene has no values, so nothing changes yet.  To give it some, stay
within one of its uses, and press **Shift+E** until the status line says
that the edits go to the scene, "all uses".  Then adjust anything, on any
track: each value you change is added to the scene.

There are two other ways to make a scene:

- **`:scene-from-marker`** turns the automations of the current marker
  into a scene, and uses it from that marker until another one.  It asks
  for the scene's name, then for the marker where this use ends.
  The automations are removed, as the scene now holds their values.
- **a** in the scenes view adds an empty scene, not used anywhere yet.

Two scenes cannot have the same name.

### An exception in one place

Within a use of a scene, an ordinary change is for that use only.  If
one speaker is softer than the others, go to their talk and turn the
microphone up: this use has its own value from then on, and the scene
stays as it was.  This value is called an *override*.  A use can also
hold values that the scene does not have.

An override no longer follows the scene for that parameter.  Shift+X
removes it, and the scene's value is back.

### Deleting a scene

`d` twice on it in the scenes view.  The mix does not change: each place
that used the scene keeps its values, as an ordinary stretch.  They are
no longer tied together.

## Where a change goes

When you press `=` in the middle of the project, there may be several things
to change: the stretch you are in, the scene it uses, an automation, or
the base value.  MixLab chooses the one that holds the value you hear:

1. the stretch you are in, if it gives a value to that parameter (the
   one that wins, if there are several);
2. otherwise, the last automation reached;
3. otherwise, the base value.

**The status line says where each change went**, in brackets after the
value:

- `(Talk at M15 only)`: this use of the Talk scene, which starts at
  marker 15;
- `(Talk scene: all uses)`: the scene itself;
- `(stretch M3-M4)`: the stretch from marker 3 to marker 4;
- `(marker 6)`: the automation at marker 6;
- nothing: the base value.

On the screen of an effect's parameters, a line under the value says
what gives it: "Talk at M15 only", or "Auto: M3 Chorus, step 1.2s after" for an
automation, with its type and its ramp.  "automated later" means that the
base value holds here, and that what follows changes it further on.  If you
chose another place for your changes with Shift+E, the line adds it: "(edits
go to the base value)".  Enter on that line opens the screen of the marker or
of the scene.

### Choosing another place: Shift+E

**Shift+E** goes to the next place where a change could go here, and says
which.  It goes through the stretches you are in, each followed by its
scene, then the automation, then the base value.

It also offers the stretches that do not set this parameter yet.  This is
how you add a parameter to a stretch or to a scene: choose it with
Shift+E, then adjust.  MixLab does not do it by itself: a change to the
drums while someone talks does not get into the Talk scene unless you say
so.

A choice of a stretch, a scene or the base value holds for every parameter.
A choice of an automation holds for its parameter only.  The choice lasts as
long as you stay within the stretch (the innermost one, if there are
several), or between the same two markers if you are in none.  Then MixLab
chooses by itself again.

You may choose something that you do not hear.  If you change the base
value while a stretch hides it, the sound stays the same, and the change
is heard after the stretch.

## The marker's screen

Enter on a marker, in the markers view.  The screen shows everything tied
to the marker, and you can change it from there, wherever the playback
is:

- its name and its time;
- its automations;
- the stretches that start there, with their ramps and values;
- the stretches that end there.  Enter on one only describes it: change
  it from the marker where it starts.

Up and Down go through the lines.  Left goes back to the markers.

**On any line:** `h` moves the marker to the position heard, `f`
fine-tunes it by ear, and `b` gives it a quick key.

**On the Label line,** Enter renames the marker.  **On the Time line,**
Enter lets you type its time.

**On an automation:**

- **Enter** adjusts its value.
- **t** changes its type, each press going to the next: a step on the
  default side, a step before the marker, a step after it, an envelope.
  The status line says "default" when the automation follows the default.
- **c** copies it to another track that has the same effect, or to all of
  them at once.  A copy replaces what the other track had at this marker
  for that parameter.
- **d** twice removes it.

A step has a second line, for its ramp: Enter there sets its length in
seconds.  Leave the field empty to use the project's default.

**On a stretch:**

- **Enter** changes the marker where it ends.
- **d** twice removes the stretch, with all its values.

**On a stretch's entry or exit ramp:**

- **i** and **o** put it inside or outside the stretch.  Pressing the key
  of the side you have chosen gives the ramp back to the scene's side, or
  to the default one.
- **Enter** sets its length in seconds.  Leave the field empty to use the
  scene's, or the project's default.

The line says where the ramp's settings come from: `(scene)` or
`(default)`, or nothing if they are the stretch's own.  If only one of the two
comes from there, the line says which: `(duration: default)`.

**On a value of a stretch:**

- **Enter** adjusts it.  If the value comes from a scene, this use gets a
  value of its own, and the scene does not change.  To change it for all the
  uses, open the scene from the scenes view.
- **d** twice removes it from the stretch.  A value of the scene cannot
  be removed from here: it is the scene's.

For a use of a scene, each value shows where it comes from: `scene`,
`override` if this use has its own instead of the scene's, or `added` if
the scene has none for that parameter.

Shift+A, Shift+U and Shift+S work here too, but from the *current*
marker, not from the marker whose screen is open.  Check the header.

## The scenes' screens

**The scenes view** comes after the markers view: press Right from there.
It lists the scenes, with how many values each one has, how many times it
is used, and at which markers.

- **Enter** opens the scene.
- **a** adds a new one, empty.
- **`:rename`** renames it.
- **d** twice deletes it: see [Deleting a scene](#deleting-a-scene).

**A scene's screen** shows its name, its two ramps and its values.

- On the name, **Enter** renames it.
- On a ramp, **i** and **o** put it inside or outside, and **Enter** sets
  its length.  As on the marker's screen, the same key again, or an empty
  length, gives it back to the default.  Every use follows, unless it has a
  ramp of its own.
- On a value, **Enter** adjusts it for all uses.  You hear the change if
  you are within one of them.
- On a value, **d** twice removes it from the scene.

To add a value to a scene, use Shift+E within one of its uses, as
[above](#using-a-scene-or-making-one).

## All the keys and commands of this chapter

Everywhere:

| Key or command | Action |
|----------------|--------|
| Tab / Shift+Tab | Next / previous marker |
| 0 to 9 | The marker with that quick key |
| g | A marker or a time, typed or chosen in the list |
| Shift+A | Automate the parameter from the current marker |
| Shift+U | A stretch from the current marker until another |
| Shift+S | Use a scene from the current marker until another, or make one |
| Shift+E | Choose where changes go |
| Shift+X | Remove the value where changes go |
| `:set-marker-key` | Choose the key that makes a new marker |
| `:default-ramps` | The project's default ramps |
| `:scene-from-marker` | Make a scene of the current marker's automations |

In the top views, on a track's screen and in the list of its pieces:

| Key | Action |
|-----|--------|
| The [new marker key](#making-a-marker) | Make a marker at the position heard |

In the markers view, on a marker's screen, in the scenes view and on a
scene's screen:

| Key | Markers view | Marker's screen | Scenes view | Scene's screen |
|-----|--------------|-----------------|-------------|----------------|
| Up / Down | Go to a marker | Select a line | Select a scene | Select a line |
| Enter | Open it | Change the line | Open it | Change the line |
| f | Place by ear | Place by ear | | |
| b | Quick key | Quick key | | |
| h | | Move it here | | |
| t | | Automation's type | | |
| c | | Copy the automation | | |
| i / o | | Ramp inside / outside | | Ramp inside / outside |
| a | | | Add a scene | |
| `:rename` | Rename | | Rename | Rename |
| d twice | Delete | Remove the line | Delete | Remove the value |
| Left | Tracks view | Back | Markers view | Back |
| Right | Scenes view | | Devices view | |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
