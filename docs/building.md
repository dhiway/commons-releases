# Building the Node distribution

Build on the target operating system with the pinned Rust toolchain. Use a
clean shell with no Cargo profile or compiler flag overrides. Select one
committed Node revision and a fresh output directory.

```sh
commit=$(git -C "$NODE" rev-parse HEAD)
scripts/build-node.sh --src "$NODE" --commit "$commit" --out "$OUT" --offline
scripts/check-node-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$commit" --target "$TARGET"
```

Set `NODE` to the Node checkout, `VERSION` to its workspace version, `OUT` to
the desired output path and `TARGET` to the host release triple. On Apple
Silicon the target is `aarch64-apple-darwin` with minimum macOS 26.0.
For the upcoming Ubuntu 24.04 x86-64 package use `x86_64-unknown-linux-gnu`,
the default on that host. Use the system C and C++ toolchain and binutils.
Keep `--target x86_64-unknown-linux-musl` explicit when reproducing an older
static archive with its own musl C and C++ toolchain and Cargo linker. The offline build needs the
locked dependencies of both workspaces in the local Cargo cache.

The exported source tree contains both workspaces. One archive contains
`cmn`, `cmn-http`, `BUILD-INFO.json` and, on x86-64 Linux, the workbook
worker. The Ubuntu archive also includes `commons-reader-runtime/`. The build
enables `native-readers` and runs the exported Node packager with
`--with-sqlite`. It stages a read-only helper, the pinned DuckDB Excel and
SQLite extensions, the licenses and the SDK and package inventories.
No extension installation or download is needed on the user's machine.
The build produces `assets.json` and `SHA256SUMS`. Only run native
checks on trusted build output. Keep the exported tree and target folder
until qualification finishes.

## What it refuses

Both workspaces must share one version and use the optimized release
profile with LTO, one codegen unit and stripping. The builder checks
source provenance, compiler flags, profile overrides, host paths, the
strip warning and the binary itself. The native checker verifies archive
membership, checksums, executable headers, version and commit, including
the revision reported by `cmn version --json`. On musl it checks the
sidecar thread stack size. Cross-host checks omit executable checks.

Use `--note` on the build and `--allow-note` on the checker for an internal
proof. Unsigned fixture checks provide no signing or notarization evidence.
For a notarized macOS release, supply the expected `--team-id` to require
the notarization record and matching signatures. See [manifest
signing](signing.md) for the separate channel operation.

## Build environment and qualification

Use Python 3.11 or later, Git, Cargo and the target toolchain. On this Mac use stock Rust 1.99.0 for both cargo and rustc, put that toolchain first on PATH and set CARGO_BUILD_JOBS=4. The build exports its chosen commit without writing the source checkout, refuses caller compiler/profile overrides and uses an output-local target directory. Do not use the huacnlee cargo fork, which ignores target directories. Check disk space before building.

Both Rust and generated C/C++ sources are path-remapped, including sources under the target directory. Paths to remap cannot contain whitespace or `=`. The musl C++ toolchain is musl-cross-make (GCC 14.3.0, musl 1.2.5), selected through CC_, CXX_, AR_ and CARGO_TARGET_<TARGET>_LINKER. A musl cmn-http must link with `-z stack-size=8388608`; the checker refuses a missing or smaller PT_GNU_STACK. Prior build evidence does not prove the upcoming unified binary's DuckDB workload; execute that workload during release qualification.

The Mac host must run macOS 26 or later. The builder sets MACOSX_DEPLOYMENT_TARGET=26.0 and the checker reads each binary's LC_BUILD_VERSION. It sets DYLD_FALLBACK_LIBRARY_PATH to the sysroot lib directory for Rust 1.99's rust-objcopy and rust-lld. Protected system wrappers such as perl and lockf clear DYLD variables; when using them, set the variable inside the wrapped command with env. A cargo success exit does not prove stripping: the builder refuses strip warnings and checks the artifact.

The artifact checker validates exact members and order, regular files, modes, owners, timestamps, gzip and PAX metadata, BUILD-INFO fields, source profiles, assets.json and SHA256SUMS, and equality with target output. Native checks run stripping, target-specific linkage and both executable versions, plus the CLI's JSON revision. Cross-host checks read headers and stack sizes but explicitly report executable checks NOT RUN. Keep native gate evidence separate from archive-only qualification.

### Checking an AWS Linux build

