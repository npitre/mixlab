# Demo projects

Six recordings to try MixLab on, each split into its tracks as it was
recorded: four bands recorded live in a studio, a jazz quartet recorded live,
and a classical chamber concert.  MixLab carries only the project files.  The
audio comes from the 'Mixing Secrets' Free Multitrack Download Library
of Cambridge Music Technology, and `make demos` downloads it:

```bash
make demos                       # all six: about 2.3 GB to download
tools/fetch-demos.sh nicki-bluhm # or only those named
```

Then open one, for example `mixlab demos/nicki-bluhm/nicki-bluhm.mixlab`.

| Demo | Recording | Tracks | Download |
|------|-----------|--------|----------|
| `bronze-radio-return` | Bronze Radio Return, "Mister, Mister": indie and roots rock, live in a studio | 21 | 358 MB |
| `nicki-bluhm` | Nicki Bluhm & The Gramblers, "Go Go Go": country soul, live in a studio | 17 | 502 MB |
| `bosnian-rainbows` | Bosnian Rainbows, "Morning Sickness": alternative rock, live in a studio | 9 | 396 MB |
| `leftover-salmon` | Leftover Salmon, "River's Risin'": bluegrass rock, live in a studio | 15 | 823 MB |
| `funny-valentines` | The Funny Valentines, "Sleigh Ride": a jazz quartet recorded live, a 24-second excerpt | 7 | 30 MB |
| `asam-bach` | Asam Classical Soloists, J.S. Bach's "Jesu bleibet meine Freude", in concert | 5 | 155 MB |

## What the projects hold

Each project is a starting mix, not a finished one:

- Each track's level comes from its measured loudness and a typical
  balance for its instrument.  In `nicki-bluhm`, the levels and pans
  instead follow the engineers' own rough mix, which comes with the
  tracks.
- The tracks are panned as the band stood, roughly.
- A high-pass filter cleans the low end of everything but the kick and
  the bass.  Lead vocals go through a compressor.
- The drums, where there are any, go through a drum bus with gentle
  compression.  A reverb bus gets a share of the vocals, the snare and
  the instruments through sends.
- In the four studio recordings, markers are placed where the vocals
  come in and where the outro starts, and in `bosnian-rainbows` at the
  instrumental breaks too.
- Each mix sits at about -16 LUFS, under the master limiter.

The compressors are SC4 and the reverb is Zita-Rev1, from the
recommended plugins (see [RECOMMENDED_PLUGINS.md](../docs/RECOMMENDED_PLUGINS.md)).
Without them, MixLab plays the projects with those effects passed
through: the reverb bus then adds a little of the dry sound instead of
reverb.

A few things come from the recordings themselves:

- In `bronze-radio-return`, the left overhead's file stops at 2:06.8
  (it is cut short in the archive).  An automation at a marker centres
  the right overhead from there.  The two Nord Electro tracks of the
  archive are silent, and left out.
- In `leftover-salmon`, each singer had two microphones.  The project
  plays one and keeps the other muted, to compare them.
- In `nicki-bluhm`, the two room microphones are muted: unmute them to
  hear what they add.

## Live recordings, and their bleed

All six were recorded live, with the musicians playing together in
one room.  Each microphone picks up the rest of the band and the room
as well as its own source: the drums ring through the vocal
microphones, the guitar amplifier through the drum microphones.  The
mixes are therefore less crisp than those of tracks recorded one at a
time in a studio.  A track turned up brings some of the others up with
it, and reverb on a vocal also puts reverb on the drums it picked up.
This is good enough to try MixLab on, and it is how a live recording
is mixed.

The vocals gain the most from cleaning.  A neural voice separator
takes the voice out of a vocal track and leaves the bleed behind:
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator),
with its MelBand RoFormer vocal model by Kim, does it well on the
vocal microphones of live recordings.  For example:

```bash
pip install "audio-separator[cpu]"   # in a virtual environment
audio-separator -m vocals_mel_band_roformer.ckpt --single_stem Vocals \
    --mdxc_overlap 2 --output_dir demos/nicki-bluhm/audio \
    "demos/nicki-bluhm/audio/NAME.wav"
```

It writes the separated voice next to the original, under a name of
its own, and downloads the model (about 900 MB) the first time.
`make clean` removes the separated files with the rest of the audio.
Without a graphics card it takes a few minutes per minute of audio.
Then, in MixLab, open the track's details and choose the separated
file on its file line: it replaces the original, with the track's
name, effects and offset kept, and Ctrl+Z puts the original back.  The
separated voice is not perfect: listen to it alone first, especially
where the band is loud.

## Terms of use

These multitracks are for educational, non-commercial use only: mixing
practice, classroom use and the like.  They are not part of MixLab and
are not covered by its license.  The terms are set by the library and
its contributors; see the library's
[FAQ](https://cambridge-mt.com/ms3/mtk-faq/) and the `Readme.txt` that
comes with each archive.

The four bands recorded live in a studio were recorded by Telefunken
for its "Live from the Lab" series, which asks for this notice:

> All audio files have been engineered and recorded by TELEFUNKEN
> Elektroakustik and are presented for educational and demonstrational
> purposes only.

Support the artists: [Bronze Radio Return](http://www.bronzeradioreturn.com),
[Nicki Bluhm](http://www.nickibluhm.com/),
[Bosnian Rainbows](http://bosnianrainbows.bandcamp.com/),
[Leftover Salmon](http://www.leftoversalmon.com),
[The Funny Valentines](http://www.thefunnyvalentines.de),
[Asam Classical Soloists](https://www.facebook.com/asamclassicalsoloists).

## When a download fails

The library renames and moves its archives from time to time.  When an
address no longer works, or an archive is no longer the one a project
was made with (its checksum, in `demos.list`, differs), `make demos`
says so and names the artist to look for in the library's
[listing](https://cambridge-mt.com/ms3/mtk/).  Download the archive
from there into `demos/.zips/` and run `make demos` again.  A
changed archive may hold other files than the project expects: MixLab
then says which tracks are missing.

`make demos` deletes each archive once it is unpacked; with
`KEEP_ZIPS=1` it keeps them in `demos/.zips/`.  `make clean` removes
the downloaded audio and the archives; `make demos` fetches them again.
