# Pieces: trimming, splicing and comping a track

## What it is for

A track plays one file, from its start to its end, shifted by its
offset.  Pieces let a track be cut:

- **Trimming:** keep only part of the file.
- **Splicing**, as sox's `trim` and `splice` do: take passages out, and
  play what is left back to back, crossfaded at each join.  What
  follows a cut plays earlier.
- **Comping:** play passages from other takes, each at the time it was
  recorded.
- **Cutting and moving:** a passage moved elsewhere, or played again
  elsewhere.
- **Cutting the whole show:** a passage taken out of every track at
  once, the markers after it moving with the sound.

## The model: tracks and fades, nothing new in the engine

A track made of pieces is a **bus**, and its pieces are **ordinary
file tracks** going to it.  A piece is a file at an offset, cut in and
out by two effects:

- **Fade in** (`fade-in`): it starts at a time of the project; silence
  before it, then the sound rises over its length along its curve.
- **Fade out** (`fade-out`): it ends at a time; the sound falls over its
  length, silence after.

A length of 0 is a cut.  Where two pieces meet, their fades overlap: a
crossfade.  Every combination (a trim, a gap, a crossfade of any length
and curve, pieces of any files) is pieces and fades, and nothing else.

The fades are MixLab's own effects (`mixlab/fades.py`): the engine gets
each as an amplitude whose envelope is the fade (its curve as 64
straight segments, too close to the curve to be heard), so the engine
knows nothing of pieces.  Their curves are sox's: linear, equal power
(a quarter sine), S-curve (a half sine), logarithmic, parabolic.  Their
times are the project's, as markers' are: moving a piece's offset alone
slides its sound under fixed fades (how a join is fitted); moving a
piece moves its fades with it.  The fades a track made of pieces has
itself follow what it plays: a passage taken out before them, or
something inserted, moves them as it moves the pieces.

The engine is told one thing of fades, for speed only: the part of the
file the track's sound needs, from its fade-in's start to its
fade-out's end and a second more each side (a track's window,
`set_tracks(windows=...)`; `pieces.window`).  Outside it, its source
gives silence without reading its file: a track cut in ten pieces is
decoded, cached and read (over a network too) once, not ten times.
This holds for any track playing a file, a piece or not.  What is heard
is the same with and without it, so a fade does not count when
something before it has the sound first:

- a send or an envelope send before a fade gets what the fade silences:
  neither fade counts;
- a delay, a reverb, a compressor or any plugin before a fade-in is
  still heard after it with what it got before: the fade-in does not
  count (a fade-out after them does);
- a Delay before a fade-out may play the sound early (a negative time):
  the file is read a second further for each, as far as it may go.

A probe hears the signal at any point: while one of a track's is
probed, its file is read whole, so that moving the probe along the chain
changes nothing.  Its output is the exception (its fades have acted: the
sound is the same), so that going down the tracks view while probing
does not give the tracks again at each row.

A fade moved out of its window or bypassed, or an effect added, moved or
bypassed that changes the window, gives the tracks again.

A piece's length ends a second after its fade-out (`ends`), so that the
project ends with its last piece, whatever is read of its file.  An
ordinary track keeps its file's length: a fade-out does not shorten the
project nor its export.

On a piece, a fade whose length changes (by itself or linked) keeps its
middle, where the piece was cut: its time moves by half the change, so
that the two fades of a join still meet.  On any other track, a fade
starts or ends where it says.

A fade's time and length can be linked with those of other tracks'
fades, as any parameters are.  Whatever moves one then moves the others:
its value typed, `[` and `]`, or `:tune-join`.  A length changed on one
track only moves the time of that fade only, and the offset between the
linked times changes with it (`pieces.keep_cut`): what stays together is the
middle of the fades, where the pieces meet.
`:link-join` links the four values of a join with those of the joins at the
same place on other tracks.  When pieces move on one track only, their
joins are no longer at the same place as the others', so their fades leave
the links, both sides of the join and their lengths, and the status line says so.
`:cut-show` and `:copy-show` move every track alike, and keep them.  But a
join where a passage is cut or copied becomes another one: each of its two
fades now meets another fade.  It stays linked only if that one is linked with
the same tracks.  Otherwise it leaves the links as well: linked on one side
only, a join tuned on one track would open a gap on the others.

