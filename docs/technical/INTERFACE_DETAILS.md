# MixLab in detail

The exact rules behind what [the manual](../manual/README.md) describes: where the
cursor goes, what is heard when, how values step.  Not needed to use
MixLab; useful to know precisely what it does, and for whoever changes
it.

## The cursor

The cursor follows what changed, so that a braille display shows it:

- When the selection moves (another row, another screen, or the marker
  reached while playing), the cursor is on it.
- Else, whenever the status line is updated ("Speed 1.19x", "No marker on
  key 1", "End of project reached"), the cursor goes to its start, until
  the next key that changes neither, which brings it back to the
  selection.
- A key that only repeats the message the cursor is on ("Already at
  top", Up pressed again) brings it back to the selection too.
- While a project loads, it is at the start of the "Loading project"
  line.
- Space and seeking (the six-key block) leave it where it is (spoken,
  and the header shows it), and so does a change the selected track's
  row shows (its volume, pan, mute or solo in the tracks view).

## On 80 columns

In the tracks view, a row that is too long is cut at the edge of the
terminal, so the rows are made to fit 80 columns, a console's width.  The
lists of markers, scenes and pieces, and the lists to choose from,
continue a long row on the next line.

- A name or a path too long for its column loses its middle, not its
  end, which often tells it from the others ("audio/…k3.wav").
- In the tracks view, what follows the meters (where a track goes, what
  the limiter does) comes first: the names' column narrows to the
  longest name, then the meters get shorter, then they leave, the level
  in dB staying.  A wider terminal has them whole.
- The header shortens the project's name, then the marker's, so that
  `[MODIFIED]` and the new errors stay in sight.
- A marker's stretches and a scene's uses, however many, go on below.
- A long message on the status line takes two or three rows, the screen
  above giving them until the next message; the cursor goes to its start,
  as for a short one.  Longer still, it loses its middle: its end is often
  what must be read ("Press d again to confirm").

## Warnings and errors

A warning or an error logged is said on the status line as it comes
("Warning: ..."), the cursor going there as for any update.  A problem
that goes on (a plugin's invalid samples, dropouts) is said the first
time so, then summed every 10 s at most: those summaries are said on
the status line quietly, the cursor staying where the user works.  Until
`:log` shows it, it stays counted in the header, after the project's
name ("[1 new error, 2 new warnings]"), and at the end of the status
line whatever it says, when there is room for it ("(2 new warnings,
:log to read)").  `:log` opens on the first of them; what it shows is
read.

## The position heard

The current position is the one heard, not the one being computed: the
sound takes a moment to reach the speakers (the audio server's buffers,
the limiter, the speed change), and MixLab takes that into account.  A
new marker goes where the sound was when the key was pressed, and
pausing with Space stops there: playing again starts from that point.

A seek takes a moment to land: the old position plays on meanwhile.
From storage slow to answer (a network file system), that moment is
longer than a key's autorepeat: a seek made while one is under way
waits for it to land, and only the last one waiting is made then.  A
seeking key held down (End, +8 s) so gives a moment of sound at each
landing, and the position said is the last one asked for, the keys
adding up as usual.  From a local disk, a seek lands between two
repeats: none waits.

## Mute and solo

Mute and solo are independent: soloing a muted track makes it heard
while it is soloed, and it is muted again as soon as the solo goes
elsewhere or is removed.  Mute is never changed by solo.  Soloing a
track or a bus gives its output alone to the master mix, the engine
processing everything else as usual (see ROUTING_DESIGN.md): a track
soloed is heard without the buses it goes to (dry), a bus with what
goes to it.  A muted bus silences what goes through it.  Muting a
soloed track (m) removes its solo first: it is then silent, and the
other tracks are heard.  Mutes are saved with the project; the solo
is not (it is for listening: a project always opens without one).  When a
track is soloed, the solo follows the selection.

The probe (`p`, docs/technical/ROUTING_DESIGN.md, Probe) plays the signal
at one point of a chain instead of the mix.  While it is on, after each
key the probe goes where the selection is (`MixLabInterface.probe_point`,
from the screen on top down): an effect's parameters, before that effect;
a track's effect list, before the effect selected, its details and its
Output line its output; the tracks view, the current track's output (the
Master row's: the mix as it is); any other screen, where it was.  It moves
only when that point changes, and the status line says so.  During a take
it stays where it is, and `p` and `s` are refused.  The controller keeps
it as (track, effect index), given anew to the engine whenever the tracks
or a chain change (the index clamped to the chain's end).  The probe and
the solo replace each other: `p` ends the solo, and `s` while probing ends
the probe and solos the current track.  Pressing the same key again then
gives the mix, not what was heard before.

## The master mix

Its volume and pan come last, after the effects added to it (as a
console's master fader comes after its inserts: a fade-out of the master
mix volume stays exactly as automated, even after a compressor), and the
master limiter after them.

Effects that look ahead (lookahead compressors or limiters: they delay
the sound by their lookahead and say so) can be added to any track, the
master mix too: their delay is compensated, so that the tracks stay
together, and what is heard, the position shown and the markers too.
The builtin Track limiter is the master limiter for any track.

The limiter's ceiling is a true peak: it looks between the samples too
(oversampling them), where an MP3 or AAC encoding or a player's converter
would otherwise go above it.  Its settings do not follow automation.
Whether it is on or not, nothing beyond full scale reaches the output or
an exported file: it is clipped there.  Only a 32-bit float WAV keeps what
is beyond full scale, which happens when the limiter is off.  The Master
row's meter shows the mix before the limiter, as the Master volume sets
it; the "limiting" figure is the largest gain reduction over the last
second, and "clipped" counts the frames clipped since playback last
started (kept once stopped).

## Tracks and effects

A mono track stays mono through its pan when the pan is centered and
not automated; an off-centre or automated pan makes it stereo.  So the
pan, which moves like the other effects (the volume alone stays first),
can follow the plugins that are mono, or that should see one channel:
a pitch corrector after the pan runs once per channel, each copy
following the pitch on its own.  A project loaded keeps its pan where
it is: a pan is added after the volume only when the track has none.

Moving a track in the list (Shift+Up/Down) takes it past the next track
shown, its pieces with it.  It changes the display and file order only,
not the sound.  Moving an effect in its chain changes the sound.

The installed plugins are scanned in the background when MixLab starts,
once the project is loaded (a few seconds).  `a` pressed before the scan
is done says so, and the list of effects opens by itself when it is, if
the same screen is still shown.

## Parameter steps

- on/off: Up sets on, Down sets off;
- choices (a reverb's room type, a filter's mode): Up/Down go to the
  next/previous choice;
- whole numbers: step by 1 (no finer step);
- values a plugin writes itself (CLAP plugins: "16.0 Hz", often a
  fraction of the range underneath): shown and typed as the plugin
  writes and reads them ("1 kHz"), stepped by 1% of the range;
- gains a plugin gives as factors (Linux Studio Plugins' equalizers
  and compressors: 1 for 0 dB): shown, typed and stepped in dB, by
  0.5 dB;
- frequencies, times and other parameters a plugin marks logarithmic:
  step by ratio, 100 steps across the range (1000 Hz -> 1072 Hz on a
  20 Hz-20 kHz range);
- a fade's time: shown and typed as a time (M:SS.mmm), stepped by
  10 ms; its length: by 1 ms, by 10 ms from 100 ms on;
- a fraction shown as a percentage (the Amplitude): typed as one too;
- others: 1% of the range, but never less than 0.01 nor more than 100;
  without a range, the step follows the size of the value.

Shift moves by ten steps, Ctrl by a tenth of a step. Shift+Ctrl+Up and
Shift+Ctrl+Down go to the maximum and the minimum. Ranges are the plugin's
hints only: typed values outside them are accepted.

A field that shows a value (this one, a time, a duration, a marker's
number) offers it: the first character typed replaces it, unless it is
edited first (Left, Right, Backspace).  A name offered is typed on.

## The current track

The keys available everywhere (`m`, `s`, `=`, `-`, Shift+A...) act on
the current track.  It is kept as the track itself, not as its number:
pieces added or removed before it, or an undo, leave it current.  If it
is gone, the next track shown takes its place.  A track's screen, the
list of its pieces and a bus's list of sources each make their track
the current one, so that these keys act on what is on the screen; back
in the tracks view from a track a folded bus holds, the current track
is the bus.

## Markers

Markers are always numbered in time order: adding, moving or deleting one
renumbers those after it, and loading a project numbers its markers so
(markers added by hand to the file may come in any order); saving writes
them in that order.  A project without quick keys gets 0 on the start.
Deleting a marker removes its automations and the stretches starting
there; those ending there end at the next marker.  Marker 0 is the start
of the project: it cannot be moved or deleted.  A marker with a default
name ("Marker 12") is renamed when its number changes.

## Repeat, loops and fine-tuning

Between passes of a repeated passage, the sound fades out and in
quickly (as a seek), without a click.  Repeating backward, a change to
the mix renders the passage again: a moment of silence.

Fine-tuning a marker plays a loop in which every pass sounds as that
part of the song played through, reverb tails and compressors included,
in either direction: MixLab computes the region (from a few seconds
before it) each time the loop starts or the mix changes, a fraction of
a second of silence.  The loop is seamless: the last 5 ms of the region
fade into what precedes its start, so the start follows on as in the
song.  Moving the loop or the marker, or changing the loop's length,
keeps its direction (forward or backward).  A track's offset is tuned by
ear in the same way.

## Playing backward

The mix cannot be computed backward (reverb tails...), so backward
playback replays what was heard while playing forward: the engine keeps
the last minutes played (about 11), and only those can be played
backward.  Any change to the mix (volume, pan, effects, mute...) forgets
what was played; while playing backward it goes forward again.

## Speed

The speeds, about 1.19 apart (four steps double the speed): 0.25x,
0.3x, 0.35x, 0.42x, 0.5x, 0.59x, 0.71x, 0.84x, 1x, 1.19x, 1.41x, 1.68x,
2x, 2.38x, 2.83x, 3.36x, 4x.  The pitch is kept (Rubber Band).

## Stretches

Stretches can overlap: the one starting later is above (at the same time, the
one at the later marker; from the same marker, the shorter one).  Two stretches setting the same value
and meeting at a marker crossfade: the first holds until the second is
fully in.  A stretch shorter than its entry ramp fades out from where it
got to.  The choice made with Shift+E holds while the position stays
within that stretch (or between the same markers).

## Linked parameters in the file

[PROJECT_FORMAT.md](PROJECT_FORMAT.md#linked-parameters) gives the
keys.

The file holds a group's values for its first member only.  When the
project loads, the other members get them again through the link's
formula.  A member whose values were clamped to its range no longer
matches that formula, so the file holds that member's own values.  Two
groups never merge, because merging would drop one group's values for
good.

## Undo

Undo restores the project in place: only what differs reaches the
engine, without a gap, and the screens stay where they are (one showing
something the undo removes closes), each effect and marker staying
itself, even among effects of the same name.  A state that cannot be
loaded leaves the project as it is ("Cannot undo").  Saving to another
folder makes the history's track paths follow, as the file's do.  How:
`mixlab/history.py`.

While a value is adjusted or typed, or a marker or an offset is tuned,
undo and redo ask to finish that first (Enter keeps it, ESC puts it
back).  They are refused during a take.  Solo, the position, the speed
and repeat are not steps of the history.

## The sample rate

The project's sample rate is the rate the mix runs and plays at.
Exports use it too, unless the export screen gives the file a rate of
its own.
The first file added to a new project sets it.  The Sample rate line of
the master mix's screen, above its effects, changes it, and so does `:sample-rate`: both
open the same list (`choose_sample_rate` in `mixlab/commands.py`).  The list offers the usual rates,
any rate a track file has, and a rate typed in, from 8000 to 384000 Hz.
Each row says how many track files are at that rate, and what PipeWire
does with the master mix at that rate (`devices.rate_note`).  MixLab
plays through a PipeWire stream, never to a device directly, so every
rate plays: PipeWire converts the stream to the rate the device runs at.
The note says "the X plays it as it is" when the device takes that rate,
as its EnumFormat says, and PipeWire may switch the hardware to it,
because its `clock.allowed-rates` includes it.  Otherwise the note says
"PipeWire converts it to N Hz for the X", N being the graph's
`clock.rate`.  The master mix's screen shows the note for the project's
rate under its Sample rate line, with what would let the device play
it as it is: "the X does not take R Hz", or "the X could play it as it
is if PipeWire's clock.allowed-rates included it".  MixLab only says
so, and never changes PipeWire's settings.

Choosing another rate makes the engine anew at it
(`MixEngineController.set_sample_rate`): new plugin instances, an empty
cache, new streams.  The position is kept, and playback goes on if it was
playing, after a short gap while the new engine starts.  Track files at
other rates are resampled by the engine.  Times in the project are in
seconds, so markers, offsets and automations stay where they were.  The
change is a step of the history.  When an undo or a redo brings another
rate back, the history makes the engine anew the same way
(`history.sync_engine`).  During a take, the keys and the remote requests
that could change the rate are refused, since a new engine would cut the
take, and so does `set_sample_rate` itself.  A monitor track on stays
heard: the new engine takes the input too.  If the new engine or its
output cannot start, the rate before is put back, with its engine.

## Crash recovery

A crash would lose the unsaved changes and the take being recorded, so
MixLab writes both to a recovery file (`mixlab/recovery.py`):

- When: 5 s after the last change, and at most 60 s after the first
  change not yet written, from a thread of its own (the screen never
  waits for it).  The thread runs only while something is waiting to be
  written.  A project opened and left unchanged gets none.
- What: the project as the history's current state holds it, the take
  under way (its file relative to the project, where it begins), the
  MixLab writing it (its pid), and when.
- Where: beside the project, hidden (`.song.mixlab.recover`).  For a
  project never saved, `untitled-PID.recover` in
  `$XDG_STATE_HOME/mixlab` (`~/.local/state/mixlab`).  The place is
  decided when the change is made.
- How: written whole to a temporary file, synced, then renamed over the
  last one, so a crash while writing leaves the one before.  The first
  write creates the file exclusively: of two MixLabs on one project,
  only the first writes there, and the other logs that its changes are
  not protected.
- Saving the project, or leaving MixLab (even without saving), deletes
  the file, and any recovered file this session took over.  A crash
  leaves it.

Opening a project that has one, written by a MixLab no longer running,
asks what to do: recover (the changes as one step, which undo takes back
to the file as saved; the take as a new track where it was played), leave
for later, or discard.  Left for later, the file stays, and the changes of
this session are not written to a recovery file.  When MixLab starts
without a project, it offers the changes of a project never saved in the
same way.  A MixLab counts as running if the pid's command line runs
`mixlab.py`.  A file with this session's pid that it did not write is one
a crash left before a reboot, and is offered.  A file this session did not
write is never written over nor deleted, unless the person chose to
recover or discard it.

## Export

The export runs the same chains as playback, without real-time
constraints.  Mutes are honoured, but a solo is not, because a solo is
for listening.  The tracks are summed with no extra attenuation, and the
sum goes through the master limiter.  The export renders the mix as it
was when it started, and playback goes on meanwhile.  The export screen
chooses the format: FLAC (24-bit by default), WAV, MP3 or Opus, and for
16 bits, whether to dither.

The export screen can also give the file a rate of its own
(`engine.export_rate`).  The default is the master mix's, which keeps
the file identical to what plays.  At another rate, every plugin and
the limiter run at that rate, so the file may differ slightly from what
was heard, and the screen says so.  MP3 holds no more than 48 kHz: a
higher rate gives 44.1 kHz for the multiples of 11025, and 48 kHz for
the others.  Opus is always rendered at 48 kHz, its own rate, rather
than at the project's with libopusenc resampling.

The file, and each stem, is mono when everything heard in it is mono, and
stereo otherwise ([ENGINE_DESIGN.md](ENGINE_DESIGN.md), Export).

The loudness that the export reports is the integrated loudness of ITU-R
BS.1770 (as streaming services measure it), the true peak measured between
the samples too.  An export from a marker starts the effects afresh there
(a reverb's tail from before is not in it), as playing from there does.

The export settings are the project's: saved with it, and undone like
any change.  A marker chosen as the start or end and then deleted: the
export goes from the project's start or to its end again.

## Lists filtered as you type

The entries are ranked by where the words typed are found
(`widgets/selector.py`, `ranked`): for each word, where it first starts
a word in the entry, summed; inside a word only, after every word-start
match; not in the entry shown at all (it matched something else, an
effect's id), last.  So "audio" puts "Audio output" before "HDMI audio",
"Advanced driver for audio output" and "Studioaudio", in that order.
Entries that rank alike keep the list's order, and with nothing typed
the list is as it was.

A list may group its entries (the add-effect list, by category): a group's
entries stay together, ranked among themselves on what follows the group's
name (all of them share it).  In the add-effect list, the builtin effects
come before every other category when one of them matches.  Then come the
groups whose name has a word typed ("reverb": the Reverb category), then
the others by their best entry, measured after their name too (a short
category name does not win by being short); ties in the list's order.

### A place chosen by ear

`PlaceListener` (`widgets/place.py`) lists the markers and moves the playback
to the one selected.  Its keys follow one rule: in the list, Space and Backspace
are those of the playback, and in the text field they edit the text.  Backspace
erases from the list too when there is a text, since that is what a hand that
has just typed expects.  With an empty text field, Space plays, and Backspace
does nothing.

- "Here" is a snapshot, not the current position: a line that changes by itself
  is hard to read in braille.  Only a key moves it.
- `Listening` remembers the position and whether it played.  It is shared by
  the lists of one operation (a start, then an end), so ESC in the second one
  goes back to where the command was given.  If nothing was moved, ESC
  leaves the playback alone.  A pause with Space is a choice of its own, which ESC
  does not undo: the playback stays paused, where it was paused if nothing else was
  done.  Ctrl+Space also tells it that the playback
  stopped for good.
- Selecting the end of the project does not move the playback there, where
  it would stop.
- For the end of a stretch, the playback always goes back to where it was, since
  the value being changed is the one heard there.

### Several entries chosen

`MultiSelector` is the same list with a box on each row, for a command that
takes several entries (`:link-join`, `:link-track`).  It opens in the list, not in the
text field, so that Space ticks at once.  Space is a space only once a filter
has been started, since filters can have several words.  Enter applies only
from the list: after a filter typed, it goes back to the list, so that the
habit of the other lists (type, Enter) ticks a row and does not apply half
of a choice.  If the ticks are those the list opened with, Enter says so
and stays.  All the ticks are applied together, as one step for undo.

## Keys

Shift+Left / Shift+Right (the previous / next top view) do nothing while
something is under way.  While a value is adjusted or a point tuned by
ear, the status line asks to finish that first (Enter or ESC).  Prompts,
lists to choose from and an export ignore them.

During a take, only the keys that leave the playback alone work
(`ModeManager.RECORDING_KEYS`): those that stop the take, `?`, those that
go through the screens and their lines, volume, pan, mute, and the new
marker key.  Any other key is refused, and the status line says so.  Up
and Down are refused in the markers view and in a track's list of
pieces, because they move the playback there (`Mode.moves_playback`).
See [RECORDING_DESIGN.md](RECORDING_DESIGN.md), What the user does.

The new marker key is the key above Enter: `\` on a US keyboard, `<` or `à`
on a Canadian French one, depending on its layout (`cf` or `ca` among the
console's keymaps).  On the Linux console MixLab asks the console's keymap
which character that key gives; elsewhere (a terminal window) it is
`\`.  The key is the kernel's keycode 43, wherever the keyboard has it: with
an Enter two rows tall, usually to the left of its lower part (`#` on a
British or German keyboard, `*` on a French one).

`:set-marker-key` chooses another one, kept as a character (`new_marker` in
`~/.config/mixlab/keys.yaml`), so that it is the same key on a console and in a
terminal window.  It takes only characters that change place from one keyboard to
another: not the keys with a name, nor ASCII letters and digits, nor the
characters that the screens bind (`USED` in `mixlab/keyboard.py`, which a test
compares with the bindings).  The key above Enter can be chosen too, and is
kept like any other.

Shift with F, G, H, V, B and N does what the six keys above the arrows do in
time, for keyboards without them (`with_letters` in `mixlab/keyboard.py`).
They are letters because every console and terminal reports them, and these
are at the same places on QWERTY, QWERTZ and AZERTY keyboards.

Of the arrows and the six keys above them, the essential functions use
Shift and Ctrl with the arrows only, which terminal windows report.  The
Linux console reports them with the arrows from kernel 7.1 on, and with
Insert, Delete, Home, End, PageUp and PageDown only with these keys
rebound (`sudo mixlab-console-keys`).  On older kernels, the same
command binds the arrows and the six keys with Shift, Ctrl and Alt to
function key strings giving what a terminal window sends.  MixLab tells
the user so in its log, once (`warn_about_console_keys`).  Either way
Shift+PageUp/PageDown keep scrolling the console.  Alt combinations are
recognized so that they do not act as ESC, but the Linux console uses
Alt+Left/Right to switch consoles, so no function relies on Alt.  Many
Linux console keymaps send Shift+Tab as Alt+Tab (Meta_Tab); it is
understood as Shift+Tab, and `mixlab-console-keys` makes it send
BackTab, as terminal windows do.
`sudo mixlab-console-keys --restore` puts the keymap back as it was.

## Remote control

The socket is `$XDG_RUNTIME_DIR/mixlab/<pid>.sock`, which only the user
can open (without `XDG_RUNTIME_DIR`, in `/tmp/mixlab-<uid>/`).  Every
request (reads too, and the ones refused) goes to a log file per session,
`logs/<project>-control-<date>-<time>.log` beside the project file (in
`~/.local/state/mixlab/logs` for a project never saved).  The first line
of an entry has its time, who sent it, the request (with the command's
name, or the time of a seek), what it says it does, and its outcome:
changed, unchanged, undone, ok, or refused or failed and why.  Python code
follows on lines starting with `|`, and a result on a line starting with
`=`.

During a take, only `state`, `project`, `history` and `panic` are answered
(`control.WHILE_RECORDING`).  The other requests are refused until the
take has ended.  The requests and what a script can do:
[REMOTE_CONTROL.md](../REMOTE_CONTROL.md).
