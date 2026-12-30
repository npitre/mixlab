# Lesson 17: Rearranging a song

A song can be made shorter or longer after it was recorded: a verse
taken out, a chorus played twice, a part moved.  Each instrument is on
its own track here, so all the tracks must be cut at the same place.
MixLab does that for you.  What you must do is choose the right places:
they have to fall on the beat, or the rhythm stumbles.

In this lesson, you take a verse out of the demo song, you repeat a
chorus, and you move a verse.  You listen to each result, and learn what
to do if a join does not sound right.  At the end, you work on two joins,
one instrument at a time, until they can hardly be heard.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).  The recordings themselves are never
changed, and Ctrl+Z brings everything back, so try without fear.

## Mark the sections

You will tell MixLab where a section starts and where it ends.  In music, both
must be exact, so put a marker at each of these places.  The end of a section is
the start of the next one: the second verse is all that is between Verse 2 and
Chorus 2.

These are the markers you need.  If you did
[lesson 9](09-scenes.md), only Solo is missing:

| Marker | Time |
|---|---|
| Chorus 1 | 0:35.95 |
| Verse 2 | 0:59.68 |
| Chorus 2 | 1:26.33 |
| Solo | 1:50.06 |

For each one that is missing:

1. From the tracks view, press the Right arrow key to go to the markers
   view.
