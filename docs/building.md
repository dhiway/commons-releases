# Building the release archives

`scripts/build-cmns.sh` builds `cmns` from one commit of `commons-node`, where
`cmns` is the crate `crates/cmns` (it moved there from `commons-cli` on
2026-12-03), with the release profile. `scripts/build-node.sh` builds the node
archive from the same repository ([below](#the-node-archive)). Both share
their steps through `scripts/release-build-lib.sh` and pack with
`scripts/pack-release.py`. `build-cmns.sh` writes, for each target:

- `cmns-<version>-<target>.tar.gz`, holding `cmns-<version>-<target>/cmns` and
  `BUILD-INFO.json` (version, commit, target, profile, `rustc -V`);
- `SHA256SUMS`, in `sha256sum -c` format;
- `assets.json`, each archive's file name, SHA-256 and size, which is what the
  manifest's `assets` entries need.

It signs nothing. On a Mac, `scripts/notarize-macos.sh` then signs the
binaries with the Developer ID identity, has Apple notarise them and repacks
([below](#signing-and-notarising-the-macos-binaries)). The manifest signer
checks `SHA256SUMS` and signs the manifest ([signing.md](signing.md)).

## What it refuses

- A release profile that is not the optimised one (owner ruling,
  2026-11-20: every release is an optimised build).
  `scripts/check-release-profile.py` parses the exported tree's `Cargo.toml`
  as TOML and refuses a `[profile.release]` that does not set `lto = true`,
  `codegen-units = 1` and `strip = true`; that sets `opt-level` to anything
  but 3, or turns on `debug-assertions` or `overflow-checks`; or that has any
  `[profile.release.package.<name>]` override. It also refuses a
  `profile.release` or `build.incremental` in any Cargo config file cargo would read: `.cargo/config.toml`
  or `.cargo/config` in the tree and each of its parents, and `config.toml`
  or `config` in the Cargo home. The script itself refuses any
  `CARGO_PROFILE_RELEASE_*`, `CARGO_INCREMENTAL`, `CARGO_BUILD_INCREMENTAL`,
  `RUSTFLAGS` or `CARGO_ENCODED_RUSTFLAGS` in the
  environment, and, for the C and C++ that build scripts compile through the
  `cc` crate, any non-empty `CFLAGS` or `CXXFLAGS` in each form `cc` reads
  (plain, `HOST_` or `TARGET_`, `_<target_with_underscores>`,
  `_<target-with-dashes>`; `cc` puts them all after its own `-O` flags),
  `CRATE_CC_NO_DEFAULTS` (which drops `-O`) and `CC_SHELL_ESCAPED_FLAGS`
  (which changes how the script's own flags are split). Only after these checks does it record the build profile, as
  the one string the verifier accepts:
  `release: lto=true, codegen-units=1, strip=true`.
  Explicit `incremental = true` in the release profile is also refused.
- A binary that is not stripped, judged from the binary itself by
  `scripts/check-stripped.sh`: on a Mac (`otool`, `nm`), no `__DWARF`
  segment, no `__debug_*` section, no debug-map (stab) entry and no local
  symbol; on Linux (`readelf`), no `.debug_*` section and no `.symtab`.
- A build in which cargo reports that stripping failed. Cargo reports this
  only as a warning, and the binary check above would also catch it; the
  warning is kept as the clearer message.
- A target that is not native to the host's operating system. The darwin
  targets build on a Mac, and the `linux-musl` targets on Linux.
- A non-empty `--out`.
- A path to remap (`--out`, the Cargo home, the toolchain) that contains
  whitespace or `=`: the `cc` crate splits `CFLAGS` and `CXXFLAGS` on
  whitespace, and clang splits `-fmacro-prefix-map=OLD=NEW` at the first `=`
  where rustc takes the last, so the C and C++ compilers could not be given
  the mapping (below).

It builds the commit's tree from `git archive`, never the working tree, with
`--locked`. It remaps the build paths so that the binary does not embed them:
the exported tree, the target directory (build scripts generate sources
there; cranelift's reach `cmn-http`, and `libduckdb-sys` unpacks DuckDB's C++
sources there), the Cargo home and the toolchain. It
remaps `--out`'s physical path, symbolic links resolved, because cargo
canonicalises a path dependency's location (`cmn-http` reaches
`crates/client` through `../../`), and on a Mac `/tmp` is a link to
`/private/tmp`; the leak check searches for both forms of `--out`.

rustc gets the mapping as `--remap-path-prefix`. The C and C++ compilers that
build scripts run through the `cc` crate get the same pairs as
`-fmacro-prefix-map=OLD=NEW` (GCC 8 or later, Clang 10 or later), as the
whole of `CFLAGS_<target>` and `CXXFLAGS_<target>`, which `cc` reads for the target
whether or not it is the host. `cc` names each source by its absolute path, so
`__FILE__` expands to it, and DuckDB's `ALWAYS_ASSERT`
(`src/include/duckdb/common/assert.hpp`) passes `__FILE__` in every build
type, unlike `D_ASSERT`, which `NDEBUG` removes: at commons-releases
`d5eee3e` the Mac `cmn-http` named the target directory through exactly the two
DuckDB files that use it (`external_file_cache.cpp`,
`row_group_collection.cpp`). Only the macro map is given: debug information
would carry the paths too, but a release has none (`cc` passes no `-g` when
the profile has no debug information, and the binary is checked stripped). `cc`
1.10 maps paths for C only from cargo's unstable `-Ztrim-paths`, so on stable
it has to come from the environment.

On a Mac it builds for macOS 26.0 and later, and the checks hold it there,
for the node and `cmns` alike (owner, 2026-12-18: "macOS 26.0 for the node",
then "cmns can also move to 26.0"). `MACOS_MINIMUM` in
`release-build-lib.sh` holds the value, and the build exports it as
`MACOSX_DEPLOYMENT_TARGET`, replacing whatever the caller set. rustc and the
`cc` crate both read that variable, so the Rust code and the C and C++ that
build scripts compile target one minimum. Without it, rustc 1.99.0 used its
default, 11.0, which is what the binary's `LC_BUILD_VERSION` said, while `cc`
used the SDK's version (`xcrun --show-sdk-version`): DuckDB's objects in the
2026-12-18 trial below were built with `-mmacosx-version-min=27.3`. The
qualification checks (`check-cmns-artifacts.py`, `check-node-artifacts.py`)
read the `minos` of each Mac binary's `LC_BUILD_VERSION`, the field
`otool -l` prints, and refuse anything but `MACOS_MINIMUM` (also defined in
`check-cmns-artifacts.py`; a test keeps the two equal). They read it from the
file, so a Mac archive is checked on any host.

It sets `GIT_CEILING_DIRECTORIES` to `--out`, so a crate's build script that
asks `git rev-parse HEAD` for its commit finds no repository, even when
`--out` lies inside one (such as `dist/` in this repository, which would
otherwise lend the binary this repository's commit), and falls back to the
`SOURCE_COMMIT` file that `git archive` fills through `export-subst`.
On the host's own target it runs `cmns version` and checks that the reported
version matches the archive name.

## Running it

On a Mac, for `aarch64-apple-darwin`; the Mac must run macOS 26 or later,
because build scripts and the version check run binaries built for the 26.0
minimum (above):

```sh
scripts/build-cmns.sh --src ../commons-node --commit <sha> --out dist/cmns-<sha>
```

On an x86_64 Linux host, for `x86_64-unknown-linux-musl`:

```sh
rustup target add x86_64-unknown-linux-musl    # once
sudo apt-get install musl-tools                 # once: ring compiles C with musl-gcc
scripts/build-cmns.sh --src ../commons-node --commit <sha> --out dist/cmns-<sha>
```

Add `--offline` when the host has no network and the Cargo home already holds
every dependency.

The profile check needs Python 3.11 or later, for `tomllib`. On a Mac,
Apple's `/usr/bin/python3` is 3.9: put Homebrew's first on `PATH`. With an
older Python the check refuses to run, and so does the build.

### The darwin toolchain cannot strip without help

Since Rust 1.98, the `aarch64-apple-darwin` toolchain's own `rust-objcopy`
(`lib/rustlib/aarch64-apple-darwin/bin/rust-objcopy`) has linked
`@rpath/libLLVM.dylib` with an rpath that misses `<sysroot>/lib`. It aborts,
and cargo reports only a warning (`stripping debug info with rust-objcopy
failed`) and leaves the binary unstripped. The upstream report is
rust-lang/rust#164063. The fix, rust-lang/rust#164134, is in no released
stable yet. This was seen on 2026-11-26 with 1.99.0 on the primary Mac.

The App's release script has the precedent for the workaround:
`commons-app/scripts/release-macos.sh:121-126` explains it and `:132` sets
`DYLD_FALLBACK_LIBRARY_PATH="$(rustc --print sysroot)/lib"` inside its own
`dx bundle` command. `build-cmns.sh` sets the same variable itself on a Mac,
and fails if the strip warning appears anyway, instead of passing with an
unstripped binary.

Setting the variable in the caller's shell does not work. macOS removes every
`DYLD_*` variable when a protected system binary starts, and the script
starts through `#!/usr/bin/env bash`. A run on 2026-11-26 with the variable
exported by the caller still failed to strip. The script refused the
binary, as designed. To build on the primary Mac:

```sh
R=$HOME/.rustup/toolchains/1.99.0-aarch64-apple-darwin
PATH=$R/bin:$PATH RUSTC=$R/bin/rustc CARGO_BUILD_JOBS=4 \
  scripts/build-cmns.sh --src <commons-node> --commit <sha> --out <dir> --offline
```

Remove the variable from the script when the pinned toolchain carries the
fix.

## On the AWS builder: what it can prove, and what it cannot yet

The owner's ruling is that release assets are built on the AWS builders. The
builder is `commons-services/deploy/aws/builder/builder.py`, read at
`c18b1d3`.

### What has run where (2026-11-26)

On this Mac, for `aarch64-apple-darwin`, with the stock 1.99.0 toolchain:

1. **commons-cli `6e94254`** (main at the time), with
   `DYLD_FALLBACK_LIBRARY_PATH` exported by the caller. The release build
   compiled, cargo printed the strip warning, and the script refused the
   binary (exit 1). The variable had not reached cargo, because of
   `/usr/bin/env` (above). That binary was not stripped, and no archive was
   made.
2. **commons-cli `667ba2b`**, script at `2138e82`, which sets the variable
   itself. The archive was made and the binary was stripped: no `__DWARF`
   segment, no `__debug_*` section, 183 symbols, none of them local. But the
   binary still held 28 standard-library source paths under
   `~/.rustup/toolchains/1.99.0-aarch64-apple-darwin/lib/rustlib/src/`, which
   name the build host's home directory. Script `3bdd58c` therefore remaps the
   toolchain's sysroot as well, and fails if the binary still names `$HOME` or
   `--out`. That first archive was discarded.
3. **commons-cli `667ba2b`, script `3bdd58c`**: the archive
   `cmns-0.1.0-aarch64-apple-darwin.tar.gz` (4,014,811 bytes, SHA-256
   `b452fd8876dee08606f02b39649aee3f55efe45fee04beb90e90efaf25cb6933`).
   The binary is 8,042,672 bytes. It has no strip warning, no `__DWARF`
   segment and no `__debug_*` section, and 183 symbols, none of them local.
   It names neither `$HOME` nor `--out`: the standard library's paths read
   `/rust/lib/rustlib/src/...`. `cmns version` reports 0.1.0, client
   revision `2460a97`. This is the first archive the script has produced
   and kept.

`667ba2b` is the head of a commons-cli work branch. It was
**unreviewed** when these archives were built, so they are proofs of the
script, not releases. Each archive's `BUILD-INFO.json` says so in `note`
(`build-cmns.sh --note`).

On the AWS builder, the proof command below ran twice at `667ba2b` on
2026-11-26. Each time `--cargo-home` named a fresh Cargo home that had fetched
only the `https://` form of the pin.

- The first run's build record says `ran`, with no error, at 10:24 UTC. Its
  logs were in a scratch directory that was cleared before anyone read them.
- The second run (`20261126T161629Z-be785968`, an `m6a.4xlarge`) has its logs
  kept. `cargo build --locked --offline --release -p cmns --bin cmns` exited 0
  after 228 s. The log has 524 `Compiling` lines, no warning and no error,
  and ends `Finished release profile [optimized] target(s) in 3m 48s`. The
  run's record shows the build user had no network: egress refused, no DNS,
  the metadata service refused. The builder was terminated, and `status`
  then listed no builder.

So the release build of `cmns` compiles offline on the builder from the
committed tree, for `x86_64-unknown-linux-gnu`. The run is a build, not a
test, so it has no test counts.

### The prerequisite: an `https://` pin

(Historical: since `cmns` moved into `commons-node`, `commons-node-client` is
a path crate of the same tree, so this pin no longer exists. The rule still
holds for every other git dependency of the tree being built.)

commons-cli `6e94254` pins `commons-node-client` at
`ssh://git@github.com/dhiway/commons-node-client.git`. Both repositories are
public, so access is not the obstacle. The obstacle is how the builder gets
dependencies:

- It never fetches on the instance. Every cargo command runs with
  `--locked --offline` (the builder adds both; passing them yourself is
  refused), in a network namespace that holds only loopback.
- Every dependency comes from a Cargo home built on the caller's machine:
  `--fetch` runs `cargo fetch --locked` there and ships the result.
- It refuses a Cargo home whose `git/db/*/config` names a URL with a user
  part (`check_credential_free`, pattern `://...@`). The cached checkout of
  an `ssh://git@` pin trips that check.

So the tree to build must pin `commons-node-client` at
`https://github.com/dhiway/commons-node-client.git`, as `667ba2b` does. Its
checkout then lands in the shipped Cargo home without credential material,
and the offline build finds it. The builder also needs exactly one Cargo git
database per dependency, and a Mac that has fetched the same repository over
both `ssh://` and `https://` has two. So pass `--cargo-home` with a new, empty
directory, which `--fetch` fills with the `https://` form only.

### The proof run

(Historical: this is the command of the 2026-11-26 run, which built `cmns`
from a `commons-cli` tree. `cmns` now lives in `commons-node`, so the same
run would pass a `commons-node` clone as `--repo`, with no `https://` pin
needed for `commons-node-client`. That form has not been run on the builder.)

With `<the builder's AWS profile>` (the `PROFILE` that builder.py names)
valid (`aws sts get-caller-identity` names `<the builder's IAM identity>`):

```sh
B=<commons-services>/deploy/aws/builder/builder.py
CLI=<a commons-cli worktree whose committed head pins commons-node-client over https://>
LOGS=<a new, empty directory that outlives the session>
HOME_HTTPS=<a new, empty directory>
python3.13 $B run --task <task id> --owner <agent> \
  --repo $CLI --commit $(git -C $CLI rev-parse HEAD) \
  --cargo "build --release -p cmns --bin cmns" \
  --log-dir $LOGS --cargo-home $HOME_HTTPS --fetch --wait 1500
# exit 3 means still running: repeat the `next` command it prints (wait-run)
python3.13 $B status --task <task id>    # must list no builder at the end
```

That proves the release-profile `cmns` builds on the builder from the
committed tree, offline. `$LOGS/cargo-0.log` holds cargo's output and
`$LOGS/manifest.json` the toolchain and isolation record. If it fails, record
the exact command and error.

### What the original cargo-only run did not prove

The 2026-11-26 cargo-only run did not run this script. That run
does not produce the release archive:

1. **No script, no archive.** The cargo-only run did not run `build-cmns.sh`,
   so it made no `.tar.gz`, `SHA256SUMS` or `assets.json`. The `build`
   and `collect` subcommands could bring the bare `cmns` binary back, re-hashed.
2. **No musl in that run.** Cargo-only `--target` was refused, and setup
   installed only extra wasm32 targets. That run built the host target,
   `x86_64-unknown-linux-gnu`: the glibc binary the owner ruled out in
   favour of musl.
3. **No macOS.** Those builders are Linux. `aarch64-apple-darwin`, and
   notarisation of the macOS node binaries, need a macOS host. That host
   could be an EC2 Mac instance or the build Mac on the local network. The
   owner has not ruled which.

The subsequent T320.64 release phase supplied these requirements:

- a `release` phase that runs `scripts/build-cmns.sh --offline` from a
  pinned commit of this repository and collects the files from `--out`;
- `x86_64-unknown-linux-musl` in its release-only allowed toolchain targets,
  and `musl-tools` installed during release setup. Linux arm64 is not covered
  by that builder proof.

Both changes live in commons-services, not in this repository.

### Superseding proof evidence, 2026-11-27

commons-context's `receipts/t320-64.json` records services
`2aa98f06e42b4fb1d10112bd59019285181ed423`, release tools
`b9e955461012e26fb34c25be27cbc70cb0e49727`, and CLI
`667ba2b9ed7e39b4695455d7852067b85c231438`. Release run
`20261126T202006Z-f8d35975` returned a 4,857,514-byte
`cmns-0.1.0-x86_64-unknown-linux-musl.tar.gz` with matching checksums and
metadata. The reviewer checked no debug sections, symbol table or ELF
interpreter. Run `20261127T032306Z-9607007b` executed that unchanged binary
on Linux and read its version and help; the wrapper intentionally exited 3
to avoid collection. Neither run qualifies a new beta or paired node set.

T320.68 (`receipts/t320-68.json`) subsequently proved the protected CI dev
signing workflow at `041864d`. Its placeholder assets were not downloaded
or verified. Stable hardware signing remains unproved.

## Candidate qualification

Run the following on each artifact's native host after `build-cmns.sh`:

```sh
python3 scripts/check-cmns-artifacts.py --out "$OUT" --version "$VERSION" \
  --commit "$CLI_SHA" --target "$TARGET"
```

The check requires the exported `src/Cargo.toml` and original
`target/<target>/release/cmns` in `OUT`. It checks the archive's exact regular
members, modes, ownership, fixed gzip metadata, consistent entry timestamps,
BUILD-INFO component/version/commit/platform/profile, assets.json and
SHA256SUMS against actual bytes, binary identity, architecture, stripping,
and the binary's reported version. On Linux it also refuses an interpreter
or a needed shared library. Run it only on trusted builder output: it runs
the binary. The metadata records build provenance; this does not prove an
embedded CLI commit or that two independent builds have identical bytes.

Cheap regressions compile one tiny C fixture, never Rust:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p test_artifact_checks.py -v
python3 scripts/test-manifest-dry-run.py --verifier "$VERIFY"
```

The second command requires an already built verifier. It copies the signing
script into a temporary repository, generates disposable TEST keys, uses
local placeholder bytes for every asset in the beta example, and checks
rotation, gap rejection, tampered manifests/assets, partial-download success
with the checked count, all-absent refusal, sequence
and version pairing using the existing verifier. It removes its temporary
keys and manifest on exit. It proves verifier behavior, not a signed beta
candidate. It never uses the repository's public keys or production keys.

Exact build/qualification queue recipes and the paired-node packaging
proposal are in [beta-qualification.md](beta-qualification.md).

## The node archive

`scripts/build-node.sh` takes the arguments of `build-cmns.sh` (`--src` a
`commons-node` clone, `--commit`, `--out`, `--target`, `--offline`,
`--note`) and applies every check above to both of the repository's
workspaces and to every binary. From one exported commit it builds `cmn` in
the root workspace (`-p commons-node-cli --bin cmn`) and `cmn-http` and
`commons-workbook-worker` in `sidecar/` (`-p cmn-http`, default features,
which include `linux-workbook`), and writes `commons-node-<version>-<target>.tar.gz`,
`SHA256SUMS` and `assets.json`. The archive is the contract of the
2026-12-03 cmns node-install design note in commons-context:

```
commons-node-<version>-<target>/BUILD-INFO.json        0644
commons-node-<version>-<target>/cmn                    0755
commons-node-<version>-<target>/cmn-http               0755
commons-node-<version>-<target>/commons-workbook-runtime/commons-workbook-worker
                                                       0755, x86_64-unknown-linux-* only
```

Regular files only, with no directory or link entry; ownership, dates and
gzip metadata as in the `cmns` archive. `BUILD-INFO.json` has the `cmns`
archive's keys with `component` `node`. The worker is a second binary of the
`cmn-http` package, built by the same cargo command; on any other target its
`main` only exits 1, and `cmn-http` looks for it only on x86-64 Linux
(`commons-node/scripts/package-sidecar.sh`, `docs/native-capabilities.md`),
so only that archive carries it. `commons-node`'s own self-hosting guide
installs it 0555 as root; the archive uses 0755 like the other binaries.

Since commons-node `59e81de`, `cmn-http` compiles DuckDB, which is C++, by
default (`libduckdb-sys` with its `bundled` feature, through
`commons-capabilities`). On a Mac, Xcode's command-line tools are enough. On
Linux the musl target needs a C++ compiler and a C++ standard library built
for musl, and Ubuntu's `musl-tools` has neither, so for the node archive the
script requires, besides `musl-gcc`:

- `CXX_<target>` (for example `CXX_x86_64_unknown_linux_musl`) naming the
  C++ compiler, or else `<arch>-linux-musl-g++` on `PATH`, the name the `cc`
  crate itself looks for;
- `CARGO_TARGET_<TARGET>_LINKER` (for example
  `CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER`) naming that toolchain's
  driver. `cc` asks rustc to link `stdc++` by name only, so rustc's default
  linker would look in the host's libraries, which are built for glibc.

It refuses with a plain message when either is missing, before cargo runs.
The script reads only these forms: `CC_<target>` and `CXX_<target>` with the
target's dashes as underscores, and `CARGO_TARGET_<TARGET>_LINKER`. It does
not look at `CC`, `CXX`, `TARGET_CXX` or the dashed-target forms, which the
`cc` crate also reads, so name the toolchain in the forms above.
The release's toolchain is chosen (T320.246): musl-cross-make built from
source (GCC 14.3.0, musl 1.2.5), which the AWS builder installs and names in
`CC_x86_64_unknown_linux_musl`, `CXX_x86_64_unknown_linux_musl`,
`AR_x86_64_unknown_linux_musl` and
`CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER`. One Linux node archive has
been built with it, at an earlier commit of this repository (below).
`build-cmns.sh` needs neither: `cmns` compiles no C++.

The script also refuses a tree whose two workspaces have different versions,
and one whose `crates/cli/SOURCE_COMMIT` and `sidecar/cmn-http/SOURCE_COMMIT`
do not hold the commit after `git archive`: those files are where the two
binaries read the commit they report. On the host's own target it requires
`cmn --version` to print `cmn <version> (<commit>)` and `cmn-http --version`
`cmn-http <version> (<commit>)`.

```sh
scripts/build-node.sh --src ../commons-node --commit <sha> --out dist/node-<sha>
python3 scripts/check-node-artifacts.py --out dist/node-<sha> --version <version> \
  --commit <sha> --target aarch64-apple-darwin
```

`check-node-artifacts.py` checks the exact members, their types, modes and
ownership, `BUILD-INFO.json` (a `note` only with `--allow-note`, for a
proof), `assets.json` and `SHA256SUMS` against the bytes, and that each
archived binary is the one in `target/`.

For a Linux musl archive it also refuses a `cmn-http` whose `PT_GNU_STACK`
program header has a memsz below 8 MiB (8,388,608). musl gives a thread
created without its own stack size 128 KiB, raised to that memsz when it is
larger (to at most 8 MiB; musl 1.2.5, `__init_tls.c`). DuckDB on such a
thread crashed at expression depth 100 on musl's default (T320.246's probe),
so `cmn-http` links with `-Wl,-z,stack-size=8388608` on musl targets
(commons-node, T320.248). The check reads the program headers from the file,
so it runs on any host. Only `cmn-http` is checked: `cmn` and the workbook
worker carry no DuckDB. The one musl archive built so far (commons-node
`59e81de`, below) has memsz 0 and is refused; a beta is built from a
commons-node head that has the fix.

On the target's own host it also
checks stripping, static Linux linkage and the two `--version` lines; on
another host it reads the binaries' headers and says which checks did not
run.

### What is known about each target (2026-12-03)

- **Release profiles.** Both workspaces of commons-node `b339d1d` set
  `lto = true`, `codegen-units = 1` and `strip = true` with nothing that
  weakens them; the script refuses the build otherwise.
- **`x86_64-unknown-linux-musl`: built once, not fully proved.** On
  2026-12-18 (T320.241, commons-releases `d5eee3e`, commons-node `59e81de`)
  the AWS builder built the root workspace and then stopped in
  `libduckdb-sys` 1.20000.1's build script: `failed to find tool
  "x86_64-linux-musl-g++"`. The script now refuses that case before
  building (above). T320.246 then gave the builder musl-cross-make built from
  source: commit `33ed1915d66485ac9a5efd5995410bca6cd8ff26`, GCC 14.3.0,
  binutils 2.44, musl 1.2.5, toolchain archive SHA-256
  `0dae75fc7edba4494e4d790a8cc58fe4f06730abb8408f3a36aede6fd4e4af86`
  (builder head `e50acdc`, under review and not pushed when this was
  written). One AWS release run of `build-node.sh` for this target, with
  commons-releases `06ff8a0263870640d9161d73efc4896087a39e7b` and commons-node
  `59e81de0adabbeabf0c0bb53ba74e6d3dffda5c2`, exited 0 and produced
  `commons-node-0.9.55-x86_64-unknown-linux-musl.tar.gz`, 94,989,512 bytes,
  SHA-256 `11251f412a1f19c52152ad3d8d6229330cdee9f50e94593fe5549903280efa5c`.
  In it `cmn`, `cmn-http` and the workbook worker are static-pie with no
  `INTERP`, no `NEEDED`, no symbol table, no debug sections and no build
  paths. Its `cmn-http` has a `PT_GNU_STACK` memsz of 0, so the stack check
  (above) refuses that archive. Not proved: that DuckDB runs inside that musl `cmn-http` (only a
  separate probe ran), and a Linux build at `ea5e7b7` or any later commit of
  this repository (none has run). Besides DuckDB, the sidecar's default
  graph for that target compiles C through `cc` in `ring`, `secp256k1-sys`
  and bundled SQLite (`libsqlite3-sys`, through `commons-capabilities`'s
  `rusqlite`), and adds `wasmtime` 50.0.3, `landlock` 0.4.7 and
  `seccompiler` 0.5.0; `cmn` has `ring` and `secp256k1-sys`. None of those
  crates' sources has a musl-specific branch. Before that run, the only musl
  build was `cmns`'s (T320.64). `cmn-http`'s workbook worker uses Landlock
  and seccomp at run time, which the host must permit.

### First build, 2026-12-03 (T320.123)

On the primary Mac, with the stock 1.99.0 toolchain, `CARGO_BUILD_JOBS=4`,
`--offline`, `--note` (a trial, not a release), commons-node `b339d1d`:

- Script `ef05526` built both workspaces and then refused `cmn-http`: it
  still named `--out`, through cranelift's generated sources under
  `target/` and through `/private/tmp/...` for the sidecar's `../../crates/client`
  path dependency (`--out` was given as `/tmp/...`). `cmn` and the worker
  named neither. Script `aa17288` remaps both (above).
- Script `aa17288`: exit 0 after 58 min 27 s at a load of about 130-230 from
  other work (the root workspace finished in 27 min 53 s, the sidecar in
  30 min 14 s), with no strip warning. `cmn --version` printed
  `cmn 0.9.49 (b339d1d73533b142b212da43edb604091a79934f)` and `cmn-http
  --version` the same with `cmn-http`. The archive
  `commons-node-0.9.49-aarch64-apple-darwin.tar.gz` is 35,118,769 bytes,
  SHA-256 `0e1cc0bda75885dfe00a05d2d325ae641ee807df529d32f575c296ee790bd36c`,
  holding `BUILD-INFO.json` (336 bytes), `cmn` (36,201,056) and `cmn-http`
  (37,565,632). `check-node-artifacts.py --allow-note` qualified it; without
  `--allow-note` it refused the note, as it must.

Nothing was signed or published, and the archive was not kept as a release.

### DuckDB's C++ and the path mapping, 2026-12-18 (T320.245)

With commons-node `59e81de` the script at `d5eee3e` built both workspaces
and then refused `cmn-http`. Two strings still named `--out`:
`.../target/aarch64-apple-darwin/duckdb-sources/<hash>/duckdb/src/storage/external_file_cache/external_file_cache.cpp`
and `.../storage/table/row_group_collection.cpp`. They come from DuckDB's
`ALWAYS_ASSERT`, which passes `__FILE__` in every build type (`D_ASSERT` is
compiled out by `NDEBUG`; those two files are the only ones whose
`ALWAYS_ASSERT` reaches the binary). The release builds no debug information, so
`-fmacro-prefix-map`, which rewrites `__FILE__` and `__builtin_FILE()`, is
the whole of what the C and C++ compilers need (above).

On the primary Mac, same toolchain and settings as the first build, `--note`
for a trial:

- Script `b2c364b`, commons-node `59e81de`: exit 0 after 50 min 37 s at a
  load of about 12-62 from other work (root workspace 14 min 8 s, sidecar
  36 min 12 s), no strip warning; `check-stripped` passed for both binaries.
  `cmn --version` printed `cmn 0.9.55 (59e81de0adabbeabf0c0bb53ba74e6d3dffda5c2)`
  and `cmn-http --version` the same with `cmn-http`. The archive
  `commons-node-0.9.55-aarch64-apple-darwin.tar.gz` is 65,277,858 bytes,
  SHA-256 `475954c7e8fc3ac79b68acf160364daa681bbac592d2c09519d447c224fbb5b9`,
  holding `cmn` (36,631,232 bytes) and `cmn-http` (107,918,736); DuckDB
  accounts for most of the growth from 0.9.49's 35 MB. `cmn-http` now names
  the two DuckDB files as `/build/target/aarch64-apple-darwin/duckdb-sources/...`.
  `check-node-artifacts.py --allow-note` qualified it; without `--allow-note`
  it refused the note.
- Against `d5eee3e`'s build of the same commit, `cmn` is the same size and
  differs only in its `LC_UUID` and code signature.
- `build-cmns.sh` at `b2c364b` and at `d5eee3e`, same commit, two new
  directories: both exit 0, stripped, 10,558,720-byte `cmns`, differing only
  in `LC_UUID` and code signature (the archive hashes differ for that
  reason). `check-cmns-artifacts.py --allow-note` qualified the new one.

All of those binaries say `minos 11.0` (SDK 27.3), and their C and C++
objects (`ring`, DuckDB) were compiled for 27.3. With the macOS 26.0 minimum
(script `c3bb532`, same commit, new directories):

- `cmns`: exit 0 after 9 min 4 s, stripped, `minos 26.0`, 10,552,128 bytes;
  `ring`'s objects `minos 26.0`. The archive (5,163,176 bytes, SHA-256
  `744846c32881f1ad2e5b3cf10979cd7e3bf4bce62a0c64c45caf1886423ee638`)
  qualified with `--allow-note`; the check now refuses the earlier `cmns`
  build: `cmns has macOS minimum (minos) 11.0, expected 26.0`.
- The node: exit 0 (root workspace 16 min 25 s, sidecar 40 min 45 s, at a
  load of about 12-107 from other work), no strip warning, both binaries
  stripped and `minos 26.0` (`cmn` 36,585,616 bytes, `cmn-http`
  107,867,552), every DuckDB object `minos 26.0`. The two DuckDB paths still
  read `/build/target/...`, and neither binary names `--out` or `$HOME`.
  The archive is 65,272,220 bytes, SHA-256
  `1d1094efe582bee4a53b0c647fb3abf55bd1651ea07ccd5da1522cb9eb79111f`;
  `check-node-artifacts.py --allow-note` qualified it and refuses the
  earlier node build (`cmn has macOS minimum (minos) 11.0`).

`x86_64-unknown-linux-musl` was built once, at `06ff8a0`, and is not fully
proved (above).

## Signing and notarising the macOS binaries

Owner ruling, 2026-12-03: all three macOS binaries, `cmns`, `cmn` and
`cmn-http`, are notarised. `scripts/notarize-macos.sh` does it, as a step
after the build: signing changes a binary's bytes, so every hash is taken
after it, and the build scripts, which pack inside the build, sign nothing.
It takes the `--out` folder of `build-cmns.sh` or `build-node.sh` for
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
(on the `cmns` and `node` components, [manifest.md](manifest.md)) is set to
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
`allow-unsigned-executable-memory` and nothing else, and `cmn` and `cmns`
(which do not link wasmtime) with no entitlement; `cmn --version` and
`cmn --help` run under the hardened runtime. Not proved: that no other path
of `cmn` or `cmns` needs an entitlement, and the same under a Developer ID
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

scripts/build-cmns.sh --src ../commons-node --commit <sha> --out dist/cmns-<sha>
scripts/notarize-macos.sh --out dist/cmns-<sha> --component cmns \
  --identity "Developer ID Application: <name> (<team id>)" \
  --team-id <team id> --keychain-profile <profile>
python3 scripts/check-cmns-artifacts.py --out dist/cmns-<sha> --version <version> \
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
