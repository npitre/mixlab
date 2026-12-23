# Lesson 5: Effects

An effect changes the sound of a track: a filter takes away the low or
the high end, a compressor evens out the loud and soft parts, a reverb
puts the sound in a room.  In this lesson you open a track, add an
effect, set it, compare with and without, and put the effects in
order.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Open a track

Select the Rhodes in the tracks view and press Enter.  Its screen
shows, from top to bottom:

- its name and its level meter;
- its details: its name, its file, its offset, its mute and solo;
- its effects, in the order the sound goes through them, each with
  its settings;
- its Output: where its sound goes next.

The Up and Down arrow keys move between these lines.  The Left arrow
key goes back to the tracks.

Every track starts with two effects, Volume/Gain and Pan: the volume
and pan of lesson 3.  The Rhodes has two more, a highpass filter and a
send to the reverb: this lesson and lesson 7 come back to them.

## Set an effect: its parameters

The `=` and `-` keys of lesson 3 are shortcuts: they change the
Volume/Gain effect's gain.  The `j`, `k` and `l` keys change the Pan
effect.  You can also set both here, as any other effect.

Start the song with Space, so that you hear what you do.  Select
Volume/Gain and press Enter: its parameters are listed, here just one,
the gain in dB.  Press Enter on it to adjust it:

- The Up and Down arrow keys change it by a step; Shift+Up and
  Shift+Down change it by ten steps.
- Or type a value, such as `-3`: it takes the place of the one shown.
- Enter keeps it; ESC puts it back as it was.

Each change is heard at once.  The Left arrow key goes back to the
track's effect list.  The Pan effect works the same way: its one
parameter goes from 0% (fully left) through 50% (the centre) to 100%
(fully right).

## Add an effect

Select Volume/Gain and press `a`: a list of effects opens.  Type
`lowpass` to narrow it down, select "Builtin: Lowpass filter" with the
Up and Down arrow keys, and press Enter.  The filter is added after
the effect you had selected, and the status line says "Added effect:
Lowpass filter".

A lowpass filter lets the low sounds through and takes away the high
ones above a frequency.  On a Rhodes, it can soften a harsh top.

The effects marked "Builtin" come with MixLab.  The others are plugins
installed on your computer.  To find more,
[RECOMMENDED_PLUGINS.md](../RECOMMENDED_PLUGINS.md) suggests some to
start with.

## Set it

If the song is not playing, start it with Space.  Press Enter on the
filter: its parameters are listed.  The first is its cutoff frequency;
the last, On, switches the filter on and off.  Press Enter on the
cutoff frequency to adjust it, with the same keys as above, or type a
value such as `3000`.

Bring the frequency down until the Rhodes sounds too dull, then back
up a bit.  Press Enter to keep it.

The Left arrow key goes back to the track's effect list.

## Compare: bypass

Select the effect and press `b`: it is bypassed, as if it were not
there.  Press `b` again to switch it back on.  Switching back and forth
while the song plays is the surest way to know whether an effect
helps.

## Hear one point of the chain: the probe

Select an effect and press `p`: you hear the track as it is just
before that effect, alone.  Move with the Up and Down arrow keys, and
the probe follows.  Press `p` again to hear the mix.  The probe is
handy to hear what an effect does to the sound, or to find which effect
makes a noise.

## Look at what is already there

Open the Lead vocal: it has a highpass filter, which takes away the
rumble below the voice, then SC4, a compressor, which evens out its
level.  Bypass the compressor with `b` and listen to the difference.

## The order of the effects

The sound goes through the effects from top to bottom, and each one
works on what the one before it gives.  So the order changes the
sound.

On the Lead vocal, the highpass filter comes before the compressor.  A
compressor turns the voice down when it gets loud, and to it, low
rumble counts as loud: a bumped microphone stand, a breath on the
microphone.  With the rumble filtered out first, the compressor reacts
to the voice only.

To move an effect, select it and press Shift+Up or Shift+Down (Shift
with the Up or Down arrow key): it goes up or down one place, and you
hear the change at once.  Try it with the song playing: select the
highpass filter, press Shift+Down to put it after the compressor, and
listen.  Then press Shift+Up to put it back.  The difference is small
on this clean recording; it is larger on one with more rumble.

A usual order, to start with:

1. Effects that clean up: a highpass filter against rumble, a noise
   remover.
2. A compressor, to even out the level.
3. Effects that colour the sound: an equalizer, a saturation.
4. Effects that add space: a delay, a reverb.

This order is only a start.  To find what suits a track, try another
order and listen.

On a track, Volume/Gain always stays first: it cannot be moved, and
nothing goes before it.  On a bus and on the Master, the volume and
pan stay last instead, after the bus's own effects.  Every other
effect, Pan on a track included, moves freely.

Lesson 7 shows one more place where the order matters: where a send
sits in the chain.

## Remove an effect

Select it and press `d` twice.

## What you learned

- Enter on a track opens its screen, with its effects.
- Enter on an effect lists its parameters, and Enter on one adjusts
  it; `=`, `-`, `j`, `k` and `l` are shortcuts for the volume and the
  pan.
- `a` adds an effect.
- `b` compares with and without, `p` listens inside the chain.
- Shift+Up and Shift+Down change the order of the effects, and the
  order changes the sound.

Next: [Lesson 6: Working by ear](06-by-ear.md).
