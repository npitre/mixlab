# Lesson 14: Replacing a sentence

You listen to your reading again, and one sentence sounds flat.  Rather
than record everything again, you record that sentence alone and put
it in place of the old one.  Putting together the best parts of several
takes is called comping.

This lesson goes on from [lesson 13](13-cutting.md).

## Mark the sentence

Put a marker where the sentence starts and one where it ends, as in
[lesson 4](04-markers.md): the new marker key, then `f` to put each
exactly in place.  Rename them "Redo start" and "Redo end" if you like.

## Make room for the new reading

Open the Reading track (Enter), then the list of its pieces (Enter on
its Pieces line).  Go to the first marker and press `x`, then go to the
second marker and press `x` again: the sentence is now a piece of its
own.  Select it and press Shift+D twice.  It is taken out, and its
place is left silent.

Play across it: you hear the sentence before, a silence as long as the
old sentence, then the sentence after.

## Record the new reading

1. Go a few seconds before the silence: the sentence before it is a
   good lead-in.
2. Press Shift+R.  The reading plays, and you are recorded.
3. When the silence comes, read the sentence again, at about the same
   pace as before: the silence is as long as the old reading.
4. Press Shift+R to stop when the next sentence has started.

The new recording is a track of its own, "Reading take 1", next to
Reading.  Press Left twice, to leave the list of pieces, then the
track: you see it in the tracks view.

## Put it in place

1. Select Reading again and press Enter.
2. Go to the first marker, for instance with `g` and its number.
3. Type `:comp` and Enter.  MixLab asks from which take to play the
   passage between this marker and the next, and lists the other
   tracks:

   ```
   Reading take 1: takes/Reading-take-1-1.flac, at 0:21.300
   Another file...
   ```

4. Choose "Reading take 1".  The status line says "Reading: 0:23.000
   to 0:26.500 from takes/Reading-take-1-1.flac".

Play across it: the new sentence plays between the old ones.  Its
joins fade with equal power, which keeps the loudness even between two
different recordings.

## Tidy up

The "Reading take 1" track still plays in full, over everything.  In
the tracks view, select it and press `d` twice to delete it.  Its file
stays in the `takes` folder, and the piece you put in place still plays
it.

## Fix the joins

In the list of Reading's pieces, select the new piece, then the piece
after it, and use `:hear-join` and `:tune-join` on each, as in lesson
13, until the sentence comes in and goes out naturally.

## Another way: insert it

The new reading above must fit in the old one's place: read more
slowly, its end is cut off where the next sentence starts.  When it
does not fit, or when you would rather record the new reading on its
own, insert it instead.  Start from the reading as it was before this
lesson: Ctrl+Z takes you back.

1. Take the old sentence out with `d` twice, as in lesson 13: the gap
   closes.  You are now where it was.
2. Go after the end of the reading, press Shift+R, read the sentence
   again, and press Shift+R to stop.  It becomes the "Reading take 1"
   track.
3. Go back to where the old sentence was, open Reading, and type
   `:insert-take`.  Choose "Reading take 1".  The whole new recording
   plays there, and everything after it plays later by its length:

   ```
   Reading: takes/Reading-take-1-1.flac inserted at 0:23.000, what follows 4.200 s later
   ```

4. The new recording has silence before and after the sentence.  Cut it
   away as in lesson 13, in the list of Reading's pieces: `x` where the
   sentence starts, `d` twice on the silent piece before it; then `x`
   where it ends, and `d` twice on the silent piece after it.
5. Delete the "Reading take 1" track, as above.

Nothing has to fit: the reading takes the room it needs.

## Takes recorded elsewhere

"Another file..." in the list opens the file browser: a recording made
with another program can be comped in the same way.

## What you learned

- Shift+D twice leaves a place for a new reading.
- Shift+R records it, playing the reading before it as a lead-in.
- `:comp` plays a passage from another take.
- `:insert-take` plays a take whole where you are, and makes room for it.

Next: [Lesson 15: Recording along a song](15-overdubs.md).
