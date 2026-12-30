# Lesson 22: Playing with oscillators

An oscillator makes a sound of its own: a steady tone, like a tuning
fork.  By itself it is a toy.  But a very slow one can also turn a knob
for you, up and down, over and over.  In this lesson you play with a
tone, make one oscillator move another, then give an organ a tremolo
and make it turn around you.

## A tone

The first two parts need no song.  Start MixLab without a project:

```bash
mixlab
```

An oscillator is an effect, and it can live in a bus that no track goes
to:

1. Type `:new-bus` and Enter, name it "Tone", and press Enter.
2. Press Enter on the Tone bus, then `a`.  Type `oscillator` and press
   Enter.
3. Press Space: you hear a steady tone.  It plays until you press Space
   again.

Leave it playing, and press Enter on the Oscillator to list its
parameters:

- **freq** is the pitch, in Hz: how many waves there are in a second.
  Press Enter on it, then the Up and Down arrow keys: the pitch follows.
  Shift+Up and Shift+Down take bigger steps, Ctrl+Up and Ctrl+Down
  smaller ones.  You can also type a value and press Enter: try 440,
  then 220, the same note an octave lower.
- **wave** is the shape of the wave, and it changes the colour of the
  sound.  Press Enter on it and choose: Sine is the purest, Triangle a
  little brighter, Square hollow like a clarinet, and the two Sawtooths
  buzz.  Sawtooth up and Sawtooth down sound the same here, but not in
  the next part.
- **phase** says where in its wave the oscillator starts, from 0 to 360
  degrees, which is a whole wave.  You do not hear it on a single tone.
  It matters when two oscillators have the same freq: at 180, one goes
  up while the other goes down, and at 90, it is a quarter of a wave
  ahead.  If you change a freq while they play, pause and play again to
  put them back in step.
- **level-db** is how loud it is.  It starts low, at -30 dB, because a
  steady tone is tiring.  Raise it little by little, above all with
  headphones on.

Before you go on, set wave back to Sine and freq to 220.

## One oscillator moves another

A singer's vibrato is a pitch that goes up and down, some five times a
second.  A second oscillator can do that to the first one.  At 5 waves a
second it is far too low to be heard, but it can move a value.

1. Go back to the tracks view with the Left arrow key.  Make a second
   bus, "Wobble", open it, and add an Oscillator to it as above.
2. Set its freq to 5, then go back to the bus's effects with the Left
   arrow key.
3. With the Oscillator selected, type `:envelope-send` and Enter.  This
   is the effect of [lesson 21](21-ducking.md) that moves any value.
   Choose Tone, then Oscillator, then freq.
4. Press Enter on the new Envelope send.  Set **follows** to Wave: it
   then follows each wave up and down, instead of the loudness.
5. Set **depth** to 0.05.  For a pitch, the depth is in octaves.

The tone now has a vibrato.  One more thing: the Wobble bus only moves
the other one, and should not be heard itself.  Go back to its effects,
press Enter on its last line, "Output: Master", and choose "Nowhere".

Now play with it.  The depth is on the Envelope send, and freq and wave
are on the Wobble bus's Oscillator:

| Wobble's wave | Wobble's freq | depth | What you hear |
|---|---|---|---|
| Sine | 5 | 0.05 | a vibrato |
| Sine | 0.3 | 1 | a slow siren, an octave up and an octave down |
| Square | 1 | 0.2 | two notes in turn, like a European fire engine |
| Sawtooth up | 2 | 1 | a pitch that climbs, falls back at once, and climbs again |
| Sawtooth down | 2 | 1 | the reverse: a pitch that falls again and again |
| Sine | 200 | 1 | no movement any more, but two tones at once |
| Sine | 300 | 3 | many tones at once, which make a metallic sound |

The last two are worth a try by hand: set the depth to 1, then raise
Wobble's freq from 5, step by step.  The pitch moves faster and faster,
until your ear stops hearing a movement and hears new tones instead.
Then raise the depth: more and more tones come in.  Many synthesizers of
the 1980s made their bells and electric pianos this way.

When you have had enough, type `:quit!` and Enter: it quits without
saving.

## A tremolo on an organ

The same slow wave can move a value in a song.  Another demo song,
"Mister, Mister" by Bronze Radio Return, has an organ.  From the
directory of MixLab's source code, download it once, then open it:

```bash
tools/fetch-demos.sh bronze-radio-return
mixlab demos/bronze-radio-return/bronze-radio-return.mixlab
```

The organ is on two tracks.  Put them in one bus, to move both at once:

1. Make a bus, "Organ".
2. Open the track "Organ Leslie top".  On its last line, "Output:
   Master", press Enter and choose Organ.  Do the same for "Organ Leslie
   bottom" ([lesson 7](07-buses.md)).
