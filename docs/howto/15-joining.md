# Lesson 15: Joining two recordings

A concert fills the two sides of a cassette.  A recorder was changed in the
middle of a talk.  You have two files, and the second one starts a little
before the first one ends: the same moment is on both.  In this lesson you
make one recording of them, so that nobody hears where one takes over from
the other.

It goes in three steps:

1. You play the two together.  They are not quite in time with each other,
   so you hear an echo.
2. You move the second one until the echo is gone: the two are now in time.
3. You choose a place where the second one takes over from the first.

## Two files to practise with

If you have two such recordings, go to the next section.  If not, make them
from the demo song, "Go Go Go": two exports of the same song, one of its
beginning and one of the rest.  Open the song as in
[lesson 1](01-getting-around.md).

First, the beginning:

1. Type `:export` and Enter.  The export screen opens, as in
   [lesson 11](11-exporting.md).
2. Go up to the End line with the Up arrow key and press Enter.  Type
   `1:10.1234` and Enter.
3. Go down to the File line and press Enter.  Press Ctrl+U to erase the name
   offered, type `tape-a`, and press Enter.
4. Go down to the Export line and press Enter.  Wait until the status line
   says "Exported to tape-a.flac".

Then the rest, which starts about ten seconds before the first one ends:

1. Type `:export` and Enter again.
2. On the Start line, press Enter, type `1:00.377`, and press Enter.
3. On the End line, press Enter.  In the list, go down with the arrow keys to
   the last line, "The end of the project", and press Enter.
4. On the File line, press Enter, press Ctrl+U to erase the name offered,
   type `tape-b`, and press Enter.  This second file needs a name of its own:
   with the same name, it would replace the first one.
5. On the Export line, press Enter, and wait until it is done.

These odd times are on purpose.  With real recordings, nothing falls on a
whole second, and you find the right place by ear.  So forget the numbers
now!

Type `:quit!` and Enter.  This leaves MixLab without saving, so that the demo
project stays as it was.

## Open the two recordings

The two files are beside the demo project.  Go there, and start MixLab
without a project:

```bash
cd demos/nicki-bluhm
mixlab
```

With recordings of your own, go to their directory instead.

1. Press `a`, to add a track.  A list of files opens.  Type `tape-a` to find
   the first file, and press Enter.
2. Press `a` again, type `tape-b`, and press Enter.
3. Type `:save-as` and Enter.  Press Ctrl+U to erase the name offered, type
   `tapes`, and press Enter.

You have two tracks, "tape a" and "tape b", and both start at 0:00.  Press
Space and listen for a moment.  It is a mess: the beginning of the song and
a passage from a minute later play at the same time.  Each file is fine, but
the second one is not in its place yet.  Press Space to stop.

## Put the second one roughly in its place

The second recording must start later: at the moment of the first one where
it began.  To find how much later, look for one sound that is on both
recordings, such as a drum stroke, a word or a cough.

First, find it at the beginning of the second recording:

1. Select "tape b" with the arrow keys and press `s`.  This is the solo: you
   hear "tape b" alone.
2. Press `g`, type `0` and press Enter, to go to the start.
3. Press Space to play.  When you hear a sound that is easy to recognize, in
   the first seconds, press Space again to pause.
4. Read the time at the top of the screen, and write it down.  Let's say
   that it is 0:04.200.

Then, find the same sound near the end of the first recording:

1. Select "tape a".  The solo follows the selection: you now hear "tape a"
   alone.
2. Go near its end.  For the practice files, press `g`, type `1:00` and
   press Enter.
3. Play, and pause on the same sound.  Insert goes back one second if you
   missed it.
4. Read the time again.  Let's say that it is 1:04.600.
5. Press `s` to end the solo.

The same sound is roughly at 0:04.2 in one and at 1:04.6 in the other.  The
difference is about 1:00.4, one minute and 0.4 second: this is how much later
"tape b" must start.  A track has a setting for exactly that, its *offset*:

1. Select "tape b" and press Enter, to open its screen.
2. Press the Up arrow key until you are on the Offset line, and press Enter.
3. Erase the offset that is there, with Ctrl+U or Backspace.
4. Type `1:00.4` and press Enter.

MixLab shows it in seconds: "tape b: offset +60.400 s".

Your own difference may be 0.2 or 0.3 second off, because nobody presses
Space at the perfect moment.  That is fine: the next step corrects it.

## Shorten the echo by ear

Listen to where you are now.  Press `g`, type `1:03`, press Enter, then press
Space.  You hear the same music from both recordings, one slightly after the
other: an echo.  Press Space to stop.

The echo is the distance left between the two.  You will now move "tape b" by
small steps, and the echo tells you whether you are getting closer.

1. You are still on the screen of "tape b".  Go to the middle of the passage
   that is on both recordings: press `g`, type `1:05`, and press Enter.
2. Press `f`, for fine-tune.  A new screen opens, and says "Tuning the offset
   of tape b".
3. Press Space.  One second of music plays over and over, from both
   recordings.  If there is nothing clear in this second, press `.` for a
   longer passage, and `,` for a shorter one.
4. Press PageUp: "tape b" now plays 100 milliseconds earlier.  Is the echo
   shorter?  Then you are going the right way.  Is it longer?  Then go
   the other way, with PageDown.
5. When a step of 100 milliseconds is too much, continue with Home (10
   milliseconds earlier) and End (10 milliseconds later).
6. At some point, you no longer hear two sounds.  You hear only one, but it
   seems hollow, as if it came through a tube.  You are a few milliseconds
   away.  You may try Insert and Delete, which move "tape b" by 1
   millisecond.
7. Press Enter to keep this offset.  The song goes on playing: press Space
   to stop it.

It does not have to be perfect.  MixLab will find the exact place later, if
you are within 20 milliseconds.

