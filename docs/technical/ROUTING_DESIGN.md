# Routing: buses, outputs, sends, solo and probe

How the sound goes from the tracks to the outputs, and how every path is
kept on the same frame.  The engine's part is in
`mixengine/src/routing.rs`, `mixer.rs` and `export.rs`, and
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) says how the engine runs them.  The
tests are in `mixengine/tests/routing.rs` and
`tests/test_buses.py`.

## What it is for

1. **Voices in one room.**  Several voices share one reverb, instead of
   one each, set alike by hand and drifting apart.
2. **Less to compute.**  One reverb runs instead of six.
3. **A handle on a group.**  The drums are raised, or the backing vocals
   compressed, as one, their balance kept.
4. **Stems.**  The drums, the vocals and the rest are exported apart, for
   a mastering engineer or a video editor.
5. **Other listeners.**  A headphone mix plays on a device of its own.

## Concepts

- **Bus**: a track without a file.  Its input is the sum of what goes to
  it and of what is sent to it.  Then, as any track, it has a chain of
  effects, a volume and an output.  Its volume and pan come last in its
  chain, where a track's volume comes first (and that of a track made of
  pieces, which is a bus too).  It is stereo, unless all it sums is mono
  (see Channels).
- **Output**: each track and bus has one, where all of its sound goes at
  the end of its chain: the master mix (by default), a bus, a device or
  a file (a stem).  A device or a file has one source: sounds are summed
  in buses only, so several sharing one go through a bus.
- **Master mix**: the bus whose output is the outside world: a device
  when playing (the system default unless the project says otherwise),
  the file when exporting.  It always exists and cannot be deleted.  Its
  chain is the effects added to it, then its volume and pan, then the
  master limiter.
- **Stem** (`Output::Stem`): a track or bus whose output is a file of its
  own, written when exporting.  It is not in the master mix.  Frame n of a
  stem is frame n of the export: a stem goes neither through the master
  mix's effects nor through its limiter, and none of their latency is added
  to it.
- **Send**: a builtin effect, anywhere in a chain, which lets the sound
  through unchanged and adds a copy of it, at its own level, to a bus.
  Before the track's volume, it is what consoles call a pre-fader send;
  after it, a post-fader one: there is no setting for that, only its
  place in the chain.  Its level is a parameter like any other:
  automated, in stretches and scenes, linked.  A new send starts at 0 dB,
  so that it is heard at once.  Bypassed, it sends nothing.
- **The graph** is what tracks, buses, outputs and sends make.  It has no
  loop: a bus cannot feed, directly or through others, what feeds it.
  The interface does not offer what would make one, and the engine
  refuses it (`Routing::new`).

```
Kick ───┐
Snare ──┼──► Drums bus (compressor, volume) ───────────┐
OH ─────┘                                              │
Lead ─── volume ─── send ─── EQ ───────────────────────┤
                     │ (−12 dB)                        │
                     ▼                                 │
Back 1 ── send ──► Reverb bus (reverb) ────────────────┼──► Master ──► device / file
           │                                           │
           └── volume ─────────────────────────────────┘
```

In words: the kick, snare and overheads go to a Drums bus, which goes to
the master mix.  The lead goes to the master mix, with a send after its
volume sending a copy at −12 dB to a Reverb bus.  Back 1 goes to the
master mix too, with a send before its volume (pre-fader) to the same
Reverb bus, which goes to the master mix.

### The master mix sent to a bus

A send in the master mix's chain gives the mix, as treated so far, to a
bus of its own, which plays it on another device: the whole mix in
headphones, with an EQ of their own.

- That bus is computed after the master mix (`Routing::after`), so it can
  have nothing to do with it otherwise.  Nothing else goes or sends to
  it, it sends nothing, it goes back neither to the master mix nor to a
  bus, and it is not soloed.
- It goes to a device, or **nowhere** (`Output::Nowhere`) until its device is
  chosen: a bus
  the master mix starts sending to goes nowhere if it went anywhere but
  to a device.  Only such a bus can go nowhere.
