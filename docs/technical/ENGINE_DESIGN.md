# MixLab audio engine design

MixLab plays and exports through mixengine: a small audio engine written
in Rust, loaded into MixLab as a Python extension, doing only what MixLab
needs.  The next section says why MixLab has its own engine.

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
  helpers and a RealtimeKit request through libsystemd's D-Bus client),
  clang (for bindgen, which generates the C bindings), and the
  development files of libFLAC, mpg123, lilv, Rubber Band, PipeWire and
  libsystemd.
- In-process: there is no protocol to design.  A crashing plugin takes
  MixLab down, which is acceptable with a handful of well-known
  plugins.
- Audio output: a PipeWire stream, through libpipewire directly (as
  libFLAC for FLAC).  The JACK API would go through PipeWire anyway
  (pipewire-jack), and does not give the device's playback position:
  PipeWire reads it from the device every cycle, and a
  PipeWire stream can see it (see "What is heard").
- Supported source formats: FLAC, MP3, Opus and WAV, each decoded by code we
  control so that buffering, seeking and positions are known exactly:
  - FLAC: libFLAC directly.  Some files give no length in their header:
    a take cut short, since libFLAC writes the length only when it
    finishes.  Such a file is read up to its last whole frame.  Reading
    backwards from the end, the engine finds frame headers whose CRC-8
    is valid; each gives its frame's first sample and size.  The last
    frame whose CRC-16 is valid (ending where the next header starts, or
    where the file ends) ends the file.  A frame cut short fails this
    test; zeros after the last frame do not change it.  The search stops
    16 MB from the end: when no whole frame is found there, the file is
    refused rather than loaded whole into memory.  A file that holds
    fewer frames than its header says, such as an interrupted copy, is
    read up to its last whole frame too.  libFLAC seeks in such a file as in any
    other.
  - MP3: libmpg123.  Its seeking is sample-exact once the file has been
    scanned at open (a fast pass building a frame index; without it VBR
    seeks are approximate), and it removes the encoder delay and padding
    declared in the LAME/Xing header, so sample 0 is the first real sample.
    LAME's own decoder (the old mpglib, "hip") has no seek interface and no
    gapless handling; LAME is only an option for MP3 export.
  - Opus: libopusfile, loaded when first used (dlopen, as LAME is: no
    build dependency, Opus files only where it is installed;
    `source::opus_decoder()`, `Engine.opus_decoder()`).  Always 48 kHz.
    Its seeking is sample-exact, and it removes the pre-skip and the
    end's padding (the granule positions), so sample 0 is the first real
    sample.  A chained file whose links have different channel counts is
    refused.  A page missing (a damaged file) becomes silence, as long as
    the decoder's position says it lasted, so what follows keeps its
    place.
  - WAV: read directly: PCM 8, 16, 24 and 32-bit integer, 32 and 64-bit
    float, including the WAVE_FORMAT_EXTENSIBLE header.  The same reader
    takes the 64-bit variants that recording programs use for files over
    4 GB.  RF64 and BW64 are WAV with a ds64 chunk that holds the sizes
    too large for 32 bits.  Sony's Wave64 names its chunks with 16-byte
    GUIDs and gives them 64-bit sizes.  The reader goes by the file's
    header, so an RF64 file named `.wav` is read as RF64.
- Exports are written as FLAC with libFLAC's encoder and as WAV by the
  engine itself, so libsndfile is not needed; MP3 with LAME's library
  and Opus with libopusenc, loaded when first used (no build dependency:
  MP3 or Opus export only where they are installed).
- Internal sample format: float32 everywhere, from decoding to the master
  sum.  Overshoots above full scale are harmless inside the engine; only the
  mixed result must fit.  A limiter on the master, before the output,
  handles that (see Effects).
- Vectorization: plain iterator loops over slices, which LLVM vectorizes.
  The build is the generic one: no `target-cpu` flag, no LTO.  It already
  vectorizes the simple loops (mixing, gains) with SSE; building for this
  CPU or with LTO made no measurable difference.  No fast-math, and no
  fused multiply-add (`mul_add` is not used): the float operations are
  the ones written, in the order written.  Portable `std::simd` is not
  stable Rust, and not needed so far.

## Signal flow

Each track: file reader, then its effects in the project's order, into
the master sum.  The track's volume (gain) always heads that chain (the
project pins it there, `Track.ensure_builtin_effects`), so the effects
that follow see the signal already leveled; its pan comes next unless
effects were put before it (a mono plugin on a mono track, which an
off-centre pan makes stereo: before the pan it runs once, not once per
channel).  The master sum goes
through the mix track (below) to the output: the PipeWire stream when
playing, a file when exporting.

- Processing in fixed internal blocks of 256 frames (`BLOCK`), float32,
  independent of the device period.
