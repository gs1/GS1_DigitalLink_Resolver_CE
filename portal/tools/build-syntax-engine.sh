#!/usr/bin/env bash
# Builds the GS1 Barcode Syntax Engine (https://github.com/gs1/gs1-syntax-engine) for the portal:
# the native library, its Python binding and the GS1 Barcode Syntax Dictionary of the same release, and the
# sources of the engine's English messages (source/), from which the portal's translations are checked.
# The portal uses them to validate GS1 Digital Link data attributes (portal/syntax.py).
#
#   portal/tools/build-syntax-engine.sh <destination directory> [release]
#   portal/tools/build-syntax-engine.sh --check <source directory> <release>
#
# Used by portal/Dockerfile and by the development tests. Needs curl, tar, sha256sum, make and a C compiler.
# The release's source files are checked against the digest written below for that release before anything is
# built (F-015, ADR 0033 §2.11): a release without a digest, or files that differ, stop the build. --check only
# checks a source tree fetched otherwise (the cloud session's hook clones the tag: the same files).
# The release is written once, in docker-compose.yml (x-gs1-syntax-engine), and given to every image that
# checks GS1 data (ADR 0003); portal/Dockerfile passes it as the second argument. Without it, the release is
# read from the docker-compose.yml of this repository.
set -euo pipefail

# The SHA-256 of the release's source files: each file's sha256sum line, in byte order of their paths (as
# "find . -type f" lists them from the top of the release, symbolic links and .git left out), hashed once more.
# A new release (x-gs1-syntax-engine in docker-compose.yml) needs its line here: clone the tag, check that its
# commit is the release's, and run --check on it with an empty digest to print the value.
digest_for() {
  case $1 in
    1.4.1) echo f245d1782f83af233e3062bd0efd73d20bddbd35c73732e7ea2085298e88b107 ;;   # commit ec595ff6
    *) echo "" ;;
  esac
}

source_digest() {  # <directory>
  (cd "$1" && find . -path ./.git -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
}

check_source() {  # <directory> <release>
  local expected actual
  expected=$(digest_for "$2")
  actual=$(source_digest "$1")
  if [[ -z $expected ]]; then
    echo "No digest for the GS1 Barcode Syntax Engine $2 in $(basename "$0"); its source files give $actual" >&2
    return 1
  fi
  if [[ $actual != "$expected" ]]; then
    echo "The GS1 Barcode Syntax Engine $2 does not match its digest: $actual, expected $expected" >&2
    return 1
  fi
}

if [[ ${1:-} == --check ]]; then
  check_source "${2:?source directory}" "${3:?release}"
  exit
fi

DEST=${1:?destination directory}
RELEASE=${2:-}
if [[ -z $RELEASE ]]; then
  COMPOSE_FILE="$(cd "$(dirname "$0")/../.." && pwd)/docker-compose.yml"
  RELEASE=$(sed -n 's/^x-gs1-syntax-engine: *&gs1-syntax-engine *"\([^"]*\)".*/\1/p' "$COMPOSE_FILE" 2>/dev/null || true)
  [[ -n $RELEASE ]] || { echo "No release given and none found in $COMPOSE_FILE" >&2; exit 1; }
fi
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

curl -fsSL "https://github.com/gs1/gs1-syntax-engine/archive/refs/tags/${RELEASE}.tar.gz" | tar -xz -C "$WORK"
check_source "$WORK/gs1-syntax-engine-${RELEASE}" "$RELEASE"
SRC="$WORK/gs1-syntax-engine-${RELEASE}/src"
make -s -C "$SRC/c-lib" libshared >/dev/null

mkdir -p "$DEST"
cp -L "$SRC/c-lib/build/libgs1encoders.so" "$DEST/libgs1encoders.so"
cp "$SRC/contrib/python3/gs1encoders.py" "$DEST/gs1encoders.py"
cp "$SRC/c-lib/gs1-syntax-dictionary.txt" "$DEST/gs1-syntax-dictionary.txt"
cp "$WORK/gs1-syntax-engine-${RELEASE}/LICENSE" "$DEST/LICENSE"
# the sources of the engine's messages, for portal/tools/gen_engine_messages.py (ADR 0003)
mkdir -p "$DEST/source"
cp "$SRC/c-lib/tr_EN.h" "$SRC/c-lib/syntax/gs1syntaxdictionary.c" "$SRC/c-lib/syntax/gs1syntaxdictionary.h" "$DEST/source/"
echo "$RELEASE" > "$DEST/RELEASE"
echo "GS1 Barcode Syntax Engine $RELEASE built in $DEST"
