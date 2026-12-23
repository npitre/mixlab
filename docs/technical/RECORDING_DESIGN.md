# Recording: takes and monitoring

How MixLab records an input while the project plays (a part redone, a
voice added, a voice-over), and lets the person recorded hear
themselves.  The engine's part is in `mixengine/src/record.rs`, and
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) (Recording, Live tracks) goes into
its details.  MixLab's is in `mixlab/interface.py` (`record_toggle`,
`finish_take`, `monitor_toggle`) and `mixlab/engine.py`
(`start_recording`, `set_monitor`, `measure_input_offset`).  Punch in and
out, and two inputs at once, are not built: see Later.

## What the user does

- **Choose the input**, in the Devices view or with `:input`.  It is kept
  for every project on this machine.  Without a choice, it is the
  system's default input.
- **Record**: Shift+R records from the position, the project playing
  along, and Shift+R again or Space stops.  Nothing is armed beforehand.
  The header says RECORDING.  The status line gives the time recorded and
  the input's level, then the frames clipped and the frames lost, if any.
- **Each take is a new track**, playing a new file in `takes/` beside the
  project.  The track it was made from is left as it is, and no file is
  ever overwritten.  Ctrl+Z removes the take's track; its file stays on
  the disk.
- **Choose between takes** by muting the others or deleting them, or play
  a passage from one with `:comp` (see
  [PIECES_DESIGN.md](PIECES_DESIGN.md)).
- **Listen while recording**: Shift+M makes a monitor track, the input
  heard through MixLab.  An interface's own direct monitoring works too,
  without one.
- **Two pairs of headphones**: the operator hears the master mix, and the
  person recorded hears a *cue mix* of their own (see below).

The remote control can read all this, and stop everything (`panic`), but
has no command to record: recording is the user's act.

A take is placed only while the project plays forward at normal speed.
Shift+R while playing backward, at another speed or repeating a passage
leaves those first (`_play_plainly`): the take starts from the position
reached, and the status line says what changed for its first 5 seconds.

During a take, only the keys that leave the playback alone work
(`ModeManager.RECORDING_KEYS`): those that stop it (Shift+R, Space,
Ctrl+Space), `?`, those that go through the screens and their lines,
volume, pan, mute, and the new marker key.  Any other key is refused, said
on the status line, the project untouched:

- a seek, a repeat, another speed or playing backward would end the take;
- so would anything that gives the engine its tracks again: adding,
  moving, cutting or deleting one, or undoing that;
- a solo or the probe would change what is played along with.  The probe,
  if it is on, stays where it is while the selection moves.

Up/Down go to what they select in the markers and in a track's pieces, so
they are refused there (`Mode.moves_playback`).  A take is not started
while a value is being adjusted, text typed or a point tuned by ear, as
the keys that finish it would then be refused.  The remote control is
refused too, but for reading and for `panic`.

## A take and its track

- **The file is the input as it came**, dry.  The effects are the
  track's, applied when it plays.
- **It has the input's channels**: mono if the input has one, else stereo
  (`input_channels`, from what PipeWire says).  PipeWire gives the engine
  two channels whatever the input has: one channel comes on both, so a
  mono take keeps the first, and more than two are mixed down to two.
  An interface whose inputs PipeWire lists one by one gives mono takes.
  To keep one side of a stereo input, Stereo to mono on the take, or on
  the monitor track, chooses it (its left and right percentages): the
  file keeps both.
- **Its name and place** are decided as it starts (`take_plan`,
  `take_after`): "<name> take <n>", or "Take <n>" from the Master, after
  the track it is recorded from or the last of its series.  The tracks
  view shows it there at once, in a "rec" row whose meter is the input's.
  The selection starts on that row (a braille display shows it) and
  Up/Down go through it.
- **Its effects and output** are given as it ends (`take_track`): those
  of the track selected then, which the selection may have moved to
  meanwhile, with their values, automations, stretch and scene values.
  If the selection is still on the "rec" row, they are those of the track
  recorded from.  From the Master, it gets the built-in effects only.
  The fades are left out: at their own times, they would silence a take
  made elsewhere.  A device or a stem takes one source, so a take of a
  track going to one goes to the master mix.
- **From a piece**, all of this is that of the track the piece belongs
  to.  A track made of pieces is recorded from as any track.  A plain bus
  is refused.
- **Its `takes` list** keeps the file and where it was recorded, so that
  `:comp` plays it at the right time.

