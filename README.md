# MixLab

MixLab is a mixing program for multitrack live recordings. It is used
entirely from the keyboard, and is made to be easy to use with a screen
reader or a braille display. It runs in a terminal, on Linux.

You give it the tracks of a recorded show: one audio file per microphone
or instrument. You play the show and adjust levels, panning and effects
while you listen. Every change is heard at once. When the mix is right,
MixLab writes it to an audio file: FLAC, WAV, MP3 or Opus.

## Who it is for

MixLab was written for a blind sound engineer who mixes concerts of
twenty-odd tracks. Graphical audio programs are made for the mouse and
the eye. Blind engineers do use them, through screen reader support or
extensions (REAPER with OSARA, for example), mostly on Windows and
macOS, but as they say in
[interviews](https://dl.acm.org/doi/fullHtml/10.1145/3373625.3416993), a
program can be readable yet slow to work with. On Linux there is little
choice: this engineer mixed with shell scripts, and every change meant
editing a script, rendering and listening again. MixLab keeps what was
good about plain text (simple keys, a project file you can read) and
makes every change audible right away.

If you mix multitrack recordings by ear and prefer the keyboard to the
mouse, it may suit you too.

## What it can do

- Play any number of tracks together. Change each track's volume, pan,
  mute and solo while it plays.
- Add effects to any track: a few built-ins, and the LADSPA, LV2 and
  CLAP plugins installed on your computer (reverbs, compressors,
  equalizers...).
- Hear every change as you make it: any setting of any effect can be
  adjusted while the show plays, without a pause or a glitch.
- Put markers where songs, talks or solos start, and jump to them with a
  key.
- Change settings from a marker on (automation). For example, a voice
  gets more reverb in the songs and none while the singer talks. Changes
  can fade in over a time you choose.
- Save a set of settings as a scene ("Talk", "Ballad") and apply it to
  any part of the show. Change the scene once and every part using it
  follows.
- Link settings that should move together: two microphones on one
  singer, or two guitars panned left and right as mirrors.
- Group tracks into buses (all the drums, all the voices) with effects
  of their own, and share one reverb among many tracks with sends.
  Tracks and buses can also go to different audio outputs, like a
  musician's cue mix in headphones, or to files of their own (stems)
  when exporting.
- Record overdubs: play along with the show and record a new take on a
  track, placed exactly where it was played. Hear yourself live while
  you play, through the track's effects: a touch of echo on the voice,
  or a heavy autotune.
- Cut out a cough or a false start, put together the best parts of
  several takes, or take a verse out of a whole multitrack song at once:
  each join is a crossfade, fitted for you. The recordings themselves
  are never changed.
- Listen closely: repeat the last few seconds while you adjust, slow
  down without changing the pitch, play backward, and place a marker to
  the millisecond by ear. Probe a track anywhere along its effects, as a
  meter's probe on a circuit: hear and measure what reaches the
  compressor, or the voice before any effect.
- Undo and redo any change, and go back to any point of the session
  from a list of the changes made.
- Optionally, let another program read and change the mix while you
  work: an assistant in another terminal, or a script. Every change it
  makes is announced, logged and can be undone.

## Fast, even on a Raspberry Pi

MixLab has its own audio engine, written in Rust for this job:

- Multithreaded: every core of your computer works on the mix.
- Fast: on a desktop computer, a whole 2.5-hour concert exports in
  under a minute, while you keep listening.
- Snappy: jump anywhere in the show and it plays at once.
- Any sample rate, from 8 kHz to 384 kHz (hardware permitting): tracks
  recorded at different rates play together, converted as they play.
- Small machines welcome: a show of 27 tracks, full of reverbs and
  compressors, plays smoothly on a Raspberry Pi 5.

## How you use it

Everything is done with keys. Nothing needs a mouse, and nothing needs to
be learned by heart:

- `?` lists the keys of the screen you are in.
- `:` lists every action and command; type a few letters to find one.
- Space plays and pauses. The six keys above the arrows (Insert, Home,
  Page Up, Delete, End, Page Down) move back and forward in time
  (key substitutes exist for laptop keyboards). The arrows move through
  the lists and screens.

The cursor always sits on what just changed, so a screen reader or a
braille display reads the right thing.

## State of the project

MixLab is used for real mixes, but it is a personal project, used so far
by very few people. Expect rough edges.

- Linux only: it plays through PipeWire.
- No plugin windows: plugins are set through their parameters, so
  presets that only exist in a plugin's own window are out of reach.
- Recording takes one input at a time so far, which suits overdubs or a
  voice alone. Recording a whole band at once could come later.
- Audio files in and out: FLAC, MP3, Opus or WAV.

## Requirements

- Linux with PipeWire.
- Python 3.11 or newer.
- make, and Rust 1.75 or newer (cargo) to build MixLab's audio engine,
  with the C compiler it links with (gcc, usually installed with it).
- The development files of libFLAC, mpg123, lilv, Rubber Band,
  PipeWire and libdbus, plus pkg-config and libclang (for Rust's bindgen).
- For MP3 export, Opus export and Opus files: the LAME, libopusenc and
  libopusfile libraries.  MixLab works without them, and loads them
  only when they are needed.

## Install

Get the source:

```bash
git clone https://github.com/npitre/mixlab
cd mixlab
```

Then install what it needs, and build it.  On Fedora:

```bash
sudo dnf install make cargo pkgconf-pkg-config clang-devel \
    flac-devel mpg123-devel lilv-devel rubberband-devel pipewire-devel dbus-devel \
    lame-libs libopusenc opusfile python3-pyyaml python3-soundfile python3-numpy
make
```

On Ubuntu 24.04 or newer, Debian 13 (trixie), or Raspberry Pi OS based
on Debian 13:

```bash
sudo apt install make cargo pkg-config libclang-dev \
    libflac-dev libmpg123-dev liblilv-dev librubberband-dev libpipewire-0.3-dev libdbus-1-dev \
    libmp3lame0 libopusenc0 libopusfile0 python3-yaml python3-soundfile python3-numpy
make
```

On Gentoo, as root:

```bash
emerge --ask --noreplace virtual/pkgconfig dev-lang/rust-bin llvm-core/clang \
    media-libs/flac media-sound/mpg123-base media-libs/lilv media-libs/rubberband \
    media-video/pipewire sys-apps/dbus media-sound/lame media-libs/libopusenc \
    media-libs/opusfile dev-python/pyyaml dev-python/soundfile dev-python/numpy
```

Then, as yourself, after logging in again if that installed clang:

```bash
make
```

On other distributions, install the same libraries' development
packages, and Python's modules from the distribution too, or with
`pip install -r requirements.txt`.

`make` builds the audio engine. If something it needs is missing, it stops
and says what to do (`make checks` lists all it needs, and builds nothing). You can
then try MixLab right away from its source directory, without installing
it:

```bash
./mixlab.py
```

Or install it:

```bash
sudo make install                  # for everyone, in /usr/local
make install PREFIX=~/.local       # or for yourself only, without root
```

Once installed, it starts with the `mixlab` command. Installed in
`~/.local`, that needs `~/.local/bin` in your PATH (most distributions
put it there).

To install it as a package instead, `make rpm` (Fedora) or `make deb`
(Ubuntu, Debian, Raspberry Pi OS) builds one in `dist/`, and `sudo dnf
install dist/mixlab-*.rpm` or `sudo apt install ./dist/mixlab_*.deb`
installs it.  This needs the packaging tools: `rpm-build` on Fedora,
`dpkg-dev`, `debhelper` and `dh-python` on the others.  On Gentoo, `make gpkg` builds
one, and says how to install it.  On Arch Linux, copy
[packaging/PKGBUILD](packaging/PKGBUILD) into an empty directory, and run
`makepkg --syncdeps --install` there: it gets the latest release and what
it needs, builds it and installs it.

After updating MixLab, run `make` again, then `make install` as before
(with `sudo` for an install in /usr/local). `make uninstall` removes the
installed MixLab. `make clean` deletes the build files, and the Rust
libraries and demos' audio you downloaded.

Plugins are not required, but highly recommended: without them, MixLab
has only its built-in effects. See
[docs/RECOMMENDED_PLUGINS.md](docs/RECOMMENDED_PLUGINS.md) for which
ones, and how to install them.

## First steps

1. Start MixLab with no project: `mixlab`
2. Press `a` and choose an audio file. Repeat for each track.
3. Press Space to play. Choose a track with the up and down arrows; `=`
   and `-` change its volume, `j`, `k` and `l` its pan.
4. Press Enter on a track to see its effects; `a` there adds one.
5. Press `:` and choose `save-as` to save the project.
6. Press `:` and choose `export`, then Enter on Export, to write the mix
   to a file.

Next time, open the project directly: `mixlab myshow.mixlab`

No sound? `mixlab --list-outputs` lists the audio outputs. Choose
one with the `:output` command while MixLab runs (the project keeps
it), or with `--output "NAME"` when starting.

## Where to go next

- [docs/howto/README.md](docs/howto/README.md): lessons, step by step,
  from playing a song to recording, cutting and comping.
- [docs/manual/README.md](docs/manual/README.md): the manual, which
  documents every feature: what it is for, and its keys and commands.
- [demos/README.md](demos/README.md): six multitrack recordings to try
  MixLab on, from a jazz quartet to a rock band (`make demos` downloads
  them).
- [USAGE.md](USAGE.md): one page to start with: how to start MixLab, and
  the few keys to know first.
- [docs/RECOMMENDED_PLUGINS.md](docs/RECOMMENDED_PLUGINS.md): reverbs,
  compressors, equalizers and a limiter worth using on voices.
- [docs/REMOTE_CONTROL.md](docs/REMOTE_CONTROL.md): letting a script or
  an assistant work on the mix with you.
- [docs/technical/DEVELOPMENT.md](docs/technical/DEVELOPMENT.md): for
  developers: how the code is organized, tests, tools and the technical
  documents.

## License

MixLab is free software: you can redistribute it and change it under
the terms of the GNU General Public License, version 3 or any later
version (see [COPYING](COPYING)).  The code of other projects compiled
into its audio engine is under the MIT license, or one as permissive:
their notices are in [NOTICES](NOTICES).  The demo projects' audio is
not part of MixLab: its own terms are in
[demos/README.md](demos/README.md).