Use the release run's trusted `manifest.json` from the builder evidence store.
Obtain it independently of any distribution files. Verify the expected run,
source and release tooling commits before running the checker. The manifest is
an input to verification and carries no signature of its own. Keep the original
`assets.json`, `SHA256SUMS` and archive together in an empty output directory.
Export the same Node revision into its `src/` directory for the profile checks.

```sh
mkdir "$OUT/src"
git -C "$NODE" archive "$commit" | tar -x -C "$OUT/src"
python3 scripts/check-node-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$commit" --target x86_64-unknown-linux-gnu --builder-manifest "$RUN/manifest.json"
```

The checker matches the archive and each executable to the hashes captured by
the builder. Any local build outputs present must also match. Run this on
x86-64 Linux to qualify linkage, stripping and versions, and retain stdout.

For Ubuntu, verify the SDK inventory and decoded extension hashes against the
same exported source. Check all four executable files for the system loader,
allowed shared libraries and absence of embedded search paths. Before release,
install the archive on Ubuntu 24.04 with systemd PrivateTmp enabled. Confirm
library resolution and offline workbook, SQLite and Parquet imports, then
exercise update, rollback and uninstall. Retain evidence of which version and
which reader files were active after each switch.

## Signing and notarising the macOS binaries

Owner ruling, 2026-12-03: the macOS binaries `cmn` and `cmn-http`, are notarised. `scripts/notarize-macos.sh` does it, as a step
after the build: signing changes a binary's bytes, so every hash is taken
after it, and the build scripts, which pack inside the build, sign nothing.
It takes the `--out` folder of `build-node.sh` for
`aarch64-apple-darwin` as the build left it, and:

1. refuses a host that is not a Mac, any other target, a folder that already
   holds `NOTARIZATION.json`, and output that the artifact check does not
   qualify (a missing or unexpected member or binary, an archive whose
   binaries are not those in `target/`, and for a release a `BUILD-INFO.json`
   note);
2. signs a copy of each binary, in a staging folder `notarize.XXXXXX` inside
   `--out` that it removes when it ends, with
   `codesign --force --options runtime --timestamp --identifier network.commons.<name> --sign <identity>`,
   with `scripts/entitlements/cmn-http.plist` for `cmn-http` only;
3. verifies each signature strictly, and refuses one without the hardened
   runtime, an ad-hoc one, and one that is not a Developer ID Application
   signature of the team given as `--team-id` with a secure timestamp;
4. zips them with `ditto`, runs `xcrun notarytool submit <zip>
   --keychain-profile <profile> --wait`, keeps notarytool's answer
   (`notarytool-submit-<time>.json`) and Apple's log (`notarytool log`,
   `notarytool-log-<id>.json`) in `--out`, and refuses any status but
   `Accepted` and a log whose ticket does not list each binary's
   code-directory hash. Until this step passes, the build's archive,
   `target/`, `SHA256SUMS` and `assets.json` are as the build left them;
   only the staging folder, notarytool's answer and Apple's log have been
   written in `--out`;
5. repacks the archive from the signed copies with `pack-release.py repack`
   (the same members, order, modes, owners and date; repacking unchanged
   binaries gives the same bytes; the new archive replaces the old only once
   it is completely written), then puts the signed binaries in
   `target/<target>/release/`, rewrites `SHA256SUMS` and `assets.json`, and
   writes `NOTARIZATION.json`. A failed repack leaves `target/` unsigned, so
   a re-run works;
6. runs the artifact check again, which now checks the signatures as well.

A bare Mach-O binary cannot be stapled, so nothing is stapled: when a
downloaded binary first runs, Gatekeeper asks Apple online for its ticket.
`NOTARIZATION.json` records `notarized`, the archive and its SHA-256, the
submission id and status, the team, Apple's log file and each binary's
code-directory hash and SHA-256. The manifest's optional `notarized` field
(on the `node` component, [manifest.md](manifest.md)) is set to
`true` only from a `NOTARIZATION.json` that says `"notarized": true` for the
archive the manifest lists; `assets.json` and `BUILD-INFO.json` keep their
shapes.

### The entitlement `cmn-http` needs

