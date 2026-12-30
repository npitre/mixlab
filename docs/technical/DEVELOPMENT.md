# Developing MixLab

For whoever works on MixLab's code. What MixLab is and how to install it:
[README.md](../../README.md); how it is used: [the manual](../manual/README.md).

## Background

Who MixLab is for, and what it replaces: [README.md](../../README.md),
"Who it is for".

MixLab plays through its own engine (`mixengine/`, in Rust): see
[ENGINE_DESIGN.md](ENGINE_DESIGN.md), "Why MixLab has its own engine".
Projects made with MixLab's earlier, ecasound-based version (effect ids
such as `-eadb` or `-el:sc4`) are translated when loaded and saved with
the engine's ids.

## Building

`make` builds the engine's Python module with cargo,
into `mixengine/target/python/` (its own directory: plain cargo builds of
the crate, without the Python feature, would replace it).
`mixlab/mixengine.so`, a symbolic link in the repository, points to it.

What it needs: make, cargo, pkg-config, a C compiler (Rust links with it, and
it compiles a small PipeWire shim, `mixengine/pwshim.c`), libclang
(for bindgen; Fedora: `clang-devel`), and the
development files of libFLAC, mpg123, lilv, Rubber Band, PipeWire and
libdbus (the shim's RealtimeKit request; `mixengine/build.rs`).  `make`
checks that they are there before it builds, and otherwise names what is
missing, with the command that installs it on Fedora, Debian, Ubuntu and
Gentoo (`tools/needs.sh`, to keep in step with README.md, Install).
`make checks` builds nothing, and reports everything: what is there, with its
version, which Rust crates a build takes (see below), and what MixLab needs or
can use when it runs.

`make` takes the Rust crates from the first of these places that has them all
(`tools/crates.sh`):

- `mixengine/vendor`, where `make crates` downloads them ("bundled");
- what cargo has kept in `~/.cargo` from earlier builds ("kept");
- the distribution's packages ("system"), where these are recent enough:
  Fedora's, and those of Debian's development version.

The first two are at the versions of `mixengine/Cargo.lock`, and the system's
at any version that `Cargo.toml` accepts.  `make RUST_CRATES=system`, `kept` or
`bundled` takes only that one, and `make checks` says which one is taken.
`make` never downloads crates unasked: when some are missing, it stops and
gives the command that installs the distribution's, then the one that downloads
them, or only the latter where the distribution's are too old.  `mixengine/vendor` is not in the repository, and
`make clean` removes it.  A plain `cargo` command does not use it, and
downloads what it needs.

A change to what Python and the engine say to each other must raise two
numbers, which are compared as the engine loads: `INTERFACE` in
`mixengine/src/python.rs` and `ENGINE_INTERFACE` in `mixlab/engine.py`
(see [ENGINE_INTERFACE.md](ENGINE_INTERFACE.md)).

A running MixLab keeps the module it loaded mapped in memory: building
over it while it runs can crash it. Rename the loaded file first (a new
build then writes a new file), or quit MixLab.

`make install` copies what `make` built to `$(PREFIX)`: `/usr/local` by
default, with `DESTDIR` for packaging.  It never builds, since it often
runs as root.  It refuses an engine that was built for another version of
MixLab, that is older than its sources, or that this `python3` cannot
load (`tools/engine-interface.py` checks this).  PREFIX and DESTDIR may
hold only letters, digits and the characters `/ . _ + -`.  It installs:

- the commands `bin/mixlab-ctl` and `bin/mixlab-console-keys`, and the
  launchers `bin/mixlab` and `bin/mixlab-check-plugins` (which runs `python3 -P`, so that a
  `mixlab` directory where it is run is not taken for the installed
  one);
- the program and the engine, copied, in `lib/mixlab`, and compiled
  there.  This is MixLab's own directory rather than Python's
  site-packages, which Debian and Ubuntu keep to their packages;
- the documentation in `share/doc/mixlab`, laid out as in the source
  tree.  README, USAGE, CHANGES, COPYING and NOTICES are at the top, the
  other user guides are in `docs`, and the lessons in `docs/howto`.  The technical
  documents, such as this one, are in `docs/technical`;
- the manual pages of the three commands, in `share/man/man1`.

It replaces each file rather than writing over it, so an installed
MixLab that is running keeps its engine.  `make uninstall` removes it
all.  The Makefile's directory variables have names of their own
(`MIXLAB_LIB`...), so that a packager's usual `LIBDIR=` cannot change
what uninstall removes.

### Packages

`make rpm` builds Fedora's package and `make deb` builds Debian's and
Ubuntu's, which also suits Raspberry Pi OS.  Both build from the
tarball of `make dist` (see Tools), and need the Rust crates as `make` does.
They then install with `make install PREFIX=/usr`.
The packages land in `dist/`.

A distribution's own build uses the same files, but starts from a
release's sources and takes the crates that the distribution packages:

- `rpmbuild -ba packaging/mixlab.spec` for Fedora (`make rpm` adds
  `--with cratesio`);
- `dpkg-buildpackage` for Debian (`make deb` adds the build profile
  `pkg.mixlab.cratesio`).

Those builds leave `Cargo.lock` aside, since the versions are the
distribution's.  So `mixengine/Cargo.toml` accepts a range of versions of
each crate: from the oldest to the newest that Fedora and Debian's
development version have, each tried.  `Cargo.lock` itself, which every
other build follows, keeps versions that Rust 1.75 can build.  Debian 13's
pyo3 is too old: `make deb` is the way there, as on Ubuntu 24.04.  Gentoo
does not package crates: its package downloads those of `Cargo.lock`.

- `packaging/mixlab.spec` is the RPM spec, and `debian/` holds the
  Debian packaging, at the top of the source tree where
  dpkg-buildpackage expects it.
- `packaging/mixlab.ebuild` is Gentoo's package.  `make gpkg` has Portage
  build it as an ordinary user, into `dist/gentoo`
  (`tools/make-gpkg.sh`), from what is committed; only the Rust crates
  are downloaded.  In an overlay, it builds a release instead, from
  GitHub's archive of its tag.  Portage takes the version
  from the name the file is given there, so a new version changes nothing
  in it.  It lists the Rust crates to fetch, which must be those of
  `mixengine/Cargo.lock`: `tests/test_version.py` checks that.
- `packaging/PKGBUILD` is Arch Linux's package.  It builds a release, from
  GitHub's archive of its tag, and not the working tree; only the Rust
  crates are downloaded besides.  So it builds a new version only once its
  tag is on GitHub.  Being in that archive too, it cannot hold its
  checksum: `updpkgsums` writes it in the copy for the AUR.
- The version comes from `mixlab/__init__.py` (`mixlab --version` says
  it).  The engine crate has the same one, and `tests/test_version.py`
  checks that they agree.  A new version needs a section in CHANGES.md,
  the version in `mixengine/Cargo.toml` and `Cargo.lock` ("1.1.0" for
  1.1), the spec's Version and `%changelog`, `pkgver` in the PKGBUILD, an entry at the top of
  `debian/changelog`, and the version and date in the `.TH` line of the
  manual pages.
- The manual pages, in `man/`, are written by hand in man(7) markup.
  `make install` puts in them where the documents are installed, in place
  of `@DOCDIR@`, and the commands, in place of `@BINDIR@`.  `tests/test_man_pages.py` checks that all three give
  MixLab's version, and that those of `mixlab` and `mixlab-ctl` name every
  option of their command.  Their hyphenation and justification are turned
  off, because a braille display shows broken words and uneven spaces as
  they are.
- The libraries linked into the engine become dependencies by
  themselves.  The Python modules, PipeWire and its tools (pw-dump, for
  the devices) are listed as required.  LAME, libopusenc and
  libopusfile are recommended, since the engine loads them only when
  needed, and so are WirePlumber and the ALSA tools (wpctl and amixer,
  for the devices' volumes); the LADSPA and LV2 plugins that
  RECOMMENDED_PLUGINS installs are suggested.
- The license is GPL-3.0-or-later for MixLab, plus MIT and "MIT or
  Apache-2.0" for the six Rust crates linked into the engine: memoffset,
  libc, once_cell, pyo3, pyo3-ffi and unindent, and Unicode-3.0 for the
  tables of Rust's standard library.  `NOTICES` holds the copyright
  notices of all that is compiled into the engine, which the MIT license
  asks for: those crates, the standard library with its own crates, and
  PipeWire's inline functions.  A new crate linked into the engine must
  be added to it, to the spec's License and to `debian/copyright`
  (`tests/test_notices.py` checks that the crates are named).
- Each source file starts with two comment lines, its copyright and its
  license, in the SPDX form that license tools read;
  `tests/test_license_lines.py` checks new ones.
- Debian's build compresses large documents, which would break their
  links to each other: `debian/rules` keeps the Markdown files as they
  are.

MixLab knows it runs from the source tree when `mixengine/Cargo.toml`
is beside its package.  `effects.check_command()` uses this to name the
right plugin checker in messages.

## Tests

```bash
pip install -r requirements-dev.txt   # MixLab's own, then pytest, scipy (tests, tools)
# (Debian: sudo apt install python3-pytest python3-numpy python3-scipy)
# (Fedora: sudo dnf install python3-pytest python3-numpy python3-scipy)
python3 -m pytest tests            # MixLab (Python)
cd mixengine && cargo test --release   # the engine
```

`make test` runs both (building the engine first), every test file even
when one fails (cargo's `--no-fail-fast`), and fails if any did, saying at
the end which: the Python tests that failed by name
(`tools/failed-tests.py`, from pytest's cache), since the engine's output
comes after them.  `make test-python` and `make test-engine` run one of
the two.  `make clean` removes what the builds and tests left: the
engine's builds (`mixengine/target`, gigabytes with the test builds),
the crates of `make crates` (`mixengine/vendor`),
`__pycache__`, `.pytest_cache`, `.ruff_cache`.  It also removes the audio
that `make demos` downloaded (`demos/*/audio`, `demos/.zips`), but not the
packages in `dist`.

Ubuntu 24.04 is the baseline: MixLab builds and passes its tests with
its own packages (Rust 1.75, PipeWire 1.0, libFLAC 1.4, LSP 1.2.14,
Python 3.12), so no newer language feature, crate or library call
goes in without a way around it there (the engine's `rust-version`, its
`cstr!` for `c"..."` literals, LV2 sidechains known by their name
too).  `tools/test-ubuntu.sh` builds
the working tree and runs both suites in an Ubuntu 24.04 container
(podman), with the packages README.md installs and the recommended
plugins: run it before an update goes out.

- MixLab's tests drive the interface without a terminal and play to the
  silent output (`--output none`): no audio server needed. The engine's
  tests in them need the module built.
- `tests/test_control.py` runs the examples of
  [REMOTE_CONTROL.md](../REMOTE_CONTROL.md): keep them working.
- The engine's tests: its unit tests, plus `mixengine/tests/`: mixing and
  transport (`mixer.rs`), the engine through its API (`engine.rs`), export
  (`export.rs`), decoding (`sources.rs`), LV2 hosting (`lv2.rs`; CLAP's in
  `effects/clap/tests.rs`, with a plugin built in), buses and sends
  (`routing.rs`), recording (`record.rs`), monitor tracks (`live.rs`), a
  start in a loop near the project's start (`loopstart.rs`), a start
  spread over several blocks (`preroll.rs`), a stress test, mixing on
  several threads (`parallel.rs`, the same to the bit), the plugin checks
  (`check.rs`), and the builtin effects against ecasound's
  (`ecasound_parity.rs`, skipped without ecasound).  They make their test
  files with the `flac`, `lame` and `opusenc` tools (packages `flac`,
  `lame` and `opus-tools`; the Opus tests are skipped without libopusfile
  and libopusenc).  The loudness of an export is compared with ffmpeg's
  where `ffmpeg` is installed.  `tests/device.rs` checks the position
  heard against a fake device through a private PipeWire (about a minute;
  skipped without `pipewire`, `pw-link`, a C compiler and the ALSA headers
  (`alsa-lib-devel`, Debian: `libasound2-dev`), and with PipeWire 1.4,
  Debian 13's, which does not set the fake device up; a private PipeWire
  slow to start fails it rather than skips it).  It needs a machine not
  loaded to its limit: three xruns in a row fail it.

## Tools

- `tools/tui.sh`: runs MixLab in a detached tmux session (silent output
  by default) and prints the screen after sending keys:

  ```bash
  tools/tui.sh start project.mixlab
  tools/tui.sh keys Right Down Enter  # send keys, print the screen
  tools/tui.sh keys : 'quit!' Enter
  tools/tui.sh stop
  ```

  Run it without arguments for all options.
- `tools/test-ubuntu.sh`: the build and the tests on Ubuntu 24.04, the
  baseline, in a container (see Tests).
- `tools/mixlab-ctl`: the remote control client
  ([REMOTE_CONTROL.md](../REMOTE_CONTROL.md)).
- `tools/check-plugins.sh` builds the engine if needed, then runs
  `mixlab/check_plugins.py`; an installed MixLab has the command
  `mixlab-check-plugins` for this.  It runs every installed effect on test
  audio, each in a process of its own, and records the result of each in
  `~/.cache/mixlab/plugin-check.txt`.  The effect browser leaves out those
  that failed: crashes, hangs, effects that refuse to start, and NaN or
  wild output at their defaults.  A full check takes under a minute on a
  machine of 16 threads.  The engine also silences any NaN a plugin
  produces.  `mixengine/tests/plugins/faulty.c` holds LADSPA effects with
  known faults.  The tests check that the checker finds each of them
  (`mixengine/tests/check.rs`, `tests/test_check_plugins.py`); without a C
  compiler, those tests are skipped.
- `tools/nama2mixlab` and `tools/mixlab2nama` convert projects from and
  to [Nama](https://github.com/bolangi/nama); once installed, they are
  commands (`mixlab/nama_import.py`, `mixlab/nama_export.py`).  They are
  experimental: tried on few real projects, with Nama 2.003.  The
  comments at the top of both modules explain how the two programs
  differ.  Nama does not make up for the delays of its mix, so
  `mixlab2nama` has the files of the delayed tracks read ahead instead.
  It writes by how much in the Nama project's `mixlab.json`, with the
  names MixLab had.  `nama2mixlab` reads that file, so that a project
  comes back as it was, but for what envelope sends moved: that is written
  as automation (a slow sine alone stays an oscillator), measured by exporting a copy of the project
  (`mixlab/movements.py`).
- `tools/fetch-demos.sh`, run by `make demos`: downloads the demo
  projects' audio (`demos/demos.list`: each archive's address and
  SHA-256), checks it and unpacks it beside the project files.  The
  projects were made from the tracks' measured loudness, then loaded and
  saved by MixLab, so that `tests/test_demos.py` can check that each is
  exactly as MixLab saves it.
- `tools/make-gpkg.sh`, run by `make gpkg`: has Portage build Gentoo's
  package (see Packages).
- `tools/make-dist.sh`, run by `make dist`: the source tarball
  (`dist/mixlab-VERSION.tar.gz`), made from the commit checked out
  (`git archive`), plus the engine's Rust crates if `make crates` put
  them in `mixengine/vendor`.  The tarball then builds without a network.
  Without them, it holds the same files as GitHub's archive.  The same
  commit gives the same tarball.
- `tools/needs.sh`: checks that what the engine is built with is installed;
  with `--report`, what MixLab runs with too (see Building).
- `tools/crates.sh`: checks that the crates are here, before `make` builds,
  and downloads them for `make crates` (see Building).
- `tools/failed-tests.py`: the Python tests that failed in the last
  pytest run, for the end of `make test`.
- `tools/engine-interface.py`: checks the engine that `make install` is
  about to install (see Building).
- `tools/compare-plugin-hosts.py`: compares MixLab's output of a plugin
  with the reference hosts' (lv2apply, applyplugin).
- `tools/mixlab-console-keys` (installed as a command): on the Linux console (kernel 7.1 or
  later), Insert, Delete, Home, End, Page Up and Page Down report Shift
  and Ctrl only once rebound to the KT_CSI key type; this does it for
  the loaded keymap, until the next reboot or `loadkeys`, and makes
  Shift+Tab a key of its own; `--restore` puts the keymap back.  Before 7.1
  (or with `--strings`), the arrows and those keys with Shift, Ctrl and
  Alt are bound to unused function keys whose strings are xterm's
  sequences.

## Code layout

```
mixlab.py                 Entry point: options, starting the interface
mixlab/
  project.py              Data model, saved to and loaded from the
                          project file (see PROJECT_FORMAT.md)
  layers.py               Stretches, scenes and their ramps
  services.py             Where edits go; building the envelopes the
                          engine plays
  history.py              Undo, redo and the history of changes
  links.py, link_ui.py    Linked parameters; linking from the keyboard
  automation_ui.py        Automation from the keyboard (Shift+A, U, S,
                          E, X), scenes made from a marker
  engine.py               The engine controller: tracks, effects,
                          automation, repeat, probe, outputs,
                          recording, monitoring, export
  effects.py              Effect ids and the catalog of effects (scanned in
                          the background; a project's effects described alone)
  control.py              Remote control server
  devices.py              PipeWire's devices: listing them, following
                          them (pw-dump --monitor), rate notes (see
                          DEVICES_DESIGN.md)
  recovery.py             Unsaved changes written aside, offered back
                          after a crash
  check_plugins.py        The plugin checker (mixlab-check-plugins)
  nama_import.py          Projects from Nama (nama2mixlab)
  nama_export.py          Projects to Nama (mixlab2nama)
  movements.py            What envelope sends do, as automation (for
                          nama_export.py)
  interface.py            The screen (header, view, status line, where
                          the cursor goes) and application-level actions
  screen.py               A screen's view: its lines, cursor, wrapping
                          and scrolling; text being typed
  terminal.py             The terminal: keys decoded to their names,
                          the screen drawn, the loop between them
  mode_manager.py         The screens' stack and key dispatch (its
                          docstring explains the interface's design)
  hotkeys.py              Keys valid everywhere
  commands.py             The commands of the : list
  keyboard.py             The time keys, the console's keymap
  file_utils.py           The file selector
  logger.py               The log (:log)
  process_name.py         The process named "mixlab" (top, ps), not
                          "python3"
  fades.py                Fade-in and fade-out, effects of MixLab's
                          own (an amplitude envelope to the engine)
  punch.py                A passage recorded again, in place
  pieces.py, pieces_ui.py A track made of pieces: cut, trimmed,
                          spliced, comped (see PIECES_DESIGN.md)
  passages.py             What :cut-show and :copy-show do beside the sound:
                          the markers, their automation, the stretches
  modes/                  The screens: tracks, markers, scenes, effects,
                          parameters, marker and scene screens, help,
                          log, export, devices, the : list; a track's
                          pieces (piece_list.py), a passage's takes
                          (takes.py), the parameters linked together
                          (linked.py), a bus's sources
                          (source_list.py); tuning by ear (tuning.py: a
                          marker's position, a track's offset; join.py:
                          where two pieces meet, or a cut or copy of the
                          whole show)
  widgets/                List selector, text prompt, a value
                          adjusted, level meter
CHANGES.md                What each version changed, newest first
Makefile                  make (the engine), make test, make clean,
                          make install, make dist, rpm and deb
packaging/mixlab.spec     Fedora's package (see Packages)
packaging/mixlab.ebuild   Gentoo's package (see Packages)
debian/                   Debian's and Ubuntu's package
man/                      The manual pages of the three commands
mixengine/                The audio engine (Rust), built by
                          make
demos/                    The demo projects (their audio: make demos)
tests/                    MixLab's tests (pytest)
tools/                    See "Tools"
docs/                     The user's documents
docs/manual/              The manual: every feature, key and command
docs/howto/               The lessons, step by step
docs/technical/           The technical documents below
```

## Technical documents

These are in `docs/technical`, apart from the user guides.

- [INTERFACE_DETAILS.md](INTERFACE_DETAILS.md): the exact rules of the
  interface (cursor, steps, what is heard when), beyond the manual.
- [ENGINE_DESIGN.md](ENGINE_DESIGN.md): the audio engine: how the sound
  flows, its threads, playing and exporting.
- [STREAMING_DESIGN.md](STREAMING_DESIGN.md): the source files, resampling,
  and the cache of decoded audio.
- [EFFECTS_DESIGN.md](EFFECTS_DESIGN.md): the built-in effects, the plugins,
  their latency, the effect catalog and the plugin checks.
- [ENGINE_INTERFACE.md](ENGINE_INTERFACE.md): what the engine offers to
  Python.
- [AUTOMATION_DESIGN.md](AUTOMATION_DESIGN.md): automation, stretches,
  scenes and linked parameters: how values are combined, and what the
  engine receives.
- [ROUTING_DESIGN.md](ROUTING_DESIGN.md): buses, outputs and sends,
  and keeping every path on the same frame.
- [ENVELOPE_SEND_DESIGN.md](ENVELOPE_SEND_DESIGN.md):
  envelope sends, a sound that moves a parameter (ducking).
- [RECORDING_DESIGN.md](RECORDING_DESIGN.md): recording overdubs, takes,
  punch in and out, monitoring and the cue mix.
- [PIECES_DESIGN.md](PIECES_DESIGN.md): trimming, splicing and comping
  a track: pieces of files, as tracks going to a folded bus, cut in and
  out by fades.
- [DEVICES_DESIGN.md](DEVICES_DESIGN.md): the devices view, where
  what MixLab plays to and records from is gathered, and how the engine
  plays to several devices at once.
- [PROJECT_FORMAT.md](PROJECT_FORMAT.md): the project file format.
  `tests/test_project_format.py` checks that MixLab saves its example
  back unchanged, so a change to what the file holds must update it.
- `mixlab/mode_manager.py` (module docstring): how the interface works
  (screens, key dispatch).
- `mixlab/history.py` (module docstring): undo, redo and the history:
  what a step holds, how a restore keeps the engine and the screens.

The user guides in `docs` are [REMOTE_CONTROL.md](../REMOTE_CONTROL.md),
on what a remote script can do, and
[RECOMMENDED_PLUGINS.md](../RECOMMENDED_PLUGINS.md), on plugins worth
using on voices.  The lessons, for beginners, are in
[howto](../howto/README.md).  `tests/test_docs_links.py` checks that the
links between all these documents lead somewhere.

## Ideas

Not built yet:

- effect presets, track templates (a track with its effects);
- groups beyond linked parameters (one change for several tracks);
- key macros, custom keys for chosen parameters.
