# Recording

MixLab records one input at a time while the project plays: a voice added
to a song, a part played again, a sentence to replace in a reading.  It can
also record with nothing to play along with.

- [Choosing the input](#choosing-the-input)
- [Recording a take](#recording-a-take)
- [Several takes](#several-takes)
- [Recording a passage again](#recording-a-passage-again): Shift+P.
- [Hearing yourself through MixLab](#hearing-yourself-through-mixlab)
- [A mix for the person recorded](#a-mix-for-the-person-recorded)

To learn by doing, see the lessons on [recording](../howto/12-recording.md),
[replacing a sentence](../howto/14-comping.md) and
[recording along a song](../howto/16-overdubs.md).

## Choosing the input

**`:input`** lists what MixLab can record from.  The choice is kept on this
computer, for every project.  If you choose nothing, MixLab records from the
system's default input.

An input always records a little late.  The delay is small, but enough to
put a take behind the music.  **Measure it once for each input**, and
MixLab places every take where it was played: see
[Latency](09-devices.md#an-inputs-latency).

Set the level of the microphone on its device, or in the [devices
view](09-devices.md#volume-and-other-controls).  Leave a margin: a voice
that is recorded too low can be turned up later, but one that clips is
spoiled.

## Recording a take

1. Select the track that the take should sound like.
2. Go a few seconds before the place where you want to start.
3. Press **Shift+R**.  The project plays, and the input is recorded.
4. Press **Shift+R** again, or **Space**, to stop.

There is nothing to arm or prepare.  Recording always plays forward at
normal speed: a repeat, another speed or playing backward ends first.

While recording, the header says RECORDING.  The status line shows how long
the take is, and the level of the input, and says if it clips.

### What a take becomes

A take is a new track, right after the one it was made from.  It has the
same effects, values, automation and output, so you hear it as it will be in
the mix.  From a track named Bass, it is "Bass take 1", then "Bass take 2".

- From the **Master** row, the take is a plain track at the end of the
  list, named "Take 1".
- From a track that has a device of its own or goes to a stem, the take
  goes to the master mix, as only one track can use these.
- You cannot record from a bus.
- Fades are not copied, as they would silence a take made elsewhere.

If you select another track while recording, the take gets the effects and
output of that one instead.  This does not apply to a take recorded from a
monitor track, nor to Shift+P.

The sound is recorded as it comes in, without any effect, in a FLAC file.
The files are in the `takes` directory, beside the project.  MixLab never
overwrites or deletes one: Ctrl+Z removes the track, and its file stays.

The take is mono if the input has one channel, and stereo otherwise.  If the
microphone is on one side only, add [Stereo to
mono](04-effects.md#stereo-to-mono) to the take.

### What you can do meanwhile

Only what cannot spoil the take works.  You can go from one view to another,
select another track, leave a screen, read the help with `?`, change volumes
and pans, mute, and put a marker where something happens with the [new marker
key](05-markers-and-automation.md#making-a-marker).  Any other key is refused,
and the status line says so.  Enter and `:` are among them, so open the screen
you need before you record.  In the markers view and in the list of pieces, Up
and Down are refused too, as they would move the playback.

Recording past the end of the project makes the project longer.

### If something goes wrong

If the computer cannot keep up, the sound is interrupted for a moment, and
the take goes on.  When you stop, the status line says where to listen
again.

If MixLab or the computer stops during a take, what was recorded is not
lost: see [After a crash](11-undo-and-trouble.md#after-a-crash).

## Several takes

Record as many as you like: each is a track of its own.  To choose:

- **Keep one**: mute the others with `m`, or delete them with `d` twice.
- **Keep the best parts of several**: play each passage from the take that
  suits it.  See [Comping](08-pieces.md#comping-the-best-of-several-takes).

## Recording a passage again

When one line went wrong, you can record that line again, in place, as many
times as you need.  Musicians call this punching in.

1. Put a marker where the passage starts and one where it ends.
2. Select the track, and go to the first marker.
3. Press **Shift+P**.  MixLab goes back 4 seconds, plays, and records.  You
   hear the track up to the first marker, then silence in its place, then
   the track again after the second marker.  Everything else plays on.
4. Press **Space** or Shift+R to stop.

The passage now plays from what you recorded, and you are back at the first
marker.  Press Space to listen, or Shift+P to try again.

**Trying again.**  After listening, Shift+P records the same passage
again, however far you listened past its end.  To record another passage, go
to its marker first, with Tab for instance: playing past it is not enough.
The status line says which passage is recorded.

**Hearing yourself.**  To hear yourself with the effects meanwhile, press
[Shift+M](#hearing-yourself-through-mixlab) on the track first.  This
selects the monitor track, so select the track to record again before you
press Shift+P.

**Starting over.**  If you stumble, press Shift+P while recording.  That try
is dropped, and a new one starts at once.

**Going too far.**  Recording does not stop at the second marker: it goes on
until you stop it.  The passage still ends at the marker, but what you
recorded after it is kept in the file.  If it is better than the old sound,
move the end of the passage later with
[`:tune-join`](08-pieces.md#moving-a-join-by-ear), on the piece that follows.

**Stopping early.**  If you stop before the second marker, the old sound
takes over from there.  If you stop before the first marker, nothing
changes.

**Coming back to an earlier try.**  Ctrl+Z puts back what was there before
the last one.  [`:comp`](08-pieces.md#comping-the-best-of-several-takes)
lets you hear all the tries that you neither dropped nor undid, one after the
other, and keep the best.

The track is cut into [pieces](08-pieces.md) by this.  Shift+P needs a track
that plays a file, and a second marker after the one where you are.

## Hearing yourself through MixLab

*Monitoring* is hearing the microphone while you sing or play.  Through
MixLab, you hear yourself with the effects that your take will have.

Use headphones.  A microphone that hears its own sound from a speaker howls.
If this happens, **Ctrl+Space** stops everything at once.

Select the track whose sound you want, and press **Shift+M**.  A *monitor
track* appears beside it, with the same effects, volume, pan and output.
From the Master row, it is a plain one.

It is a track like the others, except that it plays the input instead of a
file.  You can change its effects, add sends, mute it and delete it.  Its
meter shows the level of the input.

- **Shift+M** on the monitor track turns it off, and on again.  Only one
  monitor track is on at a time: turning one on turns the other off.
- **Shift+R** on it records a take that sounds as you heard it.  The monitor
  track stays ready for the next one.
- **`m`** mutes it: you no longer hear the input, but its meter still
  works, and you can still record.
- **Input**, in its details, chooses what it plays.
- **`p`** on its first effect lets you hear the input as it comes.

A microphone plugged into one side of a stereo input is heard on that side
only.  Add [Stereo to mono](04-effects.md#stereo-to-mono) to the monitor
track, set to that side.  The takes recorded from it get the effect too.

### The delay

You hear yourself a little late.  The status line and the monitor track's
details say by how much.  A part of the delay comes from the devices, and
MixLab cannot remove it.  If your audio interface can play the microphone
directly in the headphones, it does so without delay, but without the
effects either.

### Opening a project with a monitor track

If it was on when you saved, it is on when you open the project, but muted,
so that a microphone is never heard by surprise.  Press `m` on it to hear
it, or Ctrl+Z right after opening.

## A mix for the person recorded

The person who sings often needs to hear something else than you: more of
their own voice, less of the rest.  This is called a *cue mix*.  They need
headphones on a device of their own.

1. Make a bus with `:new-bus`, and name it "Cue".
2. On its [Output](03-tracks-buses-outputs.md#a-device-of-its-own) line,
   choose their headphones.
3. On each track they should hear, add a
   [send](03-tracks-buses-outputs.md#sends) to Cue, and set its level.
4. For them to hear themselves, add a send to Cue on the monitor track.

What goes to Cue is not in your mix, and not in the export.  You can solo
tracks for yourself without changing what they hear.

Their headphones and yours may not play at exactly the same time.  See
[Lining up the devices](09-devices.md#lining-up-the-devices).

## All the keys and commands of this chapter

They work everywhere, except the new marker key: it works in the four top
views, on a track's screen and in the list of its pieces.

| Key or command | Action |
|----------------|--------|
| Shift+R | Record a take, or stop |
| Shift+P | Record the passage again.  While recording: start over |
| Shift+M | Hear the input through a new monitor track.  On a monitor track: off or on |
| Space | Stop recording |
| Ctrl+Space | Stop everything, monitoring too |
| The [new marker key](05-markers-and-automation.md#making-a-marker) | Put a marker while recording |
| `:input` | Choose the input |
| `:measure-latency` | Measure how late the input records |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
