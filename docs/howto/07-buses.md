# Lesson 7: Buses and sends

A bus gathers several tracks so that you can treat them as one: raise
all the drums at once, or put all the voices in the same reverb.  In
this lesson you make a bus for the guitars, and send a track to the
reverb.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Look at the Drums bus

In the tracks view, the drum tracks say "to Drums" at the end of their
row: their sound goes to the Drums bus, not straight to the mix.  The
Drums row is the bus.  Select it and press `=`: all the drums get
louder together, their balance kept.  Press `-` to bring them back.

Press Enter on the Drums bus.  Near the top of its screen, its Sources
line says how many tracks it gathers: press Enter there to list them,
and the Left arrow key to come back.  Below are the bus's own effects,
here a compressor that holds the drums together.

## Make a bus

In the tracks view, type `:new-bus` and Enter, name it "Guitars", and
press Enter.  The new bus appears at the end of the list.

Now send the guitars to it:

1. Select the Electric guitar and press Enter.
2. Go down to its last line, "Output: Master", and press Enter.
3. Choose Guitars in the list and press Enter.  The status line says
   "Electric guitar: to Guitars".

Do the same for the Acoustic guitar.  Back in the tracks view, both say
"to Guitars", and the Guitars bus sets their level together.

## Send a copy to the reverb

A voice with some reverb is two sounds together: the voice itself, as
it was recorded (the dry sound), and the reverberation that a room adds
to it (the wet sound).  Open the Reverb bus (Enter on its row).  Its
first effect, a reverb, has its Output mix at 1: it gives only the wet
sound, and none of the dry sound.  The dry sound still comes from each
track.

A send is what brings sound to such a bus.  It works like a splitter:
at its place in a track's effects, it takes a copy of the sound and
sends that copy to a bus, while the sound itself goes on through the
track's other effects to its output, as before.  The effects before the
send are in the copy; those after it are not.

Several tracks send to the Reverb bus, and their copies are mixed
there, then go through the one reverb:

```
Lead vocal ---+---------------------------------> Master
              |
              | send: a copy
              v
          Reverb bus: only the reverberation ---> Master
              ^
              | send: a copy
              |
Rhodes -------+---------------------------------> Master
```

So the reverb is set in one place, for every track that uses it, and
each track's own sound stays apart.  Lower the Lead vocal's volume: its
send comes after its volume, so the voice and its share of the
reverberation go down together, and the Rhodes does not change.

The Rhodes already has a send: open it, and its last effect is "Send to
Reverb", with its level.  Press Enter on it to set how much of the
Rhodes goes to the reverb: the higher, the more distant it sounds.  The
Electric guitar and the vocals have one too: compare their levels.

Now add one yourself, to the Rack tom: open it, select its last effect,
type `:send` and Enter, choose Reverb and press Enter.  A "Send to
Reverb" line appears in its effects.  Set its level as above, and
listen to the drum fills.

## Hear a bus on its own

Solo a bus with `s` to hear what reaches it: on the Reverb bus, only
the wet sound.  Soloing a track plays it without its sends: the
dry sound only.  To hear the vocal with its reverb, send both to a bus
of their own (a "Vocal" bus, its Output to Master) and solo that bus.

## What you learned

- A bus gathers tracks; its volume and effects act on them together.
- `:new-bus` makes one, and a track's Output line sends it there.
- A send takes a copy of a track's sound to a bus, such as a reverb,
  while the track plays on as before; `:send` adds one.

Next: [Lesson 8: Changes along the song](08-automation.md).
