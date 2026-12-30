# Lesson 20: Fixing a few seconds

A live recording has small accidents: a backing singer comes in too
early, a note goes flat, a cough lands in a quiet verse.  Most of them
can be fixed in the mix, on just the few seconds where they happen, and
the rest of the song does not change.

The method is always the same: a marker where the accident starts, a
marker where it ends, and a stretch between them, as in
[lesson 8](08-automation.md).  In this lesson, you do it twice: first to
make a shout softer, then to correct the pitch of a line.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).  Its musicians did nothing wrong, so
we have to pretend a little.

## Listen to the accident

At the start of the solo, the singer shouts "Come on, Dee!".  It is part
of the fun, but say that you find it too loud.

1. Press `g`, type `1:50` and press Enter, to go to the start of the solo.
2. Press Space to play, and listen for the shout, three seconds later.  Press
   Space again to pause.
3. Which track is it on?  Select the Lead vocal, press `s` to hear it alone,
   and play the same passage again.  It is there.  Press `s` again to
   hear the whole mix.

In your own recordings, you will not always know which track it is.  While a
track is soloed, the Up and Down arrow keys go from one to the next, so
you can listen to each in turn.

## Put a marker on each side

1. Press the Right arrow key to go to the markers view.
2. Press `g`, type `1:53.05` and press Enter.  This is just before
   "Come".
