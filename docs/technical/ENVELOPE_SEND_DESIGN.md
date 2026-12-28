# Envelope sends: a sound that moves a parameter

An envelope send is an effect that listens to the sound at its place in a
chain, and moves a parameter of another effect as that sound gets louder
or softer.  An ordinary send ([ROUTING_DESIGN.md](ROUTING_DESIGN.md)) gives
a copy of the sound to a bus.  An envelope send gives only the envelope of
the sound, which is how loud it is over time, to a parameter.

- [What it is for](#what-it-is-for)
- [The effect](#the-effect): its settings, and how loudness becomes a
  movement.
- [The parameter moved](#the-parameter-moved): how the movement combines
  with automation, and what can be moved.
- [Preparing the sound](#preparing-the-sound)
- [In the engine](#in-the-engine): order, time, rest.
- [Interface](#interface), with `:duck`.
- [File format](#file-format)
- [Sidechains](#sidechains): a send to the second input of a plugin.
- [The oscillator](#the-oscillator): a sound to move, or to move with.
- [Tests](#tests)

## What it is for

1. **Clearer words.**  The music goes down a little while the lead
   sings or talks, and comes back after.
2. **A stronger beat.**  The mix dips at each stroke of the bass drum
   (pumping).
3. **Any other parameter.**  The reverb goes down during the words and
   blooms between them; a filter opens as the guitar plays louder.

The first two are called ducking, and other programs mostly do them with
a compressor's sidechain: a second input, which the compressor listens
to instead of the sound it turns down.  An envelope send needs no such
input, so it works with any effect.  (MixLab does [sidechains](#sidechains)
too, for the plugins that have such an input.)

```
Vocal Lead ─── volume ──────────── envelope send ────────────────► Master
                                        ┊ (down by 4 dB)            ▲
                                        ▼                           │
Guitars, keys, bass ──► Music bus ─── volume ───────────────────────┘
```

In words: the lead goes to the master mix, through an envelope send that
changes nothing in it.  The guitars, keys and bass go to a Music bus,
which goes to the master mix.  The dotted arrow goes from the envelope
send to the volume of the Music bus.  No sound goes that way: while the
lead is heard, the envelope send turns the music down, by 4 dB at most,
and it lets the music come back up when the lead stops.

## The effect

`envelope-send` is a built-in effect.  A chain can have any number of them,
anywhere.  It lets the sound through unchanged.  Each one moves one
parameter, called its target here, and the parameters linked to that one.

| Setting | What it does | Initial value |
|---|---|---|
| Follows | The loudness of the sound, or its wave itself (below) | Loudness |
| Depth | How much is added to the parameter at most, in its own unit; negative to lower it | 0 |
| Low | The level of the sound up to which nothing moves | −40 dB |
| High | The level of the sound from which the whole Depth is added | −30 dB |
| Attack | The time to go from nothing to the whole movement | 20 ms |
| Hold | How long the movement stays once the sound gets softer | 300 ms |
| Release | The time to come back from the whole movement to nothing | 500 ms |
| Ahead | How much earlier than the sound the movement comes; negative for later | 0 ms |

From sound to movement:

1. **Level**: the highest peak of the last 10 ms, on the louder of the two
   sides, in dB.  It rises at once with a drum stroke, and 10 ms is long
   enough not to follow each wave of a low note.  The tracks' meters show
   peaks too, so Low and High can be chosen from what they show.
2. **Goal**, from 0 to 1: it is 0 when the level is at Low or below, 1 when
   the level is at High or above, and in proportion (in dB) between the
   two.  If High is not above Low, there is nothing between: the goal goes
   from 0 to 1 at Low.
3. **Position**, from 0 to 1: it follows the goal at a constant speed.
   Going from 0 to 1 takes the Attack time, and going from 1 to 0 takes the
   Release time.  It starts going down only when the goal has been lower
   for the whole Hold time, so that the music does not come up between two
   words.  At a constant speed, it reaches exactly 0, which lets the chain
   rest (see [In the engine](#in-the-engine)).
4. **Movement**: the position multiplied by Depth.

**Following the wave.**  When Follows is set to the wave, the parameter
follows each sample of the sound instead of its loudness.  This is meant for
a slow [oscillator](#the-oscillator), which can then move a volume (tremolo),
a pan (auto-pan) or a filter.  The two sides of the sound are taken together,
and the parameter goes both above and below its value, as the wave does.  A
sample at the level of High, or above, moves it by the whole Depth.  Low,
Attack, Hold and Release do nothing.  High and the level of a new oscillator
are both −30 dB, so the two work together without any adjustment.

Every setting but Ahead can be automated, in stretches and scenes too.  To have the effect only in the songs, and not between them,
automate Depth.  Ahead cannot be automated: a change of it changes how far
ahead the track is read, which makes the sound jump.  A Delay below 0 has the
same limit, for the same reason.

## The parameter moved

    value(t) = automation(t) + movement(t), kept within the parameter's range

The movement is **added** to what the parameter would be without it.
Its base value, its automations, stretches and scenes, and changes by
hand all go on working underneath.

When several envelope sends move the same parameter, their movements add
up: two voices singing together would lower the music twice as much.  To
avoid this, the voices go to a bus, by their outputs or by sends, and a
single envelope send in that bus lowers the music.

For a frequency, Depth is in octaves: +1 doubles the frequency, whatever it
is.

**What can be moved**: a continuous parameter of any effect, of another
track, a bus or the master mix, or of an effect that comes after the envelope
send in its own chain.  An envelope send in the master mix can move nothing,
as the master mix comes after everything else.

**What cannot:**

- a parameter of an effect before the envelope send in its own chain, or in
  the chain of a track or bus whose sound reaches the envelope send, directly
  or through other buses.  The envelope send would then act on what it
  listens to, which is a loop.  Sends that make a loop are refused too;
- a parameter that is not continuous: a switch (an effect's On is one), a
  choice, a whole number;
- a parameter that cannot be automated: a fade's settings, the limiter's
  settings, an envelope send's Ahead.

**Latency must not move.**  The mix reads each track ahead by its latency, so
the sound jumps whenever a latency changes.  Two effects need care:

- A Delay's time can be moved, but not below 0.  From 0 up, it is a real
  delay, and the Delay crossfades from one time to another.  Below 0, it is
  an advance, for which the mix reads the track further ahead.
- Some settings of a plugin may change its latency, and nothing says so
  beforehand.  When the latency of a plugin changes while an envelope send
  moves one of its parameters, the engine stops that movement and the
  status line says so.

### The pieces of a track

When a piece ([PIECES_DESIGN.md](PIECES_DESIGN.md)) that has an envelope send
is cut in two, each half has a copy of it.  Just after the cut, the first
copy still holds its movement (Hold, then Release) while the second one
starts its own.  Added up, they would move the parameter twice as much.  So,
when envelope sends in several pieces of one track move the same parameter,
only the largest of their movements counts (`MoveSpec::together`).

Those that follow the wave do add up.  Around the cut, one half fades out
while the other fades in, so the sum of their waves is the wave of the whole
piece.

### Linked parameters

Linked parameters move together
([AUTOMATION_DESIGN.md](AUTOMATION_DESIGN.md), Linked parameters), so an
envelope send moves all those linked to its target too:

- Each one moves so that the link still holds.  In a link, each parameter
  is a·g + b, where g is common to all of them, and a and b are its own.  Its
  movement is therefore the target's, multiplied by its a and divided by
  the target's a.  Two pans linked as mirrors move as mirrors.
- When the target is a frequency, it moves by a ratio (octaves), and the
  others move by the same ratio.  The link then holds only for a frequency
  that is a plain multiple of the target, such as twice its value.  Any
  other linked parameter (a frequency with an offset, a volume) stays still,
  and the screen says why.
- Any of them can be left out, on the envelope send's screen.  The project
  file lists only those left out (`not_moved`).  A parameter linked later
  therefore moves too, without being selected, and one that is unlinked no
  longer moves.
- A linked parameter that cannot be moved stays still, and the screen says
  why.  The others move.  For example, if the voice's own volume is linked
  to the music's, moving it would make a loop.
- Leaving a parameter out does not unlink it.  A link keeps the values that
  are set in step, and a movement does not change those: it is only added to
  them.

## Preparing the sound

The envelope send hears the sound at its place in the chain, changed by the
effects before it but not by those after it.

- **At the end of the chain**, it hears the track as it is in the mix.
  When an Amplitude or a fade has turned the track off, nothing moves.
- **On a track**, the volume comes first in the chain, so the envelope
  send always hears it: with the volume raised, the sound reaches Low and
  High sooner.
- **On a bus**, the volume comes last, so the envelope send does not hear
  it: raising or lowering the volume of the bus does not change the
  movement.

Sometimes the envelope send should hear the sound changed by effects that
must not be heard in the mix, such as a highpass filter that removes rumble.
The track then sends to a bus made for this.  The bus has those effects, with
the envelope send after them, and its output is Nowhere:

```
Lead ─── send ─► "Lead level" bus ─── highpass ─── envelope send ─── (nowhere)
```

This is why any bus can have the Nowhere output.

A muted track moves nothing, just as it sends nothing.  Solo does not stop
movements: when the music is soloed, the lead is not heard but it still
lowers the music, so the music sounds as it does in the mix.

## In the engine

In this part, a node is a track or a bus, and its lead is how far ahead of
the position being mixed its output must be.

An envelope send computes one movement per frame, already multiplied by its
Depth.  The movements go through a delay line (`Ring`), as a send's sound
does, and are added to the value of the parameter.  With linked parameters,
the same delay line serves several targets, each with its own delay and its
own factor.  The engine knows nothing of links: Python gives it the list of
targets, and gives it again whenever a link changes.

**In its own chain.**  When an envelope send moves an effect that comes after
it in the same chain, the chain does it by itself (`effects::Within`), and
none of what follows applies.  The movement goes from one effect to the other
within each block, late by the latency of the effects between them.  A track
that only moves itself waits for nothing, and is not read further ahead.
An Ahead above 0 therefore does nothing there; below 0, it makes the movement
later, as elsewhere.  When the effects are
reordered so that the envelope send is no longer before its target, it keeps
that target but moves nothing, and the interface says so.  A send to a
sidechain input of its own chain is still refused.

**Order.**  In the graph that `Routing::new` builds, an envelope send is an
edge from its node to the node it moves.  The node moved is mixed after the
one that moves it, just as a bus is mixed after what feeds it, and a loop is
refused.  An effect of the master mix needs no edge, since the master mix
comes after everything.  Unlike a send's edge, this one brings no sound: a
bus does not sum it, and it does not count in the bus's number of channels.

Tracks that play files normally depend on nothing, so all the threads share
them, in any order.  A track that is moved must wait for what moves it, so it
is put in order with the buses (`Routing::order`):

- **In playback**, it is mixed as a bus is: on the callback's thread, as soon
  as what moves it is done.  The other tracks are still mixed in parallel.
  To lower many tracks with heavy effects, it is therefore cheaper to have
  them go to a bus and to move the volume of that bus.
- **In an export**, any thread can take it, as it can take a bus, once what
  moves it has finished the same chunk.

**Time.**  A movement must reach the effect together with the frames it was
computed from.  A node reads its input ahead of the position being mixed, by
its lead plus its latency.  Its effect number k gets those frames later, by
the latency of the effects before it.  A send requires a lead of its own node
that is the bus's lead plus the bus's latency.  An envelope send requires:

    the lead of the node moved + its latency − the latency before effect k + Ahead

For an effect of the master mix, it requires Ahead minus the latency before
that effect.  The rest is the same as for a send (`Routing::time`): the lead
of a node is the largest that anything requires of it, and the delay lines
make up the difference for the others.

Ahead adds no latency to the mix: the track is only read further ahead.  The
delay lines have room for the largest Ahead, 1 s.  A track that monitors an
input cannot be read ahead.  An envelope send does not delay it, and Ahead
has no effect there: the parameter moves when the sound is heard, not before.

**Values.**  Effects that take one value per frame (gain, amplitude, pan,
mono, a send's level, an oscillator) get the movement at every frame.  The others get it
every 32 frames of the project's timeline, as they do automation.  An effect
that has a parameter moved is always run in steps of 32 frames, even while
the movement is 0, so that a plugin gives the same sound in playback and in
an export.

**Rest** ([EFFECTS_DESIGN.md](EFFECTS_DESIGN.md), Chains at rest).  A chain
rests only once the movements of its envelope sends are back at 0, and they
stay at 0 while it rests.  A movement that arrives at a chain at rest wakes
it, as automation does.

**What is read of a file** ([PIECES_DESIGN.md](PIECES_DESIGN.md)).  Normally,
only the part of a file that the track's fades let through is read.  An
envelope send placed before a fade also hears the rest, so the whole file is
then read, as it is for a send placed there.

**Starting a track that is moved.**  Before playback starts, a pre-roll runs
the buses for a while, unheard, to fill their latencies.  An ordinary track
fills its own latency separately, before that.  A track that is moved cannot:
the movements would not be there yet, and its first frames would come out
without them.  It is therefore part of the pre-roll, as a bus is, after what
moves it.

**Starting in the middle.**  The pre-roll is only as long as the latencies
require, so an envelope send does not know what came before: its position
starts at 0.  When playback starts during a word, the music goes down over
the Attack time.  When it starts between two words, during a Hold or a
Release, the music is not lowered until the next word.  The same happens in
an export from that place, after a seek, and when a loop that is faded at its
end starts again.

**Changes while playing.**  Each effect that is moved has an id
(`EffectSpec::id`), by which envelope sends name it.  The right effect is
thus still moved when others are added, removed or reordered around it.  New
chains are put in place together with the routing that goes with them, and an
envelope send goes on from the position it was at.  Adding one with an Ahead
that is not 0, as `:duck` does, makes a short jump in the sound of the track,
which is then read further ahead.

**What the interface shows**: Python reads from the engine, for each envelope
send, the level it hears and its movement at the moment.

## Interface

- `:envelope-send`, in the effect list, adds an envelope send after the
  selected effect.  It asks for its target in three lists: the tracks and
  buses, then the effects of the one chosen, then the parameters of that
  effect.  They only show what can be moved, and mark the current track as
  "this one".  Its Depth is 0, so nothing
  moves until it is set.
- In the effect list, its line says what it moves: "Envelope send: Music,
  Volume/Gain".
- On its screen, the first line gives its target, and Enter there chooses
  another one.  If the new target is in another unit, Depth goes back to 0.
- Below that line, each parameter linked to the target has a line of its own:
  "Also moves: Guitar 2, Volume/Gain".  Enter changes it to "Does not move", and
  back.
- The last line shows the level heard and the movement at the moment, so that
  Low and High can be set while listening.
- A parameter that is moved says by what: "moved by Vocal Lead".  During
  playback it shows the value it is moved to, as an automated one does, then
  its own: "gain-db: -4.0 dB [moved by Vocal Lead from 0.0 dB]".  Volumes and
  pans move in the tracks view too.  On the screen of the effect's
  parameters, each envelope send that moves it has a line under it, "moved by
  Vocal Lead, Ducking", and Enter there opens the envelope send.
- When the effect or the track that it moves is deleted, the envelope send
  stays, with no target, as a send does when its bus is deleted.

**`:duck`** is used on the track or bus that should be heard clearly, and
lowers another one while that one sounds.  It only does what could be done by
hand, and is undone in one step:

1. It asks which track or bus to lower.
2. It chooses the volume to move, which must come after the other effects.
   If the sound were lowered before a compressor, the compressor would turn
   it down less, which would undo part of the change.
   - A bus has its volume at the end, so that one is moved.
   - A track, or a track made of pieces, has its volume first.  It is moved
     only when nothing but levels and pans comes after it.  Otherwise,
     another volume is added at the end of the chain, at 0 dB, named "Ducked
     volume".  If an earlier `:duck` already added one there, it is used.
3. It adds an envelope send that moves that volume, at the end of the current
   chain (on a bus, just before its volume and pan, which stay last).  Depth
   is −4 dB and Ahead 50 ms.  The other settings have their initial values.
4. It names the envelope send "Ducking", so that the effect list says what it
   is for ("Ducking: Music, Volume/Gain"), and selects it, ready to be adjusted.

It refuses to lower a bus that the current track goes to by its output, since
the voice would be lowered with it.  `:envelope-send` allows this.

These values suit a voice recorded without the other instruments being heard
in its microphone.  Low and High always depend on the recording.  In the demo
song "Go Go Go", the drums are as loud as the voice in the lead vocal's
microphone, so the voice cannot be followed there.  For the kick of that song,
Low must be −20 dB and High −12 dB.  [Lesson
20](../howto/20-ducking.md) shows how to read the level, and gives the
times for a kick: Attack 1 ms, Hold 0, Release 150 ms, Ahead 0.

## File format

An envelope send is an effect with one more key, `target`, which names a
parameter as automations do.  This one, made by `:duck`, lowers the volume
of track 12:

```yaml
- effect_id: envelope-send
  name: Ducking
  enabled: true
  parameters:
  - follows: 0.0          # 1.0: the wave
  - depth: -4.0
  - low-db: -40.0
  - high-db: -30.0
  - attack-ms: 20.0
  - hold-ms: 300.0
  - release-ms: 500.0
  - ahead-ms: 50.0
  target:
    track_id: 12
    effect_id: gain
    param: gain-db
  not_moved:              # linked to the target but left out, if any
  - track_id: 14
    effect_id: gain
    param: gain-db
```

When a file is loaded, a target that does not exist, that cannot be moved or
that makes a loop is ignored: the envelope send then has no target.

## Sidechains

Some compressors, gates, expanders and dynamic equalizers can change one
sound while they listen to another.  They get that other sound from a second
input, called a sidechain input.  A send can go to such an input instead of
to a bus.  This makes possible what an envelope send cannot do: a dynamic
equalizer in the Music bus, listening to the lead, can lower only the
frequencies where the voice is.

It is an ordinary send, with its place in the chain and its level.  Its To
line names the plugin instead of a bus.  `:send` lists the buses, then the
effects that have a sidechain input.  Many of these plugins ignore that input
until one of their own settings is changed.

- **In the engine**, it is handled as an envelope send with an Ahead of 0: the
  order, the time and the refusal of loops are the same.  Its two delay
  lines, one for each side, carry the sound itself instead of a movement
  (`Follower::side`, `effects::SIDECHAIN`).
- **Several sends** to one input add up there.  A muted track sends nothing.
- **Channels** (`effects::Sidechain`): a mono sound is given to both sides.
  A sidechain input of one channel gets the average of the two sides.  When a
  mono plugin runs twice, once for each side of a stereo track, each copy
  gets the same side of the sidechain sound.
- **Finding the input**: for LV2, it is the ports that have the `isSideChain`
  property, or whose name says that they are a sidechain.  For LADSPA, it is
  the ports whose name says so.  For CLAP, it is the first audio input other
  than the main one.  A stereo plugin may have two such inputs of one channel
  each instead: they are then the left and right sides.
- **Rest**: a chain does not rest while sound comes to the sidechain input of
  one of its plugins.
- **Python** (`mixlab/sidechains.py`): the send's `moves` is the effect it
  goes to, with no parameter.  The file has it under `sidechain`
  ([PROJECT_FORMAT.md](PROJECT_FORMAT.md#sends)).

## The oscillator

`oscillator` is a built-in effect that adds a steady tone to the sound it
gets.  In a bus that nothing goes to, only the tone is heard.  It has two uses
with envelope sends:

- Very slow, it moves a parameter up and down, when the envelope send in its
  bus follows the wave (see [The effect](#the-effect)).
- When an envelope send moves its pitch, the movement can be heard as a
  melody, which is easier to judge by ear than a change of volume.

| Setting | What it is | Initial value |
|---|---|---|
| wave | Sine, Triangle, Sawtooth up, Sawtooth down or Square | Sine |
| freq | Its pitch, from 0.05 Hz (one wave in 20 s) to 20 kHz | 440 Hz |
| phase | How far ahead the wave is, from 0 to 360 degrees (a whole wave) | 0 |
| level-db | Its peak | −30 dB |

- **Its wave follows the project's timeline.**  As long as its pitch does not
  change, each moment of the song always has the same point of the wave,
  wherever playback started.  An export is therefore the same as playback, and
  a slow wave always rises and falls at the same places of the song.  The
  wave starts at 0, going up (Sawtooth down: going down), at the beginning
  of the timeline; the square is up from there.  The engine
  tells effects their position with `Effect::at`.
- **When its pitch changes**, the wave goes on from the point it is at, so
  there is no click.  It is placed along the timeline again the next time
  playback starts.
- **Two oscillators at the same freq** are in step, or apart by exactly the
  difference of their phases, since both follow the timeline.  After the freq
  of one is changed by hand during playback, this is true again from the next
  start.  A phase changed by hand is reached over one block, without a click.
- **The jumps and corners** of the waves other than the sine are smoothed over
  one frame on each side (PolyBLEP, PolyBLAMP), to reduce aliasing.
- **It never rests**, since it makes sound even when it gets silence
  (`Effect::sounds`).
- **It can be played alone.**  In a project with no file, the length is 0.
  With an oscillator in a bus or in the master mix, playback then has no end:
  it goes on until it is stopped.  With files, the project ends where they
  do, as always.  Without a length, there is nothing to export, unless a
  marker is chosen as the export's end.

## Tests

- **The envelope** is compared with one that the test computes: strokes,
  words, a hold across a gap, Low equal to High.  The position comes back to
  exactly 0.
- **Time**: a spike in the voice moves the very frame it is on, with latencies
  before the envelope send, before the effect moved, after it, in nested
  buses and in the master mix; Ahead moves it by exactly that much.
- **A track moved** by a track and by a bus; two in a row (one moves
  another, which moves a third); started in the middle, with a latency
  before and after the effect moved.
- **Random graphs** with envelope sends among the sends.
- **Export** is what plays, bit for bit, on one thread and on several.
- **A Depth of 0** changes nothing, bit for bit, on built-in effects.
- **Automation** goes on under a movement; the sum stays in range.
- **Links**: all the linked parameters move, through their formulas (a mirror,
  an offset), and one that is left out does not.  With a frequency as the
  target, only its multiples move.  Links are made and removed while playing.
- **In one chain**: the same samples as when the envelope send is on another
  track with the same sound, on a track, a bus and the master mix, with a
  latency between and with a negative Ahead.
- **Pieces**: cutting a piece changes nothing in the sound, whether the piece
  is moved or moves something.
- **Rest**: a chain does not rest before its movement ends; one at rest
  moves nothing.
- **Solo, mute, bypass** of the voice, and of the bus moved.
- **A plugin whose latency changes** when it is moved: the movement stops, and
  the status line says so.
- **`:duck`** on a bus and on a track, undone in one step.
- **Sidechains**: what a test effect adds of its sidechain input is what a
  bus gets of the same send, frame for frame; compressors of each kind of
  plugin turn a steady sound down while another one is loud.
- **The oscillator**: the same frames from any start, played and exported,
  behind latencies too; no jump when its pitch or its level changes.
- **Following the wave**: a tremolo is compared, frame for frame, with one that
  the test computes, from any start, with latencies in both chains.
