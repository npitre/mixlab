# Lesson 19: Two versions of one voice

On stage, a singer's microphone picks up everything around it: the drums, the
guitar amplifier, the other singers.  This is called bleed.  When you make
the voice louder, the bleed gets louder too, and the whole mix becomes less
clear.

Some programs can separate a voice from the rest of a recording.  They give
you a clean version of the track, with the voice and little else.  But the
clean version is not always better.  A whisper, a word that is spoken, or a
shout can come out damaged.  And between the songs, the applause and the
laughs are gone.

So you keep both versions, and use the best one for each passage.  In this
lesson:

1. You make a clean version of the singer's track.
2. You use it in place of the original.
3. You bring the original back for one passage.
4. You bring it back for all the talks of a concert at once.
5. You mix the two versions together, on two tracks.

This lesson goes on from [lesson 18](18-concert.md), with the concert that
you saved there.

## Make the clean version

MixLab does not do this itself: you need another program.  Here is one that
is free and does it well,
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator).
Any other will do.

If you do not want to install anything now, go to the next section: it says
what to do without it.

You type what follows in a terminal, not in MixLab.  First, install the
program.  You do this only once.  It takes a lot of room on the disk, and it
needs `ffmpeg`, which your distribution has:

```bash
python3 -m venv ~/separator
~/separator/bin/pip install "audio-separator[cpu]"
```

Then go to the directory of the demo project, and give the program the file
of the singer:

```bash
cd demos/nicki-bluhm
~/separator/bin/audio-separator -m vocals_mel_band_roformer.ckpt \
    --single_stem Vocals --mdxc_overlap 2 --output_dir audio \
    --custom_output_names '{"Vocals": "lead-clean"}' \
    "audio/NBATG - Lead Vox - M80.wav"
```

The second command is long, but it says simple things:

- `-m` chooses the model, which is what knows how a voice sounds.  The first
  time, the program downloads it (about 900 MB).
- `--single_stem Vocals` asks for the voice only, and not for the rest.
- `--mdxc_overlap 2` asks for a better result, which takes more time.
- `--output_dir` says where to put the new file, and `--custom_output_names`
  gives it its name, `lead-clean`.
- The last line is the file to work on.

Now wait.  Without a powerful graphics card, it takes several minutes for
each minute of music: on a fast computer, this song took 12 minutes.  When it
is done, there is a new file in the `audio` directory, `lead-clean.flac`.
The original is still there, and has not changed.

With another program, take care of two things.  Give it the whole file of the
track, from start to end.  And do not cut or move the result: both files must
start at the same moment, so that MixLab can go from one to the other without
a jump.

## Give the track the clean version

Open the concert of lesson 18:

```bash
mixlab concert.mixlab
```

1. Select "Lead vocal" and press Enter to open it.
2. Press the Up arrow key until you are on the File line.  It says which
   recording this track plays.
3. Press Enter.  A list of files opens, with those of the `audio` directory.
4. Type `lead-clean` to find the new file, and press Enter.

   If you did not make it, type `backing vox - m80` instead.  This is the
   microphone of another singer, and you will pretend that it is the clean
   version.  The lead singer sounds far away in it, so it will be easy to
   hear which file plays.

The File line now names the new file.  All the rest of the track is as it
was: its volume, its effects, its scene.

Compare the two versions:

1. Press `s`, to hear this track alone.
2. Press `1` to go to Vocals 1, then Space to play.  You hear the clean
   version.
3. Let it play, and press Ctrl+Z.  This undoes your last change, so the
   original comes back.  Listen to the instruments behind the voice.
4. Press Ctrl+Y, which does again what you have undone: the clean version is
   back.  Go from one to the other as many times as you like.
5. End with Ctrl+Y, and check that the File line names the clean version.
   Press `s` again to hear all the tracks, and Space to pause.

Do this before you cut the track in pieces.  A track made of pieces has no
File line, because each piece has its own.

## Bring the original back for a passage

With your own recording, you would now listen to the clean version from start
to end, and look for places where it sounds damaged.  In this song, the clean
version is good, so you will practise on a line that needs no repair.  After
this line, the singer pauses for two seconds.  In the original, you hear the
band in this pause, and in the clean version, almost nothing.  So you can
easily tell which one plays.

The line is from 0:22.2 to 0:29.6.  Choose which version plays there:

