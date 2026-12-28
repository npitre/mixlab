# Devices

This chapter documents the devices view: the speakers, headphones,
microphones and audio interfaces of your computer, what MixLab does with
each, and how to make up for the time each one takes.

What you set here belongs to this computer, not to a project, except for
where the master mix plays.

- [The devices view](#the-devices-view)
- [A device's screen](#a-devices-screen)
- [Volume and other controls](#volume-and-other-controls)
- [An input's latency](#an-inputs-latency): so that takes land where they
  were played.
- [Lining up the devices](#lining-up-the-devices): so that several devices
  are heard together.
- [Recording what an output plays](#recording-what-an-output-plays)

## The devices view

It is the last of the four top views: press Right until you reach it.  It
lists the outputs first (what plays sound), then the inputs (what
records).  Each row has the device's name, what uses it ("Master", the name
of a track or a bus, or "recording from it") and its state.  The system's
default output and input say "(default)".

The state "running" means that something plays on the device or records from
it, and "idle" or "suspended" that nothing does now.  "Not there" means that
the project uses it, but that it is not plugged in.

The list changes at once when you plug something in or out, and the status
line says what came or went.  MixLab uses PipeWire, the sound server of
most Linux systems.  If the list is empty, PipeWire is probably not running.

**Enter** opens a device's screen.

## A device's screen

It has a line for each thing there is to know or to do.  Enter on a line
does what it offers, and the line selected says what that is.

The first lines describe the device: its name, its technical name, its
state, the formats it plays, its card, whether it is the system's default,
and what uses it.

**On an output:**

- **Master**: Enter plays the master mix there.  The project remembers it,
  as with [`:output`](03-tracks-buses-outputs.md#the-device-of-the-master-mix).
- **Lag** and **Measure the lag**: see
  [Lining up the devices](#lining-up-the-devices).
- **As an input**: see
  [Recording what an output plays](#recording-what-an-output-plays).

**On an input:**

- **Record**: Enter chooses it as the input to record from, for every
  project.  `:input` does the same from any screen.
- **Latency**: see [An input's latency](#an-inputs-latency).

## Volume and other controls

The last lines of a device's screen are its controls:

- **Volume** and **Mute** are those of the system, as in its sound settings.
  The volume can go up to 150%, but above 100% the sound may distort.
- The lines that start with **"Card's"** are the controls of the sound card
  itself: the level of a microphone, its boost, an automatic gain.  Not all
  cards have them.

**Enter** on a level opens it, to change with the arrow keys or by typing.
Enter on a switch turns it on or off.  You can do this while you play, and
hear the change, but not while you record.

These controls act on the whole computer, not only on MixLab.  If an
automatic gain is on, turn it off to record music: it would keep changing
the level.

## An input's latency

When you sing along with a song, your voice reaches MixLab a little after
the note you heard: the sound takes time to go out through the headphones,
and time to come in through the microphone.  If MixLab knows this time, it
puts each take exactly where it was played.  Most devices report a part of
it.  Measuring finds the rest.

The noise plays on the same device as the input if it has an output too, such
as a headset or an audio interface.  Otherwise, it plays where the master mix
does.

1. Bring the sound of that output to the input.  Hold an earbud or a speaker
   next to the microphone, or connect a cable from the output of an audio
   interface to its input.
2. On the input's screen, press Enter on **Latency**.  MixLab plays a noise
   until it hears it come back steadily, which takes a few seconds.  Keep
   the volume low.  If the project was playing, it stops.

The line then shows the latency.  Do this once for each input: MixLab
remembers it for every project.  This also chooses the input to record
from.  **`:measure-latency`** measures the current input from any screen, but
always with the device where the master mix plays.

If you play through several devices, [measure their
lags](#lining-up-the-devices) instead, which gives this latency too.

If the measurement fails, the status line says why: the microphone hears
almost nothing, it hears something other than the noise, or the devices were
not steady yet.  In that last case, measure again.

## Lining up the devices

Every device plays a little late, and some later than others.  Bluetooth is
often late by a tenth of a second or more.  With a single output, you do not
notice.  It matters:

- **when two devices play at once**, such as your speakers and a singer's
  headphones: one is heard after the other, like an echo, and whoever plays
  along with the later one plays late;
- **when you listen on another device than the one used to measure the
  microphone's latency**: the takes land early or late.

The *lag* of a device says how much later it plays than the quickest one.
When MixLab knows the lags, it delays the others so that all are heard
together, and it places the takes accordingly.

### Measuring the lags

You need one microphone, the same for all the devices.

1. Choose it as the input to record from.
2. On an output's screen, press Enter on **Measure the lag**, with the
   microphone next to that output.  For headphones, hold an earbud against
   it.  A noise plays until it comes back steadily.  Keep the volume low.
3. Do the same for each output that you use, in any order.

If the project plays to several outputs, one measurement does them all, each
with a noise of its own.  Place the microphone where it hears all of them:
the headphones next to it, and the speakers on.  This is more exact than
measuring one after the other.

The **Lag** line then says, for instance, "5.8 ms after Earbud, measured
with Adapter mic".  The quickest device has a lag of 0.  Measure again when
you change what is connected.

### Setting a lag by hand

**Enter** on the **Lag** line lets you type it, or change it by ear with the
arrow keys.  It goes from 0 to 1000 milliseconds.  Use this for a device that no
microphone can hear.

### What to expect

Audio interfaces made for recording are the best for this: they keep the
same lag every time.  Measure them too: even a good one may play later than it
says.  Everyday devices start a few milliseconds sooner or
later each time.  MixLab follows this while playing, and lines them up
within some ten seconds.  It cannot do this for Bluetooth.

## Recording what an output plays

MixLab can record what another program plays: a call, a video, a radio
station.  On the output's screen, press Enter on **As an input**.  The output
then appears among the inputs, as "What" it "plays", and you can record from
it as from a microphone.  Enter again takes it out of the list.

MixLab's own sound plays on that output too, and would be recorded with the
rest.  Mute the tracks, or play the master mix to another device.

## All the keys and commands of this chapter

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a device, or a line of its screen |
| Enter | Open the device, or do what the line offers |
| Left | Back to the devices |
| `:output` | Where the master mix plays |
| `:input` | What to record from |
| `:measure-latency` | Measure the latency of the input |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
