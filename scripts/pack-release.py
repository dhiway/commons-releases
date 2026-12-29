#!/usr/bin/env python3
"""Packs release archives and lists them, for build-node.sh,
and repacks them after signing, for notarize-macos.sh.

    pack-release.py pack --out DIR --stem STEM --epoch SECONDS \
        --info KEY=VALUE... --member NAME SOURCE MODE...
    pack-release.py sums --out DIR --prefix PREFIX
    pack-release.py repack --archive FILE --from DIR [--note TEXT]

`pack` writes DIR/STEM.tar.gz. Its first member is STEM/BUILD-INFO.json
(mode 0644), the --info pairs in the order given, as indented JSON; then each
--member, in the order given, as the regular file STEM/NAME holding SOURCE's
bytes with octal MODE. Nothing in it varies between runs: every entry is owned
by 0:0 with no user or group name and dated EPOCH (the commit time), the tar
is PAX with no extended headers, and gzip carries no file name and time 0.
No directory, link or device entry is ever written.

`sums` lists every DIR/PREFIX*.tar.gz in DIR/SHA256SUMS (`sha256sum -c`
format) and DIR/assets.json (target -> file, sha256, size), the target being
the file name between PREFIX and `.tar.gz`.

`repack` rewrites an archive `pack` wrote, after its binaries were signed
(notarize-macos.sh): every member keeps its name, order, mode and date, and
each member other than BUILD-INFO.json takes the bytes of the file of the same
base name in DIR. BUILD-INFO.json keeps its bytes, unless --note is given:
then it is rewritten as `pack` writes it, with TEXT as "note" (appended, after
"; ", to a note it already has). It refuses an archive with any entry that is
not a regular file, and a member with no file in DIR. Repacking with unchanged
files gives the archive back byte for byte. The new archive replaces the old
one only once it is completely written.
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile


def entry(tar, name, data, mode, epoch):
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, epoch
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    tar.addfile(info, io.BytesIO(data))


def write(path, entries, epoch):
    """The archive at path: entries (name, bytes, mode) in order, as pack writes them."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data, mode in entries:
            entry(tar, name, data, mode, epoch)
    partial = f"{path}.partial"
    # Keep repacks identical across Python 3.15's change to the gzip default.
    with open(partial, "wb") as f, gzip.GzipFile(
        filename="", mode="wb", fileobj=f, mtime=0, compresslevel=9
    ) as gz:
        gz.write(raw.getvalue())
    os.replace(partial, path)


def info_bytes(meta):
    return json.dumps(meta, indent=2).encode() + b"\n"


def pack(args):
    meta = {}
    for pair in args.info:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            sys.exit(f"pack-release: --info {pair!r} is not KEY=VALUE")
        meta[key] = value
    entries = [(f"{args.stem}/BUILD-INFO.json", info_bytes(meta), 0o644)]
    for name, source, mode in args.member:
        with open(source, "rb") as f:
            entries.append((f"{args.stem}/{name}", f.read(), int(mode, 8)))
    write(os.path.join(args.out, f"{args.stem}.tar.gz"), entries, args.epoch)


def repack(args):
    with tarfile.open(args.archive, "r:gz") as tar:
        members = tar.getmembers()
        if not members or any(not m.isfile() for m in members):
            sys.exit(f"pack-release: {args.archive} holds an entry that is not a regular file")
        if len({m.mtime for m in members}) != 1:
            sys.exit(f"pack-release: {args.archive}'s entries are not all dated alike")
        entries = []
        for m in members:
            if m.name.endswith("/BUILD-INFO.json"):
                data = tar.extractfile(m).read()
                if args.note:
                    meta = json.loads(data)
                    meta["note"] = f"{meta['note']}; {args.note}" if meta.get("note") else args.note
                    data = info_bytes(meta)
            else:
                source = os.path.join(args.source, os.path.basename(m.name))
                if not os.path.isfile(source):
                    sys.exit(f"pack-release: no file {source} for member {m.name}")
                with open(source, "rb") as f:
                    data = f.read()
            entries.append((m.name, data, m.mode))
    write(args.archive, entries, members[0].mtime)


def sums(args):
    names = sorted(n for n in os.listdir(args.out)
                   if n.startswith(args.prefix) and n.endswith(".tar.gz"))
    lines, assets = [], {}
    for n in names:
        with open(os.path.join(args.out, n), "rb") as f:
            data = f.read()
        digest = hashlib.sha256(data).hexdigest()
        lines.append(f"{digest}  {n}\n")
        assets[n[len(args.prefix):-len(".tar.gz")]] = {"file": n, "sha256": digest, "size": len(data)}
    with open(os.path.join(args.out, "SHA256SUMS"), "w") as f:
        f.write("".join(lines))
    with open(os.path.join(args.out, "assets.json"), "w") as f:
        f.write(json.dumps(assets, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("pack")
    p.add_argument("--out", required=True)
    p.add_argument("--stem", required=True)
    p.add_argument("--epoch", type=int, required=True)
    p.add_argument("--info", action="append", default=[])
    p.add_argument("--member", nargs=3, action="append", default=[],
                   metavar=("NAME", "SOURCE", "MODE"))
    s = commands.add_parser("sums")
    s.add_argument("--out", required=True)
    s.add_argument("--prefix", required=True)
    r = commands.add_parser("repack")
    r.add_argument("--archive", required=True)
    r.add_argument("--from", dest="source", required=True)
    r.add_argument("--note")
    args = parser.parse_args()
    {"pack": pack, "sums": sums, "repack": repack}[args.command](args)


if __name__ == "__main__":
    main()
