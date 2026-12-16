# Commons downloads

This is where Commons publishes its downloadable builds:

- **`cmns`**, the Commons command line. It is the one thing you download by
  hand. It installs, runs and updates everything else.
- **The Commons node** (`cmn`) and its HTTP sidecar (`cmn-http`). `cmns`
  fetches, verifies and installs them for you.

The current release is **0.9.55, a beta**:
[release notes and files](https://github.com/dhiway/commons-releases/releases/tag/v0.9.55).
Every public release is a beta until Commons declares a stable one, so expect
commands and messages to change between betas.

| Platform | Supported |
|---|---|
| macOS on Apple silicon | Yes. The binaries are signed and notarised by Apple. |
| Linux on x86-64 | Yes. The binaries are static and need no particular distribution. |
| macOS on Intel, Linux on ARM, Windows | Not yet. |

Already running an older beta? Go to
[Coming from an older beta](#coming-from-an-older-beta).

## Install `cmns`

Put `cmns` in a folder you own, such as `~/.local/bin`. Then
`cmns update apply` can replace it with each new version by itself, and no
`sudo` is needed.

**macOS (Apple silicon)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.55/cmns-0.9.55-aarch64-apple-darwin.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.55/SHA256SUMS
shasum -a 256 -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.55-aarch64-apple-darwin.tar.gz
mkdir -p ~/.local/bin
install -m 755 cmns-0.9.55-aarch64-apple-darwin/cmns ~/.local/bin/cmns
```

**Linux (x86-64)**

```sh
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.55/cmns-0.9.55-x86_64-unknown-linux-musl.tar.gz
curl -LO https://github.com/dhiway/commons-releases/releases/download/v0.9.55/SHA256SUMS
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf cmns-0.9.55-x86_64-unknown-linux-musl.tar.gz
mkdir -p ~/.local/bin
install -m 755 cmns-0.9.55-x86_64-unknown-linux-musl/cmns ~/.local/bin/cmns
```

The checksum line must print `OK` before you go on.

If `umask` prints `002` (the default for Ubuntu logins), `mkdir` has made
folders your group can write. Run `chmod g-w ~/.local ~/.local/bin` straight
after it. Updates still need one more step under this umask; see
[Known limits and troubleshooting](#known-limits-and-troubleshooting).

If your shell does not find `cmns`, `~/.local/bin` is not on your `PATH` yet.
Add this line to your shell profile (`~/.zshrc` on macOS) and open a new
terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

You can also install `cmns` in `/usr/local/bin` with `sudo`. It works the
same, but `cmns update apply` cannot replace a `cmns` in a folder that root
owns, so you install each new version by hand.

Check it:

```sh
cmns --version        # cmns 0.9.55
cmns update check     # what the beta channel offers, after verifying its signature
```

## Set up a node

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

Each command ends by saying what to run next. `cmns --help` lists the rest,
such as `cmns dataset`, `cmns api` and `cmns cap`.

**If the node was not created.** When there is no terminal to ask the setup
questions on (in a script, for example), `cmns node install` installs the
programs, creates no node, and exits with code `11`. Finish with
`cmns node init`, which asks the same questions and then installs the
service. In a script, answer them with flags instead. `--yes` takes the
defaults without asking, and a new node also needs `--keystore-mode file`,
which protects its key with a file, or `--keystore-mode passphrase`, which
reads the passphrase from the file that `COMMONS_NODE_KEYSTORE_PASSPHRASE_FILE`
names at every start of the node. For example:

```sh
cmns node install --yes --keystore-mode file
```

`cmns node install --help` lists the flags; both commands pass them on to the
node's setup.

**Without a service.** Add `--service none` to `cmns node install` and run
the node with `cmns node start` and `cmns node stop`. `cmns node service
install` adds the service later; `cmns node service remove` stops the node and
removes it, keeping the programs and the node's data.

**Where things go.** `cmns` keeps its own versions in
`~/.local/share/commons/cmns/` and the node's in
`~/.local/share/commons/node/`, with the node's data in its `data` folder
unless you gave `--data-dir`. If you set `$XDG_DATA_HOME`, they are under
`$XDG_DATA_HOME/commons/` instead.

## Update

```sh
cmns update check     # exit 0: up to date; exit 10: an update is available
cmns update apply     # moves cmns, the node and the sidecar to the new version
```

`cmns update apply` downloads and verifies the new `cmns` and installs it in
`~/.local/share/commons/cmns/current/`. If the `cmns` you type is in a folder
only you can write, such as `~/.local/bin`, it is replaced with a link to the
new one (under umask `002`, see
[Known limits and troubleshooting](#known-limits-and-troubleshooting)).
Then the new `cmns` upgrades the node and the sidecar: it downloads and
checks the new version first, stops the node and the sidecar, switches to
the new version, starts them again and checks that both answer. If the check
fails, it switches back to the old version by itself and exits with code `40`.
A node that was stopped stays stopped.

If the `cmns` you type is in `/usr/local/bin` or another folder root owns, it
is left as it is and still runs the old version. The node and the sidecar are
upgraded anyway, and `cmns update apply` prints a line like this one:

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

## Coming from an older beta

**From 0.9.54**, run `cmns update apply`. Nothing is installed by hand. It
moves `cmns`, the node and the sidecar to 0.9.55. This release does not
change the node's on-disk format, so `cmns node rollback` takes the node and
the sidecar back to 0.9.54 with their data as it is. This is the one route
rehearsed for this release; the longer ones below were not.

**From 0.9.50 to 0.9.53**, run `cmns update apply` too; it moves you straight
to 0.9.55. Some commands and exit codes changed on the way: read the
[release notes](https://github.com/dhiway/commons-releases/releases) of each
beta you skip, above all "Changed behaviour: check your scripts" in 0.9.53
and "Changed behaviour at the sidecar's HTTP doors" in 0.9.52. A node
folder that 0.9.50 made under umask `002` may need a repair before it
starts; see [Known limits and troubleshooting](#known-limits-and-troubleshooting).

**From 0.9.49**, whose `cmns` cannot move an installed node, install `cmns`
0.9.55 by hand once, as in [Install `cmns`](#install-cmns), in the same place
as the old one, so that it replaces it. If the old one is in `/usr/local/bin`,
that is
`sudo install -m 755 cmns-0.9.55-<platform>/cmns /usr/local/bin/cmns`.
`cmns --version` must then print `cmns 0.9.55`. Then run `cmns update apply`.
The 0.9.49 README used `~/commons-node` as the node's data folder. If yours is
there and the node runs without a service, run
`cmns update apply --data-dir ~/commons-node`.

## Known limits and troubleshooting

**Under umask 002, `cmns update apply` leaves the `cmns` you type as it is.**
It still updates the node and the sidecar, but when `~/.local`,
`~/.local/bin`, `~/.local/share` or `cmns`'s own folders are writable by your
group, it does not replace the `cmns` on your `PATH` and prints no `PATH`
line; its report says which folder stopped it. This happens even if you ran
the `chmod` after installing, because `cmns` creates `~/.local/share` and its
own folders with the same umask. To finish the update, **after**
`cmns update apply` has run, run:

```sh
chmod g-w ~/.local ~/.local/bin ~/.local/share
chmod -R g-w ~/.local/share/commons
cmns update apply
```

The second `cmns update apply` replaces the `cmns` you type; `cmns --version`
then prints the new version. If your home folder is writable by your group,
remove that too (`chmod g-w ~`).

**A node folder made under umask 002 by 0.9.50 or older is refused.** Since
0.9.51 the node sets its own umask, so a node made since then is not
affected. An older node folder is writable by your group, and the node
refuses it: `cmns node start` fails with `unsafe directory ... repair it
with:` and, on the next line, a `chmod` command. Run that line as it is
printed, then start the node again. It can take more than one round: first
the data folder, then its `run` folder. To see every such fault at once on a
stopped node, ask the node's own program (`cmns node status` asks a running
node by its ticket, so it cannot):

```sh
~/.local/share/commons/node/current/cmn --data-dir ~/.local/share/commons/node/data node status
```

If you gave `--data-dir`, name that folder instead. It prints each fault with
its `chmod` line and exits with code `2`.

**Other known limits in 0.9.55:**

- A node that `cmns` creates listens on `0.0.0.0:11204`, or on a port the
  system picks if 11204 is taken. It listens on IPv4 only for now, so it has
  no direct IPv6 connections; connections through the Commons relays still
  work.
- On Linux the service stops when you log out unless lingering is on;
  `cmns node install` tells you and prints the command that turns it on.
- When the service runs the sidecar, `cmns sidecar logs` without `--unit`
  exits 1 and tells you to run `cmns sidecar start`, though the sidecar is
  running. On Linux, pass `--unit`, as `cmns node logs` also needs; it reads
  the systemd journal. On macOS the service writes the sidecar's output to
  `logs/node-http.log` in `~/.local/share/commons/node/`.
- Three fixes printed by `cmn doctor` tell you to restart `cmn node run`,
  which does not exist. Use `cmns node restart`.
- `cmns sidecar source declare --every <minutes>` refuses only 0. An interval
  of more than 307445734561825 minutes is stored but never comes due. Use
  intervals you mean.
- A capability package from another publisher brings its own modules. One
  built with serde_json 1.0.154 or older can still stop on deep nesting under
  the key `$serde_json::private::RawValue` (RUSTSEC-2026-0650) inside the
  sidecar's sandbox.
- The older `cmn` forms of the commands `cmns` has taken over (`cmn dataset`,
  `cmn http`, `cmn capability`) still work for now. A later release removes
  them.
- On macOS, files fetched with `curl` or by `cmns` run without a prompt. A
  file saved by a web browser is checked with Apple online the first time it
  runs; running such a file has not been tested.
- Homebrew and other package managers are not available yet.

## How downloads are verified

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
failed, and changes nothing. There is no spare beta key: if `beta-1` had to be
replaced, you would install a new `cmns` by hand.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Done, or already up to date. |
| `1` | Anything else, such as no network, or a node setup that did not complete. |
| `2` | A mistyped command. |
| `10` | An update is available (`cmns update check`). |
| `11` | The node's programs are installed but the node was not created (`cmns node install`); `cmns node init` creates it. |
| `12` | The sidecar is not running (`cmns sidecar status`). |
| `13` | The sidecar's state could not be read (`cmns sidecar status`). |
| `20` | A verification failed. |
| `30` | Refused; the message says why and what to run next. |
| `40` | The new version failed its check and the one before was switched back (`cmns update apply`, `cmns node upgrade`, `cmns node rollback`). |

`cmns node start`, `stop` and `restart` return the exit code of the node, or
of `launchctl` or `systemctl` when a service is installed.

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