- It is not exported, and cannot be a stem: that would be the mix's file
  again.
- It has no lead (see Time).  It gets the mix already late by the latency
  before the send, then adds its own.  Its device is delayed by what the
  rest of the master mix's chain and the limiter add beyond that, so it
  plays on the mix's frames.
- When it needs to be further ahead than they allow (a negative Delay in
  it, to make up for a device's own lag, or effects that delay the
  sound), the mix is held back by the difference, after the master mix's
  chain.  It counts as a latency of the master mix's, so everything else
  lines up with it (`Mixer::follow_latency`, `extra`).

## Time: every path lands on the same frame

Effects that look ahead (limiters, some compressors) delay what goes
through them.  The sound of one source reaches the output by several
paths of different delays, and a bus has no file to read ahead in.

### The rule

Each track and bus has a **lead**: how far ahead of the position being
mixed its output is computed.  The position being mixed is itself ahead
of the position played by the master mix's latency.  The leads are
computed backward from the outputs, each node once what it feeds is
known (`Routing::time`):

- What goes to the master mix, a device or a stem is needed at the
  position mixed: that output asks for a lead of 0.
- What goes to a bus is needed at the bus's lead plus the latency of the
  bus's chain.
- What a send gives a bus is needed at the same point, but it leaves
  before the end of its node's chain.  It asks the node for the bus's
  lead, plus the bus's latency, plus the latency of the effects before
  the send, less that of the node's whole chain.
- The node's lead is the largest of these.

A path that needs less than its node's lead is early: it goes through a
**delay line** of the difference.  So every input of a bus arrives on
the same frame, whatever its route.  Only sends make paths of different
lengths: a node without one has no delay line on its output.

- **Tracks** read their files ahead by their lead and their own latency.
- **Buses** cannot read ahead: what feeds them arrives that much ahead
  already.