1. With "Lead vocal" selected, type `:comp` and press Enter.  MixLab asks where the
   passage starts, with a list of the markers.  There is no marker at this place,
   and you do not need one: type the time, `0:22.2`, and press Enter.
2. MixLab asks where the passage ends.  Type `0:29.6` and press Enter.  You know
   the list that opens from [lesson 14](14-comping.md): the takes that could play
   here.  The passage plays over and over, with one second before and after it.
   "This track's lead-clean.flac (now)" is selected.
3. The other lines are the other tracks of the project, which are of no use
   here.  The original is not in the list, since no track plays it any more.
   Press the Down arrow key to go to the last line, "Another file...", and
   press Enter.
4. A list of files opens, with those of the `audio` directory.  Type
   `lead vox` and press Enter.  You are back in the list of takes, which
   has a new line, "NBATG - Lead Vox - M80.wav".  This is the original, and
   it is playing.
5. Press the Up arrow key to hear the clean version, and the Down arrow key
   to hear the original.  Compare them as long as you like.  Press `s` to
   hear the voice alone, and `s` again to hear it with the band.
6. When the original is selected, press Enter to keep it.
7. The song goes on.  Press Space to pause.

Do the same wherever the clean version is damaged.  In your own recordings, you will
not know the times.  You can then find each end by ear: when MixLab asks for it,
press Space to play, and Space again to pause at the right place.  A line named
"Here" is then selected, with the time of this place.  Press Enter to choose it.

### See which version plays where

1. Press Enter on "Lead vocal" to open it.
2. Press the Up arrow key until you are on the Pieces line, which has
   replaced the File line, and press Enter.

You see three pieces, and the file that each one plays:

```
  Piece               Start          End  File
  Lead vocal 1     0:00.000     0:22.200  audio/lead-clean.flac
> Lead vocal 2     0:22.200     0:29.600  audio/NBATG - Lead Vox - M80.wav
      Offset: +0.000 s; fades in 10 ms, out 10 ms
  Lead vocal 3     0:29.600     3:37.810  audio/lead-clean.flac
```

It is still one track, with one volume and one set of effects.  What you
change on it is for both versions.

Where two pieces meet, one fades out while the other fades in.  It is very
short, 10 milliseconds.  If you hear the bleed come and go, a longer fade
hides it better: [lesson 13](13-cutting.md) shows how to set it.

Press Left twice to go back to the tracks view.

## Bring it back for all the talks

In a concert, the clean version is right for the songs.  During the talks,
the original is better, because the singers' microphones also caught the room,
the laughs and the applause.

Twenty talks would be twenty passages to choose with `:comp`.  But you have
a scene that already says where the talks are, so MixLab can do them all at
once:

1. Select "Lead vocal" and press Enter to open it.
2. Type `:comp-scene` and press Enter.  MixLab asks which scene, and says how
   many times it is used.
3. Press the Down arrow key until you are on "Talk (2 uses)", and press Enter.
4. MixLab asks which take to use there.  Type `another` to find "Another
   file...", and press Enter.
5. Type `lead vox` and press Enter, as you did for the passage.

The status line says "Lead vocal: 2 passages of Talk from audio/NBATG - Lead
Vox - M80.wav".  In the list of the pieces, both talks now play the original,
and the songs play the clean version, except for the passage that you chose
before.

But you do not hear this microphone in the talks yet.  In lesson 18, you
turned it off there, with an Amplitude at 0%.  Now that you want to hear the
room through it, turn it on again:

1. Press Left to go back to the tracks view, then Right twice to go to the
   scenes view.
2. Select Talk and press Enter.  The screen of the scene lists its values.
3. Go down to the line "Lead vocal   Amplitude   amplitude   0 %" and press
   Enter.  Type `100` and press Enter.
4. Press Left to leave this screen, then Left twice to go back to the tracks
   view.

This one change is for all the talks.  To hear it:

1. Select "Lead vocal" and press `s`, to hear it alone.
2. Press `g`, type `talk` and press Enter.  Press Home to go back 8 seconds,
   then Space to play.  At first, you hear the clean voice.  When the talk
   starts, you hear all that was around the microphone: this is the
   original.
3. Press Space to pause, and `s` to hear all the tracks.

In a real concert, the room may be too soft in the talks.  Make the track
louder there: select it, press Shift+E until the status line says "gain-db
edits go to: Talk scene: all uses", and press `=` as many times as needed.