A fade is to come before any effect that delays the sound (a lookahead
limiter), so that its times are the file's: on a piece, its fades come
right after its volume and pan, the fade-in first, then the fade-out.

A fade's settings can't be automated, nor put in a scene or a stretch:
the engine plays the curve they make from their own values.  An edit
always goes to the fade's own value.  An Amplitude can be automated.

### The bus: folded

The bus is marked as made of pieces (`pieced: true`) and is always
**folded**: its sources, the pieces, are not in the tracks view.  Its
screen has one Pieces line for them ("Pieces: 12, 0:00.000 to
4:02.000"), and Enter there lists them in a screen of their own
(`modes/piece_list.py`), by where they start, the piece heard selected
as the playback goes: a long take cut in hundreds of pieces leaves the
track's effects in sight.  The tracks view shows it as one row, numbered
among the rows shown, with "3 pieces" after its meter.  Its own screen
is titled "Track 1 - Vocal (3 pieces)"; a piece's screen is titled
"Vocal 2, a piece of Track 1 - Vocal (3 pieces)".  Folding is also a
setting of any bus (its Sources shown line, "bus of 4"), which the
pieces actions leave alone.

Moving the track in the tracks view moves its pieces with it, and
deleting it deletes them.  The Output line of another track does not
offer it, because a track going there would be taken for a piece.  A
send can go to it: its screen then has a Sources line too, which lists
the sends.

### A track becomes pieces

At its first cut, a file track **becomes the bus itself**: it keeps its
number, its name, its effects, its automation, its sends, its output,
its mute and solo, so that whatever names it still does.  Its file, its
offset and its list of takes go to its first piece, a new track going to
it.  When a piece is taken out, its takes stay with the track.  The track's
effects then process the pieces joined, as they would the edited file.

A mono track's pieces are mono, and so is the bus they make: its effects
run on one channel until its pan, as the track's did (see
ROUTING_DESIGN.md, Channels).  One stereo piece, such as a stereo take
comped into it, makes the bus stereo, and its effects then run on two
channels.  Its volume stays first, before its effects, as a track's (a
bus's would end its chain).  Outside its window, a piece costs little: its
pages are the cache's shared zero page, neither decoded nor kept in
memory, and it is neither processed nor summed (its effects, if they keep
a state, once at rest: see EFFECTS_DESIGN.md, Chains at rest).

### A piece's span

A piece's span is from the middle of its fade-in to the middle of its
fade-out: where it was cut, the crossfade centred there.  Without a
fade-in it starts where its file does, or at the project's start if its
file starts before that; without a fade-out it ends where its file does.
The pieces are kept in the project in the order of their spans, right
before their bus, and named after it ("Vocal 1", "Vocal 2"), so that the
list of pieces shows them in playing order.

Two cuts within a millisecond are the same one, everywhere: the times
of fades are rounded, the position heard is a frame's, and a join may
have been moved by less.  Nothing is cut a second time there.

A cut inside a long fade (50 ms or more) is refused, and the message
says where the fade is.  A piece has only one fade at each end: the
cut's short fade would replace the long one, and the level would jump
where the rest of the long fade was.  A cut at the exact middle of the
fade is accepted, because the piece is cut there already.

### Crossfades

- A **split** joins a file to itself, the same sound on both sides: its
  fades are S-curves, whose gains add up to 1 (equal power would make
  the join 3 dB louder).  A split track plays the same samples as before.
  The new piece, as a piece copied, keeps the first one's mute and its
  effects with all their values (automation, stretches and scenes), but
  is not in the groups its parameters are linked in.  Only the fade-out
  the first piece had stays linked: it is the second one's now.
- **Comping** joins another take, a different sound: equal power, which
  keeps the loudness even.
- The length is 10 ms by default; each fade's length and curve are its
  parameters, changed as any.

## Keys

On a track's screen (a file track, a track made of pieces, or a piece):