- Buses (see [ROUTING_DESIGN.md](ROUTING_DESIGN.md)): tracks without a
  file.  Each track and bus goes to the mix track or to a bus (no loop:
  `routing::Routing::new` checks it); a bus sums what goes to it
  (stereo, a mono input at unity on both sides, as into the master; mono
  when all it sums is mono, see ROUTING_DESIGN.md), then runs its chain.
  The tracks are processed in parallel, and each bus on the real-time
  thread as soon as what feeds it is done (see Threads and
  communication); the mix sums the tracks, then the buses, going to it,
  in index order.
  - Sends: the builtin "send" lets the sound through and keeps a
    copy at its level (a gain's, automated as one: `builtin::SendFx`),
    which goes to the bus its spec names (`EffectSpec::bus`).  The
    routing is then a graph without loops (`Routing::new` orders the
    buses, Kahn's algorithm; a send making a loop is refused).
  - Time (`Routing::time`, every block, consumers first): a node's output
    is computed its lead ahead of the position mixed, the largest of what
    its output's bus needs (that bus's lead plus its latency) and what
    each send's bus needs (likewise, plus the latency of the effects
    before the send, less the chain's), a track reading its file that much
    further ahead.  A path arriving early goes through a delay line of the
    difference (`Ring`, allocated with the routing: 2^18 frames at 48 kHz,
    more at higher rates or when buses are deeply nested,
    `Routing::ring_size`): only a node with sends has one on its output.
  - Starting at a position (`Mixer::prime_tracks`): each node must give
    out first what its consumers need first (its start: at most the
    position, before it by the latency after a send), so each joins a
    pre-roll at its own offset (`Routing::join`: a track its start less
    its lead, a bus less its latency too); the tracks are primed to
    their start, then the pre-roll runs from the earliest join to the
    position, each node joining at its own, processed as when playing,
    nothing mixed, in steps ending at every join (`preroll_step`), the
    delay lines and the buses' chains filling.  Nothing reads before
    the project's start (starts clamped there, unless looping), and the
    decoders read as far behind the position as the earliest start
    (`Status::reads_behind`).  Spread over blocks as the tracks' priming
    (40% of a block's time each).  The export runs the same pre-roll,
    the same steps, then chunks with each node at its lead: the same
    frames as playback.
  - Before the project's start: nothing is read there.  A track's start
    is clamped so that its input starts at the project's start at the
    earliest (a bus's, its own input); its output may start before it (a
    send before a lookahead must send its first frames on time), its
    priming getting silence for what precedes the start, at position 0
    for the automation; the export does the same.
  - Where a track or bus goes (`engine::Output`): the mix track, a bus,
    or an output of its own (`Dest::Out`): a device or a stem.  A device
    or a stem has one source at most (`export::outs_of` refuses two):
    sounds are summed in buses only, so sharing one is a bus's job, and
    each device gets one stream.  A send in the mix track's effects feeds
    a bus of its own, computed after the mix track, which goes to a
    device, or nowhere until one is chosen (`Output::Nowhere`; see
    ROUTING_DESIGN.md, The master mix sent to a bus).
  - A device (`Output::Device`, a headphone mix; empty: the system
    default, PipeWire's default sink, which may move while playing): a
    track or bus going there is not in the mix; at the position played, as
    the mix, and when the mix plays it (rendered with the mix, ahead by
    the mix track's latency, and not through the limiter: its block goes
    through a delay line of both latencies, the fade with it).  Each block
    forward, its block is written to its feed (`feed.rs`: a lock-free
    ring, one writer, one reader, holding 341 ms at any rate), faded as
    the mix, silence for what is not mixed forward (stopped with no live
    track on, backward, through the stretcher, or a loop playing from its
    rendering): a cycle's worth each cycle.  The engine's streams share a
    `node.group`: PipeWire drives them with one driver, the other device
    following it (resampled), so they do not drift apart.  The feeds'
    streams also set `node.lock-quantum`: the cycle keeps its length while
    a second device plays.  Otherwise, another program asking for shorter
    cycles (a screen reader's speech) put the two devices 5.3 ms apart at
    once (256 frames) and up to 10 ms a few seconds later, measured with
    two microphones on a Raspberry Pi 5; the latencies PipeWire reports do
    not show it.  Each is a client of its own, though, run in its own
    thread: the main stream before the feed's in some cycles, after it
    or alongside in others.  So the feed's stream (a second PipeWire
    stream, playing the feed) does not read by how much is there,
    which then varies by a cycle, but by the cycles' times: PipeWire
    gives every stream it runs in a cycle the same time
    (`pw_time.now`, the driver's), the mixer marks in each feed which
    frame its cycle starts at (`Feed::mark`), and the feed's stream
    reads the frames written before its cycle by the longer of the two
    streams' cycles, and 128 frames more (`Feed::read_at`): those of
    the cycle before, all written by then, whichever ran first.  It
    reads on from where it was while within 48 frames of that (the
    cycles' wake-ups are a little off), and jumps there otherwise (at
    first, after running dry).  That delay (`Feed::delay`, growing only,
    as the cycles do) is counted in the output's lag (`out_ahead`; see
    DEVICES_DESIGN, A device's lag): the mix is held back by it.  It
    includes 5 ms in reserve, which the reader uses to go ahead when its
    device plays later than the main one, as the sound card's driver has
    it (`Feed::set_late`; see DEVICES_DESIGN, Following where the devices
    land): it slides there, 3 frames in a thousand, between frames by a
    cubic (`Feed::copy_stretched`).  Checked with the
    microphone of a headphone adapter, next to its earbud and to USB
    speakers, the master mix on one and a track on the other, both ways
    (the louder one turned down 30 dB to hear the other), each track found
    in the take a second at a time: within 77 frames (1.6 ms) of where it
    was played, as with one output.  Without the cycles' times (the tests
    reading the feeds) it keeps 2048 frames there instead, waiting for
    them at first and after running dry, dropping what goes beyond twice
    that.  Two streams on one device would play a feed's delay apart:
    hence one source per device, and a named device and the system default
    being the same one is the one case not caught (they are told apart:
    the default may move).  Checked on two devices (a USB DAC and the
    laptop's, through dmix), 30 s: the tones each got, nothing dry,
    nothing dropped.  The silent output has no such streams (the feeds are
    written all the same: tests read them).  To silence the master mix
    while devices of their own play, the main stream is linked to nothing
    instead (`Engine::start_unlinked_output`: no autoconnect,
    `node.always-process`): PipeWire still runs it, by the driver of its
    group.  Checked on a Raspberry Pi 5 (PipeWire 1.4), a track to a null
    sink, 6 s: the main stream linked to nothing and running, the null
    sink getting the tone at its level, nothing dry, nothing dropped.  A
    device named that is not there, or goes away, must not be played
    elsewhere (WirePlumber links such a stream to the default device
    instead: a cue mix on the speakers): its stream has
    `node.dont-fallback`, and waits linked to nothing.  WirePlumber links
    it only when it starts, so the stream must be started again once the
    device is there.  MixLab follows PipeWire's announcements for this,
    with no polling (`mixlab/engine.py`, `_watch_outputs`).  While a track
    or bus plays to a device of its own, it follows the PipeWire monitor
    that the devices screens share (`devices.subscribe`, see
    DEVICES_DESIGN.md).  When a device it waits for appears,
    `Engine::restart_outputs` starts its stream again at once.  Just after
    the streams were started, `Engine::revive_outputs` starts again those
    whose feeds were not read since (`Feed::asked`), should a device have
    appeared meanwhile.  `revive_outputs` does not start again a stream
    that ran before its device was unplugged, so `restart_outputs` is
    needed when the device comes back.  Checked on a machine with null
    sinks, while playing: the device missing, nothing linked; a sink of
    that name loaded, linked within a second; unloaded, nothing linked;
    loaded again, linked again, three times over.  Every stream to a
    device named (the master mix's too) also has `node.dont-move`: linked
    to the device that is the default, WirePlumber 0.5 marks it "follow
    the default" in its metadata, which then overrides its target.  The
    stream would move with the default (a device named must not), and one
    with `node.dont-fallback` is destroyed on the next rescan, leaving its
    client and no node: a track sent to the default device by name played
    nowhere (found on Fedora 44, WirePlumber 0.5.19).
  - Stems (`Output::Stem`): a track or bus whose output is a file of its
    own, an output of its own as a device is (not in the mix, at the
    position played; not played).  The export writes each in the same
    pass, the export's frames of it, beside its file
    (`export::stem_path`: the stem's name, the export's extension and
    format), counting its clipped frames (no limiter) and measuring its
    loudness; complete or not there, as the mix.  A file is written
    frame by frame where it belongs: none of the mix track's or the
    limiter's latency is added to it, as it is to a device.  Tested:
    stems in 32-bit float add up exactly to the mix of the same buses;
    the same with delays everywhere; a solo changes the mix, not the
    stems; a cancel leaves none; a track as a stem is that track alone.
  - While playing, a node whose chain or lead changes is primed again
    at once when rendered (a bus by pre-rolling what feeds it, without
    sends: with sends a node may feed several, and the first frames of
    the change are not exact until the next start).
  - Mute: a muted bus adds nothing where it goes; its level is still
    measured.  Bus b is node (tracks + b) for the effect, parameter,
    mute calls and the peaks.
  - Solo (`Command::Solo`): everything is processed as usual, every
    feed into the mix track gated, and the soloed track's or bus's
    output (its own mute aside) goes to the mix track directly: one more
    path, through a delay line of its lead (noted as it comes out,
    pre-rolls included), so it is on its frame from a start on; soloing
    while playing, the first frames of its lead are silent.
- Tracks are mono or stereo, following their source file.  Files with more
  than two channels are refused.
- A track keeps its channel count through its inserts, as long as they
  allow it.  A pan makes it stereo, except a pan left centered and not
  automated on a mono track: the track stays mono, which sounds the same
  (a mono track feeds both sides of the master at unity, a centered pan
  is unity on both sides) and leaves mono-only plugins usable after it.
  Moving that pan off centre, or automating it (even centered), changes
  the channels after it: the track's chain is rebuilt.  The master is
  stereo.
- Pan: on a mono track, places the signal between left and right; on a
  stereo track, acts as a balance, attenuating one side.
- Pan law: a linear balance, as ecasound's `-epp` (checked against it):
  the far side is attenuated, the near side stays at unity; at the centre
  both sides are at unity.  A mono track feeds both sides at unity.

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
- The limiter runs after the output cache, on
  everything played (forward, backward, rendered loops) and exported.
  In the chain, its place is a pass-through (`LimiterSettings`) holding
  its settings, which the engine reads (`effects::limiter_config`) and
  sends to the limiter directly (`Command::Limiter`): a change to them is
  not a mix change.  Putting the limiter itself before the cache would
  store its output 71 frames late (its delay), so that playing the
  cache backward would be heard 142 frames off; nothing can come after it
  in the chain, so where it runs makes no difference to the sound.
- Its settings: ceiling (dBTP, default -1) and release (ms, default 50).
  They do not follow automation.  Bypassed, it only delays (its 71 frames
  stay, so that bypassing does not make the sound jump); its gain
  releases to unity from where it was.  Its safety clip at the ceiling
  counts what it clips.
- It limits the true peak: a sample's peak, for the limiter, is the
  largest of the sample and of the values the signal reaches between it
  and its neighbours, found by oversampling 4 times with the export
  meter's filter (16 taps per phase, `loudness::oversampling_filter`).
  So the ceiling holds between the samples, where an MP3 or AAC
  encoding or a player's converter would otherwise go above it (a mix
  limited at 0 dBFS by its samples measured +1.7 dBTP).  The filter's
  view lags by 7.875 samples: the audio is delayed 8 samples before the
  limiting proper, and each sample takes the oversampled values on both
  sides of it (two steps').  Its delay: 63 + 8 = 71 frames
  (`LIMITER_LATENCY`).  The cost: 128 multiply-adds per frame, in f32,
  computed tap by tap over blocks of 256 frames before the limiting
  proper (vectorized, which they would not be inside the per-sample
  loop): 4% of an export of the 21-track project above.  The ceiling is
  met to the bit: the needed gain is taken 2 float steps under it, or the
  gain's rounding would put a sample one step over, for the safety clip
  to count.  The values between samples are credited 0.03 dB more
  (`TP_MARGIN`): they also depend on the neighbouring samples' gains, a
  little higher before a peak, which would otherwise let loud noise reach
  0.015 dB over the ceiling.  Measured
  after it: -1.013 dBTP at worst for a -1 ceiling.
- On x86-64, denormals are flushed to zero (FTZ and DAZ,
  `dsp::NoDenormals`, which does nothing on other processors) in
  the real-time callback, the decoding and rendering workers, the export
  threads and the LV2 worker: a plugin's tail fading out reaches them,
  and each operation on one costs about 100 cycles.  The mode is put
  back where a thread is not the engine's own (the caller's, during an
  export or a loop render).
- Whatever the limiter does, the output is clipped at full scale where it
  becomes integers, and what was clipped is counted: by the export, in
  every format but 32-bit float WAV, which keeps what is beyond full
  scale, and for playback (the audio server converts) at the end of each
  callback, after the stretcher (`dsp::clip_output`). Both counts are
  reported (`Status::clips`, the export's result).

## Effects

- Master limiter: always last, on the mixed result, in playback and export
  alike (so both stay identical); the mix track's last effect (see "The
  mix track").  Its gain reduction is reported to the UI so that an
  overshooting mix shows instead of being silently squashed.
- Built-ins written in Rust (`effects/builtin.rs`): gain (dB); amplitude,
  a plain multiplier from 0 to 1, whose ramps are linear in amplitude and
  so reach silence; pan; lowpass and highpass (biquads); clip; limiter,
  which only holds the mix track's limiter settings (see "The mix track");
  truepeak-limiter, the same limiter on any track (below); time-delay and
  mono (below); send (see Signal flow); and delay, for tests only (not in
  the catalog).  There is no peak meter effect: the mixer measures the
  peak of each track and bus once it is processed.  Gain, amplitude, pan,
  mono and a send's level are evaluated per sample.  The algorithms of
  gain, pan, the filters and clip are ecasound's (same formulas and float
  arithmetic), so that projects made with MixLab's earlier, ecasound-based
  version sound the same; such projects' effect ids (`-eadb`,
  `-el:sc4`...) are translated when loaded (`mixlab/effects.py`).
- Plugins behind one interface: an array of control ports, audio inputs and
  outputs, `run(frames)`.  Channel adaptation:
  - mono plugin (1 in, 1 out) on a stereo track: one instance per channel,
    their controls and envelopes kept in step;
  - stereo plugin (2 in, 2 out) on a mono track: the signal feeds both
    inputs, and the track is stereo from there on;
  - mono in, stereo out (most reverbs): the track becomes stereo; a
    stereo track going in gives its left channel only (as ecasound);
  - stereo in, mono out: allowed, the track becomes mono.
  Three backends:
  - LADSPA: dlopen plus descriptor.
  - LV2 through lilv, control ports only, no UI.  Needs the lilv
    development package.  The worker extension is provided: a plugin
    hands slow jobs from run() to a thread of its own instance, through
    lock-free queues of messages of up to 1 KB, and gets the responses
    after run(), then end_run().  Dragonfly reverbs require it (their
    GUI sends them state through it).  Plugin state and patch messages
    are not supported, so plugins that load a file (an IR convolver)
    have nothing to load.  Exports run work() asynchronously too, so a
    plugin whose sound depends on when its work completes would not
    export deterministically; none in use does.
  - CLAP (`effects/clap.rs`): dlopen plus `clap_entry`, the .clap files
    of CLAP_PATH, `~/.clap`, `/usr/lib*/clap` and `/usr/local/lib*/clap`; effect ids `clap:ID`
    (the plugin's id).  The ABI is declared in Rust from the CLAP 1.2
    headers (no headers needed to build).  Audio ports: the main ones
    take the track's channels (as above, by their channel counts),
    others get silence.  Parameters: the plugin's, but for the hidden,
    read-only and bypass ones; values are given as parameter events at
    the start of each run, so automation lands as it does with LV2's
    control ports, and only the changed ones are sent.  The host gives
    log, params, latency, state, tail and audio-ports extensions that
    take what the plugin says (a latency change); no GUI, no plugin
    state (as with LV2: projects keep parameter values).  A plugin is
    created, activated and destroyed on the control side, processed on
    the mixing threads; no thread-check extension is given, so plugins
    do not assert which thread calls them.
- Plugin latency (lookahead compressors and limiters): read from the
  plugin once it ran (an LV2 control output with lv2:reportsLatency or
  the lv2:latency designation; a LADSPA control output named "latency";
  CLAP's latency extension, read after a run that changed parameters,
  since LSP's do not say it changed),
  `Effect::latency`, summed over a chain's enabled effects.  The mix
  compensates a chain's latency up to a cap (`Chain::compensated`).  The
  cap is 65536 frames at 48 kHz and below, which is 1.37 s
  (`effects::DELAY_MAX`).  Above 48 kHz it holds as long in time: twice
  the frames up to 96 kHz, four times up to 192 kHz, and eight times up
  to 384 kHz (`effects::delay_max`).  The delay lines and the fades'
  gains that depend on it are sized the same way.  So that it is
  known before mixing, a new chain runs the plugins that have such an
  output once on 64 frames of silence (`Chain::learn_latency`); the
  others are not run, their output unchanged.  Within a
  chain, an effect's automation is read as many frames earlier as the
  effects before it delay the sound (where its audio comes from), along
  the frames the chain was given: the chain remembers them as runs
  (`Chain::trail`), so that just after a loop's wrap it is read at the
  end of the previous pass, and on the first pass before the loop.
  - On the mix track it is compensated: the mixer mixes that many frames
    ahead of the position played (`Mixer::ahead_of`), so that what comes
    out is the position played, for what is heard, markers and the output
    cache alike.  The playback fades' gains are delayed as much
    (`fade_delayed`): the chain sees what the export sees, unfaded, and
    a fade lands where its frames come out.  After a start or a seek, the
    first frames out are what the chain held (silence, or the end of a
    fade-out): not written to the output cache (`settle`).  The export
    and the loops' renderings drop that many frames at the start and mix
    as many more at the end (`export::mix`).  A test builtin, "delay" (a
    pure delay reporting its latency, not in the catalog), checks it:
    the same frames with and without, played, after a seek, backward, and
    exported; the device test hears a 10 ms one where it plays.
  - On the other tracks it is compensated too, by reading ahead: the
    sources are files, read anywhere, so a track whose chain delays the
    sound by L frames is given the frames from L ahead of what is mixed,
    and what comes out is those frames, as the other tracks' (no track
    waits for another, nothing is buffered).  Its chain must hold the L
    frames before: after a start, a seek, a new chain or a change of
    latency (its next input is not where the last ended,
    `TrackState::next_in`), it is first given the L frames from the
    position, what comes out dropped (`TrackState::prime`).  Before a
    start (a play, a seek's landing, a faded loop's wrap), that is done
    for a share of each block's time at most (`prime_tracks`, 40%),
    resumed in the next blocks, left silent meanwhile (`Status::primings`
    counts them): long latencies on many tracks would otherwise take
    longer than a block (16 tracks of 8192 frames took 6 ms, a block
    lasting 5.3).  A chain replaced while playing is primed at once (one
    track).  The mix is then exact from the first frame.  Reading ahead
    follows the loop, as many times round as needed; what is decoded
    before mixing (`Mixer::ready`) covers the tracks' largest latency.
    The decoders read as much further ahead (`View::latency`: the largest
    latency of a track and the buses after it, and the mix track's, every
    effect counted, enabled or not, plus two blocks; the old position kept
    during a seek as well), so that latencies longer than the read-ahead
    window still play.  Those are the latencies when the chains were made,
    or as the mixer finds them at each block (`Status::reads_ahead`),
    whichever is longer: a plugin's latency may follow a parameter (a
    lookahead setting).  The export does the same per track
    (`export::process_track`): its first chunk is preceded by the L frames
    from the start, dropped, and its source then goes on L ahead.  Tested
    with time-coded sources (a ramp of its own slope per track, a spike
    every 1009 frames) through chains of delays of different lengths and
    numbers, against the same project without them: the same frames,
    played, after a seek, in a loop shorter than a delay, backward, with a
    delayed mix track, and exported; and gains automated before, between
    and after delays land on their frames, played and exported
    (`tests/engine.rs`, `tests/export.rs`).
- "truepeak-limiter" ("Track limiter" in the catalog, apart from the
  Mix track's "Limiter"): the master limiter (`dsp::Limiter`) as an
  effect of any chain (`TruePeakLimiter`), ceiling and release; its 71 frames of
  lookahead are its latency, compensated as above.  A mono track is
  limited as itself on both sides.  Below its ceiling it leaves the
  sound exactly as it is (tested in the export).
- "time-delay" ("Delay"): the sound later by delay-ms (up to 2 s), on
  each channel (`builtin::TimeDelay`, its delay lines made with the
  chain, never on the real-time thread).  Wanted, so it reports no
  latency: nothing compensates for it, unlike "delay" above.  A new time
  crossfades from the old one over 10 ms (a further change waits for
  it), so a time moved or automated does not click.  Like a reverb's
  tail, what it holds goes on across a seek: right after one, up to its
  time of what played before (priming covers latencies only).  A
  negative time (down to -1000 ms, at any rate) is the other
  way round: nothing delayed, that time reported as its latency, which
  the mix makes up for by reading the track that much ahead: the track
  earlier.  Changed while playing, it is a change of latency, a
  discontinuity as any.
- "mono" ("Stereo to mono"): left × left-% + right × right-%, one
  channel out (`builtin::Mono`; a mono input is taken as both sides),
  automated frame by frame.  What follows it sees a mono track.
- On and off along the song (`EffectSpec::on`, `on_envelope`;
  `effects::run_switched`): off, what an effect gets goes through; in
  between, its output crossfades to it.  An effect that reports a
  latency has a delay line for its input, so that off it is as late as
  on.  Off, it runs unheard, so that it does not give out what it held
  once back on; bypassed (`enabled`), it is not run.

### Chains at rest

A track whose input is silence (the cache's zero page: a piece's track
between its passages, a file's own silence) need not run its effects
once their tails have died away.  After each block, a chain is told
whether its input was silent (`Chain::rest`); once silence in has given
silence out (below -140 dB, its sends and its probe too) for its latency
and a margin more, it is at rest: the mixer then gives silence for it
without reading, processing or summing it, as for a track outside its
window, until its input sounds again.  The export still reads its file,
to know when it sounds, but does not process it.  The margin covers what
an effect holds without reporting it as a latency: 4096 frames for
builtin effects, plus 2 s with a Delay (its time is not a latency: what
it holds comes out up to 2 s later, perhaps after a pause), and 10 s as
soon as a plugin is in the chain (an echo's next repeat after a pause, a
long reverb's tail: what a plugin holds is unknown).  An effect that
makes sound of silence (a generator) never lets its chain rest; one
brought in later (its On or its level automated or set by hand, or an
Amplitude after it) wakes it: with a plugin in the chain, an automated
value other than when it came to rest does, and so does any setting
changed.  Buses do not rest: their input is a sum, not a page.  Resting
changes no sample above -140 dB: the exports of a concert project came
out the same to the decibel, and its playback took a third less during
the talks, where its separated vocal files are silent.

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

## Disk streaming and cache

Measured on the 21-track project above (an AMD Ryzen 9 8945HS, 8 cores
and 16 threads):

| Operation | Cost |
|---|---|
| Sequential decode | about 400x real time per track, per core |
| Seek plus read of 1024 to 4800 frames | about 1 ms, nearly independent of size |
| Seek plus 100 ms on all 21 tracks, one thread | 22 ms |

The seek dominates; once positioned, decoding is cheap.  Decoding the whole
project (25 channels: 17 mono and 4 stereo files) would take about 38 GB as
float, so it is streamed through a cache.

1. Pages: decoded blocks of 16384 frames per track (0.34 s, 64 KB per
   channel as float32), stored planar (one contiguous array per channel,
   which suits vectorized processing and mono plugins), at absolute
   positions that are multiples of 16384.  That is a
   multiple of the usual FLAC block size (4096, from the file header), so a
   FLAC seek lands on a frame start.  MP3 frames (1152 samples) do not
   align; mpg123 decodes from the preceding frame, a small cost.
2. Rows: since every track always plays at the same position, the cache
   is organised in rows: row p is page p of every track, the same 0.34 s
   of the project timeline.  Pages are positioned on the project
   timeline at the project rate (after resampling, and after the track's
   offset), so a row is always one instant for all tracks.  Muted tracks
   are decoded too (and tracks left out by a solo): otherwise unmuting
   one would have to wait for its pages, pausing all the others.
3. Row table: an array indexed by row number (about 28,000 rows for the
   2 h 40 min of the project above at 48 kHz), with one atomic 64-bit
   word per row (`state`) that packs two numbers: the row's generation
   (advanced each time it is evicted) and the count of tracks whose page
   is decoded.  A row is complete when the count reaches the number of
   tracks.  Each row also has one entry per channel, naming the page of
   the pool that holds it, or the shared zero page (see Memory below).
   The real-time thread only reads complete rows: one atomic load per row
   to find it complete, and per channel read, the entry and the state
   again (a row evicted meanwhile reads as silence, so that a reader can
   never pair a complete row with pages taken for its next generation);
   without a lock and never waiting.  Tracks
   always stay in sync: the playhead only advances when the next row is
   complete (see Transport, "Starvation").  Tracks shorter than the project
   get zero-filled pages past their end, so rows always complete.  A page
   whose decoding fails twice (a failed page is tried once more at once)
   is filled with silence and the error is reported
   (`Engine.errors()`), so the row still completes and playback goes on.
4. Read-ahead in order of need: there is no job queue.  Each time a
   decoder thread looks for work, it computes the rows wanted from the
   current transport state (the `View`: playhead, pending seek target,
   loop, pins, and how far the mixer reads beyond and before the
   position), most urgent first (`wanted_rows`, `next_job`), and takes the
   first page not decoded whose track is free.  After a seek, the rows
   from the target come first, each row's pages decoded in parallel; the
   old position's current row and the rest follow.  Seek latency therefore
   does not depend on the read-ahead window.  The window is small, 2 s by
   default (6 rows), and may never exceed half the cache's capacity: the
   cache is meant to hold minutes, the read-ahead only enough to ride over
   a slow disk read.  Play starts once the first row is complete.
5. Decoder reuse: workers keep their decoders open and know their position.
   The next page in sequence needs no seek.
6. Seek coalescing: since the order is computed afresh for each page, a
   new seek simply changes what is wanted; nothing queued for an older
   seek has to be dropped (a page being decoded finishes and is cached).
   Each seek gets a sequence number, which the mixer publishes once it
   has switched to the target, so the decoders know when the target has
   become the playhead.  Scrubbing decodes around where it stops only.
7. Eviction: within a configurable budget, a row's pages at a time, least
   recently used first, so going back a few seconds or minutes hits the
   cache.  Never evicted: the page playing (or about to, at a seek's
   target), the frames a loop's rendering holds (see 8), the rows just
   before the position that the mixer reads to start there, the read-ahead
   window, the old position's page during a seek, the whole loop region
   while looping, and the ranges given to `Engine.set_pins` (meant for
   about 1 s around the current marker and its neighbours in the marker
   modes; MixLab does not use it), in that order, three quarters of the
   cache at most (`wanted_rows`), a row wanted twice counted once (the
   read-ahead within a loop, a rendering's hold over its loop).  Details
   below.
   The files stay open, with their decoders, from one set of tracks to
   the next (`source/shared.rs`): a change to the tracks (one added,
   a take ended, a monitor track turned on) opens only the files that no
   track had.  A track's source is a place in a file, and borrows a
   decoder of that file for each read: the one already at that place, or
   else one more, up to as many as the file has tracks (8 at most), or
   else the one unused the longest.  The pieces of a track made of
   pieces, mostly of the same few files, share them.  When each source
   opened its file anew, a concert of 243 pieces, of 25 files, took 7.7 s
   over sshfs on a Raspberry Pi 5 at each change.  A file already open is
   not looked at again: `reload_files` has the next `set_tracks` open
   them all again (loading a project, and MixLab's `:reload-files`).
   MixLab keeps the lengths it knows of the files as long
   (`pieces.file_seconds`).  A file found changed when one more decoder
   is not mixed with the old one: the decoders already open go on alone.
   Exports open the files themselves.
8. Export bypasses the cache: it opens its own decoders and reads each
   file sequentially, in its own threads (see Export).  The files are
   opened, and sought to the start, all at once (over a network each
   takes a few round trips: rendering a loop took 2 to 3 s on Wi-Fi with
   27 tracks, one file after the other).  A job opens them when it runs,
   not when made, outside the engine's lock.  A loop's rendering, a few
   seconds near what plays, reads the cache instead: it holds those
   frames (`Decoders::hold`: decoded first, never evicted until dropped,
   so that a thread other than the real-time one reads them safely; first
   among the rows kept after the page playing, within the same limit,
   room left for that page) and reads each track from
   them
   (`CachedSource`), waiting for rows not decoded yet.  Frames already
   cached, as when fine-tuning a marker, render in about the time their
   effects take (27 tracks on a Raspberry Pi 5: 0.15 s rather than 1-1.5 s
   from the files over Wi-Fi).  If it cannot (a loop too long, a read
   failing), it reads the files.

### Memory and LRU implementation

The real-time thread uses pages but can take no lock, so the textbook LRU
(a linked list moved to the front on every access, under a lock) is out.
A lock-free linked list would be complex and fragile.  Instead, recency is
recorded with timestamps and the least recently used rows are found by an
occasional scan, done by the decoder workers.

- Pages: the pool is cut into pages of one channel, 16384 float32
  (64 KB).  A row names a page of the pool for each channel that sounds
  in it: a mono track takes one, a stereo track two.  A silent page takes
  none: its entry names the shared zero page, one static page of zeros
  that every reader gets as an ordinary slice (nothing to fill, nothing to
  free).  A track's pages are silent outside its window (a track with fades,
  a piece above all: named at once, no job, no decoding) and when they
  decode to pure silence (checked after decoding, the pages then given
  back to the pool at once).  The memory a row takes is that of the
  channels that sound in it: 25 channels for the project above (17 mono
  and 4 stereo files), 1.6 MB, 4.8 MB per second of project, at most;
  a project of 250 pieces of which 28 sound at a time takes about the
  same, not ten times that.  The cache only holds source channels: what
  plugins do to the channel count later does not matter here.
- Memory: the budget is allocated as one zeroed block when the tracks
  are set (the system maps its pages only once written, so a large
  budget costs nothing until used), and cut into as many pages as fit
  (at least 4 rows of every channel).  No allocation happens afterwards,
  so no fragmentation, and the budget is exact.  Free pages sit on a free
  list owned by the decoder side.  The budget is set in bytes, and shown as
  the playing time it holds for the current project, its capacity: the
  rows it holds when each takes as many pages as the most any row may
  need (the channels of the tracks whose windows overlap it, from the
  sources' windows when the tracks are set).  The read-ahead, loops and
  holds are measured against that capacity, so that what is pinned
  always fits; rows with fewer pages (silence decoded, or fewer pieces
  sounding) let the cache keep more than its capacity says.  1 GB holds
  655 rows, about 3.7 minutes for the project above; 4 GB about 15
  minutes.
- Reconfiguration: any change to the tracks (`set_tracks`: adding or
  removing a track, replacing a source file, changing its offset) can
  change the number of channels in a row or what the pages hold.  The
  simplest correct thing is done: a new cache, decoder pool and mixer
  are built and swapped in, and decoding starts at the playhead, which
  plays on from there as after a seek (a few ms).  The old mixer is
  freed once the real-time thread has started two more callbacks.  Such
  changes are rare and interactive.  (The project rate is fixed when the
  `Engine` is created.)
- Limits: the read-ahead window is clamped to half the cache's capacity.
  Pinned ranges (read-ahead, loop region, pins) must leave room to
  evict: loops are at most 60 s (MixLab's repeat; 290 MB for the project
  above, of the 1 GB default) and the ranges given to `set_pins` must be a few
  seconds at most.  At most three quarters of the cache's capacity is
  pinned: past that, the least urgent rows are left out, the pins (added
  last) first.
- Row records: one per row number: the atomic `state` (generation and
  completion count, above), the atomic `last_used` (u64), and the row's
  entries (an atomic u32 per channel).  Recency is
  accounted per row, in project timeline terms: all tracks of a row are
  used together, so per-page accounting would only multiply the work.
- Touching: the real-time thread keeps a tick counter (incremented once per
  callback).  For each block it mixes, it stores the current tick in the
  `last_used` of the row(s) the block came from: a few relaxed atomic
  stores per callback, whatever the number of tracks.  A row gets the
  current tick when it takes its first page of the pool, so read-ahead
  rows do not look ancient before being played.
- Pinning is computed, not stored: each time a job is chosen, a row is
  pinned if it is one of those listed in 7 above (`wanted_rows`).  These
  ranges come from the `View` (playhead, loop, pins, seek target),
  refreshed from what the real-time thread published before each choice.
  Nothing has to be cleared when they change.
- Eviction runs when a worker needs pages and the free list has too
  few: it scans the row records (one per row of the project, about
  28,000 for the project above: a short pass), skips pinned rows, rows
  naming no page of the pool (silent rows cost nothing kept) and rows
  still being written, and evicts the oldest `last_used` ones until 5%
  of the pool's pages are free or waiting to be (`Sched::alloc`).  A row
  is evicted whole, all its tracks' pages: how many that frees depends
  on how many channels sound in it.  Evicting in batches keeps scans
  rare.  Only one worker scans at a time (under the
  scheduler's lock); the others carry on with the pages they are
  decoding.
- Freeing safely (deferred reclamation): an evicted row first gets its
  next generation, no track decoded, so the real-time thread can no
  longer find it complete, and its entries name no page.  The real-time
  thread may still be reading it in the current callback, so its pages
  are retired with the current tick and return to the free list only
  once the real-time thread has started a later callback (its tick has
  advanced past the retirement tick by 2, which means the callback that
  might have loaded the old state is over).  (Envelopes and effect
  chains are not retired this way: they come back through the garbage
  queue, see Automation.)
- Filling a row: a worker takes free pages for its track's channels,
  names them in the track's entries, writes them, and increments the
  row's count (release ordering); workers fill a row's tracks
  concurrently, each in its own pages.  The real-time thread loads the
  state (with an ordering at least as strong as acquire) before loading
  an entry and touching the samples.  A complete row is never written
  again until it is evicted.
- Why the real-time thread can never lose a page it needs: pinning covers
  the read-ahead window, so only rows away from the playhead are evicted.
  If that were ever wrong (a bug), the real-time thread would see an
  incomplete row, which is the ordinary
  missing-page case: the mix pauses (see Transport), never a crash or
  wrong samples.
- When playback is stopped, the callback still runs (outputting silence)
  and ticks keep advancing, so reclamation goes on; no row is played, so
  `last_used` keeps the order of the last accesses, which is what is wanted.
  When the engine has no output at all (no callback), retired
  pages are freed immediately.

### Worked example: a seek during read-ahead

Pages 0, 1 and 2 of every track are cached, playback is on page 0, and a
worker is decoding page 3 of some track when a seek to a sample inside page
100 arrives.

1. The command from Python increments the seek sequence number and records
   the target in the decoders' `View` (the real-time thread never touches
   it).  From then on, the rows wanted start at page 100: page 100 of
   every track first, then 101 and the rest of the read-ahead from the
   target, then the old position's current page.  Pages 4, 5, ... are no
   longer wanted first; nothing has to be dropped, since nothing was
   queued.  Tracks that already have page 100 cached are skipped.
2. The page 3 being decoded is allowed to finish (under 1 ms) rather than
   aborted, and goes into the cache: it is useful if playback comes back.
3. When its worker hands that track back, the first page wanted for the
   track is page 100: the decoder seeks (about 1 ms) and decodes it (about
   0.9 ms).  Other workers do the same for the other tracks: with a
   worker for each of the 21 tracks, they are all decoded at once.
4. Meanwhile the real-time thread keeps playing the old position from pages
   0 to 2 (about 1 s of audio, far more than needed).
5. Once every track has page 100 (and 101 if needed), the real-time thread
   fades the old position out over one block (5 ms) and switches every
   track at the next block, which fades in.  The seek is heard one or two
   blocks after the pages are
   ready, with no silence.
6. Read-ahead goes on from page 101, with no seek since 101 follows 100.
   Pages 0 to 3 are no longer pinned; they stay cached until evicted as
   least recently used, so going back to the start is free.

Variations:

- Another seek while waiting replaces the target: page 100 is no longer
  wanted first for the tracks not started on it; pages being decoded
  finish and are cached.
- If the old position ran out before the new one is ready (a far slower
  seek than usual, a cold disk), the mix fades out and stays silent until
  the new position is ready, then fades in there; the old position does
  not resume.
- Seeking while stopped follows the same steps with nothing playing; play
  is possible once the pages are in.

This sequence is also a scripted test of the scheduler, stepped by hand.

Rejected: decoding every file once into a raw file and memory-mapping it.
Seeking would be trivial, but it costs about 38 GB of disk per project and
a long first conversion, for seeks that already take about 1 ms.


## Resampling

Files whose rate differs from the project rate are resampled as they are
decoded, in the decoder threads.  Pages always hold project-rate samples,
so the cache and the real-time thread never know about it.  Export opens
its files the same way (`open_at_rate`), at the project rate or at the
export's own.  MixLab
loads such files like any other.

A track's offset is applied after resampling, so it is exact in project
frames (`source/offset.rs`): positive, the file starts that late,
silence before; negative, its start is dropped.  The track's length,
hence the project's, follows.  The same source holds the track's window
(`with_window`): silence outside it, without reading the file.  A
piece's length ends where `ends` says, whatever its window.  Export
shifts its sources the same way.

Requirement: output sample n must be the same whether it was reached by
playing sequentially or by seeking anywhere.  Otherwise a page decoded after
a seek differs slightly from the same page decoded in sequence, which breaks
bit-exact comparisons and the determinism of exports.  Streaming resamplers
(libsamplerate, soxr, speexdsp, rubato) keep a history that depends on where
they started, so they do not guarantee it.

Design: our own polyphase windowed-sinc resampler, stateless per output
sample.

- The ratio is exact and rational, out/in = L/M after dividing by their
  greatest common divisor (48000/44100 = 160/147).  Output sample n sits at
  input position n * M / L, computed with integers: an integer input index
  plus a phase.  No accumulated floating-point drift over hours.
- Output sample n is a dot product of the input samples around that index
  with the coefficients of its phase.  It depends on nothing else, so any
  page can be computed independently and identically, on any thread.
- Filter (`resample.rs`): Kaiser-windowed sinc, symmetric (linear phase,
  delay compensated: an event at input time t lands at output time t).
  Kaiser beta 9.5, about 95 dB of stopband attenuation.  Half-length 64
  input frames when upsampling (128 taps per phase); when downsampling,
  64 divided by the ratio (from 96 to 48 kHz: 128 frames, 256 taps):
  the cutoff is lower, so the filter is longer.  The stopband starts at
  the lower of the two Nyquist frequencies, and the passband ends one
  transition band below it (a band about 2 kHz wide from 44.1 kHz).  In
  the exact table (below), each phase's coefficients are normalized to
  unity gain.
- Coefficient table: exact phases when L is at most 4096 (L = 160 for
  44.1 to 48 kHz: 160 x 128 floats, 80 KB).  For odd rates with a larger
  L, a table of the kernel oversampled 1024 times (2 x 64 x 1024 entries,
  512 KB, when upsampling), with linear interpolation between entries,
  still driven by the exact integer position, so still deterministic.
- A page needs its input range plus half the filter length on each side;
  the decoder keeps the tail of the previous input so sequential pages do
  not seek.
- Cost: 128 multiply-adds per output sample per channel when upsampling
  (256 from 96 to 48 kHz), about 6 million per second per channel at 48
  kHz.  With the exact table it is a plain dot product, which vectorizes;
  the oversampled table computes each tap's position, and costs more.

Tests (in `resample.rs`, for 44.1 to 48, 48 to 44.1, 96, 88.2 and 32 to
48 kHz, and an odd rate, 44056 Hz, which takes the oversampled table):

- Against a reference implementation in f64 (direct evaluation of the
  windowed sinc at the exact position): equal within float32 rounding.
- A page computed after a seek is bit-identical to the same page computed
  sequentially, at positions across the file (start, page boundaries,
  middle, end); sequential pages do not seek.
- Sines: passband flat within 0.05 dB up to 19 kHz (44.1 to 48 and 48 to
  44.1 kHz); from 48 to 44.1 kHz, 23 and 23.5 kHz come out below -90 dB
  instead of folding back.
- Timing: an impulse at input time t lands at output time t, for each
  ratio.
- Length: an input of N samples gives N * L / M output samples (rounded
  down), and the end of file is handled.

## Recording

See [RECORDING_DESIGN.md](RECORDING_DESIGN.md).  `record.rs`: an input
(a PipeWire capture stream in the engine's group, `Output::start_capture`;
or a synthetic one, `Engine::push_input`, for tests) measures its level
and, while armed, hands what it gets to a writer thread through a
lock-free queue of blocks allocated up front, each placed: the position
heard when its first frame entered the input (the cycle's time less the
input's latency, among the runs published, which go back 200 ms: see
What is heard), plus an offset for what the input's latency as
reported leaves out (`Engine::set_input_offset`).  The writer makes a
take of it: a 24-bit FLAC file (WAV if the file name says so), stereo or
mono as asked: MixLab asks for mono when the input has one channel, and
a mono take keeps the first of the two that PipeWire gives.  It begins
with the first block placed while playing forward at speed 1.  It ends
when `Engine::stop_recording` is called, or by itself when the playback
jumps, goes backward or changes speed.

- A jump is told from an output that has fallen behind by the stretch of
  playback that what is heard belongs to (`Run::leg`, see "What is
  heard"), whose number changes at each jump.
- A jump in the take's first half second does not end it: the take
  starts over from there (`SETTLING`), because a seek made just before
  recording is only heard after the output's latency.
- While the playback is stopped or paused, the take waits.  MixLab ends
  it when the playback stops.
- A take goes on through an interruption of the sound, each frame
  staying where it was played.  `Take.pauses` lists where each
  interruption was and how long it lasted.
- While a take is recorded, the playback goes on past the end of the
  project, in silence (`Command::PastEnd`).
- A WAV take ends at 4 GB, the most its header can state.

[RECORDING_DESIGN.md](RECORDING_DESIGN.md) says more on where a take goes
in time.

After a crash, the file is read up to its last whole frame (see "Supported
source formats").  The queue holds about 5 s of input at any rate: 256
blocks at 48 kHz, and more above, as the cycles are counted in frames.  A
full queue loses frames: they are counted, and silence takes their place
in the take.  A write that fails (a full disk), or the flush each second
failing, ends the take at once, the same way a jump of the playback does.
The take keeps what was written, `Take.error` says why, and MixLab
announces it without waiting for the stop.

The writer thread, `mixengine-takes`, sleeps until there is something to
do.  The input's side wakes it once it has queued 1024 frames, about 21 ms
at 48 kHz, however short the input's cycles are.  A start or stop of a
take wakes it too, and during a take it also wakes once a second to bring
the file up to date.  While the input is open without a take, as when
monitoring, the input's side queues nothing and the writer doesn't wake at
all.  Waking it from the real-time thread is an unpark: no lock, and a
futex wake only when the writer is asleep.

The writer never waits for the disk.  Once a second it hands what it
wrote to the system, so that the file is whole if MixLab crashes.
Getting it onto the disk, against a power cut, is the job of another
thread, `mixengine-sync`, one per take.  That thread calls fdatasync,
sleeps a second, and starts over.  When the take ends, the writer flags
it and wakes it from its sleep without waiting for it: it calls
fdatasync one last time, over the whole take, and ends.  A disk slow to
sync only spaces the syncs out.  An fdatasync waits for everything the
system has to write: on a Raspberry Pi 5's SD card, with 800 MB
pending, it took over 10 s.  If the writer waited for it, the queue would
fill up and lose input, and stopping the take would have to wait too.

The heard position is shared by the sessions (`Engine::heard`): a
rebuild does not leave the input placing by an old one.

- Tests (`tests/record.rs`): the output fed back into the synthetic input
  as heard, the take holds the frame-numbered track's frames at the
  positions it is placed at, every frame (in pieces other than the
  output's cycles, after a seek, arriving later with the offset set); a
  take ends at a seek but starts over at one it has just begun with, goes
  on past the project's end, waits while stopped, goes on through the
  playback starving, the output falling behind and the input losing
  frames; readable while recording; levels and clips.  Each checked to
  fail with the placement one frame off, or the offset ignored.
- Through PipeWire (a null sink, MixLab playing into it, its monitor
  taken as the input: no hardware): 3 s recorded, nothing lost, every
  frame one cycle (1024 frames) off, a constant the null sink's latency
  as reported leaves out; with the offset set to it, every frame on its
  position.  So a latency measured once per interface (a loopback, a
  known signal found in the input) places takes exactly.

### Live tracks (monitoring)

A live track (`TrackSpec::live`, `live` in Python's set_tracks) plays
what the input gets as it gets it, instead of a file, through its
effects to where it goes, as any track: its sends, a bus, a device of
its own.  Its source has no frames (`source::LiveSource`, two channels:
it adds nothing to the project's length); the capture stream also
writes what it gets to a feed (`Engine::live`, the outputs' kind: see
a device above), marked with its cycles' times, which the mixer reads
once a block (`Mixer::read_live`), behind by the longer of the
capture's cycles and a block, and 128 frames.  A live track gets those
frames in place of its own, read as they come, never ahead (its chain's
latency is not made up for: it is heard that much later); the other
live tracks share them.

The input is heard only as it is played: forward at speed 1, and
stopped (`Mixer::block_live`: the live tracks mixed alone, the others
silent, through the buses and the mix track's effects to the outputs,
the position still).  Not backward, nor through the stretcher, nor in
a rendering ahead or an export: there the live tracks are silent.  With
a live track, the output cache is neither written nor played from:
what the input got is not the project's, and is never played back.

- Tests (`tests/live.rs`): stopped, the synthetic input comes out frame
  for frame; muted, nothing; playing, what comes out is the project as
  without the live track plus the input; played forward with the input
  heard, then backward, past the turn the same as with an input that got
  nothing.

## Threads and communication

- Real-time thread: the PipeWire stream's process callback, run by
  PipeWire's data thread with real-time priority (`mixengine/src/output.rs`).
  The stream asks for cycles of 1024 frames (`node.latency` 1024/rate) at
  the project's rate (`node.rate`), or as many as
  `Engine::set_stream_frames` says: MixLab asks for 128 while a monitor
  track is on (RECORDING_DESIGN.md).  The silent output ("none", for
  tests) runs it from a thread of its own at the same pace, in cycles of
  1024 frames too, each timed when it was due, not when the thread woke:
  a clock as steady as a device's.  The streams always start at full
  volume (`state.restore-props` false): WirePlumber otherwise gives a
  stream the volume it remembers for its `media.role`, the one of the
  last music player turned down, and mixers do not show it.  Applies pending commands, runs every track's
  chain, the sum and the master, publishes position and meter peaks.  No
  allocation, no lock, no I/O, no Python.
- Mixing threads (`mixengine/src/parallel.rs`): the tracks of a block are
  processed by the callback and a pool of helper threads (the cores but
  one, at most 7; `Engine::set_mix_threads`), each taking the next track
  not taken (one atomic word: the job's generation, its size and the next
  track), each track into its own buffers; the callback then sums them in
  track order, so the mix is the same, bit for bit, as on one thread
  (`tests/parallel.rs`).  A bus starts as soon as what feeds it is done
  (`mixer::Flow`): each track, once rendered, is noted by its thread
  (level, sends, delay lines) and counts down the inputs of the buses it
  feeds; a bus with none left is listed ready, and the callback processes
  the ready buses before each track it takes and while it waits for the
  helpers' last ones, rather than all of them after the tracks.  The buses
  stay on the callback's thread: run on whichever thread gave their last
  input, their plugins' state moving between cores, they took 60% longer
  (the pitch correctors of a concert project), and the callback spun
  meanwhile.  Each bus sums its inputs in its fixed order: the same mix to
  the bit.  With a solo or a probe (one delay line for it), or a bus to
  make ready first (after a seek: see `render_bus`), the buses are
  processed after all the tracks.  The callback works too and waits only
  for tracks a helper has already taken: a helper waking late finds
  nothing left.  As a helper that has taken a track could be preempted,
  helpers take part in a real-time callback only once they run at its
  priority, asked of PipeWire as for its own threads (RealtimeKit if need
  be, `output::acquire_rt`); refused, the callback mixes alone.  The
  callback's priority is asked of the kernel at each block
  (`sched_getparam`: RealtimeKit may change it from outside, which the C
  library's `pthread_getschedparam` would miss), and each helper says
  which priority it has once it has it, so that one still getting a
  priority no longer wanted is not counted.  A helper refused asks again
  after 1 s, then twice as long each time up to 64 s (RealtimeKit allows
  25 requests per 20 s by default); refusals are counted
  (`Status::rt_refused`, logged once by MixLab).  The helpers are the
  engine's, shared by its successive mixers (`set_tracks`), so they are
  neither started nor made real-time again each time; a second caller
  while one runs a job (never, as mixers play one at a time) mixes alone.
  A thread is made real-time through the thread utilities of the PipeWire
  context of an output playing, if any (module-rt's: RealtimeKit, or the
  process's own rights; `pw_thread_utils_acquire_rt`, the global ones,
  does nothing since PipeWire 1.0); module-rt acts only on PipeWire's own
  threads (since PipeWire 1.6 at least), so when it refuses, or with no
  output, RealtimeKit is asked directly over D-Bus (`pwshim.c`,
  libsystemd's sd-bus).  An output stopping waits for a request in
  progress.  Through RealtimeKit the request is answered later: the helper
  waits (up to 1 s) to find itself real-time.  A track that panics (a bug)
  is counted done wherever it ran: the block ends as any other, then the
  panic goes on from the callback (a helper lives on).  Between blocks the
  helpers spin 50 µs (the next block of the cycle follows: 16 per cycle at
  4 times the speed), then sleep until woken.  On a Raspberry Pi 5 with a
  27-track project (13 reverbs, 17 compressors), the longest cycle of 21.3
  ms took 16.6 ms at 4 times the speed rather than 26.5 (underruns), 12.1
  at twice rather than 17.7, helpers not real-time (the callback was not
  either); all real-time (RealtimeKit, priority 20), 13 to 15 ms at 4
  times the speed.  The mix track's chain, the limiter and the stretcher
  stay on the callback.
- Decoder pool: a number of workers set with the tracks, at normal
  priority: twice the cores, never more than the tracks (a thread beyond
  them has nothing to do).  From storage slow to answer they mostly wait
  for their reads, and a seek, which wants a page of every track, lands
  sooner the more wait together; more than twice the cores only shares
  them, the pages wanted first waiting their turn (measurements in
  engine.rs, decoder_threads).  Each track's source borrows a decoder of
  its file for each read (see "Disk streaming and cache"), and one thread
  at a time uses it (libFLAC, mpg123, libopusfile and the WAV reader are
  not thread-safe per stream).  A worker checks a track out for the duration of a job, so jobs of
  one track run one at a time while different tracks decode in parallel.
  A worker takes the first page wanted (in the order computed afresh from
  the `View`, see "Disk streaming and cache") whose track is not checked
  out.  The workers sleep until something wakes them, and a worker taking
  a job wakes another, so that work spreads over the pool.  The control
  side wakes them when it changes what is wanted.  What the real-time
  thread publishes (the playhead, a seek done, how far the mixer reads)
  wakes them through a bell (`cache::Bell`).  At the end of each cycle,
  the real-time thread compares what it published with what it published
  when it last rang.  It rings when the playhead has moved by 2048 frames,
  when a seek is done, when a read distance changes, or when pages the
  decoders retired have come free.  Ringing unparks a thread of its own,
  the watcher (`mixengine-watch`), which wakes a worker.  This takes no
  lock in the real-time thread, and the futex wake behind it happens only
  when the watcher is asleep.

  Nothing changing, nothing wakes: a stopped engine's decoders don't
  wake at all.  Playing, the watcher wakes about 25 times a second at
  48 kHz.  The decoders learn of a page coming into the read-ahead
  within 2048 frames, far less than the read-ahead itself, which is at
  least a page of 16384 frames.

  The workers do not poll, because polling would wake them all the time:
  every 5 ms, it takes 11 % of a core while idle.

  Why a pool and not one thread per track: with one thread per track the
  kernel sees dozens of equal threads and cannot know that the first page
  of every track after a seek matters more than the read-ahead of another
  one.  The pool serves the most urgent pages first, across all tracks, and
  its size never exceeds twice the cores, however many tracks there are.
  Seek latency stays about one page decode per track spread over the
  workers (a few ms for 21 tracks).

  Decoding includes resampling, and the workers also put retired
  pages back on the free list once the real-time thread is past them
  (deferred reclamation), keeping that work off the real-time thread.
- Python threads: the UI's.  The slow calls release the global interpreter
  lock (loading tracks and plugins, setting effects and parameters,
  exports, loop renderings, `track_loudness`, the effect catalog); the
  others keep it, which includes starting an output or an input and
  stopping a take, although these can wait for PipeWire or for the take's
  writer.  A call waits for the real-time thread in two cases only:
  - The command queue is full.  `Session::cmd` retries every millisecond
    for up to 500 ms, then keeps the command in a backlog.  The backlog
    is sent, in order, before any later command and whenever the state is
    read, so no command is lost.  (Without an output, `Session::cmd`
    applies the queued commands itself.)
  - `set_tracks` is called while playing.  It waits for the old mixer to
    fade out, 200 ms at most.
- The follower (`mixengine/src/follow.rs`), while outputs of their own
  play: it reads from the sound cards' drivers how late each device plays
  (DEVICES_DESIGN.md).
- Export threads: an export runs alongside playback (the call waits for
  it, without the GIL or the engine's lock).  The graph runs in chunks
  of 65536 frames (`CHUNK`): for each chunk, as many scoped threads as
  there are cores take the tracks one at a time, the costliest first
  (by their time on the chunk before); meanwhile the caller's thread runs
  the mix track's chain, the limiter and the FLAC writing over the chunk
  before, then sums the new one.  A thread of its own measures the
  loudness of each chunk while the next one is mixed.  Decoding is sequential per
  track, with the export's own decoders and no cache.  libFLAC encodes
  on one thread, as described below.
- Python to engine: commands (such as play, stop, seek, loop, set
  parameter, swap envelope, replace a chain, mute, solo) through a
  lock-free single-producer single-consumer queue of 1024 commands.  What
  the real-time thread replaces (chains, envelopes, stretchers, loop
  renderings) comes back through a second such queue, the garbage queue,
  and the control side frees it whenever it sends a command.
- Engine to Python: what the UI reads, such as the position, the peaks,
  the limiter's reduction and the count of starvation pauses, in a shared
  structure.

## Transport

- Position in samples.
- At the end of the project, playback stops, except while a take is
  recorded: it then goes on in silence.
- All tracks share one playhead and always play together: no track ever
  plays while another one waits for its samples.
- Readiness is checked one block ahead: before rendering a block, the
  real-time thread checks that every track has the samples of the block
  after it.  This leaves one block to react smoothly.
- Seek: a command.  The real-time thread keeps playing the old position
  while the decoders fetch the new one (a few ms), then fades it out over
  one block (256 frames, 5 ms) and switches every track at the next block,
  which fades in.  Not a crossfade: that would run the tracks' effects at
  two positions at once, with one effect state.  A seek while stopped just waits for the pages before play
  can start.  Successive seeks while waiting replace the pending target.
- Starvation: if some track will miss the samples of the next block, the
  current block fades out, and the whole mix pauses: silence goes out, the
  playhead does not advance and plugins are not run (their state, such as
  a reverb tail, waits too).  When every track is ready again, playback
  resumes with a fade in, at the exact sample where it paused.  Each pause
  is counted and reported to the UI.  It should never happen with a
  generous read-ahead; it is a safety net, not a mode of operation.
  While a seek is under way, the old position playing on may run dry
  too (the decoders gone to the target, slow storage): silence until
  the seek lands, not counted, since that is not what the listener waits
  for.
- Underruns: the output's callback counts the cycles it finished after
  the next one was due (the mix slower than the sound it makes), and the
  cycles that began more than 1.5 cycles after the one before (cycles
  skipped: the device's underrun, or a machine too busy to run the graph
  in time), from PipeWire's time of each cycle (`pw_time.now`).
  PipeWire's stream interface gives no underrun count of its own, in 1.0
  as since.  A pause of 2 s or more between two cycles is the stream
  stopped and started again, not counted.  `Engine.xruns()` gives both
  counts for the main output.
- A mix that does not keep up plays with gaps, and MixLab lives on
  (`mixengine/src/rest.rs`).  RealtimeKit gives its priority only with a
  limit (`RLIMIT_RTTIME`, 200 ms): the kernel kills the whole process,
  saying nothing, once a real-time thread has run that long without
  sleeping.  A callback always late finds the next cycle already due,
  and never sleeps.  It therefore asks the kernel at each block how long
  it has worked since it last slept (`getrusage`: its processor time and
  its voluntary context switches), and after 50 ms it sleeps for 10 ms.
  The interface and the decoders get the processor meanwhile, so that
  what was asked can be undone.  The mixing threads sleep when the
  callback does.  A callback that keeps up sleeps at each cycle and never
  rests this way.  On a Raspberry Pi 5, a project at 192 kHz played below
  speed 1 is such a mix: Rubber Band alone takes more than the callback's
  time there.
- Export never pauses: it decodes what it needs itself, in its own
  threads, before mixing each chunk.
- Loop (`LoopKind::Exact`): the real-time thread wraps from the end sample
  to the start sample inside a block.  Gapless and exact; changing the
  region or the automation applies at once.
- Faded loop (`LoopKind::Faded`, MixLab's repeat): the same, but the
  block that would reach the end fades out and the loop restarts at its
  start with a fade in, as a seek (the seek's sequence number is the
  last one asked, so nothing waiting on seeks notices).  For passages
  whose end and start do not join: no click at the wrap, and changes to
  the mix are heard at once, unlike a rendered loop, which falls silent
  while rendered again after each change.  The wrap is not a seek for
  what is heard: the faded block is noted as played, the start from the
  frame after it (a seek supersedes what was still to be heard; this
  would show the start a latency early, and a marker or a stop there
  would go to it).  Limits: the faded block is the one before the block
  that would reach the end, so a pass is up to 255 frames short of the
  region; and a faded loop does not play backward (its fade blocks are
  not cached: it stops at its start), so MixLab makes it a rendered loop
  to go backward.

## What is heard

The position the engine reports, with an output, is the one leaving the
speakers, not the one being mixed (`mixengine/src/heard.rs`).  The mix
runs ahead of the sound by the master limiter's delay (71 frames),
the stretcher's delay at speeds other than 1, the period being filled
(an output cycle), and the device's buffer after it.  A marker
set while listening (Enter) goes where the sound was, and a stop (Space)
too.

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

The latency, each cycle (`output.rs`): the frames from the cycle's start
until the first frame given is played by the device, as PipeWire's
stream reports it (`pw_time`): `delay`, the delay to the device, plus
`buffered`, what PipeWire's converter holds.  The delay to the device is
the fill the ALSA driver keeps the device's buffer at (the period plus
its headroom; the driver writes our buffer in the same cycle, behind
what the device still has to play, and follows the device's playback
pointer to hold that fill), plus any latency declared for the device (a
user's latency offset, `latency.internal.*`).  On ALSA's dmix with
periods of 1024: 1024 frames.

- The driver clock's own `delay` (`spa_io_clock`), the fill as read from
  the pointer at each wakeup, is the same figure, but noisier: it is
  read when the driver wakes up, and paired with the cycle's smoothed
  time.  Adding it to `pw_time.delay` counts the device's buffer twice
  (positions then come out 21 ms early).
- PipeWire does not see what a device delays after its playback pointer (a
  codec, a FIFO: what ALSA's `snd_pcm_delay` adds to the buffer fill): its
  timing comes from the space free in the buffer.  For the position
  reported, such a lag counts only once it is declared to PipeWire, as a
  latency offset on the device.  The lag set in MixLab's Devices view is
  another thing: it lines the outputs up with each other
  ([DEVICES_DESIGN.md](DEVICES_DESIGN.md), A device's lag).
- Checked against a device in `tests/device.rs`: a private PipeWire, its
  ALSA driver playing to a fake device (`tests/device/pcm_mixtest.c`)
  whose pointer moves at exactly the sample rate and which tells when it
  plays each burst of a test track.  When a burst plays, the position
  reported must be the burst's, within 1 ms, in every mode (playing, a
  seek, a stop and playing again, loops, rendered loops, backward), and
  within 8 ms at half speed (Rubber Band spreads a sharp attack ahead of
  it, about 5 ms at half speed; a smooth sound lands within a few
  frames).  Three device setups: periods of 1024 as on dmix; with 512
  frames of headroom and a lag of 480 declared; periods of 256 with a
  lag of 96.  Seen within 0.4 ms; a period, the limiter's lookahead or
  the stretcher's delay counted wrong fails it.

The silent output is heard at once (latency 0).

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
- At speed 1 the stretcher is bypassed: playback stays bit-exact with
  the export.  Going to another speed, or playing at one, starts a fresh
  stretcher, created on the control side.  It starts without a gap: on
  its first run it is fed its preferred start pad (2048 frames) from
  the last frames the mixer gave out (a ring of them, `Feed::preceding`:
  what was just heard at speed 1, or silence), and its start delay
  (2048 output frames, about 40 ms, which would play as silence) is
  dropped; its first frame out is the one after the last one heard.
  That frame's waveform does not join the last one heard (a phase
  vocoder keeps the sound, not the phase: a click), and the stretcher
  takes about 5 ms to reach its level: the output fades over 512 frames
  from the frames fed as they are (what speed 1 would have played next)
  into the stretched sound, first aligned to them (up to 256 more of its
  frames dropped, as many as make the two most alike, as WSOLA does) so
  that they do not cancel out in the fade.
  Dropping it means computing that much more output: below speed 1, in
  the first callback (1.5 to 2.5 ms).  Faster, that output takes
  proportionally more input, all of it mixed (at 4, 8192 frames of
  every track through its effects: 16 ms in one callback on a 20-track
  project): the stretcher first plays its input as it is (the sound
  going on at speed 1, `lead`) while it catches up, mixing at most 3
  times what speed 1 would per callback (`catch_up`), then joins the
  stretched sound from there as above.  The lead-in lasts 50 ms at 1.19
  to 130 ms at 4; it happens only when a stretcher starts (from speed 1,
  or playing again), not from one speed to another.  On that project
  (1024-frame callbacks, 21.3 ms), on an AMD Ryzen 9 8945HS, no
  callback then takes more than 8 ms, at any speed, steady or starting
  (`Status::cycle_ns`, the longest callback, tells).  On a Raspberry
  Pi 5 (a Pi 500: 4 Cortex-A76 cores at 2.4 GHz), with a 27-track
  project (a reverb bus, pitch correction, compressors, de-essers,
  EQs), the longest callbacks are 2.1 ms at speed 1, 5.3 ms at 0.5,
  10.6 ms at 2 and 14.1 ms at 4, and 18.9 ms when starting at 4 (the
  catch-up): no dropout.  Rubber Band takes about half of the callback
  there at 4; its R2 engine would take 2.5 to 4 ms off the steady
  callbacks, but not off a start at 4, and is not used.  Rubber Band's very first analysis takes 4 to
  5 ms more (setting up, once per instance): `Stretcher::new` goes
  through it on silence and resets, on the control side.
- Faster playback needs the project read ahead faster: the decoders'
  read-ahead (2 s) is scaled by the speed above 1, as long in time.
- Coming back to 1, the mixer plays on directly from the position heard,
  at full level, and the output fades over 512 frames from what the
  stretcher had still to give (`Stretcher::finish` takes it, feeding
  more if needed) into the mixer's sound (`blend_out`).  The stretcher's
  sound must go on from its last frame given, so the alignment moves the
  mixer's: the stretcher plays alone for up to 256 frames, as many as
  make the two most alike, and the mixer starts after them.  What the
  mixer will play is known beforehand: it is what was fed to the
  stretcher from the input frame heard on (it keeps its last 32768
  input frames, `INPUT`).  The limiter's lookahead is cleared
  (`Limiter::clear`): it holds the mix last fed to the stretcher, from
  further on, which would otherwise come out first.
- Position: the mixer's playhead runs ahead of what is heard by what the
  stretcher holds.  Each block fed is recorded (input frames so far,
  playhead before and after, audible or not) in a ring; the output
  given so far, times the speed, says which input frame is being heard,
  and the ring which playhead that was.  The position reported is that
  one, so a marker dropped at slow speed lands where it is heard.  While
  silent (stopped), the playhead itself is reported, so seeks show at
  once; a seek fed but not heard yet reports its target (and coming back
  to speed 1 then goes there).  Speed changes make the output-to-input count drift a little:
  it starts afresh with each stretcher.
- When playback has stopped and the stretcher has given out the end of
  the sound, it stops running (no CPU spent on silence); the next play
  brings a fresh one.
- Real time: Rubber Band allocates when created and when reset, never
  while processing or changing the ratio (checked by counting mallocs).
  The mixer never resets it: stretchers are made on the control side and
  handed over by a command, the old one going back to be freed; its
  maximum process size is BLOCK.  The extra mix rendered at speed 2 doubles the mixer's
  load while playing faster.

## Playing backward

Effects have tails (reverbs, compressors): the mix can only be computed
forward.  Playing backward therefore replays the mix computed while
playing forward, from an output cache (`mixengine/src/outcache.rs`):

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
- An exact or rendered loop plays backward too: reaching its start goes on from its end,
  seamlessly.  Forward playback caches both sides of the loop's wrap
  (what was heard there), so once the loop has played through,
  backward playback has all of it.
- Rendered loops (`Engine::set_loop(Some(region), LoopKind::Rendered)`;
  MixLab's marker fine-tune uses only these): the mixer plays the loop
  from the output cache in both directions and writes nothing there, so
  that every pass sounds as when playing through, whichever the direction.
  The region is rendered by `Engine::loop_prime_job` (the export's
  rendering, from 3 s before the loop so that reverb tails and compressor
  envelopes are as when playing; under 0.1 s for a 5 s loop of a 20-track
  project), which reads the tracks from the decoded-audio cache when it
  can.  Its last 5 ms fade into the frames before its start, so the wrap
  goes on as the song does into the start.  `Engine::prime` hands it to
  the mixer (`Command::Prime`), which stores it in the output cache.
  Until then the loop waits in silence (a loop that replaces playback
  fades the mix out first).  A change to the mix fades the loop out,
  flushes the cache, and waits again, in the same direction, for a new
  rendering: `Engine::loop_needs_prime` tells (the mix and the loop as
  last rendered), and MixLab's ticker has it rendered in a background
  thread.  While a probe is on, a loop is not rendered: it plays as mixed.
  A rendering is discarded if the mix or the loop changed since it started
  (a generation number, bumped by every change); one that arrives while
  playback fades out before a flush is stored after the flush.  Python:
  `Engine.prime_loop()` (without the GIL or the engine lock).
- A loop played by the mixer (not rendered) can be primed too before
  playing it backward: then all of it plays backward at once.

## Export

The same graph, run in a plain loop instead of the output's callback, writing
the mix to a file, through a temporary `.part` file that replaces the
target only once the export is complete (`export.rs`; the formats in
`encode.rs`).

- Formats (`ExportFormat`): FLAC (16 or 24 bits, compression level 0
  to 8; 24 bits, level 5 by default), WAV (16 or 24-bit integer PCM, or
  32-bit float with its fact chunk: the samples unrounded; a plain RIFF
  file, refused beyond 4 GB), MP3 (a constant bit rate or
  LAME's variable one, V0 to V9) and Opus (a variable bit rate around
  the one asked, 32 to 510 kbit/s).  Mono or stereo (see Mono or stereo
  below), at the project's rate unless
  the export asks for another (`ExportJob::at_rate`: the range, the
  tracks' offsets and the envelopes are scaled to it, the files are
  opened at it, and the effects and the limiter run at it).  MixLab
  always renders Opus at 48 kHz.  Asked for Opus at another rate, the
  engine leaves the resampling to libopusenc.  The
  master limiter keeps the mix within full scale, and the conversion to
  integers clamps whatever is left (counted, and reported if any).
- An export ignores the solo, which is for listening.  It refuses to
  write over a file that a track plays, and so does each stem.
- Mono or stereo (`export::file_channels`): the file has one channel when
  everything heard in it is mono, else two, and each stem likewise.  It
  is known before anything runs, from the tracks' files and what each
  chain gives (`effects::chain_channels`), as a bus's channels are
  (ROUTING_DESIGN.md, Channels), since a writer needs it to start.  Two
  things differ from a bus's channels.  A muted track or bus counts for
  nothing, as nothing unmutes it during the export, and a monitor track
  neither, being silent there.  The mix track's effects count: a pan off
  centre or a reverb makes the file stereo, a "Stereo to mono" makes it
  mono.  The sound is not looked at: a stereo file with the same sound on
  both sides makes a stereo export.  The mix runs on two channels all the
  same, both alike when it is mono, and the left one is written, so the
  file holds what plays.
- Dither (FLAC and WAV, asked for at 16 bits): triangular (TPDF), one
  step peak, the sum of two uniform values added before rounding; its
  generator (xorshift64*) starts from the same seed at every export, so
  a file does not depend on when it was made.  Not needed at 24 bits.
- libFLAC writes a seek table, so that the export itself seeks quickly
  when played back or reused as a source.
- libFLAC encodes on one thread.  libFLAC 1.5 can encode on several, but
  that does not make an export faster: the encoding runs alongside the
  mixing and the limiter, and never holds them up.  Measured with 8
  threads and with one, the times are the same within noise.  On an AMD
  Ryzen 9 8945HS, a FLAC export takes as long as a WAV export, about 196
  ms for two minutes of one track.  On a Raspberry Pi 5, FLAC at level 8
  takes 50 to 80 ms more than WAV either way.  libFLAC 1.4, Ubuntu
  24.04's, has no threads anyway.
- MP3: libmp3lame (`libmp3lame.so.0`) is opened with dlopen when first
  used (`encode::mp3_encoder`, `Engine.mp3_encoder()`: its version, None
  when it is not there), and given the float samples
  (`lame_encode_buffer_ieee_float`), mono or joint stereo, quality 2.  The LAME
  tag (the encoder delay and padding: gapless) is written over the
  first frame once the file is complete, so a decoder that honours it
  (ours, ffmpeg) gives back exactly the frames exported.
- Opus: libopusenc (`libopusenc.so.0`) is opened with dlopen when first
  used (`encode::opus_encoder`, `Engine.opus_encoder()`: its version,
  None when it is not there), and given the float samples interleaved
  (`ope_encoder_write_float`); the bit rate is set with
  `OPUS_SET_BITRATE`, the rest left to libopusenc (variable bit rate,
  music or speech chosen as it goes).  The pre-skip and the end's
  trimming are in the file, so a decoder that honours them (ours,
  libsndfile, ffmpeg) gives back exactly the frames exported.  The dlopen
  helpers (`dl.rs`) are shared with the Opus decoder.
- Tracks are independent until the master sum, so they run in parallel:
  for each chunk of 65536 frames, as many scoped threads as cores take
  the tracks one at a time, the costliest first, so that one costly
  track (a voice with a reverb) does not hold the others up behind it.
  The sum (in track order), the mix track, the limiter and the writing
  run on the caller's thread, over one chunk while the workers process
  the next: a costly mix track (an equalizer) costs no time unless it
  is the slowest part.  The mix track's first chunk runs alone, its
  latency (which sets how many frames to mix) being known only once it
  ran.  The result is the same whatever the number of threads.  The
  export runs alongside playback, which goes on meanwhile.
- Measured on what is written (`loudness.rs`, on a thread of its own, a
  chunk while the next is mixed): integrated loudness (ITU-R BS.1770-4:
  K-weighting, 400 ms blocks, absolute and relative gates), true peak
  (4x oversampling) and sample peak, returned with the frames clipped
  (`ExportReport`).  A mono file is measured as one: its loudness is what
  any meter reads in it, 3 dB lower than the same sound on two channels.
  Checked against ffmpeg's ebur128 filter, on a test
  mix and on a 2 h project (same loudness to 0.1 LU, same true peak).
- Speed: bound by decoding and plugins (5 zita-reverbs dominate on the
  project above): about 216 times real time there (see Measurements).

## Python interface

Times in seconds.  Tracks and effects are addressed by index.  Track i is
the i-th track given to `set_tracks`: MixLab gives only the tracks that
play something, and keeps the correspondence (`engine_index` in
`mixlab/engine.py`).  Bus b is the node that comes b places after the last
track, and `MASTER` is the mix track.  Effect j is the track's effect j
in the project.

The module (`mixengine/src/python.rs`) holds the class `Engine`, the
class `State`, the constants `MASTER` (the mix track's index),
`EFFECT_ON` (an effect's on/off, as a parameter's index) and
`SOLO_NOTHING` (a solo on a track the engine does not have), the
function `delay_max(rate)` (the longest latency compensated at that
rate, in frames, which is also the most an output's lag is made up for)
and the constant `INTERFACE`: the number of this interface, raised with
every change MixLab must know of (a method, an argument, a result or a
meaning added or changed), together with `ENGINE_INTERFACE` in
`mixlab/engine.py`.  MixLab refuses a module whose number is not its
own, an engine not rebuilt after an update ("run make"), which could
otherwise fail without a word:

```python
# Setting up
eng = Engine(sample_rate=48000, cache_mb=1024, readahead=2.0, workers=0, reverse_mb=256)
eng.sample_rate                       # (a property)
eng.set_tracks(paths, effects=None, mutes=None, offsets=None, outputs=None, buses=None, live=None, windows=None, ends=None)  # per track: {path, channels, seconds, file_rate, file_seconds, missing}; offsets in frames (see "Resampling"); outputs: bus or None; buses: as set_buses, in the same rebuild; live: per track, monitoring the input; windows: per track, (start, end) frames where it is heard at all, None for all of it (silence outside, its file not read); ends: per track, the frame its length ends at, None for its file's end
eng.set_buses([{"effects": [...], "mute": False, "output": None}, ...])  # rebuilds; per bus: effects missing
eng.set_output(node, output)          # where a track or bus (tracks + index) goes: None (the mix track), a bus, ("device", node), ("stem", name) or "nowhere"; a send in the mix track's effects feeds a bus computed after it (docs/technical/ROUTING_DESIGN.md)
eng.set_solo(node_or_None)            # only that track's or bus's output to the mix track
eng.set_cards(main, outs)             # the outputs' sound cards (ALSA's numbers: main's or None; {device: card}): where each device plays is followed (see DEVICES_DESIGN.md)
eng.outputs_late()                    # per output of its own: (device, s later than the main output as its driver has it, s made up for)
eng.set_lags(main, outs)               # the devices' own lags (frames): the main output's, each output of its own's in their order; every output lined up on what is heard (docs/technical/DEVICES_DESIGN.md)
eng.set_probe(node_or_None, fx=0)     # what a chain (MASTER: the mix track's) has just before its effect fx (its effect count: its output) heard instead of the mix, through the limiter; eng.probed(): (node, fx) or None
eng.outsides()                        # the outputs of their own: [(node, times dry, frames dropped)]
# a bus's "stem": a name: the export writes it beside its file; export() then has "stems": [{path, clipped, channels, loudness, true_peak, sample_peak}]
eng.length()                          # project length in seconds

# Output
eng.start_output(name="mixlab", target=None, linked=True)  # target: a PipeWire node name, "" its default, None silent; linked=False: a stream linked to nothing, the devices of their own playing
eng.revive_outputs()                  # device outputs that never ran started again: their devices
eng.restart_outputs([node, ...])      # these devices' outputs started again (plugged in again)
eng.stop_output(); eng.output_running()
eng.output_latency()                  # seconds from a cycle's start until heard; None without output
eng.set_stream_frames(frames)         # the cycle the streams started from now on ask PipeWire for

# Transport
eng.play(); eng.stop(); eng.seek(seconds)
eng.seek_pending()                    # the last seek yet to land
eng.set_loop(start, end, rendered=False, faded=False); eng.clear_loop()
eng.loop_needs_prime(); eng.prime_loop()      # render a rendered loop; True if it rendered
eng.set_reverse(True); eng.set_speed(0.5)     # speed 0.25 to 4, pitch kept
eng.set_pins([(start, end), ...])             # ranges to keep cached (MixLab does not use it)
eng.state()       # State: position, playing, reverse, looping, ended, exhausted

# Effects and automation
eng.set_effects(t, [{"kind": "gain", "params": [5.0]},
                    {"kind": "ladspa:sc4", "params": [...], "enabled": True,
                     "envelopes": [None, [(0.0, -12.0), (242.0, -6.0)], ...]}])  # [(index, why)] not loaded
eng.set_param(t, fx, p, value, envelope=None)   # value, and envelope [(seconds, value)] or None
# An effect's on/off (1 on, 0 off: its input through, as late as its
# latency; in between, crossfading): "on" and "on_envelope" in its dict,
# p = mixengine.EFFECT_ON in set_param and param_value.  Off, it runs
# unheard, so that it does not give out what it held once back on.
eng.set_enabled(t, fx, False); eng.set_mute(t, True)
eng.param_value(t, fx, p, seconds)    # None if no such parameter
eng.master_missing()                  # the mix track's effects not loaded: [(index, why)]
eng.track_loudness(t, effects, start, end)    # LUFS of one track alone; None for silence

# Meters and counters
eng.track_peaks(); eng.master_peaks(); eng.mix_peaks()   # linear, since the last call
eng.limiter_reduction_db()            # largest reduction since the last call (<= 0)
eng.clips(); eng.nonfinite(); eng.pauses()
eng.xruns()                           # the main output's (cycles done late, gaps between cycles)
eng.nonfinite_at()                    # (node, effect) of the last non-finite samples, or None
eng.take_cycle_time()                 # longest output cycle since the last call (seconds)
eng.reload_files()                    # the next set_tracks opens the files again (changed on the disk)
eng.set_mix_threads(helpers=None)     # mixing threads besides the real-time one, from the next set_tracks
eng.helped(); eng.rt_refused()        # tracks' blocks mixed by the helpers; their real-time refusals
eng.errors()                          # decoding errors since the last call
eng.cache_stats()                     # (pages decoded, rows evicted, cache size in seconds)
eng.set_profiling(on)                 # time the real-time thread's work (off by default)
eng.profile()                         # {part: seconds} since last asked: "callback" (all of it), "commands", "latency" (following the latencies), "render", within it "tracks" (its own share and waiting for the mixing threads'), "gave", "buses", "sum", "master"; "track-work" (all threads' time on tracks), "track-work-rt"; "frames" mixed

# Export
eng.export(path, start=None, end=None, progress=None, format="flac", bits=24,
           level=5, dither=False, mp3="320", opus=160, rate=None)
    # format "flac", "wav", "mp3" or "opus"; mp3 "V0".."V9" too; opus: kbit/s
    # rate: the file's, 8000 to 384000 Hz (None: the engine's; see ExportJob::at_rate)
    # None if cancelled, else {clipped, channels, loudness, true_peak, sample_peak, stems}

# Recording (docs/technical/RECORDING_DESIGN.md)
eng.start_input(target, apart=False)  # a PipeWire node ("" the default), or None: a synthetic input (push_input); apart: on its own clock, not in the outputs' group (see RECORDING_DESIGN.md, Clocks)
eng.stop_input()
eng.record(path, mono=True)           # a take, FLAC or WAV by its name, placed where it is played
eng.stop_recording()                  # {path, start, frames, pauses, error}, or None if nothing was recorded
eng.recording_ended()                 # a take that ended by itself (with its "error" if a write failed), or None
eng.take_start()                      # where the take begins, seconds; None before it has
eng.input_levels()                    # (peak left, peak right, clipped, lost, recorded); None without an input
eng.input_latency()                   # seconds, as PipeWire reports it; None without a capture stream
eng.live_delay()                      # seconds the live tracks play behind the input
eng.set_input_offset(frames)          # added to where takes are placed (measured latency)
eng.push_input(left, right, first_ns) # frames for the synthetic input (tests)

# Catalog (static methods)
Engine.effect_catalog(sample_rate=48000); Engine.describe_effect(kind, sample_rate=48000)
Engine.ladspa_plugins(); Engine.lv2_plugins()   # LADSPA labels, LV2 URIs found
Engine.clap_plugins()                           # CLAP plugin ids found
Engine.check_effect(kind, report, sample_rate=48000)  # report("STATUS KIND: details"), see Plugin checks
Engine.mp3_encoder()                            # LAME's version (MP3 export), None without it
Engine.opus_encoder()                           # libopusenc's version (Opus export), None without it
Engine.opus_decoder()                           # whether Opus files can be read (libopusfile)
Engine.effect_value_text(kind, index, value)    # a value as the plugin writes it (texts), else None
Engine.effect_text_value(kind, index, text)     # a text as the plugin reads it, else None
```

- An effect that cannot be loaded (plugin not installed, unknown id)
  keeps its place in the chain and passes the audio through, so the
  effects' indices are always the project's; `set_tracks` and `set_effects` say
  which (and why).
- `state()` is consistent with every call made before it: until the
  real-time thread has applied the commands sent (it counts them), it
  reports what they asked for, and the target of a seek until the
  playhead is there; then what the real-time thread does, including by
  itself: stopping at the end of the project, running out of cached
  output when playing backward, going forward when the mix changes.
  MixLab keeps no copy of the transport state.

## Testing

Design for testability:

- Decoding behind a trait, `Source { seek(frame), read(buf) }`; the FLAC,
  MP3, Opus and WAV decoders in production.  Tests use a synthetic source
  whose sample n is a function of n (a ramp encodes the position exactly:
  float32 holds integers up to 2^24), so a page from the wrong place or at
  an offset is an exact mismatch.  The synthetic source
  (`source/synth.rs`) counts seeks and reads, and can be made slow (a
  delay per read); it cannot be made to fail, but one cache test wraps it
  in a source whose first read fails.
- No hidden clock: the scheduler takes the playhead (its `View`) as
  input.
- Scheduling logic separate from threads: plain single-threaded code that
  tests step through deterministically.

The tests are the unit tests in the sources (`cargo test` runs them:
cache, resampler, envelopes, effects, the limiter and other DSP, loudness,
the output cache, what is heard, the stretcher, the queue, LV2, CLAP, the
feeds to the devices, the takes' queue and files, the mixing threads) and
the files in `mixengine/tests/`: `sources.rs` (decoders), `mixer.rs`
(transport and mixing), `engine.rs` (the engine end to end, offline),
`export.rs`, `lv2.rs`, `stress.rs` (concurrency), `parallel.rs` (mixing on
several threads, the same to the bit), `routing.rs` (buses, sends, solo
and probe), `record.rs` (takes), `live.rs` (monitor tracks),
`loopstart.rs` and `preroll.rs` (how a start is prepared), `check.rs` (the
plugin checker), `ecasound_parity.rs` (skipped without ecasound) and
`device.rs` (a private PipeWire, skipped without it).

Cache and transport tests (`cache.rs`, `effects/mod.rs` for the chains
at rest, `tests/mixer.rs`, `tests/engine.rs`):

- Correctness: rows hold exactly the synthetic samples, across page
  boundaries and past the end of a file; tracks of different lengths
  complete with silence.
- Scheduling: after a seek, every track's first page before any read-ahead;
  sequential pages without seeking (seek counter); read-ahead at most
  half the cache and following the playhead.
- Worked example above, step by step, with the expected jobs, decoder
  seeks and cache contents after each step.
- Reclamation: a retired page is never reused before the real-time tick
  has advanced by 2 (simulated callbacks); a row evicted while a reader
  holds it reads as silence.
- Silence: a track outside its window and a page decoded as
  pure silence take no page of the pool; a chain rests once a burst
  through a filter and a delay has died away (not before its delay's
  latency and the margin more), a plugin's chain after 10 s; the capacity counts the most
  pages a row may need, and a project of pieces played through fits
  where its full rows would not.
- Eviction: budget never exceeded, with a mix of mono and stereo tracks;
  pinned rows (a loop region, pins) never evicted; the rows just played
  stay cached; a region looped many times is decoded once; a loop longer
  than the cache keeps playing.
- Errors: a page whose first read fails is decoded again.
- Workers: real decoder threads fill the cache, seek after seek.
- Mute: muted tracks are decoded like the others; unmuting never pauses
  the mix.
- Reconfiguration: adding and removing tracks (mono and stereo) drops
  the cache, recomputes the channels of a row and gives exact samples
  afterwards; rows with tracks shorter than the project complete,
  zero-filled.
- Starvation: a slow source on one track pauses the whole mix (every track
  stops at the same sample, silence out, counted), never blocks the
  real-time thread and never gives wrong samples.  Playback resumes at the
  exact sample where it paused, tracks still aligned (checked with distinct
  ramps per track).  Play does not start before every track's first page
  is ready.
- Seek: the old position keeps playing until every track has the new one,
  then all switch at the same block.
- Concurrency: `tests/stress.rs`, a multithreaded stress test: the real
  decoder threads on a cache of 12 rows (constant eviction and page
  reuse) while the mixer plays at about 50 times real time with random
  seeks and loops; every block played in full is checked sample by
  sample (about 36000 blocks and 1200 evictions per run).  The mixing
  threads (`tests/parallel.rs`): two engines on the same project of 12
  tracks (mono and stereo, resampled, every builtin effect, automation,
  delays to compensate and prime, a muted track, a mix track with a
  delay and its limiter), one mixing alone and one with 3 helpers (7 for
  12 tracks, then for 1), give the same frames, bit for bit: playing,
  after a seek, in exact, faded and rendered loops, after changes while
  playing (a chain replaced, a value, an envelope, a bypass, mutes), at
  4 times the speed, backward, and exported; it fails when the callback
  does not wait for the helpers' tracks or a helper runs a track twice.
  The helpers take part, are kept from one mixer to the next (the same
  threads), replaced when their number changes, and go with their engine
  (none left after ten engines of five mixers each).  The pool alone
  (`parallel.rs`): every item run once whatever the helpers and items; a
  job waits for the items helpers took; a real-time caller uses helpers
  only once they run at its priority, also when it becomes real-time
  later, or its priority changes while they are still getting the first;
  a helper refused asks again later; two callers at once each run their
  job; a panic on a helper reaches the caller, and one on the caller
  returns only once no item of its job can run any more.  There is no
  model checking with `loom` and no run under ThreadSanitizer.
- Real files (`tests/sources.rs`): small FLAC, MP3, Opus and WAV files
  generated by the tests (a ramp encoded with the flac and lame tools, or
  written directly) to check seek accuracy, block alignment, MP3 delay and
  padding removal, and end of file; also a FLAC cut short, read up to its
  last whole frame, a WAV as Reaper writes it, RF64, BW64 and Wave64 files
  built byte by byte, and malformed or unsupported files (refused or
  played, not a crash).  MP3 is lossy: its checks compare positions (by
  correlation), not exact values.
- Benchmark, outside the normal test run: `examples/bench.rs`, seek
  latency, decoding throughput and export speed on a real project.  The
  other examples: `decode` (decodes a file with the engine's decoders and
  prints an MD5 of its samples, to compare with other tools), `play`
  (plays part of a project through PipeWire, optionally looping) and
  `render_effect` (runs an audio file through an effect at its defaults,
  for tools/compare-plugin-hosts.py).

Rest of the engine:

- Envelopes against hand-computed values, including the exact sample where
  a step lands.
- Mixing against a reference sum.
- Channels: stereo synthetic sources carry a different ramp per channel
  (left and right never swapped or mixed up); each plugin channel
  adaptation case; pan and balance values against the chosen laws.
- Loops: the output is the region repeated exactly, no sample missing or
  extra at the wrap.
- Latency: tracks and the mix track delayed (the test builtin "delay"),
  against the same project without the delays: the same frames, and the
  automation on the same frames (see Effects, plugin latency).
- Routing (`tests/routing.rs`): buses nested, delays on tracks, buses
  and the mix track, against the same graph without them: the same
  frames played, after a seek, looping, backward, and exported (a null
  test); random graphs (proptest) likewise; a routing change while
  playing lands on the frame; a muted bus; loops refused; the export
  through buses is what plays; the same mix on one thread or several;
  a track or a bus soloed under buses delaying the sound is that one
  alone going to the mix track, played, after a seek and exported.
  Sends: a send at 0 dB after a chain, or before delays, is exactly what
  the chain has there; a send's automated level is a gain's; graphs with
  sends and delays everywhere, and random ones (proptest), against the
  same without delays; the export through sends is what plays.  Each of
  these was checked to fail with the delays, the delay lines or the
  pre-roll broken.
  Known difference: playback feeds the mix track from its latency ahead
  of the position played, the export from the start, so a stateful
  effect (a filter) before a latency on the mix track starts from
  another state (a bit or two, fading).
- Export (`tests/export.rs`): a FLAC written by the engine decodes back
  (with our own FLAC decoder) to exactly the samples playback renders,
  quantized to 24 bits, and the flac tool finds it valid; a cancelled
  export leaves the previous file as it was and no temporary file behind;
  frames beyond full scale are counted; the loudness measured agrees with
  ffmpeg's.  A 24-bit WAV holds the same samples as the FLAC, a 16-bit one
  the same rounded (FLAC at 16 bits too); dither moves samples by one step
  at most, often, centred, the same at every export; a 32-bit float WAV
  holds exactly what playback renders; an MP3 (constant and variable)
  decodes back to as many frames as the mix, more than 20 dB above its
  difference with it; formats out of range are refused.  Also an Opus
  file, an export at another rate, mono and stereo files and stems, a
  monitor track silent, and the refusal to write over a track's file.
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
- A device followed (`feed.rs`, `follow.rs`): a sine through a feed whose
  device becomes later or sooner, at cycles of 128 to 1024 frames: the
  frames exactly where they should be before and after, no step or bend
  beyond a sine's while sliding; the driver's status text read; the looks
  between two writes left out.  Against real devices, by microphone only.
- Against ecasound (`tests/ecasound_parity.rs`, skipped when it is not
  installed), on mono and stereo noise: the builtins gain, pan, lowpass,
  highpass and clip against ecasound's `-eadb`, `-epp`, `-efl`, `-efh`
  and `-eal`, the LADSPA host with sc4, hardLimiter and zita-reverb
  against ecasound's, within 1e-3 (-60 dB).  Not to the bit: builds of
  ecasound order their float operations differently (the filters here
  follow one build's, disassembled, and match it to the bit; Ubuntu's
  2.9.3 rounds otherwise, by about 1e-4).  Releases up to 2.9.3 clamp
  the float files they write to [-1, 1]: the test finds out, and clamps
  the engine's output the same before comparing.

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
`time-delay`, `send`, `lowpass`, `highpass`, `clip`, `limiter` (the mix
track's), `truepeak-limiter`, `ladspa:LABEL`, `lv2:URI`, `clap:ID`.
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

## Effect catalog

`Engine.effect_catalog()` lists every usable effect in one call, in the
process (a few seconds: see below): builtins; LADSPA plugins with audio
inputs and outputs; LV2 plugins whose ports and required features the host
supports; CLAP effects (not instruments) with audio ports.  Per parameter:
range (LADSPA sample-rate hints and LV2 lv2:sampleRate bounds scaled to
the rate), default, kind (continuous, toggle, integer, choice from LV2
lv2:enumeration with its scale points), logarithmic hint, unit (LV2
units).  lilv's and plugins' messages on stderr are silenced while
scanning.  One exception to the plugins' defaults: LSP's switches of the
spectrum analyses its own window shows ("Input FFT graph enable"...),
which MixLab never shows, default to off; on, they take most of the time
of LSP's equalizers (`lsp_display_switch` in `effects/lv2.rs`, for their
LV2 and CLAP versions).

The LV2 host supports urid map/unmap, options, bounded block length,
the worker and atom ports; the SWH plugins give the same output as their
LADSPA versions, and Calf, x42, LSP and Dragonfly plugins load and run.

CLAP has no units and no choice lists, and many plugins (LSP's) give
their parameters as fractions of their range: Frequency 0 is 0.06 for
16 Hz.  So the plugin writes and reads its values (`texts`;
`Engine.effect_value_text`, `Engine.effect_text_value`, through one
instance kept per plugin): MixLab shows "16.0 Hz", its range "10.0 Hz to
24000 Hz", and takes "1 kHz" typed.  A stepped parameter whose texts
along its range are words is a choice (found at 48 points, each change
narrowed down by halves: the middle of each text's span is its value);
a unit and a logarithmic hint (Hz) are read from a value's text only
where values are the plugin's own (its texts of the range's ends are
those numbers).  LSP's equalizer gives the same output as CLAP and as
LV2 (to 6e-7, float rounding), with the same settings; in its FIR mode
both are compensated to the frame.  Making the catalog keeps one plugin
of each library while the others are made: LSP loads what its plugins
share with the first and frees it with the last (50 ms a plugin rather
than 2).  204 LSP and Zam CLAP plugins add about a second.

All of it takes about 2.4 s for ~1,050 effects (LV2 1.4 s, CLAP 1 s),
sometimes 8 s: LSP plugins with shared-memory sends and returns start
LSP's catalog thread, and closing one waits for that thread's sleep
(up to 320 ms) to end.  So MixLab does not wait for it to open a
project: `effects.effect_info` asks `Engine.describe_effect` about the
project's effects alone (milliseconds each) until the catalog is
loaded, which happens in the background once the project is open
(`effects.scan_catalog`); the list of effects to add waits for it,
saying so, and opens when it is done.

## Plugin checks

`mixlab-check-plugins` (`tools/check-plugins.sh` in the source tree)
runs `mixlab/check_plugins.py`.  It scans the catalog once, then checks
every effect in a child process of its own, as many at a time as there
are cores.  Each effect gets 2 s at its defaults, 2 s with random
settings, then 2 s at its defaults again, on noise and tones
(`effects::check`, which the child runs through `Engine.check_effect`).
The checker records crashes, hangs (no exit in 30 s), refusals, NaN,
blow-ups and CPU cost; MixLab does not offer the failing effects.  A
crash or hang after the result is the plugin failing when it is freed
(CLEANUP-CRASH, CLEANUP-HANG), told apart from one during the check.

A child looks up its own effect only (`effects::describe`, a few
milliseconds) rather than the whole catalog (seconds).  A full check
took 37 s for 1057 effects on an AMD Ryzen 9 8945HS (8 cores, 16
threads), most of it the 30 s timeout of the plugins that hang.

The child sends its result line through a descriptor of its own, written
in one go before the effect is freed.  The plugins' stdout goes to
/dev/null, because their C library buffers what they print and could flush
it in the middle of the result line.  The child's output goes to a file,
not a pipe, so a plugin printing a lot cannot block it.  Each child is a
session of its own, and whatever it started is ended with it.  Its core
size limit is 0 and it is not dumpable (`PR_SET_DUMPABLE`): a crashing
plugin leaves no core dump, and the kernel does not start the system's
crash reporter, which the limit alone would not prevent (Ubuntu's apport
takes over a second a crash).  A failure of the check itself (the engine
not loading) is an ERROR, not a crash.
`mixengine/tests/plugins/faulty.c` provides LADSPA effects with each
fault, which the tests run the check on.  On Fedora 44 (837 effects): 748
fine, 10 silent (meters, a vocoder without its modulator...), 79 failing,
almost all LSP and SWH plugins: crashes (LSP clipper, SWH revdelay), hangs
(LSP art and slap delays as LADSPA), NaN at their defaults (SWH bf2quad,
pitchScale, singlePara), blow-ups.  `tools/compare-plugin-hosts.py`
compares the engine's output with lv2apply and applyplugin on the same
input: where the comparison means something, identical (at lv2apply's
one-frame blocks, to the bit); the differences are block-size-dependent
plugins, random modulation, plugins reading uninitialized state (SWH
dcRemove's activate is empty) and lv2apply not scaling lv2:sampleRate
defaults.

Since a plugin can still produce NaN (some only at some settings), a
chain replaces non-finite samples with silence and counts them
(`Engine.nonfinite()`, logged by MixLab): without this, one NaN reaching
the master limiter would silence the whole mix for good.  The status
also keeps where the last of them came from, its node and its effect's
index packed into one atomic (`Engine.nonfinite_at()`), so that the log
names the plugin and its track.  A plugin that keeps producing them, as
playback starving and the output's underruns, is logged at once, then
summed: one warning at most every 10 s while it lasts, and a last one
after it stops (`logger.Repeated`), so that it never floods the log.

## Measurements

On the 21-track project above (25 channels, 2 h 40 min),
`cargo run --release --example bench -- DIR`:

| | |
|---|---|
| Opening the 21 files | 4 ms |
| Seek until every track is playable | median 2.2 ms, max 5.7 ms |
| Decoding, whole project | about 500x real time |
| Export | about 216x real time |
| Seek while playing, heard after | about 22 ms |

Through PipeWire, a 1 s loop played for 4.5 s comes out continuous, each
repetition bit-identical to the previous one.

## Limitations

Not built: `loom` model checking of the lock-free parts.

Known limitations (minor, and their fixes touch delicate parts):

- Back to speed 1, the mixer starts with an emptied limiter: its first
  71 frames are silence inside the stretcher's crossfade, a small dip
  (a step of 0.0097 on a 0.5 sine, against 0.0066 normally).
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
