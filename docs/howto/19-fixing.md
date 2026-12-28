# Lesson 19: Fixing a few seconds

A live recording has small accidents: a backing singer comes in too
early, a note goes flat, a cough lands in a quiet verse.  Most can be
fixed in the mix, on just the few seconds where they happen.  This
lesson shows how, with what lessons 6 and 8 taught: markers placed by
ear, and stretches between them.

Take a recording of your own, or practise on the demo song, "Go Go Go"
([lesson 1](01-getting-around.md)).

## Mark the accident

Find the accident and put two markers around it: one where it starts,
one where it ends.  Name them so that you find them again: "Fix 1" and
"Fix 1 end".

Place them exactly, by ear ([lesson 6](06-by-ear.md)): `f` on each,
slowed down with Ctrl+Left, and played backward with Backspace to hear
exactly where the wrong note starts and stops.

## A dip: lower a voice for a moment

The backing singer came in half a second early.  Make that half second
quieter:

1. Go to the Fix 1 marker.
2. Select the backing singer's track and press Shift+U, then Enter: a
   stretch until the next marker, Fix 1 end.  (If a pan is what you
   changed last, press `=` then `-` before Shift+U, so that it is about
   the volume.)
3. Press `-` until the early entry no longer stands out.

Play it.  The change in and out takes a fifth of a second by default,
too slow for half a second: the dip has no time to go down.

## Quick ramps

Open the markers view, select Fix 1 and press Enter.  Its screen shows
the stretch, with its two ramps:

```
  Stretch M5-M6: values
    Entry ramp  outer 0.2s (default)
    Exit ramp   inner 0.2s (default)
```

- Enter on a ramp sets its duration: type `0.05` for 50 milliseconds.
- `o` puts a ramp outside the stretch, `i` inside it.  An outer entry
  ramp is done by the first marker; an outer exit ramp starts at the
  second.  With both outer, the stretch's whole length is at its value:
  what you want for a dip.

Set both ramps outer, at 0.05 s, and play it again.

## Correct a note

A pitch corrector moves a sung note to the nearest note of the scale.
x42-Autotune is one; it comes with the x42 plugins (see
[RECOMMENDED_PLUGINS.md](../RECOMMENDED_PLUGINS.md) to install them).

Add it to the singer's track: select Volume/Gain, press `a`, type
`autotune`, and press Enter.  It comes right after the volume, before
the Pan, and that is where it belongs.  A voice recorded with one
microphone is mono: one channel.  A pan that puts it off centre makes
it stereo, with a left and a right channel.  A pitch corrector placed
after such a pan works on each channel apart: two copies, each
following the pitch on its own, for twice the work.  Before the pan,
it works once, on the voice itself.  If it landed after the Pan, move
it up with Shift+Up ([lesson 5](05-effects.md)).

Then switch it off for the whole song: open its parameters, go down to
the last one, On, and press Enter: it says off.  Every effect added to
a track has this On; unlike the bypass (`b`), which holds everywhere,
it can change along the song.

At the fix:

1. Go to the Fix 1 marker, open the corrector's parameters, select On,
   press Shift+U, then Enter: a stretch until Fix 1 end.  Press Enter
   to switch it on: it corrects only there.
2. The corrector should only pull towards the notes of the song's
   scale.  Its parameters list the twelve notes, C to B, each on or
   off.  Select one, press Shift+E until the status line names the
   stretch, then switch it off: it is off during the fix only.  Do
   the same for each note outside the scale.

A Correction between 0 and 1 corrects gently: full correction can take
away the voice's expression and vibrato.  Filter smooths the correction
while the note stays the same.

## A singer flat for a whole song

When a singer is a little flat for a whole song, the corrector's Offset
raises everything a little, in semitones: a stretch from the song's
marker to the next one, with Offset at 0.25, raises that song by a
quarter of a semitone, and leaves the others alone.

## Keep track of your fixes

The markers view lists every fix with its name; the Stretches column
shows which markers start one.  A fix you no longer want: select its
first marker, open it, select its stretch, and press `d` twice.

## What you learned

- Two markers placed by ear frame an accident.
- A stretch between them fixes it there only.
- Short, outer ramps make a quick dip.
- A pitch corrector goes before the Pan; it is off for the song, and
  switched on for a fix.

Next: [Lesson 20: Making room for a sound](20-ducking.md).
