# MixLab Usage Guide

New to MixLab?  The lessons in [docs/howto](docs/howto/README.md) show,
step by step, how to do things with it.

The exact rules behind what follows (where the cursor goes, how values
step, what is heard when):
[docs/technical/INTERFACE_DETAILS.md](docs/technical/INTERFACE_DETAILS.md).

## Starting MixLab

```bash
mixlab project.mixlab          # open a project
mixlab                          # start empty (then :load, or a to add tracks)
mixlab --output none p.mixlab   # run silently (no sound at all)
mixlab --list-outputs           # devices MixLab can play to
MIXLAB_OUTPUT=NAME mixlab       # the master mix's device, this time
mixlab --list-inputs            # what MixLab can record from
mixlab --input NAME p.mixlab    # record from it, this time (or MIXLAB_INPUT=NAME)
mixlab --control p.mixlab       # open the remote control socket (see :control)
mixlab --log-debug p.mixlab     # verbose log (see :log)
```

If MixLab is not installed, run `./mixlab.py` from its directory
instead of `mixlab`, with the same options.

The screen has three parts:

* a header line: what MixLab is doing (playing, stopped...), where,
  and the project, with a mark when it has unsaved changes or new
  warnings
* the body: the current view or screen
* the status line at the bottom: what just happened (a long message takes
  up to three rows)

The cursor follows what changed, so that a braille display shows it:
the new selection, or the status line's new message.

Very few keys need to be remembered: `?` lists the keys of the current
screen, and `:` lists everything that can be done there, each with its
key if it has one (see Choosing from a list).

Some actions, such as renaming, have no key: they are run by name from
the `:` list.  When this guide says `:rename`, press `:`, type `rename`
(or a part of it), then press Enter.

## When something goes wrong: Ctrl+Space

If the sound is too loud, a microphone howls, or MixLab plays
something you do not expect, press Ctrl+Space.  It works from any
screen, even while you are typing in a text field.

Ctrl+Space silences everything and puts MixLab back in its plain
state:

* it stops playback, and a repeat with it;
* it stops recording, and keeps the take;
* it turns monitoring off;
* it turns the probe off;
* it sets playback forward again, at normal speed.

Nothing in the project is lost: Ctrl+Z turns the monitoring back on,
and Ctrl+Up brings back the speed you had.

## The two families of keys

* **Time** is the six-key block above the arrows, the top row going
  back, the bottom row going forward, the step growing from left to
  right:

  | Insert: back 1 s | Home: back 8 s | PageUp: back 1 min |
  |---|---|---|
  | **Delete: forward 1 s** | **End: forward 8 s** | **PageDown: forward 1 min** |

* **The interface** is the arrows.  Up / Down select in a list.  In the
  four top views (tracks, markers, scenes, devices), Left / Right go
  from one view to the next.  Enter opens what is selected, or changes
  it when it is a value (in the adjust screen).  In the screens opened
  from a view, Left comes back out (except where noted otherwise).  In
  the tracks and effects lists, Shift+Up / Shift+Down move the selected
  entry.

ESC comes back out of a screen too, as Left does.  On a screen made for
changing one thing (adjusting a parameter, fine-tuning a marker, typing
a value or a name, choosing in a list), it also cancels: what was changed
there is put back.

## Choosing from a list

The `:` list, the effects to add, the files, the audio outputs and
inputs, the buses to send to, the history: all are lists to choose
from, used the same way.

- At the top is a text field to type in, then the list, and how many
  items it holds.
- Typing narrows the list to the items holding what is typed, even as
  part of a word ("rev" finds "Reverb").  When you type several words,
  the items must hold all of them, in any order.  The closest matches
  come first.  Backspace widens it again.
- Up and Down move the selection in the list; the first press goes from
  the text field to the list.  Typing goes back to the text field.
- Home and End go to the first and last items of the list, or to the
  start and end of the text field when you are in it.  They do not move
  the playback here.
- Enter on an item chooses it.  In the text field, Enter chooses the item
  named exactly as typed, or the only one left; otherwise the bell
  rings and the list's first item is selected.
- Tab, in the text field, completes what is typed as far as the items
  agree.
- ESC leaves without choosing.
- Files: typing a path from `/` lists that directory; Enter on a
  directory goes into it.

## Keys available everywhere (except where noted otherwise)

| Key | Action |
|-----|--------|
| Space | Play / pause (recording: stop) |
| Ctrl+Space | Stop everything at once (see When something goes wrong) |
| Insert, Delete, Home, End, PageUp, PageDown | Seek (see above) |
| Tab / Shift+Tab | Next / previous marker |
| 0–9 | Jump to the marker on that quick key (see Markers) |
| g | Go to a marker number (`12`) or a time (`1:05:30`), then Enter |
| = (or +) / - | Volume of the current track +1 / −1 dB |
| j / k / l | Pan the current track left / to the centre / right |
| m | Mute / unmute the current track |
| s | Solo / unsolo the current track |
| p | Probe: hear the signal at the selection instead of the mix (see below); again: the mix |
| Ctrl+Z / Ctrl+Y | Undo / redo the last change (see Undo and history) |
| : | List all actions and commands, to choose one |
| ? | Show the keys of this screen |
| r | Repeat the passage just heard, over and over (see Repeat below); again: play on |
| , / . | Repeat a shorter / longer passage |
| Backspace | Play backward / forward again (see below) |
| Ctrl+Left / Ctrl+Right | Play slower / faster (see "Speed") |
| Ctrl+Down | Back to normal speed |
| Ctrl+Up | Back to the previous speed |
| Shift+A | Automate: the value takes effect from the current marker (see below) |
| Shift+U | Stretch: the value holds from the current marker until a marker, then what was there comes back |
| Shift+S | Apply a scene from the current marker until a marker (or a new scene) |
| Shift+E | Where edits go here: the stretch, its scene (all its uses), the marker's automation, the base value (next) |
| Shift+X | Remove the value where edits go (an automation, a stretch's or a scene's value) |
| Shift+L | Link the value with others: they move together (see Linked parameters); on a linked one, unlink it |
| Shift+R | Record a take from here, playing along: a new track with the current track's effects, volume, pan and output; again to stop (see Recording) |
| Shift+M | Hear the input through a new monitor track with the current track's effects, volume, pan and output; on a monitor track: off / on (see Monitoring) |
| q | Quit (refuses if there are unsaved changes) |
| Ctrl+L | Redraw the screen |