3. The organ is discreet in this mix.  To hear well what you do to it,
   select the Organ bus and press `=` eight times.

Then make the slow wave:

1. Make another bus, "Slow wave", and add an Oscillator to it.  Set its
   freq to 5.
2. Back in the bus's effects, with the Oscillator selected, type
   `:envelope-send` and Enter.  Choose "Organ (bus)", then Volume/Gain.
3. On the Envelope send, set follows to Wave, and depth to 4.
4. Set the bus's Output to Nowhere.

Press `2` to go to marker 2, and Space to play: the organ comes in some
three seconds later.  Its volume goes up and down by 4 dB, five times a
second: this is a tremolo.

Let the organ play for some ten seconds, then press `r`: those ten
seconds now play over and over ([lesson 2](02-listening.md)), and you
can take your time.  To compare with and without the tremolo, select the
Envelope send and press `b`, then `b` again.

Try other values while the passage repeats: a depth of 2 is gentle, 10 is
dramatic.  Set the wave to Square, and the organ is chopped into
pieces.  Then set it back to Sine.

A solo follows the selection, as [lesson 2](02-listening.md) shows.  So
to hear the organ alone, select the Organ bus and press `s`, but press
`s` again before you go back to the Slow wave: you would hear only that
bus, which is silent.

## Make the organ turn: auto-pan

Many organs of the 1970s played through a Leslie, a cabinet whose
speakers turn: the sound goes around the room.  This organ did too.  But
its two microphones are at the same place in the mix, so it does not
travel from one side to the other.  Let us make it travel.  You need
headphones, or two speakers.

The slow wave is ready: it only has to move the pan instead of the
volume.

1. Open the Slow wave bus, and press Enter on its Envelope send.
2. Go up to its **Moves** line, "Moves: Organ, Volume/Gain", and press
   Enter.  Choose "Organ (bus)", then Pan.
3. The depth went back to 0, because a pan is not in dB but in %.  Set
   it to 40: the organ goes from 40% left of its place to 40% right.
   At 50, it goes all the way to each side.
4. On the Oscillator, set freq to 0.8.

If the passage still repeats, you hear the organ go slowly around.  If
not, play from marker 2 again, and press `r` as before.  This is the
slow speed of a Leslie.  Now set freq to 6.5, its fast speed.

An organist goes from one speed to the other as the song asks: slow in
the verse, fast when the music lifts.  You can too, with what
[lesson 8](08-automation.md) taught:

1. Set freq back to 0.8, and press `r` to stop repeating: the song plays
   on.
2. Press Left to leave the Oscillator's parameters: the [new marker
   key](04-markers.md#the-new-marker-key) does not work there.  Press that key
   where the organ should speed up.  Pause, and go to that marker.
3. Press Enter on the Oscillator again.  On its freq, press Shift+A, then
   set it to 6.5.

## Make it go around you

So far the organ only goes from side to side.  The horn of a real Leslie
turns: it is louder when it passes in front, and softer when it is at
the back.  So the volume must move too, at the same speed as the pan,
but a quarter of a wave ahead: loudest when the organ is in the middle
on its way to the right, softest when it is in the middle on its way
back.  That is what the phase is for.

1. Make one more bus, "Front and back", and add an Oscillator to it.
2. On its freq, press Shift+L to link it ([lesson 10](10-linking.md)).
   Type `slow freq` to find "Slow wave: Oscillator freq", and choose
   "Same value", then to keep Slow wave's values.  The two now have the
   same speed everywhere, the change at your marker included.
3. Set its phase to 90.
4. Back in the bus's effects, with the Oscillator selected, add an
   Envelope send as before: "Organ (bus)", Volume/Gain, follows Wave,
   and depth 3.
5. Set the bus's Output to Nowhere.
6. If the song was playing, pause it and play again, to put the two
   waves in step.

Listen with headphones: the organ goes around, nearer in front and
farther at the back.  To hear what the second wave brings, press `b` on
its Envelope send, then `b` again.  And with a phase of 270, the organ
goes around the other way.

You made the organ louder at the beginning, to hear it well.  Now that
the effect is set, lower it again: select the Organ bus and press `-`
eight times.

## What you learned

- An Oscillator in a bus makes a tone; freq is its pitch, and wave its
  colour.
- A slow one moves another value through an Envelope send whose follows
  is Wave, in a bus whose Output is Nowhere.
- Moving a pitch makes a vibrato, a volume a tremolo, a pan an
  auto-pan.
- Two waves at the same freq, a quarter of a wave apart by their phase,
  make a sound go around: one moves the pan, the other the volume.
- The Moves line chooses another value to move; check the depth then.

Next: [Lesson 23: Removing a small glitch](23-small-glitch.md).
