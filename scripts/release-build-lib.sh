# shellcheck shell=bash
# The steps build-cmns.sh and build-node.sh share. Sourced, never run; the
# caller sets RELEASE_NAME (its name in messages) and SCRIPTS (this directory)
# first, and runs under `set -euo pipefail`. Each step is explained in
# build-cmns.sh's header and in docs/building.md.

die() { echo "$RELEASE_NAME: $*" >&2; exit 1; }

# The verifier accepts exactly this string (RELEASE_PROFILE in
# verifier/src/manifest.rs); release_export's profile check is what makes it
# true.
PROFILE_LINE="release: lto=true, codegen-units=1, strip=true"

# Sets SRC, COMMIT, OUT, NOTE, OFFLINE (an array) and TARGETS (an array).
release_args() {
  SRC='' COMMIT='' OUT='' NOTE=''
  OFFLINE=()
  TARGETS=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --src) SRC=$2; shift 2 ;;
      --commit) COMMIT=$2; shift 2 ;;
      --out) OUT=$2; shift 2 ;;
      --target) TARGETS+=("$2"); shift 2 ;;
      --offline) OFFLINE=(--offline); shift ;;
      --note) NOTE=$2; shift 2 ;;
      *) die "unknown argument $1" ;;
    esac
  done
  [ -n "$SRC" ] && [ -n "$COMMIT" ] && [ -n "$OUT" ] || die "--src, --commit and --out are required"
}

# Sets HOST_FAMILY and DEFAULT (the host's own release target), defaults
# TARGETS to it, and refuses a target that is not native to this host's OS.
release_targets() {
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) HOST_FAMILY=darwin DEFAULT=aarch64-apple-darwin ;;
    Linux-x86_64) HOST_FAMILY=linux DEFAULT=x86_64-unknown-linux-musl ;;
    Linux-aarch64) HOST_FAMILY=linux DEFAULT=aarch64-unknown-linux-musl ;;
    *) die "unsupported host $(uname -s)-$(uname -m)" ;;
  esac
  [ ${#TARGETS[@]} -gt 0 ] || TARGETS=("$DEFAULT")
  for t in "${TARGETS[@]}"; do
    case "$t" in
      *-apple-darwin) [ "$HOST_FAMILY" = darwin ] || die "$t builds on a Mac, not on this host" ;;
      *-linux-musl) [ "$HOST_FAMILY" = linux ] || die "$t builds on a Linux host, not on this one" ;;
      *) die "$t is not a release target (darwin or linux-musl)" ;;
    esac
  done
}

# The release profile must be the optimised one (owner ruling 2026-11-20).
release_env_guard() {
  local v
  for v in RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CARGO_INCREMENTAL CARGO_BUILD_INCREMENTAL $(env | sed -n 's/^\(CARGO_PROFILE_RELEASE_[A-Z_]*\)=.*/\1/p'); do
    [ -z "${!v:-}" ] || die "$v is set; it would change the release build"
  done
}

# Exports COMMIT's tree to $OUT/src and checks the release profile of each
# workspace named (relative to the tree; "." for the root). Sets SHA and
# EPOCH. Sets OUT to --out's physical path (symbolic links resolved: cargo
# canonicalises a path dependency's location, so a remap of the logical path
# would miss it; /tmp on a Mac is a link to /private/tmp) and OUT_GIVEN to
# its logical one, which the binary check searches for too. Sets
# GIT_CEILING_DIRECTORIES so that a build script's
# `git rev-parse HEAD` cannot find a repository that encloses --out (for
# example dist/ inside this repository) and name its commit instead of the
# exported one; the build scripts then read SOURCE_COMMIT, which `git archive`
# fills.
release_export() {
  SHA=$(git -C "$SRC" rev-parse --verify "$COMMIT^{commit}") || die "$COMMIT is not a commit in $SRC"
  EPOCH=$(git -C "$SRC" show -s --format=%ct "$SHA")
  mkdir -p "$OUT"
  [ -z "$(ls -A "$OUT")" ] || die "$OUT is not empty"
  OUT_GIVEN=$(cd "$OUT" && pwd)
  OUT=$(cd "$OUT" && pwd -P)
  mkdir "$OUT/src"
  git -C "$SRC" archive --format=tar "$SHA" | tar -x -C "$OUT/src"
  local ws
  for ws in "$@"; do
    python3 "$SCRIPTS/check-release-profile.py" "$OUT/src/$ws" \
      || die "the release profile is not the optimised one (above; workspace $ws)"
  done
  GIT_CEILING_DIRECTORIES=$OUT
  export GIT_CEILING_DIRECTORIES
}

