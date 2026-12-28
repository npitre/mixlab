# Recording: takes and monitoring

How MixLab records an input while the project plays (a part redone, a
voice added, a voice-over), and lets the person recorded hear
themselves.  The engine's part is in `mixengine/src/record.rs`.
MixLab's is in `mixlab/interface.py` (`record_toggle`,
`finish_take`, `monitor_toggle`) and `mixlab/engine.py`
(`start_recording`, `set_monitor`, `measure_input_offset`).  Recording a
passage again is in `mixlab/punch.py`.  Two inputs at once are not built:
see Later.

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
- **Record a passage again**: Shift+P (see Punch in and out).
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

### Punch in and out

A passage of a track recorded again, in place, pass after pass
(`mixlab/punch.py`):

1. A marker where the passage starts and one where it ends, as for
   `:comp`.
2. The track selected, at the first marker, Shift+P.  The passage is the
   one `:comp` would take: from the marker reached to the next.  The
   playback goes back 4 seconds (or to the project's start) and records
   from there.
3. The old sound is heard up to the first marker, silence to the second,
   then the old sound again.
4. Recording goes on until Space or Shift+R: nothing stops by itself.
5. The take is then in place: a piece from the first marker to the
   second, joined at both ends by the crossfades of `:comp`.  No track is
   added.  The position goes back to the first marker: Space plays the
   result, and Shift+P does another pass over the same passage, however far
   the listening went, past other markers too (`_again_there`).  A
   seek to another marker or past its end, or another track selected,
   leaves it: the passage is then the one reached, as in step 2.

Then:

- **Recorded past the end marker, and worth keeping**: the piece's
  fade-out and the old sound's fade-in, at the second marker, are a join
  like any.  `:tune-join`, on the piece after it, moves both later; the
  take's file holds all that was recorded.  The same goes for the start.
- **Shift+P during a pass** drops the pass and starts it over at once,
  over the same passage.
- **Ctrl+Z** puts back what the passage played before the pass, and takes
  the pass off the track's list of takes: one step.
- **Every pass stays**, dropped or not, a file in `takes/`.  Those neither
  dropped nor undone are in the track's list of takes too.  `:comp` lists
  them first, each with the time it was recorded, and the track's old
  sound last, so that it can be put back too.

Stopped before the second marker, the take is joined to the old sound
where it stops.  Stopped before the first, nothing is put in place.

How it is made:

- During the pass, the track is silent over the passage in the engine
  only (`set_punch`): the envelope of its volume goes down to -200 dB
  there, over the length of the crossfades to come.  The project does not
  change, so its screens show the volume it has, a pass dropped leaves
  nothing to put back, and a crash recovers the take as a track of its
  own, as any.  The volume is the first of the track's effects, so a
  reverb rings on into the passage.  The volumes of its pieces there go
  down too: one may have a send of its own.
- The solo of a piece of the track is turned off as the pass starts (the
  pass may take that piece out), and so is a probe on a piece or before the
  track's volume, where the old sound would be heard.  The status line
  says so.  Any other solo or probe stays.
- After it, `pieces.comp` puts the take in place, at its measured offset
  (a file track becomes pieces).
- The take plays through the track's own effects, being a piece of it.
  To be heard with effects while recorded, a monitor track is used, as
  for any take.

Refused, saying why: on the master mix, a plain bus or a monitor track,
without a marker after the one reached, and at a marker inside a long
fade, as `:comp` is.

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
  with the stretch of playback it is in, whose number changes at each jump
  (`Run::leg` in `heard.rs`).  A block of the input in the same stretch, but
  more than 32 frames off where the take is, is a dropout (more at higher
  rates and in longer blocks: `tolerance`).  Within 32 frames, it is the
  rounding of times, or their slow slide just after the devices were opened
  (see Clocks), and the sound is left as it is.  The take reports each
  dropout, where and how long (`Take.pauses`); MixLab logs it as a warning
  and says it on the status line.
- A stop looks like a pause to the writer: MixLab ends the take when the
  playback stops.
- A frame's place gets an offset as well, for what the input's latency as
  reported leaves out (`Engine::set_input_offset`, see below).
- A take begins with the first block placed while playing forward at speed 1.
  It ends when `Engine::stop_recording` is called, or by itself when the
  playback jumps, goes backward or changes speed.
- The position heard is shared by the sessions (`Engine::heard`): a rebuild
  does not leave the input placing by an old one.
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
- **Why wait**: two devices with clocks of their own (a USB microphone, USB
  speakers) drift when just opened.  PipeWire brings the one following the
  other's clock to its buffer's target by bending its rate, unseen in the
  latencies it reports, for about 10 s.  It then lands some ms apart from one
  opening to the next, and wanders by a ms or so over minutes.  A take moves
  as much, so such a pair is known to a ms or two, whatever is measured.
- **The input is opened first**, the output joining it.  The order matters:
  USB speakers opened before a USB microphone play later than when they join
  it already running, and nothing reported tells the two apart.  A take does
  the same: when it opens the input with the playback stopped, the outputs
  are opened anew after it (`MixEngineController._take_input`).  While
  playing, they are left as they are, not cut; nor are they opened anew for
  an input on its own clock (see Clocks).  The measurement takes the input
  on its own clock when a take would.
- **The outputs' latency is waited for.**  Over the first cycles of an
  output just opened, the device's buffer fills and the latency PipeWire
  reports grows, so what is heard slips later.  A take begun meanwhile would
  lose those frames at its start.  So the take plays once the latency has
  held for 80 ms, or after 0.6 s at most (`_await_output_latency`), whatever
  opened the outputs: the take's input, a monitor track, the project.
- **What a take moves by** (`take_offset`): the difference measured, plus
  the lag of the output the noise was played by, minus the lag of the
  device the master mix plays to, the one the performer hears (see
  [DEVICES_DESIGN.md](DEVICES_DESIGN.md)).  A take of what an output plays
  (its monitor) moves by the difference alone, since nobody performs to
  it.

## Writing safely

- The input is a PipeWire capture stream in the engine's group
  (`Output::start_capture`; or a synthetic one, `Engine::push_input`, for
  tests).  It measures its level and, while armed, hands what it gets to a
  writer thread; it never touches the disk.
- They go through a lock-free queue of blocks allocated up front, each placed.
  It holds about 5 s of input at any rate: 256 blocks at 48 kHz, and more
  above, as the cycles are counted in frames.  A full queue (the disk too
  slow) loses frames, counted and said on the status line, never a glitch in
  playback; silence takes their place in the take.
- The take is mono when the input has one channel, stereo otherwise.  A mono
  take keeps the first of the two channels that PipeWire gives.
- The take is a FLAC file at the project's rate, 24 bits (what interfaces'
  converters give, even those that send 32-bit samples), at libFLAC's
  fastest level: less than half a WAV's size, for next to no processor
  time.  (The engine can still write a take as WAV, its header's sizes
  brought up to date every second: the lag measurement does.  It ends at 4
  GB, the most its header can state.)