| Key or command | Action |
|----------------|--------|
| `x` | Cut the track at the position heard (a file track becomes pieces) |
| `[` / `]` | The piece heard starts / ends at the position heard |
| `:splice-out` | Take out a passage, its two ends chosen by ear; what follows plays earlier |
| `:comp` | Choose by ear which take plays a passage: one of the track's own, another track (at its own offset), or another file |
| `:comp-scene` | Play every passage where a scene is used (its stretches) from another take: a concert's talks from the raw recordings, its songs from cleaned ones |
| `:insert-take` | Play a take whole at the position heard (another track's file, or another file); what follows plays later by its length |
| `:cut-show` (anywhere) | Take a passage out of every track playing a file; the markers inside it go, the values they set kept after the join; the markers from its end on, and the fades of any track, bus or the master mix, move earlier, their automation with them, so those at its two ends are then at the same time; the stretches lying within the passage go with it, those going through one of its ends are shortened; the join fitted |
| `:copy-show` (anywhere) | Play a passage again at a third place (its end by default; not inside it), in every track; what follows plays later, the markers and the fades of buses and the master mix with it (the Start marker stays); a marker "NAME copy" where the copy starts; the markers inside the passage, their automation and the stretches copied, the values after the copy as they were; both joins fitted |
| `:tune-show-join` (anywhere) | At a marker where the whole song was cut or copied: slide what follows, in every track alike, by ear; `a` searches again |
| `:unpiece` | Make a track of one piece a plain track again (see Making a plain track again) |
| `:link-fades` | Link the lengths of all its fades: one length for its joins.  The curves are not linked, as splits and comps want different ones.  Shift+L on one length unlinks it, for a join of its own.  Fades made later join the group when `:link-fades` is run again |

In the list of pieces, on the piece selected:

| Key or command | Action |
|----------------|--------|
| Enter | Its screen: its offset (`f` tunes it by ear), its fades as effects |
| `d d` | Take it out; the pieces after it play earlier (splicing) |
| `Shift+D` twice | Take it out, a gap left |

On a piece, selected in the list or on its own screen:

| Key or command | Action |
|----------------|--------|
| `:fit-join` | Slide its sound, within 20 ms, to best continue the piece before it at their join |
| `:hear-join` | Repeat its join with the piece before, a second each side (`r` plays on) |
| `:tune-join` | Move that join by ear: the time keys move it, both fades with it, while a loop across it plays; Enter keeps, ESC puts back |
| `:link-join` | Link that join with other tracks' at the same place, ticked in a list (one unticked is taken out): their fades' times and lengths, so that they move together |
| `:move-here` / `:copy-here` | It (or a copy) starts at the position heard, its fades with it |

Each is one step for undo.  In the list, Up and Down go to a piece's
start; the track's own actions (`x`, `[`, `]`, `:comp`...) work there too.
While a take is recorded, all of these are refused, Up and Down in the
list too, because they would move the playback
([RECORDING_DESIGN.md](RECORDING_DESIGN.md), What the user does).  A
piece's row says its name, its start, its end and its file; the rest (its
offset, its fades, its file's path when the row shortens it) is under the
piece selected only, so that a row fits 80 columns and the list stays a
row a piece.

### Fitting a join

`:fit-join` does what sox's `splice` searches for, once: the frames of the
piece before, just after the join, are compared with the piece's, around
the join, within 20 ms; the piece's offset moves to where they match best
(the normalized correlation), even if the best match is a poor one.
Nothing is found when the two files have different sample rates.  The
times and lengths of the fades stay, so the join stays where it was set.  The result is the piece's
offset, changed afterwards as any (typed, or `f` by ear), as a device's
measured lag is.

Then the two sounds are compared over the length of the fades.  With a
correlation of 0.5 or more, they are taken as the same sound, and the fades
that are at equal power (as `:insert-take` and `:comp` make them) become
S-curves: equal power would make the join up to 3 dB louder.  Two sounds at
equal power are off their level by 10 log(1 + r) dB in the middle, for a
correlation r, and with S-curves by 10 log((1 + r) / 2): the S-curves are
closer from r = 0.41 on.  Other curves are kept.

A join of the whole song (`:cut-show`, `:copy-show`) is fitted at once,
as sox's `splice` does by default, but on all the tracks together: the
tracks' sounds, summed (the muted ones left out), are compared over
50 ms, within 20 ms, and what follows the join slides in every track
by the same amount, so that the tracks stay in step (fitted one by one,
each would slide by its own amount, and the drums' microphones would
no longer line up).  Only a good match (a correlation of 0.5 or more)
moves anything: two passages unlike each other are left as cut.  The
status line says how far it slid; `:tune-show-join` changes it by ear,
or searches again.

## Inserting

`:insert-take` plays a take whole, from its file's start, at the position
heard; the pieces from there on play later by its length.  It is how a
sentence read again after the end goes where the old one was taken
out: its silences are then cut away as any piece's (`x`, `d d`), which
closes the gaps.

## Comping

Takes are recorded as tracks of their own, at the time they were played:
Shift+R on a track made of pieces records one beside it, as on any track
(its effects, its output).  Shift+P records one that goes in place by
itself ([RECORDING_DESIGN.md](RECORDING_DESIGN.md), Punch in and out).
`:comp` lists (`modes/takes.py`) the track's own takes first, oldest
first, then the other tracks playing a file, each played at its own
offset, then what else the track's pieces play (a file at several
offsets, if passages were taken out).  Only what plays something in the
passage is listed, and not a take that has itself been cut into pieces.
What the passage plays now is among them, marked.  "Another file..."
opens the file browser, which opens at once when there is nothing else to
list.  It starts in the folder of the recording that plays at the start of
the passage, as for `:comp-scene` and `:insert-take`.  A file in the track's own
list of takes (the takes it or its pieces were made from) plays where it
was recorded.  Any other file plays at the offset of the piece it
replaces, as a recording of the same performance by another machine would.
The pieces under the passage are cut at its ends and left out between;
nothing else moves.

