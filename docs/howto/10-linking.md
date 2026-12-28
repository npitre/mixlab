# Lesson 10: Linking values

Some values belong together: two backing vocals panned to either side,
two microphones on one guitar, a level that should stay 3 dB under
another.  Linked, they move together, whatever you change and wherever.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Mirror the backing vocals

The two backing vocals should sit at the same distance from the centre,
one on each side:

1. Select Backing vocal 1 and press `j`, so that its pan is the value
   you are working on.
2. Press Shift+L.  A list of every value it can be linked with opens.
   Type `backing 2 pan` to find "Backing vocal 2: Pan", and press
   Enter.
3. Choose how they relate: "Mirrored (... pans left and right)".  Go
   down to it with Down and press Enter.
4. Their pans differ, so MixLab asks which to keep.  Keep Backing vocal
   1's.

Now press `l` on Backing vocal 1: it moves right, and Backing vocal 2
moves left by as much.  The status line says "linked with Backing vocal
2".

## The other ways to link

- **Same value**: both always equal.  Two microphones on the same
  guitar, say, their volumes.
- **Mirrored**: one goes left as the other goes right.
- **Offset**: the other is always this one plus a number, such as 3 dB
  less.
- **Custom**: for any other straight relation.

A link holds everywhere: in changes along the song (lesson 8), in
scenes (lesson 9), and in the base value.

## Link two whole tracks

When one voice is recorded on two tracks, every effect on them should
match.  In the tracks view, select one, type `:link-track` and choose
the other: every effect they have in common gets linked, setting by
setting.

## Unlink

Press Shift+L on a linked value.  This time, a screen lists all the
values linked together.  Press `d` twice to unlink the one selected.  It
keeps its current values; the others stay linked together.

The same screen changes how a value follows the others (`t`), and links
one more (`a`).

## What you learned

- Shift+L links the value you are working on with another.
- Same, mirrored, offset: choose how they follow each other.
- `:link-track` links two tracks' effects at once.

Next: [Lesson 11: Exporting](11-exporting.md).
