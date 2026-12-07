# Commons downloads

This is where Commons publishes its downloadable builds:

- **`cmns`**, the Commons command line. It is the one thing you download by
  hand. It installs, runs and updates everything else.
- **The Commons node** (`cmn`) and its HTTP sidecar (`cmn-http`), which `cmns`
  fetches, verifies and installs for you.

The current release is **0.9.50, a beta**:
[release notes and files](https://github.com/dhiway/commons-releases/releases/tag/v0.9.50).

| Platform | Supported |
|---|---|
| macOS on Apple silicon | Yes. The binaries are signed and notarised by Apple. |
| Linux on x86-64 | Yes. The binaries are static and need no particular distribution. |
| macOS on Intel, Linux on ARM, Windows | Not yet. |

Already running 0.9.49? Go to [Coming from 0.9.49](#coming-from-0949).

## Install `cmns`

Put `cmns` in a folder you own, such as `~/.local/bin`. Then
`cmns update apply` can replace it with each new version by itself (unless your
umask is `002`; see Known limit), and no `sudo` is needed.

**macOS (Apple silicon)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.50/cmns-0.9.50-aarch64-apple-darwin.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.50/SHA256SUMS
shasum -a 256 -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.50-aarch64-apple-darwin.tar.gz
mkdir -p ~/.local/bin
install -m 755 cmns-0.9.50-aarch64-apple-darwin/cmns ~/.local/bin/cmns
```

**Linux (x86-64)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.50/cmns-0.9.50-x86_64-unknown-linux-musl.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.50/SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.50-x86_64-unknown-linux-musl.tar.gz
mkdir -p ~/.local/bin
install -m 755 cmns-0.9.50-x86_64-unknown-linux-musl/cmns ~/.local/bin/cmns
```

The checksum line must print `OK` before you go on.

If your shell does not find `cmns` afterwards, `~/.local/bin` is not on your
`PATH` yet. Add this line to your shell profile (`~/.zshrc` on macOS) and open
a new terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

You can also install `cmns` in `/usr/local/bin` with `sudo`. It works the same, but `cmns update apply` does not replace a
`cmns` in a folder that root owns; see [Update](#update).

Check it:

```sh
cmns --version        # cmns 0.9.50
cmns update check     # what the beta channel offers, after verifying its signature
```

## Install and run a node

The first run is one command:

```sh
cmns node install
```

It downloads the node and the sidecar, checks them against the signed release
manifest, and installs them in `~/.local/share/commons/node/`. Nothing is
installed if any check fails. Then it creates your node: the node's own setup
asks a few questions on your terminal, including how to protect the node's
key. Last, it installs a per-user service that starts the node now, at every
login, and again if it fails (a LaunchAgent on macOS, a systemd user unit on
Linux).

The node's data goes in `~/.local/share/commons/node/data`. Keep that folder:
it holds the node's identity. To use another folder, add `--data-dir <folder>`
to `cmns node install`.

Then set up the sidecar, the node's HTTP door, and restart the node so it
accepts the sidecar:

```sh
cmns sidecar init
cmns node restart
```

Each command ends by saying what to run next.

**If the node was not created.** When there is no terminal to ask the setup
questions on (in a script, for example), `cmns node install` installs the
programs, creates no node, and exits with code `11`. Finish with
`cmns node init`, which asks the same questions and then installs the
service. In a script, answer them with flags instead: `--yes` takes the
defaults without asking and protects the node's key with a file.
`cmns node install --help` lists the flags; both commands pass them on to the
node's setup.

**Without a service.** Add `--service none` to `cmns node install` and run the
node yourself:

```sh
cmns node start
cmns node stop
```

To add the service later, run `cmns node service install`.
`cmns node service remove` stops the node and removes its service; the
installed programs and the node's data stay.

On Linux the service stops when you log out unless lingering is on;
`cmns node install` tells you and prints the command that turns it on.

**Known limit: umask 002.** Where your umask is `002` (the default for Ubuntu
logins; `umask` prints it), the node's data folder is created writable by your
group, and a node without a service then neither starts nor stops:
`cmns node start` and `cmns node stop` fail with `unsafe directory`. A node
that runs as the service is not affected. To run without the service, type
`umask 022` before `cmns node install --service none` and before the node's
first `cmns node start`. If the folder was already created under `002`, run
`chmod -R g-w ~/.local/share/commons` (and on your `--data-dir` folder, if you
gave one), then start the node under `umask 022`. Under `002`,
`cmns update apply` also leaves the `cmns` you type as it is and prints no
`PATH` line, because `~/.local/bin` and `cmns`'s own folders are writable by
your group; its report says why. `chmod g-w ~/.local ~/.local/bin` and
`chmod -R g-w ~/.local/share/commons` remove both limits.

A node that `cmns` creates listens on `0.0.0.0:11204`, or on a port the system
picks if 11204 is taken. It listens on IPv4 only for now, so it has no direct
IPv6 connections; connections through the Commons relays still work.

## Update

```sh
cmns update check     # exit 0: up to date; exit 10: an update is available
cmns update apply     # moves cmns, the node and the sidecar to the new version
```

`cmns update apply` installs the new `cmns` in
`~/.local/share/commons/cmns/current/`. If the `cmns` you type is in a folder
only you can write, such as `~/.local/bin`, it is replaced with a link to the
new one, unless your umask is `002` (see Known limit). Then the new `cmns` upgrades the node and the sidecar: it downloads
and checks the new version first, stops the node and the sidecar, switches to
the new version, starts them again and checks that both answer. If the check
fails, it switches back to the old version by itself and exits with code `40`.
A node that was stopped stays stopped.

If the `cmns` you type is in `/usr/local/bin` or another folder root owns, it
is left as it is and still runs the old version. The node and the sidecar are
upgraded anyway. `cmns update apply` then prints a line like this one (not under umask `002`; see Known
limit):

```sh
export PATH='/Users/you/.local/share/commons/cmns/current':"$PATH"
```

Add that line to your shell profile so that `cmns` runs the new version, or
install the new release by hand the way you installed this one.

A release that changes the node's on-disk format is refused before anything
is downloaded or stopped (exit `30`); its release notes will say what to do.

**Going back.** `cmns node rollback` switches the node and the sidecar back to
the version before the last upgrade, with the same check. `cmns node upgrade`
moves them forward to the newest version again. Rollback moves only the node
and the sidecar; `cmns` stays at the new version.

If your node's data is not in the default folder and the node runs without a
service, add `--data-dir <folder>` to `cmns update apply`,
`cmns node upgrade` and `cmns node rollback`. A node with a service needs no
flag: `cmns` reads the folder from the service it installed.

### Coming from 0.9.49

`cmns` 0.9.49 cannot move an installed node. Do this once:

1. Install `cmns` 0.9.50 by hand, as in [Install `cmns`](#install-cmns), in
   the same place as the old one, so that it replaces it. If the old one is in
   `/usr/local/bin`, that is
   `sudo install -m 755 cmns-0.9.50-<platform>/cmns /usr/local/bin/cmns`.
   `cmns --version` must then print `cmns 0.9.50`.
2. Run `cmns update apply`. It moves the node and the sidecar to 0.9.50.

The 0.9.49 README used `~/commons-node` as the node's data folder. If yours is
there and the node runs without a service, run
`cmns update apply --data-dir ~/commons-node`.

`cmns node rollback` takes the node and the sidecar back to 0.9.49. This
release does not change the node's on-disk format, so the node keeps its data
folder as it is.

There is a second way, if you would rather not install by hand. Running
`cmns update apply` with 0.9.49 installs `cmns` 0.9.50 in
`~/.local/share/commons/cmns/current/`. It leaves the `cmns` you type and the
node as they are, and prints the `export PATH=...` line that makes the new
`cmns` the one you type. Run that line (and add it to your shell profile),
check that `cmns --version` prints `cmns 0.9.50`, and run `cmns update apply`
again. This time it moves the node and the sidecar.

Both ways were rehearsed with the released programs. On Linux (Ubuntu 24.04)
the first way moved a 0.9.49 node that ran as the systemd service, then rolled
it back and forward again; the second way moved a node that ran without a
service, under umask `022`. On macOS both ways moved a 0.9.49 node that ran without a service,
with the same rollback and forward. Moving a 0.9.49 node that runs as a
LaunchAgent has not been rehearsed.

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

`cmns` exits with:

| Code | Meaning |
|---|---|
| `0` | Done, or already up to date. |
| `1` | Anything else, such as no network, or a node setup that did not complete. |
| `2` | A mistyped command. |
| `10` | An update is available (`cmns update check`). |
| `11` | The node's programs are installed but the node was not created (`cmns node install`); `cmns node init` creates it. |
| `20` | A verification failed. |
| `30` | Refused; the message says why and what to run next. |
| `40` | The new version failed its check and the one before was switched back (`cmns update apply`, `cmns node upgrade`, `cmns node rollback`). |

`cmns node start`, `stop` and `restart` return the exit code of the node, or
of `launchctl` or `systemctl` when a service is installed.

## Good to know

- **This is a beta.** Every public release is a beta until Commons declares a
  stable one. Expect commands and messages to change between betas.
- **Where things go.** `cmns` keeps its own versions in
  `~/.local/share/commons/cmns/` and the node's in
  `~/.local/share/commons/node/`, with the node's data in its `data` folder
  unless you gave `--data-dir`. If you set `$XDG_DATA_HOME`, they are under
  `$XDG_DATA_HOME/commons/` instead.
- **macOS and Gatekeeper.** Files fetched with `curl` or by `cmns` run without
  a prompt. A file saved by a web browser is checked with Apple online the
  first time it runs. Running such a file has not been tested.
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
