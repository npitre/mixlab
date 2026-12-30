# Lesson 4: Markers

A marker is a named place in the song: the first chorus, the guitar
solo, the last note.  Markers let you jump around quickly, and later
they say where things change in the mix (lesson 8).

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Drop a marker while listening

Play the song.  When the first chorus starts, press the new marker key.  This
is the key just above Enter, `\` on many keyboards; if yours has no key there,
see [below](#the-new-marker-key).  A marker is made where you heard the music
at that moment, named "Marker" and a number.

The right moment is easier to catch when the song plays slower, or
backward, or when the passage repeats ([lesson 2](02-listening.md)).
The new marker key works the same way then: the marker goes
where you heard the music.

## The new marker key

The tracks view tells you which key it is: the line of keys near the bottom of
the screen says, for instance, "\ new marker".

On many keyboards, this is the key just above Enter.  But on others, Enter is
two rows tall, often shaped like an L upside down, and there is no key above
it.  The key that MixLab expects may then be hard to find, or to type.

You can choose the key yourself:

1. Type `:set-marker-key` and Enter.  A screen opens, and says which key it is
   now.
2. Press the key you want.  A good choice is one that is close to Enter, and
   easy to find with your fingers.

MixLab remembers it for all your projects.  If you changed your mind, press
ESC, and the key stays as it was.

Not every key can be chosen.  The letters A to Z, digits, Space, Enter, the arrow keys and
the keys that MixLab already uses are refused: the status line says so, and
you can press another one.

## See the markers

Press the Right arrow key to go from the tracks to the markers view
([lesson 1](01-getting-around.md)).  It lists the markers in time
order, between a Start row and an End row.  Stay in this view for the
rest of the lesson.

Play the song, and watch the selection: as the playback goes past a
marker, that marker is selected.  While it plays, press the Down and Up
arrow keys: each press selects the next or the previous marker, and
the playback jumps there.

Markers are numbered in time order, so a marker made between two
others takes their numbers along: the numbers always follow the song.

## Name it

Select your marker, type `:rename` and Enter.  The name it has is
offered: press Ctrl+U to erase it, then type "Chorus 1" and Enter.  The header now says "Chorus 1" whenever you are there.

## Give it a quick key

The digits 0 to 9 jump to markers from anywhere.  To put one on your
marker, select it, press `b`, then a digit, say `3`.  From now on, `3`
brings you to Chorus 1.

## Very fine placement

Even dropped while the song plays slowly, a marker can be off by a few
milliseconds.  To place it to the millisecond, select it and press
`f`.  The fine-tune screen opens, and a one-second loop plays just
after the marker (press Space to start it if the song was paused).
The keys that move in time now move the marker by very small steps:

- Insert and Delete move the marker 1 millisecond earlier or later.
- Home and End move it by 10 milliseconds.
- PageUp and PageDown move it by 100 milliseconds.
- The Left and Right arrow keys choose whether the loop plays just
  after the marker, across it, or just before it.  It starts after:
  the Left arrow key moves it across, then before, and the Right arrow
  key brings it back.

The loop starts again at every move, so you hear the result at once.
Press Enter to keep the new place, or ESC to put the marker back where
it was.

## Move a marker far away

The fine-tune screen moves a marker by small steps.  When a marker is
far from its place, a few seconds or more, move it in one go:

1. Select the marker and press Enter: the marker's screen opens.  It
   stays on this marker, wherever the playback goes, until you leave
   it.
2. Find the right place with the usual keys: play, pause, the keys that
   move in time, slower or backward.  The header shows where you are.
3. Press `h`: the marker moves to where you are now.
4. Press the Left arrow key to come back to the markers view.

The marker keeps its name and its quick key.  If it was a little off,
finish with `f`.

## Remove it

Select it and press `d` twice.

## Try it

Mark every chorus and the guitar solo, name them, and give the choruses
quick keys.  Then go from one to the next with Tab.

## What you learned

- The new marker key drops a marker where you hear the music.
- The markers view lists them; the Up and Down arrow keys go from one
  to the next; `:rename` names them.
- `b` and a digit give a marker a quick key.
- `f` moves a marker by ear, to the millisecond; `h` on its screen
  moves it to where you are.

Next: [Lesson 5: Effects](05-effects.md).
