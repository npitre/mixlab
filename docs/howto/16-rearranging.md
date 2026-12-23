# Lesson 16: Rearranging a song

A song can be made shorter or longer after it was recorded: a verse
taken out, the last chorus played twice, the solo moved.  With a
multitrack recording, every track must be cut in the same place, and
the cuts must fall on the beat, or the rhythm stumbles.  MixLab does
both: it cuts every track at once, and fits each join so that the beat
goes on.  This lesson shows how.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Mark the sections

Everything here works from markers.  Play the song and mark where each
section starts, as in [lesson 4](04-markers.md): Verse 1, Chorus 1,
Verse 2, Chorus 2, Solo, Chorus 3, and so on.  Name them.  Close the
last chorus with a marker too: the Outro, or the end of the song.

Then put each marker exactly on the first beat of its section, by ear,
as in [lesson 6](06-by-ear.md): slowed down and played backward, the
drum hit that starts a section is easy to place to the millisecond.
The more exact the markers, the better the joins.

A passage is always from one marker to the next one: from Verse 2 to
Chorus 2 is the second verse.

## Take a verse out

1. Go to the Verse 2 marker (Tab, or its quick key).
2. Type `:cut-show` and Enter.

The status line says what happened, for instance:

```
The show: 1:02.310 to 1:24.870 taken out of 17 tracks, what follows 22.560 s earlier; the join fitted: what follows 3.2 ms later
```

The second verse is gone from every track, and the markers after it
moved earlier: Chorus 2 now comes right after Chorus 1.

"The join fitted" is MixLab listening to the join for you.  Where two
passages meet, it compares what was playing before the cut with what
plays after, all the tracks together, and slides what follows by a few
milliseconds until they line up: here, 3.2 milliseconds later.  The
markers are never perfect, and this makes up for it.  When the two
sides do not resemble each other enough to be compared, it leaves the
cut as it is.

Listen across the join: go a few seconds before it, play, and press
`r` to hear it again and again.

## Fix a join by ear

If the beat still stumbles at the join, go to its marker (Chorus 2,
now) and type `:tune-show-join`.  A short loop plays across the join:

- Insert and Delete slide what follows 1 millisecond earlier or later;
  Home and End by 10, PageUp and PageDown by 100.
- `a` searches again for where it fits best.
- `u` puts it back as it was when you opened the screen.
- Ctrl+Left slows the loop down and Backspace plays it backward, as in
  lesson 6.

Enter keeps it, ESC puts it back.  Every track slides together, so
they stay in step with each other.

## Play a chorus twice

1. Go to the last chorus's marker, say Chorus 3.
2. Type `:copy-show` and Enter.
3. MixLab asks where to copy it, and offers the next marker: the end
   of the chorus.  Press Enter.

The chorus now plays twice in a row.  The second one starts at a new
marker, "Chorus 3 copy", and everything that followed plays later, its
markers with it.  Both joins are fitted, as for a cut.

Instead of the marker offered, you can type another marker's number,
to copy the passage there, or `end`, to put it after everything.

## Move a section

A move is a copy, then a cut.  To move the solo after the last chorus:

1. Go to the Solo marker, type `:copy-show`, and give the number of the
   marker where the last chorus ends (the Outro, say).  The copy plays
   there, after the chorus, and starts at a "Solo copy" marker.
2. Go back to the Solo marker, the original, and take it out with
   `:cut-show`.

## What is copied, and what is not

A copy plays the recording of the passage again.  The mix settings are
those of the place where it lands: a change along the song (lesson 8)
or a scene (lesson 9) set for the original passage does not come with
it.  Set the copy up the same way if it needs it.

## A concert

A concert recording holds more than the songs: tuning, a long talk, a
false start.  It is the same as taking a verse out: a marker where the
talk starts, one where the next song starts, then `:cut-show` at the
first.

Changed your mind?  Ctrl+Z puts everything back, as always.  The
recordings themselves are never changed.

## One track only

To take a passage out of a single track and leave the others as they
are, open that track and type `:splice-out` instead ([lesson
13](13-cutting.md)).

## What you learned

- `:cut-show` takes a section out of every track.
- `:copy-show` plays a section again elsewhere; a move is a copy then a
  cut.
- Each join is fitted on the beat; `:tune-show-join` adjusts it by ear.

Next: [Lesson 17: Mixing a concert](17-concert.md).