# Points cargo at $OUT/target and keeps build paths out of the binary: the
# exported tree becomes $1, the target directory /build/target (build
# scripts generate sources there, in OUT_DIR; cranelift's carry panic
# locations into cmn-http), the Cargo home /cargo, the toolchain /rust. The
# separator is 0x1f, so paths with spaces survive. The sysroot is remapped
# too: with rust-src installed, the standard library's panic locations name
# the toolchain's directory. On a Mac, also sets DYLD_FALLBACK_LIBRARY_PATH
# for rust-objcopy's libLLVM.dylib (build-cmns.sh's header). Sets RUSTC_V.
release_env() {
  export CARGO_TARGET_DIR="$OUT/target"
  CARGO_ENCODED_RUSTFLAGS=$(printf '%s\037%s\037%s\037%s' \
    "--remap-path-prefix=$OUT/src=$1" \
    "--remap-path-prefix=$OUT/target=/build/target" \
    "--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo" \
    "--remap-path-prefix=$(rustc --print sysroot)=/rust")
  export CARGO_ENCODED_RUSTFLAGS
  RUSTC_V=$(rustc -V)
  if [ "$HOST_FAMILY" = darwin ]; then
    DYLD_FALLBACK_LIBRARY_PATH="$(rustc --print sysroot)/lib"
    export DYLD_FALLBACK_LIBRARY_PATH
  fi
}

# The version of package $1 in the workspace at $2 (relative to $OUT/src).
release_version() {
  (cd "$OUT/src/$2" && cargo metadata --no-deps --format-version 1 ${OFFLINE[@]+"${OFFLINE[@]}"}) \
    | python3 -c 'import json,sys; print(next(p["version"] for p in json.load(sys.stdin)["packages"] if p["name"]==sys.argv[1]))' "$1"
}

# On Linux, ring compiles C with musl-gcc unless the caller chose a compiler.
release_cc() {
  local cc_var="CC_${1//-/_}"
  if [ "$HOST_FAMILY" = linux ] && [ -z "${!cc_var:-}" ]; then
    command -v musl-gcc >/dev/null || die "musl-gcc not found; install musl-tools (ring compiles C)"
    export "$cc_var=musl-gcc"
  fi
}

# release_build LOG WORKSPACE CARGO-ARGS...: a locked release build in
# WORKSPACE (relative to $OUT/src), logged to LOG. Cargo treats a failed strip
# only as a warning and leaves the binary unstripped, so the warning fails it.
release_build() {
  local log=$1 ws=$2
  shift 2
  (cd "$OUT/src/$ws" && cargo build --locked ${OFFLINE[@]+"${OFFLINE[@]}"} --release "$@") 2>&1 | tee "$log"
  if grep -q 'stripping debug info with .* failed' "$log"; then
    die "cargo could not strip a binary (see $log); the release profile was not applied"
  fi
}

# release_check_binary BIN LABEL: a built binary must exist, be stripped (read
# from the binary itself) and not name --out (as given or resolved) or $HOME
# (a build path that was not remapped). LABEL names it in messages ("the
# LABEL binary").
release_check_binary() {
  local bin=$1 label=$2 p
  [ -x "$bin" ] || die "no binary at $bin"
  "$SCRIPTS/check-stripped.sh" "$bin" || die "the $label binary is not stripped; the release profile was not applied"
  for p in "$OUT/" "$OUT_GIVEN/" "$HOME/"; do
    ! LC_ALL=C grep -qaF "$p" "$bin" || die "the $label binary still names $p (a build path was not remapped)"
  done
}

# release_pack STEM TARGET VERSION COMPONENT NAME SOURCE MODE [NAME SOURCE MODE]...
release_pack() {
  local stem=$1 target=$2 version=$3 component=$4
  shift 4
  local members=() info=(--info "component=$component" --info "version=$version"
    --info "commit=$SHA" --info "target=$target" --info "build_profile=$PROFILE_LINE"
    --info "rustc=$RUSTC_V")
  [ -z "$NOTE" ] || info+=(--info "note=$NOTE")
  while [ $# -gt 0 ]; do
    members+=(--member "$1" "$2" "$3")
    shift 3
  done
  python3 "$SCRIPTS/pack-release.py" pack --out "$OUT" --stem "$stem" --epoch "$EPOCH" \
    "${info[@]}" "${members[@]}"
}

# Writes SHA256SUMS and assets.json for the archives named PREFIX*.tar.gz.
release_sums() {
  python3 "$SCRIPTS/pack-release.py" sums --out "$OUT" --prefix "$1"
  echo "$RELEASE_NAME: wrote to $OUT:"
  cat "$OUT/SHA256SUMS"
}
