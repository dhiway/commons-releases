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

# The oldest macOS a release binary runs on, for the node and cmns alike
# (owner, 2026-12-18: "macOS 26.0 for the node", then "cmns can also move to
# 26.0"). release_env exports it as
# MACOSX_DEPLOYMENT_TARGET, which rustc and the cc crate both read, so the
# Rust code and the C and C++ that build scripts compile (DuckDB) are built
# for one minimum; without it rustc uses its own default (11.0) and cc the
# SDK's version. check-cmns-artifacts.py (MACOS_MINIMUM) refuses a binary
# whose LC_BUILD_VERSION minos is anything else.
MACOS_MINIMUM="26.0"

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
# That covers the C and C++ that build scripts compile through the cc crate
# too: cc puts every set form of CFLAGS (CXXFLAGS for C++) after its own -O
# flags, in the order CFLAGS, HOST_CFLAGS (target = host) or TARGET_CFLAGS,
# CFLAGS_<target_with_underscores>, CFLAGS_<target-with-dashes>, so any of
# them could undo the optimisation; CRATE_CC_NO_DEFAULTS drops -O altogether,
# and CC_SHELL_ESCAPED_FLAGS changes how release_cc's flags are split. The
# dashed names are not shell variables, so they are found in `env`.
release_env_guard() {
  local v
  for v in RUSTFLAGS CARGO_ENCODED_RUSTFLAGS CARGO_INCREMENTAL CARGO_BUILD_INCREMENTAL \
    CRATE_CC_NO_DEFAULTS CC_SHELL_ESCAPED_FLAGS $(env | sed -n 's/^\(CARGO_PROFILE_RELEASE_[A-Z_]*\)=.*/\1/p'); do
    [ -z "${!v:-}" ] || die "$v is set; it would change the release build"
  done
  v=$(env | awk 'match($0, /^((HOST|TARGET)_)?C(XX)?FLAGS(_[^=]*)?=./) { sub(/=.*/, ""); print; exit }')
  [ -z "$v" ] || die "$v is set; it would change the release build of the C and C++ that build scripts compile"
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
# locations into cmn-http, and libduckdb-sys unpacks DuckDB's C++ sources
# under it), the Cargo home /cargo, the toolchain /rust. The sysroot is
# remapped too: with rust-src installed, the standard library's panic
# locations name the toolchain's directory. Sets PATH_MAP (the OLD=NEW pairs,
# which release_cc gives the C and C++ compilers too) and RUSTC_V. The rustc
# separator is 0x1f, so a path with spaces would survive there, but the cc
# crate splits CFLAGS on whitespace, so a path to remap may not contain any,
# nor an '='.
# On a Mac, also sets DYLD_FALLBACK_LIBRARY_PATH for rust-objcopy's
# libLLVM.dylib (build-cmns.sh's header), and MACOSX_DEPLOYMENT_TARGET to
# MACOS_MINIMUM whatever the caller set.
release_env() {
  export CARGO_TARGET_DIR="$OUT/target"
  local sysroot pair sep=$'\037'
  sysroot=$(rustc --print sysroot)
  PATH_MAP=("$OUT/src=$1" "$OUT/target=/build/target"
    "${CARGO_HOME:-$HOME/.cargo}=/cargo" "$sysroot=/rust")
  CARGO_ENCODED_RUSTFLAGS=''
  for pair in "${PATH_MAP[@]}"; do
    case "$pair" in
      *[[:space:]]*) die "cannot remap ${pair%=*}: it contains whitespace, which the C compilers' flags cannot carry" ;;
    esac
    # rustc splits OLD=NEW at the last '=', clang's -fmacro-prefix-map at the
    # first, so an OLD containing '=' would be mapped wrongly for C and C++.
    case "${pair%=*}" in
      *=*) die "cannot remap ${pair%=*}: it contains '=', at which the C compilers would split the mapping" ;;
    esac
    CARGO_ENCODED_RUSTFLAGS="$CARGO_ENCODED_RUSTFLAGS${CARGO_ENCODED_RUSTFLAGS:+$sep}--remap-path-prefix=$pair"
  done
  export CARGO_ENCODED_RUSTFLAGS
  RUSTC_V=$(rustc -V)
  if [ "$HOST_FAMILY" = darwin ]; then
    DYLD_FALLBACK_LIBRARY_PATH="$(rustc --print sysroot)/lib"
    MACOSX_DEPLOYMENT_TARGET=$MACOS_MINIMUM
    export DYLD_FALLBACK_LIBRARY_PATH MACOSX_DEPLOYMENT_TARGET
  fi
}

