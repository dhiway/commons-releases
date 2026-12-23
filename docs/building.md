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
On x86-64 Linux it is `x86_64-unknown-linux-musl`. Linux requires a musl C
and C++ toolchain and the Cargo target linker. The offline build needs the
locked dependencies of both workspaces in the local Cargo cache.

The exported source tree contains both workspaces. One archive contains
`cmn`, `cmn-http`, `BUILD-INFO.json` and, on x86-64 Linux, the workbook
worker. The build produces `assets.json` and `SHA256SUMS`. Only run native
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
