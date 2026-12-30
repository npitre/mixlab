# Effects: built-ins, plugins and their latency

What a track's chain of effects can hold, how plugins are hosted, how the
delays that some of them add are made up for, and how plugins are listed
and checked.  The code is in `mixengine/src/effects/`.
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) says where the chains run (Signal
flow) and how their parameters are automated (Automation).

- [Built-in effects](#built-in-effects)
- [Plugins](#plugins): LADSPA, LV2 and CLAP, and channels.
- [On and off along the song](#on-and-off-along-the-song)
- [Latency](#latency): every path on the same frame.
- [Chains at rest](#chains-at-rest): nothing computed for silence.
- [The catalog](#the-catalog) of effects, as MixLab lists them.
- [Plugin checks](#plugin-checks)

## Built-in effects

They are written in Rust (`effects/builtin.rs`):

| Effect | What it does |
|---|---|
| gain | A volume, in dB |
| amplitude | A plain multiplier from 0 to 1, whose ramps are linear in amplitude and so reach silence |
| pan | Between left and right on a mono track, a balance on a stereo one |
| lowpass, highpass | Filters (biquads) |
| clip | Clips at a level |
| mono | "Stereo to mono" (below) |
| time-delay | "Delay" (below) |
| truepeak-limiter | "Track limiter" (below) |
| oscillator | Adds a sound of its own ([ENVELOPE_SEND_DESIGN.md](ENVELOPE_SEND_DESIGN.md#the-oscillator)) |
| send | A copy sent to a bus ([ROUTING_DESIGN.md](ROUTING_DESIGN.md)) |
| envelope-send | A parameter elsewhere moved with the loudness of the sound ([ENVELOPE_SEND_DESIGN.md](ENVELOPE_SEND_DESIGN.md)) |
| limiter | Only holds the mix track's limiter settings ([ENGINE_DESIGN.md](ENGINE_DESIGN.md), The master limiter) |
| delay | A pure delay reporting its latency, for tests only: not in the catalog |
| listen | What it gets plus its sidechain input, for tests only: not in the catalog |

- Gain, amplitude, pan, mono and a send's level are evaluated per sample.
- There is no peak meter effect: the mixer measures the peak of each track
  and bus once it is processed.
- Gain, pan, the filters and clip follow ecasound's formulas, so that
  projects made with MixLab's earlier, ecasound-based version sound the
  same.  Such projects' effect ids (`-eadb`, `-el:sc4`...) are translated
  when loaded (`mixlab/effects.py`).
- The filters are second-order Butterworth filters (12 dB per octave)
  computed in f64 (`dsp::Biquad`, which the loudness meter uses too), both
  channels at once.  ecasound computes them in f32, whose rounding adds
  noise at low cutoffs and shifts the response a little: with music at -20
  dBFS, a highpass at 20 Hz was off by -85 dBFS at 48 kHz, and by -59 at
  192 kHz, against -172 now.  The filter holds its last inputs and outputs
  (direct form I): of the forms tried, it is the one a change of cutoff
  disturbs least, and the fastest.

**Track limiter** (`TruePeakLimiter`): the master limiter (`dsp::Limiter`)
as an effect of any chain, with a ceiling and a release.  Its 71 frames of
lookahead are its latency, compensated as below.  A mono track is limited
as itself on both sides.  Below its ceiling it leaves the sound exactly as
it is (tested in the export).

**Delay** (`builtin::TimeDelay`): the sound later by delay-ms (up to 2 s),
on each channel.  Its delay lines are made with the chain, never on the
real-time thread.

- The delay is wanted, so it reports no latency: nothing compensates for it,
  unlike the "delay" of the tests.
- A new time crossfades from the old one over 10 ms (a further change waits
  for it), so a time moved or automated does not click.
- Like a reverb's tail, what it holds goes on across a seek: right after
  one, up to its time of what played before (priming covers latencies
  only).
- A negative time (down to -1000 ms, at any rate) is the other way round.
  Nothing is delayed, and that time is reported as its latency.  The mix
  makes up for it by reading the track that much ahead: the track is heard
  earlier.  Changed while playing, it is a change of latency, a
  discontinuity as any.

**Stereo to mono** (`builtin::Mono`): left × left-% + right × right-%, one
channel out (a mono input is taken as both sides), automated frame by
frame.  What follows it sees a mono track.

## Plugins

Plugins of three kinds are behind one interface: an array of control ports,
audio inputs and outputs, `run(frames)`.

### Channels

- A mono plugin (1 in, 1 out) on a stereo track: one instance per channel,
  their controls and envelopes kept in step.
- A stereo plugin (2 in, 2 out) on a mono track: the signal feeds both
  inputs, and the track is stereo from there on.
- Mono in, stereo out (most reverbs): the track becomes stereo; a stereo
  track going in gives its left channel only (as ecasound).
- Stereo in, mono out: allowed, the track becomes mono.

### LADSPA

dlopen plus the descriptor.

### LV2

Through lilv, whose development package is needed to build; control ports
only, no plugin user interface.  The host supports urid map/unmap, options,
bounded block length, the worker and atom ports.  The SWH plugins give the
same output as their LADSPA versions, and Calf, x42, LSP and Dragonfly
plugins load and run.

- **The worker extension:** a plugin hands slow jobs from run() to a thread
  of its own instance, through lock-free queues of messages of up to 1 KB,
  and gets the responses after run(), then end_run().  Dragonfly reverbs
  require it (their GUI sends them state through it).
- **No plugin state nor patch messages,** so plugins that load a file (an IR
  convolver) have nothing to load.
- **Exports run work() asynchronously too,** so a plugin whose sound depends
  on when its work completes would not export deterministically; none in
  use does.

### CLAP

`effects/clap.rs`: dlopen plus `clap_entry`, the .clap files of CLAP_PATH,
`~/.clap`, `/usr/lib*/clap` and `/usr/local/lib*/clap`; effect ids
`clap:ID` (the plugin's id).  The ABI is declared in Rust from the CLAP 1.2
headers (no headers needed to build).

- **Audio ports:** the main ones take the track's channels (as above, by
  their channel counts).  The first other input is a sidechain
  ([ENVELOPE_SEND_DESIGN.md](ENVELOPE_SEND_DESIGN.md#sidechains)); any
  more get silence.
- **Parameters:** the plugin's, but for the hidden, read-only and bypass
  ones.  Values are given as parameter events at the start of each run, so
  automation lands as it does with LV2's control ports, and only the
  changed ones are sent.
- **Extensions:** the host gives log, params, latency, state, tail and
  audio-ports extensions that take what the plugin says (a latency change).
  There is no GUI and no plugin state (as with LV2: projects keep parameter
  values).
- **Threads:** a plugin is created, activated and destroyed on the control
  side, and processed on the mixing threads.  No thread-check extension is
  given, so plugins do not assert which thread calls them.

### Non-finite samples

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

## On and off along the song

- On and off along the song (`EffectSpec::on`, `on_envelope`;
  `effects::run_switched`): off, what an effect gets goes through; in
  between, its output crossfades to it.  An effect that reports a
  latency has a delay line for its input, so that off it is as late as
  on.  Off, it runs unheard, so that it does not give out what it held
  once back on; bypassed (`enabled`), it is not run.

## Latency

Lookahead compressors and limiters give the sound late.  The mix makes up
for it on every track, bus and on the mix track, so that every path lands
on the same frame.  How the delays of several paths combine is in
[ROUTING_DESIGN.md](ROUTING_DESIGN.md), Time.

### Knowing it

- `Effect::latency` is read from the plugin once it ran: an LV2 control
  output with lv2:reportsLatency or the lv2:latency designation; a LADSPA
  control output named "latency"; CLAP's latency extension, read after a
  run that changed parameters, since LSP's do not say it changed.
- So that it is known before mixing, a new chain runs the plugins that have
  such an output once on 64 frames of silence (`Chain::learn_latency`).
  The others are not run, their output unchanged.
- A chain's latency is the sum of its enabled effects', compensated up to a
  cap (`Chain::compensated`): 65536 frames at 48 kHz and below, which is
  1.37 s (`effects::DELAY_MAX`).  Above 48 kHz it holds as long in time:
  twice the frames up to 96 kHz, four times up to 192 kHz, and eight times
  up to 384 kHz (`effects::delay_max`).  The delay lines and the fades'
  gains that depend on it are sized the same way.

### Automation follows the sound

Within a chain, an effect's automation is read as many frames earlier as
the effects before it delay the sound (where its audio comes from), along
the frames the chain was given.  The chain remembers them as runs
(`Chain::trail`), so that just after a loop's wrap it is read at the end of
the previous pass, and on the first pass before the loop.

### On the mix track

The mixer mixes that many frames ahead of the position played
(`Mixer::ahead_of`), so that what comes out is the position played, for
what is heard, markers and the output cache alike.

- The playback fades' gains are delayed as much (`fade_delayed`): the chain
  sees what the export sees, unfaded, and a fade lands where its frames
  come out.
- After a start or a seek, the first frames out are what the chain held
  (silence, or the end of a fade-out): they are not written to the output
  cache (`settle`).
- The export and the loops' renderings drop that many frames at the start
  and mix as many more at the end (`export::mix`).

### On the tracks: reading ahead

The sources are files, read anywhere.  So a track whose chain delays the
sound by L frames is given the frames from L ahead of what is mixed, and
what comes out is those frames, as the other tracks': no track waits for
another, and nothing is buffered.

- **Priming:** the chain must hold the L frames before.  After a start, a
  seek, a new chain or a change of latency (its next input is not where the
  last ended, `TrackState::next_in`), it is first given the L frames from
  the position, what comes out dropped (`TrackState::prime`).  The mix is
  then exact from the first frame.
- **Spread over blocks:** before a start (a play, a seek's landing, a faded
  loop's wrap), priming takes a share of each block's time at most
  (`prime_tracks`, 40%), and is resumed in the next blocks, left silent
  meanwhile (`Status::primings` counts them).  Long latencies on many tracks
  would otherwise take longer than a block.  A chain replaced while playing
  is primed at once (one track).
- **Loops:** reading ahead follows the loop, as many times round as needed.
- **Decoding:** what is decoded before mixing (`Mixer::ready`) covers the
  tracks' largest latency.  The decoders read as much further ahead
  (`View::latency`: the largest latency of a track and the buses after it,
  and the mix track's, every effect counted, enabled or not, plus two
  blocks; the old position kept during a seek as well), so that latencies
  longer than the read-ahead window still play.  Those are the latencies
  when the chains were made, or as the mixer finds them at each block
  (`Status::reads_ahead`), whichever is longer: a plugin's latency may
  follow a parameter (a lookahead setting).
- **The export** does the same per track (`export::process_track`): its
  first chunk is preceded by the L frames from the start, dropped, and its
  source then goes on L ahead.

### Tests

The test builtin "delay" checks all this: the same frames with and without
it, played, after a seek, backward, and exported; the device test hears one
of 10 ms where it plays.

Time-coded sources (a ramp of its own slope per track, a spike every 1009
frames) go through chains of delays of different lengths and numbers,
against the same project without them.  The frames must be the same: played,
after a seek, in a loop shorter than a delay, backward, with a delayed mix
track, and exported.  Gains automated before, between and after delays must
land on their frames, played and exported (`tests/engine.rs`,
`tests/export.rs`).

## Chains at rest

A track whose input is silence (the cache's zero page: a piece's track
between its passages, a file's own silence) need not run its effects once
their tails have died away.

After each block, a chain is told whether its input was silent
(`Chain::rest`).  Once silence in has given silence out (below -140 dB, its
sends and its probe too) for its latency and a margin more, it is at rest.
The mixer then gives silence for it without reading, processing or summing
it, as for a track outside its window, until its input sounds again.

- **The margin** covers what an effect holds without reporting it as a
  latency: 4096 frames for builtin effects; plus 2 s with a Delay (its time
  is not a latency: what it holds comes out up to 2 s later, perhaps after
  a pause); and 10 s as soon as a plugin is in the chain (an echo's next
  repeat after a pause, a long reverb's tail: what a plugin holds is
  unknown).
- **What builtin effects hold** must be gone exactly, not only be inaudible
  (`Effect::settled`): a filter's memory at 0, the track limiter's gain back
  at 1.  Kept through the rest, it would come out as the sound returns, or
  turn it down.
- **Sound made of silence:** a chain with an effect that makes some (a
  generator) never rests.  One brought in later (its On or its level
  automated or set by hand, or an Amplitude after it) wakes the chain: with
  a plugin in it, an automated value other than when it came to rest does,
  and so does any setting changed.
- **Buses rest likewise** (`TrackState::process_sum`, export's
  `process_bus`): what feeds a bus is summed, and looked at each block, a
  sum of silences being all zeros.  The effects of a voice cut into pieces
  are on its bus, which would otherwise run its autotune all through the
  passages where nobody sings.
- **The export** still reads a track's file, to know when it sounds, but
  does not process it; outside the track's window, it does not read it
  either.

Resting cuts nothing above -140 dB, and a plugin goes on after it as if it
had run all along.  Some work by cycles: x42's autotune looks for the pitch
every 512 frames, in a buffer of 2048, and silence leaves it as it was, but
for where in the cycle it is.  Stopped anywhere, it would look for the
pitch at other moments afterwards, and splice the voice in other places.  A
chain with a plugin is therefore given, when it wakes, the silence it
missed but for a whole number of cycles (`Chain::catch_up`): at most 2047
frames at 48 kHz, twice that at 96 kHz, 4 times at 192.

**Each effect also rests by itself**, whatever silences what it gets: an
Amplitude at 0, a fade on a bus, a gate that is closed.  The file may sound all
along, and the effects before go on running.

- An effect at rest is not run.  It passes the silence on, so that those after
  it rest too, each after its own margin (above): at once for gain, amplitude,
  pan, mono, clip and send, which hold nothing.
- It wakes as soon as what it gets sounds, in the same block, or when one of
  its own values changes.  A plugin first gets the silence it missed, as
  above.
- An oscillator and an envelope send never rest.
- **Silence is known, not looked for** (`Chain::gave_silence`): a chain says
  whether the block it gave is all zeros.  It is then neither measured nor
  added to a mix.  A delay line (`routing::Ring`) knows since when it has had
  only silence, and gives nothing without being read.  A bus nothing was added
  to knows that it gets silence; else its sum is looked at, block by block.

What comes before the Amplitude is not spared: its file is read, and its
effects run.  The project's own fades do better (a track's window, see
[PIECES_DESIGN.md](PIECES_DESIGN.md)), as they are known in advance.

Tested in `effects/mod.rs`: a chain rests once a burst through a filter and
a delay has died away (not before its delay's latency and the margin more),
a plugin's chain after 10 s; effects after an Amplitude at 0 rest, and give the
same as effects that never do.

## The catalog

`Engine.effect_catalog()` lists every usable effect in one call, in the
process: builtins; LADSPA plugins with audio inputs and outputs; LV2
plugins whose ports and required features the host supports; CLAP effects
(not instruments) with audio ports.

Each parameter has its range (LADSPA sample-rate hints and LV2
lv2:sampleRate bounds scaled to the rate), default, kind (continuous,
toggle, integer, choice from LV2 lv2:enumeration with its scale points),
logarithmic hint and unit (LV2 units).  lilv's and plugins' messages on
stderr are silenced while scanning.

One exception to the plugins' defaults: LSP's switches of the spectrum
analyses its own window shows ("Input FFT graph enable"...), which MixLab
never shows, default to off.  On, they take most of the time of LSP's
equalizers (`lsp_display_switch` in `effects/lv2.rs`, for their LV2 and
CLAP versions).

### CLAP values as text

CLAP has no units and no choice lists, and many plugins (LSP's) give their
parameters as fractions of their range: Frequency 0 is 0.06 for 16 Hz.  So
the plugin writes and reads its values (`texts`;
`Engine.effect_value_text`, `Engine.effect_text_value`, through one
instance kept per plugin): MixLab shows "16.0 Hz", its range "10.0 Hz to
24000 Hz", and takes "1 kHz" typed.

- A stepped parameter whose texts along its range are words is a choice
  (found at 48 points, each change narrowed down by halves: the middle of
  each text's span is its value).
- A unit and a logarithmic hint (Hz) are read from a value's text only where
  values are the plugin's own (its texts of the range's ends are those
  numbers).

LSP's equalizer gives the same output as CLAP and as LV2  (but for float
rounding), with the same settings; in its FIR mode both are compensated to
the frame.

### Time to list them

It takes seconds for a thousand effects, sometimes more: LSP plugins with
shared-memory sends and returns start LSP's catalog thread, and closing one
waits for that thread's sleep to end.  Making the catalog keeps one plugin
of each library while the others are made: LSP loads what its plugins share
with the first and frees it with the last.

So MixLab does not wait for it to open a project.  `effects.effect_info`
asks `Engine.describe_effect` about the project's effects alone
(milliseconds each) until the catalog is loaded, which happens in the
background once the project is open (`effects.scan_catalog`).  The list of
effects to add waits for it, saying so, and opens when it is done.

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
milliseconds) rather than the whole catalog (seconds).  Most of a full
check's time is the 30 s timeout of the plugins that hang.

### How a child reports

The child sends its result line through a descriptor of its own, written in
one go before the effect is freed.

- The plugins' stdout goes to /dev/null, because their C library buffers
  what they print and could flush it in the middle of the result line.
- The child's output goes to a file, not a pipe, so a plugin printing a lot
  cannot block it.
- Each child is a session of its own, and whatever it started is ended with
  it.
- Its core size limit is 0 and it is not dumpable (`PR_SET_DUMPABLE`): a
  crashing plugin leaves no core dump, and the kernel does not start the
  system's crash reporter, which the limit alone would not prevent (slow, on
  Ubuntu).
- A failure of the check itself (the engine not loading) is an ERROR, not a
  crash.

`mixengine/tests/plugins/faulty.c` provides LADSPA effects with each fault,
which the tests run the check on.

### Against other hosts

`tools/compare-plugin-hosts.py` compares the engine's output with lv2apply
and applyplugin on the same input.  Where the comparison means something, it
is identical.  Differences come from block-size-dependent plugins, random
modulation, plugins reading uninitialized state and lv2apply not scaling
lv2:sampleRate defaults.
