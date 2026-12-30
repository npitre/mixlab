# From the files to the mix: decoding, resampling, caching

How the engine reads the audio files, brings them to the project's rate,
and keeps what it decoded, so that playing starts and seeks land in a few
milliseconds.  The code is in `mixengine/src/source/` (the decoders,
offsets and windows), `resample.rs` and `cache.rs`.
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) says what the engine does with the
samples then.

- [Source files](#source-files): the formats read, and by what.
- [Resampling](#resampling), [offsets and windows](#offsets-and-windows).
- [The cache](#the-cache): pages and rows, what is decoded first, what is
  kept.
- [The cache's memory](#the-caches-memory): how the real-time thread
  reads it without a lock.
- [Worked example](#worked-example-a-seek-during-read-ahead): a seek,
  step by step.
- [Tests](#tests).

## Source files

FLAC, MP3, Opus and WAV files are each decoded by code we control, so that
buffering, seeking and positions are known exactly.  Files with more than
two channels are refused.

### FLAC

libFLAC decodes them, directly.

Some files give no length in their header: a take cut short, since libFLAC
writes the length only when it finishes.  Such a file is read up to its
last whole frame.  Reading backwards from the end, the engine finds frame
headers whose CRC-8 is valid; each gives its frame's first sample and size.
The last frame whose CRC-16 is valid (ending where the next header starts,
or where the file ends) ends the file.  A frame cut short fails this test;
zeros after the last frame do not change it.  The search stops 16 MB from
the end: when no whole frame is found there, the file is refused rather
than loaded whole into memory.

A file that holds fewer frames than its header says, such as an interrupted
copy, is read up to its last whole frame too.  libFLAC seeks in such a file
as in any other.

### MP3

libmpg123 decodes them.  Its seeking is sample-exact once the file has been
scanned at open (a fast pass building a frame index; without it, seeks in a
file of variable bit rate are approximate).  It removes the encoder delay
and padding declared in the LAME/Xing header, so sample 0 is the first real
sample.

LAME's own decoder (the old mpglib, "hip") has no seek interface and no
gapless handling: LAME is only used for MP3 export.

### Opus

libopusfile decodes them.  It is loaded when first used (dlopen), so it is
no build dependency, and Opus files are read only where it is installed
(`source::opus_decoder()`, `Engine.opus_decoder()`).  They are always at
48 kHz.

Its seeking is sample-exact, and it removes the pre-skip and the end's
padding (the granule positions), so sample 0 is the first real sample.  A
chained file whose links have different channel counts is refused.  A page
missing (a damaged file) becomes silence, as long as the decoder's position
says it lasted, so what follows keeps its place.

### WAV

The engine reads them itself: PCM 8, 16, 24 and 32-bit integer, 32 and
64-bit float, including the WAVE_FORMAT_EXTENSIBLE header.

The same reader takes the 64-bit variants that recording programs use for
files over 4 GB.  RF64 and BW64 are WAV with a ds64 chunk that holds the
sizes too large for 32 bits.  Sony's Wave64 names its chunks with 16-byte
GUIDs and gives them 64-bit sizes.  The reader goes by the file's header,
so an RF64 file named `.wav` is read as RF64.

### Files kept open

The files stay open, with their decoders, from one set of tracks to the
next (`source/shared.rs`): a change to the tracks (one added, a take ended,
a monitor track turned on) opens only the files that no track had.

- **Decoders are shared.**  A track's source is a place in a file, and
  borrows a decoder of that file for each read: the one already at that
  place, or else one more, up to as many as the file has tracks (8 at most),
  or else the one unused the longest.  The pieces of a track made of pieces,
  mostly of the same few files, share them.  Were each source to open its
  file anew, a project of many pieces, over a network, would take seconds at
  each change.
- **A file already open is not looked at again.**  `reload_files` has the
  next `set_tracks` open them all again (loading a project, and MixLab's
  `:reload-files`).  MixLab keeps the lengths it knows of the files as long
  (`pieces.file_seconds`).  A file found changed when one more decoder is
  opened is not mixed with the old one: the decoders already open go on
  alone.
- **Exports open the files themselves**, and so do not go through this.

## Resampling

Files whose rate differs from the project rate are resampled as they are
decoded, in the decoder threads.  Pages always hold project-rate samples,
so the cache and the real-time thread never know about it.  Export opens
its files the same way (`open_at_rate`), at the project rate or at the
export's own.  MixLab
loads such files like any other.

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
  Kaiser beta 13, more than 120 dB of stopband attenuation.  Half-length
  128 input frames when upsampling (256 taps per phase); when downsampling,
  128 divided by the ratio (from 96 to 48 kHz: 256 frames, 512 taps):
  the cutoff is lower, so the filter is longer.  The stopband starts at
  the lower of the two Nyquist frequencies, and the passband ends one
  transition band below it (a band about 1.4 kHz wide from 44.1 kHz: the
  response is 0.1 dB down at 20.9 kHz).  Each phase's coefficients are
  normalized to unity gain.
- Coefficient table: one row for each phase when L is at most 4096 (L = 160
  for 44.1 to 48 kHz: 160 x 256 floats, 160 KB).  For odd rates with a
  larger L, rows for 2048 phases (2 MB when upsampling): an output sample
  between two of them is computed with both, and lies on the straight line
  from one result to the other.  Where it lies comes from the same exact
  integers, so it is still deterministic.
- The tracks whose files are at one rate share the table.  It is made when
  the first of them needs it, and freed with the last.
- A page needs its input range plus half the filter length on each side;
  the decoder keeps the tail of the previous input so sequential pages do
  not seek.
- Cost: 256 multiply-adds per output sample per channel when upsampling
  (512 from 96 to 48 kHz), about 12 million per second per channel at 48
  kHz, and twice that between two phases.  The compiler keeps the additions
  of floats in the order written, so it does not vectorize a plain sum:
  `dsp::dot` adds 16 sums side by side, which it does vectorize.  The order
  being fixed, x86-64 and ARM64 give the same samples, bit for bit.

Measured with one thread and one channel, in seconds of sound converted per
second:

| Conversion | AMD Ryzen 9 8945HS | Raspberry Pi 5 |
|---|---|---|
| 44.1 to 48 kHz | 950 | 300 |
| 48 to 44.1 kHz | 950 | 310 |
| 96 to 48 kHz | 600 | 230 |
| 44.056 to 48 kHz (between phases) | 390 | 110 |

Against the usual libraries, from 44.1 to 48 kHz and back, with sines of 1
to 18 kHz: what comes with the sine (noise and images) is at -138 dB or
below here, -132 dB with soxr's HQ, -151 dB with its VHQ, and -140 dB with
libsamplerate's best.  soxr is faster (1100 to 1500 on the Ryzen),
libsamplerate's best slower (44).

## Offsets and windows

A track's offset is applied after resampling, so it is exact in project
frames (`source/offset.rs`): positive, the file starts that late,
silence before; negative, its start is dropped.  The track's length,
hence the project's, follows.  The same source holds the track's window
(`with_window`): silence outside it, without reading the file.  A
piece's length ends where `ends` says, whatever its window.  Export
shifts its sources the same way.

## The cache

The figures in this document are for a typical project, a concert recording
of 21 tracks (25 channels: 17 mono and 4 stereo files) lasting 2 h 40 min.

Seeking in a file takes about 1 ms, nearly whatever is read then; once
positioned, decoding is cheap, hundreds of times faster than real time.
Decoding the whole project would take about 38 GB as float, so it is
streamed through a cache.

### Pages and rows

- **Pages:** blocks of 16384 frames per track (0.34 s, 64 KB per channel as
  float32), stored planar (one contiguous array per channel, which suits
  vectorized processing and mono plugins), at absolute positions that are
  multiples of 16384.  That is a multiple of the usual FLAC block size
  (4096, from the file header), so a FLAC seek lands on a frame start.  MP3
  frames (1152 samples) do not align; mpg123 decodes from the preceding
  frame, a small cost.
- **Rows:** since every track always plays at the same position, row p is
  page p of every track, the same 0.34 s of the project timeline.  Pages
  are positioned on the project timeline at the project rate (after
  resampling, and after the track's offset), so a row is always one instant
  for all tracks.
- **A row is complete** when the pages of all its tracks are decoded.  The
  playhead only advances when the next row is complete, so the tracks
  always stay in sync (see [ENGINE_DESIGN.md](ENGINE_DESIGN.md),
  Transport).
- **Every row can complete.**  Tracks shorter than the project get
  zero-filled pages past their end.  A page whose decoding fails twice (a
  failed page is tried once more at once) is filled with silence and the
  error is reported (`Engine.errors()`), so playback goes on.
- **Muted tracks are decoded too**, and so are tracks left out by a solo:
  otherwise unmuting one would have to wait for its pages, pausing all the
  others.

### What is decoded first

There is no job queue.  Each time a decoder thread looks for work, it
computes the rows wanted from the current transport state (the `View`: the
playhead, the pending seek target, the loop, the pins, and how far the
mixer reads beyond and before the position), the most urgent first
(`wanted_rows`, `next_job`).  It takes the first page not decoded whose
track is free.

- **After a seek**, the rows from the target come first, each row's pages
  decoded in parallel; the old position's current row and the rest follow.
  Seek latency therefore does not depend on the read-ahead window.
- **The read-ahead window** is small, 2 s by default (6 rows), and may never
  exceed half the cache's capacity: the cache is meant to hold minutes, the
  read-ahead only enough to ride over a slow disk read.  Play starts once
  the first row is complete.
- **Longer when needed.**  The decoders read further ahead by the effects'
  latencies (see [EFFECTS_DESIGN.md](EFFECTS_DESIGN.md), Latency), and by
  the speed when playing faster.
- **Seeks coalesce.**  Since the order is computed afresh for each page, a
  new seek simply changes what is wanted; nothing queued for an older seek
  has to be dropped (a page being decoded finishes and is cached).  Each
  seek gets a sequence number, which the mixer publishes once it has
  switched to the target, so the decoders know when the target has become
  the playhead.  Scrubbing decodes around where it stops only.
- **Decoders are reused.**  Workers keep their decoders open and know their
  position: the next page in sequence needs no seek.

### What is kept

Eviction works within a configurable budget, a row's pages at a time, the
least recently used first, so going back a few seconds or minutes hits the
cache.  Never evicted, in this order (`wanted_rows`):

1. the page playing (or about to, at a seek's target);
2. the frames a loop's rendering holds (see below);
3. the rows just before the position that the mixer reads to start there;
4. the read-ahead window;
5. the old position's page during a seek;
6. the whole loop region while looping;
7. the ranges given to `Engine.set_pins`, meant for about 1 s around the
   current marker and its neighbours in the marker modes (MixLab does not
   use it).

These may take three quarters of the cache's capacity at most: past that,
the least urgent rows are left out, the pins first.  A row wanted twice is
counted once (the read-ahead within a loop, a rendering's hold over its
loop).

Pinned ranges must leave room to evict, so loops are at most 60 s (MixLab's
repeat; 290 MB for that project, of the 1 GB default) and the ranges
given to `set_pins` must be a few seconds at most.

### Exports and loop renderings

An export bypasses the cache: it opens its own decoders and reads each file
sequentially, in its own threads.  The files are opened, and sought to the
start, all at once (over a network each takes a few round trips).  A job
opens them when it runs, not when made, outside the engine's lock.

A loop's rendering, a few seconds near what plays, reads the cache instead.
It holds those frames (`Decoders::hold`): they are decoded first, and never
evicted until dropped, so that a thread other than the real-time one reads
them safely.  It then reads each track from them (`CachedSource`), waiting
for rows not decoded yet.  Frames already cached, as when fine-tuning a
marker, render in about the time their effects take.  If it cannot (a loop
too long, a read failing), it reads the files.

### Rejected: raw files mapped into memory

Every file could be decoded once into a raw file, and memory-mapped.
Seeking would be trivial, but it costs about 38 GB of disk per project and
a long first conversion, for seeks that already take about 1 ms.

## The cache's memory

The real-time thread uses pages but can take no lock, so the textbook LRU
(a linked list moved to the front on every access, under a lock) is out.
A lock-free linked list would be complex and fragile.  Instead, recency is
recorded with timestamps and the least recently used rows are found by an
occasional scan, done by the decoder workers.

### The pool of pages

- **Pages of one channel.**  The pool is cut into pages of 16384 float32
  (64 KB).  A row names a page of the pool for each channel that sounds in
  it: a mono track takes one, a stereo track two.  The cache only holds
  source channels: what plugins do to the channel count later does not
  matter here.
- **Silence takes none.**  A silent page's entry names the shared zero page,
  one static page of zeros that every reader gets as an ordinary slice
  (nothing to fill, nothing to free).  A track's pages are silent outside
  its window (a track with fades, a piece above all: named at once, no job,
  no decoding) and when they decode to pure silence (checked after
  decoding, the pages then given back to the pool at once).
- **What a row takes** is therefore the memory of the channels that sound in
  it: 25 channels for the project above, 1.6 MB, 4.8 MB per second of
  project, at most.  A project of 250 pieces of which 28 sound at a time
  takes about the same, not ten times that.
- **The budget** is allocated as one zeroed block when the tracks are set
  (the system maps its pages only once written, so a large budget costs
  nothing until used), and cut into as many pages as fit (at least 4 rows
  of every channel).  No allocation happens afterwards, so there is no
  fragmentation, and the budget is exact.  Free pages sit on a free list
  owned by the decoder side.
- **The capacity** is the playing time that the budget holds for the current
  project: the rows it holds when each takes as many pages as the most any
  row may need (the channels of the tracks whose windows overlap it, from
  the sources' windows when the tracks are set).  The read-ahead, loops and
  holds are measured against it, so that what is pinned always fits; rows
  with fewer pages (silence decoded, or fewer pieces sounding) let the
  cache keep more than its capacity says.  1 GB holds 655 rows, about 3.7
  minutes for the project above; 4 GB about 15 minutes.

### The row table

An array indexed by row number, about 28,000 rows for the 2 h 40 min of the
project above at 48 kHz.  A row's record has:

- `state`, one atomic 64-bit word that packs two numbers: the row's
  generation (advanced each time it is evicted) and the count of tracks
  whose page is decoded.  The row is complete when the count reaches the
  number of tracks.
- `last_used`, an atomic u64: when it was last played (see Recency).
- One entry per channel, an atomic u32: the page of the pool that holds it,
  or the shared zero page.

The real-time thread only reads complete rows, without a lock and never
waiting: one atomic load per row to find it complete, and, per channel
read, the entry and the state again.  A row evicted meanwhile reads as
silence, so that a reader can never pair a complete row with pages taken
for its next generation.

### Recency

- **Touching:** the real-time thread keeps a tick counter (incremented once
  per callback).  For each block it mixes, it stores the current tick in
  the `last_used` of the row(s) the block came from: a few relaxed atomic
  stores per callback, whatever the number of tracks.  A row gets the
  current tick when it takes its first page of the pool, so read-ahead rows
  do not look ancient before being played.
- **Per row:** all tracks of a row are used together, so per-page accounting
  would only multiply the work.
- **Pinning is computed, not stored:** each time a job is chosen, a row is
  pinned if it is one of those listed in [What is kept](#what-is-kept).
  These ranges come from the `View`, refreshed from what the real-time
  thread published before each choice.  Nothing has to be cleared when they
  change.

### Filling and evicting a row

- **Filling:** a worker takes free pages for its track's channels, names
  them in the track's entries, writes them, and increments the row's count
  (release ordering); workers fill a row's tracks concurrently, each in its
  own pages.  The real-time thread loads the state (with an ordering at
  least as strong as acquire) before loading an entry and touching the
  samples.  A complete row is never written again until it is evicted.
- **Evicting** happens when a worker needs pages and the free list has too
  few.  It scans the row records (a short pass), skips pinned rows, rows
  naming no page of the pool (silent rows cost nothing kept) and rows still
  being written, and evicts the oldest `last_used` ones until 5% of the
  pool's pages are free or waiting to be (`Sched::alloc`).  A row is
  evicted whole, all its tracks' pages: how many that frees depends on how
  many channels sound in it.  Evicting in batches keeps scans rare.  Only
  one worker scans at a time (under the scheduler's lock); the others carry
  on with the pages they are decoding.
- **Freeing safely** (deferred reclamation): an evicted row first gets its
  next generation, no track decoded, so the real-time thread can no longer
  find it complete, and its entries name no page.  The real-time thread may
  still be reading it in the current callback, so its pages are retired
  with the current tick, and return to the free list only once the tick has
  advanced by 2: the callback that might have loaded the old state is then
  over.  Envelopes and effect chains are not retired this way: they come
  back through the garbage queue (see [ENGINE_DESIGN.md](ENGINE_DESIGN.md),
  Automation).
- **Stopped,** the callback still runs (outputting silence) and ticks keep
  advancing, so reclamation goes on; no row is played, so `last_used` keeps
  the order of the last accesses, which is what is wanted.  When the engine
  has no output at all (no callback), retired pages are freed immediately.

The real-time thread can never lose a page it needs: pinning covers the
read-ahead window, so only rows away from the playhead are evicted.  If
that were ever wrong (a bug), the real-time thread would see an incomplete
row, which is the ordinary missing-page case: the mix pauses (see
[ENGINE_DESIGN.md](ENGINE_DESIGN.md), Transport), never a crash or wrong
samples.

### When the tracks change

Any change to the tracks (`set_tracks`: adding or removing a track,
replacing a source file, changing its offset) can change the number of
channels in a row or what the pages hold.  The simplest correct thing is
done: a new cache, decoder pool and mixer are built and swapped in, and
decoding starts at the playhead, which plays on from there as after a seek
(a few ms).  The old mixer is freed once the real-time thread has started
two more callbacks.  Such changes are rare and interactive.  The project
rate is fixed when the `Engine` is created.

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

## Tests

Tests use a synthetic source (`source/synth.rs`) whose sample n is a
function of n (a ramp encodes the position exactly: float32 holds integers
up to 2^24), so a page from the wrong place or at an offset is an exact
mismatch.  It counts seeks and reads, and can be made slow (a delay per
read).  It cannot be made to fail, but one cache test wraps it in a source
whose first read fails.

The scheduler has no hidden clock: it takes the playhead (its `View`) as
input.  Its logic is separate from the threads: plain single-threaded code
that tests step through deterministically.

### The cache

In `cache.rs`, with the mixer's side in `tests/mixer.rs` and
`tests/engine.rs`:

- Correctness: rows hold exactly the synthetic samples, across page
  boundaries and past the end of a file; tracks of different lengths
  complete with silence.
- Scheduling: after a seek, every track's first page before any read-ahead;
  sequential pages without seeking (seek counter); read-ahead at most
  half the cache and following the playhead.
- The worked example above, step by step, with the expected jobs, decoder
  seeks and cache contents after each step.
- Reclamation: a retired page is never reused before the real-time tick
  has advanced by 2 (simulated callbacks); a row evicted while a reader
  holds it reads as silence.
- Silence: a track outside its window and a page decoded as pure silence
  take no page of the pool; the capacity counts the most pages a row may
  need, and a project of pieces played through fits where its full rows
  would not.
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

### The decoders

`tests/sources.rs` uses small FLAC, MP3, Opus and WAV files that the tests
generate (a ramp encoded with the flac and lame tools, or written
directly):

- Seek accuracy, block alignment, MP3 delay and padding removal, and the end
  of the file.  MP3 is lossy: its checks compare positions (by
  correlation), not exact values.
- A FLAC cut short, read up to its last whole frame; a WAV as Reaper writes
  it; RF64, BW64 and Wave64 files built byte by byte.
- Malformed or unsupported files: refused or played, not a crash.

### The resampler

In `resample.rs`, for 44.1 to 48, 48 to 44.1, 96, 88.2 and 32 to
48 kHz, and an odd rate, 44056 Hz, which falls between the table's phases:

- Against a reference implementation in f64 (direct evaluation of the
  windowed sinc at the exact position): equal within float32 rounding.
- A page computed after a seek is bit-identical to the same page computed
  sequentially, at positions across the file (start, page boundaries,
  middle, end); sequential pages do not seek.
- Sines from 100 Hz to 20 kHz (44.1, 44.056 and 96 to 48 kHz, 48 to 44.1
  kHz): their level is right within 0.001 dB, and what comes with them is
  below -125 dB.  Those above the new Nyquist frequency, from just above it,
  come out below -120 dB instead of folding back (48 to 44.1 kHz, 96 to 48).
- Timing: an impulse at input time t lands at output time t, for each
  ratio.
- Length: an input of N samples gives N * L / M output samples (rounded
  down), and the end of file is handled.