Volume, pan and parameter changes are *automation aware*: they go to
what controls the value at the current position (see "Where edits go"
below), and the status line says which: `(Talk at M15 only)`,
`(marker 6)`, nothing for the base value.

Shift+A, Shift+U, Shift+E, Shift+X and Shift+L all act on one value.  In
a parameters screen, it is the parameter selected or being adjusted.
Anywhere else, it is the current track's volume or its pan, whichever
you last changed with `=`/`-` or `j`/`k`/`l`.

### Listening to one track or one point: solo and probe

Solo and probe are two special listening modes.  They change only what
you hear: the mix itself, its export and the project file stay as they
are.

**Solo** (`s`) plays the current track alone (like a musician playing
solo) and silences all the others.  You hear it with its effects, volume
and pan.  A muted track is heard too while it is soloed.  The solo moves
with the selection: go up or down in the tracks view, and you hear each
track in turn.  Press `s` again to go back to the mix.

**Probe** (`p`) pushes the solo concept further by letting you hear a
track alone at any point along its effects, as a meter's probe on a
circuit.  In a track's effects, that point is just before the effect
selected: on the first effect, you hear the track as it was recorded.  On
the track's Output line or in the tracks view, it is the end of the
track, after all its effects.  The probe moves with the selection too,
from effect to effect and from track to track.  The status line says
where it is ("Probe: Track 2: Bass, before Compressor"), and the meters
show the level there.  Press `p` again to go back to the mix.

Only one of the two is on at a time: `p` replaces the solo with the
probe, and `s` replaces the probe with a solo of the current track.

Mutes are not a way of listening but part of the mix: they are saved with
the project, and the export follows them.

## The four top views: tracks, markers, scenes and devices

Left / Right go from one to the next.  Shift+Left / Shift+Right do it
from the screens opened from a view too (a marker's, a track's
effects...).  In all of them:

| Key | Action |
|-----|--------|
| Left / Right | The previous / next view |
| Enter | Open the selection (ESC comes back) |
| the new marker key | Create a new marker at the current playback position |