The list has no filter to type in, so that its keys can be those of
listening.  Each line selected is put in place at once, and plays over and
over with a second before and after.  The project is really changed, so the
joins and the track's effects are heard as they will be.  The first
selection cuts the pieces; the next ones only change the file and the
offset of the piece put there.  ESC, or going back to what was there,
restores the project from a copy taken as the list opened
(`history.restore`), so the keys that would change anything else are
refused meanwhile.  Kept, the choice is one step for undo.

A take is named by its number among those listed, and by when it was
recorded, not by its file.  These times are worked out once, as the list
opens: a line that changes every second would disturb a braille reader.

## What the commands do under the hood

No command leaves anything in the project that could not be there
without it: no list of edits, no "moved" or "comped" mark.  Each one
changes tracks, offsets, fades and, for the whole show, markers; then
the engine is given the tracks again.  Most are therefore shortcuts for
steps that can be done by hand.  The functions named here are in
`mixlab/pieces.py`; what asks, refuses and reports is in
`mixlab/pieces_ui.py`.

### The steps they are made of

- **Making pieces** (`make_pieced`): a file track becomes a bus with one
  piece, as described above.  Every command that cuts does this first
  if the track is not made of pieces yet.
- **Cutting at a time** (`split`, `_cut_at`): a second piece is made with
  the same file, the same offset and a copy of the effects.  The first
  piece gets a fade-out there and the second a fade-in, both S-curves of
  10 ms, centred on the cut.  The fade-out the first piece had goes to
  the second.  `x` cuts the piece heard; the commands cut every piece
  playing at that time, since pieces may overlap.  Where a cut exists
  already, nothing happens.  An envelope send elsewhere that moves the
  piece, or a send to a sidechain input of it, is copied where it is, for
  the second one.  When a piece is taken out, so is what moved it, if the
  same track moves another piece of that track.
- **Setting an end** (`set_cut`): a fade is moved so that its middle is
  at a time, or added if the piece has none.  `[` and `]` do only this:
  the offset stays, so the sound does not move.
- **Shifting** (`shift`): a piece's offset and the times of its fades
  change by the same amount, so that the same sound plays at another
  time.  A piece without a fade-in whose file starts before the project
  does is given one of length 0 at the project's start before it moves
  later; otherwise the part of the file that was not heard would be.
- **Sliding** (`slide`): the offset alone changes.  The sound moves under
  its fades, and the join stays where it is.
- **Moving the track's own fades** (`close_fades`, `open_fades`): a fade
  on the track itself, not on a piece, moves with what the track plays.
  When a passage is taken out, a fade time after it becomes earlier by
  its length, and one inside it goes to where it started.  When
  something is inserted, a fade time from there on becomes later, except
  one at the project's start, which stays there.
- **Renumbering** (`renumber`): the pieces are put back in playing order
  and named after their track again.  A name given to a piece by hand
  does not survive this.

A command on one track moves no marker.  The automation, the scenes and
the stretches of the track and of its pieces are tied to markers, so
they stay where they were while the sound moves.  Only `:cut-show` and
`:copy-show` move markers.

### Commands on a track

