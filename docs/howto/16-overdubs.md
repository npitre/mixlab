# Lesson 16: Recording along a song

In this lesson, you add a part of your own to the demo song: you sing with
the chorus, or you play a shaker or a guitar.  You hear the song in
your headphones while MixLab records you, and your part becomes a new
track.

You need a microphone, and headphones.  Do not use speakers: the
microphone would record the song too.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Choose the microphone

If you did it in [lesson 12](12-recording.md), MixLab remembers your
choice, and you can go on to the next section.

Type `:input` and press Enter.  Select your microphone in the list, and
press Enter.

## Measure the delay of the microphone

Sound takes a little time to go out to your headphones, and to come back in
from the microphone.  It may be a few milliseconds, or much more.
You sing exactly with the song, but MixLab gets your voice a little late.
If it knows by how much, it can put your take back where you sang it.

You measure this once for each microphone, and MixLab remembers it for all
your projects:

1. From the tracks view, press the Right arrow key three times to go to
   the devices view.  It lists what plays sound first, then, under
   "Inputs", what records.
2. Press the Down arrow key until your microphone is selected.  Its row
   says "recording from it".  Press Enter.
3. A screen about this microphone opens.  Go down to the line that starts
   with "Latency", which is the usual name for this delay.  It
   says "not measured".
4. Take one side of your headphones off your ears, and hold it against the
   microphone.  MixLab is about to play a noise, and the microphone must
   hear it.
5. Press Enter.  You hear the noise for some seconds.  When it stops, the
   status line gives the result, such as "latency 16.0 ms measured".
6. Press the Left arrow key four times to go back to the tracks view.

If the status line says that it failed, it also says why.  Most often, the
microphone does not hear the noise: hold the headphones closer, and try
again.

## Record a take

Let us sing along with the first chorus, "and it's go, go, go", which
starts at 0:36.

1. In the tracks view, select "Backing vocal 1".  Your take will be a new
   track, and it copies its sound from the track that is selected: the same
   effects, volume, pan and reverb.  So yours will sound like another
   backing singer.
2. Press `g`, type `0:30` and press Enter, to go a little before the chorus.
   This gives you 6 seconds to get ready.
3. Put your headphones back on, and press Shift+R.  The song plays, and the
   header says RECORDING.  Sing with the chorus.
4. Press Shift+R again to stop, or Space.

Below Backing vocal 1, there is now a track named "Backing vocal 1
take 1".  That is you.  To hear yourself in the song, go back to where you
started: press `g`, type `0:30` and press Enter.  Then press Space to play.
To hear only you, press `s` on this
track, then `s` again to bring the others back.

While you sang, you heard your voice only through the air, not in the
headphones.  Many singers take one side off one ear for that reason.
Further down, you will see how to hear yourself in the headphones too.

## Record it again

Do it again: select Backing vocal 1, go to 0:30, press Shift+R, sing, and
stop.  This makes a new track, "Backing vocal 1 take 2".  The first one is
still there, and it also plays while you record: if it bothers you, select it
first, and press `m` to mute it.

When you have a few takes, choose:

1. Press `m` on all of them, so that they are silent.
2. Press `m` on the first one, to hear it with the song.  Then press `m`
   again, and go on to the next.
3. Leave the one you prefer on.  You can keep the others muted, in case you
   change your mind, or delete them: select one and press `d` twice.

If one line of the take you keep went wrong, do not sing it all again.
Put a marker before and after this line, and replace it with Shift+P, as in
[lesson 14](14-comping.md#read-it-again).

## Hear yourself with the effects

A voice with some reverb is more pleasant to sing with.  MixLab can play
your microphone through the effects of a track, while you sing.  This is
called monitoring.

Your headphones must be on your ears now, not near the microphone.  If the
microphone hears what they play, the sound goes round and round, and
howls.  If that happens, press Ctrl+Space at once: it stops everything.

1. Select Backing vocal 1 and press Shift+M.  A new track, "Backing vocal
   1 monitor", appears below it, and you hear yourself as you speak, with
   the reverb of this track.
2. Too soft or too loud?  Press `=` or `-` on this track: it is a track like
   the others.
3. To record yourself, leave it selected, go to 0:30, and press Shift+R.
   Your take will sound as you hear yourself now.
4. When you have finished, press Shift+M on the monitor track to turn it
   off.  Pressing it again turns it back on.

Do you hear a small echo of yourself, as if you sang a little behind?  That
is the same delay as above.  When it is long, it is hard to sing with:
it is then better to turn the monitor off.

If you save the project while the monitor is on, it is there when you open
it again, but muted, so that a microphone is never heard by surprise.

## A headphone mix for the singer

This part is for when you record someone else, and you both listen.  You
need two devices: say, speakers in another room or headphones for you, and
headphones for the singer on another output of the computer.

The singer seldom wants to hear what you hear.  They want a lot of their
own voice, the drums and the bass to follow, and not much else.  So you
make a second mix, only for them.

A bus is made for this ([lesson 7](07-buses.md)).  You send it a copy of
each track that the singer should hear, and you connect it to their
headphones, instead of to the Master.

First, the bus:

1. In the tracks view, type `:new-bus` and press Enter.  Name it `Cue`,
   and press Enter.  A cue mix is the usual name for a singer's headphone
   mix.
2. The Cue bus is selected.  Press Enter to open it, and go down to its
   last line, "Output: Master".
3. Press Enter.  In the list, the devices are the lines that start with
   "Device:".  Choose the singer's headphones and press Enter.

Then, what they should hear.  Start with the lead vocal:

1. Press the Left arrow key to go back to the tracks view.  Select the
   Lead vocal, and press Enter to open it.
2. Go down to its last effect, "Send to Reverb".  The copy is taken
   after the effect that is selected, so this gives the singer the voice
   with all its effects.
3. Type `:send` and press Enter.  Choose Cue, and press Enter.  A new line,
   "Send to Cue", appears.  Play the song: the singer now hears the lead
   vocal, and nothing else.
4. To change how loud it is for them, press Enter on Send to Cue, then
   Enter on level-db.  Press Up or Down until they are happy, and Enter.
   What you hear does not change.

Do the same with the Drums bus, with the Bass, and with the monitor track of
the singer, so that they hear themselves.

What goes to the Cue bus plays in these headphones only.  It is not in your
mix, and it will not be in the export.

If you hear the singer's headphones and your own play one after the other,
like an echo, it is because one device is later than the other.  MixLab can
measure that, and line them up: see
[Lining up the devices](../manual/09-devices.md#lining-up-the-devices).

## What you learned

- Measure the latency of your microphone once, and your takes land in time.
- Shift+R records a new take, which sounds like the track that is selected.
- Shift+M lets you hear yourself with the effects.
- A bus connected to a device gives the singer a mix of their own.

Next: [Lesson 17: Rearranging a song](17-rearranging.md).
