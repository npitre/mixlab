# Lesson 8: Changes along the song

So far, each change you made held for the whole song.  But a mix often
changes as the song goes: the guitar steps back while someone sings, the
voice comes up for the end.  In this lesson you make both of these
changes, and hear each one happen.

MixLab ties such changes to markers, the named places of
[lesson 4](04-markers.md).  There are two kinds:

- **From a marker on**: the value changes at the marker, and stays so.
- **From a marker until another**: the value changes at the first
  marker, and at the second one, it goes back to what it was.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Get the markers ready

The song has a marker where the first verse starts, "Vocals 1", and one
near the end, "Outro".  You need one more, where the first chorus
starts.  If you still have the one you made in lesson 4, go on to the
next section.

1. From the tracks view, press the Right arrow key to go to the markers
   view.
2. Press `g`, type `0:35.95` and press Enter.  This is where the chorus
   starts, just before the words "and it's go, go, go".
3. Press the [new marker key](04-markers.md#the-new-marker-key).  A
   marker is made there, and it is selected.
4. Type `:rename` and Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type `Chorus 1`, and press Enter.
5. Press the Left arrow key to come back to the tracks view.

## Louder from a marker on: Shift+A

Near the end of the song, the lead singer goes "doo, doo, doo".  Let us
bring that up.

First, hear it as it is now:

1. Press the Down arrow key until "Lead vocal" is selected.
2. Press `2`: this is the quick key of the Outro marker, and the header
   now says "Outro".
3. Press Home to go back 8 seconds, then Space to play.  Listen until
   some ten seconds after the marker, then press Space to pause.  The
   header tells you when you go past the marker.

Now make the change:

1. Press `2` again, to be at the marker.  This matters: the change is
   tied to the marker that the header names.
2. Press Shift+A.  The status line says "Automated Lead vocal", then
   the value, then "from marker" and the Outro's number.  Nothing sounds
   different yet: you only told MixLab that the volume may change here.
   (If the status line says Pan instead of Volume/Gain, press Ctrl+Z,
   then `=` and `-`, and Shift+A again: the key works on the value you
   changed last.)
3. Press `=` five times.  The status line gives the new volume, and the
   marker's number after it, in parentheses: this is how it tells you that
   the change is tied to the marker.

Listen again: press Home to go back 8 seconds, then Space to play.  The
voice is as before, then at the marker, it comes up by 5 dB, and it stays so
until the end.

Is the start of the song the same as before?  Press `1`, the quick key of the
marker Vocals 1, to go there, and Space to play if the song is paused: yes,
nothing changed there.

The volume does not jump at the marker, which could make a click.  It
rises in a fifth of a second, and arrives at the marker.

## Softer between two markers: Shift+U

Now the electric guitar steps back during the first verse, so that the
words are clearer, and comes back for the chorus.

First, hear it as it is:

1. Press the Up arrow key until "Electric guitar" is selected.
2. Press `0` to go to the start of the song, then Space to play.  The guitar
   plays from the first seconds, and goes on in the same way when the singer
   comes in.  Press Space again to pause.

Now make the change:

1. Press `1` to go to Vocals 1, where the verse starts.
2. Press Shift+U.  MixLab asks until which marker the change lasts, with a
   list of the markers that follow.  The next one is selected.  This is
   Chorus 1, the one you want: press Enter.
3. Press `-` six times.  The status line gives the new volume, then
   "(stretch M1-M2)": from marker 1 to marker 2.  MixLab calls such a
   change between two markers a stretch.

Press `0` to go back to the start, then Space to play.  The guitar starts at
its own level, goes down as the singer comes in, and at 0:36 it is back for
the chorus.

If you are not sure that you hear it, press `s` to hear the guitar
alone, and play the same passage again: it is very clear then.  Press
`s` again to hear the whole mix.

## Where do my changes go?

The guitar's volume now has two values: one for the first verse, and one
for the rest of the song.  So which one do `=` and `-` change?  The one
you hear at the place where you are.  Try it, with the song paused and
the guitar still selected:

1. Press `1`: you are in the verse.  Press `-` once.  The status line
   says "(stretch M1-M2)": you changed the verse only.
2. Press `g`, type `1:00` and press Enter.  You are now after the
   verse.  Press `-` once.  The status line gives the volume, with
   nothing after it: you changed the guitar's level for the whole song,
   except the verse.
3. Press Ctrl+Z twice, to undo these two changes.

So before you change a volume, go to the place that you want to change,
and read the end of the status line after the first press.  If it is not
what you wanted, Ctrl+Z undoes it.

Sometimes you want to change the value of the whole song while you are
inside the verse.  Shift+E is for that: it chooses where the next changes
go.

1. Press `1` to go to the verse.
2. Press Shift+E.  The status line says "edits go to: base".  The base is
   the value of the whole song, the one that holds where there is no other.
   `=` and `-` would now change that one.
3. Press Shift+E again: "edits go to: stretch M1-M2".  You are back to
   the verse.

You will need Shift+E in the next lesson.

## See your changes

In a few weeks, you will not remember what you did.  Two screens show
it:

1. With the Electric guitar selected, press `1`, then Enter to open the
   track.  Next to the volume, you read `[stretch M1-M2]`.  Press the
   Left arrow key to go back to the tracks.
2. Press the Right arrow key to go to the markers view.  On the row of
   Vocals 1, `-> 2` is a stretch until marker 2.  On the row of the
   Outro, `1` is the number of changes that start there.
3. Press Enter on Vocals 1: its screen lists the stretch, and the value
   it gives to the guitar.  Press Left twice to go back to the tracks.

## Take a change away: Shift+X

Shift+X removes the change that `=` and `-` would act on.  Try it:

1. Select the Electric guitar and press `1`.
2. Press Shift+X.  The guitar has the same level in the verse as
   everywhere else.
3. Press Ctrl+Z to bring the change back.

## Any value, not only the volume

Every setting of every effect can change along the song, with the same
keys.  Here, the voice goes far into the distance at the end, with more
reverb:

1. In the tracks view, select the Lead vocal and press Enter to open
   it.
2. Press the Down arrow key until "Send to Reverb" is selected, and
   press Enter.  You see its only value, level-db: how much of the voice
   goes to the reverb ([lesson 7](07-buses.md)).
3. Press `2` to go to the Outro.
4. Press Shift+A, as you did for the volume.  A line "Auto:" appears
   below the value.
5. Press Enter to adjust the value, type `0`, and press Enter.

Press Home to go back 8 seconds, before the marker, then Space to play.  At
the marker, the voice gets louder, as you set it before, and now it also
sounds as if it were in a large hall.

It is a bit much, but easy to hear.  Press Enter on the value again and
look for a level you like.  Then press Left twice to go back to the
tracks.

## Save

The next lesson goes on with this song and needs its markers.  Type
`:save` and press Enter.

## What you learned

- Go to a marker first: a change is tied to the marker that the header
  names.
- Shift+A makes a change from a marker on.
- Shift+U makes a change from a marker until another, a stretch.
- After Shift+A or Shift+U, adjust the value as usual.
- `=` and `-` change the value of the place where you are, and the
  status line says which.  Shift+E chooses another.
- Shift+X removes a change.

Next: [Lesson 9: Scenes](09-scenes.md).
