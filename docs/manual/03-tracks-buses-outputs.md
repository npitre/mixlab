# Tracks, buses and outputs

A mix is made of tracks.  Each one plays a recording through its effects,
and its sound then goes somewhere: to the master mix, or first through a
bus that gathers several tracks.  This chapter documents tracks and buses,
and every place where their sound can go.

- [Tracks](#tracks): adding, naming, ordering and deleting them.
- [Volume and pan](#volume-and-pan)
- [A track's screen](#a-tracks-screen): its details, its effects, its
  output.
- [The offset](#the-offset): playing a track earlier or later.
- [Buses](#buses): treating several tracks as one.
- [Sends](#sends): a copy of a track's sound to another place.
- [The master mix](#the-master-mix) and [its limiter](#the-limiter).
- [Outputs](#outputs): the master mix, buses, devices, stems, nowhere.

To learn by doing, see the lessons on
[balancing](../howto/03-balancing.md) and on
[buses and sends](../howto/07-buses.md).

## Tracks

A track plays one audio file: FLAC, WAV, MP3 or Opus, mono or stereo, at
any sample rate.  Large WAV files in the RF64 and Wave64 formats work too.
A track can also be cut into [pieces](08-pieces.md), which can come from
several files.

### Adding a track

In the tracks view, **`a`** opens the list of files.  The new track goes at
the end of the list, and is named after its file.  In a project that has a
file already, the list opens in the project's directory.

Recording also makes tracks: see
[Recording](07-recording.md#recording-a-take).

### Naming, ordering, deleting

- **`:rename`** changes the current track's name.
- **Shift+Up and Shift+Down** move the track in the list.  The order is
  only for you: it does not change the sound.
- **`d`** twice deletes the track.  Its audio file stays on the disk.

### Copying a track

**`:duplicate`** makes a copy right after the track, with the same file,
offset, effects, values and output.  Its automation is copied too.  It is
useful to blend two versions of one recording: make a copy, then give it
the other file.  If the track goes to a stem or to a device of its own, the
copy goes to the master mix, as only one track can use these.

Only a track that plays a file can be copied: not a bus, nor a track made
of pieces.

## Volume and pan

These keys change the current track from any screen:

- **`=`** or **`+`** raises the volume by 1 dB, and **`-`** lowers it.
- **`j`** pans to the left and **`l`** to the right.  **`k`** goes back to
  the centre.

The volume and the pan are effects of the track, Volume/Gain and Pan, and
these keys are shortcuts for them.  To type an exact value or to take
smaller steps, open the effect (see
[Changing a value](04-effects.md#changing-a-value)).

A pan is shown as C at the centre, L20 to the left or R35 to the right, up
to L50 and R50.

When the volume or the pan changes along the project, the status line
says which of its values the key changed: see
[Where a change goes](05-markers-and-automation.md#where-a-change-goes).

## A track's screen

**Enter** on a track opens its screen.  From top to bottom, it shows the
way the sound goes:

1. **Its name and its meter.**
2. **Its details**, a line each:
   - **Name**: Enter renames the track.
   - **File**: what the file holds is shown under it.  Enter chooses
     another file.
   - **Offset**: see [below](#the-offset).
   - **Mute** and **Solo**: Enter switches them, as `m` and `s` do.
3. **Its effects**, in the order the sound goes through them (see
   [Effects](04-effects.md)).
4. **Its Output**: where the sound goes.  Enter chooses another place (see
   [Outputs](#outputs)).

Up and Down move between all these lines.  The screen opens on an effect,
so press Up to reach the details.

Some tracks have other details:

- A track cut into pieces has a **Pieces** line instead of its file and
  its offset, as each piece has its own.  Enter lists them.
- A bus has **Sources** and **Sources shown**.
- A monitor track has **Input** and **Monitor**.
- The master mix has its **Sample rate** only.

### Playing another file

Enter on the File line replaces the track's recording at once.  The
track keeps its name, its effects, its offset and its automation.  Use it
for a version of the recording that was cleaned up or repaired with
another program.  Ctrl+Z puts the old file back.

## The offset

The offset plays a track later or earlier than the others.  Use it to line
up a recording that was started before or after the rest, or to correct a
microphone that was far from its source.

- A positive offset starts the file that much later, after a silence.
- A negative offset leaves out the beginning of the file, by that much.

**Enter** on the Offset line lets you type it: `0.25` is a quarter of a
second, `44:06.5` is 44 minutes and 6.5 seconds, and `-12 ms` is 12
milliseconds earlier.

**`f`**, anywhere on the track's screen, tunes it by ear.  A short loop
plays from the place where you are, all the tracks together, and starts
again at every change.  If the project is stopped, press Space to start the
loop.

- **Insert and Delete** shift the track 1 millisecond earlier or later,
  **Home and End** 10 milliseconds, **PageUp and PageDown** 100.
- **Left and Right** place the loop before, across or after where you are.
- **`,` and `.`** make the loop shorter or longer.
- **Space** stops the loop and starts it again.  **Backspace** plays it
  backward, and **Ctrl+Left and Ctrl+Right** change its speed.
- **`u`** puts the offset back as it was, and stays on the screen.
- **Enter** keeps the new offset.  **ESC** puts the old one back.

## Buses

A bus is a track without a file.  It plays what other tracks send to it,
mixed together, through its own effects, its own volume and its own pan.
It is used:

- **To set several tracks at once**: raise all the drums with one key, or
  put one compressor on all the voices.
- **To share an effect**: one reverb for several tracks.
- **To make another mix**, for a singer's headphones for instance.

**`:new-bus`**, in the tracks view, asks for its name.  A bus is a row of
the tracks view like the others.  It can be renamed, moved, muted, soloed
and deleted in the same way, and it can go to another bus.

To put a track in the bus, choose the bus on the track's
[Output](#outputs) line.

On a bus, the volume and the pan come last, after the effects you add.

### What reaches a bus

On a bus's screen, the **Sources** line says how many tracks and sends come
to it.  Enter lists them, and Enter on one opens its track, on its Output
line or on its send.

The **Sources shown** line decides whether the tracks that go to the bus
have a row in the tracks view.  Choose "here only" to shorten a long
list: the tracks are then found on the bus's screen.

### Deleting a bus

When you delete a bus, the tracks that went to it go where it went, and the
sends to it are deleted.

## Sends

A track goes to one place.  A *send* takes a copy of its sound to another
place as well, at a level of its own.

The usual example is a reverb.  Make a bus with a reverb that gives only
the reverberated sound.  Then, on each voice, add a send to that bus.  The
voices are all in the same room, and each one has its own amount of
reverb.

On a track's screen, **`:send`** adds a send after the selected effect.  It
asks for the bus, and starts at 0 dB.  The send is then a line among the
effects, "Send to Reverb", with one parameter: its level.  You can
automate it as any other.

**Where the send is matters.**  It copies the sound as it is at that
point:

- After the volume, the copy follows the volume: when you lower the
  voice, its reverb goes down too.  This is what you want for a reverb.
- An Amplitude effect placed after the send lowers the track's own sound
  without touching the copy.  The voice then sounds farther away.

On a track, the volume stays first, so a send always comes after it.  On a
bus and on the master mix, the volume comes last, so a send among the
effects comes before it.

**`:send-elsewhere`**, on a send, changes where it goes, or makes it go
nowhere for now.  `b` bypasses it, and `d` twice deletes it.

From the master mix, a send takes the whole mix to a bus of its own.  Use
it to play the mix on another device at the same time:

1. Make a new bus, that nothing else goes to.
2. Add the send on the Master's screen, and choose that bus.
3. Choose the device on the bus's Output line.  Until then, the bus goes
   nowhere.

Such a bus cannot be soloed, and it is not exported.

A send can also feed the sidechain input of a plugin: see
[Sidechain inputs](06-links-and-ducking.md#sidechain-inputs).

## The master mix

The first row of the tracks view, Master, is everything mixed together: it
is what plays, and what the export writes.  It is a bus where every track
goes unless you choose otherwise.

It takes effects as a bus does.  Its volume, its pan and its limiter
always come last, in that order.  It cannot be muted, soloed, renamed,
moved or deleted.

The Master row also says what the limiter does ("limiting -2.3dB",
"limiter bypassed"), and how many samples were cut off since you started
playing ("clipped 241").

### The limiter

A file or a device cannot go above 0 dB.  Beyond that, the sound is cut
off, which is heard as a crackle.  The limiter at the end of the master mix
prevents this: when the sound would go above its ceiling, it turns it down
for an instant.

Its settings are in the Master's effects:

- **ceiling-db** is the level it never goes above.  It is -1 dB at first,
  which leaves a margin for MP3 and other formats that change the peaks a
  little.
- **release-ms** is the time it takes to come back to the normal level.

The limiter is there for the odd peak.  If the Master row says "limiting"
all the time, the mix is too loud: lower the Master volume.  The Master's
meter helps, because it shows the level before the limiter.

`b` on the limiter bypasses it.  The limiter's settings cannot be
automated.

## Outputs

The last line of every track's, bus's and master mix's screen is its
**Output**.  Enter lists where it can go:

- **Master**: the master mix.  This is where every track goes at first.
- **A bus**, by its name.  A bus cannot go to itself, nor to a bus that
  comes to it.
- **Device**: a device of its own, such as a pair of headphones.
- **A file when exporting (stem)**: a file of its own.
- **Nowhere**, for a bus: see below.

A track goes to only one of these places.  To take its sound to several,
use [sends](#sends).

### The device of the master mix

The master mix goes to a device: "System default" is where your computer
plays, which changes by itself when you plug in headphones.  You can
choose a given device instead.  **`:output`** opens the same list from any
screen.

The choice is saved with the project.  If the device is not there the next
time, the master mix plays to the system default, and `:log` says so.

**Silent**, in that list, plays the master mix nowhere, for this session
only.  The tracks and buses that have a device of their own still play.
Use it to listen to a singer's mix alone, for instance.  To end it, choose
a device again.

### A device of its own

A bus that goes to a device of its own is a second mix.  Its main use is to
give the person being recorded a mix that suits them: see
[A mix for the person recorded](07-recording.md#a-mix-for-the-person-recorded).

What goes to such a device is not in the master mix, nor in the export.
Solo does not change it.  Mute does.

Only one track, bus or mix can play to a given device.  The list says
which one uses it.  To play several tracks on one device, send them to a
bus, and the bus to the device.  Do not choose both "System default" and the
same device by its name.  When MixLab sees that they are one device, the
second track or bus goes to the master mix instead, and `:log` says so.

When the device is not plugged in, MixLab waits for it and plays nothing in
its place.  Once plugged in, it is used at once, even while playing.

Two devices rarely play at exactly the same time.  See
[Lining up the devices](09-devices.md#lining-up-the-devices).

### Stems

A *stem* is a part of the mix in a file of its own: the drums, the voices.
Stems are asked for by whoever finishes the mix with other tools, or needs
the music without the voice.

Choose "A file when exporting (stem)" and give it a name.  The next export
writes that track or bus to its own file, beside the file of the mix.

A track that goes to a stem is **not in the master mix any more**, and you
do not hear it.  Solo it to listen to it.  To have a stem and keep the
track in the mix, make a bus that goes to the stem, and add a send to that
bus at the end of the track's effects.

Each stem holds one track or bus.  To put several tracks in a stem, gather
them in a bus first.

### Nowhere

A bus can go nowhere: it is then not heard at all.  This is useful when
the bus is there only to move something else, as the slow oscillator that
makes a tremolo (see
[Following the wave](06-links-and-ducking.md#following-the-wave)).

## All the keys and commands of this chapter

Everywhere:

| Key or command | Action |
|----------------|--------|
| = or + / - | Volume up / down |
| j / l | Pan to the left / right |
| k | Pan to the centre |
| m / s | Mute / solo |
| `:output` | Where the master mix plays |

In the tracks view:

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a track |
| Shift+Up / Shift+Down | Move it in the list |
| Enter | Open it |
| a | Add a track |
| d twice | Delete it |
| `:new-bus` | Make a bus |
| `:rename` | Rename it |
| `:duplicate` | Copy it |
| `:link-track` | Link its parameters with those of other tracks (see [Linking whole tracks](06-links-and-ducking.md#linking-whole-tracks)) |
| `:duck` | Lower something else while it is heard (see [Ducking](06-links-and-ducking.md#ducking)) |
| `:comp` | Choose by ear which take plays a passage (see [Comping](08-pieces.md#comping-the-best-of-several-takes)) |

On a track's screen, besides the keys of [the effects](04-effects.md):

| Key or command | Action |
|----------------|--------|
| Enter | Change the detail or the output selected |
| f | Tune the offset by ear |
| `:send` | Add a send after the selected effect |
| `:send-elsewhere` | Change where the selected send goes |
| Left | Back to the tracks |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
