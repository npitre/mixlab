# Lesson 15: Recording along a song

In this lesson you record a new part over the demo song: a backing
vocal, a shaker, a guitar.  You learn to make takes land in time, to
hear yourself through MixLab, and to give the singer a headphone mix of
their own.

Use headphones: a microphone near speakers records the song too, and
can howl.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Make takes land in time

Between the moment a sound reaches the microphone and the moment
MixLab gets it, a little time passes: a few milliseconds, sometimes
much more.  Measured once, MixLab places every take where it was
played.

1. Press Right until you reach the devices view.
2. Select your microphone and press Enter.
3. On its Record line, press Enter: MixLab records from it.
4. On its Latency line, press Enter.  Hold an earbud of your headphones
   against the microphone.  MixLab plays a noise, quietly, until it
   hears it come back, then says how late the microphone records.

This is done once per microphone, for every project.

## Record a take

Say you add a third backing vocal:

1. Select Backing vocal 1 in the tracks view: the new take will sound
   like it, with its effects, volume, pan and reverb.
2. Go a few seconds before where you want to sing.
3. Press Shift+R and sing along.  Press Shift+R again to stop.

The take becomes a new track, "Backing vocal 1 take 1", right after
Backing vocal 1.  Each new take of it is the next number.  Listen to
them and keep the best.  With several takes, it helps to sort them as
you listen: Shift+Up and Shift+Down move the selected track in the list,
so you can put the best ones first.  This does not change the sound.

Then mute the others with `m`, to come back to them later, or delete
them with `d` twice.

If one line of the take you keep went wrong, there is no need to sing it
all again: put a marker at each end of that line, select the take in the
tracks view, go to the first marker, and press Shift+P (see [lesson 14](14-comping.md)).

## Hear yourself through the effects

Singing with reverb in your headphones feels better.  Select Backing
vocal 1 and press Shift+M: a monitor track appears beside it, and your
microphone is heard through the same effects.

- Press Shift+R on the monitor track to record: the take sounds as you
  heard yourself.
- Shift+M on the monitor track turns it off and on.
- Ctrl+Space stops everything at once if it howls.

If the monitor is on when you save the project, it is on again when you
open it, but muted, so that a microphone is never heard by surprise.
Press Ctrl+Z right after opening to unmute it.

## A headphone mix for the singer

The singer often wants something else in their headphones than you do
in the speakers: more of their own voice, more drums, less guitar.

1. Make a bus, "Cue", with `:new-bus`.
2. Open it, go to its Output line, and choose the singer's headphones
   in the list of devices.
3. On each track the singer should hear, add a send to Cue with `:send`
   (lesson 7), and set its level to taste.

What goes to Cue is heard only in those headphones.  It is not in your
mix, and not in the export.

## When several devices play

If you listen on speakers and the singer on headphones, each device
plays a little late, and not by the same amount: one is heard after
the other.  MixLab can measure each device's delay and line them up:
see [Lining up the devices](../manual/09-devices.md#lining-up-the-devices).

## What you learned

- Measure the microphone's latency once, in the devices view.
- Shift+R on a track records a take that sounds like it.
- Shift+M lets you hear yourself through the effects.
- A bus sent to a device gives the singer a mix of their own.

Next: [Lesson 16: Rearranging a song](16-rearranging.md).
