# Cutting and comping

A recording rarely plays from start to end as it is.  You take out a
stumble, shorten a pause, use the best of three takes, or drop a whole
verse.  This chapter documents all of this.

The audio files are never changed.  Only the project says which parts of
them play, and when.  Every cut can be undone, and every sound that was cut
can be brought back.

- [Pieces](#pieces): what a track becomes once it is cut.
- [Cutting and trimming](#cutting-and-trimming)
- [Taking out, moving and copying](#taking-out-moving-and-copying)
- [Joins](#joins): making two pieces meet well.
- [Comping](#comping-the-best-of-several-takes): the best of several takes.
- [Inserting a take](#inserting-a-take)
- [The whole project at once](#the-whole-project-at-once): taking a verse
  out of every track.

To learn by doing, see the lessons on [cutting](../howto/13-cutting.md),
[replacing a sentence](../howto/14-comping.md),
[rearranging a song](../howto/16-rearranging.md) and
[two versions of one voice](../howto/18-two-versions.md).

## Pieces

When you cut a track, it becomes a track made of *pieces*.  Each piece plays
a part of an audio file, at a given time.  The track keeps its name, its
volume and its effects, which apply to all its pieces.

On the track's screen, the details now have a **Pieces** line, which says how
many there are.  **Enter** on it lists them:

```
  Piece            Start          End  File
  Reading 1     0:00.000     0:12.400  takes/Take-1-1.flac
> Reading 2     0:12.400     1:05.300  takes/Take-1-1.flac
      Offset: +0.000 s; fades in 10 ms
```

The piece selected is the one you hear, and the selection follows the
playback.  **Up and Down** select a piece and go to its start.  The offset
and the fades of the piece selected are shown under it.

**Enter** on a piece opens its own screen.  It is like a track's: it has its
own file, offset, volume and effects.  Use them to make one passage louder,
or to put an effect on a single word.  Its fades are two of its effects.
The Plays line says which part of the file is heard, fades included.

**`:unpiece`** makes a track that has only one piece left a plain track
again.

## Cutting and trimming

These keys work on a track's screen and in the list of its pieces.  They act
at the place you hear, playing or paused.  They do not work in the tracks
view: open the track first.

- **`x`** cuts the track in two.  Nothing changes in what you hear.  A
  piece can then be taken out, moved or changed on its own.
- **`[`** makes the piece you hear start here: what was before is no longer
  heard.
- **`]`** makes the piece you hear end here.

What `[` and `]` leave out is still in the file.  To bring it back, move the
start or the end of the piece: they are the times of its fades, on its
screen.

To cut in the right place, pause close to it, and get closer with slow
speed and by [playing backward](02-listening.md#playing-backward).  You can
also cut roughly, then [move the join by ear](#moving-a-join-by-ear).

A cut within a long fade is refused, as it would be heard.

## Taking out, moving and copying

In the list of pieces:

- **`d`** twice takes the piece out, and **closes the gap**: everything after
  it in the track plays earlier.  Use it for a voice alone.
- **Shift+D** twice takes the piece out and **leaves a silence** in its
  place, so that nothing else moves.  Use it when the timing matters, for a
  voice that goes with music.
- **`:move-here`** makes the piece start at the place you hear.
- **`:copy-here`** makes a copy of it start there.

`:move-here` and `:copy-here` do not push the other pieces away.  Where two
pieces overlap, both are heard.

**`:splice-out`** takes out a passage without cutting first: from the marker
reached to the next one, in this track only.  What follows plays earlier.

Closing a gap in one track moves what follows in that track, and not in the
others.  When the tracks play together, use
[`:cut-show`](#taking-a-passage-out) instead, which cuts them all.

## Joins

A *join* is the place where two pieces meet.  At a join, one piece fades out
while the next fades in, for 10 milliseconds, so that there is no click.

The following commands work on the join between the selected piece and the
one before it.  So select the piece that comes **after** the join.

### Hearing a join

**`:hear-join`** repeats the join, from a second before it to a second
after.  Press `r` to end the repeat, and the playback goes on from there.
Press Space to stop it.

### Moving a join by ear

If the join cuts into a word or a breath, **`:tune-join`** moves it.  One
piece gets longer as the other gets shorter, and the rest does not move.  A
short loop plays across the join, and starts again at every change:

- **Insert and Delete** move the join 1 millisecond earlier or later,
  **Home and End** 10 milliseconds, **PageUp and PageDown** 100.
- **Left and Right** place the loop before, across or after the join, and
  **`,` and `.`** change its length.
- **Space** stops and starts the loop, **Backspace** plays it backward, and
  **Ctrl+Left and Ctrl+Right** change its speed.
- **`u`** puts the join back where it was, and stays on the screen.
- **Enter** keeps the new join.  **ESC** puts the old one back.

### Fitting the sound

When a held note or a regular sound goes on across the join, the two waves
may not line up, and the join is heard as a small bump.  **`:fit-join`**
shifts the sound of the piece, by 20 milliseconds at most, to where it best
continues the one before.  The join itself stays in place.

### The length of the fades

Ten milliseconds suits a cut in a silence or between two words.  Within a
long sound, such as the hum of a room, a longer fade is less heard.  A join
has two fades: the Fade out of the piece before it, and the Fade in of the
piece after it.  Open each piece, and give both the same **length-ms**.

**`:link-fades`** links the lengths of all the fades of the track, so that
changing one changes them all.  Run it again after making new pieces, to
link theirs too.  To give one join a length of its own, unlink both of
its fades: press Shift+L on the length-ms of each, then `d` twice.

## Comping: the best of several takes

*Comping* is building one good performance from several takes, passage by
passage.

1. Put a marker where the passage starts and one where it ends.
2. Select the track, and go to the first marker.
3. Type **`:comp`**.  A list of takes opens, and the passage plays over and
   over, from a second before it to a second after.
4. Press **Up and Down** to hear it from each take.
5. Press **Enter** to keep the take you hear, or **ESC** to put back what was
   there.  If it is playing, the playback goes on from where it is.

The passage plays from the other take at the time it was recorded.  It
fades in and out where the two meet.  It is heard with the volume and the
effects of the track.  It does not get those of the take's track, nor those
that you gave to the piece it replaces.

The list has, in this order:

- the takes recorded for this track, such as those made with
  [Shift+P](07-recording.md#recording-a-passage-again): Take 1, Take 2 and so
  on, from the oldest, each with the time it was recorded;
- the other tracks that play a file, and so the takes recorded with Shift+R;
- the other sounds that this track plays, so that you can put the old one
  back;
- "Another file...", for a file recorded or repaired with another program.
  Enter on it opens the file browser.  The file you choose joins the list, and
  plays: press Enter again to keep it.

"(now)" marks what the passage played when the list opened.  Takes that have
nothing in this passage are left out, and so are the tracks that are
themselves made of pieces.  If there is nothing else to choose from, the file
browser opens at once.

While you choose:

- **Space** stops and starts the playback.
- **`s`** turns the solo of the track on or off, to hear the take alone or with
  the rest.
- **`.` and `,`** play more or less before and after the passage, from nothing to
  8 seconds.
- **`r`** stops repeating: the playback goes on after the passage.  Press it
  again to repeat.
- **Insert and Delete, Home and End, PageUp and PageDown** move in time, as
  everywhere, but stay within what is repeated.
- **Ctrl+Left and Ctrl+Right** change the speed.
- **Backspace** plays backward, and again forward.  Another take plays
  forward.

The keys that would change something else in the project wait until you have
chosen.

A file that you choose this way plays at the time of the sound it replaces.
It must therefore start at the same moment as the original recording.

Once the passages are in place, you can delete the tracks of the takes.
Their files stay on the disk, and the pieces go on playing them.

### Every use of a scene

**`:comp-scene`** does the same for every passage where a
[scene](05-markers-and-automation.md#scenes) is used.  In a concert, for
instance, all the talks can come from the original recording, while the
songs come from a cleaned-up version.  It asks for the scene, then for the
take: one of the other tracks that play a file, or another file.

## Inserting a take

Comping replaces a passage by another of the same length.  When the new one
is longer or shorter, as a sentence read again more slowly, insert it
instead.

**`:insert-take`** plays a whole take from the place you hear.  It asks which
one: another track that plays a file, or another file.  Everything
after it in the track plays later, by the length of the take.  Then cut away
the silence at its two ends, with `x` and `d` twice.

## The whole project at once

These commands cut every track at once, in the same place, and move the
markers with the sound.  They work from any screen, on the passage from the
marker reached to the next one.  Use them to drop a verse, to repeat a
chorus, or to take a long pause out of a concert.

Put the markers exactly on the beat first: see
[Placing a marker by ear](05-markers-and-automation.md#placing-a-marker-by-ear).

### Taking a passage out

**`:cut-show`** takes the passage out of every track.  What follows plays
earlier, with its markers and their automation.  The stretches that were
entirely within the passage go with it.  The marker where the passage started
stays, with its automation, so two markers are now at the join.  Every track
that plays a file becomes a track made of pieces.

### Playing a passage again

**`:copy-show`** plays the passage again somewhere else.  It asks for a
marker's number, and offers the next one, which plays the passage twice in a
row.  Type `end` to put the copy after everything.  What follows plays
later.  The copy starts at a new marker, named after the first one: "Chorus
copy".

Only the sound is copied.  The automation, the stretches and the scenes of
the passage are not: set them again on the copy if it needs them.

To **move** a passage, copy it to its new place, then take the original out.

### The beat across the join

Markers are never perfect.  So MixLab compares the sound on both sides of
the join, all the tracks together, and shifts what follows by a few
milliseconds until the two line up.  The status line says by how much.  If
the two sides are too different to compare, it changes nothing.

An export's start or end given as a time does not move with the passages:
check it afterwards.  One given as a marker follows it.

If the beat still stumbles, go to the marker of the join and type
**`:tune-show-join`**.  Its keys are those of
[`:tune-join`](#moving-a-join-by-ear), but they shift everything that
follows, in all the tracks alike.  **`a`** searches again for the best fit.

## All the keys and commands of this chapter

On a track's screen and in the list of its pieces (`:comp` also works in the
tracks view):

| Key or command | Action |
|----------------|--------|
| x | Cut the track here |
| [ / ] | The piece starts / ends here |
| `:splice-out` | Take out the passage between two markers |
| `:comp` | Choose by ear which take plays that passage |
| `:comp-scene` | Play every use of a scene from another take |
| `:insert-take` | Play a whole take here, what follows later |
| `:link-fades` | One length for all the fades |
| `:unpiece` | One piece left: a plain track again |

In the list of pieces, and on a piece's screen for the commands:

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a piece, and go to its start |
| Enter | The piece's screen |
| d twice | Take it out, and close the gap |
| Shift+D twice | Take it out, and leave a silence |
| `:move-here` / `:copy-here` | It, or a copy of it, starts here |
| `:hear-join` | Repeat the join with the piece before |
| `:tune-join` | Move that join by ear |
| `:fit-join` | Shift the piece's sound to continue the one before |

Everywhere:

| Command | Action |
|---------|--------|
| `:cut-show` | Take the passage out of every track |
| `:copy-show` | Play it again elsewhere, in every track |
| `:tune-show-join` | Move what follows the join by ear |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
