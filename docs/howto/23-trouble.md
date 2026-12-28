# Lesson 23: When things go wrong

Mistakes happen, and so do crashes.  MixLab is made so that you lose
as little as possible.  This lesson shows the ways back.

## Too loud, howling, playing something odd: Ctrl+Space

Ctrl+Space stops everything at once, from any screen, even while you
are typing in a text field: playback, recording, monitoring.  It also
brings the speed back to normal and playback forward.  Nothing in the project is lost.

## Undo, and go further back

Ctrl+Z undoes the last change, Ctrl+Y redoes it.  To go back further at
once, type `:history`: it lists every change of the session, the latest
first, with what it did.  Select a line and press Enter: the project is
put back as it was right after that change.

Going back this way loses nothing: if you then change something, the
changes you went back over stay in the history, and Ctrl+Z can still
reach them.

## An older version of the project

Each save keeps the previous file beside the project:
`song.mixlab.~1~`, `song.mixlab.~2~`, and so on, the highest number the
most recent.  To go back to one, open it with `mixlab`, check it is the
one you want, and save it under the project's name with `:save-as`
(Ctrl+U erases the name offered).

## After a crash

If MixLab stops unexpectedly, or the power goes out, your unsaved
changes are kept.  The next time you open the project, MixLab offers to
recover them: press Enter.  Then save.

A take that was being recorded is recovered too, up to where it was cut
off.

## Something does not work

When something goes wrong without being obvious, MixLab says so in its
log, and the header says how many new warnings or errors there are:
"1 new error".  Type `:log` and Enter to read them.  Most say what to
do: a plugin that misbehaves, a disk too slow for the tracks, a device
that is not plugged in.

The manual lists the [usual
troubles](../manual/11-undo-and-trouble.md#usual-troubles) and their
remedies.

## What you learned

- Ctrl+Space stops everything.
- Ctrl+Z, Ctrl+Y and `:history` go back and forth through your changes.
- Every save keeps the previous file; a crash keeps your changes.
- `:log` says what went wrong.

Next: [Lesson 24: Mixing with an assistant](24-assistant.md).