2. Press `g`, type its time, such as `1:50.06`, and press Enter.
3. Press the [new marker key](04-markers.md#the-new-marker-key).
4. Type `:rename` and Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type the new one, and press Enter.

If you already have one of these markers but at another time, give it
this one, or the exercise will not sound right: in the markers view,
select it and press Enter, go down to its Time line, press Enter, erase
the time that is there, type the new one, and press Enter.  Then press
the Left arrow key.

When you are done, press the Left arrow key to go back to the tracks
view.

### Where do these times come from?

Each of them is at the first beat of a bar.  Count "one, two, three,
four" with the song: the marker is on a "one".  When every section starts
on a "one", you can put any of them after any other, and the count goes
on as if nothing had happened.

Notice also that the singer starts each chorus a little early: "and it's"
comes before the first strong "go".  So the marker is one bar before that
"go", to keep these words with their chorus.

For your own songs, you will find such places by ear.
[Lesson 6](06-by-ear.md#place-a-marker-exactly) shows how: slowed down, or
played backward, the drum stroke that starts a bar is easy to find.

## Take a verse out

First, listen to the song as it is around the second verse, to know what
you are about to change:

1. Press `g`, type `verse 2` and press Enter.  `g` means "go to": you are
   now at the marker Verse 2, where the second verse starts.  You can type a
   name in small letters, even if it has capitals.
2. Press Home to go back 8 seconds, so that you also hear what comes before
   the marker.
3. Press Space to play.  You hear the end of the first chorus, then the
   second verse: "The fisherman goes hungry..."
4. Press Space again to pause.

Now take the verse out:

1. Type `:cut-show` and press Enter.  "The show" is what MixLab calls the
   whole project, all tracks together.
2. MixLab asks where the passage to cut starts, with a list of the markers.  Press
   the Up or Down arrow key until "Verse 2" is selected.  You go to each marker
   that you select: if you are not sure that it is the right one, press Space to
   hear it, and Space again to pause.  A pause selects a line named "Here", the
   place where you paused, so go back to "Verse 2" with the Up arrow key.
3. Press Enter.  The verse starts here.
4. MixLab asks where the passage ends.  The list has only what comes after the
   start, and the next marker, "Chorus 2", is selected.  This is where the verse
   ends: press Enter.

The status line says:

```
The show: 0:59.680 to 1:26.330 taken out of 17 tracks, what follows 26.650 s earlier
```

You are at the place of the cut.  To hear it, press Home to go back 8
seconds, then Space to play.  After the first chorus, the second one comes at
once, "and it's go, go, go", and the drums keep the
beat.  The song is now 26 seconds shorter.

Look at the markers view (the Right arrow key).  Verse 2 and Chorus 2 are
at the same time: there is nothing left between them.  The markers that
follow have moved with the sound, so Solo is still where the solo starts.
Press the Left arrow key to go back to the tracks view.  Each track there
now says "2 pieces": what comes before the cut, and what comes after.
[Lesson 13](13-cutting.md) is about pieces.

## If the beat stumbles at a join

This join is a good one.  In your own songs, one may be a little early or
late.  Let us make it bad on purpose, to hear what that is like, and
then repair it:

1. If the song is playing, press Space to pause.  Press `g`, type `chorus 2`
   and press Enter, to go to the marker at the join.
2. Type `:tune-show-join` and press Enter.  A new screen opens, for this
   join.  If nothing plays, press Space.  One second of sound plays over
   and over, with the join in the middle.
3. One second is too short to feel the beat.  Press `.` several times to
   make the loop longer, until you can tap your foot with it.  (`,` makes
   it shorter.)
4. Press PageDown.  All that follows the join now comes 100
   milliseconds later, a tenth of a second.  The drums trip each time the
   join goes by.
5. Press PageUp, which does the opposite, to come back to where you were, then
   PageUp again: now it comes 100 milliseconds too early.
6. Now find the right place again by ear.  On this screen, Home moves what
   follows 10 milliseconds earlier, and End 10 milliseconds later.  When you
   are close, Insert and Delete do the same, one millisecond at a time.  The
   screen says how far you are from where you started.
7. Press `u`: the join is as it was when you opened the screen.
8. Press Enter to leave.  Enter keeps what you hear, and ESC puts the join
   back as it was.

Every track moves together here, so the instruments stay in step with
each other.

### What MixLab does by itself

After each cut, MixLab compares the sound on both sides of the join.  If
they are alike, it moves what follows by a few milliseconds to line them
up, and the status line ends with "the join fitted" and how far it moved.
This makes up for a marker that is slightly off.  In this song, the end of
the chorus and the start of the next one are too different to compare, so
it leaves the cut exactly where you put it.  That is why the markers had
to be on the beat.

## Put the verse back

Press Ctrl+Z.  The status line lists all that is undone, and the verse
is back.  If you changed something since the cut, such as the join, that
is undone first: press Ctrl+Z again, until the tracks no longer say "2
pieces".

## Play a chorus twice

Now make the song longer, with the second chorus played twice in a row:

1. Type `:copy-show` and press Enter.
2. MixLab asks where the passage starts, as for a cut.  Select "Chorus 2" and press
   Enter.
3. It asks where the passage ends.  "Solo" is selected, and this is where the
   chorus ends: press Enter.
4. It asks where to play the passage again.  "Solo" is selected again, so the copy
   would come right after the chorus.  This is what you want: press Enter.

MixLab made a new marker where the copy starts, and named it "Chorus 2
copy".  Use it to listen to the join between the two:

1. Press `g`, type `chorus 2 copy` and press Enter, to go to this marker.
2. Press Home to go back 8 seconds, into the end of the first of the two.
3. Press Space to play.  The chorus ends, and starts again: "and it's go,
   go, go".  Press Space again to pause.

The solo and all that follows, with their markers, now come 24 seconds
later.

Press Ctrl+Z to go back to the song as it was.

## Move a verse

There is no command to move a section, because the two that you know are
enough: copy it to its new place, then take the original out.  Here, the
second verse goes after the second chorus:

1. Type `:copy-show` and press Enter.
2. For the start of the passage, select "Verse 2" and press Enter.
3. For its end, "Chorus 2" is selected: press Enter.
4. MixLab asks where to play it again.  "Chorus 2" is selected, but this is not
   where you want the verse.  It must go before the solo: press the Down arrow key
   to select "Solo", and press Enter.
5. The verse is now in the song twice.  Take out the first of the two: type
   `:cut-show` and press Enter.
6. For the start, select "Verse 2" and press Enter.  Do not take "Verse 2 copy",
   which is the new one.
7. For the end, "Chorus 2" is selected: press Enter.

Listen to the result:

1. Press `g`, type `chorus 1` and press Enter, to go to the start of the
   first chorus.
2. Press Space to play.  You hear the first chorus, the second one right
   after it, and then "The fisherman goes hungry..."
3. You do not have to wait for each join.  Press Tab to jump to the next
   marker, then Home to go back 8 seconds before it.  The song goes on
   playing from there.
4. Press Space to pause.

To copy a passage to the very end of the song, choose the last line of the list,
"After everything".  If you change your mind in one of these lists, press ESC:
nothing is changed, and you are back where you were.

## Make a join disappear

The beat is right at every join now, and most listeners will notice
nothing.  With headphones, you may still hear that one instrument stops
abruptly.  This section uses the verse that you have just moved, and
removes the last traces of two joins.

So far, all the tracks changed from one section to the other at the same
instant.  They do not have to.  The two sections are in step with each
other, so each instrument can change over a little earlier or later than
the others, and the beat is not disturbed.  You can choose the best moment
for each one.

### Find which instrument it is

Start with the join between the second chorus and the verse:

1. Press `g`, type `verse 2 copy` and press Enter, to go to the marker where
   the verse now starts.
2. Press Home to go back 8 seconds, into the end of the chorus.
3. Press Space to play, and listen to the left side as the verse starts.  A
   guitar stops all at once.
4. Let the song play for two or three seconds after the join, and press
   `r`, for "repeat".  The last 10 seconds now play over and over, with the
   join among them, so you can take your time.
5. Select a track with the Up and Down arrow keys, and press `s`, for
   "solo".  You hear this track alone.  Press Up or Down again to hear
   another one alone.  The guitar that stops is on track 12, "Electric
   guitar".
6. Press `s` again to hear all the tracks.
7. Press `r` again to end the repeat, and Space to pause.

### The guitar: change over later

In the chorus, the guitar plays loud, and its last notes are still ringing
at the join.  In the verse, it plays much more softly.  So the ear
notices that the sound is cut.  You will let the guitar of the chorus go
on, until the guitar of the verse plays a new note:

1. Press `g`, type `verse 2 copy` and press Enter, to go back to the join.
2. Select "Electric guitar" and press Enter.  This opens the screen of the
   track.
3. Press the Up arrow key until you are on the Pieces line, and press Enter.
   This opens the list of the pieces that the track is made of.  There are
   four, and "Electric guitar 3" is selected: it is the one that starts at
   this join.
4. Type `:tune-join` and press Enter.  A new screen opens, to move this join
   by ear.  One second of sound plays over and over, with the join in the
   middle.
5. Press `.` a few times to make this loop longer, and hear more of what is
   around the join.
6. Press PageDown.  The join of the guitar is now 100 milliseconds later, and
   no other track has moved.  Press it again, slowly, and listen to the
   guitar each time.  After more than a second, you come close to a high
   note of the verse.
7. Stop just before this high note.  If you went too far, PageUp moves the
   join 100 milliseconds earlier.  For smaller steps, Home and End move it 10
   milliseconds earlier or later, and Insert and Delete one millisecond.  A
   good place is roughly 1.71 seconds later than where you started, at
   1:25.120.
8. Press Enter to keep the join there and leave this screen.

Why there?  On a guitar, a new note often ends the one before.  When the
old sound stops just as a new note starts, the ear hears what it
expects.  This is a good rule for any instrument: change over just before
its next note.

If the song is still playing, press Space to pause.  Then press the Left
arrow key until you are back in the tracks view: each press leaves one
screen.

### The hi-hat: let two pieces overlap

Now listen to the other join, between the verse and the solo:

1. Press `g`, type `solo` and press Enter, to go to the marker where the solo
   starts.
2. Press Home to go back 8 seconds, into the end of the verse.
3. Press Space to play.  At the end of the verse, the drummer opens the
   hi-hat, the pair of cymbals that a pedal opens and closes.  It rings
   loudly, and at the join it stops at once.
4. Press Space again to pause.

In the recording, the drummer closes it about half a second after the
join.  This is the ring that you want to keep.  You could move the join
later, as for the guitar.  But the drums of the solo would then come in
later too.  There is a better way: let the ring go on *while* the drums of
the solo come in under it.  Two pieces of a track can play at the same
time.

`:tune-join` cannot do this, since it always keeps the end of one piece and
the start of the next together.  You will set them yourself.  They are the
two fades: the Fade out of the piece that ends, and the Fade in of the
piece that starts.

Here is what to set, and why:

| Fade | Value | Why |
|---|---|---|
| Fade in of the solo | starts at 1:50.500 | The hi-hat of the solo is struck just before.  Any earlier, you would hear this stroke on top of the ring, as if there were two hi-hats |
| | 120 ms long | It comes in softly, hidden by the ring |
| Fade out of the verse | ends at 1:50.800 | The hi-hat is struck again right after.  The new stroke covers the end of the ring |
| | 30 ms long | The ring stays at its full level as long as possible.  It is short, but long enough not to click |

From 1:50.620 to 1:50.770, both pieces play at their full level.  This is
fine, because only one of the two hi-hats is struck in that time.  Never let
two strokes of the same drum or cymbal overlap: they are never exactly
together, and you would hear a double stroke.

One more thing before you start.  The hi-hat is heard by three microphones:
its own, and the two that hang over the drums.  If only one of them keeps
the ring, the others still cut it.  So these three tracks must change over
in the same way.  You will link their joins, and then set the values only
once.

Link the three tracks:

1. Press Space if the song is playing.  It must be paused, because the piece
   selected in a list of pieces follows the playback.
2. Press `g`, type `solo` and press Enter, to go to the join.
3. Select "Hi-hat", track 3, and press Enter to open its screen.
4. Press the Up arrow key until you are on the Pieces line, and press Enter
   to open the list of its pieces.  "Hi-hat 4" is selected: it is the piece
   that starts at this join.
5. Type `:link-join` and press Enter.  A list opens, with all the tracks
   that have a join at the same place.  Each one starts with a box, `[ ]`.
6. Press the Down arrow key until you are on "Overhead hi-hat side", and press
   Space.  This ticks the box, which becomes `[x]`.
7. Go down to "Overhead ride side", and press Space to tick it too.
8. Press Enter to link the tracks that you ticked.

The status line says that the join of the hi-hat is linked with both.  From
now on, when you change this join on one of the three, it changes on the
others too.  The bass drum, the snare drum and all the other tracks are left
alone.

These three are enough here.  The last strokes of the verse, on the bass drum
and the snare drum, are then heard only from a distance, by the two
microphones over the drums.  If you want them sharper, link the other drum
tracks too: type `:link-join` again, tick them, and press Enter.  Do it now,
before you change any value: the list only offers the joins that are at the
same place.  The tracks already linked are ticked in this list.  To take one
out, press Space on it to untick it, then Enter.

Now, the solo comes in:

1. "Hi-hat 4" is still selected.  Press Enter to open it.  In its list of
   effects, select "Fade in" and press Enter, to see its values.
2. Select length-ms and press Enter.  Type `120` and press Enter.  The line
   under it says "linked with 2 others".
3. Select starts-at and press Enter.  Type `1:50.500` and press Enter.

Always set the length first.  When you change the length of a fade, its
middle stays in place, so the time where it starts or ends changes too.

Then, the verse goes out:

1. Press the Left arrow key twice, to go back to the list of pieces.  Select
   "Hi-hat 3", which is the verse, and press Enter to open it.
2. In its list of effects, select "Fade out" and press Enter, to see its
   values.
3. Select length-ms and press Enter.  Type `30` and press Enter.
4. Select ends-at and press Enter.  Type `1:50.800` and press Enter.
5. Press the Left arrow key until you are back in the tracks view.

Listen to the join again, as you did before: press `g`, type `solo` and press
Enter to go to the marker, press Home to go back 8 seconds, and press Space to
play.  The hi-hat rings, closes, and the solo is there.

### For your own songs

- First listen to which instrument gives the join away, and work on that
  one only.
- If its sound is cut, move its join later, to just before its next note.
- If the next section should not wait, let the two pieces overlap.
- If several microphones hear the same instrument, link their joins first,
  with `:link-join`.
- If the start of a word or of a note is missing, move its join earlier.

## What is copied, and what is not

A copy sounds as the original passage does.  The changes that you made along
the song ([lesson 8](08-automation.md)) and the scenes
([lesson 9](09-scenes.md)) come with it.  For instance, if the "Quiet" scene of
lesson 9 is on the second verse, the copy is quiet too.  What comes after the
copy sounds as it did before.

The markers inside the passage are copied too, each with "copy" after its name.
A change on one of the copies does not touch the original: if you make the bass
louder at a marker of the copy, the original stays as it is.  A scene is
different, because it is the same one everywhere: "Quiet scene: all uses"
changes both.

You may also find a marker named "Join" where the copy starts or ends.  MixLab
makes one when it needs a place to put a volume, or another setting, back to what
it was.

The digits that jump to a marker are not copied: they still go to the
original.

## A concert

A concert recording holds more than the songs: tuning, a long talk, a
false start.  Taking one of them out is the same as taking a verse out,
and there is no beat to respect.  So you do not even need markers.  Type
`:cut-show` and press Enter.  When MixLab asks where the passage starts, press Space
to play, and Space again to pause where the talk starts.  The line "Here" is then
selected, with the time of this place: press Enter.  Find the end in the same way.

## What you learned

- Put a marker at the start of each section, on the first beat of a bar.
- For a passage, MixLab asks where it starts, then where it ends.  The list plays
  each place that you select.
- `:cut-show` takes a section out of every track.
- `:copy-show` plays a section again at another marker.
- A move is a copy, then a cut.
- `:tune-show-join` moves a join by ear, if the beat stumbles.
- Each track can change over at its own moment: `:tune-join` moves the join
  of one track only, and its two fades, set apart, let two pieces overlap.
- `:link-join` makes the joins of several tracks move together.

Next: [Lesson 18: Mixing a concert](18-concert.md).
