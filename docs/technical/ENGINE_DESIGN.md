# MixLab audio engine design

MixLab plays and exports through mixengine: a small audio engine written
in Rust, loaded into MixLab as a Python extension, doing only what MixLab
needs.

This document is about the engine as a whole: how the sound flows, which
threads do what, how it plays and how it exports.

- [Why MixLab has its own engine](#why-mixlab-has-its-own-engine),
  [goals](#goals), [what MixLab uses](#what-mixlab-uses),
  [decisions](#decisions)
- [Signal flow](#signal-flow), [automation](#automation)
- [Threads](#threads)
- Playing: [transport](#transport), [what is heard](#what-is-heard),
  [playback speed](#playback-speed), [playing backward](#playing-backward)
- [Export](#export)
- [In MixLab](#in-mixlab), [testing](#testing), [limitations](#limitations)

Its parts have documents of their own:

- [STREAMING_DESIGN.md](STREAMING_DESIGN.md): the source files, resampling,
  and the cache of decoded audio.
- [EFFECTS_DESIGN.md](EFFECTS_DESIGN.md): the built-in effects, the plugins,
  their latency, and what is not computed for silence.
- [ROUTING_DESIGN.md](ROUTING_DESIGN.md): buses, sends, solo and probe, and
  keeping every path on the same frame.
- [DEVICES_DESIGN.md](DEVICES_DESIGN.md): playing to several devices at
  once.
- [RECORDING_DESIGN.md](RECORDING_DESIGN.md): takes and monitoring.
- [ENGINE_INTERFACE.md](ENGINE_INTERFACE.md): what the engine offers to
  Python.

## Why MixLab has its own engine

A general-purpose engine such as ecasound, which MixLab's earlier
versions drove, fits it poorly:

- ecasound is dormant (no release since 2019): bugs found will not be
  fixed upstream.
- MixLab uses an engine in ways few others do (constant seeking, length
  changes, runtime envelope updates), where ecasound has rough edges.
- Its loops cannot be gapless: its looping restarts at position 0
  only.
- Every start prefills silence, every seek through a running engine drops
  the queued audio, and control goes through a text protocol with
  polling.
- Most of its flexibility (arbitrary routing, many audio object types,
  its option language) is unused.  What MixLab needs is narrow and well
  defined, listed below.

## Goals

- Mix dozens of tracks, fast: real-time playback with headroom, and export
  as fast as decoding and plugins allow.
- Instant seeks, sample-exact gapless loops.
- LADSPA, LV2 and CLAP plugins with parameters automated by envelopes at
  runtime.
- Automation changes (moving a marker, editing a ramp) applied while
  playing, without stopping or restarting anything.
- Playback and export run the very same code: an export sounds exactly like
  playback.
- Testable without audio hardware, mostly deterministically.
- Buses and sends, and outputs to several devices at once (see
  [ROUTING_DESIGN.md](ROUTING_DESIGN.md)).
- Overdubs recorded in time with playback, and inputs monitored through
  a track's effects (see [RECORDING_DESIGN.md](RECORDING_DESIGN.md)).

Non-goals: plugin user interfaces, MIDI.

## What MixLab uses

From a typical project, a concert recording of 21 tracks (25 channels),
2 h 40 min, 75 markers:

- Built-in effects: `gain` (in dB, on every track and automated by most
  markers), `pan`, `lowpass` / `highpass`, `clip`; a peak meter per track
  for the VU display.
- LADSPA plugins: zita-reverb (inserted on 5 tracks), sc4 (compressor),
  hardLimiter.
- Automation: one linear envelope per automated parameter, built from
  marker automations (steps with a ramp, or envelopes).
- Mute and solo, mixed by summing.  Muted tracks are still decoded and
  processed, only left out of the sum, so that unmuting is instant.
- Sources: FLAC, 24-bit, 48 kHz, a mix of mono (17) and stereo (4)
  files: 20 of about 2 h 13 min, and a stereo room recording of 2 h 40
  min, which sets the project's length.  Projects in general mix mono
  and stereo sources.

## Decisions

- Language: Rust.  The risky parts are the lock-free structures shared
  with the real-time thread; Rust rejects most data races and lifetime
  errors at compile time.  `unsafe` stays confined to the plugin, PipeWire
  and decoder bindings.
- Packaging: a Python extension module written with pyo3, in a
  `mixengine/` crate inside the MixLab repository.  Plain cargo builds
  it, with the crate's `python` feature (`make`, the Makefile); there
  is no maturin.
- Build dependencies (`mixengine/build.rs`, the Makefile):
  cargo, pkg-config, a C compiler (for `pwshim.c`, a few PipeWire
  helpers and a RealtimeKit request through libdbus),
  clang (for bindgen, which generates the C bindings), and the
  development files of libFLAC, mpg123, lilv, Rubber Band, PipeWire and
  libdbus.
- In-process: there is no protocol to design.  A crashing plugin takes
  MixLab down, which is acceptable with a handful of well-known
  plugins.
- Audio output: a PipeWire stream, through libpipewire directly (as
  libFLAC for FLAC).  The JACK API would go through PipeWire anyway
  (pipewire-jack), and does not give the device's playback position:
  PipeWire reads it from the device every cycle, and a
  PipeWire stream can see it (see "What is heard").
- Source files are decoded by code we control, so that buffering, seeking
  and positions are known exactly
  ([STREAMING_DESIGN.md](STREAMING_DESIGN.md), Source files).
- Exports are written as FLAC with libFLAC's encoder and as WAV by the
  engine itself, so libsndfile is not needed; MP3 with LAME's library
  and Opus with libopusenc, loaded when first used (no build dependency:
  MP3 or Opus export only where they are installed).
- Internal sample format: float32 everywhere, from decoding to the master
  sum.  Overshoots above full scale are harmless inside the engine; only the
  mixed result must fit.  A limiter on the master, before the output,
  handles that (see The master limiter).
- Vectorization: plain iterator loops over slices, which LLVM vectorizes.
  The build is the generic one: no `target-cpu` flag, no LTO.  It already
  vectorizes the simple loops (mixing, gains) with SSE; building for this
  CPU or with LTO made no measurable difference.  No fast-math, and no
  fused multiply-add (`mul_add` is not used): the float operations are
  the ones written, in the order written.  Portable `std::simd` is not
  stable Rust, and not needed so far.

## Signal flow

Each track is read from its file, then goes through its effects in the
project's order, into the master sum or a bus.  The master sum goes through
the mix track (below) to the output: the PipeWire stream when playing, a
file when exporting.

- **Blocks:** processing is in fixed internal blocks of 256 frames
  (`BLOCK`), float32, independent of the device period.
- **The order of a track's effects:** the track's volume (gain) always heads
  the chain (the project pins it there, `Track.ensure_builtin_effects`), so
  the effects that follow see the signal already leveled.  Its pan comes
  next unless effects were put before it: a mono plugin on a mono track,
  which an off-centre pan makes stereo, runs once before the pan, not once
  per channel.
- **Buses** are tracks without a file: a bus sums what goes to it, then runs
  its chain.  The tracks are processed in parallel, and each bus on the
  real-time thread as soon as what feeds it is done (see [Threads](#threads)).
  The mix sums the tracks, then the buses, going to it, in index order.
  Bus b is node (tracks + b) for the effect, parameter and mute calls, and
  for the peaks.
- **Outputs** (`engine::Output`): a track or bus goes to the mix track, to a
  bus, or to an output of its own (`Dest::Out`), a device or a stem.

How buses, sends, solo and delays work together is in
[ROUTING_DESIGN.md](ROUTING_DESIGN.md).

### Channels and pan

- Tracks are mono or stereo, following their source file.
- A track keeps its channel count through its inserts, as long as they allow
  it.  A pan makes it stereo, except a pan left centered and not automated
  on a mono track: the track stays mono, which sounds the same (a mono
  track feeds both sides of the master at unity, a centered pan is unity on
  both sides) and leaves mono-only plugins usable after it.
- Moving that pan off centre, or automating it (even centered), changes the
  channels after it: the track's chain is rebuilt.
- The master is stereo.  A bus is mono when all it sums is mono.
- Pan: on a mono track, it places the signal between left and right; on a
  stereo track, it acts as a balance, attenuating one side.
- Pan law: a linear balance, as ecasound's `-epp` (checked against it).  The
  far side is attenuated, the near side stays at unity; at the centre both
  sides are at unity.

### The mix track

The sum of the tracks goes through a track of its own, the mix track
(track 0 in the project file, "Master" to the user): its inserts, then its
volume and pan, then the master limiter, always last.  Unlike a track's,
its volume and pan come after the inserts, as a plain bus's do and as a
console's master fader does: a fade of the mix volume is then not undone
by a bus compressor, and the volume drives the limiter directly.  Nothing
can be deleted or moved but the inserts; the limiter can be bypassed.  The
engine knows nothing of that order: the project pins it
(`Track.ensure_builtin_effects`).  To the engine it is `mixer::MASTER`, a
track index the effect calls accept (`set_effects`, `set_param`,
`set_envelope`, `set_enabled`); its effects belong to the engine, not to a
session, so they outlive `set_tracks` and can be set before it.

- Its chain runs on the sum, before the output cache (`Mixer::render`;
  in the export and a loop's rendering, `export::mix`, by the same blocks
  and frames): what is cached, played backward and rendered for loops is
  the mix as the mix track makes it.  A change to it is a mix change.
- The master limiter comes last (next section).

### The master limiter

It is always last, on the mixed result, in playback and export alike, so
both stay identical.  Its gain reduction is reported to the UI, so that an
overshooting mix shows instead of being silently squashed.

- **Where it runs:** after the output cache, on everything played (forward,
  backward, rendered loops) and exported.  In the mix track's chain, its
  place is a pass-through (`LimiterSettings`) holding its settings, which
  the engine reads (`effects::limiter_config`) and sends to the limiter
  directly (`Command::Limiter`): a change to them is not a mix change.
- **Why not before the cache:** that would store its output 71 frames late
  (its delay), so that playing the cache backward would be heard 142 frames
  off.  Nothing can come after it in the chain, so where it runs makes no
  difference to the sound.
- **Settings:** ceiling (dBTP, default -1) and release (ms, default 50).
  They do not follow automation.  Bypassed, it only delays (its 71 frames
  stay, so that bypassing does not make the sound jump); its gain releases
  to unity from where it was.  Its safety clip at the ceiling counts what it
  clips.

It limits the true peak.  A sample's peak, for the limiter, is the largest
of the sample and of the values the signal reaches between it and its
neighbours, found by oversampling 4 times with the export meter's filter (16
taps per phase, `loudness::oversampling_filter`).  So the ceiling holds
between the samples, where an MP3 or AAC encoding or a player's converter
would otherwise go above it (by more than 1 dB).

- **Delay:** 63 + 8 = 71 frames (`LIMITER_LATENCY`).  The filter's view lags
  by 7.875 samples: the audio is delayed 8 samples before the limiting
  proper, and each sample takes the oversampled values on both sides of it
  (two steps').
- **Cost:** 128 multiply-adds per frame, in f32, computed tap by tap over
  blocks of 256 frames before the limiting proper (vectorized, which they
  would not be inside the per-sample loop).
- **Exactness:** the ceiling is met to the bit.  The needed gain is taken 2
  float steps under it, or the gain's rounding would put a sample one step
  over, for the safety clip to count.  The values between samples are
  credited 0.03 dB more (`TP_MARGIN`): they also depend on the neighbouring
  samples' gains, a little higher before a peak, which would otherwise let
  loud noise reach 0.015 dB over the ceiling.

### Full scale and denormals

- Whatever the limiter does, the output is clipped at full scale where it
  becomes integers, and what was clipped is counted.  The export does it in
  every format but 32-bit float WAV, which keeps what is beyond full scale.
  Playback does it at the end of each callback, after the stretcher
  (`dsp::clip_output`), as the audio server converts.  Both counts are
  reported (`Status::clips`, the export's result).
- On x86-64, denormals are flushed to zero (FTZ and DAZ,
  `dsp::NoDenormals`, which does nothing on other processors): a plugin's
  tail fading out reaches them, and each operation on one costs about 100
  cycles.  This is set in the real-time callback, the decoding and rendering
  workers, the export threads and the LV2 worker.  The mode is put back
  where a thread is not the engine's own (the caller's, during an export or
  a loop render).

## Automation

- Each automated parameter follows an immutable envelope
  (`envelope.rs`): a list of (frame, value) points, joined by straight
  lines.  There is no curve field: two points at the same frame make a
  step.  Before the first point the value is the first point's, after
  the last point the last one's (as ecasound's -klg).  Points whose value
  is not finite (NaN, infinity) are left out.
- Editing builds a new envelope (from Python's (seconds, value) points)
  and sends it to the real-time thread as a command, through the
  single-producer single-consumer queue.  The real-time thread puts it
  in place and sends the old one back through a second queue, the
  garbage queue; the control side frees it the next time it sends a
  command (`Session::cmd`).  Replaced effect chains go the same way.  No
  lock and no freeing in the real-time path, and editing never
  interrupts audio.
- Evaluation:
  - gain, amplitude, pan, mono and a send's level: per sample;
  - the other effects (the filters, clip, and plugins, which take one
    value per `run()` call) get their parameters at the start of each
    sub-block: blocks are split every 32 frames of the project timeline
    (`CONTROL`) and at every envelope point, which puts steps exactly on
    their marker.

## Threads

| Thread | What it does |
|---|---|
| Real-time thread | PipeWire's: applies the commands, mixes, publishes what the UI reads |
| Mixing helpers | Process tracks along with it |
| Decoders | Fill the cache ([STREAMING_DESIGN.md](STREAMING_DESIGN.md)) |
| `mixengine-watch` | Wakes the decoders for the real-time thread |
| Python's | The UI, and its background work |
| Export threads | One export's, while it runs ([Export](#export)) |
| `mixengine-takes`, `mixengine-sync` | Write takes ([RECORDING_DESIGN.md](RECORDING_DESIGN.md)) |
| The follower (`follow.rs`) | Reads how late each device plays ([DEVICES_DESIGN.md](DEVICES_DESIGN.md)) |

They talk through two queues and a shared structure:

- **Python to engine:** commands (such as play, stop, seek, loop, set
  parameter, swap envelope, replace a chain, mute, solo) go through a
  lock-free single-producer single-consumer queue of 1024 commands.
- **What comes back to be freed:** what the real-time thread replaces
  (chains, envelopes, stretchers, loop renderings) comes back through a
  second such queue, the garbage queue, and the control side frees it
  whenever it sends a command.
- **Engine to Python:** what the UI reads, such as the position, the peaks,
  the limiter's reduction and the count of starvation pauses, is in a shared
  structure.

### The real-time thread

It is the PipeWire stream's process callback, run by PipeWire's data thread
with real-time priority (`mixengine/src/output.rs`).  It applies pending
commands, runs every track's chain, the sum and the master, and publishes
position and meter peaks.  It makes no allocation, takes no lock, and does
no I/O and no Python.

- **Cycles:** the stream asks for cycles of 1024 frames (`node.latency`
  1024/rate) at the project's rate (`node.rate`), or as many as
  `Engine::set_stream_frames` says: MixLab asks for 128 while a monitor
  track is on ([RECORDING_DESIGN.md](RECORDING_DESIGN.md)).
- **The silent output** ("none", for tests) runs the callback from a thread
  of its own at the same pace, in cycles of 1024 frames too, each timed when
  it was due, not when the thread woke: a clock as steady as a device's.
- **Volume:** the streams always start at full volume
  (`state.restore-props` false).  WirePlumber otherwise gives a stream the
  volume it remembers for its `media.role`, the one of the last music player
  turned down, and mixers do not show it.

### The mixing helpers

The tracks of a block are processed by the callback and a pool of helper
threads (`mixengine/src/parallel.rs`; the cores but one, at most 7;
`Engine::set_mix_threads`).

**Sharing the tracks.**  Each thread takes the next track not taken (one
atomic word: the job's generation, its size and the next track), and
processes it into the track's own buffers.  The callback then sums them in
track order, so the mix is the same, bit for bit, as on one thread
(`tests/parallel.rs`).  The callback works too, and waits only for tracks a
helper has already taken: a helper waking late finds nothing left.  The mix
track's chain, the limiter and the stretcher stay on the callback.

**The buses.**  A bus starts as soon as what feeds it is done
(`mixer::Flow`), rather than after all the tracks:

- Each track, once rendered, is noted by its thread (level, sends, delay
  lines) and counts down the inputs of the buses it feeds.  A bus with none
  left is listed ready.
- The callback processes the ready buses before each track it takes, and
  while it waits for the helpers' last ones.  Each bus sums its inputs in
  its fixed order: the same mix to the bit.
- The buses stay on the callback's thread.  Run on whichever thread gave
  their last input, their plugins' state moving between cores, they took
  longer, and the callback spun meanwhile.
- With a solo or a probe (one delay line for it), or a bus to make ready
  first (after a seek: see `render_bus`), the buses are processed after all
  the tracks.

**Real-time priority.**  A helper that has taken a track could be preempted,
so helpers take part in a real-time callback only once they run at its
priority.  Refused, the callback mixes alone.

- The callback's priority is asked of the kernel at each block
  (`sched_getparam`: RealtimeKit may change it from outside, which the C
  library's `pthread_getschedparam` would miss).  Each helper says which
  priority it has once it has it, so that one still getting a priority no
  longer wanted is not counted.
- A thread is made real-time (`output::acquire_rt`) through the thread
  utilities of the PipeWire context of an output playing, if any
  (module-rt's: RealtimeKit, or the process's own rights;
  `pw_thread_utils_acquire_rt`, the global ones, does nothing since PipeWire
  1.0).
- module-rt acts only on PipeWire's own threads (since PipeWire 1.6 at
  least).  So when it refuses, or with no output, RealtimeKit is asked
  directly over D-Bus (`pwshim.c`, libdbus).
- Through RealtimeKit the request is answered later: the helper waits (up to
  1 s) to find itself real-time.  An output stopping waits for a request in
  progress.
- A helper refused asks again after 1 s, then twice as long each time up to
  64 s (RealtimeKit allows 25 requests per 20 s by default).  Refusals are
  counted (`Status::rt_refused`, logged once by MixLab).

**Their life.**  The helpers are the engine's, shared by its successive
mixers (`set_tracks`), so they are neither started nor made real-time again
each time.  A second caller while one runs a job (never, as mixers play one
at a time) mixes alone.  Between blocks the helpers spin 50 µs (the next
block of the cycle follows: 16 per cycle at 4 times the speed), then sleep
until woken.  A track that panics (a bug) is counted done wherever it ran:
the block ends as any other, then the panic goes on from the callback (a
helper lives on).

### The decoders

A pool of workers at normal priority, whose number is set with the tracks:
twice the cores, never more than the tracks (a thread beyond them has
nothing to do).  From storage slow to answer they mostly wait for their
reads, and a seek, which wants a page of every track, lands sooner the more
wait together.  More than twice the cores only shares them, the pages wanted
first waiting their turn (measurements in engine.rs, `decoder_threads`).

- **One job per track at a time:** a worker checks a track out for the
  duration of a job, so different tracks decode in parallel, but one
  decoder is used by one thread at a time (libFLAC, mpg123, libopusfile and
  the WAV reader are not thread-safe per stream).
- **The most urgent page first,** across all tracks, among those whose track
  is not checked out ([STREAMING_DESIGN.md](STREAMING_DESIGN.md), What is
  decoded first).
- **Off the real-time thread:** decoding includes resampling, and the
  workers also put retired pages back on the free list once the real-time
  thread is past them.

**Why a pool,** and not one thread per track: the kernel would then see
dozens of equal threads, and cannot know that the first page of every track
after a seek matters more than the read-ahead of another one.  Seek latency
stays about one page decode per track spread over the workers (a few ms for
21 tracks), however many tracks there are.

**Waking them.**  The workers sleep until something wakes them, and a worker
taking a job wakes another, so that work spreads over the pool.

- The control side wakes them when it changes what is wanted.
- What the real-time thread publishes wakes them through a bell
  (`cache::Bell`).  At the end of each cycle, it compares what it published
  with what it published when it last rang.  It rings when the playhead has
  moved by 2048 frames, when a seek is done, when a read distance changes,
  or when pages the decoders retired have come free.
- Ringing unparks a thread of its own, the watcher (`mixengine-watch`),
  which wakes a worker.  This takes no lock in the real-time thread, and the
  futex wake behind it happens only when the watcher is asleep.
- Nothing changing, nothing wakes: a stopped engine's decoders don't wake at
  all.  Playing, the watcher wakes about 25 times a second at 48 kHz.  The
  decoders learn of a page coming into the read-ahead within 2048 frames,
  far less than the read-ahead itself, which is at least a page of 16384
  frames.
- They do not poll, because polling would wake them all the time, and take
  processor time while idle.

### Python's threads

The slow calls release the global interpreter lock (loading tracks and
plugins, setting effects and parameters, exports, loop renderings,
`track_loudness`, the effect catalog).  The others keep it, which includes
starting an output or an input and stopping a take, although these can wait
for PipeWire or for the take's writer.

A call waits for the real-time thread in two cases only:

- The command queue is full.  `Session::cmd` retries every millisecond for
  up to 500 ms, then keeps the command in a backlog.  The backlog is sent,
  in order, before any later command and whenever the state is read, so no
  command is lost.  (Without an output, `Session::cmd` applies the queued
  commands itself.)
- `set_tracks` is called while playing.  It waits for the old mixer to fade
  out, 200 ms at most.

## Transport

Positions are in samples.  All tracks share one playhead and always play
together: no track ever plays while another one waits for its samples.  At
the end of the project, playback stops, except while a take is recorded: it
then goes on in silence.  A project with no file has no end if an oscillator
sounds in a bus or in the master mix: it plays until it is stopped.  Played
backward, it goes over what the output cache holds, as any project.

### Seeking

A seek is a command.  The real-time thread keeps playing the old position
while the decoders fetch the new one (a few ms), then fades it out over one
block (256 frames, 5 ms) and switches every track at the next block, which
fades in.  It is not a crossfade: that would run the tracks' effects at two
positions at once, with one effect state.

A seek while stopped just waits for the pages before play can start.
Successive seeks while waiting replace the pending target.
[STREAMING_DESIGN.md](STREAMING_DESIGN.md) follows one step by step.

### Starvation

Readiness is checked one block ahead: before rendering a block, the
real-time thread checks that every track has the samples of the block after
it.  This leaves one block to react smoothly.

If some track will miss them, the current block fades out, and the whole mix
pauses: silence goes out, the playhead does not advance and plugins are not
run (their state, such as a reverb tail, waits too).  When every track is
ready again, playback resumes with a fade in, at the exact sample where it
paused.  Each pause is counted and reported to the UI.  It should never
happen with a generous read-ahead; it is a safety net, not a mode of
operation.

While a seek is under way, the old position playing on may run dry too (the
decoders gone to the target, slow storage): silence until the seek lands,
not counted, since that is not what the listener waits for.

An export never pauses: it decodes what it needs itself, in its own threads,
before mixing each chunk.

### Underruns

PipeWire's stream interface gives no underrun count of its own, in 1.0 as
since.  The output's callback counts, from PipeWire's time of each cycle
(`pw_time.now`):

- the cycles it finished after the next one was due (the mix slower than the
  sound it makes);
- the cycles that began more than 1.5 cycles after the one before (cycles
  skipped: the device's underrun, or a machine too busy to run the graph in
  time).  A pause of 2 s or more between two cycles is the stream stopped
  and started again, not counted.

`Engine.xruns()` gives both counts for the main output.

### A mix that does not keep up

It plays with gaps, and MixLab lives on (`mixengine/src/rest.rs`).

RealtimeKit gives its priority only with a limit (`RLIMIT_RTTIME`, 200 ms):
the kernel kills the whole process, saying nothing, once a real-time thread
has run that long without sleeping.  A callback always late finds the next
cycle already due, and never sleeps.  It therefore asks the kernel at each
block how long it has worked since it last slept (`getrusage`: its processor
time and its voluntary context switches), and after 50 ms it sleeps for
10 ms.  The interface and the decoders get the processor meanwhile, so that
what was asked can be undone.  The mixing threads sleep when the callback
does.  A callback that keeps up sleeps at each cycle and never rests this
way.

On a Raspberry Pi 5, a project at 192 kHz played below speed 1 is such a
mix: Rubber Band alone takes more than the callback's time there.

### Loops

There are three kinds:

- **Exact** (`LoopKind::Exact`): the real-time thread wraps from the end
  sample to the start sample inside a block.  It is gapless and exact, and
  changing the region or the automation applies at once.
- **Faded** (`LoopKind::Faded`, MixLab's repeat): the same, but the block
  that would reach the end fades out and the loop restarts at its start with
  a fade in, as a seek (the seek's sequence number is the last one asked, so
  nothing waiting on seeks notices).
- **Rendered** (`LoopKind::Rendered`, MixLab's marker fine-tune): the loop
  is computed beforehand, and played from the output cache (see
  [Rendered loops](#rendered-loops)).

The faded loop is for passages whose end and start do not join: there is no
click at the wrap, and changes to the mix are heard at once, unlike a
rendered loop, which falls silent while rendered again after each change.
Its wrap is not a seek for what is heard: the faded block is noted as
played, the start from the frame after it (a seek supersedes what was still
to be heard; this would show the start a latency early, and a marker or a
stop there would go to it).  Its limits:

- The faded block is the one before the block that would reach the end, so a
  pass is up to 255 frames short of the region.
- It does not play backward (its fade blocks are not cached: it stops at its
  start), so MixLab makes it a rendered loop to go backward.

## What is heard

The position the engine reports, with an output, is the one leaving the
speakers, not the one being mixed (`mixengine/src/heard.rs`).  The mix
runs ahead of the sound by the master limiter's delay (71 frames),
the stretcher's delay at speeds other than 1, the period being filled
(an output cycle), and the device's buffer after it.  A marker
set while listening (Enter) goes where the sound was, and a stop (Space)
too.

### Runs of positions

- The real-time thread keeps a short history of runs: from output frame
  N on, project position P moving by R per frame (1 forward, -1
  backward, the speed through the stretcher, 0 still: silence, a pause,
  a stop, a seek not heard yet).  Consecutive runs that continue each
  other merge.  Each run also has the number of the stretch of playback
  it belongs to (`Run::leg`).  A jump, such as a seek or a loop's wrap,
  starts a new number; a pause or a stop does not.  Recording uses it to
  tell a jump, which ends a take, from an output that has fallen behind,
  which does not.
- Each output cycle it publishes, with the cycle's start time
  (monotonic clock), the runs from the frame heard then (the cycle's
  first frame less its latency, below) up to what is mixed.  With them
  go the runs of the 200 ms before (`heard::BEFORE`), if there is room,
  for recording only: the input's sound comes its latency after it was
  captured, and what is heard may have changed since.  The control
  side reads the clock when asked and extrapolates within those runs:
  the position is exact to the frame, between cycles as well.
- A seek shows its target at once, still until its frames are heard
  (rather than what drains to the speakers meanwhile).  Until the seek
  lands, the control side shows the target it asked for; the mixer says
  the seek done (`seek_done`) only once the cycle it landed in has
  published its runs, so that no reading in between extrapolates from
  the runs of before the seek (the old position for a moment: a seek
  then play from the end showed the end once).  Turning
  backward is heard as it reaches the speakers: the position goes on
  forward until then.
- Stopping, the control side reads the position heard and sends it
  with the stop: once faded out, the playhead goes back there, so that
  playing again resumes where the sound was when stopping, not where the
  mix was.  It shows stopped there at once.
- Without an output (tests, offline drivers) nothing is heard: the
  position is the mixer's, and a stop stays where the fade-out ends.

### The latency

Each cycle (`output.rs`), it is the frames from the cycle's start until the
first frame given is played by the device, as PipeWire's stream reports it
(`pw_time`): `delay`, the delay to the device, plus `buffered`, what
PipeWire's converter holds.

The delay to the device is the fill the ALSA driver keeps the device's
buffer at (the period plus its headroom; the driver writes our buffer in the
same cycle, behind what the device still has to play, and follows the
device's playback pointer to hold that fill), plus any latency declared for
the device (a user's latency offset, `latency.internal.*`).  On ALSA's dmix
with periods of 1024: 1024 frames.  The silent output is heard at once
(latency 0).

- The driver clock's own `delay` (`spa_io_clock`), the fill as read from the
  pointer at each wakeup, is the same figure, but noisier: it is read when
  the driver wakes up, and paired with the cycle's smoothed time.  Adding it
  to `pw_time.delay` counts the device's buffer twice.
- PipeWire does not see what a device delays after its playback pointer (a
  codec, a FIFO: what ALSA's `snd_pcm_delay` adds to the buffer fill): its
  timing comes from the space free in the buffer.  For the position
  reported, such a lag counts only once it is declared to PipeWire, as a
  latency offset on the device.  The lag set in MixLab's Devices view is
  another thing: it lines the outputs up with each other
  ([DEVICES_DESIGN.md](DEVICES_DESIGN.md), A device's lag).

### Checked against a device

`tests/device.rs` runs a private PipeWire, its ALSA driver playing to a fake
device (`tests/device/pcm_mixtest.c`) whose pointer moves at exactly the
sample rate and which tells when it plays each burst of a test track.

- When a burst plays, the position reported must be the burst's, within
  1 ms, in every mode (playing, a seek, a stop and playing again, loops,
  rendered loops, backward), and within 8 ms at half speed (Rubber Band
  spreads a sharp attack ahead of it, about 5 ms at half speed; a smooth
  sound lands within a few frames).
- Three device setups: periods of 1024 as on dmix; with 512 frames of
  headroom and a lag of 480 declared; periods of 256 with a lag of 96.
- A period, the limiter's lookahead or the stretcher's delay counted wrong
  fails it.

## Playback speed

Playback can run slower or faster with the pitch kept (0.25 to 4), to
place markers by ear: slow down around the spot, back up if too far,
drop the marker where it is heard.  Only what plays changes; the mix and
the export do not.

- The stretcher is Rubber Band (librubberband, R3 "finer" engine, its
  real-time mode), the reference library for this; the faster R2 engine
  smears transients more at strong slowdowns.
- It sits on the master output, after the limiter (and after the output
  cache, which keeps the mix as computed at normal speed): one
  stretcher for the stereo master rather than one per track, and
  everything upstream (transport, loops, playing backward, fades) is
  unchanged.  At speed s, a callback of N frames needs about s·N frames
  of mix: the mixer renders blocks of BLOCK frames into the stretcher
  until it has N frames to give.
- Faster playback needs the project read ahead faster: the decoders'
  read-ahead (2 s) is scaled by the speed above 1, as long in time.
- When playback has stopped and the stretcher has given out the end of the
  sound, it stops running (no CPU spent on silence); the next play brings a
  fresh one.
- Rubber Band allocates when created and when reset, never while processing
  or changing the ratio.  The mixer never resets it: stretchers are made on
  the control side and handed over by a command, the old one going back to
  be freed; its maximum process size is BLOCK.

### Leaving speed 1

At speed 1 the stretcher is bypassed: playback stays bit-exact with the
export.  Going to another speed, or playing at one, starts a fresh
stretcher, created on the control side, and without a gap:

1. On its first run it is fed its preferred start pad (2048 frames) from the
   last frames the mixer gave out (a ring of them, `Feed::preceding`: what
   was just heard at speed 1, or silence).
2. Its start delay (2048 output frames, about 40 ms, which would play as
   silence) is dropped: its first frame out is the one after the last one
   heard.
3. The output fades over 512 frames from the frames fed as they are (what
   speed 1 would have played next) into the stretched sound.

The fade is needed because that first frame's waveform does not join the last
one heard (a phase vocoder keeps the sound, not the phase: a click), and the
stretcher takes about 5 ms to reach its level.  The stretched sound is first
aligned to the frames fed (up to 256 more of its frames dropped, as many as
make the two most alike, as WSOLA does), so that they do not cancel out in
the fade.

Dropping the start delay means computing that much more output:

- Below speed 1, this is done in the first callback.
- Faster, that output takes proportionally more input, all of it mixed (at
  4, 8192 frames of every track through its effects), too much for one
  callback.  So the stretcher first plays its input as it is (the sound
  going on at speed 1, `lead`) while it catches up, mixing at most 3 times
  what speed 1 would per callback (`catch_up`), then joins the stretched
  sound from there as above.  This lead-in lasts 50 ms at 1.19 to 130 ms at
  4.  It happens only when a stretcher starts (from speed 1, or playing
  again), not from one speed to another.
- Rubber Band's very first analysis takes a few ms more (setting up, once
  per instance): `Stretcher::new` goes through it on silence and resets, on
  the control side.

### Coming back to speed 1

The mixer plays on directly from the position heard, at full level, and the
output fades over 512 frames from what the stretcher had still to give
(`Stretcher::finish` takes it, feeding more if needed) into the mixer's sound
(`blend_out`).

- The stretcher's sound must go on from its last frame given, so the
  alignment moves the mixer's: the stretcher plays alone for up to 256
  frames, as many as make the two most alike, and the mixer starts after
  them.
- What the mixer will play is known beforehand: it is what was fed to the
  stretcher from the input frame heard on (it keeps its last 32768 input
  frames, `INPUT`).
- The limiter's lookahead is cleared (`Limiter::clear`): it holds the mix
  last fed to the stretcher, from further on, which would otherwise come out
  first.

### The position heard

The mixer's playhead runs ahead of what is heard by what the stretcher
holds.  Each block fed is recorded (input frames so far, playhead before and
after, audible or not) in a ring.  The output given so far, times the speed,
says which input frame is being heard, and the ring which playhead that was.
The position reported is that one, so a marker dropped at slow speed lands
where it is heard.

- While silent (stopped), the playhead itself is reported, so seeks show at
  once.
- A seek fed but not heard yet reports its target, and coming back to speed 1
  then goes there.
- Speed changes make the output-to-input count drift a little: it starts
  afresh with each stretcher.

### What it costs

The extra mix rendered at speed 2 doubles the mixer's load while playing
faster.  The longest callback, which must take less than a cycle, is in
`Status::cycle_ns`.  The hardest moment is starting at 4 times the speed,
because of the catch-up.  A Raspberry Pi 5 plays a 27-track project at any
speed without a dropout, Rubber Band taking about half of the callback there
at 4.  Its faster R2 engine would lighten the steady callbacks, but not a
start, and is not used.

## Playing backward

Effects have tails (reverbs, compressors): the mix can only be computed
forward.  Playing backward therefore replays the mix computed while
playing forward, from an output cache (`mixengine/src/outcache.rs`):

### The output cache

- Forward playback writes every clean block of the mix to it, before the
  master limiter.  A block with a fade (a seek, a start, a stop, a
  starvation) is not written; one in which an exact loop wraps is, both
  sides of the wrap.  Nothing is written while a live track is on.
  Backward playback reads it in reverse, still through the master limiter,
  and computes nothing: no decoding, no effects.  Forward playback does
  not read it, except in a rendered loop (below).
- Pages of 4096 stereo frames, each with the range of frames it holds.  A
  write next to or across the range extends it; a write elsewhere in the
  page replaces it (the newest wins).  Rewriting a cached page evicts
  nothing.  When every slot is in use, a new page replaces the page least
  recently written or read.  Default size: 256 MB (about 11 minutes at
  48 kHz).  No read-ahead: only what was played can be played backward.
- Only the mixer (real-time thread) uses it: no locks, no atomics, all
  memory allocated when the mixer is built (zeroed: mapped lazily).
- Any change to the mix (parameter, envelope, effect chain, bypass, mute,
  solo, probe, routing) flushes it at once by bumping a generation number;
  a new set of tracks builds a new mixer, hence a new cache.  During
  backward playback a change goes forward again from there (the flush
  waits for the backward fade-out, which still reads the cache).

### Turning and seeking

- Turning backward: the forward playback fades out over one block without
  moving, then backward playback fades in from the last frame heard.
  Turning forward: the backward playback fades out, then forward playback
  fades in where it is (as after a seek).  Stopping resets the direction:
  playing again goes forward.
- Seeks work backward too: the current block fades out, and playback
  goes on backward from the target with a fade in.  If the frames before
  the target (or the current position) are not cached, playback stops
  there: `exhausted` is set, the position is published, and playing again
  goes forward from there.  So does reaching the start of what was
  played.
- An exact or rendered loop plays backward too: reaching its start goes on
  from its end, seamlessly.  Forward playback caches both sides of the
  loop's wrap (what was heard there), so once the loop has played through,
  backward playback has all of it.

### Rendered loops

In a rendered loop (`Engine::set_loop(Some(region), LoopKind::Rendered)`;
MixLab's marker fine-tune uses only these), the mixer plays the loop from the
output cache in both directions and writes nothing there, so that every pass
sounds as when playing through, whichever the direction.

- **Rendering:** `Engine::loop_prime_job` renders the region with the
  export's code, from 3 s before the loop so that reverb tails and
  compressor envelopes are as when playing.  It reads the tracks from the
  decoded-audio cache when it can.  Its last 5 ms fade into the frames
  before its start, so the wrap goes on as the song does into the start.
- **Handing it over:** `Engine::prime` gives it to the mixer
  (`Command::Prime`), which stores it in the output cache.  Until then the
  loop waits in silence (a loop that replaces playback fades the mix out
  first).
- **A change to the mix** fades the loop out, flushes the cache, and waits
  again, in the same direction, for a new rendering.
  `Engine::loop_needs_prime` tells (the mix and the loop as last rendered),
  and MixLab's ticker has it rendered in a background thread
  (`Engine.prime_loop()`, without the GIL or the engine lock).
- **Out of date:** a rendering is discarded if the mix or the loop changed
  since it started (a generation number, bumped by every change).  One that
  arrives while playback fades out before a flush is stored after the flush.
- **While a probe is on,** a loop is not rendered: it plays as mixed.

A loop played by the mixer (not rendered) can be primed too before playing
it backward: then all of it plays backward at once.

## Export

The same graph, run in a plain loop instead of the output's callback, writing
the mix to a file, through a temporary `.part` file that replaces the target
only once the export is complete (`export.rs`; the formats in `encode.rs`).
It runs alongside playback, which goes on meanwhile: the call waits for it,
without the GIL or the engine's lock.

An export ignores the solo, which is for listening.  It refuses to write over
a file that a track plays, and so does each stem.

### Formats

| Format (`ExportFormat`) | What can be chosen |
|---|---|
| FLAC | 16 or 24 bits, compression level 0 to 8 (24 bits, level 5 by default) |
| WAV | 16 or 24-bit integer PCM, or 32-bit float with its fact chunk (the samples unrounded); a plain RIFF file, refused beyond 4 GB |
| MP3 | A constant bit rate, or LAME's variable one, V0 to V9 |
| Opus | A variable bit rate around the one asked, 32 to 510 kbit/s |

- **Rate:** the project's, unless the export asks for another
  (`ExportJob::at_rate`: the range, the tracks' offsets and the envelopes are
  scaled to it, the files are opened at it, and the effects and the limiter
  run at it).  MixLab always renders Opus at 48 kHz.  Asked for Opus at
  another rate, the engine leaves the resampling to libopusenc.
- **Full scale:** the master limiter keeps the mix within it, and the
  conversion to integers clamps whatever is left (counted, and reported if
  any).
- Dither (FLAC and WAV, asked for at 16 bits): triangular (TPDF), one
  step peak, the sum of two uniform values added before rounding; its
  generator (xorshift64*) starts from the same seed at every export, so
  a file does not depend on when it was made.  Not needed at 24 bits.

### Mono or stereo

The file has one channel when everything heard in it is mono, else two, and
each stem likewise (`export::file_channels`).  It is known before anything
runs, from the tracks' files and what each chain gives
(`effects::chain_channels`), as a bus's channels are
([ROUTING_DESIGN.md](ROUTING_DESIGN.md), Channels), since a writer needs it
to start.  Two things differ from a bus's channels:

- A muted track or bus counts for nothing, as nothing unmutes it during the
  export, and a monitor track neither, being silent there.
- The mix track's effects count: a pan off centre or a reverb makes the file
  stereo, a "Stereo to mono" makes it mono.

The sound is not looked at: a stereo file with the same sound on both sides
makes a stereo export.  The mix runs on two channels all the same, both alike
when it is mono, and the left one is written, so the file holds what plays.

### Encoders

libmp3lame and libopusenc are opened with dlopen when first used (`dl.rs`,
shared with the Opus decoder): `encode::mp3_encoder`, `Engine.mp3_encoder()`
and `encode::opus_encoder`, `Engine.opus_encoder()` give their versions, None
when they are not there.

- **FLAC:** libFLAC writes a seek table, so that the export itself seeks
  quickly when played back or reused as a source.
- **MP3** (`libmp3lame.so.0`): given the float samples
  (`lame_encode_buffer_ieee_float`), mono or joint stereo, quality 2.  The
  LAME tag (the encoder delay and padding: gapless) is written over the first
  frame once the file is complete, so a decoder that honours it (ours,
  ffmpeg) gives back exactly the frames exported.
- **Opus** (`libopusenc.so.0`): given the float samples interleaved
  (`ope_encoder_write_float`).  The bit rate is set with `OPUS_SET_BITRATE`,
  the rest left to libopusenc (variable bit rate, music or speech chosen as
  it goes).  The pre-skip and the end's trimming are in the file, so a
  decoder that honours them (ours, libsndfile, ffmpeg) gives back exactly the
  frames exported.

libFLAC encodes on one thread.  libFLAC 1.5 can encode on several, but that
does not make an export faster: the encoding runs alongside the mixing and
the limiter, and never holds them up.

### In parallel

The graph runs in chunks of 65536 frames (`CHUNK`).  As many scoped threads
as there are cores take the tracks and the buses one at a time (`Jobs`).  The
result is the same whatever the number of threads.

- **What is ready:** a track or a bus takes a chunk once it is done with the
  one before, and a bus once what feeds it is done with the same.  Decoding
  is sequential per track, with the export's own decoders and no cache.
- **What goes first:** the earliest chunk, then the costliest track or bus by
  its time on the chunk before, that of the buses waiting for it counted.  So
  one costly track (a voice with a reverb) does not hold the others up behind
  it.
- **Three chunks are under way at once** (`AHEAD`).  While a voice's bus runs
  its autotune over one chunk, its tracks are at the next, and the reverb the
  voice goes to at the one before.  The pace is that of the costliest track
  or bus alone, not of the longest way from a track to the mix.
- **Why not more:** a track or a bus cannot take two chunks at once, as its
  effects go on from where the chunk before left them.  More chunks only let
  the quick ones get further ahead of the slowest, and take memory.  Two are
  nearly enough; the third is a margin for longer chains of buses, or when
  the slowest one changes from chunk to chunk.
- **What is kept:** each node leaves what it gives of a chunk apart (`Gave`),
  its delay lines already read, until the chunk is summed.  Only what sounds
  takes memory (`Pool`).
- **Silence:** a track outside its window for a whole chunk costs next to
  nothing: nothing read, no silence written or summed.  A concert cut into
  hundreds of pieces has few of them sounding at once.
- **On the caller's thread:** the sum (in track order), the mix track, the
  limiter and the writing, over one chunk while the workers go on with the
  next ones.  A costly mix track (an equalizer) costs no time unless it is
  the slowest part.  Its latency, which sets how many frames to mix, is known
  only once it ran: until then, only chunks that are whole without it are
  begun.

Its speed is bound by decoding and plugins, reverbs above all.

### Loudness

It is measured on what is written (`loudness.rs`), on a thread of its own, a
chunk while the next is mixed: integrated loudness (ITU-R BS.1770-4:
K-weighting, 400 ms blocks, absolute and relative gates), true peak (4x
oversampling) and sample peak, returned with the frames clipped
(`ExportReport`).  A mono file is measured as one: its loudness is what any
meter reads in it, 3 dB lower than the same sound on two channels.

## In MixLab

The engine is built into the Python module by `make` (the Makefile),
in `mixengine/target/python/` (plain cargo builds, without the python
feature, would replace it in `target/release/`); `mixlab/mixengine.so`,
a symbolic link in the repository, points to it.

`mixlab/engine.py` (MixEngineController) translates the project model:
effects by id, envelopes, with the base value held until the first point
(`services.envelope_points` adds the points for it, as the engine alone
would hold the first point's value), mute and solo, loops, seeks, meters,
export.  Effects the engine cannot load (a plugin not installed) pass the
audio through, with a warning.  Parameters are matched with the plugin's
by name when a project loads (`effects.align_parameters`): a plugin that
gained or reordered ports still gets each value on the right control.

Effect ids are the engine's: `gain`, `amplitude`, `pan`, `mono`,
`time-delay`, `oscillator`, `send`, `envelope-send`, `lowpass`, `highpass`, `clip`,
`limiter` (the mix track's), `truepeak-limiter`, `ladspa:LABEL`, `lv2:URI`, `clap:ID`.
`fade-in` and `fade-out` are MixLab's own: the engine gets each as an
`amplitude` (`mixlab/fades.py`).

The master mix plays to the device given with `--output`, else to the one
chosen in the project, else to the "auto" output (`master_target` and
`choose_device` in `mixlab/engine.py`): the PipeWire sink ALSA's default
goes to when there is one, else PipeWire's default sink.  "silent"
silences the master mix while the devices of tracks and buses still play.
"none" uses no PipeWire at all.  `mixlab.py --list-outputs` lists the
devices.  When the audio server runs at another rate than the project,
PipeWire converts: the stream gives audio at the project's rate (and asks
the graph for it, `node.rate`); if the device runs at another rate,
PipeWire's converter resamples (`output.rs`).

## Testing

Decoding is behind a trait, `Source { seek(frame), read(buf) }`: the FLAC,
MP3, Opus and WAV decoders in production, and in tests a synthetic source
whose samples tell their position ([STREAMING_DESIGN.md](STREAMING_DESIGN.md),
Tests).

The tests are the unit tests in the sources, which `cargo test` runs (cache,
resampler, envelopes, effects, the limiter and other DSP, loudness, the
output cache, what is heard, the stretcher, the queue, LV2, CLAP, the feeds
to the devices, the takes' queue and files, the mixing threads), and the
files in `mixengine/tests/`:

| File | What it tests |
|---|---|
| `sources.rs` | The decoders |
| `mixer.rs` | Transport and mixing |
| `engine.rs` | The engine end to end, offline |
| `export.rs` | The export |
| `parallel.rs` | Mixing on several threads, the same to the bit |
| `stress.rs` | Concurrency |
| `routing.rs` | Buses, sends, solo and probe ([ROUTING_DESIGN.md](ROUTING_DESIGN.md)) |
| `record.rs`, `live.rs` | Takes and monitor tracks ([RECORDING_DESIGN.md](RECORDING_DESIGN.md)) |
| `loopstart.rs`, `preroll.rs` | How a start is prepared |
| `lv2.rs` | The LV2 host |
| `check.rs` | The plugin checker |
| `ecasound_parity.rs` | Against ecasound (skipped without it) |
| `device.rs` | A private PipeWire (skipped without it) |

### Mixing and transport

- Envelopes against hand-computed values, including the exact sample where
  a step lands.
- Mixing against a reference sum.
- Channels: stereo synthetic sources carry a different ramp per channel
  (left and right never swapped or mixed up); each plugin channel
  adaptation case; pan and balance values against the chosen laws.
- Loops: the output is the region repeated exactly, no sample missing or
  extra at the wrap.
- Latency: see [EFFECTS_DESIGN.md](EFFECTS_DESIGN.md), Latency.
- Starvation: a slow source on one track pauses the whole mix (every track
  stops at the same sample, silence out, counted), never blocks the
  real-time thread and never gives wrong samples.  Playback resumes at the
  exact sample where it paused, tracks still aligned (checked with distinct
  ramps per track).  Play does not start before every track's first page
  is ready.
- Seek: the old position keeps playing until every track has the new one,
  then all switch at the same block.
- Playing backward (`tests/mixer.rs`, `tests/test_mixengine.py`): exact
  reversed samples, cache exhaustion, mix changes, seeks backward.
- Playback speed (`stretch.rs`, `tests/engine.rs`): half speed takes
  half the input, the level kept, the position heard, stopping when
  idle; back to speed 1 from the position heard, then bit-exact; seeks
  while stretched.
- What is heard (`heard.rs`, `tests/engine.rs`): simulated output cycles,
  the position against the samples at the speakers, forward, across a
  loop's wrap, after a seek, backward, through the stretcher; stopping
  goes back to it.  Through a real output: `tests/device.rs` (see "What
  is heard"), at half speed and at 4 as well.

### Concurrency

`tests/stress.rs` runs the real decoder threads on a cache of 12 rows
(constant eviction and page reuse) while the mixer plays at about 50 times
real time with random seeks and loops.  Every block played in full is checked
sample by sample (about 36000 blocks and 1200 evictions per run).

`tests/parallel.rs` runs two engines on the same project of 12 tracks (mono
and stereo, resampled, every builtin effect, automation, delays to compensate
and prime, a muted track, a mix track with a delay and its limiter), one
mixing alone and one with 3 helpers (7 for 12 tracks, then for 1).

- They give the same frames, bit for bit: playing, after a seek, in exact,
  faded and rendered loops, after changes while playing (a chain replaced, a
  value, an envelope, a bypass, mutes), at 4 times the speed, backward, and
  exported.  This fails when the callback does not wait for the helpers'
  tracks or a helper runs a track twice.
- The helpers take part, are kept from one mixer to the next (the same
  threads), replaced when their number changes, and go with their engine
  (none left after ten engines of five mixers each).

The unit tests of `parallel.rs` are on the pool alone:

- Every item is run once, whatever the helpers and items; a job waits for the
  items helpers took; two callers at once each run their job.
- A real-time caller uses helpers only once they run at its priority, also
  when it becomes real-time later, or its priority changes while they are
  still getting the first.  A helper refused asks again later.
- A panic on a helper reaches the caller, and one on the caller returns only
  once no item of its job can run any more.

There is no model checking with `loom` and no run under ThreadSanitizer.

### The export

In `tests/export.rs`:

- A FLAC written by the engine decodes back (with our own FLAC decoder) to
  exactly the samples playback renders, quantized to 24 bits, and the flac
  tool finds it valid.  The same file is written whatever the number of
  threads.
- A 24-bit WAV holds the same samples as the FLAC, a 16-bit one the same
  rounded (FLAC at 16 bits too).  A 32-bit float WAV holds exactly what
  playback renders.
- Dither moves samples by one step at most, often, centred, the same at every
  export.
- An MP3 (constant and variable) decodes back to as many frames as the mix,
  more than 20 dB above its difference with it.  Also an Opus file, an export
  at another rate, mono and stereo files and stems.
- Frames beyond full scale are counted; the loudness measured agrees with
  ffmpeg's.
- A cancelled export leaves the previous file as it was and no temporary file
  behind.  A track that fails, or a thread that panics, ends the export.
- Formats out of range are refused, and so is writing over a track's file.  A
  monitor track is silent.

### Against ecasound

`tests/ecasound_parity.rs`, on mono and stereo noise: the builtins gain, pan,
lowpass, highpass and clip against ecasound's `-eadb`, `-epp`, `-efl`, `-efh`
and `-eal`, and the LADSPA host with sc4, hardLimiter and zita-reverb against
ecasound's, within 1e-3 (-60 dB).

They are not the same to the bit: builds of ecasound order their float
operations differently (the filters here follow one build's, disassembled,
and match it to the bit; Ubuntu's 2.9.3 rounds otherwise, by about 1e-4).
Releases up to 2.9.3 clamp the float files they write to [-1, 1]: the test
finds out, and clamps the engine's output the same before comparing.

### Examples

In `mixengine/examples/`, outside the normal test run:

- `bench`: seek latency, decoding throughput and export speed on a real
  project (`cargo run --release --example bench -- DIR`).
- `decode`: decodes a file with the engine's decoders and prints an MD5 of
  its samples, to compare with other tools.
- `play`: plays part of a project through PipeWire, optionally looping.
- `render_effect`: runs an audio file through an effect at its defaults, for
  `tools/compare-plugin-hosts.py`.

## Limitations

Not built: `loom` model checking of the lock-free parts.

Known limitations (minor, and their fixes touch delicate parts):

- Back to speed 1, the mixer starts with an emptied limiter: its first
  71 frames are silence inside the stretcher's crossfade, a small dip.
- A faded loop's pass is up to 255 frames short, and a faded loop does
  not play backward (see Transport).
- Leaving a rendered loop while it plays forward (`Unloop`, or another
  kind) goes on with the live mix at once, without a fade, and with the
  effects' state as it was before the loop (a reverb tail resumes).
  MixLab only does it on a pause, where the block fades out anyway.
- A rendered loop's region changed before its new rendering arrives
  plays the old rendering meanwhile (its end not crossfaded with the
  new start: a possible click until the rendering lands).
- `Command::Prime` copies the whole rendering into the output cache in
  one callback (11.5 MB for a 30 s loop): fine while silent, a possible
  xrun when a loop is primed while playing.