A monitor track is made from a track in the same way.

## Where a take goes in time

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
  pause, a seek), each piece placed by its own first frame's time.  The
  input's sound comes late, by its latency, so what was heard up to
  200 ms before is known too.
- A jump (a seek, a repeated passage starting over) ends the take, as
  a take is one stretch of time.  The interface allows none during a
  take, but one made just before it (a seek, a repeat left) is only heard
  after the output's latency.  So a jump in the take's first half second
  makes it start over from there (`SETTLING` in `record.rs`).
- A dropout does not: the take goes on, every frame where it was played
  but for those of the dropout.  There are three kinds:
  - the mixer starves for decoded audio, and the playback pauses where it
    is: what the input gets meanwhile, which heard none of the project,
    is left out;
  - the output is interrupted (an underrun): what is heard goes on from
    where it was, later than thought.  What the input got meanwhile is in
    the take already, so as much of what comes next is left out;
  - frames of the input are lost (the disk too slow, the input
    interrupted): silence takes their place.

  A jump is told from a dropout by the mixer: what is heard is published
  with the stretch of playback it is in, whose number changes at each
  jump (`Run::leg` in `heard.rs`).  A block of the input in the same
  stretch, but more than 32 frames off where the take is, is a dropout
  (more at higher rates and in longer blocks: `tolerance`).
  Within 32 frames, it is the rounding of times, or their slow slide
  just after the devices were opened (see Clocks), and the sound is left
  as it is.
  The take reports each dropout, where and how long; MixLab logs it as a
  warning and says it on the status line.
- A stop looks like a pause to the writer: MixLab ends the take when the
  playback stops.
- The end of the project does not stop a take: while one is being
  recorded, playing goes on past the end, in silence, until stopped
  (Command::PastEnd: a take longer than the tracks; a project with no
  tracks yet, the take its first, the engine made for it, a new project
  at 48 kHz).  Shift+R at the end records from there.

### Measuring what PipeWire does not see

A converter's delay inside the interface is in no latency PipeWire
reports.  It is measured once per input, with a loopback cable, or an
earbud or a speaker held next to the microphone: `:measure-latency`, or
Latency in the input's details.

- **How**: MixLab plays noise and finds it in the input, a second at a
  time.  It is found where the correlation peaks, of either polarity,
  at least twice above every other shift: an acoustic loop comes back
  colored and noisy, and a room adds its echo.
- **Until when**: five seconds in a row must find it within 24 frames
  (0.5 ms), in 40 s at most.  The status line gives the seconds and what
  each found.  If the first 15 never find it, it is tried once more,
  10 dB louder.  The output is given 1.5 s to wake first.
- **Why wait**: two devices with clocks of their own (a USB microphone,
  USB speakers) drift when just opened.  PipeWire brings the one
  following the other's clock to its buffer's target by bending its
  rate, unseen in the latencies it reports.  Measured, for about 10 s
  the noise came back up to 40 frames a second later or sooner.  Then it
  landed, 4 ms apart from one opening to the next, and wandered by a ms
  or so over minutes.  A take moves as much, so such a pair is known to a
  ms or two, whatever is measured.
- **The input is opened first**, the output joining it.  The order
  matters: USB speakers opened before a USB microphone played 28 ms later
  than when they joined it already running (53 ms against 25), and
  nothing reported tells the two apart.  A take does the same: when it
  opens the input with the playback stopped, the outputs are opened anew
  after it (`MixEngineController._take_input`).  While playing, they are
  left as they are, not cut; nor are they opened anew for an input on its
  own clock (see Clocks).  The measurement takes the input on its own
  clock when a take would.
- **The outputs' latency is waited for.**  Over the first cycles of an
  output just opened, the device's buffer fills and the latency PipeWire
  reports grows, so what is heard slips later (1095, 2119, then 2631
  frames on a USB interface).  A take begun meanwhile would lose those
  frames at its start.  So the take plays once the latency has held for
  80 ms, or after 0.6 s at most (`_await_output_latency`), whatever
  opened the outputs: the take's input, a monitor track, the project.
- **What a take moves by** (`take_offset`): the difference measured, plus
  the lag of the output the noise was played by, minus the lag of the
  device the master mix plays to, the one the performer hears (see
  [DEVICES_DESIGN.md](DEVICES_DESIGN.md)).  A take of what an output plays
  (its monitor) moves by the difference alone, since nobody performs to
  it.