Two cassette players rarely turn at exactly the same speed.  With real
cassettes, the echo may come back a few seconds before or after the place
where you tuned it.  Do not worry: only one of the two will be heard there.
What counts is that they are together at the place where one takes over from
the other.

## Mark where the second one takes over

The two recordings are now in time, but both are heard during the overlap,
and there are still two tracks.  You want "tape a" up to a certain moment, and
"tape b" from there to the end.  Put a marker at the place where "tape b" takes
over.  Markers are the named places of [lesson 4](04-markers.md).

1. Press the Left arrow key to go back to the list of tracks.
2. Press `g`, type `1:05` and press Enter.  This is the place where you tuned
   the echo, so the two are in time there.
3. Press the new marker key.  It is the key just above Enter, `\` on many
   keyboards.  If yours has no key there, lesson 4 shows how to
   [choose another one](04-markers.md#the-new-marker-key).  The status line says
   "Marker 1 at 1:05.000".

## Let the second one take over

The track "tape a" will become the whole recording.  From the marker to the
end, it will play the other file instead of its own.

First, silence the track "tape b": otherwise, you would hear this file twice,
once from each track.  Select "tape b" and press `m`, to mute it.

Now, change what "tape a" plays:

1. Press `g`, type `1:05` and press Enter, to be sure that you are at the marker.
2. Select "tape a" and press Enter, to open its screen.
3. Type `:comp` and Enter.  You used this command in
   [lesson 14](14-comping.md) to replace a sentence.  Here, it replaces all
   that follows the marker.
4. MixLab asks where the passage starts, with a list of the markers.  The one at
   1:05 is selected, because you are there: press Enter.
5. MixLab asks where the passage ends.  There is no marker after this one, so the
   only line is "The end of the project": press Enter.

   Another list opens, and the music plays by itself, from one second before the
   marker.  The list shows what "tape a" could play in this passage:

   ```
     Track tape b (tape-b.flac)
   > This track's tape-a.flac, only until 1:10.123 (now)
     Another file...
   ```

   The line marked "(now)" is what it plays at the moment: its own file,
   which stops at 1:10.
6. Press the Up arrow key to go to "Track tape b".  The music starts again,
   one second before the marker.  You hear "tape a", and one second later
   "tape b" takes over.
7. Press Enter to keep it.

The song goes on playing from there.  Let it play past 1:10, where "tape a"
used to stop: it now goes on to the end.  Press Space when you have heard
enough.

## Fit the join exactly

The place where one recording takes over from the other is called a *join*.
You tuned it by ear, and it may still be a few milliseconds off.  MixLab can
find the exact place by comparing the two sounds.

1. You are on the screen of "tape a".  Press the Up arrow key until you are on
   the Pieces line, and press Enter.  The track is made of two pieces now,
   one from each file:

   ```
     Piece           Start          End  File
     tape a 1     0:00.000     1:05.000  tape-a.flac
   > tape a 2     1:05.000          ...  tape-b.flac
         Offset: +60.380 s; fades in 10 ms, out 10 ms
   ```

2. Select the second piece, "tape a 2".  A join belongs to the piece that
   comes after it.
3. Type `:fit-join` and Enter.  The status line says what was done:

   ```
   tape a 2: its sound moved -3.0 ms to continue the piece before it (its
   offset: f tunes it by ear); the same sound on both sides: S-curve fades
   ```

   So the second recording was 3 milliseconds late, and it has been put
   right.  The last words say that MixLab recognized the same sound on both
   sides, and chose fades that keep the level even from one to the other.
4. Listen to the join: type `:hear-join` and Enter.  It plays over and over,
   from one second before to one second after.  You should not be able to
   tell where it is!
5. Press Space to stop, then `r` to end the repeat.

If the status line does not mention the same sound, the two recordings were
probably more than 20 milliseconds apart.  Press Ctrl+Z, the undo key, until
"tape b" is no longer muted.  Then shorten the echo again, and continue from
there.

## If you still hear where it changes

With two real recordings, the timing can be right, and the sound still
change at the join.

- **One is louder than the other.**  In the list of pieces, select the piece
  that is too loud or too soft, and press Enter to open its screen.  Press
  `=` to raise its volume and `-` to lower it, as you do for a track.
- **One has more hiss, or less treble.**  Make the change slower, so that it
  is less noticed.  Open the first piece, go to its Fade out, and set its
  length-ms to 500, half a second.  Then open the second piece, and do the
  same with its Fade in.  You set these as any value of an effect
  ([lesson 5](05-effects.md)).

## Remove the track you no longer need

Press the Left arrow key until you are back in the list of tracks.  "tape b" is
still there, muted.  You needed it to tune the echo, but it has no use any
more: the second piece of "tape a" plays the file by itself.  If you kept the
track and unmuted it by mistake, the echo would be back.  So delete it:

1. Select "tape b" and press `d`.  Nothing is deleted yet: MixLab asks you to
   press `d` again to confirm.
2. Press `d` a second time.  The track is gone.

Only the track is deleted.  The file tape-b.flac stays on the disk, and it
must stay there, because "tape a" plays it.

## Save, and make one file

1. Type `:save` and Enter, to save the project.
2. Type `:export` and Enter, then press Enter on the Export line.

You now have one file, tapes.flac, with the whole recording.  The two
original files have not been changed.

## What you learned

- The offset says how much later a recording starts.
- `f` tunes the offset by ear: move the track until the echo is gone.
- `:comp` makes a track play another recording for a passage.
- `:fit-join` makes two recordings of the same sound meet exactly, and
  `:hear-join` lets you check.
- `d` pressed twice deletes a track, but never its file.

Next: [Lesson 16: Recording along a song](16-overdubs.md).
