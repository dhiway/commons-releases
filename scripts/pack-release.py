#!/usr/bin/env python3
"""Packs release archives and lists them, for build-cmns.sh and build-node.sh.

    pack-release.py pack --out DIR --stem STEM --epoch SECONDS \
        --info KEY=VALUE... --member NAME SOURCE MODE...
    pack-release.py sums --out DIR --prefix PREFIX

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


def pack(args):
    meta = {}
    for pair in args.info:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            sys.exit(f"pack-release: --info {pair!r} is not KEY=VALUE")
        meta[key] = value
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        entry(tar, f"{args.stem}/BUILD-INFO.json",
              json.dumps(meta, indent=2).encode() + b"\n", 0o644, args.epoch)
        for name, source, mode in args.member:
            with open(source, "rb") as f:
                entry(tar, f"{args.stem}/{name}", f.read(), int(mode, 8), args.epoch)
    path = os.path.join(args.out, f"{args.stem}.tar.gz")
    with open(path, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz:
        gz.write(raw.getvalue())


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
    args = parser.parse_args()
    (pack if args.command == "pack" else sums)(args)


if __name__ == "__main__":
    main()
