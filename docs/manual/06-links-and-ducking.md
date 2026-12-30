# Links, ducking and envelope sends

This chapter documents the ways one thing can move another:

- [Linked parameters](#linked-parameters): several parameters that keep the
  same relation, whichever one you change.
- [Ducking](#ducking): the music goes down by itself while someone speaks.
- [Envelope sends](#envelope-sends): any parameter moved by the loudness of
  a sound, or by its wave.
- [Sidechain inputs](#sidechain-inputs): a plugin that listens to another
  track.

To learn by doing, see the lessons on [linking](../howto/10-linking.md),
[ducking](../howto/21-ducking.md) and
[oscillators](../howto/22-oscillators.md).

## Linked parameters

Some values belong together: the pans of two backing vocals, one on each
side, or the volumes of two microphones on one guitar.  Linked, they move
together.  You can change any of them: there is no main one.

A link holds everywhere: for the base value, the automations, the stretches
and the scenes.

### Linking two parameters

1. Open the effect, and select the first parameter.  In the tracks view and
   in a track's list of effects, Shift+L takes the volume or the pan,
   whichever you changed last.
2. Press **Shift+L**.
3. Choose the other parameter in the list.  The same parameter of the other
   tracks comes first.  Type to shorten the list: `backing pan`.
4. Choose how the two are related:
   - **Same value**: both are always equal.
   - **Mirrored**: one goes up as the other goes down.  For two pans, one
     goes left as the other goes right.  It is offered when both have the
     same range.
   - **Offset**: the other is this one plus a number that you type, such as
     `-3`.
   - **Custom**: the other is *a* times this one, plus *b*.  You type the
     two numbers, with a space between them: `0.5 -3`.
5. If their values differ, MixLab asks which to keep, and says what the
   other side loses: its value, its automations, its values in scenes.

To link a third parameter, link it with either of the two.  Two parameters
that already belong to different groups cannot be linked: unlink one first.

If a value would go past the end of a parameter's range, that parameter
stops there, and the others go on.

The parameters screen says "linked with..." under each one, and so does the
status line when you use the volume and pan keys.

### The list of linked parameters

Press **Shift+L** on a linked parameter, or **Enter** on the "linked with..."
line under it.  A screen lists all the parameters linked together, each
with its value where you are.  The one you came from is first, and the others
say how they follow it.

- **Enter** opens the track of the selected one, on its effect.  Left comes
  back.
- **`v`** changes its value.  The others follow.
- **`t`** changes how it follows the first one: same value, mirrored, offset
  or custom.  The first one keeps its values.
- **`a`** links one more parameter.
- **`d`** twice unlinks the selected one.  It keeps its values, and the others
  stay linked.

### Linking whole tracks

When one voice is on two tracks, all their effects should match.  In the
tracks view, **`:link-track`** links the current track with others: every
parameter of the effects they have in common, in order, with the same
value.  It lists the other tracks, each with a box: **Space** ticks the one
selected, **`*`** ticks them all but the Master, and **Enter** links all those ticked (see
[Choosing several in a list](01-screens-and-projects.md#choosing-several-in-a-list)).
If any value differs, it asks once, for all of them, which track's to keep.

The pieces of a track are not listed: link the track, and all its pieces are
heard through it.

The tracks already linked are ticked when the list opens.  Untick one to
unlink it: it keeps its values.  If only some parameters are linked, such as
a pan linked with Shift+L, the track is not ticked, and its row says how
many are.  Tick it to link the others too.

The Amplitude effect is left out, because it is what tells the two tracks
apart: it chooses which of them is heard.  Parameters that are linked with
others already are left out too, and the status line names them.

An effect that you add later is not linked by itself.  When you delete an
effect, its parameters leave their links, and the others stay linked.

## Ducking

Ducking lowers one sound while another is heard: the music under a voice, or
the bass at each stroke of the kick drum.

**`:duck`**, on a track or a bus, asks what to lower while that one is
heard.  Choose a track or a bus.  To lower several tracks, put them in a
bus first.

It adds an effect named Ducking at the end of the current track.  This
effect does not change the track's own sound.  It listens to it, and moves
the volume of the other one.

At first, the other goes down by 4 dB, at a speed that suits a voice.  It
starts 50 milliseconds before the sound that lowers it.  To
change this, open the Ducking effect: its settings are those of an
[envelope send](#its-settings), below.

If the other track has effects after its volume, such as a compressor,
MixLab adds a volume after them, named "Ducked volume", and moves that one.
Lowered before a compressor, the sound would be made up for in part.

The volume that is lowered is still yours: you can change it and automate
it as before.  Beside it, the screen says "moved by" and the name of the
track.  In the volume's own settings, this is a line under the value, and
Enter on it opens the Ducking effect.

A track cannot lower a bus that it goes to, because it would lower itself.
Send what is to be lowered to a bus of its own.  The master mix cannot
lower anything, as everything goes to it.

Ducking works only if the voice was recorded apart from the music.  If its
microphone hears the band as loud as the voice, the music stays down all
the time.

## Envelope sends

An ordinary send takes the sound of a track to a bus.  An envelope send
takes only how loud the sound is, moment by moment, and uses it to move a
parameter.  Ducking is one of its uses.  Others: a reverb that goes down
during the words and comes back between them, or a filter that opens when
the guitar plays louder.

**`:envelope-send`**, on a track's screen, adds one after the selected
effect.  It asks for a track or a bus, then for one of its effects, then for
the parameter to move.  Nothing moves until you set its **depth**.

It hears the sound at its place in the list: the effects above it count,
those below do not.

### Its settings

- **Moves** says what it moves.  Enter chooses another parameter.  If the
  new one is in another unit, the depth goes back to 0.
- **follows**: Loudness, or [Wave](#following-the-wave).
- **depth**: how much is added to the parameter at most, in its own unit:
  dB for a volume, % for a pan, octaves for a frequency.  Negative to lower
  it.
- **low-db**: at this level or below, nothing moves.
- **high-db**: at this level or above, the parameter moves by the whole
  depth.  Between the two, it moves by a part of it.
- **attack-ms**: the time to go all the way.
- **hold-ms**: how long it stays there once the sound gets softer.  It
  prevents the music from coming back between two words.
- **release-ms**: the time to come back.
- **ahead-ms**: how much earlier than the sound it moves.  With 50, the
  music starts to go down just before the first word.  A negative value
  moves later.  It cannot be early when it moves an effect of its own track,
  or when the track plays the input instead of a file.

| Setting | At first | From | To |
|---------|----------|------|----|
| low-db | -40 | -80 | 0 |
| high-db | -30 | -80 | 0 |
| attack-ms | 20 | 1 | 1000 |
| hold-ms | 300 | 0 | 5000 |
| release-ms | 500 | 1 | 5000 |
| ahead-ms | 0 (50 with `:duck`) | -1000 | 1000 |

The last line of the screen shows the level heard now and the movement it
makes.  To set low-db and high-db, play, and read that line while the voice
speaks and while it is silent: put the two values between those levels.

Every setting can be automated, except ahead-ms.  To duck in some passages
only, automate the depth, and set it to 0 elsewhere.

`b` on the envelope send stops the movement, and so does muting the track it
listens to.  Solo does not: if you solo the music, it still goes down while
the voice speaks.

### What can be moved

Almost any number that can be automated, on any track, bus or the master
mix.  A switch, a choice, or a parameter that takes only whole numbers
cannot be moved, nor can the settings of a fade or of the limiter.  Nor
can anything that would change the sound the envelope send listens to, as
that would go round in circles.  In its own track, an envelope send can move
only the effects after it.  In the master mix, it can move nothing.  The
lists show only what is possible.

The movement is added to the value that the parameter would have anyway.
When two envelope sends move the same parameter, their movements add up.  If
two singers together must not lower the music twice as much, send both to a
bus, and put one envelope send there.

**Linked parameters move too.**  Each parameter linked with the one moved
has a line of its own on the screen, "Also moves".  Enter on it leaves that
parameter out, and it stays linked.  If one cannot be moved, its line says
"Does not move", and why.

### Following the wave

With **follows** set to Wave, the parameter follows every movement of the
sound's wave, up and down, instead of its loudness.  This is meant for a
very slow [Oscillator](04-effects.md#oscillator):

- moving a volume, it makes a tremolo;
- moving a pan, it takes the sound from side to side;
- moving a pitch, it makes a vibrato.

To make one:

1. Make a bus with `:new-bus`, and add an Oscillator to it, at a few Hz or
   less.
2. After the Oscillator, add an envelope send that moves what you want, with
   follows set to Wave, and a depth.
3. Set the bus's Output to Nowhere, as you do not want to hear the
   oscillator itself.

high-db is then the level that gives the whole depth.  It starts at -30 dB,
which is also the level of a new Oscillator, so the two agree from the
start.  low-db, attack-ms, hold-ms and release-ms do nothing.  ahead-ms still
works: it moves the parameter earlier or later than the wave.

## Sidechain inputs

Some plugins have a second input, called a sidechain.  They act on one
sound while they listen to another: a compressor on the music that listens
to the voice, or an equalizer that makes room for it.

**`:send`** lists these plugins after the buses, for every other track and
bus.  Choose one, and a copy of the current track's sound goes to its second
input.  You do not hear that copy.

The plugin's own screen says which tracks it listens to.  Some plugins also
have a switch to turn on first, such as "Sidechain type: External".

For simple ducking, `:duck` is easier, and needs no plugin.

## All the keys and commands of this chapter

| Key or command | Where | Action |
|----------------|-------|--------|
| Shift+L | Everywhere | Link the parameter with another, or list those linked with it |
| `:link-track` | Tracks view | Link the current track's parameters with those of other tracks |
| `:duck` | Tracks view, a track's screen | Lower something else while this is heard |
| `:envelope-send` | A track's screen | Move any parameter with the sound of this track |
| `:send` | A track's screen | Send to a bus, or to a sidechain input |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