The new marker key is the key above Enter: `\` on a US keyboard.  On the
Linux console, it is the same physical key whatever the keyboard layout
(it types `<` on a Canadian French one, for instance).  In a terminal
window, MixLab cannot tell which key that is: there, it is whichever key
types `\`.

### Tracks (the main view)

Each track with its volume, pan, mute/solo and level meter; a bus says
"bus", and a track or bus going to a bus says where ("to Drums").

| Key | Action |
|-----|--------|
| Up / Down | Select the current track |
| Shift+Up / Shift+Down | Move the track in the list |
| Enter | The track's screen: its meter, its details, its effects, where it goes |
| a | Add a track (file browser) |
| :new-bus | New bus (see Buses) |
| d d | Delete the track (press twice) |
| :rename | Rename the track |
| :link-track | Link this track's parameters with another track's (see Linked parameters) |
| :duplicate | A copy of the track right after it: its file, effects, values and output |

A track's file is FLAC, MP3, Opus or WAV, mono or stereo, at any sample rate.
The first file added to a new project sets the project's sample rate, and
`:sample-rate` changes it.
WAV includes RF64 and Wave64 (`.w64`), the variants that recording programs
use for files over 4 GB.

### The master mix

The first row, Master, is all the tracks mixed together, on the way out:
what plays and what the export writes.  It takes effects as a track
does, except that its volume, pan and the master limiter always come
last, after the effects added to it.  It cannot be muted, soloed,
renamed, moved or deleted.  Its screen has its Sample rate above its
effects, which Enter changes as `:sample-rate` does, and its Output
under them (see Outputs).

The limiter keeps the mix below its ceiling (-1 dBTP by default): b on
its row, in the master mix's effects, bypasses it.  The Master row's
meter shows the mix before the limiter: above 0 dB, the limiter brings
it down, so set the Master volume by it.  The row also says what the
limiter does ("limiting -2.3dB", "limiter bypassed") and how many frames
were clipped ("clipped 241").

### Buses

A bus is a track without a file: it plays what other tracks send to it,
mixed together, through its own effects, then its volume and pan.  Send
the drums to a Drums bus to raise them all at once, or compress them
together; send voices to a bus with a reverb to put them in one room.  A
bus can go to another bus.  The master mix is a bus too, the one every
track goes to by default, with its own exceptions (see The master mix).

- `:new-bus` in the tracks view asks for its name.
- Each track's and bus's screen ends with an Output line: Enter lists
  where it can go (see Outputs).
- A bus's screen has a Sources line, which says how many tracks and sends
  the bus gathers.  Enter there lists them, and Enter on one shows it.
  Enter on the Sources shown line chooses whether they appear in the
  tracks view too.
- When you delete a bus, the tracks that went to it go where the bus
  went.

A send puts a copy of a track's sound into a bus, at its own level,
while the track still goes where it goes: voices sending to a Reverb
bus, the reverb then in one room for all.

- In a track's (or a bus's) effects, `:send` adds a send after the
  selected effect.  Placed before the volume, the send
  does not follow the volume (a console's pre-fader send); after it, it
  does.
- Its Level is a parameter like any other: adjust it, automate it,
  link it.
- On a send, `:send-elsewhere` changes where it goes (or nowhere).  Deleting the bus deletes the sends to it.
- In the master mix's effects, `:send` sends the whole mix to a bus of
  its own, to play it on another device (headphones, speakers).
- Soloing a track plays it alone, dry: its sends are not heard.
  Soloing a bus plays what reaches it.  To hear a voice with its
  reverb, put both in a common bus and solo that.

### Outputs

Each track, each bus and the master mix has an Output line at the end
of its screen; Enter lists where it can go, the same list for all:

- Master (the master mix): where every track goes by default.
- The buses it can go to (not itself, nor one it feeds already).
- Device: System default (where your system plays: it may change while
  playing, when headphones are plugged in), then each device by its name
  ("Device: Audioengine 2+").
- A file when exporting (stem).

The master mix's list has only the devices, then Silent.  Its choice is
saved with the project, except Silent (see below).  If the device chosen
is not there, the master mix plays to the system default instead, and
`:log` says so.  `:output` opens that list.  `--output` or
`MIXLAB_OUTPUT` chooses another device for one session, without changing
the project.

Silent makes the master mix silent for this session only.  The tracks
and buses that have a device of their own still play there: this lets
you rehearse a cue mix alone, for instance.  The master mix's Output
line then says "Silent, this session (saved: …)".  Choosing a device
again ends it, and the next time you start MixLab, the master mix plays
to the saved device.  `--output silent` starts MixLab that way, while
`--output none` plays nothing at all, on any device.

Only one track, bus or mix can play to a given device.  The list says
which one does ("Device: USB DAC (used by Cue)"), and refuses that
device to any other.  To hear several tracks on one device, send them to
a bus, and the bus to the device.  System default and the same device
chosen by its name count as two devices, but what plays to one is not
kept in time with what plays to the other.

A track or bus on a device of its own is a mix of its own: another pair
of headphones, for the person being recorded or for a second listener,
with sends at their own levels and its own effects.  What goes there is
not in the master mix nor in the export.  Soloing does not change it, but
muting a track does.  It stays in time with the master mix, except for
the difference between the delays of the two devices (see Lining up the
devices).  When its device is not plugged in, MixLab waits for it rather
than play to another, and `:log` says so.  Once plugged in, even while
playing, it is used as soon as PipeWire announces it.

A stem asks for a name: the export then writes that track or bus to a
file of its own, that name beside the export's file and in its format
("drums.flac"), along with the mix; the status line names the stems
written.  A stem is not in the master mix and is not heard (solo it to
listen to it).  Each stem holds a single track or bus: to put several
tracks in one stem, gather them in a bus.  To have stems that add up to
the mix, send the groups to their stem buses with sends at 0 dB at the
end of their chains, the tracks still going to the master mix.

### A track's screen: its effects

At the top, the track's name ("Track 1 - Kick", with "muted" or
"soloed" when it is) and its meter.  Under them, the track's details
(below), then the effect list: the chain in processing order, each
effect with its parameters' values where you are (Enter on an effect to
change them).  The last line is where the track goes, its Output (see
Outputs).  The screen opens on the selected effect; the details are
above it.  The volume always comes first
and cannot be moved or deleted. The pan cannot be deleted, but it moves
like the others: a mono plugin (a pitch corrector) goes before it on a
mono track.  More volume and pan effects can be added anywhere.

| Key | Action |
|-----|--------|
| Up / Down | Select a line: an effect, a detail above them, the Output below |
| Shift+Up / Shift+Down | Move the effect in the chain |
| Enter | The effect's parameters; on a detail or the Output, change it |
| a | Add an effect after the selected one; on the details, at the start |
| d d | Delete the effect |
| b | Bypass on / off, for the whole project.  To switch an effect off for a passage only, automate its On parameter, the last one |
| f | Tune the track's offset by ear (see below) |
| :rename | Rename the effect (also Enter on the name in its parameters); on the details, the track |
| Left | Back to the tracks |

Adding an effect lists the builtins, then the installed plugins by
category, with their maker; type words to narrow the list ("reverb
calf", "compressor"; still grouped by category, the closest first).
The builtin Track limiter keeps a track below its ceiling, as the
master mix's does.  The builtin Stereo to mono makes a stereo track mono.
The builtin Delay plays a track later by its time, or earlier with a
negative time.

### A track's details

Above the effects are the track's details:

- its name, which Enter changes;
- its file, and under it what the file holds ("FLAC, 24-bit, 48000 Hz,
  mono, 9:46.794");
- its offset;
- its mute and solo, which Enter on their line changes, as `m` and `s` do
  anywhere.

A bus has its name, its sources, and its mute and solo.  The master mix
has its sample rate.

Enter on the file's line opens the file browser, on the current file.
The file you choose replaces it at once, for instance with a new take or
a cleaned-up version.  The track keeps its name, its effects and its
offset, and Ctrl+Z puts the old file back.

The offset shifts the file in the project.  When it is positive, the
file starts that much later, after a silence.  When it is negative, the
beginning of the file is left out, by that much.  This lines up a
recording that was started before or after the others.

Enter on the offset's line lets you type it (in seconds, or as "12 ms").
`f`, anywhere on the screen, tunes it by ear, as for a marker: a short
loop plays around the playback position while you shift the track, and
starts again at every change.

- Insert / Delete shift the track 1 ms earlier / later, Home / End 10 ms,
  PageUp / PageDown 100 ms.
- Left / Right place the loop before, across or after the position; `,`
  and `.` change its length.
- Space starts and stops the loop, and Ctrl+arrows change its speed.
- `u` puts the offset back as it was and stays there.
- Enter keeps the new offset; ESC puts the old one back and leaves.

### Cutting a track into pieces

On a track's screen, `x` cuts the track where you hear it: it becomes
pieces.  Its details then have a Pieces line (how many, from when to
when), and Enter there lists them.  A piece can be taken out (what
follows closing the gap, or not), trimmed, moved or copied, and `:comp`
plays a passage from another take instead.  Each piece fades in and out,
its fades being effects on its screen.
`:cut-show` takes a passage out of every track at once, the markers
after it following, and `:copy-show` plays one again elsewhere; their
joins are fitted on the beat.

The list of pieces shows where each one starts and ends and its file;
under the one selected, its offset and its fades.  The piece heard is
selected, following the playback.  The screen of a piece, or of any track
with a fade, says under its file what it plays of it, fades included
("Plays: 59:15.700 to 62:46.400 (3:30.700 of the file)").

| Key | Action |
|-----|--------|
| Up / Down | Select a piece and go to its start |
| Enter | The piece's screen: its fades, its offset |
| d d | Take the piece out, what follows played earlier |
| Shift+D twice | Take the piece out, a gap left |
| x, [, ] | Cut the track, or trim the piece heard, at the position heard |
| :hear-join, :tune-join, :fit-join | The selected piece's join with the one before: heard, tuned by ear, fitted |
| :move-here, :copy-here | The selected piece, or a copy of it, starts at the position heard |
| :splice-out | Take out the passage from the marker reached to the next, in this track only |
| :comp, :comp-scene | Play that passage, or every passage where a scene is used, from another take |
| :insert-take | Play a whole take at the position heard, what follows later |
| :link-fades | One length for all the track's fades |
| :unpiece | A track left with one piece: a plain track again |
| Left | Back to the track |

### Parameters of an effect

| Key | Action |
|-----|--------|
| Up / Down | Select a parameter; above them, the effect's name |
| Enter | A number: adjust it or type it (the adjust screen); an on/off: switch it; a choice: the list; on the name: rename the effect |
| z | Reset to the plugin's default |
| t | Toggle the automation type (step/envelope) at the controlling marker |
| Left | Back to the effects |

### Adjusting a parameter

| Key | Action |
|-----|--------|
| Up / Down | Increase / decrease by a step |
| Shift+Up / Shift+Down | By ten steps |
| Ctrl+Up / Ctrl+Down | By a tenth of a step |
| Shift+Ctrl+Up / Shift+Ctrl+Down | Maximum / minimum |
| 0-9 . - + | Type the value (in its field, as shown: dB for a gain) |
| Backspace / Ctrl+U | Erase a character / all of it (Left / Right move in it) |
| Enter | Keep the value (a value typed may be outside the range); on a choice: the list |
| ESC | Put the value back as it was (its automation too), back to the parameters |

The value is in a field, with the cursor in it.  The arrows step the
value, and the field shows it.  To type a value instead, just type it:
the first character takes the place of what the field shows.  To edit
what it shows, press Left, Right or Backspace first.  A value typed takes
effect when you press Enter, or an arrow, which then steps from it.
Letters are not typed: they stay the keys available everywhere (`s`
solo, `m` mute, Shift+A automate...).

A marker's number, a time or a duration is typed the same way when
MixLab asks for one.  When it offers a name, what you type is added to
it: press Ctrl+U first to erase it.

On/off parameters show "on" or "off", choices (a reverb's room type)
their name: Up/Down go through them, Enter lists them.  Values are shown
with their unit when the plugin gives one (Hz, dB, ms, %...).

### Markers

The markers in time order, between a Start row and an End row.  The
selection is the current marker: the last one reached, following the
playback.  Markers are numbered in time order, so `g 12` goes to the
twelfth.

The digits 0-9 are quick keys, put on the markers that matter with `b`:
pressing one jumps to its marker from anywhere.  The Key column shows
them.  The Stretches column shows the stretches starting at a marker:
`Talk -> 17` (a use of the Talk scene until marker 17), `-> 4`.

| Key | Action |
|-----|--------|
| Up / Down | Select a marker and go there (Start: beginning of the project, End: its end) |
| Enter | The marker's screen |
| f | Fine-tune the marker by ear (see below) |
| :rename | Rename the marker |
| b | Quick key: then a digit puts it on the marker (taken from another marker if needed); the marker's own digit removes it |
| d d | Delete the marker, its automations and the stretches starting there |

### A marker

Its label, its time, the point automations it carries (track, effect,
parameter, value, type and ramp), the stretches starting there (their
ramps and values) and those ending there, without having to seek there.

| Key | Action |
|-----|--------|
| Up / Down | Select a line |
| Enter | Label: rename; time: type it; automation or stretch value: adjust or type it (the adjust screen); stretch: its end marker; ramp (a stretch's, or a step automation's, on the line under it): its duration |
| h | Move the marker here (current position), with its automations |
| f | Fine-tune by ear |
| b | Quick key, as in the markers list |
| t | Automation: step ramping before its marker, after it, or envelope (each press the next) |
| i / o | Ramp: inside / outside the stretch |
| c | Copy the automation to another track, or to all tracks having the same effect |
| d d | Remove the automation, the stretch, or the stretch's value |
| Left | Back to the markers |

A stretch's values show where they come from: `scene` (its scene's),
`override` (this use's own instead of the scene's), `added` (this use's
own, not in the scene).  A ramp's line says what it inherits: `(scene)`,
`(default)`, `(duration: default)`.

### Scenes

The scenes: their number of values, of uses and where they are used.

| Key | Action |
|-----|--------|
| Up / Down | Select a scene |
| Enter | The scene's screen: its name, ramps and values |
| n | New scene (empty) |
| :rename | Rename the scene (also Enter on the name in its screen) |
| d d | Delete it; its uses keep its values, as plain stretches (the mix does not change) |

In a scene's screen: on its name Enter renames it; on a ramp `i`/`o`
inside/outside, Enter its duration (empty: the default); on a
value Enter adjusts or types it (heard when the position is in one of
its uses), `d d` removes it.

### Devices

The machine's audio outputs and inputs, with what MixLab does with each;
Enter shows a device's details and what can be done with it: play the
master mix there, say how late it plays (or measure it, the microphone
held next to it: see Lining up the devices), record from it, set its
volume and its card's own controls.

## Repeat

To adjust something on a passage: `r` right after it plays it over and
over, the last 10 s heard (or the 10 s before where playback stopped),
from its start.  Everything else works as
usual meanwhile, in every view: a change to the mix is heard at once,
on the next notes.

| Key | While repeating |
|-----|--------|
| Insert / Delete, Home / End, PageUp / PageDown | Move the passage by 1 s, 8 s, 1 minute |
| , / . | Shorter / longer passage, its end kept: 2, 3, 5, 8, 10, 15, 20, 30, 45, 60 s (when not repeating: the length for the next `r`) |
| Backspace | Repeat backward / forward again |
| r | Play on: no longer repeating, playback goes on from where it is (paused: stays paused); ESC does it too where the screen does not use ESC |
| Space | Pause / play again: the passage stays repeated |

Going elsewhere (Tab, a quick key, `g`) stops repeating too, and plays
on from there.

## Speed

Ctrl+Left / Ctrl+Right play slower / faster, keeping the pitch, from
0.25x to 4x (four steps double the speed).  Ctrl+Down goes back to
normal speed, Ctrl+Up back to the speed before (in the adjust screen,
Ctrl+Up/Down step the value instead).  The header shows the
speed when it is not 1.  The speed applies to backward playback and to
the fine-tune loop too; the mix and the export are not affected.

Placing a marker precisely: slow down around the spot, Backspace to go
back if too far, the new marker key to drop the marker where it is
heard.

## Playing backward

Backspace plays backward from the current position (whether playing or
stopped); Backspace again plays forward from where it is.  Only what was
played forward (the last minutes) can be played backward: where nothing
was played, it stops, and Space plays forward from there.  After a
change to the mix, only what was played since can be played backward.
Seeking and jumping to markers work backward too.

## Fine-tuning a marker by ear

`f` in the markers view or on a marker's screen.  A short region
before, across or after the marker plays in a loop (at once if playback
was going, else with Space); every move restarts it, so the new
placement is heard right away, and the marker's automations follow the
marker as it moves.  Backspace plays the loop backward, and again
forward.  Leaving while the loop plays goes on playing normally, from
the marker.

| Key | Action |
|-----|--------|
| Insert / Delete | Move the marker earlier / later by 1 ms |
| Home / End | By 10 ms |
| PageUp / PageDown | By 100 ms |
| Left / Right | Loop before / after the marker; across it in between |
| , / . | Shorter / longer loop (0.25 to 5 s), as when repeating |
| Ctrl+arrows | Speed, as everywhere |
| Space | Start / stop the loop |
| Backspace | Loop backward / forward again |
| Tab / Shift+Tab | Next / previous marker in time (e.g. the "back down" marker of a pair) |
| u | Put the current marker back where it was |
| Enter | Keep the new positions |
| ESC | Put every marker touched back and leave |

## Marker automation workflow

First put in place what will hold the value, then adjust it: the
adjustment goes there.

1. Go to a marker (Tab/Shift+Tab, `g`, the markers view) or create one
   (the new marker key, in a top view, on a track's screen or in the
   list of its pieces).  That marker becomes the *current marker*.
2. Choose the parameter: in a parameters list (tracks -> effects ->
   parameters), the one selected; elsewhere, the current track's volume,
   or its pan if that is what you last changed.
3. Put in place what will hold its value from there, starting from the
   value it has now:
   * Shift+A: from that marker on (a *point automation*).  With a
     *step* the change happens over the ramp period (project default:
     `:default-ramp`, per automation: Enter on its Ramp line in the
     marker's screen), arriving at the marker
     (`before`, for new automations) or starting there (`after`; `t`
     switches).  With an *envelope* values are interpolated linearly
     between markers.
   * Shift+U: from that marker until a marker (Enter: the next one, or
     type its number, or `end`): a *stretch*.  After it, the parameter
     goes back to the value it would have without the stretch: its base
     value, or a point automation's.
   * Shift+S: apply a *scene* (a named set of values on any tracks)
     from that marker until a marker.  A new, empty scene is offered in
     the list.  Adjusting then changes the value for this use of the
     scene only; to change the scene itself (all its uses, or a new
     scene's first values), Shift+E to the scene first.

   Or skip this step to change what already holds the value there (the
   status line names it as you adjust; Shift+E chooses another).
4. Adjust the value: volume (`=`/`-`), pan, or the parameter's adjust
   screen.  It goes to what holds the value there: see "Where edits go"
   below.  Shift+X removes it.

### Stretches and their ramps

A stretch fades in and out over what lies beneath it.  Each of its two
ramps, entry and exit, is *outer* (outside the stretch: the entry ramp
arrives at the first marker, the exit ramp starts at the second) or
*inner* (inside: the entry ramp starts at the first marker, the exit
ramp ends at the second).  By default the entry is outer and the exit
inner: the stretch's values are there from its first marker, and what
was there is back at its second.  Their duration is the default ramp
(`:default-ramp`).  These defaults apply when neither the stretch nor
its scene sets its ramps; what the stretch sets comes before what its
scene sets.  In the marker screen, on a stretch's ramp, `i` and `o`
put the ramp inside or outside the stretch, and Enter sets its duration.

Stretches can overlap.  Where two of them set the same parameter, the
one inside the other wins; when neither is inside the other, the one
that starts later wins.

### Where edits go

At a position within a stretch giving the parameter a value, a change
goes to that stretch: for a scene's use, an *override* for this use
only.  Elsewhere it goes to the point automation controlling the value,
else to the base value.  Shift+E goes through the other possibilities
here: the enclosing stretches (also those not setting the parameter yet:
the change adds it), their scenes (the change is then for all their
uses), the point automation, the base value.

The value of an automated parameter is shown with what controls it:
`[Auto: M3 Chorus, step 1.2s after]`, `[Talk at M15 only]`.

### Linked parameters

Parameters can be linked so that they move together: the pans of a
voice's two tracks, two microphones on one source, two guitars panned
in mirror.  All the parameters of a group are equal: adjusting any of
them, automating it (Shift+A, Shift+U), giving it a value in a scene or
a stretch, changes them all.  Each follows through its own formula:
the same value, an offset (+3 dB), mirrored (a pan's L20 is the other's
R20), or a × the value + b.  Where a value would go past a parameter's
range, it stops there (the others go on).

- **Shift+L** on a parameter (see above: the one adjusted or selected,
  else the volume or pan last changed): choose the other parameter (the
  same one on the other tracks comes first; type to filter), then the
  formula.  If their values differ (base, automations, stretch or scene
  values), it asks whose to keep, and says what the other side loses.
- To add a parameter to a group, link it with any of its members.  Two
  parameters that are each in a group already cannot be linked: unlink
  one of them first.
- **Unlink**: Shift+L on a linked parameter, then the first line.  It
  keeps the group's values, and the others stay linked.
- **A whole track**: in the tracks view, `:link-track`: every parameter of the effects
  they have in common (of the same kind, in order), except the Amplitude
  (what tells two tracks of one voice apart).  One question for the
  whole track if values differ; parameters linked to others already are
  left out and named.  Effects added, removed or moved later are not
  linked: link them on their own.
- Deleting an effect takes its parameters out of their groups.

The parameters screen shows "linked with ..." on each linked parameter,
and the volume and pan keys say it on the status line.

### Turning a track off: the Amplitude effect

Muting a track (`m`) silences it for the whole project: it is a
setting, not something that changes along the song.  To silence a track
for a passage only, or fade it out and back in, use the Amplitude
effect.  The builtin Amplitude effect goes from 0% (silence) to 100% (as
it is).  Insert it where wanted and automate it like any parameter:
ramping it from 100% to 0% fades the track out to complete silence,
which lowering its volume in dB never reaches, and leaves the volume as
it was for when the track comes back.  Before a reverb, the reverb's
tail rings on.  Note that a gain lowered before a compressor is partly
made up by the compressor: -20 dB there is not off.

## Recording

Overdubs: one input at a time, played along with the project.

Shift+R records right away, with nothing set up, from the system's
default input.  The take may then land slightly late: move it with its
Offset line in the track's details (typed, or tuned by ear with `f`).
To have takes land right by themselves, set the input up first.

### Setting up the input

In the Devices view, Enter on the input to record from (a microphone,
an interface's input):

- Record: Enter chooses it, for every project (`:input` does the same).
- Latency: Enter measures how late it records, once per input.  Cable
  its interface's output into it, or hold an earbud or a speaker next
  to the microphone: MixLab plays noise (keep the volume low) until it
  hears it back.  With several outputs, measure their lags instead
  (see Lining up the devices): that also sets this input's latency, so
  there is no need to measure it here.

### Recording a take

- Select the track the take should sound like and press Shift+R:
  recording starts from the position, the project playing along
  (forward, at normal speed, even if it was not).
  Shift+R again, or Space, stops.
- The take becomes a new track next to it, with the same effects,
  volume, pan and output as the selected track (from the Master: a
  plain new track).  Its file goes into the `takes/` directory beside
  the project.
- The take is mono if the input has one channel, and stereo otherwise.
  To hear only one side of a stereo take, add the Stereo to mono effect
  and set its left and right percentages: 100 and 0 for the left side,
  0 and 100 for the right.
- While recording, the header says RECORDING and the status line shows
  the time recorded and the input's level, and says if it clips.
- Nothing can cut a take short by accident: until it ends, the keys that
  would move or change what is played (seeking, repeating, soloing,
  editing tracks and so on) do nothing, and the status line says so.  You
  can still look around the screens, change volumes, pans and mutes, and
  drop markers.
- Recording past the end of the project extends it as needed.
- If the computer cannot keep up, the sound is interrupted a moment; the
  take goes on, and the status line says where afterwards.
- The person recorded can have a mix of their own in their headphones
  (more of their voice, less of the rest, say), different from what you
  hear: make a bus (`:new-bus`), set its Output to their headphones'
  device, then add a send to it (`:send`) on each track they should
  hear, at the level they want.  See Buses and Outputs.

### Monitoring: hearing yourself through MixLab

To hear what you sing or play as you do it, through the effects your
take will have:

- Select the track whose sound you want and press Shift+M.  A monitor
  track appears next to it, with the same effects, volume, pan and
  output as the selected track (from the Master: a plain one).  The
  input is heard through it, and its meter shows the input's level.
- It is a track like the others: change its effects, add sends, mute
  it with `m`, delete it with `d`.  Its details show the input it
  hears; Enter there chooses another.  The probe (`p`) on its first
  effect lets you hear the input as it comes in.
- A microphone plugged into one side of a stereo input is heard on that
  side only.  Add the Stereo to mono effect to the monitor track, set to
  that side (left 100 and right 0, or the reverse), and pan the track as
  you like.  Takes recorded from it get the effect too; their files
  keep both sides.
- Shift+M on the monitor track turns it on/off.  Muted, it still shows
  the level and can record, but is not heard: its input stays open
  until you turn it off.
- Shift+R on the monitor track records a take: the take sounds as you
  heard it, and the monitor track stays ready for the next one.
- Its details say how late you hear yourself.  Part of it comes from
  the devices themselves: an interface's own direct monitoring
  (sometimes called sidetone mixing), if it has one, has no delay at
  all.
- It is saved with the project.  If it was on when you saved, it is on
  again when you open the project, but muted, so that opening a project
  never plays a microphone by surprise.  The status line says so: press
  Ctrl+Z right after opening to unmute it, or `m` on the track.
- A microphone heard through speakers in the same room howls: use
  headphones.  Ctrl+Space stops everything at once, from any screen:
  playback, recording and monitoring.  Ctrl+Z then turns monitoring
  back on: deal with the howl first, or mute the track with `m`.

## Lining up the devices: their lags

Every device plays a little late, and some later than the computer
knows: USB speakers with processing of their own, a headphone adapter,
Bluetooth (often 100 ms or more).  With one output for everything, its
lag does not matter, but the microphone's latency through it still
does: "Measure the lag" on that one output finds it (as the
microphone's Latency line does), and takes land where they were
played.  Lags matter when devices are mixed:

- You record while listening on another output than the one the
  input's latency was measured through: the take lands early or late
  by the difference.
- Several devices play at once (the master mix on the speakers, a cue
  mix on the singer's headphones): one is heard after the other, a
  slap-back echo between them, and whoever plays along with the later
  one plays late.

Each output's lag (how much later it plays than the quickest of them)
fixes both: the outputs are played early or late so that they are
heard together, and a take is placed by the output it was played
along with.  Lags belong to this machine, not to a project: they are
kept for every project.

Audio interfaces made for recording do best here: their inputs and
outputs run on one clock, so a lag measured once stays put.  Everyday
devices (USB speakers, headphone adapters, a laptop's own sound,
Bluetooth) each run on a clock of their own, and start a few
milliseconds sooner or later each time.  MixLab follows that for sound
cards, and lines them up within 10 seconds or so; not for Bluetooth.  Even a good interface
may play later than it says (one measured here: 15 ms), so measure it
too.

To measure them, with one microphone:

1. Choose the microphone: in the Devices view, its details, Record
   (or `:input`).
2. For each output, in its details, Enter on "Measure the lag", the
   microphone held next to it (for headphones, an earbud against the
   microphone).  It plays noise, keep the volume low, until it comes
   back steadily: a few seconds, longer for a device just woken up.
   The status line says how late it came back, and the lag that gives.
   If the project plays to other outputs too, one measurement does them
   all: each plays its own noise at the same time, so put the
   microphone where it hears every one (the headphones next to it, the
   speakers on).  This is more exact than one after the other.
3. Measure them all with the same microphone, in any order: the
   quickest gets 0, each other one how much later it plays.  This
   also sets the microphone's latency as an input, so takes recorded
   from it land right whatever output plays.

The Lag line then says, for instance, "5.8 ms after Earbud, measured
with Adapter mic".  Measure again after changing what is plugged where,
or if the noise was not found (the status line says why: too quiet, the
room too noisy, the device still settling).  Enter on Lag sets it by
hand instead: for a device no microphone can hear (a Bluetooth headset
with its own delay published, say), or to adjust by ear; Escape leaves
it as measured.

## Undo and history

Every change to the project can be undone: values, effects added or
removed, markers, automations, stretches, scenes, links, tracks.
Ctrl+Z undoes the last change, Ctrl+Y redoes it (also `:undo`,
`:redo`); the status line says what: "Undone: Bass: Volume/Gain 10.2 dB
-> 12.2 dB".  Remote control's changes are in the same history, with
who made them.

- A value adjusted several times in a row (`=` pressed five times) is
  one change, until you change something else, pause for 5 seconds or
  save.  If you put it back where it was, it does not count as a change.
  Each thing added or removed is a change of its own.
- While you adjust a value, tune markers or type, undo waits: Enter or
  Escape first.
- Mute, solo, the position, the speed and repeat are not undone (a
  track deleted comes back muted if it was).
- Undo does not stop playback.
- Undoing back to the project as saved clears the unsaved mark.
- The history lasts for the session (the last 200 changes); the backups
  of the saved project file (`<name>.~N~`, see save) keep older states.

`:history` lists the changes, the latest first, each with who made it
and when; the state now is marked `(now)`, changes undone `(undone)`,
and the last line is the project as loaded.  Enter on a line puts the
project as that change left it, undoing (or redoing) everything after it
at once; type to filter.  Nothing is lost if you then make a new change:
the changes you had undone stay in the history, and going back is listed
as a change too ("back 3 steps"), so that Ctrl+Z can still reach all of
them.

### After a crash

If MixLab stops unexpectedly (a crash, a power cut), your unsaved changes
are not lost. MixLab keeps a copy of them: 5 seconds after your last
change, and at least once a minute while you keep changing things. The
copy is a hidden file beside the project file: for `song.mixlab`, it is
`.song.mixlab.recover`. For a project never saved, it goes in
`~/.local/state/mixlab`.

The next time you open the project, MixLab asks whether to recover the
changes. For a project never saved, it asks when you next start MixLab
without a project. Recovering them counts as one change, so Ctrl+Z goes
back to the project as it was saved. Save the project to keep them. A
take being recorded at that moment is recovered too, up to where it was
cut off.

You can also leave the changes for later (Escape does that): they stay
until you recover or discard them, and MixLab asks again the next time
you open the project. Until then, your new changes are not protected.
Or you can discard them.

Saving the project, or quitting MixLab, deletes the copy.

## Commands (press `:` then type to filter, Enter to run)

`:` lists the actions of the current screen, and these commands, which
work from every screen (see Choosing from a list):

| Command | Key | Action |
|---------|-----|--------|
| save, save-as | | Save the project. The file replaced is kept as `<name>.~N~`, numbered from 1, the oldest |
| load |  | Load a project file |
| export |  | The export screen: its range, format and file, then Export (see Export) |
| goto | g | Go to a time (seconds, M:SS or H:MM:SS); `g` takes a marker number too |
| cut-show |  | Take the passage from the marker reached to the next out of every track; the markers after it move earlier with the music |
| copy-show |  | Play that passage again at another marker, in every track |
| tune-show-join |  | At a marker where the whole song was cut or copied: slide what follows by ear |
| reload-files |  | Open the tracks' audio files again, after another program changed them: MixLab does not notice by itself. The project and its unsaved changes stay as they are. Not while recording |
| sample-rate |  | The project's sample rate: the mix runs and plays at it, and exports use it unless you choose another for them. The list says how many track files are at each rate, and what PipeWire does with the master mix at each; files at other rates are resampled. Not while recording |
| default-ramp |  | Set the project's default step ramp (also the stretches' default ramps) |
| scene-from-marker |  | Make a scene of the current marker's automations; the marker becomes a use of it until a marker |
| play, pause, stop | Space (play / pause) | Play, pause, stop |
| output |  | Where the master mix plays (speakers, headphones...): at once, saved with the project; or silent for this session (see Outputs).  For one session only: `--output NAME` or `MIXLAB_OUTPUT` |
| undo, redo | Ctrl+Z / Ctrl+Y | Undo the last change / redo it |
| history |  | The changes made: go back (or forward) to any of them (see Undo and history) |
| log |  | View the log (errors and warnings end up here): Up/Down, Page Up/Down, Home/End to move; t timestamps; c clears it; w writes it to a file; ESC or Left leaves |
| quit, exit | q | Quit (refuses with unsaved changes, or while recording) |
| quit!, exit!, q! |  | Quit without saving (refuses while recording: stop the take first) |
| x |  | Save and quit (refuses while recording) |
| help, refresh | ? / Ctrl+L | Help / redraw |
| control |  | Open or close the remote control socket (see below) |
| control-undo |  | Undo the last change made through remote control, with whatever you changed since |
| dump |  | Describe what the engine plays, in the log (for troubleshooting) |

## Export

`:export` opens the export screen; Enter on a line changes it (`[…]`:
it opens a list or asks for a name), Enter on Export writes the file:

| Line | Choices |
|------|---------|
| Start | The start of the project (the default), or a marker |
| End | The end of the project (the default), or a marker; the duration is shown under it |
| Format | FLAC (the default: lossless, compressed), WAV (lossless, uncompressed), MP3 (lossy, small) or Opus (lossy, smaller than MP3 for the same quality) |
| Sample rate | The master mix's by default, or one from 44.1 to 192 kHz (MP3: 32, 44.1 or 48 kHz; Opus is always 48 kHz). At another rate than the master mix's, the plugins run at that rate, so the file may differ slightly from what you hear |
| Sample width | FLAC and WAV: 24 bits (the default) or 16; WAV: 32-bit float too |
| Dither | At 16 bits: on (the default) or off |
| Compression level | FLAC: 0 (fastest) to 8 (smallest), 5 by default |
| Bit rate | MP3: 320 kbit/s (the default), 256, 192, 128, or a variable one (V0, V2, V4). Opus: 160 kbit/s (the default), 256, 192, 128, 96 or 64; the actual rate varies around the one chosen |
| File | Its name, beside the project (the project file's by default); the extension follows the format |

MP3 and Opus export need libraries of their own (see README.md,
Install): without its library, a format shows "needs ..., not
installed" in the list. An Opus file is always
48 kHz: the mix is made at 48 kHz for it, as for any rate other than
the master mix's.
A WAV file holds at most 4 GB (about 4 hours at 24 bits
and 48 kHz, 3 in float): export longer ones to FLAC.

While it exports, the playback keys work (Space,
Backspace, the six-key block, Tab, the marker keys 0-9, repeat, speed);
the others wait until the export is done.  ESC cancels it.

The file is stereo, or mono when everything heard in it is mono: mono
tracks, none of them panned, and no effect that makes stereo, such as
most reverbs.  A muted track does not count.  Each stem is mono or
stereo on its own.  To make any mix mono, add Stereo to mono to the
master mix's effects.

When done, the status line says what the file holds: its loudness
(LUFS, as streaming services measure it), its true peak (dBTP; the
limiter keeps it at its ceiling), and the frames clipped: "Exported to
song.flac: -14.3 LUFS, true peak -1.0 dBTP, no frames clipped".  It
starts with "mono" for a mono file, whose loudness reads 3 dB lower
than that of the same sound in a stereo file.

## Remote control

Another program can read and change the running session while you work
in it: typically an assistant you chat with in another terminal, which
then applies what you ask for live.  It is off by default: start MixLab
with `--control`, or type `:control` (again to close it).  Programs talk
to it with `mixlab-ctl` (`tools/mixlab-ctl` when not installed; see
[docs/REMOTE_CONTROL.md](docs/REMOTE_CONTROL.md)).

- Its changes happen between your key presses.  While you are typing in a
  text field or adjusting a value, they wait until you are done.
- The status line says who changed what, by the name the program gives
  (`mixlab-ctl --as NAME`): "Claude: Talk at M40-41, lead gain 6 dB".
- Its changes can be undone like yours (see Undo and history).
  `:control-undo` undoes the last remote change, with whatever you
  changed since (Ctrl+Y brings yours back).
- It saves only when you ask for it, and leaves quitting to you.
- Everything is logged: each change in `:log`, and every request in a
  log file beside the project.

## Troubleshooting

* "1 new error" or "2 new warnings" in the header or on the status line:
  type `:log` to read them.
* No sound: `:output` chooses where the master mix plays, at once; or
  start with `--output "DEVICE NAME"` (`mixlab --list-outputs`
  lists them).
* "The mixengine module is not built": run `make`.
* A plugin misbehaves (silence, noise): run `mixlab-check-plugins` to
  find the broken ones (`tools/check-plugins.sh` if MixLab is not
  installed). MixLab then no longer offers them.
* "non-finite samples" in `:log` means a plugin produced invalid
  sound. MixLab replaced it with silence. The message names the plugin
  and its track.
* "Sound interrupted" in `:log`: the computer could not compute the mix
  in time.  Close other busy programs, or bypass the heaviest effects.
* "Playback paused" in `:log`: the tracks' audio could not be read in
  time.  The disk is too slow, or busy (a network share, a slow SD
  card): copy the project to a faster disk.
