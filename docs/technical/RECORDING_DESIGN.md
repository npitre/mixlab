# Recording: overdubs (design)

Built: the engine's input and takes (ENGINE_DESIGN.md, Recording), and
in MixLab Shift+R (a take replacing a track's file, or a new track),
`:input`, `:measure-latency` (noise through a loopback cable), the cue mix
as a bus to a device, monitor tracks (Shift+M: the input heard through a
track, see Monitoring).  Not yet: punch in/out, two inputs at once, take
choice and comping.

The plan for recording one or two inputs at a time
while the project plays (a part redone, a voice added, a voice-over),
and the tests that must pass before it ships.  It builds on the routing
design (ROUTING_DESIGN.md): buses, sends, outputs.

## What the user does

- **Arm a track**: a new one, or an existing one whose part is redone.
  Choose its input: a channel of the interface (mono), or a pair
  (stereo).  One key arms or disarms it.  While armed, the status line
  gives the input's level and says when it clips, so that the gain can
  be set before recording.
- **Record** from the position, or a passage again (punch in/out, see
  below).  The header says RECORDING, as it says REPEATING.
- **Each pass is a take**: a new file beside the project, never one
  overwritten.  The track plays the new take; its file line lists the
  takes, Enter chooses one; Ctrl+Z goes back to the previous one (the
  take's file stays on disk).
- **Listen while recording** (monitoring): through MixLab, or directly
  on the interface with MixLab's monitoring off.
- **Two pairs of headphones**: the operator hears the master mix; the
  person recorded hears a *cue mix* of their own (see below).

Not while playing backward, at another speed or repeating: recording
stops those first.

## A track recorded

A recording track is a track whose source, while it records, is an
input instead of a file.  What the input brings is written to a new
file (the take); once stopped, the track plays that file as any track:
its effects apply then.  The take itself is always the input as it
came, dry.

### Punch in/out with markers, a scene and takes (planned)

Not built.  Redoing a passage of a track (a line sung wrong) with what
MixLab has: markers, the Amplitude effect, stretches and scenes, and
takes as tracks.  Nothing is joined into a file: the old track is
silenced over the passage and a take heard there instead, the stretch's
ramps the crossfades, all of it adjustable afterwards.

What the user does:

1. Select the track to redo and turn on the punch setup mode (a key or
   `:punch`).  The status line says what it waits for: "Punch on
   Vocals: place the pre-roll marker".
2. Play, seek, pause as usual, and place three new markers with the
   marker key, listening: the pre-roll (where each pass starts), the
   punch-in, the punch-out ("Punch 1 pre-roll", "Punch 1 in", "Punch 1
   out").  A marker before the previous one is refused, said, the mode
   staying on.
3. At the third, everything is set up: an Amplitude effect on the
   track if it has none, first in its chain (its reverb's tail rings on
   past the punch-in); a scene, "Punch 1", used between the in and out
   markers, the track's Amplitude at 0% (its ramps: the crossfades); a
   monitor track from the track, as Shift+M makes one.
4. One key then goes to the pre-roll marker and records a pass, the
   monitor track on or off (off: the input taken for recording only,
   not heard).  The performer hears the old track until the punch-in,
   then not, then again after the punch-out.  Space stops, as usual:
   nothing stops by itself.
5. Each pass is a take, a track of its own, its Amplitude at 0% but in
   the scene, at 100%: the scene switches to the latest take, the old
   track and it crossfading at the markers.  The earlier takes stay,
   silent.
6. The key again during a pass: the pass stops (kept as a take), back
   to the pre-roll marker, a new pass recorded at once.
7. Ctrl+Z during a pass stops it and drops it; after, drops the last
   take, the scene back to the take before (or to the old track alone).
   A dropped take's file stays on disk, as always.
8. Afterwards the three markers are markers like any: moving them moves
   the pre-roll, the punch points and the crossfades.

Escape, selecting another track, Shift+R, Shift+M, Ctrl+Space or
opening another project cancels the setup mode, the markers placed so
far removed; playing, seeking and changing screens do not.  The mode is
refused on the Master, a bus or a monitor track.

To decide: the key.  Shift+P on a track could start the setup when it
has no punch and record a pass when it has one, the punch nearest the
position (the one it is in or just before), `:punch` always starting a
new setup (a second passage on the same track); or Shift+P always for
the latest punch.  Comping (choosing a take per passage) would come
from the same scene: pointing its 100% at another take.

### Where a take goes in time

The person recorded hears the project late by the output latency, plays
along, and their sound reaches MixLab late by the input latency: what
comes in is late by the round trip.  The take is placed where it was
played:

- The engine knows the position heard to the frame (ENGINE_DESIGN.md,
  What is heard: runs of positions with the monotonic time of each
  cycle).  A frame captured is placed at the position that was heard
  when it entered the microphone: its capture time less the input
  latency PipeWire reports for the capture stream (`pw_time`, as for
  the output).
- So the round trip, the cycles' sizes, a seek or a pre-roll need no
  rule of their own: each frame is placed by the time it was played.
  What the input gets is cut where what is heard changes (a stop, a
  pause, a seek), each piece placed by its own first frame's time.
- A jump (a seek, a loop's wrap) ends the take.  A pause where the take
  is, the playback going on from there (the mixer starved for decoded
  audio: a dropout), does not: what the input got meanwhile, which heard
  none of the project, is left out, the take going on on the frame where
  the playback does (a frame or two the rounding of times put off, put
  right there).  The take reports each pause, where and how long; MixLab
  logs it as a warning and says it on the status line.  A stop looks
  the same to the writer: MixLab ends the take when the playback stops.
- The take's track is decided as it starts (take_plan: its name, "<name>
  take <n>" or "Take <n>", and its place, after the track recorded from
  or the last of its series), shown there at once in the tracks view, a
  "rec" row, its meter the input's.  As it ends, the new track takes
  the effects (their values, automations, stretch and scene values) and
  the output of the track selected then (the Mix row: the built-in
  effects only), which the selection may have moved to meanwhile.
  The selection starts on the "rec" row (a braille display shows it),
  Up/Down go through it, no track being current there; stopped on it,
  the take is set up as the track recorded from.
- The end of the project does not stop a take: while one is being
  recorded, playing goes on past the end, in silence, until stopped
  (Command::PastEnd: a take longer than the tracks; a project with no
  tracks yet, the take its first, the engine made for it, a new project
  at 48 kHz).  Shift+R at the end records from there.
- What PipeWire does not see (a converter's delay inside the
  interface) is measured once with a loopback cable: `:measure-latency`
  plays noise and finds it in the input, a second at a time (its peak
  of correlation, of either polarity, standing twice above every other
  shift: an acoustic loop, an earbud by its microphone, comes back
  colored and noisy, a room adds its echo), until five seconds in a
  row find it within 24 frames (0.5 ms).  Two devices of their own
  clocks (a USB microphone, USB speakers), just opened: PipeWire brings
  the one following the other's clock to its buffer's target by bending
  its rate, unseen in the latencies it reports; measured, for about 10 s
  the noise comes back up to 40 frames a second later or sooner (not
  found: smeared), then lands, 4 ms apart from one opening to the next,
  then wanders by a ms or so over minutes.  A take moves as much: such
  a pair is known to a ms or two, whatever is measured.  And which
  opened first matters: an output opened before the input, the input
  joining it, plays later than one joining the input already running,
  by 28 ms on USB speakers with a USB microphone (53 ms against 25),
  nothing reported telling them apart.  So the measurement opens the
  input first, the output joining it, and a take does the same: the
  input taken while stopped, the outputs are opened anew after it
  (MixEngineController._take_input; taken while playing, they are left
  as they are, not cut).  40 s at most,
  the seconds and what each found on the status line; never found in
  the first 15, once more 10 dB louder; the output given 1.5 s to wake
  first.  It then keeps the
  difference, by the input's node, with the output it was played by.
  A take then moves by it, plus that output's own lag, minus the lag of
  the device the master mix plays to, the one the performer hears (see
  DEVICES_DESIGN.md), as a setting of the machine and interface, not of
  the project (`~/.config/mixlab/inputs.yaml`, by input).  A take of
  what an output plays (its monitor) moves by the offset alone: no
  device's lag in it, no performer hearing.

### Writing safely

- The real-time thread hands the captured frames to a writer thread
  through a ring buffer of a few seconds; it never touches the disk.  A
  buffer overrun (the disk too slow) loses frames, counted and said on
  the status line, never a glitch in playback.
- The take is a FLAC file at the project's rate, 24 bits (what
  interfaces' converters give, even those that send 32-bit samples), at
  libFLAC's fastest level: less than half a WAV's size, for about 0.1%
  of one of a Raspberry Pi 5's cores.  (The engine can still write a
  take as WAV, its header's sizes brought up to date every second: the
  lag measurement does.)
- A take from a 16-bit device costs about what a 16-bit file would, so
  there is no need to write 16 bits for one.  PipeWire converts 16-bit
  samples to float by dividing by 32768 (`S16_SCALE` in PipeWire 1.0.5
  and 1.6.0).  The engine turns floats into 24 bits by multiplying by
  2^23 and rounding, so each sample comes out as the device's value
  times 256, its low 8 bits zero.  FLAC finds such "wasted bits" in each
  block and leaves them out of the encoding.  Checked with a null sink
  forced to 16 bits: every sample recorded from its monitor came out as
  the source's times 256.  One minute of audio at level 0 took
  4,358,408 bytes as 16-bit FLAC and 4,360,908 bytes as 24-bit FLAC
  with empty low bits, 0.06% more.  Anything that changes the samples
  on the way fills those bits with what it computed, which FLAC then
  keeps: a PipeWire source volume below 100%, resampling, or channels
  mixed together.  Writing 16 bits up front would lose that, and a WAV
  take would not drop the empty bits.
- What is written is handed to the kernel every second.  A thread of
  the take's own brings it to the disk (fdatasync) every second, and
  once more when the take ends, without the stop waiting for it.
- libFLAC writes the length (and MD5) in the header only when the take
  ends.  After a crash, a power cut or a full disk, the length is 0.
  Each frame carries its position and checksums, so the engine reads
  such a file up to its last whole frame (found from the end of the
  file, see ENGINE_DESIGN.md), as libFLAC's own tools and ffmpeg do.
  libsndfile gives no length for such a file; it stops at the frame cut
  short, with an error, after delivering the rest.
- The recovery file (see INTERFACE_DETAILS.md, "Crash recovery") notes
  the take under way: its file, where it begins (`Engine.take_start()`,
  known from its first block) and the track it goes to.  When the
  project is next opened, recovering the unsaved changes puts the take
  there too, read up to its last whole frame.
- The file is left as it is: nothing writes to a file system that a
  crash or a power cut may have hurt.  The log says which take was
  recovered, from which file and where.  When the header gives no
  length, it also says how to make a whole file of it with another tool
  (ffmpeg, which reads it up to its last whole frame too).
- A write that fails (a full disk) ends the take there, keeping what
  was written.  MixLab says at once where the take stops and why,
  without waiting for the person recording to stop.

### Clocks

Recording from the interface MixLab plays to, the usual case for
overdubs, shares one clock: no drift.  From another device, the clocks
drift apart; PipeWire resamples one stream to follow the graph's
driver.  The take is placed by time as above either way.

## Monitoring: hearing oneself through MixLab

Built: monitor tracks.  A monitor track (`Track.input`, `is_monitor`)
is a track whose source is an input instead of a file: in the engine a
live track (ENGINE_DESIGN, Live tracks), what the input gets read as it
comes, through the track's chain, sends and output like any track's.
So the person recorded hears themselves through the effects their take
will have, in the master mix or a cue mix, and the probe on its first
effect is the input as it comes in.

- **Made from a track**: Shift+M on a track makes a monitor track from
  it (`monitor_toggle`, through `take_track`: its effects and their
  values, its output; on the Mix row the built-in effects only), after
  it or its series of takes, "<name> monitor", on, the input chosen
  (`ctl.input`, else the default one) taken.  On a monitor track,
  Shift+M turns it on or off (`switch_monitor`, `set_monitor`).
- **On, muted, off**: on, it is a live track in the engine and its
  input is taken; muted, the same, not heard; off, it is not in the
  engine (`Project.engine_tracks`: the file tracks and the monitor
  tracks on), its input let go once no monitor track is on and no take
  is under way (`let_input_go`).  One on at a time (one input): turning
  one on turns the others off.  Its row has "(off)" after its name when
  off, its meter the input's level (pre-fader: it moves muted too);
  selected, the status line says "enabled" or "disabled", and Shift+M.
- **A take from it**: Shift+R on it records its input (turning it on
  first); the take is planned right before it (`take_plan`: "<name>
  take <n>" from "<name> monitor"; `take_after`: just above it), and
  takes its effects and output whatever is selected then, what was
  heard; it stays right under the take, selected, on.
- **Small cycles**: while one is on, the engine's streams ask PipeWire
  for 128-frame cycles (`set_stream_frames`, `MONITOR_FRAMES`), started
  anew with it, the input first and the outputs joining it (see Where a
  take goes in time); 1024 again once none is.  How late the input is
  heard (`monitor_latency`): the input's and the master mix's device's
  latencies as reported, the live tracks' delay (a cycle and 128
  frames), and what the input's measured latency adds beyond what is
  reported.  Measured on a Scarlett 2i2 input monitored to a USB-C
  headphone adapter: 128-frame cycles, about 38 ms, mostly the two
  devices' own: the Scarlett delays 15 to 18 ms beyond what it
  reports, whatever the cycles (measured through a loopback cable at
  1024, 256 and 128 frames; 10.5 ms at 64).
  An interface's direct monitoring remains the way to hear oneself
  without delay, dry.
- **Saved, loaded off**: saved with its input and state ("input",
  "monitor: on/off", no file); loaded off and muted, so that opening a
  project never opens a microphone.  Those saved on are turned off as
  the history's first step ("Monitor tracks off at start"), the project
  not marked changed: Ctrl+Z turns them back on, muted.  On or off is
  a change undone as any (`history.sync_engine` takes or lets go of the
  input), mute is not.
- **Ctrl+Space** (`panic`, in `ModeManager._process_key` before any
  screen, so even while typing; `mixlab-ctl panic` too): a take under
  way ended and kept, the playback stopped, every monitor track off.
  They are muted first, and the history noted, so that Ctrl+Z brings
  them back on but silent, not howling again.

Not done: what an input's latency as measured adds beyond what PipeWire
reports may change with the cycles, and is kept for one size only (the
one it was measured at, 1024 frames usually).  Measured four times at
each: a Scarlett 2i2 through a loopback cable 15.2 ms at 1024 frames,
17.6 ms at 128 (each within 0.1 ms); a USB-C headphone adapter's earbud
by its microphone 19.7 ms and 19.0 ms.  So a take recorded while
monitoring may land a few ms off (the Scarlett's 2.4 ms late), as much
as the devices wander between openings anyway.  Keeping the latencies
and lags per cycle size, both measured at once, would fix it.

Not yet: the whole engine runs in the small cycles while monitoring,
the project's tracks too.  The plan was two parts: the nodes fed only
by files computed ahead as before, in the mixer's blocks, into a buffer
the output reads from; the live part (the live track's chain and every
node downstream of it, up to the outputs) computed at the last moment
in the small cycles, its inputs from the ahead part taken from that
buffer at the frame output.  That keeps the heavy work in large blocks:
worth doing if a Raspberry Pi cannot keep up with small cycles.  And
an effect that looks ahead (a limiter, a lookahead compressor) on the
monitored path adds its delay to what is heard: the details could say
which, to bypass them while recording.

## Two pairs of headphones: the cue mix

The person recorded needs a mix of their own: more of themselves, more
of the part they follow, less of the rest, maybe some reverb to sing
in.  With the routing design, that is a bus:

- a **cue bus** whose output is a device output: another pair of
  channels of the interface (the usual case: one clock), or another
  device (resampled);
- fed by **sends**: on the tracks they want to hear (before the tracks'
  volume, so that the operator's moves do not change their mix), and on
  the recording track for their own voice;
- with its own effects and volume.  It is in the live part (it is fed
  by the live input): its effects should not look ahead.

Mute and solo, by the routing rules: mute silences a track on every path
(the cue mix too); solo gates only the feeds into the master mix, so the
operator soloing a track does not change what the person recorded hears.

## Interface

- `:input`: choose the input device, as `:output` does.
- A monitor track's details: its Input (Enter chooses another), its
  Monitor line (on, and how late the input is heard; or off).  A
  monitor track on is a track armed: Shift+M arms, Shift+R records;
  Space stops, as it stops playback.  With several inputs, several
  could be on, Shift+R recording each into a take of its own: the keys
  stay.
- The status line while recording: the time recorded, the input's
  peak, clips counted, frames lost if any.
- The remote control can read all this, and stop everything
  (`panic`), but does not record: recording is the user's act.

## File format

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) describes the file as it is
now. This is the plan: a track gains its input (device and channels) and its list of takes
(files).  Its `file` stays the take it plays.  A project without these
loads as today.

## Steps

Each step ships with its tests, the earlier ones still passing:

1. Input, arming, the level meter; recording from the position to a
   take, placed in time; monitoring directly on the interface only.
   Tests 1 to 4 below.
2. Takes and punch in/out with markers and a scene (see Punch in/out).
   Test 5.
3. Monitoring through MixLab: the ahead and live parts, small cycles.
   Test 6.
4. The cue mix, once buses, sends and device outputs exist (routing).
   Test 7.

## Tests

The fake device of `tests/device.rs` (a private PipeWire and a fake
ALSA device whose pointer moves at exactly the sample rate) gains a
capture side that loops what it plays back into its input, after a
delay it chooses.

1. **A take lands on its frame.**  Record a time-coded track played
   through the loopback (delays of 0, 1 and 3 periods, declared latency
   offsets or not): the take, compared with the track it recorded,
   is the same frames at the same positions (a null test: the
   difference is zero, the 24-bit rounding aside).  After a seek, from
   a pre-roll, starting stopped or playing.
2. **Nothing is lost.**  An hour recorded at full speed (the fake
   device runs faster than real time where it can): every frame in the
   file, none twice.  A slow writer (made slow on purpose) loses frames
   only when its buffer is full, counted exactly, playback untouched.
3. **A crash keeps the take.**  The writer killed mid-take: the file
   reads back up to the last header update, and is offered at the next
   start.  A full disk (a small tmpfs): the take stops, what was written
   readable.
4. **Two clocks.**  Capture from a second fake device running 0.1%
   fast: the take is as long as the time played, placed as in test 1
   within a frame.
5. **Punch in/out.**  After the setup, the old track is silent between
   the in and out markers and the latest take heard there, crossfading
   by the scene's ramps, exactly; the key again starts a new pass from
   the pre-roll, the previous one kept; Ctrl+Z drops a pass and the
   scene goes back to the take before; the setup cancelled leaves no
   marker behind.
6. **Monitoring.**  The delay from the fake input to the fake output,
   through the live part, is what the track's details say, within a
   frame, and stays so with a heavy ahead part (tracks with long
   plugin latencies).  The ahead part's frames meet the live part's on
   the same frame as without monitoring (a null test of the backing).
7. **Cue mix.**  The cue output holds what its sends give it, at their
   levels, on the same frames as the master mix's; soloing on the master
   mix does not change it.
