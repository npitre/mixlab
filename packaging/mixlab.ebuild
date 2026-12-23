# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Gentoo's package of MixLab.  Portage takes the version from the file's
# name: mixlab-1.2.ebuild builds that release, mixlab-9999.ebuild the
# latest source.  To install it, as root, from an overlay of your own
# (`eselect repository create local` makes one, with
# app-eselect/eselect-repository):
#
#   D=/var/db/repos/local/media-sound/mixlab
#   mkdir -p $D && cp packaging/mixlab.ebuild $D/mixlab-1.2.ebuild
#   ebuild $D/mixlab-1.2.ebuild manifest
#   echo "media-sound/mixlab ~amd64" >> /etc/portage/package.accept_keywords/mixlab
#   emerge --ask media-sound/mixlab
#
# (mixlab-9999: "media-sound/mixlab **" in the fourth line)

EAPI=8

# (3.14: the newest Python the engine's pyo3 knows)
PYTHON_COMPAT=( python3_{12..14} )
LLVM_COMPAT=( {18..23} )
RUST_MIN_VER="1.75.0"

# The engine's Cargo.lock (tests/test_version.py checks that it is the same)
CRATES="
	aho-corasick@1.1.5
	autocfg@1.5.1
	bindgen@0.73.2
	bit-set@0.8.0
	bit-vec@0.8.0
	bitflags@2.13.2
	cc@1.13.0
	cexpr@0.6.0
	cfg-if@1.0.5
	clang-sys@1.9.1
	errno@0.3.15
	fastrand@2.5.0
	find-msvc-tools@0.1.17
	fnv@1.0.7
	getrandom@0.3.3
	glob@0.3.4
	heck@0.5.0
	indoc@2.0.8
	lazy_static@1.5.1
	libc@0.2.191
	libloading@0.8.9
	linux-raw-sys@0.12.1
	log@0.4.35
	md5@0.7.0
	memchr@2.8.4
	memoffset@0.9.1
	minimal-lexical@0.2.1
	nom@7.1.3
	num-traits@0.2.19
	once_cell@1.21.4
	portable-atomic@1.15.0
	ppv-lite86@0.2.21
	prettyplease@0.3.0
	proc-macro2@1.0.107
	proptest@1.8.0
	pyo3@0.27.2
	pyo3-build-config@0.27.2
	pyo3-ffi@0.27.2
	pyo3-macros@0.27.2
	pyo3-macros-backend@0.27.2
	quick-error@1.2.3
	quote@1.0.47
	r-efi@5.3.0
	rand@0.9.5
	rand_chacha@0.9.0
	rand_core@0.9.5
	rand_xorshift@0.4.0
	regex@1.13.2
	regex-automata@0.4.19
	regex-syntax@0.8.12
	rustc-hash@2.1.1
	rustix@1.1.6
	rustversion@1.0.23
	rusty-fork@0.3.1
	shlex@2.0.1
	syn@2.0.119
	syn@3.0.10
	target-lexicon@0.13.6
	tempfile@3.27.0
	unarray@0.1.4
	unicode-ident@1.0.27
	unindent@0.2.4
	wait-timeout@0.2.1
	wasi@0.14.2+wasi-0.2.4
	windows-link@0.2.1
	windows-sys@0.61.2
	wit-bindgen-rt@0.39.0
	zerocopy@0.8.66
	zerocopy-derive@0.8.66
"

inherit cargo llvm-r2 optfeature python-single-r1

DESCRIPTION="Accessible digital audio workstation for the terminal"
HOMEPAGE="https://github.com/npitre/mixlab"

if [[ ${PV} == 9999 ]]; then
	inherit git-r3
	EGIT_REPO_URI="https://github.com/npitre/mixlab.git"
else
	SRC_URI="
		https://github.com/npitre/mixlab/archive/refs/tags/v${PV}.tar.gz -> ${P}.gh.tar.gz
		${CARGO_CRATE_URIS}
	"
	KEYWORDS="~amd64 ~arm64"
fi

# (cargo works where the crate is; make, one level up)
S="${WORKDIR}/${P}/mixengine"

# MixLab; the Rust crates linked into its engine
LICENSE="GPL-3+"
LICENSE+=" MIT Unicode-3.0 || ( Apache-2.0 MIT )"
SLOT="0"
REQUIRED_USE="${PYTHON_REQUIRED_USE}"
# (the tests are run from a checkout, with make test)
RESTRICT="test"

DEPEND="
	media-libs/flac:=
	media-libs/lilv
	media-libs/rubberband:=
	media-sound/mpg123-base
	media-video/pipewire:=
	sys-apps/dbus
"
RDEPEND="
	${DEPEND}
	${PYTHON_DEPS}
	$(python_gen_cond_dep '
		dev-python/numpy[${PYTHON_USEDEP}]
		dev-python/pyyaml[${PYTHON_USEDEP}]
		dev-python/soundfile[${PYTHON_USEDEP}]
	')
"
# (clang: for bindgen)
BDEPEND="
	${PYTHON_DEPS}
	$(llvm_gen_dep 'llvm-core/clang:${LLVM_SLOT}')
	virtual/pkgconfig
"

pkg_setup() {
	python-single-r1_pkg_setup
	llvm-r2_pkg_setup
	rust_pkg_setup
}

src_unpack() {
	if [[ ${PV} == 9999 ]]; then
		git-r3_src_unpack
		cargo_live_src_unpack
	else
		cargo_src_unpack
	fi
}

src_compile() {
	cargo_env emake -C ..
}

src_install() {
	emake -C .. install PREFIX="${EPREFIX}/usr" DESTDIR="${D}"

	# The launchers run the Python the engine was built for
	sed -i -e "s|exec python3 |exec ${EPYTHON} |" "${ED}"/usr/bin/mixlab{,-check-plugins} || die
	python_fix_shebang "${ED}"/usr/bin/mixlab-ctl "${ED}"/usr/lib/mixlab/mixlab.py

	# The documents in Gentoo's place, where the manual pages say, and not
	# compressed: they link to each other by their names
	mv "${ED}"/usr/share/doc/{mixlab,${PF}} || die
	sed -i -e "s|/share/doc/mixlab|/share/doc/${PF}|g" "${ED}"/usr/share/man/man1/*.1 || die
	docompress -x /usr/share/doc/${PF}
}

pkg_postinst() {
	elog "MixLab plays through PipeWire, which must run in your session:"
	elog "\"wpctl status\" says whether it does.  Without PulseAudio, PipeWire"
	elog "is the sound server with USE=sound-server."
	optfeature "MP3 export" media-sound/lame
	optfeature "Opus export" media-libs/libopusenc
	optfeature "Opus files" media-libs/opusfile
	optfeature "the devices' volumes" media-video/wireplumber media-sound/alsa-utils
	optfeature "more effects" media-plugins/swh-plugins media-plugins/rev-plugins \
		media-plugins/calf media-plugins/x42-plugins media-plugins/dragonfly-reverb-plugins
}
