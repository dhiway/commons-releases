# commons-releases

This repository is where Commons publishes its downloadable builds: the node
(`cmn`, with `cmn-http`), the command-line tool `cmns` and the App. It holds no
product source code. It holds release tooling and, per channel, a signed
manifest that says which builds exist and how to check them; the builds
themselves are release assets.

Clients (`cmns update`, later the App) fetch a channel's manifest, verify it
with the public keys they carry, and only then download anything. The
verifier in `verifier/` is the code that does that check; any client calls it,
and it never uses the network.

## Layout

| Path | What it is |
|---|---|
| `<channel>/manifest.json` | The channel's manifest, schema 1 ([docs/manifest.md](docs/manifest.md)). |
| `<channel>/manifest.json.sig` | Its detached OpenSSH signature ([docs/signing.md](docs/signing.md)). |
| `keys/<channel>-<n>.pub` | The public keys clients trust for a channel ([keys/README.md](keys/README.md)). |
| `examples/` | One example manifest per channel (`dev`, `beta`, `stable`); not live, never signed. |
| `schema/manifest.schema.json` | The manifest's JSON Schema. |
| `verifier/` | `commons-release-verify`: the offline verifier, a Rust library and command. |
| `scripts/build-cmns.sh` | The release build of `cmns` archives ([docs/building.md](docs/building.md)). |
| `scripts/build-node.sh` | The release build of node archives: `cmn`, `cmn-http` and, on x86-64 Linux, the workbook worker ([docs/building.md](docs/building.md#the-node-archive)). |
| `scripts/release-build-lib.sh`, `scripts/pack-release.py` | The build and packing steps the two build scripts share; `pack-release.py repack` also repacks after signing. |
| `scripts/notarize-macos.sh` | Signs a macOS build's binaries with the Developer ID identity and the hardened runtime, has Apple notarise them, and repacks ([docs/building.md](docs/building.md#signing-and-notarising-the-macos-binaries)). |
| `scripts/entitlements/cmn-http.plist` | `cmn-http`'s one entitlement under the hardened runtime, which wasmtime needs. |
| `scripts/check-release-profile.py`, `scripts/check-stripped.sh` | The release-profile and stripped-binary checks `build-cmns.sh` runs. |
| `scripts/check-cmns-artifacts.py` | Native archive qualification: metadata, checksums, architecture, static Linux linkage, stripping and binary version. |
| `scripts/check-node-artifacts.py` | The same for a node archive: exact members, file types and modes, build information, and on the native host `cmn --version` and `cmn-http --version`. Both checks verify the signatures of a signed macOS output. |
| `scripts/test_artifact_checks.py`, `scripts/test_node_artifact_checks.py`, `scripts/test_notarize_macos.py`, `scripts/test-manifest-dry-run.py` | Cheap artifact and signing regressions (ad hoc, with a stand-in notarytool) and an offline manifest exercise with temporary TEST keys. |
| `scripts/sign-manifest.sh` | Signs a channel's manifest and verifies the result. |

No channel directory exists yet: nothing has been released.

## Channel policy

- **`dev`**: the only channel until the owner declares the first release.
- **`beta`**: every public release is a `beta` until everything is released.
- **`stable`**: does not exist before then.

Every release on every channel is built with the optimised release profile
(`lto`, one codegen unit, stripped); the manifest records it in each set's
`build_profile`, and the verifier rejects a set whose profile is not exactly
the one `scripts/build-cmns.sh` records after checking the whole profile.
Archives use deterministic metadata; binary reproducibility across hosts is
not yet proved. Linux assets are built on the AWS builders. The owner signs
stable manifests with a hardware key; dev and beta have an approval-gated CI
signing workflow. Building the macOS
assets needs a macOS host, which the Linux builders are not. The macOS
binaries (`cmns`, `cmn`, `cmn-http`) are signed with the Developer ID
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

No real notarisation has run yet; the script is proved by an ad-hoc dry run.

Recorded proof status (2026-12-02): `build-cmns.sh` produced an arm64 macOS
archive from commons-cli `667ba2b`, then an x86_64 Linux musl archive through
the AWS builder's release phase (T320.64, 2026-11-26/27). Both are proof
builds from that historical head, not release candidates. The Linux archive
was checked for stripping and static linkage and its binary ran on Linux.
The dev CI signing proof (T320.68) verified a throwaway manifest, with
`assets-checked 0 of 2`; it proves signing, not real asset qualification.
`scripts/build-node.sh` builds the node archive from a `commons-node` commit
(T320.123, 2026-12-03); its Linux musl build is not yet proved. Final component SHAs and
matching versions, paired-node packaging, and qualification of the resulting
candidate artifacts remain release gates. See [docs/building.md](docs/building.md).

## The set rule

A manifest lists *sets*: a node, a `cmns` and optionally an App that are known
to work together. One version number identifies a set: `cmns` carries the
node's version, so in every set `cmns.version` equals `node.version`, and the
verifier rejects a manifest where they differ.

A set with `format_change: true` changes the node's on-disk format. Node and
`cmns` then move together as one set or not at all, the node needs a new data
directory (`requires_data_dir: "new"`), and nothing is migrated or
downgraded. A set without a format change keeps the data directory
(`requires_data_dir: "same"`).

## The signing rule

- `stable` is signed by the owner, on the owner's machine, with an Ed25519 key
  held on a hardware token.
- `dev` and `beta` may be signed by CI, in a protected environment that holds
  the key.
- Nothing is ever signed on a build machine. The builders produce archives and
  `SHA256SUMS`; the signer checks them and signs the manifest that lists them.
- Each channel has two key slots, the key in use and the next one, so a key can
  be rotated or replaced without stranding clients.

The exact commands are in [docs/signing.md](docs/signing.md).

## Verifying a manifest

```sh
cargo run --release -p commons-release-verify -- \
  --manifest beta/manifest.json --key keys/beta-1.pub --channel beta \
  --last-sequence 41 --assets ~/Downloads/commons
```

It exits 0 when every check passes, 20 when one fails (stderr names it:
`verification failed: expires: the manifest expired at ...`), and 1 on any
other error. The checks, in order: `signature`, `schema`, `channel`,
`published`, `expires`, `sequence`, `set-version`, then `asset-size` and
`asset-sha256` for each asset found in `--assets` (and `assets-absent` if that
directory holds none of them).

## The verifier is a pinned interface

`cmns` does not repeat these checks. It depends on the `commons-release-verify`
library from this repository, over `https://` at a full commit, so a change to
the library's public interface breaks `cmns` at its next pin. That interface is
listed in the crate documentation (`verifier/src/lib.rs`) and exercised the
way a client uses it by `verifier/tests/client.rs`:

- `PublicKey::read_file` and `PublicKey::from_key_text` read a key;
  `TrustedKeys { current, next }` holds a channel's two slots.
- `verify(bytes, signature, &Options { keys, now, channel, last_sequence,
  assets_dir })` returns `Verified`, or `Error::Failed { check, detail }`
  with a `Check` to match on (`Check::as_str` is the name printed above), or
  `Error::Io`.
- `Verified::manifest.sets` gives each set's `format_change`,
  `requires_data_dir` and `components.cmns`, `.node` and `.app`, each with
  `version`, `commit` and `assets` keyed by target triple (`url`, `sha256`,
  `size`).
