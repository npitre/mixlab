# Routing: buses, outputs and sends (design)

The plan, and the tests that must pass before each step ships.  Done:
step 1 (buses, outputs, solo by a direct access) and step 2 in the
engine (sends; `mixengine/tests/routing.rs`, `tests/test_buses.py`).

## The problems

In the concert project, each voice has its own reverb:

1. **The voices are not in one room.**  Six reverbs, set one by one,
   drift apart; linked parameters keep them equal but not shared.
2. **The cost multiplies.**  Six reverbs where one would do.
3. **A group has no handle.**  Raising the drums, or pushing the backing
   vocals in a chorus, means moving every track of the group, and
   keeping their balance by hand.
4. **No stems.**  The export gives the mix only; a mastering engineer or
   a video editor asks for drums, vocals and the rest apart.

## Concepts

- **Bus**: a track without a file.  Its input is the sum of what is
  sent to it; then, as any track, its chain of effects, its volume,
  its output.  It is stereo, as the mix is.
- **Output**: each track and bus has one: where all of its sound goes,
  at the end of its chain: the master mix (by default), a bus, a device
  or a file (a stem).  A device or a file has one source: sounds are
  summed in buses only, so several sharing one go through a bus.
- **Master mix**: the bus whose output is the outside world: a device
  when playing (the system default unless the project says otherwise),
  the file when exporting.  It always exists and cannot be deleted.
  Nothing else changes for it: its inserts, then its volume and pan,
  then the master limiter; and solo gates what goes into it.
- **File bus**: a track or bus whose output is a file, written when
  exporting: a stem.  A file is written frame by frame where it belongs:
  no latency of the master mix's is added to it, as it is to a device to
  stay in time with the master mix.  What it holds is what is sent to it:
  a send before any effect gives the raw track, between effects the
  track as far as there, at the end of a bus's chain the group (the
  drums), in the master mix's chain the mix as treated so far.  No rule
  of its own.
- **Send**: a builtin effect, anywhere in a chain, which lets
  the sound through unchanged and adds a copy of it, at its own level,
  to a bus.  Before the track's volume, it is what consoles call a
  pre-fader send; after it, a post-fader one: there is no setting for
  that, only its place in the chain.  Its level is a parameter like any
  other: automated, in stretches and scenes, linked.  A new send starts
  at 0 dB: heard at once; if unwanted, undo.
- **The graph** is what tracks, buses, outputs and sends make.  It has no
  loop: a bus cannot feed, directly or through others, what feeds it.
- **The master mix sent to a bus**: a send in the master mix's chain
  gives the mix, as treated so far, to a bus of its own, going to a
  device (the whole mix in headphones, with an EQ of their own) or
  nowhere (its device yet to be chosen: a bus the master mix starts
  sending to goes nowhere if it went to the master mix or to a bus).
  That bus is computed after the master mix, so it can have nothing to
  do with it otherwise: nothing else goes or sends to it, it sends
  nothing, it goes back neither to the master mix nor to a bus, and it
  is not soloed.  It has no lead: it gets the mix as the master mix's
  chain gives it, already late by the chain's latency before the send,
  then its own; its device is delayed by what the master mix's latency
  and the limiter's add beyond that, so it plays on the mix's frames.
  When it asks for more than they add (a negative Delay in it: a
  device's own lag made up for, or effects delaying the sound), the mix
  is held back by the difference, after the mix track's chain (its sends
  have their copy), as a latency of the mix track's: everything else
  then lines up with it (Mixer::follow_latency, `extra`).  Not
  exported (no stem of it: an export of its own would be the mix's
  file).

```
Kick ───┐
Snare ──┼──► Drums bus (compressor, volume) ──────────┐
OH ─────┘                                             │
Lead ─── volume ─── send ─── EQ ───────────────────────┤
                     │ (−12 dB)                       │
                     ▼                                │
Back 1 ── send ──► Reverb bus (reverb) ────────────────┼──► Master ──► device / file
           │                                          │
           └── volume ────────────────────────────────┘
```

In words: the kick, snare and overheads go to a Drums bus, which goes to
the master mix.  The lead goes to the master mix, with a send after her
volume sending a copy at −12 dB to a Reverb bus.  Back 1 goes to the
master mix too, with a send before its volume (pre-fader) to the same
Reverb bus, which goes to the master mix.

## Time: every path lands on the same frame

This is the hard part.  Effects that look ahead (limiters, some
compressors) delay what goes through them.  Today the tracks line up by
reading ahead in their files, and the master mix by mixing ahead of the
position played (ENGINE_DESIGN.md, plugin latency).  With buses and
sends, the sound of one source reaches the output by several paths of
different delays, and a bus has no file to read ahead in.

### The rule

Each point of the graph has a **lead**: how far ahead of the position
played its audio is computed.  The leads are computed backward from the
outputs (the master mix and the file buses: one position played for all,
so that every file starts on the same frame as the mix), each node once
its outputs are known (the graph has no loop, so there is an order):

- the master mix's input: the master mix chain's latency (as
  `Mixer::ahead_of` today);
