# Fedora's package of MixLab, built from a release's sources on GitHub with
# the Rust crates Fedora packages.
#
# --with cratesio: with the crates of crates.io instead, at the versions of
# Cargo.lock.  make rpm does it; by hand:
#   make crates dist
#   rpmbuild -bb packaging/mixlab.spec --with cratesio \
#       --define "_sourcedir $PWD/dist"
%bcond cratesio 0

Name:           mixlab
Version:        1.5.1
Release:        1%{?dist}
Summary:        Accessible digital audio workstation for the terminal

# MixLab; the Rust crates linked into its engine: memoffset (MIT), libc,
# once_cell, pyo3, pyo3-ffi, unindent (MIT OR Apache-2.0)
License:        GPL-3.0-or-later AND MIT AND (MIT OR Apache-2.0) AND Unicode-3.0
URL:            https://github.com/npitre/mixlab
Source0:        %{url}/archive/v%{version}/mixlab-%{version}.tar.gz

BuildRequires:  make
%if %{with cratesio}
BuildRequires:  cargo >= 1.75
BuildRequires:  rust >= 1.75
%else
BuildRequires:  cargo-rpm-macros >= 24
%endif
BuildRequires:  gcc
BuildRequires:  clang-devel
BuildRequires:  pkgconf-pkg-config
BuildRequires:  flac-devel
BuildRequires:  mpg123-devel
BuildRequires:  lilv-devel
BuildRequires:  rubberband-devel
BuildRequires:  pipewire-devel
BuildRequires:  dbus-devel
BuildRequires:  python3
BuildRequires:  python3-rpm-macros
# (%%check runs mixlab --version, which reads PyYAML's module)
BuildRequires:  python3-pyyaml

# (the engine works with the Python it was built for only)
Requires:       python(abi) = %{python3_version}
Requires:       python3-pyyaml
Requires:       python3-soundfile
Requires:       python3-numpy
Requires:       pipewire
# (pw-dump: the devices and their changes)
Requires:       pipewire-utils
# Loaded when needed (dlopen): MP3 export, Opus export, Opus files
Recommends:     lame-libs
Recommends:     libopusenc
Recommends:     opusfile
# (wpctl, amixer: the devices' volumes, in the devices view)
Recommends:     wireplumber
Recommends:     alsa-utils
# Effects (docs/RECOMMENDED_PLUGINS.md)
Suggests:       ladspa-rev-plugins
Suggests:       ladspa-swh-plugins
Suggests:       lsp-plugins-lv2
Suggests:       lv2-x42-plugins
Suggests:       lv2-dragonfly-reverb
Suggests:       lv2-calf-plugins

%description
MixLab mixes multitrack recordings from the terminal, with the keyboard
alone, and works with a screen reader or a braille display.  It plays
the tracks through their effects (its own, and LADSPA, LV2 and CLAP
plugins), with automation, scenes, buses and sends, records takes and
monitors inputs, and exports the mix to FLAC, WAV, MP3 or Opus.  It
plays through PipeWire.

%prep
%autosetup
%if %{without cratesio}
%cargo_prep
# (the versions are Fedora's)
rm mixengine/Cargo.lock

%generate_buildrequires
cd mixengine
%cargo_generate_buildrequires -f python
%endif

%build
%if %{with cratesio}
%make_build
%else
# (as %%cargo_build does: without the crates of the tests)
%make_build CARGO="%{__cargo} -Z avoid-dev-deps"
%endif

%install
make install PREFIX=%{_prefix} DESTDIR=%{buildroot}

%check
python3 mixlab.py --version

%files
%license COPYING NOTICES
%{_bindir}/mixlab
%{_bindir}/mixlab-ctl
%{_bindir}/mixlab-check-plugins
%{_bindir}/mixlab-console-keys
%{_bindir}/nama2mixlab
%{_bindir}/mixlab2nama
%{_prefix}/lib/mixlab/
%{_docdir}/mixlab/
%{_mandir}/man1/mixlab.1*
%{_mandir}/man1/mixlab-ctl.1*
%{_mandir}/man1/mixlab-check-plugins.1*
%{_mandir}/man1/mixlab-console-keys.1*
%{_mandir}/man1/nama2mixlab.1*
%{_mandir}/man1/mixlab2nama.1*

%changelog
* Wed Dec 30 2026 Nicolas Pitre <nico@fluxnic.net> - 1.5.1-1
- MixLab 1.5.1: see CHANGES.md

* Tue Dec 29 2026 Nicolas Pitre <nico@fluxnic.net> - 1.5-1
- MixLab 1.5: see CHANGES.md

* Mon Dec 28 2026 Nicolas Pitre <nico@fluxnic.net> - 1.4.1-1
- MixLab 1.4.1: see CHANGES.md

* Sun Dec 27 2026 Nicolas Pitre <nico@fluxnic.net> - 1.4-1
- MixLab 1.4: see CHANGES.md

* Fri Dec 25 2026 Nicolas Pitre <nico@fluxnic.net> - 1.3-1
- MixLab 1.3: see CHANGES.md

* Wed Dec 23 2026 Nicolas Pitre <nico@fluxnic.net> - 1.2.1-1
- MixLab 1.2.1: see CHANGES.md

* Wed Dec 23 2026 Nicolas Pitre <nico@fluxnic.net> - 1.2-1
- MixLab 1.2: see CHANGES.md

* Tue Dec 22 2026 Nicolas Pitre <nico@fluxnic.net> - 1.1-1
- MixLab 1.1: see CHANGES.md

* Sun Dec 20 2026 Nicolas Pitre <nico@fluxnic.net> - 1.0-1
- First package
