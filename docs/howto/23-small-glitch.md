# Lesson 23: Removing a small glitch

You play your mix, and somewhere there is a small glitch, shorter than a
beat.  You solo the tracks one after the other: each of them sounds
clean.  Yet the glitch is there each time you play the mix.

This happens when two ordinary sounds fall on the same instant.  In the
example of this lesson, a cymbal is struck in the middle of a sung "s".
Each is fine by itself, but together the ear no longer hears a cymbal
and a voice: it hears an "s" that bursts.

[Lesson 20](20-fixing.md) fixed an accident of half a second on one
track.  Here you first have to find which tracks make the glitch, and
then lower them for a few hundredths of a second only.

If your own mixes have no such glitch, practise on the demo song, "Go Go
Go" ([lesson 1](01-getting-around.md)): choose one cymbal hit, and
lower it on both overheads.  It will not disappear completely, because
the other microphones on the stage heard it too.

## Find which tracks make it

A solo cannot help here, since the glitch needs more than one track.  Do
the opposite: take tracks away, until the glitch goes away too.

1. Play the passage, and press `r` just after the glitch.  Shorten the
   repeat to 2 seconds with `,` ([lesson 2](02-listening.md)).
2. On the master mix, press `b` on the Limiter, to hear the mix without
   it, then `b` again to put it back.  If the glitch was gone without it,
   the mix is too loud there: lower the master mix.  If not, go on.
3. In the tracks view, press `m` on a track.  If the glitch is still
   there, press `m` again and try the next one.  Muting a bus is
   faster, as it silences all its tracks at once.

In our example, the glitch goes away without the two overheads, the
microphones above the drums.  It is weaker without the lead vocal, but
does not go away.  So both take part, and the overheads are the ones to
lower: nobody will miss one cymbal hit, but a hole in the voice would be
heard.

Bring every track back before you go on: a mute holds for the whole
song.

## Two markers around it

1. Press `r` to stop repeating, and slow the playback down with
   Ctrl+Left.
2. Play the passage, and press the
   [new marker key](04-markers.md#the-new-marker-key) just before the glitch,
   then just after it.  They need not be exact: you will move them by
   ear in a moment.
3. Pause, and press Ctrl+Down to come back to the normal speed.
4. Press the Right arrow key to go to the markers view.  Name the
   markers with `:rename`: "Glitch" and "Glitch end".

## Lower the tracks between them

1. Select the Glitch marker, then press the Left arrow key to go back to
   the tracks view.
2. Select the first overhead and press Shift+U.  In the list of markers,
   the next one is selected, Glitch end.  Press Enter: this makes a stretch
   from Glitch to Glitch end.  (If a pan is what you changed last, press `=` then
   `-` before Shift+U.)
3. Press `-` six times: 6 dB lower.
4. Do the same on the other overhead.  Both are now in the same
   stretch.

## Very short ramps

A stretch goes to its value and back in a fifth of a second.  That is
longer than the whole glitch, so the volume would not have the time to
go down.

1. Press the Right arrow key, then Enter on the Glitch marker.  Its
   screen shows the stretch, with its two ramps.
2. Press Enter on "Entry ramp", type `0.01` and press Enter: one
   hundredth of a second.
3. Do the same on "Exit ramp".

## Fine-tune both markers by ear

The dip is there, but probably a little early or late.  This is where
your ear does better than any number on the screen:

1. Still on the marker's screen, press `f`, then Space: a one-second
   loop plays just after the marker.
2. Press the Left arrow key to put the loop across the marker, and `,`
   to shorten it to half a second.
3. Move the marker with Home and End, 10 milliseconds at a time, then
   with Insert and Delete, one millisecond at a time.  The dip moves
   with its marker and the loop starts again at each move, so you hear
   at once what each one does.
4. Press Tab: you are now on Glitch end, in the same screen.  Move it
   the same way.  Shift+Tab goes back to the first one.
5. When the glitch is gone, press Enter: both markers stay where you put
   them.  ESC would put both back.

Look for the shortest dip that removes the glitch.  If it starts too
early or ends too late, you take away some of the sounds around it.

## If a trace is left

Some of the glitch may still be heard.  In the markers view, select the
Glitch marker, go back to the tracks view, and lower both overheads some more: 12 dB, then 20 dB if
needed.  A cymbal has very high sounds that a voice does not cover, so
it can take more than you expect.

Then play the song from a few seconds before.  The
glitch should be gone, and you should not notice that anything was done.
If you now miss the cymbal, raise the overheads again, and lower the
voice a little in the same stretch instead.

## What you learned

- A glitch that no track makes alone can come from two ordinary sounds
  at the same instant.
- To find them, mute instead of soloing.
- A stretch between two close markers, with ramps of 0.01 second,
  lowers a track for an instant.
- `f`, then Tab, fine-tunes both markers by ear in one go.

Next: [Lesson 24: When things go wrong](24-trouble.md).
