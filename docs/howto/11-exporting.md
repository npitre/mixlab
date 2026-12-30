# Lesson 11: Exporting

Exporting writes the mix to an audio file that anyone can play: to
send to the band, to put online, to burn on a disc.

This lesson uses the demo song, "Go Go Go": open it as in
[lesson 1](01-getting-around.md).

## Export the whole song

Type `:export` and Enter.  The export screen lists its settings:

```
  Start: the start of the project at 0:00.000 […]
  End: the end of the project at ... […]
  Format: FLAC (lossless, compressed) […]
  ...
  File: nicki-bluhm.flac […]
> Export  Enter exports
```

The Export line is selected: press Enter.  When it is done, the status
line says what the file holds, for instance:

```
Exported to nicki-bluhm.flac: -14.3 LUFS, true peak -1.0 dBTP, no frames clipped
```

The file is beside the project.  LUFS is how loud the song is, as
streaming services measure it; the true peak and the clipped frames
tell you whether it distorts.  "No frames clipped" is what you want.

## Choose the format

Go up to the Format line and press Enter:

- **FLAC**: the full quality, in a smaller file.  The best to keep or
  to send for more work.
- **WAV**: the full quality, uncompressed.  For programs that do not
  read FLAC.
- **MP3** and **Opus**: much smaller files, with a slight loss of
  quality.  For sending by email or putting online.  Opus sounds
  better than MP3 at the same size, but MP3 plays everywhere.

The lines under Format change with it: the bit rate for MP3, the
sample width for WAV, and so on.  The defaults are good choices.

## Export only a part

The Start and End lines say what part of the project goes to the file.  To
export from Vocals 1 to Outro:

1. Go to the Start line and press Enter.  A list opens, with the start of the
   project and the markers.
2. Press the Down arrow key until Vocals 1 is selected.  The playback goes to each
   marker you select, so you can press Space to hear what is there, and
   Space again to pause.  A pause away from a marker selects a line named
   "Here": it stands for the place where you paused, and you can choose it too.
3. With Vocals 1 selected, press Enter.
4. Go to the End line and press Enter.  Select Outro in the same way, and press
   Enter.

The Duration line says how long the part is.  To go back to the whole
project, choose the first line of the list for Start, and the last one
for End.

## Export one track or bus alone: stems

A mixing engineer may ask for the drums, the bass and the vocals in
files of their own: stems.  Open the Drums bus, go to its Output line,
press Enter and choose "A file when exporting (stem)", then name it
"drums" (Ctrl+U erases the name offered).  The next export writes drums.flac beside the mix.

A stem is not in the mix anymore, and you do not hear it, except
soloed.  Set its Output back to Master after the export.

## Listen while it exports

The export runs in the background: you can keep listening and moving
around meanwhile.  ESC cancels it.

## What you learned

- `:export`, then Enter on Export, writes the mix beside the project.
- Keep the mix in FLAC; share it in MP3 or Opus.
- Start and End can be markers or times, and a track or bus can go to a file
  of its own.

Next: [Lesson 12: Recording yourself](12-recording.md).
