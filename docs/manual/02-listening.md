# Listening

Mixing is mostly listening.  This chapter documents everything that
decides what you hear and when, without changing the mix: playing, moving
in time, repeating a passage, slowing down, playing backward, and hearing
one track alone.

Nothing in this chapter changes the project, except mute, and nothing but
mute changes what is exported.

- [Playing and stopping](#playing-and-stopping)
- [Moving in time](#moving-in-time)
- [Repeating a passage](#repeating-a-passage)
- [Speed](#speed)
- [Playing backward](#playing-backward)
- [Hearing one track alone: solo](#hearing-one-track-alone-solo)
- [Hearing inside a track: the probe](#hearing-inside-a-track-the-probe)
- [Mute](#mute)
- [The level meters](#the-level-meters)

To learn by doing, see the lessons on
[listening](../howto/02-listening.md) and on
[working by ear](../howto/06-by-ear.md).

## Playing and stopping

**Space** plays, and Space again pauses where you are.  Playing goes on
from the point you last heard, or from the start if you were at the end.

At the end of the project, the playback stops by itself.  If the project has
no audio file, but an oscillator in a bus or in the master mix, the playback
goes on until you stop it.

`:play` and `:pause` are commands for the same thing.  `:stop` stops the
playback and goes back to the start of the project.

## Moving in time

The six keys above the arrow keys move in time.  The top row goes back,
and the bottom row goes forward.  Here they are as on
the keyboard:

|              | 1 second | 8 seconds | 1 minute |
|--------------|:--------:|:---------:|:--------:|
| **Backward** |  Insert  |   Home    |  PageUp  |
| **Forward**  |  Delete  |    End    | PageDown |

They work playing or paused, and playing goes on from the new place.  The
header shows the new time.

Many laptops do not have these six keys, or hide them behind an Fn key.  Six
letters do the same with Shift, and they are arranged in the same way:

|              | 1 second | 8 seconds | 1 minute |
|--------------|:--------:|:---------:|:--------:|
| **Backward** | Shift+F  |  Shift+G  | Shift+H  |
| **Forward**  | Shift+V  |  Shift+B  | Shift+N  |

F is the key with a small bump, under the left index finger.  These letters
work wherever this manual gives the six keys to move in time or to tune
something by ear.  They do not replace Home, End, PageUp and PageDown in
lists, in the help, in the log or while you type.

**`g`** asks where to go, and lists the markers:

- Type a time.  It has a colon or a decimal point: `2:10` is 2 minutes
  10 seconds, `1:05:30` is 1 hour 5 minutes 30 seconds, and `12.5` is
  12.5 seconds.
- Or type a marker's number.  A number alone is always a marker.
- Or type a part of a marker's name, to shorten the list.
- Or choose with **Up and Down** in the list, which starts at the marker
  where you are.

Then press **Enter**.  ESC goes nowhere.

**`:goto`** asks for a time only, and there a number alone is a number of
seconds.

[Markers](05-markers-and-automation.md#going-to-a-marker) are the other
way to move: Tab, Shift+Tab, and the keys 0 to 9.

## Repeating a passage

Repeating keeps a passage playing over and over while you work on it.
Everything else goes on working: change a value, open another track,
bypass an effect, and you hear the difference each time around.

**`r`** repeats what you just heard: the last 10 seconds before the point
where you are.  Press it right after the passage you want to work on.
Press `r` again to stop repeating: the playback goes on from where it is.
ESC does the same from a top view.

While a passage repeats:

- **`,` and `.`** make it shorter or longer, from 2 seconds to 1 minute.
  Its end stays in place.
- **The six time keys** move it earlier or later.
- **Space** pauses, and Space again goes on repeating.
- Going to a marker or a time leaves the repeat.

`,` and `.` also work before you press `r`: they choose the length of the
next repeat.

## Speed

Slowing down lets you hear the detail of a fast passage, or find the
exact place where something starts.  Speeding up gets you through a long
recording.  The pitch stays the same.

- **Ctrl+Left** plays slower, and **Ctrl+Right** faster.  Four steps halve
  or double the speed.  The slowest speed is a quarter of the normal one,
  and the fastest four times.
- **Ctrl+Down** goes back to normal speed.
- **Ctrl+Up** goes back to the speed you had before.

The header shows the speed while it is not normal.  It is not saved, and
an export is always at normal speed.

## Playing backward

**Backspace** plays backward from where you are, and Backspace again plays
forward.  Its main use is to find the very start of a sound: go slightly
past it, play backward, and stop as soon as it is gone.

A mix cannot be computed backward, because of reverbs and compressors.  So
MixLab plays back what you heard while playing forward, which it keeps for
the last few minutes.  This has two consequences:

- You can only go backward over what you have just played forward.
- When you change the mix, what was kept is no longer right and is
  forgotten.  If you were playing backward, the playback turns forward
  again.  Turning a solo or the probe on or off does this too.

While a passage repeats, there are no such limits: Backspace repeats it
backward, even after a change.

## Hearing one track alone: solo

**`s`** plays the current track alone, as it sounds in the mix: with its
effects, its volume and its pan.  Press `s` again to hear the mix.

**The solo follows the selection.**  In the tracks view, press Up or Down
and you hear the next track alone.  This is a quick way to go through all
the tracks.  There is never more than one track soloed.

What you hear depends on what you solo:

- **A track** is heard dry.  What it sends to a reverb bus is not heard.
- **A bus** is heard with everything that reaches it, sends included.  To
  hear a voice with its reverb, send both to a common bus, and solo that
  bus.
- **A muted track** is heard while it is soloed, and is silent again
  afterwards.

The master mix cannot be soloed, as it is every track already.

Solo is not saved, and does not change what is exported.  Tracks that play
on a device of their own (see
[Outputs](03-tracks-buses-outputs.md#outputs)) are not affected by it: the
singer's headphones keep their mix while you solo something.

## Hearing inside a track: the probe

The probe goes further than the solo: it lets you hear a track at any
point of its effects.  Its name comes from the probe of a measuring
instrument, which you move from one point of a circuit to another.  Use it
to hear what one effect does, or to find which one makes a noise.

**`p`** turns it on and off.  Where you hear depends on what is selected:

- **On an effect**, or in its parameters, you hear the sound just before
  that effect.  On the first effect, you hear the recording itself.
- **On a track's Output line**, on its details or in the tracks view, you
  hear the end of the track, after all its effects.

The probe follows the selection.  In a track's effects, press Down to hear
the sound after the effect, and Up to hear it before: this is how to
compare.  The status line says where the probe is ("Probe: Track 2: Bass,
before Compressor"), and the meters show the level at that point.

There is one listening mode at a time: `p` replaces a solo with the probe,
and `s` replaces the probe with a solo.

## Mute

**`m`** silences the current track, and `m` again brings it back.  A muted
bus silences everything that goes through it.

Unlike solo and probe, mute is a part of the mix: it is saved with the
project, and the export follows it.  It holds from start to end.  To
silence a track for a passage only, use an [Amplitude
effect](04-effects.md#amplitude).

If you mute the track that is soloed, its solo ends and you hear the
others.  The master mix cannot be muted.

## The level meters

Each row of the tracks view shows the track's level after its effects, its
volume and its pan.  At the top of a track's screen, its meter is larger.
Levels are in decibels: 0 dB is the loudest a file can hold, and lower
levels are negative.

The Master row shows the level before the
[limiter](03-tracks-buses-outputs.md#the-limiter).

## All the keys and commands of this chapter

They work everywhere, unless noted.

| Key or command | Action |
|----------------|--------|
| Space | Play or pause |
| Backspace | Play backward, or forward again |
| Insert / Delete | Back / forward by 1 second |
| Home / End | Back / forward by 8 seconds |
| PageUp / PageDown | Back / forward by 1 minute |
| Shift+F / Shift+V | The same as Insert / Delete |
| Shift+G / Shift+B | The same as Home / End |
| Shift+H / Shift+N | The same as PageUp / PageDown |
| g | Go to a marker or to a time |
| r | Repeat what was just heard, or stop repeating |
| , / . | Repeat a shorter / longer passage |
| Ctrl+Left / Ctrl+Right | Slower / faster |
| Ctrl+Down | Normal speed |
| Ctrl+Up | Back to the previous speed |
| s | Solo the current track |
| p | Probe |
| m | Mute the current track |
| `:play`, `:pause` | Play, pause |
| `:stop` | Stop, and go back to the start |
| `:goto` | Go to a time |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