- a file bus's input: its chain's latency;
- any other node's input: the longest of its paths to its destinations,
  that is, the largest of
  - its output's destination's lead + its whole chain's latency,
  - for each send, the send's bus's lead + the latency of the effects
    before the send.

A path that comes out with less delay than its node's lead allows is
early: it goes through a **delay line** of the difference before
reaching its bus.  The longest path has none.  So every input of a bus
arrives at that bus's lead exactly, whatever the route.

- **Tracks** read their files at their lead, as today (reading ahead,
  priming after a start, a seek or a latency change): only their
  shorter paths need delay lines.
- **Buses** cannot read ahead; their inputs arrive already at their
  lead, by construction.  Their sends' early paths get delay lines as a
  track's do.
- **Automation** follows the sound, not the clock: an effect at latency
  l into a node of lead D reads its automation at the position played
  + D − l, the frame its audio comes from (today's rule, `Chain::trail`,
  with the node's lead in place of the track's).  A change automated at
  10.000 s hits the frame recorded at 10.000 s on every path.
- **A change of latency** (a plugin whose lookahead follows a setting, an
  effect added, bypassed, a send moved) changes leads: the nodes whose
  lead changed are primed again, as a track is today, and the delay
  lines are resized, off the real-time thread, then swapped in.

The delay lines are allocated when the graph is built, never in the
real-time callback.  Their length: at most the largest lead, times the
channels.

### Processing order and exactness

- Nodes are processed by levels: a node once everything feeding it is
  done.  The nodes of one level run in parallel, as the tracks do now.
- A bus sums its inputs in a fixed order (by source, never by which
  thread finished first), so that the mix is the same, bit for bit, on
  one thread or eight (today's guarantee, `tests/parallel.rs`).
- The output cache, playing backward, loops and repeat work on the
  master mix's output as today: nothing changes downstream of it.

### Channels

A bus is stereo.  A mono source (a mono track's output, or a send before
its pan) feeds both sides at unity, as a mono track feeds the mix today.

## Mute and solo

- A muted track or bus is silent on every path: its output and its sends.
- Soloing a track or a bus is for hearing what it produces, and nothing
  else.  Everything goes on being processed as usual; two things only
  change:
  - every feed into the master mix is gated (silent), the soloed one's
    own among them if it feeds the master mix;
  - the soloed track or bus gets a *direct access* to the master mix:
    one more edge of the graph, from its output to the master mix's
    input, not gated.
  No case is special: a track or bus feeding the master mix, one
  feeding other buses, a bus going nowhere (a sidechain source) are all
  soloed the same way.  A soloed track is heard dry: its sends still
  feed their buses, but those reach the master mix gated.  To solo a
  voice with its reverb, put both in a common bus (the voice's output
  and its reverb bus's output going to it): then the voice alone, the
  reverb alone or the two together can be soloed, each at its own point.
  The timing comes from the direct access, as for any edge: by the
  rule above, it gets a delay line if it is shorter than the soloed
  one's other paths (the usual case: the leads do not change, and the
  solo switches at once, on the same frame), and if it is its only
  path to the output, it sets its lead (priming, as for any change of
  latency).
- A soloed track the engine does not have, a monitor track that is off,
  is soloed the same way: every feed gated, and no direct access, since
  there is nothing to reach it from.  That is silence, which is what
  soloing it means: only that track heard, and it gives nothing.  The
  solo moves with the selection, so going down the tracks with one on
  gives each track's sound in turn and silence on such a monitor track,
  never the whole mix.  The engine takes it as SOLO_NOTHING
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
- **What it changes**: the main output only.  Everything is processed
  as usual; the buses, the sends, the devices of their own, the meters
  of the other rows go on.  A muted track probed is heard (as soloed).
  Neither saved nor undone nor exported (as solo).  Probing replaces a
  solo on the output while it lasts; the solo is back when it ends.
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
  (Enter: the output list).  The list reads as the
  signal path, top to bottom.
- `p` (every screen) starts and ends the probe mode.  While on,
  the probe is just before the line selected: on an effect, its input;
  on the destination, the chain's output.  Moving the selection moves
  the probe, from track to track too (in the tracks view, a row probes
  that track's output; the Master row, the mix as it is).  The status
  line says where: "Probe: Lead, before Compressor", "Probe: Lead, its
  output".
- Solo raw (`w`, a track without its effects, level-matched) is gone:
  the probe just after the volume is the dry track, its volume kept.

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

One pass writes the master mix's file and every file bus's, each named
after its bus (the export screen's "What" line: the master mix, the file
buses, or both), with its loudness and frames over full scale
reported.  What a stem holds is set by where its sends are (see File
bus), not by the export.

- Playing, a file bus is not written; a node that reaches only file
  buses is not heard, and may be skipped (an optimisation, not a rule).
  Soloed, a file bus is heard by its direct access, as any bus: a way to
  listen to a stem.
- Mute silences a track on every path, so in the stems too.  A solo is
  for listening: the export leaves it out, the master mix's file and the
  stems the same whatever is soloed (a loop rendered to be played keeps
  it: that is playing).

## Interface

- The tracks view lists the buses among the tracks, each marked as a
  bus; the master mix stays first.  `:` "New bus" asks for its name.
- A track's, a bus's and the master mix's screen ends with "Output:
  Master […]": Enter lists the master mix and the buses that would not make a
  loop (never itself), the system default and the devices (each with
  what plays to it: one may), a file, then its name (beside the export's
  file); the master mix's, the devices only.
- `a` offers the builtin Send among the effects; its details:
  "To: Reverb […]", Enter lists the buses that would not make a loop.
  Its Level parameter is adjusted, automated and linked as any.
- Deleting a bus: what was sent to it goes to its own output instead,
  the sends to it are removed; undone as one change.
- The tracks view and the remote control say where each track goes.

## File format

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) describes the whole file.
In short, each track gains `output: <id>` (none: the master mix; `nowhere`:
nowhere), or `device:
<node>` (`''`: the system default; `device_label` how it is shown), or
`stem: <name>`; the master mix (track 0) has `device:` when not the
system default.  A bus is a track with `bus: true` and no file; a send
is an effect whose settings hold its bus's id.  The ids stay the same
when a bus is renamed.  A project without these loads as today: every
track to the master mix.

## Later

- **Sidechain**: a send feeding an effect's sidechain input instead of a
  bus (the backing vocals ducking under the lead).  Same graph, same
  rule: the effect's sidechain input is one more input at its node's
  lead.  Needs the plugin hosts to give plugins their sidechain ports.
- **A track or bus to a device output** (a headphone mix): done (another
  device; PipeWire drives both with one clock, resampling the other; one
  stream per device; see ENGINE_DESIGN.md, Signal flow).  Other channels
  of the same interface: not yet.  The cue mix of a person recorded: see
  [RECORDING_DESIGN.md](RECORDING_DESIGN.md).
- **A bus going nowhere**: only a sidechain's source, or only metered.

## Steps

Each step ships with its tests, the earlier ones still passing:

1. Buses and outputs, no sends: leads, levels, priming, the file format,
   the interface.  Tests 1 to 3 and 5 below.  Done; solo too.  Without
   sends every path from a node to the mix track has the same latency:
   no delay line, the leads and a bus's pre-roll suffice.
2. Sends: delay lines, automation along them.  All the tests.  Done in
   the engine: starting, each node joins a pre-roll at its own offset
   (see ENGINE_DESIGN.md, Signal flow), which fills the delay lines.
3. File buses (stems) in the export.  Done in the engine: a bus's stem
   is written beside the export's file, in its format.
4. Sidechain inputs.

## Tests

All in the engine (`tests/`), without a sound card, against the
offline render: deterministic, fast, in CI.  The sources are time-coded,
as for today's latency tests (a ramp of its own slope per track, a spike
every 1009 frames), and the test builtin "delay" (a pure delay reporting
its latency) stands for a lookahead plugin.

