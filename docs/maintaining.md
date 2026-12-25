# Maintaining commons-releases

For people who build, sign and publish Commons releases. To install Commons, read the [README](../README.md).

This repository is where Commons publishes its downloadable builds: the node
(`cmn`, with `cmn-http`), the unified command-line tool and daemon `cmn`, and the App. It holds no
product source code. It holds release tooling and, per channel, a signed
manifest that says which builds exist and how to check them; the builds
themselves are release assets.

Clients (`cmn update`, later the App) fetch a channel's manifest, verify it
with the public keys they carry, and only then download anything. The
verifier in `verifier/` is the code that does that check; any client calls it,
and it never uses the network.

## Layout

| Path | What it is |
|---|---|
| `<channel>/manifest.json` | The channel's manifest, schema 2 ([manifest.md](manifest.md)). |
| `<channel>/manifest.json.sig` | Its detached OpenSSH signature ([signing.md](signing.md)). |
| `keys/<channel>-<n>.pub` | The public keys clients trust for a channel ([keys/README.md](../keys/README.md)). |
| `examples/` | One example manifest per channel (`dev`, `beta`, `stable`); not live, never signed. |
| `schema/manifest.schema.json` | The manifest's JSON Schema. |
| `verifier/` | `commons-release-verify`: the offline verifier, a Rust library and command. |
| `scripts/build-node.sh` | The release build of node archives: `cmn`, `cmn-http` and, on x86-64 Linux, the workbook worker ([building.md](building.md)). |
| `scripts/release-build-lib.sh`, `scripts/pack-release.py` | The build and packing steps the Node build script uses; `pack-release.py repack` also repacks after signing. |
| `scripts/notarize-macos.sh` | Signs a macOS build's binaries with the Developer ID identity and the hardened runtime, has Apple notarise them, and repacks ([building.md](building.md#signing-and-notarising-the-macos-binaries)). |
| `scripts/entitlements/cmn-http.plist` | `cmn-http`'s one entitlement under the hardened runtime, which wasmtime needs. |
| `scripts/check-release-profile.py`, `scripts/check-stripped.sh` | The release-profile and stripped-binary checks `build-node.sh` runs. |
| `scripts/check-node-artifacts.py` | The same for a node archive: exact members, file types and modes, build information, and on the native host `cmn --version` and `cmn-http --version`. The check verifies the signatures of a signed macOS output. |
| `scripts/test_artifact_checks.py`, `scripts/test_node_artifact_checks.py`, `scripts/test_notarize_macos.py`, `scripts/test-manifest-dry-run.py` | Cheap artifact and signing regressions (ad hoc, with a stand-in notarytool) and an offline manifest exercise with temporary TEST keys. |
| `scripts/sign-manifest.sh` | Signs a channel's manifest and verifies the result. |

[Node 0.9.57](https://github.com/dhiway/commons-releases/releases/tag/v0.9.57)
is available as one archive per platform. Until [PR 13](https://github.com/dhiway/commons-releases/pull/13)
is signed and merged, the live channel stays at sequence 7. The proposed
schema 2 manifest uses sequence 8 and expires on 23 January 2027 at 14:00 UTC. Verify the published
[manifest](../beta/manifest.json) and signature before announcing the channel.
Sequence 7 distributes 0.9.55 and expires on 15 January 2027 at 05:30 UTC.
The new verifier rejects that schema 1 manifest. Publish a higher signed
sequence before the active manifest expires.

## Channel policy

- **`dev`**: builds for testing, never announced to users.
- **`beta`**: every public release is a `beta` until everything is released.
- **`stable`**: does not exist before then.

Every release on every channel is built with the optimised release profile
(`lto`, one codegen unit, stripped); the manifest records it in each set's
`build_profile`, and the verifier rejects a set whose profile is not exactly
the one `scripts/build-node.sh` records after checking the whole profile.
Archives use deterministic metadata; binary reproducibility across hosts is
not yet proved. Linux assets are built on the AWS builders. The owner signs
stable manifests with a hardware key; dev and beta have an approval-gated CI
signing workflow. Building the macOS
assets needs a macOS host, which the Linux builders are not. The macOS
binaries (`cmn`, `cmn-http`) are signed with the Developer ID
identity, with the hardened runtime, and notarised by Apple
(owner ruling, 2026-12-03); `scripts/notarize-macos.sh` does it once the
owner has stored the notary credentials in the keychain:

```sh
xcrun notarytool store-credentials <profile> --apple-id <Apple ID> \
  --team-id <team id> --password <app-specific password>
scripts/notarize-macos.sh --out <build-node.sh --out> --component node \
  --identity "Developer ID Application: <name> (<team id>)" \
  --team-id <team id> --keychain-profile <profile>
```

The three macOS binaries of every release from 0.9.49 to 0.9.55 were signed and notarised this way.

Releases 0.9.49 through 0.9.55 used four archives per release.
Starting with 0.9.57, the CLI and daemon share one binary. Build both
platform archives from the same Node commit and record it in the release
notes. See [building.md](building.md).

## The set rule

A schema 2 manifest lists sets with the required `node` component and optional App. The Node version and commit identify both CLI and daemon. There is no standalone CLI component or old-schema compatibility. A format-changing release requires a new data directory. See [manifest.md](manifest.md).

## The signing rule

- `stable` is signed by the owner, on the owner's machine, with an Ed25519 key
  held on a hardware token.
- `dev` and `beta` may be signed by CI, in a protected environment that holds
  the key.
- Nothing is ever signed on a build machine. The builders produce archives and
  `SHA256SUMS`; the signer checks them and signs the manifest that lists them.
- Each channel has two key slots, the key in use and the next one, so a key can
  be rotated or replaced without stranding clients.

The exact commands are in [signing.md](signing.md).

## Verifying a manifest

For the 0.9.57 beta, run this from the repository root after the signed
sequence 8 manifest lands. Put the downloaded archives in `~/Downloads/commons`.
If you have already accepted a higher sequence, use that number instead.

```sh
cargo run --release -p commons-release-verify -- \
  --manifest beta/manifest.json --key keys/beta-1.pub --channel beta \
  --last-sequence 8 --assets ~/Downloads/commons
```

It exits 0 when every check passes, 20 when one fails (stderr names it:
`verification failed: expires: the manifest expired at ...`), and 1 on any
other error. The checks, in order: `signature`, `schema`, `channel`,
`published`, `expires`, `sequence`, then `asset-size` and
`asset-sha256` for each asset found in `--assets` (and `assets-absent` if that
directory holds none of them).

## The verifier is a pinned interface

`cmn` does not repeat these checks. It depends on the `commons-release-verify`
library from this repository, over `https://` at a full commit, so a change to
the library's public interface breaks `cmn` at its next pin. That interface is
listed in the crate documentation (`verifier/src/lib.rs`) and exercised the
way a client uses it by `verifier/tests/client.rs`:

- `PublicKey::read_file` and `PublicKey::from_key_text` read a key;
  `TrustedKeys { current, next }` holds a channel's two slots.
- `verify(bytes, signature, &Options { keys, now, channel, last_sequence,
  assets_dir })` returns `Verified`, or `Error::Failed { check, detail }`
  with a `Check` to match on (`Check::as_str` is the name printed above), or
  `Error::Io`.
- `Verified::manifest.sets` gives each set's `format_change`,
  `requires_data_dir` and `components.node` and optional `.app`, each with
  `version`, `commit` and `assets` keyed by target triple (`url`, `sha256`,
  `size`).