- **Starting** (a start, a seek), the chains and the delay lines must
  hold what came before.  A pre-roll runs first, unheard, which each node
  joins at its own point (see [Starting at a position](#starting-at-a-position)).
- **Automation** follows the sound, not the clock: each effect reads its
  automation at the frame its audio comes from (`Chain::trail`).  A
  change automated at 10.000 s hits the frame recorded at 10.000 s on
  every path.
- **A change of latency** while playing (a plugin whose lookahead follows a
  setting, an effect added or bypassed, a send moved) changes leads.  They
  are checked at every block, and the nodes concerned are primed again at
  once (a bus by pre-rolling what feeds it, without its sends).  With sends,
  the first frames after the change may be off until the next start, since a
  node may then feed several buses.

The delay lines are allocated with the routing, never in the real-time
callback (`Ring`), and long enough for any latency the engine compensates: 2^18
frames at 48 kHz, more at higher rates or when buses are deeply nested
(`Routing::ring_size`).  A change of latency only changes how far back
they are read.

Devices each have a lag of their own beyond this, and land a little
sooner or later at each start, which the engine follows:
see [DEVICES_DESIGN.md](DEVICES_DESIGN.md).

### Starting at a position

Each node must give out first what its consumers need first (its start: at
most the position, before it by the latency after a send).  So each joins a
pre-roll at its own offset (`Routing::join`): a track at its start less its
lead, a bus less its latency too (`Mixer::prime_tracks`).

1. The tracks are primed to their start
   ([EFFECTS_DESIGN.md](EFFECTS_DESIGN.md), Latency).
2. The pre-roll runs from the earliest join to the position, each node joining
   at its own, processed as when playing, nothing mixed, in steps ending at
   every join (`preroll_step`).  The delay lines and the buses' chains fill.

It is spread over blocks as the tracks' priming (40% of a block's time each).
The decoders read as far behind the position as the earliest start
(`Status::reads_behind`).  The export runs the same pre-roll, the same steps,
then chunks with each node at its lead: the same frames as playback.

**Before the project's start,** nothing is read.  A track's start is clamped
so that its input starts at the project's start at the earliest, unless
looping (a bus's, its own input).  Its output may start before it, since a
send before a lookahead must send its first frames on time: its priming then
gets silence for what precedes the start, at position 0 for the automation.
The export does the same.

### Processing order and exactness

- `Routing::new` orders the buses (Kahn's algorithm).
- A send (`builtin::SendFx`) goes to the bus its spec names
  (`EffectSpec::bus`).

- The tracks are processed in parallel on the mixing threads, and each
  bus on the real-time thread as soon as its inputs are done, while the
  others still mix tracks.  When something is soloed or probed, the buses
  wait until all the tracks are done.
- A bus sums its inputs in a fixed order (the tracks, the buses, then the
  sends, never by which thread finished first), so that the mix is the
  same, bit for bit, on one thread or several.
- The output cache, playing backward, loops and repeat work on the
  master mix's output: they know nothing of the routing.

### Channels

A bus is stereo, except when everything it sums is mono: then it is mono,
its chain running on one channel until its pan makes it stereo, as a
mono track's does (`routing::bus_channels`).  A mono track cut into
pieces is such a bus: its effects run as they did before the cut (a
mono plugin once, not on two identical channels), and its pan is a
mono track's.  A bus's channels follow what feeds it: a track panned,
an effect added, a track sent elsewhere gives it a new chain when they
change.  In a stereo bus, a mono source (a mono track's output, or a
send before its pan) feeds both sides at unity, as a mono track feeds
the mix.

The export's file, and each stem, is mono or stereo by the same kind of
rule, worked out for what is heard in it (ENGINE_DESIGN.md, Export).

## Mute and solo

- A muted track or bus is silent on every path: its output and its sends.
  Its level is still measured.
- Soloing a track or a bus (`Command::Solo`) is for hearing what it
  produces, and nothing else.  Everything goes on being processed as usual,
  and only two things change:
  - every feed into the master mix is gated (silent), the soloed one's
    own among them if it feeds the master mix;
  - the soloed track or bus gets a *direct access* to the master mix,
    from its output to the master mix's input, not gated, and heard even
    if it is muted.
- No case is special: a track or bus feeding the master mix, one feeding
  other buses, one going to a device and a stem are all soloed the same
  way.  Only a bus that gets the master mix cannot be.  The devices that
  tracks and buses have of their own play on, unchanged.
- A soloed track is heard dry: its sends still feed their buses, but
  those reach the master mix gated.  To solo a voice with its reverb, put
  both in a common bus (the voice's output and its reverb bus's output
  going to it): then the voice alone, the reverb alone or the two
  together can be soloed, each at its own point.
- The direct access goes through a delay line of the soloed one's lead,
  so it is on the mix's frames, and no lead changes.  That line only
  fills once the solo is on: when a track with a lead is soloed while
  playing, the first frames, as many as its lead, are silent.
- A soloed track the engine does not have, a monitor track that is off,
  is soloed the same way: every feed gated, and no direct access, since
  there is nothing to reach it from.  That is silence, which is what
  soloing it means: only that track heard, and it gives nothing.  The
  solo moves with the selection (not while recording), so going down the
  tracks with one on gives each track's sound in turn and silence on such
  a monitor track, never the whole mix.  The engine takes it as SOLO_NOTHING
  (Engine::set_solo); the status line says why nothing is heard.

## Probe

Solo isolates a contribution: the soloed one as it sounds in the final
mix, through the master mix's effects.  A probe is a view of the
signal at one point, as a multimeter's probe on a board: what a chain
has before any of its effects, between two, or at its end.

- **The point**: a node's chain and a position in it, just before
  effect k: k = 0 is what the chain gets (a track's file, before its
  volume; a bus's sum), k = n (its n effects) its output.  Every point
  of every chain, once.  A send at k sends what the probe hears there.
- **What is heard**: the probed signal alone, on the output, instead of
  the mix: not through the master mix's effects (they would color the
  reading), but through the master limiter, a safety for a point far
  louder than the mix.  It stays on the mix's frames: it comes out as
  late as the mix would (the master mix's latency as a pure delay), so
  probing, moving the probe and stopping it shift nothing in time.
- **The master mix probed**: as if its effects from k on were bypassed,
  but without bypassing them: its chain's signal at k, delayed by the
  latency of the effects after it.  The same sound, with no change of
  latency (no jump) and their state kept.
- **What it changes**: the main output only.  Everything is processed as
  usual; the buses, the sends, the devices of their own, the meters of
  the other rows go on.  A muted track probed is heard (as soloed).
  Neither saved nor undone nor exported (as solo).  The probe and
  the solo replace each other: `p` ends the solo, and `s` ends the probe
  and solos the current track.
- **The meter**: the Master row's meter is the probed signal (before
  the limiter, as for the mix), the row saying it is a probe.
- **Engine** (Engine::set_probe, Command::Probe): the solo's mechanism,
  its source anywhere.  The chain copies what effect k gets as it goes
  by (Chain::probe); the solo's delay line notes it instead of a solo's
  output; after the mix track's chain, it replaces the mix, delayed as
  a send's copy would be (the node's lead and latency, less the
  effects' before the point) plus the mix track's latency: on the mix's
  frames, the limiter after.  No loop is rendered ahead while probing
  (one plays as mixed).

**Interface**

- A chain's effect list ends with its destination: "Output: Master"
  (Enter: the output list).  The list reads as the signal path, top to
  bottom.
- `p` (every screen) starts and ends the probe mode.  While on, the
  probe is just before the line selected: on an effect, its input; on
  the destination, or on the track's details above its effects, the
  chain's output.  Moving the selection moves the probe, from track to
  track too (in the tracks view, a row probes that track's output; the
  Master row, the mix as it is).  The status line says where: "Probe:
  Track 2: Lead, before Compressor", "Probe: Track 2: Lead, its output".
- To hear a track dry at its own volume, select the effect after its
  volume.

**Later**: the probe's own chain (a gain, a limiter, a filter: to raise
a weak point, to listen as one wants), in place of the fixed limiter;
then a level match against the chain's output, as an option.

**Later still: the tonal balance, heard.**  An analysis effect for the
probe's chain (or any chain), to tell whether the spread of frequencies
is well balanced: too much low end, dull highs...

- Averaged over seconds (balance is a passage's, not an instant's),
  in about ten bands of an octave, 31 Hz to 16 kHz, named as one acts on
  them (sub, bass, low-mid, mid, presence, air).
- Against a reference, not flat: a balanced mix falls by some 3 to 4.5
  dB an octave (near pink noise); or a song's own curve, from a
  reference file ("where am I off, against that").
- Heard as a scan: every second or so, a quick sweep from low to high,
  each band's deviation as its loudness: even when balanced, a band too
  strong swelling, one too weak dipping.  The tones compressed into a
  comfortable range (about 200 Hz to 4 kHz), so as to hear the contour,
  not the sound again; beside the probed signal (one ear each) or in
  place of it.
- Said too: "Balance: bass +3 dB, low-mid even, presence -2 dB, air
  -4 dB" (the status line, a screen reader).
- Engine: an FFT and a bank of oscillators in a built-in effect; nothing
  new in the routing.

## Export

One pass writes the master mix's file and every stem, each stem named as
its Output line says, beside the export's file and in its format.  The
engine reports each one's channels, loudness, peaks and frames clipped;
the status line names the stems, with the frames clipped in them.

- What a stem holds is what goes to it, with no rule of its own.  A
  track's output gives the track; a bus's gives the group.  To have stems
  that add up to the mix, send the groups to their stem buses with sends
  at 0 dB at the end of their chains, the groups still going to the
  master mix.
- A stem is written in the same pass, frame by frame where it belongs, beside
  the export's file (`export::stem_path`: the stem's name, the export's
  extension and format).  Its clipped frames are counted (no limiter) and its
  loudness measured.  It is complete or not there, as the mix.
- When playing, a stem is processed but not heard, except soloed.
- What goes to a device is not exported.
- Mute silences a track on every path, so in the stems too.  A solo is
  for listening: the export leaves it out, and the files are the same
  whatever is soloed.

## Interface

- The tracks view lists the buses among the tracks, each marked as a bus,
  the master mix first.  A row says where the track goes when that is not
  the master mix.  `:new-bus` asks for a bus's name.
- The screen of a track, a bus or the master mix ends with "Output:
  Master […]".  Enter lists, for a track or bus, the master mix, the
  buses that would not make a loop, the system default and the devices
  (each with what plays to it already), then a file when exporting, which
  asks for its name.  A track made of pieces is not in the list, except
  for its own pieces.  The master mix's list has the devices, and Silent
  for the session.  That of a bus getting the master mix has the devices
  and Nowhere.
- `:send` adds a send after the effect selected, and asks for its bus.
  Its To line ("To: Reverb […]"), or `:send-elsewhere`, changes the bus,
  or sends nowhere.
- A bus's screen has a Sources line, how many tracks, buses and sends
  land in it; Enter lists them in a screen of their own
  (`modes/source_list.py`).  Its "Sources shown" line keeps the tracks
  going to it out of the tracks view (`folded`).  A track made of pieces has
  a Pieces line instead, and a Sources line too when a send goes to it
  (PIECES_DESIGN.md).
- Deleting a bus: what went to it goes to its own output instead, and the
  sends to it are removed.  It is undone as one change.  A track made of
  pieces is deleted with its pieces, which are its sound.

## File format

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) says how a project file holds
buses (Kinds of track), outputs (Where a track goes) and sends (Sends).
Buses are named by their id, which stays the same when one is renamed.
A file whose routing breaks the rules above is mended when it is loaded.

