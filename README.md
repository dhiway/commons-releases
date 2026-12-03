# Commons downloads

This is where Commons publishes its downloadable builds:

- **`cmns`**, the Commons command line. It is the one thing you download by
  hand. It installs and runs everything else.
- **The Commons node** (`cmn`) and its HTTP sidecar (`cmn-http`), which `cmns`
  fetches, verifies and installs for you.

The current release is **0.9.49, a beta**:
[release notes and files](https://github.com/dhiway/commons-releases/releases/tag/v0.9.49).

| Platform | Supported |
|---|---|
| macOS on Apple silicon | Yes. The binaries are signed and notarised by Apple. |
| Linux on x86-64 | Yes. The binaries are static and need no particular distribution. |
| macOS on Intel, Linux on ARM, Windows | Not yet. |

## Install `cmns`

**macOS (Apple silicon)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.49/cmns-0.9.49-aarch64-apple-darwin.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.49/SHA256SUMS
shasum -a 256 -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.49-aarch64-apple-darwin.tar.gz
sudo mkdir -p /usr/local/bin
sudo install -m 755 cmns-0.9.49-aarch64-apple-darwin/cmns /usr/local/bin/cmns
```

**Linux (x86-64)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.49/cmns-0.9.49-x86_64-unknown-linux-musl.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.49/SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.49-x86_64-unknown-linux-musl.tar.gz
sudo install -m 755 cmns-0.9.49-x86_64-unknown-linux-musl/cmns /usr/local/bin/cmns
```

The checksum line must print `OK` before you go on. Any folder on your `PATH`
works in place of `/usr/local/bin`; one you own needs no `sudo`.

Check it:

```sh
cmns --version        # cmns 0.9.49
cmns update check     # what the beta channel offers, after verifying its signature
```

## Install and run a node

```sh
cmns node install --service none
```

This downloads the node and the sidecar, checks them against the signed
release manifest, and puts them in `~/.local/share/commons/node/`. Nothing is
installed if any check fails.

Then create your node once, and start it. Choose any folder for its data; the
examples use `~/commons-node`:

```sh
~/.local/share/commons/node/current/cmn init --data-dir ~/commons-node
cmns node start --data-dir ~/commons-node     # start it
cmns node stop  --data-dir ~/commons-node     # stop it when you want
```

`init` asks a few questions, including how to protect the node's key. When it
finishes it suggests `cmn node start`; use `cmns node start --data-dir ...` as
above instead. Keep the data folder: it holds the node's identity.

To have the node start at login and restart if it fails, install it with a
per-user service once the data folder exists (a LaunchAgent on macOS, a
systemd user unit on Linux):

```sh
cmns node install --data-dir ~/commons-node
cmns node service remove      # stops the node and removes its service; the installed node and its data stay
```

On Linux the service stops when you log out unless lingering is on;
`cmns node install` tells you and prints the command that turns it on.

> **Known rough edge in 0.9.49.** Creating the node means calling `cmn` by its
> full path, as above, and `cmns node install` without `--service none` or
> `--data-dir` refuses. A later beta is planned to add `cmns node init` and a
> default data folder, so that the first run is `cmns node install`,
> `cmns node init`, `cmns node start`.

## Update

```sh
cmns update check     # exit 0: current; exit 10: an update is available
cmns update apply     # installs the newest cmns and keeps the previous one
```

`cmns update apply` puts the new `cmns` in
`~/.local/share/commons/cmns/current/`. It does not replace the copy in
`/usr/local/bin`. To run the new version, put that folder at the front of your
`PATH`, as the command prints, or install the new release the way you installed
this one. Until you do, `cmns --version` still shows the old version even
though `cmns update check` reports the new one as installed.

Updating an installed node is not in this beta; `cmns update apply` updates
only `cmns`.

## What `cmns` checks before it installs anything

`cmns` never trusts a download because of where it came from. For every
install and update it:

1. fetches the channel's manifest from this repository
   ([`beta/manifest.json`](beta/manifest.json)) and its signature;
2. verifies the signature with the public key compiled into `cmns`. The beta
   key is [`keys/beta-1.pub`](keys/beta-1.pub), fingerprint
   `SHA256:QuSvqhpiilVtX78bsuPdT6oeDmJU2AjMh3f4owtNn6I`;
3. refuses a manifest that has expired or is older than one it has already
   seen;
4. downloads each file and checks its size and SHA-256 against the manifest.

If a check in steps 2 to 4 fails, `cmns` exits with code 20, says which check
failed, and changes nothing.

`cmns update` and `cmns node install` exit with `0` done, `10` an update is
available, `20` a verification failed, `30` refused (the message says why), `1`
anything else, such as no network. A mistyped command exits `2`, and
`cmns node start` and `stop` return the exit code of `cmn`, or of `launchctl` or
`systemctl` once a service is installed.

## Good to know

- **This is a beta.** Every public release is a beta until Commons declares a
  stable one. Expect commands and messages to change between betas.
- **Where things go.** `cmns` keeps its own versions in
  `~/.local/share/commons/cmns/` and the node's in
  `~/.local/share/commons/node/` (or under `$XDG_DATA_HOME` if you set it).
  Your node's data is wherever you gave `--data-dir`.
- **macOS and Gatekeeper.** Files fetched with `curl` or by `cmns` run without
  a prompt. A file saved by a web browser is checked with Apple online the
  first time it runs (not yet tested).
- **Homebrew** and other package managers are not available yet.

## Problems and questions

Open an issue in this repository with the command you ran and everything it
printed. Add `cmns --version` and your platform.

## For maintainers

This repository holds no product source code: it holds the release tooling,
the signed manifest of each channel and the keys clients trust. How a release
is built, signed and published is in
[docs/maintaining.md](docs/maintaining.md), with
[docs/building.md](docs/building.md), [docs/signing.md](docs/signing.md) and
[docs/manifest.md](docs/manifest.md).
