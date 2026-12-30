# Lesson 9: Scenes

In lesson 8, you made the guitar softer in one verse.  But a song has
several verses, and you may want to lower the bass and the drums in each
of them.  You could do it verse by verse, track by track.  Then you
listen, you find that the bass is too soft, and you have to correct it in
every verse.

A scene avoids that.  It is a set of values with a name, such as "Quiet",
that you use in as many places as you like.  When you change the scene,
all these places change.

This lesson goes on from [lesson 8](08-automation.md).  It uses the demo
song, "Go Go Go": open it as in [lesson 1](01-getting-around.md).

## Mark the verses

A scene goes from one marker to another, like a stretch.  So each verse
needs a marker where it starts, and one where it ends, which is where the
chorus starts:

| Marker | Time |
|---|---|
| Vocals 1 | already there |
| Chorus 1 | 0:35.95 |
| Verse 2 | 0:59.68 |
| Chorus 2 | 1:26.33 |

If you did lesson 8, you have Chorus 1 already: do not make it again.
Make the ones you miss:

1. From the tracks view, press the Right arrow key to go to the markers
   view.
2. Press `g`, type the time of the marker, such as `0:59.68`, and press
   Enter.
3. Press the [new marker key](04-markers.md#the-new-marker-key).
4. Type `:rename` and Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type the new one, such as `Verse 2`, and press Enter.
5. Do steps 2 to 4 again for the next marker.

When you are done, go through the list with the Up and Down arrow keys:
you should have Start, Vocals 1, Chorus 1, Verse 2, Chorus 2 and Outro,
in this order.  Then press the Left arrow key to go back to the tracks
view.

## Listen first

Press `1`, the quick key of the marker Vocals 1, to go to the start of the
first verse.  Press Space to play, and listen above all to the bass and the
drums.  They play as loud as in the chorus.  Press Space again to pause.

## Make a scene

1. Press `1` to go to Vocals 1.
2. Press Shift+S.  The list of scenes opens.  There is only one line,
   "New scene...": press the Down arrow key to select it, then Enter.
3. Type the name, `Quiet`, and press Enter.
4. MixLab asks until which marker the scene lasts, with a list of the markers
   that follow.  The next one, Chorus 1, is selected.  Press Enter.

The status line says "Quiet for M1-M2 (no values yet: Shift+E to the
scene, then adjust)".  The scene is in place on the first verse, but it
is empty: if you play, you hear no difference.  It is up to you to say
what "Quiet" means.

## Give it values

1. In the tracks view, select the Bass.
2. Press Shift+E.  As in lesson 8, it chooses where the next changes go,
   and there are now three possibilities.  Press it until the status line
   says "edits go to: Quiet scene: all uses".  (If it speaks of right-%
   instead of gain-db, that is the pan: press `=` then `-`, and Shift+E
   again.)
3. Press `-` six times.  The status line gives the volume, then "(Quiet
   scene: all uses)".  The scene now has a value for the bass.
4. Select Drums, near the end of the list.  This is the bus of all the
   drums ([lesson 7](07-buses.md)).
5. Press Shift+E until the status line says "Quiet scene: all uses".  It
   may take another number of presses than for the bass: read the line
   each time.
6. Press `-` six times, and check that the status line says "(Quiet
   scene: all uses)" again.

Press `0` to go to the start of the song, then Space to play.  It starts at
full strength.  When the singer comes in, the bass and the drums step back,
and at the chorus, they return.

## Use it a second time

This is where the scene pays off:

1. Press `g`, type `verse 2` and press Enter, to go to this marker.  With
   `g`, you can type a marker's name as well as a time.  Small letters
   are enough: they also find capitals.
2. Press Shift+S.  The list now has "Quiet": press the Down arrow key to
   select it, then Enter.
3. In the list of markers, the next one is selected, Chorus 2: press Enter.

You did not set any volume, and the second verse is quiet too.  To hear
it, press Home to go back 8 seconds, into the end of the first chorus,
then Space to play.  The bass and the drums step back as the verse starts.

## Change every verse at once

Say the bass is now too soft.  You are in the second verse:

1. Pause, press `g`, type `verse 2` and press Enter, to be sure of where
   you are.
2. Select the Bass.
3. Press Shift+E until the status line says "Quiet scene: all uses".
4. Press `=` three times.

Play the second verse: there is more bass.  Then press `1` and play the
first verse: there is more bass there too, although you did not touch
it.  Both verses use the same scene.

## Change one verse only

Now suppose that the bass should be louder in the second verse, and only
there:

1. Press `g`, type `verse 2` and press Enter.
2. Select the Bass, and press Shift+E until the status line says "Quiet
   at M3 only".  M3 is marker 3, Verse 2.
3. Press `=` three times.  The status line says "(Quiet at M3 only)".

Play the second verse, then the first: only the second one changed.  It
still uses the scene for everything else.  If you lower the drums in the
scene, they go down in both verses.

You have now met the three places where Shift+E can send a change:

- **Quiet scene: all uses**: every place where the scene is used.
- **Quiet at M3 only**: this place, and no other.
- **base**: the rest of the song, where there is no scene.

## See your scenes

From the tracks view, press the Right arrow key twice.  You are in the
scenes view.  It lists each scene, how many values it holds, and the
markers where it is used: here, `M1 M3`.

Press Enter on Quiet.  Its screen lists its values: one for the Bass, and
one for the Drums.  You can change them here as well: go down to one,
press Enter, press Up or Down, then Enter to keep it.

Press Left to go back to the scenes view, and Left twice more to go back
to the tracks.

## What else is it for?

Anything that comes back.  In a concert, a "Talk" scene can turn the
singers' microphones off each time the host speaks:
[lesson 18](18-concert.md) does that.  In a song, a "Big" scene can raise
the guitars and the reverb in every chorus.

## What you learned

- Shift+S uses a scene from a marker until another, and makes a new one
  if needed.
- Shift+E chooses where the next changes go: to every use of the scene,
  to this one only, or to the rest of the song.
- The status line says it after each change.
- Change the scene once, and every place that uses it follows.

Next: [Lesson 10: Linking values](10-linking.md).
