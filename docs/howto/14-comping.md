# Lesson 14: Replacing a sentence

You listen to your reading again, and one sentence sounds flat.  You do
not have to record everything again.  In this lesson, you read that
sentence once more, and MixLab puts it in the place of the old one.
You can read it as many times as you like, and keep the best.

Putting together the best parts of several takes is called comping.  A
take is one recording, from the moment you start it to the moment you stop
it.

This lesson goes on from [lesson 13](13-cutting.md), with the reading that
you recorded and cut.  Open it:

```bash
mixlab reading.mixlab
```

## Mark the sentence

MixLab must know where the sentence starts, and where it ends.  You say it
with two markers ([lesson 4](04-markers.md)).

1. Press the Right arrow key to go from the tracks view to the markers
   view.
2. Press Space to play, and choose a sentence to replace.  Pause with Space
   when you know which one.
3. Go back to a few seconds before it: Home goes back 8 seconds, and Insert
   one second.  Press Space to play.  When you hear the pause just before the
   sentence, press the [new marker key](04-markers.md#the-new-marker-key).
   Let it play, and press the key again in the pause just after the sentence.
4. Press Space to stop.  There are two new markers in the list.  Select
   the first one with Up or Down, type `:rename` and Enter, press Ctrl+U
   or Backspace to erase the name offered, type `Redo start`, and press
   Enter.
5. Do the same with the second one, and name it `Redo end`.

Both markers should be in a silence, somewhere between two sentences.  The
exact place does not matter, as long as no word is cut.  To check, select
"Redo start" and press `f`, which opens a screen to place it by ear, then
Space.  One second of sound plays over and over, just after the marker: you
should hear a short silence, then the first word.  Press the Left arrow key
twice, and you hear what is just before the marker: the end of the sentence
before.  If the marker is in a word, move it: on this screen, Home and End
move the marker 10 milliseconds earlier or later.  Press Enter to keep it
there.

Do the same for "Redo end".  If the sound still plays after that, press
Space to stop it.

## Read it again

Read these steps to the end before you start, because the recording begins at
once.

1. Press the Left arrow key to go back to the tracks view, and select
   the Reading track.
2. Press `g`, type `redo start` and press Enter.
3. Press Shift+P.  MixLab goes back four seconds, and plays.  You hear the
   sentence before the one to replace: listen to its pace and its tone, to
   go on in the same way.
4. Then comes a silence.  It is your turn: read the sentence.
5. Wait.  When you hear your old voice again, with the next sentence,
   press Space to stop.

You are back at the marker, and the new sentence is in place.  Look at the
track: it now says that it is made of pieces.  One of them plays your new
recording.

To listen, press Home to go back 8 seconds, then Space to play.  Press Space
again to stop.

## Not good enough?  Try again

- **You did not like it**: press Shift+P again.  MixLab remembers which
  sentence it was, so you do not even have to go back to the marker.
- **You stumble while you read**: press Shift+P at once, without stopping.
  MixLab forgets that try, goes back four seconds, and starts over.

Do it now, even if you were happy with the first one: you need two or
three takes for what follows.

## Choose the best one

Each time you recorded, the new take replaced the one before.  But none of
them is lost.  To compare them:

1. In the tracks view, select Reading.
2. Press `g`, type `redo start` and press Enter.
3. Type `:comp` and press Enter.  MixLab asks where the passage starts, with a
   list of the markers.  "Redo start" is selected, because you are there: press
   Enter.
4. MixLab asks where the passage ends.  The next marker, "Redo end", is selected:
   press Enter.  Another list opens, and the sentence plays over and over, with
   one second before and after it:

   ```
   > As it is (3 pieces) (now)
     Take 1, 9 min 12 s ago
     Take 2, 2 min 5 s ago
     Take 3, 48 s ago
     Another file...
   ```

   The first line is what plays there now.  Take 1 is your first recording,
   the whole reading.  The others are your new tries, and the latest
   one is the last.  You may see more lines than here, if you cut the
   reading in lesson 13.
5. Press the Down arrow key: you hear the next take in the same place.  Go up
   and down as often as you like.  You hear each one between the sentences
   that surround it, which is the best way to judge.
6. When the one you prefer is selected, press Enter.  ESC would have left
   everything as it was.

If a line says "only until" and a time, you stopped that recording before the
end of the passage.  It does not matter if you had finished the sentence.

The sound goes on after you press Enter.  Press Space to stop it.

## When the new sentence is longer

So far, the new sentence had to fit in the place of the old one.  If you
read more slowly, or if you change the text, its end is cut off.  In that
case, take the old sentence out completely, record the new one apart,
and insert it.  What follows then comes later, by as much as needed.

Try it on the same sentence, for practice.

### Take the old one out

1. In the tracks view, select Reading and press Enter to open it.
2. Press `g`, type `redo start` and press Enter.
3. Type `:splice-out` and press Enter.  As with `:comp`, MixLab asks where the
   passage starts: "Redo start" is selected, so press Enter.
4. It then asks where the passage ends: "Redo end" is selected, so press Enter.
   All that is between the two is taken out, and what follows comes earlier to
   close the gap.

Play from a little before: the sentence is gone.

### Record the new one after the end

1. Press the Left arrow key to go back to the tracks view, then the Right
   arrow key to go to the markers view.
2. Press the Down arrow key until "End", the last row, is selected: you
   are at the end of the reading.  Press End to go 8 seconds further.
   There is nothing there, so nothing else plays while you record.
3. Press Shift+R.  Wait a second, read the new sentence, wait a second, and
   press Shift+R to stop.

This recording is a track of its own.  Press the Left arrow key to go back
to the tracks view: it is there, named "Reading take 1" or something like
it.

### Insert it

1. Select Reading and press Enter to open it.
2. Press `g`, type `redo start` and press Enter.  This is where the old
   sentence was.
3. Type `:insert-take` and press Enter.  MixLab asks which take: select
   the one you just recorded, which is the first of the list, with the
   Down arrow key, and press Enter.

The status line says that it is inserted, and by how much what follows is
now later.  Play from a little before.  The new sentence is there, but with
too much silence around it.

### Cut the silence around it

This is what you did in lesson 13:

1. In the Reading track, go up to the Pieces line with the Up arrow key, and
   press Enter.  The list of pieces opens.
2. Go to just before the first word of the new sentence.  Play and pause
   to find it, and use Insert and Delete to go back and forward by one
   second.  Press `x` to cut there.
3. The piece after the cut is now selected.  The silence is the piece before
   it: press the Up arrow key, then `d` twice.
4. Go to just after the last word of the new sentence, and press `x`.  This
   time, the piece that is selected is the silence: press `d` twice.

Play it all again.  If a pause is now too short, press Ctrl+Z until the
silence is back, and leave a little more of it.

### Tidy up

The track "Reading take 1" still plays, after the end of the reading.  You
do not need it any more:

1. Press the Left arrow key twice, to go back to the tracks view.
2. Select "Reading take 1" and press `d` twice.

The recording itself stays in the `takes` folder, so Reading still plays
its sentence.

## If you hear where it was put in

Listen once more to the whole passage.  If a breath is cut, or if the new
sentence starts too soon after the one before, move the join by ear, as
in [lesson 13](13-cutting.md#listen-to-a-join-and-fix-it): in the list of
Reading's pieces, select the piece that starts at the join, and type
`:tune-join`.

A new sentence can also be louder or softer than the rest, if you were not
at the same distance from the microphone.  Each piece has a volume of its
own: press Enter on it in the list of pieces, then set its Volume/Gain, as in
[lesson 5](05-effects.md#set-an-effect-its-parameters).

Then type `:save` and press Enter.

## What you learned

- Two markers, in the silence before and after, say which sentence to
  replace.
- Shift+P records it again, and puts it in place.  Press it again to
  try again.
- `:comp` lets you hear all your takes in place, and keep the best.
- `:splice-out`, then `:insert-take`, replace a sentence with one of
  another length.

Next: [Lesson 15: Joining two recordings](15-joining.md).