Type `:save` and press Enter if you want to keep this project.  Then type
`:quit` and press Enter.

## Mix the two versions together

Sometimes the clean voice alone sounds too dry, as if the singer were not in
the same room as the band.  A little of the original under it helps.  This
time, both versions must play at the same moment, so you need two tracks.

Start again from the demo song, where the track is not cut in pieces:

```bash
mixlab nicki-bluhm.mixlab
```

### Add a volume for the mix of the two

The two tracks will have the same effects, set in the same way.  Only one
thing must differ: how much of each version you hear.  An Amplitude effect
is made for that:

1. Select "Lead vocal" and press Enter to open it.
2. With Volume/Gain selected, press `a`, to add an effect after it.  Type
   `amplitude` and press Enter.
3. Press Left to go back to the tracks view.

### Make the second track

1. In the tracks view, with "Lead vocal" selected, type `:duplicate` and press
   Enter.  A copy appears just below, "Lead vocal copy".  It plays the same
   file, and has the same effects.  It is selected.
2. Type `:rename` and press Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type `Lead clean`, and press Enter.
3. Press Enter to open this track.  Press the Up arrow key until you are on
   the File line, and press Enter.
4. Type `lead-clean` and press Enter.  (Or `backing vox - m80`, if you did
   not make the clean version.)
5. Press Left to go back to the tracks view.

### Link the two

If you make the voice louder, both tracks must follow.  You could change each
of them every time, and forget one.  Link them instead:

1. Press the Up arrow key to select "Lead vocal", the original.
2. Type `:link-track` and press Enter.  A list of the other tracks opens, each
   with a box, `[ ]`.
3. Type `lead clean` to find the other track, and press Enter.  This ticks its
   box, which becomes `[x]`.
4. Press Enter again to link the tracks that are ticked.

The status line says "Lead vocal linked with Lead clean".  All the effects
that they have in common are linked, except the Amplitude.  MixLab leaves it
out on purpose, because it is what tells the two versions apart.

Press `-` once, and look at the two volumes: both go down.  Press `=` once to
come back.

### Choose how much of the original you hear

For the moment, both versions play at full level, so the voice is too loud.

1. With "Lead vocal" selected, press Enter to open it.
2. Go to Amplitude with the Up or Down arrow key, and press Enter.
3. Press `1` to go to Vocals 1, then Space to play.
4. Press Enter to change the value, type `0`, and press Enter.  You hear only
   the clean version.
5. Press Enter again, type `20`, and press Enter.  A little of the room comes
   back around the voice.
6. Press Enter once more, and use the Up and Down arrow keys to look for the
   level that you like.  Press Enter to keep it.

An effect that you add later to one of the two tracks is not linked.  This is
useful: a pitch corrector, for example, works much better on the clean voice
alone.

## More reverb, and less of the voice itself

You can also use an Amplitude to make a voice sound far away.  A send takes
the sound at the place where it is in the list of effects, and gives it to
the reverb.  What comes after the send does not change what the reverb gets.
So, if you lower the voice after the send, you hear less of the voice, and as
much reverb as before:

1. Open the track, and select its last effect, "Send to Reverb".
2. Press `a`, type `amplitude`, and press Enter.  The new effect is after the
   send.
3. Type `:rename` and press Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type `Dry`, and press Enter.  The dry sound is the one
   without reverb, so this name will remind you of what this effect is for.
4. Press Enter to open it, then Enter again to change its value.  Lower it
   with the Down arrow key while the song plays, and listen to the voice go
   away.  Press Enter to keep the level that you like.

## A file repaired elsewhere

The File line is not only for voices.  When you repair a recording with
another program, to remove a crackle for example, open its track, go to the
File line, press Enter and choose the new file.  All the settings of the track
stay, and Ctrl+Z brings the old file back.

If the track is made of pieces, each piece has its own File line.  Open the
list of the pieces, press Enter on the one to change, and go to its File line.

## What you learned

- The File line gives a track another recording, and keeps its settings.
- `:comp`, then "Another file...", brings the original back for a passage.
- `:comp-scene` does it wherever a scene is used, such as in all the talks.
- `:duplicate` and `:link-track` make two tracks that stay set alike, to mix
  two versions of one voice.
- An Amplitude after a send lowers the voice, and not its reverb.

Next: [Lesson 20: Fixing a few seconds](20-fixing.md).