3. Press the [new marker key](04-markers.md#the-new-marker-key).
4. Type `:rename` and Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type `Fix 1`, and press Enter.
5. In the same way, make a marker at `1:54`, just after "Dee", and name
   it `Fix 1 end`.

You now know these times because the lesson gives them.  To find them
yourself, slow the song down with Ctrl+Left, and make each marker roughly
where it goes while you listen.  Then press `f` on each to place it exactly:
[lesson 6](06-by-ear.md#place-a-marker-exactly) shows how.

## Make it softer

1. Press the Left arrow key to go back to the tracks view, and select the
   Lead vocal.
2. Press `g`, type `fix 1` and press Enter.  Two markers have these
   words, but the name in full is the one you want.
3. Press Shift+U.  MixLab asks until which marker, with a list of those that
   follow.  The next one, Fix 1 end, is selected: press Enter.
4. Press `-` twelve times.  The status line gives the volume, then the
   word "stretch" and the numbers of the two markers: only this second of
   the track becomes softer.  (If it speaks of the pan, press Ctrl+Z, then
   `=` and `-`, and start again from step 3.)

Listen: press `g`, type `1:50` and press Enter, to go back to a few seconds
before the shout, then press Space to play.  The shout is
still there, but far behind the band.  You also hear a little of it
in the other microphones, since everybody played in the same room.

Want it softer, or not that much?  Press `g`, type `fix 1` and press
Enter to be inside the stretch again, then press `-` or `=`.

## How fast it goes down and up

The volume does not change at once: it takes a fifth of a second to go
down, and as long to come back.  This is called a ramp.  You can see
both ramps on the marker's screen:

1. In the markers view, select Fix 1 and press Enter.
2. Go down with the Down arrow key.  Below the stretch are the two ramps:

   ```
     Stretch M2-M3: values
       Entry ramp  outer 0.2s (default)
       Exit ramp   inner 0.2s (default)
   ```

"Outer" and "inner" say on which side of the marker the ramp is.  The
entry ramp is outer: it comes before Fix 1, so the volume is already down
when the shout starts.  The exit ramp is inner: it comes before Fix 1
end, so the volume is already going up while the singer finishes "Dee".

Let us make it wait until the word is over:

1. Go down to "Exit ramp" and press `o`, for outer.  The volume now stays
   down until Fix 1 end, and only then comes back.
2. Press Enter, type `0.05` and press Enter.  The ramp now takes 50
   milliseconds, a twentieth of a second.
3. Go up to "Entry ramp", press Enter, type `0.05` and press Enter.

Short ramps matter when the accident itself is short.  For a click or
a cough that lasts a tenth of a second, a ramp of a fifth of a second
would never have the time to go all the way down.
[Lesson 23](23-small-glitch.md) is about these.

Press the Left arrow key twice to go back to the tracks view, and listen
again.

## Correct a note

A pitch corrector moves each sung note to the nearest right note.  This
section uses x42-Autotune, a free plugin.  If MixLab does not list it
below, see [RECOMMENDED_PLUGINS.md](../RECOMMENDED_PLUGINS.md) to install
the x42 plugins.

Say that the first line of the song is a little out of tune: "I used to
take the long way round when the mountain was too tall".

### Mark the line

It starts at the marker Vocals 1, so you only need one more:

1. Press the Right arrow key to go to the markers view.
2. Press `g`, type `0:15.95` and press Enter.
3. Press the new marker key, then name this marker `Fix 2 end` with
   `:rename`, as you did above.
4. Press the Left arrow key to go back to the tracks view.

### Add the corrector

1. Select the Lead vocal and press Enter to open it.
2. Select Volume/Gain, the first effect, and press `a`.
3. Type `autotune scales`, and wait until "x42-Autotune (scales)" is
   listed.  Press Enter.  It is added right after the volume.

It must come before the Pan.  The voice was recorded with one microphone, so
it is one sound; after the pan, it is two, one for the left and one for the
right, and the corrector would have to correct both.

### Switch it off, then on for the line

You do not want it on the whole song, only on this line.  So you switch it
off everywhere, and then on between the two markers:

1. Press Enter on x42-Autotune to list its parameters.
2. Press the Down arrow key until you are on the last one, "On: on".
3. Press Enter: it now says "off".  The corrector does nothing any more.
4. Press `1` to go to Vocals 1.
5. Press Shift+U.  The next marker, Fix 2 end, is selected: press Enter.
6. Press Enter on "On" again.  It says "on", with "stretch M1-M2" below it:
   it is on for this line, and off for the rest of the song.

Every effect that you add has this On, as its last parameter.  It is not
the same as `b`, which switches an effect off for the whole song.

### Tell it the scale

A song uses some notes and not the others: this is its scale.  This song
is in E major.  The corrector must know it, or it may pull a flat note to
the wrong neighbour.  First, hear what the wrong scale does:

1. Press the Up arrow key once, to go to "Scale".
2. Press Enter to open the list of scales.  Type `eb major` and press
   Enter.
3. Press `s` to hear the voice alone.  Press `1` to go to Vocals 1, where the
   line starts, then Space to play.  The whole line is wrong, and somewhat
   funny.  After the marker, the voice is itself again.
4. Press Space to pause.  Press Enter on Scale again, type `e major` and press
   Enter.
5. Press `1` to go back to the start of the line, then Space to play.  The
   voice sings the right notes.  With such a
   good singer, the difference is small, and that is as it should be.
6. Press `s` to hear the whole mix again.

### Make it gentler

The corrector can also take away what makes a voice alive: its vibrato,
and how it slides from one note to the next.  Two parameters
help:

- **Correction** says how much it corrects: 1 is all the way, 0 is not
  at all.  Try 0.6: press Enter on it, type `0.6` and press Enter.
- **Filter** says how fast it reacts.  A higher value is slower, and lets
  more of the vibrato through.

Keep what sounds the most natural.

### If you have another version of it

Some versions of the x42 plugins have no "(scales)" one.  Take "x42-Autotune"
then.  Instead of Scale, it has the twelve notes, C to B, each on or off.
Switch off the ones that are not in the scale, by pressing Enter on each.  For
E major, they are C, D, F, G and A#.

## Look after your fixes

After a while, you may have many.  The markers view lists them all, with
the names that you gave.  In the Stretches column, `-> 4` on the row of
Fix 1 is its stretch, until marker 4.

To remove a fix:

1. In the markers view, select the marker where it starts, and press
   Enter.
2. Go down to the line "Stretch" and press `d` twice.

Ctrl+Z brings it back.

## What you learned

- Two markers around an accident, and a stretch between them, fix it
  there and nowhere else.
- An outer exit ramp lets the volume come back only after the end, and
  short ramps suit short accidents.
- A pitch corrector goes before the Pan.  Its On is off for the song, and
  on for the line to correct.
- It needs the scale of the song.

Next: [Lesson 21: Making room for a sound](21-ducking.md).
