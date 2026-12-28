# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# MixLab: build the audio engine, run the tests, install, clean up.
#
#   make            build the engine (mixlab/mixengine.so points to it)
#   make test       MixLab's tests (Python) and the engine's (Rust)
#   make install    copy what make built to PREFIX (/usr/local by default;
#                   usually with sudo)
#                   DESTDIR=... for packagers
#   make uninstall  remove what make install put in place
#   make clean      remove what the builds and tests left (the engine too),
#                   and the demos' downloaded audio
#   make demos      download the demo projects' audio (demos/README.md)
#   make dist       the source tarball, its Rust crates in it (dist/)
#   make rpm        Fedora's package, from it (dist/)
#   make deb        Debian's and Ubuntu's package, from it (dist/)
#   make gpkg       Gentoo's package (dist/)
#
# The engine needs cargo (Rust), pkg-config, libclang (for bindgen) and
# the development files of libFLAC, mpg123, lilv, Rubber Band, PipeWire
# and libdbus: see README.md, "Install".

# Rust 1.75 or newer (Ubuntu 24.04's); CARGO=cargo-1.91, say, for another
CARGO ?= cargo

# Where make install puts MixLab: $(PREFIX)/bin/mixlab, mixlab-ctl,
# mixlab-check-plugins, nama2mixlab and mixlab2nama;
# $(PREFIX)/lib/mixlab (the program, the engine);
# $(PREFIX)/share/doc/mixlab (the user's documents; the technical ones in
# docs/technical, as in the source tree, so that their links still work);
# $(PREFIX)/share/man/man1 (the commands' manual pages)
PREFIX ?= /usr/local
# (names of their own, not BINDIR or LIBDIR: a packager's LIBDIR=/usr/lib64
# must not become the directory make uninstall removes)
MIXLAB_BIN = $(DESTDIR)$(PREFIX)/bin
MIXLAB_LIB = $(PREFIX)/lib/mixlab
MIXLAB_DOC = $(DESTDIR)$(PREFIX)/share/doc/mixlab
MIXLAB_MAN = $(DESTDIR)$(PREFIX)/share/man/man1
MAN_PAGES = mixlab.1 mixlab-ctl.1 mixlab-check-plugins.1 nama2mixlab.1 mixlab2nama.1
# The paths go unquoted into commands (rm -rf among them) and launchers:
# only letters, digits and / . _ + - are taken; a space, a quote, a ; or
# a * is refused rather than given to the shell
PATH_CHARS = a b c d e f g h i j k l m n o p q r s t u v w x y z \
	A B C D E F G H I J K L M N O P Q R S T U V W X Y Z \
	0 1 2 3 4 5 6 7 8 9 / . _ + -
strip_chars = $(if $(2),$(call strip_chars,$(subst $(firstword $(2)),,$(1)),$(wordlist 2,$(words $(2)),$(2))),$(1))
CHECK_PATHS = $(if $(strip $(call strip_chars,$(DESTDIR)$(PREFIX),$(PATH_CHARS))),$(error PREFIX and DESTDIR take only letters, digits and / . _ + -),$(if $(filter-out 1,$(words x$(DESTDIR)x$(PREFIX)x)),$(error PREFIX and DESTDIR cannot hold spaces)))
ENGINE = mixengine/target/python/release/libmixengine.so

.PHONY: all engine test test-python test-engine install uninstall clean demos dist rpm deb gpkg

all: engine

# The engine's Python module (the crate's python feature), in a build
# directory of its own: plain cargo builds of the crate, without the
# feature, would replace it in target/release.  mixlab/mixengine.so, a
# symbolic link in the repository, points to it, so that
# `from mixlab import mixengine` finds it.  (cargo rebuilds only what
# changed.)
engine:
	$(CARGO) build --release --features python --manifest-path mixengine/Cargo.toml \
	      --target-dir mixengine/target/python

