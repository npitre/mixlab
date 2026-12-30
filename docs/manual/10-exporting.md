# Exporting

Exporting writes the mix to an audio file, to listen to it elsewhere, to
publish it or to send it to someone.  The file sounds like what you hear.
It is usually written much faster than it would play.

- [The export screen](#the-export-screen)
- [Which format to choose](#which-format-to-choose)
- [What is in the file](#what-is-in-the-file)
- [While it exports, and after](#while-it-exports-and-after)
- [To and from Nama](#to-and-from-nama)

To learn by doing, see the lesson on
[exporting](../howto/11-exporting.md).

## The export screen

**`:export`** opens it.  **Up and Down** select a line, **Enter** on a line
changes it, and Enter on **Export**, the last line, writes the file.  The
settings are saved with the project, so most of the time you only press
Enter on Export.

- **Start** and **End**: the whole project at first.  Set them to export only
  a part: one song of a concert, for instance.  Type a marker's number, a part
  of its name or a time, or choose a place in the list, [by
  ear](02-listening.md#choosing-a-place-by-ear).  If you move a marker, the
  export follows it, but a time stays the same.  The duration is shown under
  them.
- **Format**: see [below](#which-format-to-choose).
- **Sample rate**: that of the project at first, or another from 44.1 to
  192 kHz.  MP3 has 32, 44.1 and 48 kHz, and Opus only 48.
- **Sample width** (FLAC and WAV): how precisely each sample is written.
  24 bits is the default.  Choose 16 only if someone asks for it, for a CD
  for instance.  WAV also has 32-bit float, for a file that will be worked on
  again in another program.
- **Dither** (at 16 bits): adds a very soft noise that hides the loss of
  precision.  Leave it on.
- **Compression level** (FLAC), from 0 to 8, 5 at first: a higher level
  makes a smaller file, more slowly.  The sound is the same at every level.
- **Bit rate** (MP3 and Opus): a higher rate sounds better and makes a
  larger file.  MP3 goes from 128 to 320 kbit/s, 320 at first, or has a
  variable rate: V0 (the best), V2 or V4.  Opus goes from 64 to
  256 kbit/s, 160 at first.
- **File**: its name, in the project's directory.  Type a path to write it
  elsewhere.  It is that of the project's file at first, and the extension
  follows the format.

If a file of that name exists already, a note under the File line says so.  It
is overwritten once the export is complete, and not if you cancel it.  MixLab
refuses to overwrite a file that a track of the project plays.

## Which format to choose

| Format | Use it for |
|--------|------------|
| FLAC | Keeping the mix, or sending it to someone who works on it.  Nothing is lost, and the file is smaller than WAV |
| WAV | A program that does not read FLAC.  At most 4 GB, which is about 4 hours at 24 bits and 48 kHz, or 3 in float |
| MP3 | Listening anywhere.  A part of the sound is lost, and hardly heard at 320 kbit/s |
| Opus | The smallest files for the same quality.  Older players do not read it |

MP3 and Opus need libraries that may not be installed.  The list of formats
then says which one is missing, and the
[README](../../README.md) how to install it.

An Opus file is always at 48 kHz, and an MP3 file at 48 kHz at most.  When
the file's rate is not the project's, the effects are computed at the file's
rate, and the result can differ very slightly from what you hear.

## What is in the file

The file holds the master mix: the tracks, the buses and all the automation.

- **Muted tracks** are left out.
- **Solo, the probe, the speed and playing backward** have no effect on it.
- **Tracks and buses that go to a device of their own** are left out.
- **[Stems](03-tracks-buses-outputs.md#stems)** are written at the same time,
  each in its own file, named after the stem, beside the mix and in the same
  format.  They do not go through the Master's effects, its volume or its
  limiter, so a stem can be too loud.  The status line then says that some of
  its frames were clipped: lower the volume of that track or bus.

**Mono or stereo**: the file is mono if everything in it is mono, that is,
if no track is panned and no effect makes stereo.  Otherwise it is stereo.
Most reverbs make stereo.  To make a mono file from any mix, add
[Stereo to mono](04-effects.md#stereo-to-mono) at the end of the Master's own
effects.

If the sound of a project has no end, such as that of an oscillator alone,
set the export's End: type a time, which may be after the end of the project.

## While it exports, and after

The header says EXPORTING.  You can go on listening meanwhile: the keys
that play, move in time, go to a marker (Tab and 0 to 9, but not `g`), repeat and change the speed work.
The others wait until the export is done.  **ESC** cancels it.

When it is done, the status line describes the file, and names the stems
written:

```
Exported to song.flac: -14.3 LUFS, true peak -1.0 dBTP, no frames clipped
```

- **LUFS** is how loud the file is on average, as the ear hears it.
  Streaming services use it to play everything at the same loudness: many
  aim at -14.  Podcasts are often made at -16.  To change it, change the
  Master volume and export again.
- **True peak** is the highest level that a player will reach.  The limiter
  keeps it at its ceiling, -1 dB unless you changed it.
- **Frames clipped** counts what was cut off at full scale.  With the
  limiter on, there should be none.

A mono file starts with "mono", and its loudness reads 3 dB lower than the
same sound in a stereo file.

## To and from Nama

[Nama](https://github.com/bolangi/nama) is another recorder and mixer for
the terminal.  Two programs convert projects between it and MixLab:

```bash
nama2mixlab ~/nama/song              # makes song.mixlab, here
mixlab2nama song.mixlab ~/nama/song  # makes that Nama project
```

If MixLab is not installed, they are in the `tools` directory.

They only read the original project.  They are experimental: each one says
what it could not convert, and you should listen to the result before you
rely on it.  Run it with `--help` for its options.

[Ducking and other envelope sends](06-links-and-ducking.md#envelope-sends)
become ordinary automation in Nama: they sound the same, but no longer
follow the sound if you change it there.  What moves too fast for Nama is
left out, and `mixlab2nama` says so.  A slow sine that moves a volume or
a pan stays an oscillator in both directions.

## All the keys and commands of this chapter

| Key or command | Action |
|----------------|--------|
| `:export` | Open the export screen, from anywhere |
| Up / Down | Select a line |
| Enter | Change the line, or export |
| Left or ESC | Leave the screen |
| ESC, while it exports | Cancel the export |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