1. **Null tests.**  A track to the master mix twice: directly, and
   through a bus with a "delay" (or a limiter below its ceiling), one
   copy's polarity inverted: the sum is exactly zero, every frame.  Then
   the same through chains of buses, through sends before, between and
   after delays, into buses with delays of their own.  One frame off
   leaves a residue the size of the signal: it cannot pass by luck.
2. **Impulses.**  A single spike arrives at the expected frame at the
   output, at every bus's input, after every send.
3. **Random graphs** (`proptest`, already a dev dependency): tracks,
   buses, outputs, sends at random places, delays of random lengths
   (0 to 8192 frames), nested buses.  For each, the render equals the
   reference computed by hand from the graph (each path's source,
   gains, and the expected sum): the same frames.  Loops rejected.  A
   failing graph is shrunk to the smallest one that fails.
4. **Automation on its frames.**  Gains automated before, between and
   after delays, on sends' levels and in buses, land on the frames they
   were set for, played and exported.
5. **Live changes.**  During playback: a send added, moved, its bus
   changed; an output changed; a delay's length changed (a latency that
   follows a setting); a bus added and deleted.  After each, the null
   tests give zero again (once primed), and nothing is allocated in the
   callback (the existing allocation checks).
6. **Everywhere it plays**: after a seek, in a loop shorter than a
   delay, backward, at another speed, repeating, and exported: the same
   frames as the reference.
7. **Threads**: the render is the same, bit for bit, on one thread and
   on eight.
8. **Mute and solo**: each case above silences exactly the paths it
   should (a soloed track heard dry, its reverb bus gated).  A bus
   soloed, nested under other buses with delays: its output alone
   reaches the master mix, on the same frames as unsoloed (a null test
   against the bus's output rendered on its own), switching without a
   gap; a bus feeding only a sidechain, soloed, is heard too.
9. **Stems**: file buses start on the same frame as the master mix's
   file, with delays anywhere on their paths and on the master mix's;
   with a master mix chain that does nothing, stems sending at the end
   of each group add up to the mix exactly.
