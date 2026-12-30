# Lesson 13: Cutting and joining

In this lesson you edit the reading you recorded in [lesson
12](12-recording.md): take out a stumble, shorten a long pause, trim
the silence at the start.  Nothing is lost: the recording itself is
never changed, and Ctrl+Z undoes every step.

Open it:

```bash
mixlab reading.mixlab
```

Select the Reading track and press Enter: the cutting keys work on a
track's screen.

## Find the exact spot

To cut well, you first need to be at the right place.  Play, and pause
with Space just before the stumble.  Then get closer:

- Insert and Delete go back and forward by 1 second.
- Ctrl+Left slows the playback down, to hear exactly where a word
  starts; Ctrl+Down comes back to normal speed.
- Backspace plays backward, and again forward: go slightly past the
  spot, and back up to it.

The header always shows where you are, to the millisecond.

## Cut out a stumble

Say the stumble starts at 0:12.4 and your good reading of the sentence
starts at 0:15.1.

1. Go to 0:12.4 and press `x`.  The status line says "Reading: cut at
   0:12.400, 2 pieces".  The track is now made of two pieces, and its
   screen has a new line near the top: "Pieces: 2, 0:00.000 to
   1:05.300".
2. Go up to that line with the Up arrow key and press Enter.  The
   pieces are listed in a screen of their own, a line each, with the
   offset and the fades of the one selected under it:

   ```
     Piece            Start          End  File
     Reading 1     0:00.000     0:12.400  takes/Take-1-1.flac
   > Reading 2     0:12.400     1:05.300  takes/Take-1-1.flac
         Offset: +0.000 s; fades in 10 ms
   ```

   The piece you hear is selected, and the selection follows the
   playback.  The Up and Down arrow keys select a piece and go to its
   start.  The cutting keys of this lesson work here too.
3. Go to 0:15.1 and press `x` again: three pieces.  The middle one, from
   0:12.4 to 0:15.1, is the stumble.
4. Select it and press `d` twice.  It is taken out, and what follows
   plays earlier to close the gap: "Reading 2 taken out: the pieces
   after it play 2.700 s earlier".

Play across the cut: the stumble is gone.

## Listen to a join, and fix it

Where two pieces meet is a join.  Several actions work on joins: type
`:` then `join`, and the list shows them all, each with what it does.
You do not need to remember their names.

In the list of pieces, select the piece after the join and type
`:hear-join`: the join plays over and over, a second on each side.
Press Space to stop, and `r` to end the repeat.

If the join cuts into a word or a breath, type `:tune-join` on that
piece.  A short loop plays across the join, and:

- Insert and Delete move the join 1 millisecond earlier or later;
- Home and End move it by 10 milliseconds;
- PageUp and PageDown move it by 100 milliseconds.

Enter keeps the new join, ESC puts it back.

## Shorten a long pause

A pause that drags is cut the same way: `x` a little after the pause
starts, `x` a little before it ends, then `d` twice on the piece
between.  Keep some of the pause on each side, so that the voice still
breathes.

## Trim the start and the end

There is silence before your first word.  Go just before the first
word, press `x`, select the first piece, and press `d` twice: the
reading now starts at once.

At the end, go just after your last word, press `x`, and take out the
last piece the same way.

## Take something out, but keep the timing

`d` twice closes the gap.  Shift+D pressed twice takes the piece out
and leaves silence in its place instead, so that what follows stays
where it was.  It is the right choice when the timing matters, for
instance when the voice goes with music: a cough in a pause, taken out,
leaves the next sentence on its beat.

## Smooth joins: the fades

Each piece fades in and out over 10 milliseconds, so that the cuts do
not click: where two pieces meet, one fades out while the other fades
in.  Cuts in a silence need nothing more.  A cut in the middle of a
sound (a held note, a room's hum) may sound smoother with longer fades:
press Enter on a piece in the list, and its screen lists its Fade in
and Fade out with their length, which you change as any value (lesson
5).

## Take out a whole passage

To take out a longer passage, you do not have to cut it first.  You tell
MixLab where it starts and where it ends:

1. Type `:splice-out` and press Enter.  MixLab asks where the passage starts, with
   a list of the markers.
2. Press Space to play, and Space again to pause where the passage starts.  A line
   named "Here" is now selected, with the time of this place.  To correct it, Insert goes
   back by one second and Delete goes forward by one second.
3. Press Enter to choose this place.
4. MixLab asks where the passage ends.  Find the end in the same way, and press
   Enter.

The passage is taken out of this track, and what follows plays earlier.  If you
change your mind before the last Enter, press ESC: nothing is cut, and you are
back where you were.

If you have markers at these places (lesson 4), choose them in the list with the Up
and Down arrow keys instead.  Each time you select one, you go to that place, so
you can press Space to hear it.

## Save

Type `:save` and Enter.  The project now says which parts of the
recording play, and where.  The recording file stays whole: you can
always come back on a cut.

## What you learned

- `x` cuts the track where you are; the track becomes pieces, listed
  in a screen of their own.
- `d` twice takes a piece out and closes the gap; Shift+D twice leaves
  a gap.
- `:hear-join` and `:tune-join` check and fix a join by ear.

Next: [Lesson 14: Replacing a sentence](14-comping.md).