- A take from a 16-bit device costs about what a 16-bit file would, so there
  is no need to write 16 bits for one.  PipeWire converts 16-bit samples to
  float by dividing by 32768 (`S16_SCALE`).  The engine turns floats into 24
  bits by multiplying by 2^23 and rounding, so each sample comes out as the
  device's value times 256, its low 8 bits zero.  FLAC finds such "wasted
  bits" in each block and leaves them out of the encoding.  Anything that
  changes the samples on the way fills those bits with what it computed,
  which FLAC then keeps: a PipeWire source volume below 100%, resampling, or
  channels mixed together.  Writing 16 bits up front would lose that, and a
  WAV take would not drop the empty bits.
- What is written is handed to the kernel every second, so that the file is
  whole if MixLab crashes.  A thread of the take's own brings it to the disk,
  against a power cut (see [The writer's threads](#the-writers-threads)).
- libFLAC writes the length (and MD5) in the header only when the take
  ends.  After a crash, a power cut or a full disk, the length is 0.  Each
  frame carries its position and checksums, so the engine reads such a file
  up to its last whole frame (found from the end of the file, see
  [STREAMING_DESIGN.md](STREAMING_DESIGN.md), FLAC), as libFLAC's own tools
  and ffmpeg do.  libsndfile gives no length for such a file; it stops at
  the frame cut short, with an error, after delivering the rest.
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
  was written (so does the flush each second failing).  `Take.error` says
  why.  MixLab says at once where the take stops and why, without waiting for
  the person recording to stop.

### The writer's threads

The writer, `mixengine-takes`, sleeps until there is something to do:

- The input's side wakes it once it has queued 1024 frames, about 21 ms at
  48 kHz, however short the input's cycles are.  Waking it from the real-time
  thread is an unpark: no lock, and a futex wake only when the writer is
  asleep.
- A start or stop of a take wakes it too, and during a take it also wakes once
  a second to bring the file up to date.
- While the input is open without a take, as when monitoring, the input's side
  queues nothing and the writer doesn't wake at all.

The writer never waits for the disk.  That is the job of another thread,
`mixengine-sync`, one per take, which calls fdatasync, sleeps a second, and
starts over.  When the take ends, the writer flags it and wakes it from its
sleep without waiting for it: it calls fdatasync one last time, over the whole
take, and ends.  A disk slow to sync only spaces the syncs out.

An fdatasync waits for everything the system has to write: on an SD card,
that can be over 10 s.  If the writer waited for it, the queue would fill up
and lose input, and stopping the take would have to wait too.

## Clocks

An interface that MixLab both records from and plays to has one clock:
no drift.  From another device, the clocks drift apart; PipeWire
resamples one stream to follow the graph's driver.  The take is placed
by time as above either way.

PipeWire does not see that two streams share a clock.  Run by one driver
(the engine's streams are in one `node.group`), it resamples one of them to
follow the other all the same.  When the devices have just been opened, it
takes several seconds to settle, and what is recorded slides meanwhile, by
up to 15 ms against what was played.  So:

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

A take of a few seconds only, ended before the times have settled, may be 2
or 3 ms late, steadily.  A take from a monitor track, whose input is in the
group, may be 1 to 2 ms off.

## Monitoring: hearing oneself through MixLab

A monitor track (`Track.input`, `is_monitor`) is a track whose source is
an input instead of a file: in the engine a live track (see
[Live tracks](#live-tracks)), what the input gets read as it comes,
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
- **Small cycles**: while one is on, the engine's streams ask PipeWire for
  128-frame cycles (`set_stream_frames`, `MONITOR_FRAMES`), started anew
  with it, the input first and the outputs joining it (see Where a take goes
  in time); 1024 again once none is.  How late the input is heard
  (`monitor_latency`): the input's and the master mix's device's latencies
  as reported, the live tracks' delay (a cycle and 128 frames), and what the
  input's measured latency adds beyond what is reported.  With USB devices,
  most of it is their own, some tens of ms, whatever the cycles.  An
  interface's direct monitoring remains the way to hear oneself without
  delay, dry.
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

### Live tracks

A live track (`TrackSpec::live`, `live` in Python's set_tracks) plays what the
input gets as it gets it, instead of a file, through its effects to where it
goes, as any track: its sends, a bus, a device of its own.

- **Its source has no frames** (`source::LiveSource`, two channels: it adds
  nothing to the project's length).
- **Its sound** comes through a feed (`Engine::live`, the outputs' kind: see
  [DEVICES_DESIGN.md](DEVICES_DESIGN.md), Feeds), which the capture stream
  writes, marked with its cycles' times.  The mixer reads it once a block
  (`Mixer::read_live`), behind by the longer of the capture's cycles and a
  block, and 128 frames.  The live tracks share those frames.
- **Never ahead:** a live track gets those frames in place of its own, read as
  they come.  Its chain's latency is not made up for: it is heard that much
  later.  What it sends or moves never delays it further: an envelope send's
  Ahead, or the latency of a bus it sends to, makes what it moves or sends
  late instead.  The same goes for the buses it goes through
  (`Routing::with_live`).
- **Only as it is played:** forward at speed 1, and stopped
  (`Mixer::block_live`: the live tracks mixed alone, the others silent, through
  the buses and the mix track's effects to the outputs, the position still).
  Backward, through the stretcher, in a rendering ahead or an export, the live
  tracks are silent.
- **The output cache** is neither written nor played from with a live track on:
  what the input got is not the project's, and is never played back.

### What monitoring leaves to improve

- **The measured latency is kept for one cycle size**, the one it was
  measured at, 1024 frames usually.  What an input's latency adds beyond
  what PipeWire reports may change with the cycles.  So a take recorded while
  monitoring may land a few ms off, as much as devices with clocks of their
  own wander between openings anyway.  Keeping the latencies and lags per
  cycle size, both measured at once, would fix it.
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

Two devices play at different moments: their lags, measured once, and where
each lands at each start, which the engine follows, line them up
([DEVICES_DESIGN.md](DEVICES_DESIGN.md)).  An input opened with the playback
stopped has the outputs opened anew, and they may take several seconds to
line up again.

## File format

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) says how a project file holds the
takes (`takes`, under File tracks) and the monitor tracks.  The input
chosen and the latencies measured are this machine's: they are in
`~/.config/mixlab/inputs.yaml`, not in the project.

## Later

- **Several inputs at once**: one monitor track on for each, Shift+R
  recording each into a take of its own.  The keys stay the same.

## Tests

None needs a microphone: the input is synthetic, given its frames by the
test (`Engine::push_input`).

- `mixengine/tests/record.rs`: the output is fed back into the input as it
  is heard, and the take must hold the frames of the project at the
  positions it is placed at, every one of them.  That is checked with other
  cycles than the output's, after a seek, with a measured latency, and
  through each kind of dropout.  Also: jumps, the end of the project, a file
  read while it is written, a write that fails, and the writer's threads
  asleep when they should be.  Each was checked to fail with the placement
  one frame off, or the offset ignored.
- `mixengine/tests/live.rs`: monitor tracks in the engine.  Stopped, the
  synthetic input comes out frame for frame; muted, nothing; playing, what
  comes out is the project as without the live track plus the input.  Played
  forward with the input heard, then backward, past the turn it is the same as
  with an input that got nothing.  Also at another speed.
- `tests/test_record.py`, `tests/test_monitor.py`: MixLab's side, the
  tracks made, the "rec" row, undo, saving and loading, Ctrl+Space, and
  the latency found in a recording.
- `tests/test_punch.py`: a passage recorded again, what is silent
  meanwhile, passes dropped or stopped early.
- `tests/test_recovery.py`: a take cut short by a crash.

Not tested automatically: real devices and their clocks (measured by hand),
very long takes, and a disk too slow to keep up.
