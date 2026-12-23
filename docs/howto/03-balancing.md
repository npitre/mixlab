# Lesson 3: Balancing the mix

Most of mixing is balance: how loud each track is, and where it sits
from left to right.  In this lesson you change both, undo a change, and
save your work.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Louder, quieter

Select the Bass and press `=` a few times while the song plays: it gets
louder, 1 dB at each press.  Press `-` to bring it down.  The Volume
column shows its level.

1 dB is a small step, about the smallest change you can hear.  6 dB is
a lot.

## Left, right

Each track has a place between the left and right speakers: its pan.

- `j` moves it 5 steps to the left.
- `l` moves it 5 steps to the right.
- `k` puts it back in the centre.

Try it on the Acoustic guitar, with headphones: it moves from one ear
to the other.  Spreading instruments apart lets each be heard more
clearly.

## Watch the master level

The Master row, always the first at the top of the list, shows the
level of the whole mix.  At the end of the mix, a limiter keeps the
sound from going too loud: when the mix goes above 0 dB on the meter,
the limiter brings it down, and the Master row says "limiting".  A
little of it is fine.  A lot of it squashes the sound: then lower the
Master volume (select the Master row and press `-`), or lower the
loudest tracks.

## Put the tracks in your order

Shift+Up and Shift+Down (Shift with the Up or Down arrow key) move the
selected track up or down in the list.  Keep the tracks of a group
together, or bring the ones you work on most to the top.  The order is
only for you: the sound does not change.  The Master row stays first.

## Change your mind: undo

Every change can be undone.  Ctrl+Z undoes the last change, and the
status line says which change it undid: "Undone: Bass: Volume/Gain
-2.9 dB -> -0.9 dB".  Ctrl+Y redoes it.

Pressing `=` five times in a row counts as one change, so one Ctrl+Z
undoes all five.

## Save

The header shows `[MODIFIED]` when the song has changes not saved yet.
Type `:save` and Enter to save.

Each time you save, the previous version of the file is kept beside it,
numbered: `nicki-bluhm.mixlab.~1~`, then `~2~`, and so on.  You can
always go back to an earlier one.

A project you started from nothing asks for a file name the first time
you save it.

## Try it

Make the vocal stand out a little more, the backing vocals a little
less, and spread the guitars apart.  Listen to the whole song, then
save.

## What you learned

- `=` and `-` change the volume of the current track.
- `j`, `k` and `l` move it left, centre and right.
- The Master row warns you when the mix is too loud.
- Shift+Up and Shift+Down put the tracks in your order.
- Ctrl+Z undoes, `:save` saves.

Next: [Lesson 4: Markers](04-markers.md).