# The version of package $1 in the workspace at $2 (relative to $OUT/src).
release_version() {
  (cd "$OUT/src/$2" && cargo metadata --no-deps --format-version 1 ${OFFLINE[@]+"${OFFLINE[@]}"}) \
    | python3 -c 'import json,sys; print(next(p["version"] for p in json.load(sys.stdin)["packages"] if p["name"]==sys.argv[1]))' "$1"
}

# release_cc TARGET [cxx]: the C (and with cxx, C++) compilers that build
# scripts run for TARGET through the cc crate, and the path mapping they get.
#
# CFLAGS_<target> and CXXFLAGS_<target> are set to one
# -fmacro-prefix-map=OLD=NEW (GCC 8, Clang 10) for each PATH_MAP pair, and
# hold nothing else (release_env_guard refuses a caller's flags). That is the one way a build
# path reaches a release binary from C or C++: __FILE__ (and __builtin_FILE)
# expands to the source path the cc crate passes, which is absolute, and
# DuckDB's ALWAYS_ASSERT names it in every build type. Debug information
# would name it too, but a release has none: cc passes no -g when the profile
# has no debug info, and release_check_binary proves the binary stripped. The
# cc crate reads the <target> forms whether or not TARGET is the host, and
# puts them after its own flags.
#
# On Linux, ring compiles C with musl-gcc unless the caller chose a compiler.
# With cxx (the node's sidecar, whose DuckDB is C++), the musl target also
# needs a C++ compiler and a C++ standard library built for musl, which
# musl-tools does not have: CXX_<target> names it, else <arch>-linux-musl-g++
# on PATH (the name the cc crate itself looks for). The cc crate asks rustc
# to link the C++ library by name only, so the final link must go through
# that toolchain's driver: CARGO_TARGET_<TARGET>_LINKER must be set, or rustc's
# default linker would take the host's C++ library, built for glibc.
release_cc() {
  local t=$1 tu=${1//-/_} pair maps=''
  local cc_var="CC_$tu" cxx_var="CXX_$tu" cflags_var="CFLAGS_$tu" cxxflags_var="CXXFLAGS_$tu"
  if [ "$HOST_FAMILY" = linux ] && [ -z "${!cc_var:-}" ]; then
    command -v musl-gcc >/dev/null || die "musl-gcc not found; install musl-tools (ring compiles C)"
    export "$cc_var=musl-gcc"
  fi
  if [ "$HOST_FAMILY" = linux ] && [ "${2:-}" = cxx ]; then
    local gxx="${t%%-*}-linux-musl-g++" linker_var
    linker_var=CARGO_TARGET_$(printf '%s' "$t" | tr 'a-z-' 'A-Z_')_LINKER
    if [ -z "${!cxx_var:-}" ]; then
      command -v "$gxx" >/dev/null \
        || die "no C++ compiler for $t: set $cxx_var or put $gxx on PATH (DuckDB in cmn-http is C++, and musl-tools has no C++ compiler; docs/building.md)"
      export "$cxx_var=$gxx"
    fi
    local cxx=${!cxx_var}
    command -v "${cxx%% *}" >/dev/null || die "$cxx_var is '$cxx', which is not found"
    [ -n "${!linker_var:-}" ] \
      || die "$linker_var is not set: name the driver of the C++ toolchain in $cxx_var, which links its C++ library for musl (docs/building.md)"
  fi
  for pair in "${PATH_MAP[@]}"; do
    maps+="${maps:+ }-fmacro-prefix-map=$pair"
  done
  export "$cflags_var=$maps" "$cxxflags_var=$maps"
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