## Later

- **Sidechain**: a send feeding an effect's sidechain input instead of a
  bus (the backing vocals ducking under the lead).  It would be one more
  input of its node, under the same rule of time.  The plugin hosts give
  the sidechain inputs silence today.
- **The Nowhere output for every track and bus**: only a bus getting the
  master mix has it today.  Another would use it to be only a sidechain's
  source, or only metered.
- **Other channels of the same interface** as outputs: a device is one
  stereo output today.

## Tests

The engine's need no sound card.  The sources are time-coded (a ramp of
its own slope per track, and spikes), and the test builtin "delay" (a
pure delay reporting its latency) stands for a lookahead plugin.  Most
tests compare two engines, or an engine and its export, frame by frame:
one frame off leaves a difference the size of the signal.

- **Delays change nothing else**: the same graph with and without them,
  through nested buses, with sends before, between and after them.
- **Random graphs** (`proptest`): tracks, buses, outputs, sends at random
  places and delays of random lengths, played from the start, after a
  seek, and exported.  A failing graph is shrunk to the smallest one that
  fails, and its seed kept (`routing.proptest-regressions`).
- **Threads**: the same bit for bit on one and on several.
- **Playing**: from the start, after a seek, looping, backward, and exported.
- **Sends**: one at 0 dB after a chain, or before delays, is exactly what the
  chain has there; a send's automated level is a gain's.
- **Export**: what plays is what is written; stems start on the mix's
  frame and, in 32-bit float, add up to it exactly, with delays everywhere
  too; a track as a stem is that track alone; a solo changes none of the
  files; a cancel leaves none.
- **Changes while playing**: an output, a send, a reverb bus set up; a routing
  change lands on the frame.
- **Buses at rest**: silent while what feeds them is, their sound whole again
  after.
- **Solo and probe**: against the same output rendered alone, and, for the
  master mix's chain, against its later effects bypassed.
- **Devices**: each output gets its own sound on the mix's frame, whatever
  the lags.
- **Refusals**: loops, a second source for a device or a stem, a stem
  named as a path or as another file.

Each of the tests of delays and sends was checked to fail with the delays, the
delay lines or the pre-roll broken.

There is one known difference between playing and exporting.  Playback feeds
the mix track from its latency ahead of the position played, the export from
the start, so a stateful effect (a filter) before a latency on the mix track
starts from another state (a bit or two, fading).

`tests/test_buses.py` covers the rest from MixLab's side: the project
model and its file, undo, the screens, and devices that come and go.
