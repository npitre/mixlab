# Lesson 18: Two versions of one voice

On stage, a singer's microphone picks up everything around it: the
drums, the guitar amplifier, the other singers.  That bleed gets louder
as you compress the voice, and muddies the mix.  Programs that separate
a voice from the rest of a recording can make a clean version of the
track.  The clean version is not always better, though: a whisper, a
spoken word or a shout can come out damaged.  So you keep both, and use
the best one, passage by passage.

This lesson uses lessons [9](09-scenes.md), [10](10-linking.md),
[14](14-comping.md) and [17](17-concert.md).

Take a live recording of your own, or practise on a vocal track of the
demo song, "Go Go Go" ([lesson 1](01-getting-around.md)).

## Make the clean version

A program that does this well, and is free, is
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator),
with its MelBand RoFormer vocal model by Kim.  Any other voice separator
will do.  Install it once, in a Python virtual environment:

```bash
python3 -m venv ~/separator
~/separator/bin/pip install "audio-separator[cpu]"
```

Then, from your project's directory, give it the singer's file (here
`audio/lead.flac`):

```bash
~/separator/bin/audio-separator -m vocals_mel_band_roformer.ckpt \
    --single_stem Vocals --mdxc_overlap 2 --output_dir separated \
    audio/lead.flac
```

It writes the clean voice in the `separated` directory, as a FLAC file
under a long name of its own: rename it `lead.flac`.  The first time, it
also downloads the model (about 900 MB).  Without a
graphics card, it takes a few minutes per minute of audio.

Whatever the program, give it the track's whole file, from start to end,
and keep the result as a file of the same length: it then lines up with
the original by itself.  The two versions are then never heard at the
same time: each passage plays one or the other.

## One track, the best of both

1. Open the singer's track, go up to its File line, press Enter, and
   choose the clean file.  The track now plays the clean version, with
   all its settings as they were.  Do it before cutting the track: once
   in pieces, it has no File line of its own, and each piece has one,
   on its screen.
2. Listen through the song.  Where the clean version sounds damaged,
   put a marker where the passage starts and one where it ends.
3. Go to the first marker, type `:comp`, go down to "Another file...",
   press Enter, and choose the original recording.  The passage now
   plays from the original, over and over, at the same time as before,
   crossfaded in and out.  Up and Down compare it with the clean
   version.  Press Enter to keep it.

Do the same for each damaged passage.  The list of the track's pieces
(Enter on its Pieces line) says which recording each one plays:

```
  Piece         Start          End  File
  Lead 1     0:00.000     1:12.400  separated/lead.flac
> Lead 2     1:12.400     1:31.050  audio/lead.flac
      Offset: +0.000 s; fades in 10 ms, out 10 ms
  Lead 3     1:31.050     4:02.000  separated/lead.flac
```

One track, one set of effects: whatever you change on it applies to
both versions.  If a switch between the two is heard, lengthen the
fades of the pieces on either side ([lesson 13](13-cutting.md)).

## A concert: every talk from the original

In a concert, the clean version is right for the songs, but the talks
are better from the original: with the microphones turned up, they
catch the room and the applause, which the clean version takes out.
Twenty talks are twenty passages: `:comp-scene` does them all at once,
from the Talk scene of [lesson 17](17-concert.md), whose uses are the
talks.

1. Give the singer's track the clean file, as above, if it plays the
   original.
2. On its screen, type `:comp-scene`, choose Talk, then "Another
   file..." and the original recording.  The status line says "Lead: 20
   passages of Talk from audio/lead.flac".

Every song now plays the clean version, every talk the original, in
one track.  What else differs between songs and talks goes in the Talk
scene, on that same track:

- its volume, turned up during the talks to catch the room;
- its reverb: the send's level turned down during the talks, since
  speech in a big room sounds odd.  The reverb's tail still rings on
  as the talk starts.

## Blending: two tracks

To hear a little of the original under the clean version, both must
play at once: two tracks.

1. Open the singer's track and add an Amplitude effect right after its
   volume (`a`, type `amplitude`, Enter).
2. In the tracks view, type `:duplicate` and Enter: a copy appears
   right after the track, with the same file and settings.  Rename it
   "Lead clean" (`:rename`, Ctrl+U to erase the name offered), open it, and choose the clean file on its
   File line.
3. Link the two, so that they stay set alike: select the original,
   type `:link-track`, and choose "Lead clean".  Every effect they have
   in common is linked, except the Amplitude: it is what tells the two
   versions apart.
4. Set the original's Amplitude to 20%: a little of the room comes back
   under the clean voice.

An effect added to one of them after linking, a pitch corrector on the
clean one for instance, is not linked: it stays on that track only.

## More reverb, less of the dry voice

A send to the reverb bus takes the sound where the send sits.  An
Amplitude after the send then lowers the dry voice without changing
what goes to the reverb: the voice sounds further away.  Name that
Amplitude "Dry" (`:rename`, Ctrl+U, then the name) so that you know what it does.

## A file fixed elsewhere

The File line replaces a track's recording by another at any time: a
version with a crackle removed, a keyboard track with a dropout
repaired.  Its settings stay.  Ctrl+Z puts the old file back.  On a
track made of pieces, change the file of each piece, on its screen
(Enter on it in the list of pieces).

## What you learned

- The File line gives a track another recording, its settings kept.
- `:comp` from the original brings it back where the clean version
  fails.
- `:comp-scene` takes every use of a scene from another recording: a
  concert's talks from the original.
- Two linked tracks blend both versions.

Next: [Lesson 19: Fixing a few seconds](19-fixing.md).
