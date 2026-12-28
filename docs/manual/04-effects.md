# Effects

An effect changes the sound of a track: it takes away the low end, evens
out the level, puts the sound in a room.  Every track, every bus and the
master mix has a list of them, and the sound goes through that list from
top to bottom.

- [The list of effects](#the-list-of-effects): adding, ordering,
  comparing, deleting.
- [An effect's parameters](#an-effects-parameters)
- [Changing a value](#changing-a-value)
- [Switching an effect on and off along the
  project](#switching-an-effect-on-and-off-along-the-project)
- [The builtin effects](#the-builtin-effects): what each one is for.
- [Plugins](#plugins): using the ones installed on your computer.

To learn by doing, see the lesson on [effects](../howto/05-effects.md).

## The list of effects

Enter on a track opens its screen, where the effects are listed, each with
the values it has where you are.  While you play, values that are
automated change on the screen.

### Adding an effect

**`a`** opens the list of effects, and adds the one you choose after the
selected one.  From the track's details, it goes at the start, but after
the track's volume, which is always first.  From the Output line, it goes at
the end.

The list has the builtin effects first, then the plugins installed on your
computer, by category: compressors, filters, reverbs and so on.  Type
words to shorten it: `reverb calf` finds the reverbs made by Calf.

Just after MixLab starts, it is still looking for the plugins.  The list
then opens by itself a few seconds later.

### The order of the effects

Each effect works on what the one before it gives, so their order changes
the sound.  A filter that takes the rumble away belongs before a
compressor, which would otherwise react to the rumble.

**Shift+Up and Shift+Down** move the selected effect.  You hear the change
at once.

Some effects have a fixed place:

- On a track, **Volume/Gain is always first**.  The effects after it get
  the sound at that volume: a compressor works harder on a track that is
  turned up.
- On a bus and on the master mix, **the volume and the pan are always
  last**, after your own effects.  On the master mix, the limiter follows
  them.

The volume and the pan cannot be deleted, but you can add more of either
anywhere, with `a`: the builtin Gain and Pan.

On a track, the pan can be moved.  Put a plugin made for one voice, such as
a pitch corrector, before it: as soon as the pan is not at the centre, a
mono track becomes stereo, and such a plugin would then run twice, once
for each side.

### Comparing with and without

**`b`** bypasses the selected effect, as if it were not there, and `b`
again brings it back.  Doing this while playing is the surest way to know
whether an effect helps.  The bypass holds for the whole project, is saved,
and the export follows it.

The [probe](02-listening.md#hearing-inside-a-track-the-probe) lets you hear
the sound before and after an effect, alone.

### Renaming and deleting

**`:rename`** gives the effect a name of your own, which helps when a track
has two of the same kind.

**`d`** twice deletes the effect, and its automation with it.

## An effect's parameters

**Enter** on an effect lists its parameters.  The first line is its name.

- **Enter** on a number opens the [adjust screen](#changing-a-value).
- **Enter** on a switch turns it on or off.
- **Enter** on a choice, such as the shape of a wave, opens the list of
  choices.
- **Enter** on the name renames the effect.
- **`z`** puts the parameter back to the effect's default value.
- **`t`** changes the type of the automation in effect here, between a step
  and an envelope.  It may be at an earlier marker: the status line says
  which.  See
  [Automations](05-markers-and-automation.md#automations-from-a-marker-on).

Under a parameter that something else controls, there are lines of their
own:

- one for its automation: the marker, the stretch or the scene that gives
  its value here, or else the next one that will.  **Enter** on it opens the
  screen of that marker or scene, on that value.
- one for each [envelope send](06-links-and-ducking.md#envelope-sends) that
  moves it, such as "moved by Vocal Lead, Ducking".  **Enter** on it opens the
  settings of that envelope send.
- one for what it is [linked](06-links-and-ducking.md#linked-parameters)
  with.  **Enter** on it lists all the parameters linked together.

**Left** then brings you back to the parameter.

## Changing a value

Enter on a number opens a small screen with the value in a field.  You hear
every change at once.

| Key | Action |
|-----|--------|
| Up / Down | One step up or down |
| Shift+Up / Shift+Down | Ten steps |
| Ctrl+Up / Ctrl+Down | A tenth of a step |
| Shift+Ctrl+Up / Shift+Ctrl+Down | The maximum / the minimum |
| Digits | Type a value |
| Enter | Keep the value |
| ESC | Put it back as it was |

**The step** depends on the parameter.  It is one hundredth of its range
for most, half a decibel for some gains, and a ratio for a frequency: at
1000 Hz a step is larger than at 100 Hz, so that both sound alike.

**To type a value**, just type it: the first character replaces the value
shown.  Press Left or Right first to edit the value shown instead.  What
you type takes effect with Enter.  With an arrow, it takes effect and is
then stepped from there.  Ctrl+U erases it all.

A value typed can be outside the range that the arrows reach, because some
plugins give a range that is too narrow.

When the parameter changes along the project, the screen says which of its
values you are changing.  See
[Where a change goes](05-markers-and-automation.md#where-a-change-goes).

Letters are not typed here: they keep their usual meaning, so you can still
solo the track with `s`, mute it with `m`, or automate the value with
Shift+A.

## Switching an effect on and off along the project

The last parameter of most effects is **On**.  Unlike the bypass, it can be
automated.  Use it to have an effect in the choruses only, for instance.
Going from one to the other, the sound crossfades, without a click.

A track's own volume and pan, the sends, the envelope sends, the fades and the
master's limiter have no On parameter.  To stop a send in a passage, automate
its level; for an envelope send, automate its depth.  The settings of the
fades and of the limiter cannot be automated.

## The builtin effects

They come with MixLab, and are marked "Builtin" in the list.

### Gain

A volume, in decibels.  A track's own Volume/Gain is one.  Add another
where you need to change the level at one point of the list, before a
compressor for instance.

### Amplitude

A volume from 0% (silence) to 100% (the sound as it is).  Its purpose is to
turn a track off for a passage, or to fade it out and in:

- Lowering a volume in decibels never quite reaches silence.  An Amplitude
  does.
- The track's volume stays as you set it, for when the track comes back.
- Unlike mute, it can be automated.

Placed before a reverb, it lets the end of the reverb ring on.  Do not turn
a track off by lowering a gain before a compressor: the compressor would
make up for a part of it.

### Pan

The place between left and right.  Its value goes from 0% (left) to 100%
(right), with 50% at the centre.  On a stereo track, it changes the balance
between the two sides.

### Lowpass filter and Highpass filter

A lowpass filter lets through what is below its frequency, and takes away
what is above.  It softens a harsh sound.  A highpass filter does the
opposite: it removes the rumble below a voice.  Both have one parameter,
**cutoff-freq**.

### Track limiter

The same limiter as the master mix's, for one track: it keeps the track
below its **ceiling-db**.  **release-ms** is the time it takes to come back
to the normal level.

### Clip

Cuts off everything above its level, **limit-%**.  This distorts the
sound, and that is its use.  To hold a level without distortion, use the
Track limiter.

### Stereo to mono

Makes one channel of a stereo sound, from a part of the left side
(**left-%**) and a part of the right side (**right-%**).  With 50 and 50, it
mixes both.  With 100 and 0, it keeps the left side only: this is what you
need when a microphone was recorded on one side of a stereo file.

At the end of the master mix's effects, it makes the whole mix mono.

### Delay

Plays the sound later, by **delay-ms**, up to 2 seconds.  Only the delayed sound is
heard, so it is not an echo by itself: for an echo, put it in a bus and send a copy
of the track there.

A negative time, down to -1000, plays the sound earlier.  This is possible because MixLab
reads the file in advance.

### Oscillator

Makes a steady tone, added to the sound that comes in.  Put it in a bus
that no track goes to.  Its parameters:

- **wave**: the shape, which gives the tone its colour: Sine, Triangle,
  Sawtooth up, Sawtooth down or Square.
- **freq**: the pitch, in Hz.  It goes down to one wave in 20 seconds.
- **phase**: where in its wave it starts, in degrees.  It matters only when
  two oscillators work together.
- **level-db**: how loud it is.  It starts low, at -30 dB.

A tone can be used to check speakers and headphones.  A very slow one
is not heard, but can move another parameter: see
[Following the wave](06-links-and-ducking.md#following-the-wave).

### Fade in and Fade out

They make the sound start or end at a given time, gradually.  An effect
added this way starts, or ends, at the place where you are.

- **starts-at** (Fade in): silence before this time, then the sound rises.
- **ends-at** (Fade out): the sound falls until this time, then silence.
- **length-ms**: how long the rise or the fall takes.
- **curve**: how the level goes: linear, equal power, S-curve, logarithmic
  or parabolic.  "Equal power" suits a crossfade between two different
  sounds, and "S-curve" one between two parts of the same sound.

Type a time in seconds, or in minutes and seconds: `65.5` and `1:05.5` are the
same.

Their times do not follow the markers.  To fade a track at a marker, use an
automated Amplitude instead.  To end the whole mix with a fade, put a Fade
out on the master mix.

The [pieces](08-pieces.md) of a track use these same effects at their two
ends.

### Send and Envelope send

They are added with their own commands, not with `a`: see
[Sends](03-tracks-buses-outputs.md#sends) and
[Envelope sends](06-links-and-ducking.md#envelope-sends).

## Plugins

Besides its own effects, MixLab uses the plugins installed on your computer
in the LADSPA, LV2 and CLAP formats.  A plugin's own window is not used:
all its parameters are in MixLab's list.
[RECOMMENDED_PLUGINS.md](../RECOMMENDED_PLUGINS.md) suggests some to start
with.

**The delay that some plugins add** is made up for, on every track, so the
tracks stay together.

**A plugin that needs a file**, such as a reverb that loads the recording of
a room, does not work: MixLab cannot give it one.

**A plugin with a sidechain input** can listen to another track: see
[Sidechain inputs](06-links-and-ducking.md#sidechain-inputs).

### Plugins that misbehave

Some plugins crash, or give noise instead of sound.  Run this command once
in a terminal, and again after you install new plugins:

```bash
mixlab-check-plugins
```

It tries every plugin, and MixLab no longer offers those that fail.  If
MixLab is not installed, the command is `tools/check-plugins.sh`, in its
directory.

If a plugin gives invalid sound while you work, MixLab replaces it with
silence, and `:log` names the plugin and its track.

## All the keys and commands of this chapter

In a track's list of effects:

| Key or command | Action |
|----------------|--------|
| Up / Down | Select an effect, a detail above, or the output below |
| Shift+Up / Shift+Down | Move the effect |
| Enter | Its parameters |
| a | Add an effect after the selected one |
| b | Bypass it, or not |
| d twice | Delete it |
| `:rename` | Rename it |
| Left | Back to the tracks |

In an effect's parameters:

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a parameter |
| Enter | Change it |
| z | Its default value |
| t | The automation's type at the current marker |
| `:rename` | Rename the effect |
| Left | Back to the effects |

The keys that change a value are in [Changing a value](#changing-a-value).

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