# Every test run, a failure not stopping the others (the Python tests
# failing, the engine's still run; within the engine's, every file):
# then make fails if any did, saying which at the end (the engine's
# output would have scrolled the Python failures away)
test: engine
	@py=0; eng=0; \
	python3 -m pytest tests || py=$$?; \
	(cd mixengine && $(CARGO) test --release --no-fail-fast) || eng=1; \
	if [ $$py = 1 ]; then \
	    echo; echo "make test: Python tests failed:"; \
	    python3 tools/failed-tests.py; \
	elif [ $$py != 0 ]; then \
	    echo; echo "make test: the Python tests did not run through (pytest's status $$py)"; \
	fi; \
	if [ $$eng = 1 ]; then \
	    echo; echo "make test: engine tests failed (cargo's summary above)"; \
	fi; \
	[ $$py = 0 ] && [ $$eng = 0 ] && echo "make test: all passed"; \
	[ $$py = 0 ] && [ $$eng = 0 ]

test-python: engine
	python3 -m pytest tests

test-engine:
	cd mixengine && $(CARGO) test --release --no-fail-fast

# What make built, copied (never built here: make install often runs as
# root, which would leave the build's files to root).  install(1)
# replaces each file rather than writing over it: a MixLab running keeps
# the engine it loaded.  Python's modules come from the distribution
# (README.md, "Install"), not from here.
install:
	$(CHECK_PATHS)
	@test -f $(ENGINE) || { \
	    echo "Nothing built yet: run make first (as yourself), then make install"; exit 1; }
	@python3 tools/engine-interface.py $(ENGINE)
	install -d $(DESTDIR)$(MIXLAB_LIB)/mixlab/modes $(DESTDIR)$(MIXLAB_LIB)/mixlab/widgets \
	    $(MIXLAB_BIN) $(MIXLAB_DOC)/docs/technical $(MIXLAB_DOC)/docs/howto \
	    $(MIXLAB_DOC)/docs/manual $(MIXLAB_DOC)/demos \
	    $(MIXLAB_MAN)
	install -m 755 mixlab.py $(DESTDIR)$(MIXLAB_LIB)/
	install -m 644 mixlab/*.py $(DESTDIR)$(MIXLAB_LIB)/mixlab/
	install -m 644 mixlab/modes/*.py $(DESTDIR)$(MIXLAB_LIB)/mixlab/modes/
	install -m 644 mixlab/widgets/*.py $(DESTDIR)$(MIXLAB_LIB)/mixlab/widgets/
	install -m 755 $(ENGINE) $(DESTDIR)$(MIXLAB_LIB)/mixlab/mixengine.so
	printf '#!/bin/sh\nexec python3 %s/mixlab.py "$$@"\n' '$(MIXLAB_LIB)' > $(MIXLAB_BIN)/mixlab.new
	chmod 755 $(MIXLAB_BIN)/mixlab.new && mv -f $(MIXLAB_BIN)/mixlab.new $(MIXLAB_BIN)/mixlab
	install -m 755 tools/mixlab-ctl $(MIXLAB_BIN)/mixlab-ctl
	@# (the other commands: modules of mixlab/, on the engine above)
	for command in mixlab-check-plugins:check_plugins nama2mixlab:nama_import \
	        mixlab2nama:nama_export; do \
	    name=$${command%%:*}; \
	    printf '#!/bin/sh\nexport PYTHONPATH=%s$${PYTHONPATH:+:$$PYTHONPATH}\nexec python3 -P -m mixlab.%s "$$@"\n' \
	        '$(MIXLAB_LIB)' "$${command##*:}" > $(MIXLAB_BIN)/$$name.new && \
	    chmod 755 $(MIXLAB_BIN)/$$name.new && \
	    mv -f $(MIXLAB_BIN)/$$name.new $(MIXLAB_BIN)/$$name || exit 1; \
	done
	install -m 644 README.md USAGE.md CHANGES.md COPYING NOTICES $(MIXLAB_DOC)/
	install -m 644 docs/*.md $(MIXLAB_DOC)/docs/
	install -m 644 demos/README.md $(MIXLAB_DOC)/demos/
	install -m 644 docs/technical/*.md $(MIXLAB_DOC)/docs/technical/
	install -m 644 docs/howto/*.md $(MIXLAB_DOC)/docs/howto/
	install -m 644 docs/manual/*.md $(MIXLAB_DOC)/docs/manual/
	@# (the pages name the documents where they are installed)
	for page in $(MAN_PAGES); do \
	    sed 's|@DOCDIR@|$(PREFIX)/share/doc/mixlab|g' man/$$page > $(MIXLAB_MAN)/$$page && \
	    chmod 644 $(MIXLAB_MAN)/$$page || exit 1; \
	done
	@# (compiled once here: a MixLab installed as root cannot write them)
	@# (checked against their sources' contents, not their dates: package
	@# builds set every file's date to the changelog's)
	python3 -m compileall -q --invalidation-mode checked-hash -d $(MIXLAB_LIB) \
	    $(DESTDIR)$(MIXLAB_LIB)
	@echo "Installed: $(PREFIX)/bin/mixlab (and mixlab-ctl, mixlab-check-plugins, nama2mixlab, mixlab2nama)"

# What make install puts in place, removed; nothing there: said, as rm -f
# would not.  Then any mixlab the shell still finds, and its package: one
# installed from a package is that package manager's to remove.
INSTALLED = $(DESTDIR)$(MIXLAB_LIB) $(MIXLAB_DOC) \
	$(addprefix $(MIXLAB_BIN)/,mixlab mixlab-ctl mixlab-check-plugins nama2mixlab mixlab2nama) \
	$(addprefix $(MIXLAB_MAN)/,$(MAN_PAGES))

uninstall:
	$(CHECK_PATHS)
	@there=; \
	for path in $(INSTALLED); do \
	    if [ -e $$path ] || [ -L $$path ]; then there="$$there $$path"; fi; \
	done; \
	if [ -n "$$there" ]; then \
	    echo "rm -rf$$there"; rm -rf $$there || exit 1; \
	else \
	    echo "MixLab is not installed under $(DESTDIR)$(PREFIX): nothing removed"; \
	fi; \
	[ -z "$(DESTDIR)" ] || exit 0; \
	other=$$(command -v mixlab) || exit 0; \
	package=$$(rpm -qf "$$other" 2>/dev/null) || \
	    package=$$(dpkg -S "$$other" 2>/dev/null) || \
	    package=$$(qfile -qC "$$other" 2>/dev/null) || package=; \
	if [ -n "$$package" ]; then \
	    echo "Another MixLab is still installed: $$other, from the package $${package%%: /*}"; \
	    echo "(remove it with your package manager)"; \
	else \
	    echo "Another MixLab is still installed: $$other"; \
	fi

clean:
	cd mixengine && $(CARGO) clean
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	find . -name .ruff_cache -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache
	rm -rf demos/*/audio demos/.zips

