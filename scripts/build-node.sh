#!/usr/bin/env bash
# Builds the node release archives for one commit of commons-node.
#
#   scripts/build-node.sh --src DIR --commit REV --out DIR [--target TRIPLE]... [--offline] [--note TEXT]
#
# --src is a Git checkout of commons-node. The build only reads its committed
# tree. --out must be new or empty. --offline uses the local Cargo cache.
# --note marks a test build. Release qualification rejects notes by default.
#
# For each target it builds, from the one exported tree:
#
# - `cmn` in the root workspace: cargo build --locked --release
#   -p commons-node-cli --bin cmn --target T;
# - `cmn-http` and `commons-workbook-worker` in the sidecar/ workspace, which
#   the root workspace excludes: cargo build --locked --release -p cmn-http
#   --bin cmn-http --bin commons-workbook-worker --target T, with the
#   package's default features (linux-workbook), as
#   commons-node/scripts/package-sidecar.sh and docs/native-capabilities.md
#   build them;
#
# and packs `commons-node-<version>-<target>.tar.gz`, the archive contract of
# commons-context's 2026-12-03 cmn node-install design note:
#
#   commons-node-<version>-<target>/BUILD-INFO.json
#   commons-node-<version>-<target>/cmn
#   commons-node-<version>-<target>/cmn-http
#   commons-node-<version>-<target>/commons-workbook-runtime/commons-workbook-worker
#                                     (x86_64-unknown-linux-* only)
#
#   commons-node-<version>-<target>/commons-reader-runtime/ (GNU x86-64 only)
#     commons-reader 0555, pinned extensions and their metadata 0444
# All are regular files: BUILD-INFO.json 0644, other binaries 0755; no
# directory or link entry. The worker is built on every target, because the
# sidecar's default feature names it, but it is a real worker only on
# x86-64 Linux (elsewhere its main exits 1), so only that archive carries it,
# as package-sidecar.sh decides. All binaries are checked for stripping.
#
# On Linux the musl target also needs a C++ compiler and C++ standard library
# built for musl: CXX_<target> (the underscored form; the script reads no
# other) or <arch>-linux-musl-g++ on PATH, and
# CARGO_TARGET_<TARGET>_LINKER naming that toolchain's driver. The script
# refuses to start the build without them (release_cc in release-build-lib.sh).
# The release's toolchain is chosen (T320.246): musl-cross-make built from
# source (GCC 14.3.0, musl 1.2.5), which the AWS builder installs and names
# in CC_, CXX_, AR_ and CARGO_TARGET_..._LINKER for the target.
#
# It also refuses a tree whose two workspaces carry different versions, and
# one whose SOURCE_COMMIT files (crates/cli and sidecar/cmn-http; `git
# archive` fills them through export-subst) do not name the commit: that is
# where `cmn --version` and `cmn-http --version` read the commit, since the
# build runs with GIT_CEILING_DIRECTORIES=--out and finds no repository. On
# the host's own target it runs `cmn --version` and `cmn-http --version` and
# requires `cmn <version> (<commit>)` and `cmn-http <version> (<commit>)`.
#
set -euo pipefail

RELEASE_NAME=build-node
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=scripts/release-build-lib.sh
. "$SCRIPTS/release-build-lib.sh"

case "${1:-}" in -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d'; exit 0 ;; esac
release_args "$@"
release_targets
release_env_guard
release_export . sidecar

for f in crates/cli/SOURCE_COMMIT crates/cmns/SOURCE_COMMIT sidecar/cmn-http/SOURCE_COMMIT; do
  [ "$(tr -d '[:space:]' < "$OUT/src/$f" 2>/dev/null)" = "$SHA" ] \
    || die "$f in the exported tree does not name $SHA; the binaries could not report their commit"
done

cd "$OUT/src"
release_env /build/commons-node
VERSION=$(release_version commons-node-cli .)
SIDECAR_VERSION=$(release_version cmn-http sidecar)
[ "$VERSION" = "$SIDECAR_VERSION" ] || die "cmn is $VERSION but cmn-http is $SIDECAR_VERSION; one archive needs one version"
echo "build-node: node $VERSION at $SHA, $PROFILE_LINE, $RUSTC_V"

for t in "${TARGETS[@]}"; do
  release_cc "$t" cxx
  release_build "$OUT/cargo-$t.log" . -p commons-node-cli --bin cmn --target "$t"
  sidecar=(-p cmn-http --bin cmn-http --bin commons-workbook-worker --target "$t")
  if [ "$t" = x86_64-unknown-linux-gnu ]; then
    sidecar+=(--bin commons-reader --features native-readers)
  fi
  release_build "$OUT/cargo-sidecar-$t.log" sidecar "${sidecar[@]}"
  REL="$OUT/target/$t/release"
  MEMBERS=(cmn "$REL/cmn" 0755 cmn-http "$REL/cmn-http" 0755)
  case "$t" in
    x86_64-unknown-linux-*)
      MEMBERS+=(commons-workbook-runtime/commons-workbook-worker "$REL/commons-workbook-worker" 0755) ;;
  esac
  for ((i = 0; i < ${#MEMBERS[@]}; i += 3)); do
    release_check_binary "${MEMBERS[i+1]}" "$t ${MEMBERS[i]}"
  done
  if [ "$t" = x86_64-unknown-linux-gnu ]; then
    release_check_binary "$REL/commons-reader" "$t commons-reader"
    reader="$OUT/commons-reader-runtime"
    bash scripts/package-native-readers.sh --with-sqlite "$REL/commons-reader" "$reader"
    MEMBERS+=(commons-reader-runtime/commons-reader "$reader/commons-reader" 0555)
    for file in LICENSES.txt SDK-artifacts.json excel.duckdb_extension sqlite_scanner.duckdb_extension manifest.json; do
      MEMBERS+=("commons-reader-runtime/$file" "$reader/$file" 0444)
    done
  fi
  if [ "$t" = "$DEFAULT" ] || { [ "$HOST_FAMILY" = linux ] && [ "$t" = "$(uname -m)-unknown-linux-musl" ]; }; then
    # Each binary must report the version the archive is named for and the
    # commit it was built from.
    "$REL/cmn" version --json | python3 -c '
import json, sys
v = json.load(sys.stdin)
if (v["cmn"], v["client_rev"]) != (sys.argv[1], sys.argv[2][:7]):
    sys.exit("client version or commit mismatch")
' "$VERSION" "$SHA"
    for b in cmn cmn-http; do
      got=$("$REL/$b" --version)
      [ "$got" = "$b $VERSION ($SHA)" ] || die "$b --version printed '$got', expected '$b $VERSION ($SHA)'"
    done
  fi
  release_pack "commons-node-$VERSION-$t" "$t" "$VERSION" node "${MEMBERS[@]}"
done

release_sums "commons-node-$VERSION-"