The passage's ends are chosen by ear (`choose_passage` in `pieces_ui.py`; see
INTERFACE_DETAILS.md, "A place chosen by ear").  The marker reached and the next
one are offered, so Enter twice is the passage between them.  Shift+P, a
single key, keeps that passage without asking.

| Command | What it does | By hand |
|---------|--------------|---------|
| `:splice-out` | Cuts at both ends of the passage, deletes the pieces between, shifts those after it earlier by its length, and moves the track's own fades | `x` at both markers, then `d d` on the piece between |
| `:comp` | Cuts at both ends, deletes the pieces between, and adds one that plays the take at its own offset, with fades at both ends.  The four fades of the two joins become equal power, 10 ms.  Nothing moves | `x` at both markers; then, on the piece between, its File and its Offset; then the curves of the four fades |
| `:comp-scene` | Does what `:comp` does for each stretch of the scene chosen.  A stretch until the end stops where the last piece does | `:comp` at each use of the scene |
| `:insert-take` | Cuts at the position heard, shifts what follows later by the take's length, moves the track's own fades, and adds a piece that plays the take from its start, joined by equal-power fades | `x`; the Offset and the fades of every piece after it, and the track's own fades; then a piece for the take |
| `:link-fades` | Links the lengths of all the track's fades in one group and gives them the first one's length.  Each cut stays where it was: a piece's fade keeps its middle.  A fade already in another group is left there | `Shift+L` on the length of each fade |
| `:unpiece` | Gives the only piece's file, offset and effects to the track, and deletes the piece (see Making a plain track again) | Not possible |

The piece `:comp` or `:insert-take` adds is a new one: its volume and pan
are the default ones, and it has no effect but its fades.  Doing a comp
by hand instead keeps the mute, the volume and the effects of the piece
whose file is changed.  Of the take's track, only the file and the
offset are used: that track is not changed, and is still heard unless
it is muted.

By hand, a new piece comes only from a cut or from `:copy-here`; its
File, Offset and fades can then be set to anything.  `:duplicate` is
for the tracks view, where the pieces are not listed.

### Commands on a piece

| Command | What it does | By hand |
|---------|--------------|---------|
| `:move-here` | Shifts the piece so that its span starts at the position heard | Its Offset, and the time of each of its fades, changed by the same amount |
| `:copy-here` | Adds a piece with the same file, offset, mute and effects, and their values, then shifts it as `:move-here` does | A piece made by a cut, set as above |
| `:fit-join` | Finds the best match by comparing the sound on both sides (see Fitting a join), then slides the piece, and gives equal-power fades the S-curve if the sound is the same on both sides | Its Offset, tuned by ear with `f`, and the curves of the two fades: the comparison itself has no equivalent |
| `:tune-join` | Centres the fade-out of the piece before and the piece's fade-in on another time, by ear.  No offset changes | The times of the two fades |
| `:link-join` | Links the time and the length of its two fades with those of the other track's join.  A length already linked by `:link-fades` is left as it is | `Shift+L` on each of the four values, for each track |
| `:hear-join` | Changes nothing: it repeats from a second before the join to a second after | A repeat set there |

`:move-here` and `:copy-here` touch no other piece.  The place a piece
is moved from is left empty, and where it lands on another piece, both
are heard.

### Commands on the whole show

These work on every track playing a file, and make each of them of
pieces.  The other tracks, the buses and the master mix are not cut:
only their own fades move.

`:cut-show` does this, in order:

1. In every track, the passage is taken out as `:splice-out` does.
2. The fades of the buses and of the master mix move as a track's own
   fades do.
3. The markers inside the passage are deleted, those from its end on move
   earlier by its length, and what is automated goes with them (see below).
4. The join is fitted: the tracks' sounds are compared all together, and
   every piece after the join slides by the same amount.

`:copy-show` does this, in order:

1. In every track, the pieces are cut at both ends of the passage and
   at the target.  The pieces of the passage are copied, those from the
   target on shift later by the passage's length, and the copies shift
   to the target.  The tracks' own fades move.
2. The fades of the buses and of the master mix move.
3. The markers from the target on move later; the Start marker stays.  A
   marker named "NAME copy" is added at the target, and each marker inside
   the passage is copied, with its automation but not its key (see below).
4. The join at the start of the copy is fitted, then the one at its end.

#### What is automated, at a join