`cmn-http` runs capability guests with wasmtime, which compiles each into
anonymous memory and then makes it executable, without `MAP_JIT`. Under the
hardened runtime macOS kills the process the first time it runs such a page.
Run on 2026-12-03 with copies of T320.123's `cmn-http` 0.9.49, signed ad hoc
(`codesign --force -o runtime -s -`), with `cmn-http dev check` on two
capability releases (the sidecar's `tests/fixtures/planner/release`, whose
hooks the checker only loads, and `commons-capabilities`'
`releases/opensanctions/2.0.0`, whose `view`, `search` and `mcp` hooks it
runs on the sample):

| Signature | planner (loaded) | opensanctions (run) |
|---|---|---|
| the linker's ad-hoc signature, no hardened runtime | passes | passes |
| hardened runtime, no entitlement | passes | exit 137, three runs |
| hardened runtime, `com.apple.security.cs.allow-jit` | passes | exit 137 |
| hardened runtime, `com.apple.security.cs.allow-unsigned-executable-memory` | passes | passes |

The crash report of each exit 137 reads `SIGKILL (Code Signature Invalid)`,
termination namespace `CODESIGNING`, indicator `Invalid Page`, at an address
in an anonymous `r-x` region. So `cmn-http` is signed with
`allow-unsigned-executable-memory` and nothing else, and `cmn`
(which do not link wasmtime) with no entitlement; `cmn --version` and
`cmn --help` run under the hardened runtime. Not proved: that no other path
of `cmn` needs an entitlement, and the same under a Developer ID
signature, which the first real run should repeat with
`cmn-http dev check` on the opensanctions release.

### Once: the identity and the notary credentials

The Developer ID Application identity must be in the login keychain:
`security find-identity -v -p codesigning` lists it as
`Developer ID Application: <name> (<team id>)`. The owner stores the notary
credentials once, in the keychain, under a profile name; nothing here reads,
stores or asks for them:

```sh
xcrun notarytool store-credentials <profile> --apple-id <Apple ID> \
  --team-id <team id> --password <app-specific password>
```

The password is an app-specific password from the Apple ID's account page.
Leave out `--password` and notarytool asks for it instead, which keeps it out
of the shell's history.

### Each release

```sh
scripts/build-node.sh --src ../commons-node --commit <sha> --out dist/node-<sha>
scripts/notarize-macos.sh --out dist/node-<sha> --component node \
  --identity "Developer ID Application: <name> (<team id>)" \
  --team-id <team id> --keychain-profile <profile>
python3 scripts/check-node-artifacts.py --out dist/node-<sha> --version <version> \
  --commit <sha> --target aarch64-apple-darwin --team-id <team id>

```

`--identity` also takes the identity's SHA-1 from `security find-identity`;
`--team-id` is the ten characters in its parentheses, and the script refuses a
signature of any other team.
`notarytool submit --wait` usually returns within minutes. The check, given
`--team-id`, verifies each signature strictly, the hardened runtime, the
identifier, the entitlements, the Developer ID authority, the team and the
secure timestamp, and that each binary is the one `NOTARIZATION.json`
records; given `--team-id`, it refuses output with no `NOTARIZATION.json`
saying `"notarized": true`; it says it did
not check Apple's ticket, which only Gatekeeper's online check can. A run
that stops between the repack and copying the signed binaries into `target/`
(the machine stops) leaves the archive signed and `target/` not; the check
then refuses the folder, so build again.

### The dry run

`--dry-run` signs ad hoc, without a timestamp, and submits to a stand-in
notarytool named by `NOTARIZE_TEST_NOTARYTOOL`; release mode refuses that
variable. A dry run's `BUILD-INFO.json` gets a note saying so, so the
artifact check refuses it without `--allow-note`, and its
`NOTARIZATION.json` says `"notarized": false`. `scripts/test_notarize_macos.py`
runs it with a stand-in that reads each binary's code-directory hash from the
zip, and checks the refusals, the repack and the signature checks.

Run on 2026-12-03 on a copy of T320.123's node output (0.9.49): the dry run
qualified the archive before signing (SHA-256 `0e1cc0bd...`, 35,118,769
bytes), signed, repacked and qualified it again (SHA-256 `0bdaebad...`,
34,690,730 bytes: codesign's 16 KiB page hashes replace the linker's 4 KiB
ones), and `cmn-http` taken from the repacked archive ran the opensanctions
guest. Only a real run proves the rest: that Apple accepts the submission,
that its log lists the code-directory hashes as the script reads them, and
that a downloaded binary passes Gatekeeper.
