# Changes

Newest first.

## 1.5.1

- **Files at another sample rate than the project's:** their conversion is
  cleaner (what it adds is 27 dB lower), keeps a little more of the highest
  treble, and is up to 7 times as fast.
- **Lowpass and Highpass:** more precise at low cutoffs, above all at high
  sample rates.

## 1.5

- **Choosing places by ear:** `:cut-show`, `:copy-show` and the export screen
  ask for the start and the end in a list of the markers, where Space plays
  from the place selected.  A time can be typed there, too.
- **Cutting and copying a whole show:** markers, automation, scenes and
  stretches follow the sound, and what is heard on each side of a join is
  what was heard before.
- **Joins on several tracks:** `:link-join` moves the same join on several
  tracks together.  `:link-track` links several tracks at once.
- **New marker key:** `:set-marker-key` chooses another one, for keyboards
  where it is hard to find or to type.
- A track's offset can be typed as minutes and seconds.
- [Lesson 15](docs/howto/15-joining.md): joining two recordings.  Many other
  lessons now say what each key does.
- A package recipe for Arch Linux.

## 1.4.1

- **Laptop keyboards:** Shift with F, G or H goes back in time, and Shift
  with V, B or N goes forward.  They do the same as Insert, Home, PageUp,
  Delete, End and PageDown.
- **Text console:** `mixlab-console-keys` makes Shift and Ctrl work with the
  arrows on kernels older than 7.1.
- **Building:** `make` says what it needs and how to install it, and `make
  checks` only checks.  The Rust crates come from your distribution, or are
  downloaded: they are no longer in the repository.
- Muting a track can be undone.
- [Lesson 23](docs/howto/23-small-glitch.md): removing a small glitch.

## 1.4

- **Punch-in:** Shift+P records a passage of a track again, in place,
  between two markers, as many times as it takes.
- Rework comping screen to make it more convivial.
- **Ducking:** `:duck` lowers a track or a bus while another one is heard:
  the music under a voice, the bass at each stroke of the kick.  More
  generally, `:envelope-send` moves any parameter with the loudness of a
  sound.  [Lesson 21](docs/howto/21-ducking.md) shows how.
- **Sidechains:** `:send` can go to the sidechain input of a plugin: a
  compressor on the music that listens to the voice, for instance.
- **Oscillator:** a new builtin effect that makes a sound of its own.  A
  slow one can move a volume (tremolo) or a pan, through an envelope send:
  see [lesson 22](docs/howto/22-oscillators.md).
- A project whose audio files are missing opens, the tracks that play them
  silent: another file can be chosen for them.
- **A manual:** [docs/manual](docs/manual/README.md) documents every
  feature, key and command.
- Less processor time where an Amplitude at 0 silences a track: the effects
  after it rest.

## 1.3

- Exporting is faster, by a third for a concert of 2 h 36, and five times
  for the same one cut into pieces: a track costs nothing where it does
  not sound, and the tracks and buses go on with the next seconds while
  the costliest finish.
- The effects of a bus rest while nothing sounds in it, as those of a
  track do: less processor time, playing and exporting.
- Documentation cleanups: the engine's design document is shorter, and split
  by subject.
- **Projects from and to Nama (experimental):** `nama2mixlab` makes a
  MixLab project from a [Nama](https://github.com/bolangi/nama) project,
  and `mixlab2nama` does the reverse.  Each lists what it could not
  convert.

## 1.2.1

- `make gpkg` builds Gentoo's package, as `make rpm` and `make deb` build
  the others.
- When PipeWire's configuration files are missing, the projects load, and
  editing and exporting work, as when PipeWire is not running.

## 1.2

- MixLab no longer needs systemd: it builds and runs on distributions
  without it, such as Gentoo with OpenRC.  Building it takes libdbus's
  development files instead of libsystemd's (`libdbus-1-dev` on Ubuntu
  and Debian, `dbus-devel` on Fedora).
- A package for Gentoo: [packaging/mixlab.ebuild](packaging/mixlab.ebuild).
- When PipeWire is not running, the project loads all the same and the
  status line says why there is no sound: editing and exporting work,
  and playing does as soon as PipeWire is started.

## 1.1

- **A track can be cut into pieces.**  `x` on a track's screen cuts it
  where you hear it.  Pieces are taken out, trimmed, moved or copied,
  and listed in a screen of their own; each join is a crossfade that can
  be heard alone, moved by ear and fitted.
- **Comping:** `:comp` plays a passage from another take, `:comp-scene`
  every passage where a scene is used, and `:insert-take` inserts a
  whole take.
- **The whole song rearranged:** `:cut-show` takes a passage out of every
  track at once and `:copy-show` plays one again elsewhere, the markers
  and their automation following.
- **Fade in and Fade out**, two new effects, with a choice of curves, on
  any track.
- **An effect switched on and off along the song:** every effect added
  to a track has an On parameter, which can be automated.
- `:duplicate` makes a copy of a track, with its effects and values.
- **Lessons**, step by step, for beginners: see
  [docs/howto](docs/howto/README.md).
- Less processor time and memory, above all for tracks mostly silent.
- An export is a mono file when everything heard in it is mono.
- A take from a stereo input is stereo: only its left side was recorded.
- The first take of a session lands where it was played: it slid for its
  first seconds.  Measure your inputs' latency again: one measured with
  1.0 is a few ms off.
- Two outputs at once (a singer's headphones, the speakers) stay in time
  with each other: they were up to several ms apart, differently at each
  start.  Measure your devices' lags again, all at once now.
- A take goes on when the sound is interrupted (a busy computer): it
  ended there.

Projects made with 1.0 open as they were.  Don't open a project that has
fades or pieces with 1.0: it plays every piece whole, and saving it there
loses what makes the track one of pieces.

## 1.0

- The first public release.  [README.md](README.md) says what MixLab
  does and how to install it, and [USAGE.md](USAGE.md) how to use it.