## Writing safely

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

## Clocks

An interface that MixLab both records from and plays to has one clock:
no drift.  From another device, the clocks drift apart; PipeWire
resamples one stream to follow the graph's driver.  The take is placed
by time as above either way.

PipeWire does not see that two streams share a clock.  Run by one driver
(the engine's streams are in one `node.group`), it resamples one of them
to follow the other all the same.  When the devices have just been
opened, it takes about 6 s to settle, and what is recorded slides
meanwhile: by up to 15 ms against what was played, on a Scarlett 2i2 and
on a headphone adapter.  `pw-play` and `pw-record` slide as much when
given one group, and not at all without.  So:

- **On one card, the input is on its own** (`one_clock`, `_apart`,
  `Engine::start_input_apart`): when the input and every output playing
  are on the same ALSA card, the input's stream is not in the group.
  Nothing is resampled, and the outputs need not be opened anew.  HDMI is
  left out, as its clock is the screen's.
- **Otherwise it is in the group:** with an output on another card, the
  clocks do differ; and a monitor track reads the input in the outputs'
  cycles.  A take started within a few seconds of that slides as above.
- **The times slide too, at first.**  Each device's time, as PipeWire
  reports it, settles over the same few seconds, while the sound itself
  is steady.  The writer follows a slow slide (up to 32 frames from one
  block to the next, or as much more as the last one slid, 64 at most;
  twice that at 96 kHz or in blocks of 2048 frames, and so on)
  without touching the sound, and the take is placed by the last times,
  the settled ones (`Take::shift`).  This may put its first frames before
  the project's start: its offset is then negative.  A sudden step is
  still a dropout.

Checked on a Raspberry Pi 5 with the two devices above, each recording
what it plays, the first take of a new session: takes of 8 s landed
within 10 frames of where they were played, from end to end.  Takes of
2.5 s, ended before the times had settled, were 2.4 ms late, steadily.
A take from a monitor track, whose input is in the group, may be 1 to
2 ms off.

## Monitoring: hearing oneself through MixLab

A monitor track (`Track.input`, `is_monitor`) is a track whose source is
an input instead of a file: in the engine a live track
(ENGINE_DESIGN.md, Live tracks), what the input gets read as it comes,
through the track's chain, sends and output like any track's.  So the
person recorded hears themselves through the effects their take will
have, in the master mix or a cue mix, and the probe on its first effect
is the input as it comes in.

- **Made from a track**: Shift+M on a track makes a monitor track from
  it (`monitor_toggle`, through `take_track`: its effects and their
  values, its output; on the Master's row the built-in effects only),
  after it or its series of takes, "<name> monitor", on, the input
  chosen (`ctl.input`, else the default one) taken.  On a monitor track,
  Shift+M turns it on or off (`switch_monitor`, `set_monitor`).
- **On, muted, off**: on, it is a live track in the engine and its
  input is taken; muted, the same, not heard (its
  details say that the input stays open); off, it is not in the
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
- **Saved, loaded muted**: saved with its input and state ("input",
  "monitor: on/off", no file).  One saved on is on again when the project
  opens, its input taken, but muted, so that opening a project never
  plays an input back; its input not there, it stays off, said.  The mute
  is the history's first step ("Vocals monitor muted at start"), the
  project not marked changed: Ctrl+Z unmutes it (nothing to undo if it
  was saved muted).  One saved off loads as saved.  A monitor track that
  recovering unsaved changes turns on is muted too.  On or off is a
  change undone as any (`history.sync_engine` takes or lets go of the
  input); a mute is not, that first step excepted (`Step.mutes`).
- **Ctrl+Space** (`panic`, in `ModeManager._process_key` before any
  screen, so even while typing in a text field; `mixlab-ctl panic` too):
  a take under way ended and kept, the playback stopped, every monitor
  track off, as Shift+M does.  Their mutes are left alone; Ctrl+Z turns
  them back on as they were.
- **When it is heard**: while playing forward at normal speed, and while
  stopped.  Playing backward or at another speed, it is silent, and the
  status line says so.  It is never in an export.

### What monitoring leaves to improve

- **The measured latency is kept for one cycle size**, the one it was
  measured at, 1024 frames usually.  What an input's latency adds beyond
  what PipeWire reports may change with the cycles.  Measured four times
  at each: a Scarlett 2i2 through a loopback cable 15.2 ms at 1024
  frames, 17.6 ms at 128 (each within 0.1 ms); a USB-C headphone
  adapter's earbud by its microphone 19.7 ms and 19.0 ms.  So a take
  recorded while monitoring may land a few ms off (the Scarlett's 2.4 ms
  late), as much as devices with clocks of their own wander between
  openings anyway.  Keeping the latencies and lags per cycle size, both
  measured at once, would fix it.
- **The whole engine runs in the small cycles** while monitoring, the
  project's tracks too.  They could be split in two.  The nodes fed only
  by files would be computed ahead, in large blocks, into a buffer.  The
  live track and every node after it would be computed at the last
  moment, taking the rest from that buffer at the frame output.  It is
  worth doing if a Raspberry Pi 5 cannot keep up with small cycles.
- **An effect that looks ahead** (a limiter, some compressors) on the
  monitored path adds its delay to what is heard.  It is not in the
  latency the details show, which could name it, to bypass it while
  recording.

## Two pairs of headphones: the cue mix

The person recorded needs a mix of their own: more of themselves, more
of the part they follow, less of the rest, maybe some reverb to sing in.
It needs nothing of its own, only what [ROUTING_DESIGN.md](ROUTING_DESIGN.md)
describes:

- a **cue bus**, whose output is their headphones' device.  An output is
  a whole device, so the second pair of outputs of one interface cannot
  be used for it (see Later there);
- fed by **sends**: on the tracks they want to hear, before those tracks'
  volumes so that the operator's moves do not change their mix, and on
  the monitor track for their own voice;
- with its own effects and volume.  Effects that look ahead would delay
  their own voice.

A muted track is silent on every path, so in the cue mix too.  A solo
changes only what goes into the master mix, so the operator soloing a
track changes nothing in the cue mix.

Two devices play at different moments: their lags, measured once, and
where each lands at each start, which the engine follows, line them up
([DEVICES_DESIGN.md](DEVICES_DESIGN.md)).  An input opened with the
playback stopped has the outputs opened anew, and they took up to 8 s to
line up again on a Raspberry Pi 5.

## File format

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) says how a project file holds the
takes (`takes`, under File tracks) and the monitor tracks.  The input
chosen and the latencies measured are this machine's: they are in
`~/.config/mixlab/inputs.yaml`, not in the project.

## Later

### Punch in and out with markers, a scene and takes

Redoing a passage of a track (a line sung wrong) takes several steps
today: seek before it, record a take, then play the passage from that
take with `:comp`, between two markers.  This plan makes it one key,
pass after pass, with what MixLab has: markers, the Amplitude effect,
stretches and scenes, and takes as tracks.  Nothing is joined into a
file: the old track is silenced over the passage and a take heard there
instead, the stretch's ramps the crossfades, all of it adjustable
afterwards.

What the user does:

1. Select the track to redo and turn on the punch setup mode (a key or
   `:punch`).  The status line says what it waits for: "Punch on
   Vocals: place the pre-roll marker".
2. Play, seek, pause as usual, and place three new markers with the
   new marker key, listening: the pre-roll (where each pass starts), the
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
the latest punch.  Comping (choosing a take per passage) does not need
this scene: it is built with pieces (`:comp`, `:comp-scene`; see
PIECES_DESIGN.md).

### Smaller things

- **Several inputs at once**: one monitor track on for each, Shift+R
  recording each into a take of its own.  The keys stay the same.

## Tests

None needs a microphone: the input is synthetic, given its frames by the
test (`Engine::push_input`).

- `mixengine/tests/record.rs`: the output is fed back into the input as
  it is heard, and the take must hold the frames of the project at the
  positions it is placed at, every one of them.  That is checked with
  other cycles than the output's, after a seek, with a measured latency,
  and through each kind of dropout.  Also: jumps, the end of the project, a file read
  while it is written, a write that fails, and the writer's threads
  asleep when they should be.
- `mixengine/tests/live.rs`: monitor tracks in the engine, stopped,
  playing, muted, backward and at another speed.
- `tests/test_record.py`, `tests/test_monitor.py`: MixLab's side, the
  tracks made, the "rec" row, undo, saving and loading, Ctrl+Space, and
  the latency found in a recording.
- `tests/test_recovery.py`: a take cut short by a crash.

Not tested automatically: real devices and their clocks (measured by
hand, with the results above), very long takes, and a disk too slow to
keep up.
