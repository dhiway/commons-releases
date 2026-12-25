# Beta qualification queue

No release candidate is qualified yet. The coordinator must supply the final
full Node and dependency commits and the common beta version. Commands
below are queue recipes, not evidence that builds or signing ran. No command
here publishes anything or uses production signing keys.

Use Python 3.11+, the repository's stock Rust 1.99.0 toolchain, and the
reviewed releases commit containing these checks. Clear RUSTFLAGS,
CARGO_ENCODED_RUSTFLAGS, CARGO_INCREMENTAL, CARGO_BUILD_INCREMENTAL and every CARGO_PROFILE_RELEASE_*
override before building; the build script refuses them. Use a Cargo home
whose dependencies were fetched through credential-free HTTPS URLs. The
exported source and original binary must remain available for qualification.

## Note-free native candidate build and qualification

The candidate recipes deliberately omit `--note`. Candidate qualification
requires exactly the six BUILD-INFO keys emitted by a note-free build:
component, version, commit, target, build_profile and rustc. It refuses notes
and unknown keys. A proof archive with a note cannot qualify as a candidate;
a note-free rebuild has a different archive hash and needs its own qualification.

Set these variables on each native worker; use fresh output directories:

```sh
RELEASES=/absolute/path/to/reviewed/commons-releases
NODE=/absolute/path/to/commons-node
NODE_SHA=REPLACE_WITH_FINAL_40_HEX_NODE_COMMIT
VERSION=REPLACE_WITH_NODE_BETA_VERSION
OUT=/absolute/path/to/new/output
cd "$RELEASES"
test "$(git -C "$NODE" rev-parse "$NODE_SHA^{commit}")" = "$NODE_SHA"
```

On a darwin arm64 host with the pinned toolchain and dependencies cached,
install Apple's Command Line Tools first (`cc`, `strip`, `otool`, `nm`). The
host must run macOS 26 or later: the build targets macOS 26.0
(`MACOSX_DEPLOYMENT_TARGET`, building.md), and build scripts and the version
checks run binaries built for it. Both hosts need Git, Bash, tar and the usual POSIX shell utilities, with
Python 3.11+ selected as `python3` on PATH:

```sh
TARGET=aarch64-apple-darwin
bash scripts/build-node.sh --src "$NODE" --commit "$NODE_SHA" --out "$OUT" \
  --target "$TARGET" --offline
python3 scripts/check-node-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$NODE_SHA" --target "$TARGET"
```

On a Linux x86_64 worker, setup must already have installed `musl-tools`,
`binutils`, `build-essential`, Python 3.11+, and the Rust target. Setup only:
`rustup target add --toolchain 1.99.0 x86_64-unknown-linux-musl`.
The Node archive also needs a C++
compiler and C++ standard library built for musl, named by
`CXX_x86_64_unknown_linux_musl` and `CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER`
([building.md](building.md)). The release's toolchain is musl-cross-make
built from source (GCC 14.3.0, musl 1.2.5; T320.246), which the AWS builder
installs and names in those variables; a native worker needs the same
toolchain, and the setup line above does not install it.

```sh
TARGET=x86_64-unknown-linux-musl
bash scripts/build-node.sh --src "$NODE" --commit "$NODE_SHA" --out "$OUT" \
  --target "$TARGET" --offline
python3 scripts/check-node-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$NODE_SHA" --target "$TARGET"
```

To measure same-worker reproducibility, repeat the build with identical
inputs into a second new directory, qualify both directories, then compare:

```sh
cmp "$OUT/commons-node-$VERSION-$TARGET.tar.gz" "$SECOND_OUT/commons-node-$VERSION-$TARGET.tar.gz"
```

This compares actual archive bytes. The fixture test proves only that the
archive wrapper can be deterministic; cross-host binary reproducibility
requires two independently built and qualified candidates.

## Coordinator AWS builder queue

The coordinator owns AWS execution. The older cmns-only collector does not prove that a unified Node archive was collected or qualified. Confirm the reviewed builder supports `scripts/build-node.sh`, including the sidecar workspace, musl C++ toolchain and workbook worker, before queueing it. Preserve the exported source and target tree through native qualification. A `--note` proof is not a candidate; a candidate needs a note-free build and its own checks.

Set RELEASES_SHA to the full reviewed tooling commit. Queue through the coordinator only. If the builder returns exit 3, use the exact wait-run continuation it prints and preserve logs.

Queue the verifier gates separately against RELEASES_SHA. The worker needs
Rust 1.99.0 with rustfmt and clippy, Python 3.11+, OpenSSH (`ssh-keygen`),
Git, Bash, `cc`, `strip` and `readelf` (build-essential and binutils on
Ubuntu). Cache the locked Rust dependencies before the offline gates.
Run these exact commands in the releases checkout on that worker:

```sh
cargo +1.99.0 fmt --all -- --check
cargo +1.99.0 clippy --workspace --all-targets --locked --offline -- -D warnings
cargo +1.99.0 test --workspace --all-targets --locked --offline --no-fail-fast
```

For the existing builder's cargo command interface, queue the full suite as:

```sh
python3 "$B" run --task T334.19 --owner t334-coordinator \
  --repo "$RELEASES" --commit "$RELEASES_SHA" \
  --cargo "test --workspace --all-targets --no-fail-fast" \
  --cargo-home /new/verifier/cargo-home --log-dir /new/persistent/verifier-logs \
  --fetch --wait 540
```

The builder adds `--locked --offline`; do not add them to `--cargo`.
The script tests invoke both Python suites, including the real existing
verifier through `CARGO_BIN_EXE_commons-release-verify`. The C fixture on
Linux needs the system static C library (build-essential/libc development
files); it tests ELF/static-link/strip checks and rejects a dynamically linked
C fixture, not a Rust musl build. On macOS the dynamic ELF refusal branches
use synthetic headers and mocked readelf output; native Linux coverage stays pending.
Preserve raw logs and report every failed or ignored test.

On any approved native worker where the verifier is already built:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p test_artifact_checks.py -v
python3 scripts/test-manifest-dry-run.py --verifier "$VERIFY"
```

VERIFY must be a trusted executable built from RELEASES_SHA; no script falls
back to compiling it. All signatures in this exercise use newly generated
disposable TEST keys in a temporary repository; example assets remain local. Native Linux fixture coverage must run on Linux. macOS notarization tests sign C fixtures ad hoc, submit only to a stand-in notarytool and never reach Apple. These checks do not prove a real release was signed or notarized.

## Unified beta

After [PR 13](https://github.com/dhiway/commons-releases/pull/13) lands,
use the published archives for [0.9.57](https://github.com/dhiway/commons-releases/releases/tag/v0.9.57)
to verify both downloads against the signed schema 2 manifest. Confirm that
sequence 8 names the reviewed Node commit and requires a new data directory.
Keep the previous installation intact. Tooling tests use disposable data
and must leave the live channel unchanged.

A real release requires native Node and sidecar smoke tests, the musl workbook workload, macOS Developer ID signing and notarization ([building.md](building.md#signing-and-notarising-the-macos-binaries)), and download verification from the final signed manifest. Record full commits, optimized release flags, artifact hashes, what ran and what remains unproved.