`passages.py` does this for both commands.  The show is then made of parts of
what it was, one after the other: two after a cut (before the passage, and
after it), three after a copy (before the target, the passage, and from the
target on).  There is one rule for every join: **the part before it ends as it
was heard, and the part after it starts as it was heard.**

For each parameter (`_Values`), both are found before anything moves:

- **The part before** was at some value where it ends.  If a line was being
  drawn there towards a later marker, it gets a point at that value.  If a
  step's ramp was going on there, it gets a step to that value, over what the
  ramp had done of its time.
- **The part after** was at some value where it starts.  A marker there that
  automates the parameter sets it.  Otherwise a step does, over the 10 ms before
  the join as the sounds cross over, unless the value is the one the part before
  ended with.  A line goes on from there, and so does the rest of a step's ramp.

They are put on the markers which are at the join.  One is made, named "Cut" or
"Join", if there is none, or if it already holds a value of that parameter: the
part before needs one before those of the part after.  Nothing is put back after
the last part if nothing plays there.

Each stretch covered some of each part (`_put_stretches`).  It covers the same
now: in one piece over the parts that follow each other, else in several, each
with the join's 10 ms where it is cut.  One that lay within a passage cut goes
with it.  Stretches are stacked by their start, which takes some care:

- Two that are cut to start at the same join could change places: the lower one,
  now above, gets the value of the other one, which covers it whole
  (`layers.keep_order`).
- One that starts with the part after may come in slowly over one that is cut to
  start or end there.  The one cut then does so at another marker, before it: at
  the same time, the stretch at the later marker is above.

Some things are left as they are:

- After a cut, a parameter that no marker inside the passage automates is not
  touched.  A line across the whole passage (or a ramp) then goes across the join:
  it reaches the same value at its end, but is steeper, so the values on both
  sides differ.  Keeping them would need a jump at the join.
- A step at a marker at one of the passage's ends keeps its own ramp.  The ramp
  belongs to the marker: it is then over the sound that the marker is now beside.
- A long ramp of another kind which is going on where a part ends or starts is
  not cut in two: that of a step that begins at its marker ("after"), and those of
  a stretch.  The value goes at once to where the ramp led, or the ramp starts
  again, whole.
- A piece heard nowhere near a copy, with steps only, gets nothing.

The parameters linked together are all changed alike, each from its own values,
and are in step as they are (`links.all_in_step`).  Copying one to the others
would change what is heard where one is held at the end of its range.

A test draws steps with ramps, lines, stretches, scenes and links at random, and
compares the values of all that is heard with those that were heard with it
(`tests/test_show_passages.py`).

`:tune-show-join` slides every piece after the join by the same amount,
by ear.

By hand, the cutting is `:splice-out` in each track, and then each
marker and each fade moved by exactly the same amount.  The fitting has
no equivalent by hand but `:tune-show-join`.

### Making a plain track again

`:unpiece` makes a track of one piece a plain track again:

- The track gets its file and its offset back.
- The piece's effects go before the track's own: its fades, which still
  trim the sound, and any other, with their automation, scene values and
  links.
- The piece's volume is added to the track's.  If one of the two is
  automated or linked, or their sum is out of range, it is kept as an
  effect, "Piece volume".
- A piece muted or soloed leaves the track so.

The track's volume then comes before the piece's effects, not after: a
compressor on the piece gets another level if that volume is not 0 dB.

It refuses, saying why, when there are more pieces (they cannot be one
file), when the piece has a pan (two pans do not add up), when
another track or a send goes to the track (a plain track takes no other
sound), and when something in the piece sends to, or moves, the track or
what feeds it: the track would do it to itself.  An envelope send that
moves the piece's volume or pan then moves the track's.

### What is refused

The commands on a passage refuse an end that is not after the start.  The
commands on a track refuse a plain bus, a monitor track
and the master mix, which play no file.  `x`, `[` and `]` refuse where
nothing plays.  `:fit-join` and `:tune-join` need a piece before, ending
where this one starts.  `:tune-show-join` needs a join of the whole song
at the marker reached.

`x` and the commands that cut look for long fades first (see A piece's
span), at every time where they would cut and in every track they would
cut.  They change nothing if they find one.  `[`, `]`, `:move-here` and
`:copy-here` cut nothing in two, so they do not look.

## Later

- The list of pieces could show the joins too, a line each.
- The passage a command takes could also be given by the repeat, instead
  of two markers.
