# Commons downloads

Commons distributes Node as one archive containing the `cmn` CLI and
daemon, `cmn-http` and the applicable native workers. The App may ship
alongside it. Capability packages have their own versions and can be
installed independently.

`cmn update` uses the verifier in this repository to authenticate a channel's
manifest before downloading an asset. The verifier itself works offline.

## Commons App for Windows

[Download the Windows x64 ZIP](https://github.com/dhiway/commons-releases/releases/download/app-v0.9.52-windows/Commons-0.9.52-windows-x64.zip)
· [SHA-256 checksum](https://github.com/dhiway/commons-releases/releases/download/app-v0.9.52-windows/Commons-0.9.52-windows-x64.zip.sha256)
· [Setup and limitations](docs/windows-app.md)

**App 0.9.52 is an unsigned technical beta.** Windows may warn or block
launch. Keep security settings enabled and use a separate test account.
The ZIP includes no installer or Excel import. The Node commands below do
not install or update the App.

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

## Install the unified Node

<a id="install-the-upcoming-unified-node"></a>

[Download Node 0.9.60 beta](https://github.com/dhiway/commons-releases/releases/tag/v0.9.60).
Both archives include the `cmn` CLI and daemon and the `cmn-http` sidecar.
[Commons App 0.9.52](https://github.com/dhiway/commons-app/releases/tag/v0.9.52)
is a separate download.

**Ubuntu 24.04 on x86-64** uses glibc starting with this beta. The archive
includes the workbook worker and the native reader runtime with DuckDB's
Excel and SQLite extensions. Keep those directories with the binaries.
You can import files without downloading extensions.

**Moving from a Linux musl installation?** The old updater cannot select the
GNU archive. Preserve the existing installation and data. Start with the new
archive in a separate clean account and a fresh data directory. Do not run
both services on the same ports.

**Upgrading a managed Apple silicon installation from 0.9.59?** Wait for
[the signed beta manifest](beta/manifest.json) to list 0.9.60 at sequence 11.
Run `cmn update check`. Exit code 10 means an update is available. Preview
the plan with `cmn update apply --dry-run` and review it before running
`cmn update apply`.

For a fresh installation, use an account without a Commons installation
or service. Keep any earlier data intact. Versions before 0.9.57 used the
retired `cmns` updater, which cannot read schema 2.

Download `SHA256SUMS` and one archive into an empty directory. From that
directory, run the two lines for your platform.

**Apple silicon on macOS 26 or later**

```sh
archive=commons-node-0.9.60-aarch64-apple-darwin
shasum -a 256 -c SHA256SUMS --ignore-missing
```

**Ubuntu 24.04 on x86-64**

```sh
archive=commons-node-0.9.60-x86_64-unknown-linux-gnu
sha256sum -c SHA256SUMS --ignore-missing
```

Continue only if the selected archive prints `OK`. Extract it and check that
both programs report `0.9.60` and commit `a358a058d91ecd9220647e3e6d6cd82d6097a1b7`.

```sh
tar -xzf "$archive.tar.gz"
"$archive/cmn" --version
"$archive/cmn-http" --version
```

Keep the extracted directory together. Install the CLI in a directory you own
that other users cannot write to. The commands below add it to the current
shell's path. To keep it there, add the `export` line to your shell profile.

```sh
(umask 022 && mkdir -p "$HOME/.local/bin")
install -m 755 "$archive/cmn" "$HOME/.local/bin/cmn"
export PATH="$HOME/.local/bin:$PATH"
```

If you previously used `umask 002`, check the permissions on both directories.
The updater rejects group-writable installation paths. For personal directories
you own, use `chmod g-w "$HOME/.local" "$HOME/.local/bin"` if needed.

The checksum above checks integrity against the release files.
`cmn node install` fetches and verifies the signed beta manifest before
installing the managed distribution. Check [the beta manifest](beta/manifest.json)
first. Once it lists 0.9.60 at sequence 11, run these commands. Follow the
setup prompts and restart the node to admit the sidecar's key.

```sh
cmn node install
cmn sidecar init
cmn node restart
cmn update check
```

Run `cmn node install --help` for data directory and service options.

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
- The Mac release process signs and notarizes the binaries separately.
  The channel signer checks the finished archives and signs the manifest.
- Each channel has two key slots, the key in use and the next one, so a key can
  be rotated or replaced without stranding clients.

The exact commands are in [docs/signing.md](docs/signing.md).

## Verifying a manifest

For the 0.9.60 beta, run this from the repository root after the signed
sequence 11 manifest lands. Put the downloaded archives in `~/Downloads/commons`.
If you have already accepted a higher sequence, use that number instead.

```sh
cargo run --release -p commons-release-verify -- \
  --manifest beta/manifest.json --key keys/beta-1.pub --channel beta \
  --last-sequence 11 --assets ~/Downloads/commons
```

It exits 0 when every check passes, 20 when one fails (stderr names it:
`verification failed: expires: the manifest expired at ...`), and 1 on any
other error. The checks, in order: `signature`, `schema`, `channel`,
`published`, `expires`, `sequence`, then `asset-size` and
`asset-sha256` for each asset found in `--assets` (and `assets-absent` if that
directory holds none of them).

## How installs and updates are verified

`cmn` fetches the channel manifest and detached signature, verifies them with the public keys compiled into the client, refuses expired or rolled-back manifests, then checks each asset's size and SHA-256 before installation. The beta reference key is [keys/beta-1.pub](keys/beta-1.pub). A failed verification exits 20 and changes nothing. The current beta has no spare public key slot; replacing its key requires a new client installed by hand.

macOS archives require Developer ID signatures and Apple notarization before publication. Bare binaries carry no stapled ticket; Gatekeeper checks with Apple online when a browser-downloaded binary first runs. The Linux beta requires Ubuntu 24.04 on x86-64 and uses the system glibc. Homebrew and other package managers are not available yet.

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
