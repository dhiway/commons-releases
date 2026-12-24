# Commons downloads

Commons distributes Node as one archive containing the `cmn` CLI and
daemon, `cmn-http` and the applicable native workers. The App may ship
alongside it. Capability packages have their own versions and can be
installed independently.

`cmn update` uses the verifier in this repository to authenticate a channel's
manifest before downloading an asset. The verifier itself works offline.

## Layout

| Path | What it is |
|---|---|
| `<channel>/manifest.json` | The channel's manifest, schema 2 ([docs/manifest.md](docs/manifest.md)). |
| `<channel>/manifest.json.sig` | Its detached OpenSSH signature ([docs/signing.md](docs/signing.md)). |
| `keys/<channel>-<n>.pub` | The public keys clients trust for a channel ([keys/README.md](keys/README.md)). |
| `examples/` | One example manifest per channel (`dev`, `beta`, `stable`); not live, never signed. |
| `schema/manifest.schema.json` | The manifest's JSON Schema. |
| `verifier/` | `commons-release-verify`: the offline verifier, a Rust library and command. |
| `scripts/build-node.sh` | The release build of Node archives ([docs/building.md](docs/building.md)). |
| `scripts/check-release-profile.py`, `scripts/check-stripped.sh` | The release-profile and stripped-binary checks `build-node.sh` runs. |
| `scripts/sign-manifest.sh` | Signs a channel's manifest and verifies the result. |

The current public release remains **0.9.55 beta** ([release notes and files](https://github.com/dhiway/commons-releases/releases/tag/v0.9.55)). Its signed schema 1 manifest in `beta/` is preserved unchanged.

**0.9.57 is the upcoming unified beta.** Schema 2 tooling and examples here prepare that release; they do not authenticate the current schema 1 manifest. No 0.9.57 download is available until its artifacts and signed manifest are published.

## Install the upcoming unified Node

Once 0.9.57 is published, download `commons-node-0.9.57-<target>.tar.gz` and `SHA256SUMS` from its release page. The targets are `aarch64-apple-darwin` (Apple silicon, macOS 26 or later) and `x86_64-unknown-linux-musl` (x86-64 Linux). Verify the checksum before extracting:

```sh
# macOS; on Linux use sha256sum -c SHA256SUMS --ignore-missing
shasum -a 256 -c SHA256SUMS --ignore-missing
tar -xzf commons-node-0.9.57-<target>.tar.gz
mkdir -p ~/.local/bin
install -m 755 commons-node-0.9.57-<target>/cmn ~/.local/bin/cmn
```

The checksum must print `OK`. Replace `<target>` with your platform triple. Keep the extracted archive together: it also contains `cmn-http` and, on Linux, the workbook worker. Install the managed distribution and follow its setup prompts:

```sh
cmn --version
cmn node install
cmn sidecar init
cmn node restart
cmn update check
```

Install into a folder you own so updates can replace the CLI. If your shell cannot find `cmn`, add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile and open a new terminal. Avoid group-writable install folders: under umask `002`, run `chmod g-w ~/.local ~/.local/bin`. Run `cmn --help` and `cmn node install --help` for setup and service options.

Use a fresh data directory for this unified beta. Existing beta data is not migrated. Keep older data intact and follow the published release notes before changing installations.

## Channel policy

- **`dev`**: builds for testing, never announced to users.
- **`beta`**: every public release is a `beta` until everything is released.
- **`stable`**: does not exist before then.

Every release on every channel is built with the optimised release profile
(`lto`, one codegen unit, stripped); the manifest records it in each set's
`build_profile`, and the verifier rejects a set whose profile is not exactly
the one `scripts/build-node.sh` records after checking the whole profile.

## The set rule

The single required component is `node`. Its version and source commit
identify both the client and the daemon. Schema 2 rejects the retired
standalone CLI component. Format-changing upgrades require a new data
directory. See [the manifest contract](docs/manifest.md).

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
  --manifest <schema-2-manifest> --key keys/beta-1.pub --channel beta \
  --last-sequence 41 --assets ~/Downloads/commons
```

It exits 0 when every check passes, 20 when one fails (stderr names it:
`verification failed: expires: the manifest expired at ...`), and 1 on any
other error. The checks, in order: `signature`, `schema`, `channel`,
`published`, `expires`, `sequence`, then `asset-size` and
`asset-sha256` for each asset found in `--assets` (and `assets-absent` if that
directory holds none of them).

## How installs and updates are verified

`cmn` fetches the channel manifest and detached signature, verifies them with the public keys compiled into the client, refuses expired or rolled-back manifests, then checks each asset's size and SHA-256 before installation. The beta reference key is [keys/beta-1.pub](keys/beta-1.pub). A failed verification exits 20 and changes nothing. The current beta has no spare public key slot; replacing its key requires a new client installed by hand.

macOS archives require Developer ID signatures and Apple notarization before publication. Bare binaries carry no stapled ticket; Gatekeeper checks with Apple online when a browser-downloaded binary first runs. Linux archives are static. Homebrew and other package managers are not available yet.

For problems, open an issue here with the command, its complete output, `cmn --version` and your platform.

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
  `requires_data_dir` and `components.node` and optional `components.app`, each with
  `version`, `commit` and `assets` keyed by target triple (`url`, `sha256`,
  `size`).
