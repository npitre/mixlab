# Lesson 20: Making room for a sound

When two sounds play at once, one can hide the other: the guitars cover
the words, the bass covers the kick.  You could lower the guitars for
the whole song, but then they are too quiet when nobody sings.  In this
lesson, MixLab lowers one track by itself, only while another one is
heard.  This is called ducking.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## The bass makes room for the kick

1. In the tracks view, select the Kick.
2. Type `:duck` and Enter.  MixLab asks which track to lower: choose
   Bass and press Enter.

The status line says "Bass goes down by 4 dB while Kick is heard".  Open
the Kick (Enter): you are on its new effect, "Ducking: Bass,
Volume/Gain".  It listens to the kick, and moves the volume of the bass.  It
changes nothing in the kick itself.

Open the Bass too: beside its volume it says "moved by Kick".  Its
volume is still yours: `=` and `-` change it as before, and the kick
lowers it from there.

## Tell it when to act

The kick's microphone hears the other drums too, more softly.  The
effect must act on the kick's strokes, and not on the rest.  Two values
say so:

- while the kick is under **low-db**, the bass does not move;
- when the kick reaches **high-db** or more, the bass goes down by the
  whole **depth**: 4 dB here, not down to silence.

Between the two, the bass goes down by a part of the depth: the louder
the kick, the lower the bass.

Press Enter on the Ducking effect and play the song.  The last line of
the screen says how loud the kick is now, and how much the bass is
moved: "Heard: -9.5 dB; moved by: -4.0 dB".  Read it on the strokes, then
between them.  Here the strokes are above -14 dB, and the rest is mostly
under -30 dB.  So set low-db to -20 and high-db to -12, as you set any
value: Enter, type it, Enter.  The softest strokes then lower the bass a
little less than the loudest ones.

## Tell it how fast

The values that `:duck` chooses suit a voice, whose words follow each
other.  A stroke of the kick is short, so the bass should go down at
once, and come back quickly:

| Value | For a voice | For the kick |
|---|---|---|
| attack-ms: the time to go down | 20 | 1 |
| hold-ms: how long it stays down after the sound | 300 | 0 |
| release-ms: the time to come back | 500 | 150 |
| ahead-ms: how early it starts | 50 | 0 |

Set the four values for the kick.  Then listen, and change **depth**: at
-10 dB, you hear the bass pump with the kick; at -3 dB, you hear only a
clearer kick.  Press `b` in the Kick's effects to
turn the ducking off and on again, and compare.

## The music makes room for a voice

For a voice over music, lower all the music at once:

1. Make a bus for it, "Music" (`:new-bus`), and send the guitars, the
   keyboard and the others to it, as in [lesson 7](07-buses.md).  The
   voice does not go there.
2. Select the voice, type `:duck`, and choose Music.

Then read the level on the Ducking effect's screen, while the voice
sings and while it is silent, and set low-db and high-db between the two.

This needs a voice recorded apart from the music.  The Lead vocal of
this song would not do: the band played in the same room, and its
microphone hears the drums as loud as the voice.  The music would stay
down all the time.  Your own voice, recorded with headphones on as in
[lesson 15](15-overdubs.md), has nothing else in it.

If your concert has the voice twice, as in
[lesson 18](18-two-versions.md), duck with the cleaned-up track.

## Only in some places

The depth is a value like any other: it can change along the song
([lesson 8](08-automation.md)), or in a scene
([lesson 9](09-scenes.md)).  At 0, nothing moves.

## Moving something else

`:duck` moves a volume.  `:envelope-send`, in a track's effects, does the
same with any value: it asks which track, then which effect, then which
value.  The reverb can go down during the words and come back between
them, or a filter can open when the guitar plays louder.  It starts with
a depth of 0: set it to say how far the value goes, up or down.

## What you learned

- `:duck` lowers a track or a bus while the selected track is heard.
- low-db and high-db say from what level: read the level on the effect's
  screen while the song plays.
- A kick needs a quick movement, a voice a slow one.
- `:envelope-send` moves any other value the same way.

Next: [Lesson 21: Playing with oscillators](21-oscillators.md).
