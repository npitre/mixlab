# Lesson 10: Linking values

Some values belong together: the pans of two backing vocals, one on each
side, or the volumes of two microphones on the same guitar.  If you change
one and forget the other, the balance is lost.  When they are linked,
they move together: change one, and the other follows.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Listen first

The song has two backing vocals, one on the right and one on the left.  Put
your headphones on to hear it:

1. Press `g`, type `0:36` and press Enter, to go to the start of the first
   chorus.  Then press Space to play.
2. Select Backing vocal 1 and press `s`, to hear it alone.  It is on the
   right.
3. Press the Down arrow key: the solo goes to Backing vocal 2, which is on
   the left.
4. Press `s` again to hear the whole mix, then Space to pause.

Look at the Pan column: one is at R34, the other at L40.  They are not
quite at the same distance from the centre.

## Mirror their pans

You will link the two pans, so that when one goes to the right, the other
goes to the left by as much:

1. Select Backing vocal 1 and press `l`, then `j`.  Its pan is back where it
   was, but MixLab now knows that you are working on the pan, and not on the
   volume.
2. Press Shift+L.  A list opens, with every value that this one can be linked
   with.  It is long: type `backing 2 pan`, and only "Backing vocal 2: Pan"
   is left.  Press Enter.
3. MixLab asks how the second one follows the first.  Press the Down arrow
   key until "Mirrored" is selected, and press Enter.
4. The two pans differ, so MixLab asks which one to keep.  Press the Down
   arrow key to select "Keep Backing vocal 1", the first line, and press
   Enter.

The status line says that they are linked.  In the Pan column, they are now
at R34 and L34.

Hear them move together:

1. Go to 0:36 again and play.
2. With Backing vocal 1 selected, press `l` several times: it goes further
   to the right, and Backing vocal 2 goes further to the left.  The two
   voices spread apart.
3. Press `j` several times: both come closer to the centre.
4. Select Backing vocal 2 and press `j` or `l`: the first one follows
   too.  It works from both sides.

Stop where it sounds good to you, and press Space to pause.

## Keep a difference between two volumes

In the same way, the two volumes can be linked.  The second voice is
1.6 dB louder than the first in the mix, and you want to keep this
difference:

1. Select Backing vocal 1 and press `=`, then `-`.  The volume is as before,
   and it is now what you are working on.
2. Press Shift+L, type `backing 2 volume` and press Enter.
3. Go down to "Offset", and press Enter.  An offset is a difference that
   does not change.
4. Type `1.6` and press Enter.  If MixLab asks which to keep, choose Backing
   vocal 1's.

Press `=` a few times.  Both voices get louder, and the second one is always
1.6 dB above the first.

There are two other ways to link:

- **Same value**: both are always equal.
- **Custom**: the other is this one, multiplied by a number, plus another.
  You will seldom need it.

A link holds everywhere: in the changes along the song
([lesson 8](08-automation.md)) and in the scenes
([lesson 9](09-scenes.md)) too.

## See a link, and remove it

1. Select Backing vocal 1 and press Shift+L.  Since its volume is linked
   already, you get another screen: the list of all the values that are
   linked together.
2. Go down to Backing vocal 2 and press `d` twice.  It is no longer
   linked, and it keeps the volume it has now.  Nothing is left in this
   link, so you are back in the tracks view.

Press `=` on Backing vocal 1: the other does not move any more.  Their pans
are still linked, since this is another link.

## Link two whole tracks

Sometimes one voice is on two tracks: two microphones, or two versions of
the same recording ([lesson 19](19-two-versions.md) has an example).  You then
want every effect to be the same on both.  You do not have to link the
values one by one:

1. In the tracks view, select the first track.
2. Type `:link-track` and press Enter.
3. A list of the other tracks opens, each with a box, `[ ]`.  Go to the one
   you want with the Down arrow key, and press Space to tick it: the box
   becomes `[x]`.  You can tick several.
4. Press Enter.  If the tracks are not set alike, MixLab asks whose values to
   keep: choose, and press Enter.  Every effect that they have in common is
   now linked.

To unlink them later, type `:link-track` again, press Space on the track to
untick it, and press Enter.

## What you learned

- Shift+L links the value you are working on with another.  Press it on a
  linked value to see the link, and `d` twice there to remove it.
- Mirrored is for pans, Offset keeps a difference, Same value keeps two
  values equal.
- `:link-track` links all the effects of whole tracks at once.

Next: [Lesson 11: Exporting](11-exporting.md).
