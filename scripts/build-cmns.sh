#!/usr/bin/env bash
# Builds the cmns release archives for one commit of commons-node, where cmns
# is the crate crates/cmns (it moved there from commons-cli on 2026-12-03).
#
#   scripts/build-cmns.sh --src DIR --commit REV --out DIR [--target TRIPLE]... [--offline] [--note TEXT]
#
# --src      a clone of commons-node; nothing in it is written to
# --commit   the commit to build; its tree is exported with `git archive`, so
#            uncommitted changes in --src never reach the build
# --out      a new or empty directory; it receives the archives, SHA256SUMS,
#            assets.json and the build tree (src/, target/)
# --target   a target triple to build for, native to this host's OS (repeat;
#            default: the host's own release target, see below)
# --offline  pass --offline to cargo (the AWS builder has no network)
# --note     a line recorded as "note" in BUILD-INFO.json, for a build that is
#            not a release (for example, a proof from an unreviewed head);
#            leave it out for a release
#
# For each target it runs `cargo build --locked --release -p cmns --target T`
# and packs `cmns-<version>-<target>.tar.gz` holding `cmns` and BUILD-INFO.json.
# The archive adds nothing that varies between runs: entries are owned by
# 0:0 and dated at the commit time, gzip carries no name or time, and the build
# paths are remapped so the binary does not embed --out, the Cargo home or the
# toolchain's directory: for rustc with --remap-path-prefix, and for the C that
# build scripts compile through the cc crate (ring) with -fmacro-prefix-map in
# CFLAGS_<target> and CXXFLAGS_<target> (release_cc in release-build-lib.sh);
# the script fails if the binary still names --out or $HOME. On a Mac it builds
# for macOS MACOS_MINIMUM (release-build-lib.sh, 26.0, owner 2026-12-18: "cmns
# can also move to 26.0"; check-cmns-artifacts.py refuses any other) by exporting
# MACOSX_DEPLOYMENT_TARGET, which rustc and cc both read, so the Mac building
# a release must itself run macOS 26 or later: build scripts and `cmns
# version` run binaries built for that minimum. The build runs with GIT_CEILING_DIRECTORIES=--out,
# so the crate's build script cannot read the commit of a repository that
# encloses --out (dist/ in this repository, say); it reads SOURCE_COMMIT,
# which `git archive` fills through export-subst. The script refuses a tree
# whose crates/cmns/SOURCE_COMMIT does not name the commit, and on the host's
# own target requires `cmns version` to report the version and, as client_rev,
# the commit's first seven characters. Whether the binary itself is bit-for-bit
# reproducible across hosts has not been tested. Nothing is signed here: only the manifest
# is signed, by the owner for stable or protected CI for dev/beta (docs/signing.md).
#
# It refuses to run when the release profile is weakened: the workspace's
# [profile.release] must set lto = true, codegen-units = 1 and strip = true,
# must not lower opt-level from 3 or turn on debug-assertions or
# overflow-checks or incremental, and must have no [profile.release.package.*] override; no
# Cargo config file may set profile.release or build.incremental (scripts/check-release-profile.py);
# and no CARGO_PROFILE_RELEASE_*, CARGO_INCREMENTAL, CARGO_BUILD_INCREMENTAL,
# RUSTFLAGS or CARGO_ENCODED_RUSTFLAGS may be
# set, nor, for the C and C++ that cc compiles, CFLAGS or CXXFLAGS in any form
# cc reads, CRATE_CC_NO_DEFAULTS or CC_SHELL_ESCAPED_FLAGS (release_env_guard).
# Only then does it record the build profile, as the one string the
# verifier accepts.
#
# It fails when the binary is not stripped, read from the binary itself
# (scripts/check-stripped.sh), and when cargo reports that stripping failed.
# Cargo treats that only as a warning and leaves the binary unstripped. On aarch64-apple-darwin
# since Rust 1.98, the toolchain's rust-objcopy cannot load libLLVM.dylib
# (rust-lang/rust#164063; the fix, #164134, is in no released stable yet).
# On a Mac this script therefore sets
# DYLD_FALLBACK_LIBRARY_PATH="$(rustc --print sysroot)/lib" itself. The caller
# cannot set it: macOS removes DYLD_* variables when a protected binary starts,
# and this script starts through /usr/bin/env. The App's release script is the
# precedent: commons-app/scripts/release-macos.sh explains the workaround at
# :121-126 and sets it inside its own command at :132. What this script adds is
# the failure when the warning appears anyway.
#
# Proof status, 2026-12-02: historical commons-cli 667ba2b produced a darwin
# arm64 archive and an AWS x86_64 musl archive (T320.64). These are script proofs,
# not release candidates or cross-host reproducibility evidence. The AWS
# release phase runs this script with credential-free pre-fetched dependencies.
# Native qualification and exact queue commands: docs/beta-qualification.md.
# The node archive is built by build-node.sh, which shares these steps
# (release-build-lib.sh). Final dependency SHAs remain pending.
set -euo pipefail

RELEASE_NAME=build-cmns
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=scripts/release-build-lib.sh
. "$SCRIPTS/release-build-lib.sh"

case "${1:-}" in -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d'; exit 0 ;; esac
release_args "$@"
release_targets
release_env_guard
release_export .

f=crates/cmns/SOURCE_COMMIT
[ "$(tr -d '[:space:]' < "$OUT/src/$f" 2>/dev/null)" = "$SHA" ] \
  || die "$f in the exported tree does not name $SHA; cmns could not report its commit"

cd "$OUT/src"
release_env /build/cmns
VERSION=$(release_version cmns .)
echo "build-cmns: cmns $VERSION at $SHA, $PROFILE_LINE, $RUSTC_V"

for t in "${TARGETS[@]}"; do
  release_cc "$t"
  release_build "$OUT/cargo-$t.log" . -p cmns --target "$t"
  BIN="$OUT/target/$t/release/cmns"
  release_check_binary "$BIN" "$t"
  if [ "$t" = "$DEFAULT" ]; then
    # The binary must report the version the archive is named for, and the
    # commit it was built from.
    "$BIN" version | python3 -c '
import json, sys
report, version, rev = json.load(sys.stdin), sys.argv[1], sys.argv[2]
printed = (report.get("cmns"), report.get("client_rev"))
sys.exit(0 if printed == (version, rev)
         else f"cmns reports version {printed[0]} at {printed[1]}, expected {version} at {rev}")
' "$VERSION" "${SHA:0:7}"
  fi
  release_pack "cmns-$VERSION-$t" "$t" "$VERSION" cmns cmns "$BIN" 0755
done

release_sums "cmns-$VERSION-"