# The demo projects' audio, from the 'Mixing Secrets' library (about
# 2.3 GB; see demos/README.md)
demos:
	tools/fetch-demos.sh

# The source tarball the packages are built from, the engine's Rust
# crates vendored in (it builds offline): dist/mixlab-VERSION.tar.gz,
# from what is committed
dist:
	CARGO="$(CARGO)" tools/make-dist.sh

# The packages, built from that tarball as distributions build them
# (offline), in dist/: rpmbuild's tree in dist/rpmbuild, the tarball
# unpacked for dpkg-buildpackage in dist/deb.  They need rpm-build, or
# dpkg-dev and debhelper, and the build dependencies listed in
# packaging/mixlab.spec and debian/control.
VERSION = $(shell sed -n 's/^__version__ = "\(.*\)"$$/\1/p' mixlab/__init__.py)

rpm: dist
	rpmbuild -bb packaging/mixlab.spec --define "_topdir $(CURDIR)/dist/rpmbuild" \
	    --define "_sourcedir $(CURDIR)/dist"
	cp dist/rpmbuild/RPMS/*/mixlab-$(VERSION)-*.rpm dist/

deb: dist
	rm -rf dist/deb && mkdir -p dist/deb
	tar -xzf dist/mixlab-$(VERSION).tar.gz -C dist/deb
	cd dist/deb/mixlab-$(VERSION) && dpkg-buildpackage -b -us -uc
	cp dist/deb/mixlab_$(VERSION)-*.deb dist/

# Gentoo's, built by Portage from packaging/mixlab.ebuild, in dist/gentoo
gpkg:
	tools/make-gpkg.sh $(VERSION)
