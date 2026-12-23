#!/bin/sh
# Build one version of Git from kernel.org, to run the tests with it.
#
#   sh tests/build_git.sh <version> <folder>        for example: 2.29.0 /tmp/git-2.29.0
#
# It installs into <folder> and prints last the folder to give to: python3 tests/run.py --git
# It needs curl, make, a C compiler, the zlib headers, and Python 3.11 or newer.
set -eu

[ $# -eq 2 ] || { echo "Usage: sh $0 <version> <folder>" >&2; exit 2; }
version=$1
name=git-$version.tar.xz
from=https://www.kernel.org/pub/software/scm/git

mkdir -p "$2"
prefix=$(cd "$2" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 2' INT TERM

fetch() {
    curl -fsSL --proto '=https' -o "$work/$1" "$from/$1" ||
        { echo "Could not download $from/$1. Check the version and the network, then run this again." >&2; exit 1; }
}
echo "Downloading $name ..."
fetch sha256sums.asc
fetch "$name"

published=$(awk -v name="$name" '$2 == name { print $1 }' "$work/sha256sums.asc")
[ -n "$published" ] || { echo "kernel.org publishes no checksum for $name, so it is not built." >&2; exit 1; }
found=$(python3 -I -c 'import hashlib, sys; print(hashlib.file_digest(open(sys.argv[1], "rb"), "sha256").hexdigest())' \
    "$work/$name")
[ "$found" = "$published" ] ||
    { echo "$name does not have the published SHA-256, so it is not built. Run this again." >&2; exit 1; }

echo "Building ..."
mkdir "$work/source"
tar -xf "$work/$name" -C "$work/source"
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
# Only what the tests use: no translations, windows, network, Perl, Python or Rust parts.
make -s -C "$work/source/git-$version" -j"$jobs" prefix="$prefix" NO_GETTEXT=1 NO_TCLTK=1 NO_CURL=1 \
    NO_EXPAT=1 NO_OPENSSL=1 NO_PERL=1 NO_PYTHON=1 NO_RUST=1 NO_INSTALL_HARDLINKS=1 all install \
    > "$work/build.log" 2>&1 ||
    { tail -n 30 "$work/build.log" >&2; echo "Git $version did not build; its last lines are above." >&2; exit 1; }

"$prefix/bin/git" --version
echo "$prefix/bin"
