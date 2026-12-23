# Lesson 8: Changes along the song

So far, each change held for the whole song.  But a mix often changes
as the song goes: the guitar steps back while the vocal sings, the
vocal comes up for the last chorus.  MixLab ties such changes to
markers ([lesson 4](04-markers.md)).

There are two kinds:

- **From a marker on**: the value changes at the marker and stays.
- **From a marker until another**: the value holds between the two
  markers, then what was there before comes back.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## The rule: set up first, then adjust

You always do it in two steps:

1. Go to the marker and choose the value: Shift+A makes it change from
   there on, Shift+U makes it change until another marker.
2. Adjust the value as usual (`=` and `-` for the volume).  The change
   goes where you set up.

In the tracks view, both keys work on the volume, unless you changed a
pan last: they then work on the pan.  The status line names the value;
if it says Pan and you want the volume, press `=` then `-` first.

## From a marker on: Shift+A

The vocal should come up a little at the outro:

1. Press `2` to go to the Outro marker.
2. Select the Lead vocal.
3. Press Shift+A.  The status line says "Automated Lead vocal ... from
   marker 2 (Outro)".
4. Press `=` three times.  The status line says "Lead vocal: volume
   +29.0 dB (marker 2)": the change is at marker 2 only.

Play from a little before the outro: the vocal rises as the outro
starts.  Press `1` to go back to Vocals 1 and play: the vocal is as
before there.

The change does not jump: it ramps over a fifth of a second, arriving
at the marker.

## From a marker until another: Shift+U

The electric guitar should step back while the vocals sing, from
Vocals 1 until the Outro:

1. Press `1` to go to Vocals 1.
2. Select the Electric guitar.
3. Press Shift+U.  MixLab asks until which marker; it offers the next
   one, the Outro.  Press Enter.
4. Press `-` three times.  The status line says "(stretch M1-M2)": the
   change holds from marker 1 to marker 2.

At the Outro, the guitar comes back to its level.  Such a change
between two markers is called a stretch.

## Where do my changes go?

After you set changes up, `=` and `-` change what holds the value where
you are, and the status line names it: "(marker 2)", "(stretch M1-M2)",
or nothing when they change the value for the whole song.  So:

- Inside the stretch, `-` changes the stretch.
- Outside of it, `-` changes the guitar's level everywhere else.

If the status line names something else than you want, Shift+E goes
through the other possibilities where you are.  Shift+X removes the
change where you are.

## See them

Open the track (Enter): each value says what controls it where you
are, such as `[stretch M1-M2]` or `[Auto: M2 Outro, step 0.2s
before]`.  The marker's screen (Enter on it in the markers view) lists
every change made there.

## Any value, not only the volume

Shift+A and Shift+U work on any value: open an effect's parameters,
select one, press Shift+A or Shift+U, then adjust it.  A reverb that
grows at the bridge, a filter that opens at the chorus: it is the same
two steps.

## What you learned

- Shift+A: a change from a marker on.
- Shift+U: a change from a marker until another, a stretch.
- Set up first, then adjust; the status line says where it goes.

Next: [Lesson 9: Scenes](09-scenes.md).
