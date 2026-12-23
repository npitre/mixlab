#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Build Gentoo's package of MixLab (make gpkg), as an ordinary user:
#
#   tools/make-gpkg.sh VERSION
#
# Portage builds packaging/mixlab.ebuild from what is committed here
# (without git: from the release's archive, downloaded), and the binary
# package goes in dist/gentoo, laid out as emerge wants it.  Nothing is
# written outside dist/: Portage is told of a repository in there.

set -e

die() { echo "make gpkg: $*" >&2; exit 1; }

version=$1
[ -n "$version" ] || die "which version?"
command -v portageq >/dev/null && command -v ebuild >/dev/null ||
    die "this is for Gentoo (there is no Portage here)"
[ "$(id -u)" != 0 ] || die "run it as yourself: only installing the package takes root"

cd "$(dirname "$0")/.."
packages=$PWD/dist/gentoo
work=$PWD/dist/gentoo-build
repo=$work/repo
ebuild=$repo/media-sound/mixlab/mixlab-$version.ebuild
archive=$work/distfiles/mixlab-$version.gh.tar.gz

rm -rf "$packages" "$repo" "$work/tmp" "$archive"
mkdir -p "$packages" "$repo"/{metadata,profiles,media-sound/mixlab} "$work"/{distfiles,tmp}
echo mixlab > "$repo/profiles/repo_name"
printf 'masters = gentoo\nthin-manifests = true\n' > "$repo/metadata/layout.conf"
# (as a stable package: built here on purpose, emerge need not be told to
# accept a testing one)
sed '/KEYWORDS=/s/~//g' packaging/mixlab.ebuild > "$ebuild"
if git rev-parse -q --verify HEAD >/dev/null 2>&1; then
    git archive --prefix="mixlab-$version/" HEAD | gzip -n > "$archive"
fi

# The system's repositories, and this one
PORTAGE_REPOSITORIES="$(portageq repos_config /)

[mixlab]
location = $repo"
export PORTAGE_REPOSITORIES DISTDIR=$work/distfiles PKGDIR=$packages PORTAGE_TMPDIR=$work/tmp
# (Portage's own isolation takes root)
features="-userpriv -userfetch -usersandbox -sandbox -ipc-sandbox -network-sandbox"
features+=" -pid-sandbox -mount-sandbox"

run() {
    PORTAGE_USERNAME=$(id -un) PORTAGE_GRPNAME=$(id -gn) \
        FEATURES="unprivileged $features" ebuild "$ebuild" "$@"
}
run manifest
run clean compile
# The package's files belong to root: packed as root of a user namespace,
# as fakeroot does for Debian's
PORTAGE_USERNAME=root PORTAGE_GRPNAME=root FEATURES=$features \
    unshare --map-root-user ebuild "$ebuild" package
rm -rf "$work/tmp"

echo
find "$packages" -name '*.gpkg.tar'
echo "To install it, as root:"
echo "  PKGDIR=$packages emerge --ask --usepkg media-sound/mixlab"
