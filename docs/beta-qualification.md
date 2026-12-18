# Beta qualification queue

No release candidate is qualified yet. The coordinator must supply the final
full CLI, node and dependency commits and the common beta version. Commands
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
CLI=/absolute/path/to/commons-node   # cmns is its crate crates/cmns
CLI_SHA=REPLACE_WITH_FINAL_40_HEX_CLI_COMMIT
VERSION=REPLACE_WITH_MATCHING_NODE_AND_CLI_BETA_VERSION
OUT=/absolute/path/to/new/output
cd "$RELEASES"
test "$(git -C "$CLI" rev-parse "$CLI_SHA^{commit}")" = "$CLI_SHA"
```

On a darwin arm64 host with the pinned toolchain and dependencies cached,
install Apple's Command Line Tools first (`cc`, `strip`, `otool`, `nm`). The
host must run macOS 26 or later: the build targets macOS 26.0
(`MACOSX_DEPLOYMENT_TARGET`, building.md), and build scripts and the version
checks run binaries built for it. Both hosts need Git, Bash, tar and the usual POSIX shell utilities, with
Python 3.11+ selected as `python3` on PATH:

```sh
TARGET=aarch64-apple-darwin
bash scripts/build-cmns.sh --src "$CLI" --commit "$CLI_SHA" --out "$OUT" \
  --target "$TARGET" --offline
python3 scripts/check-cmns-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$CLI_SHA" --target "$TARGET"
```

On a Linux x86_64 worker, setup must already have installed `musl-tools`,
`binutils`, `build-essential`, Python 3.11+, and the Rust target. Setup only:
`rustup target add --toolchain 1.99.0 x86_64-unknown-linux-musl`.
That is enough for `cmns`. A node archive (`build-node.sh`) also needs a C++
compiler and C++ standard library built for musl, named by
`CXX_x86_64_unknown_linux_musl` and `CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER`
(building.md, "The node archive"). The release's toolchain is musl-cross-make
built from source (GCC 14.3.0, musl 1.2.5; T320.246), which the AWS builder
installs and names in those variables; a native worker needs the same
toolchain, and the setup line above does not install it.

```sh
TARGET=x86_64-unknown-linux-musl
bash scripts/build-cmns.sh --src "$CLI" --commit "$CLI_SHA" --out "$OUT" \
  --target "$TARGET" --offline
python3 scripts/check-cmns-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$CLI_SHA" --target "$TARGET"
```

To measure same-worker reproducibility, repeat the build with identical
inputs into a second new directory, qualify both directories, then compare:

```sh
cmp "$OUT/cmns-$VERSION-$TARGET.tar.gz" "$SECOND_OUT/cmns-$VERSION-$TARGET.tar.gz"
```

This compares actual archive bytes. The fixture test proves only that the
archive wrapper can be deterministic; cross-host binary reproducibility
requires two independently built and qualified candidates.

## Coordinator AWS builder queue

The existing services builder supports the T320.64 Linux release phase.
This recipe intentionally produces a labelled proof, not a candidate:

```sh
B=/absolute/path/to/reviewed/commons-services/deploy/aws/builder/builder.py
RELEASES_SHA=REPLACE_WITH_REVIEWED_40_HEX_RELEASES_COMMIT
python3 "$B" run --task T320.111 --owner t320-111-lane \
  --repo "$CLI" --commit "$CLI_SHA" \
  --release-repo "$RELEASES" --release-commit "$RELEASES_SHA" \
  --release-script scripts/build-cmns.sh --release-target x86_64-unknown-linux-musl \
  --release-note "beta qualification proof; not a release" \
  --cargo-home /new/https-only/cargo-home --log-dir /new/persistent/release-logs \
  --fetch --wait 540
```

Queue through the coordinator only. If exit 3 means still running, use the
exact `wait-run` continuation it prints and preserve logs. The existing
collector returns artifacts but not the exported source and target tree.
Therefore that release run alone does not run `check-cmns-artifacts.py` or
prove candidate qualification. Run the native commands above on an approved
worker retaining OUT; adding a remote post-build qualification hook requires
a separate services change. There is no new pipeline in this repository.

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
python3 "$B" run --task T320.111 --owner t320-111-lane \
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
disposable TEST keys in a temporary repository; all six example asset slots
receive local TEST bytes. This is not a candidate manifest generator or
release signature. It checks partial-download success (`assets-checked 5 of 6`)
and all-absent refusal (`assets-absent`), preserving the verifier's partial
download behavior. Candidate qualification separately requires its complete
local cmns output. Real signing stays outside this qualification queue.

## Paired-node packaging proposal: decision required

Audit: the only packager here is `build-cmns.sh`; it writes one cmns binary
and BUILD-INFO. The manifest's node asset has one archive URL per platform,
so the smallest node design is one archive containing both `cmn` and
`cmn-http` from the same pinned node tree, plus BUILD-INFO. Confirm the
final node's shipped binary names before implementation: the CLI architecture
proposal ultimately removes the legacy cmn command. There is no evidence
that the existing cmns-only builder collector can collect a node archive.

Proposed bounded implementation after approval:

1. Export the final node commit and build only its two selected binaries
   with the existing profile, environment, path-remapping and strip gates.
2. Check both binaries' architecture, static Linux linkage and reported
   versions; pack them together with deterministic metadata and the same
   assets.json/SHA256SUMS format. Keep the two source commits distinct.
3. Use the existing manifest verifier to check the complete local assets,
   version pairing and TEST-key signature. Do not add a parallel verifier.
4. Extend the services collector's narrow allowlist deliberately for node
   outputs and qualify on the native worker. This needs a services review,
   final dependency SHAs, Linux musl proof, and the macOS/notarisation decision.

Steps 1 and 2 now exist as `scripts/build-node.sh` and
`scripts/check-node-artifacts.py` (T320.123; see building.md, "The node
archive"), to the archive contract of the 2026-12-03 cmns node-install design:
`cmn` and `cmn-http` from one commit, plus the workbook worker on x86-64
Linux. Steps 3 and 4, the services collector change and the Linux musl proof
remain open. The macOS notarisation decision is made (owner ruling,
2026-12-03: `cmns`, `cmn` and `cmn-http` are notarised), and
`scripts/notarize-macos.sh` does it (building.md, "Signing and notarising the
macOS binaries"); it has run only as an ad-hoc dry run. No real signing, AWS
launch or publication was done.
