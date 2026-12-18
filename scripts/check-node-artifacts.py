#!/usr/bin/env python3
"""Qualify build-node.sh output, without building or signing.

    scripts/check-node-artifacts.py --out DIR --version V --commit SHA --target T [--allow-note]
        [--team-id TEAM]

DIR is build-node.sh's --out, with its exported src/ and target/ still in it.
It checks:

- the release profile of src/ and src/sidecar/ (check-release-profile.py);
- assets.json and SHA256SUMS against the archive's bytes, and that DIR holds
  exactly the one archive commons-node-V-T.tar.gz;
- gzip metadata that does not vary (no flags, name or time);
- the archive's members, exactly and in order: BUILD-INFO.json, cmn, cmn-http,
  and on x86_64-unknown-linux-* commons-workbook-runtime/commons-workbook-worker
  (the archive contract of the 2026-12-03 cmns node-install design); each a
  regular file (no link, directory or device), BUILD-INFO.json 0644 and the
  binaries 0755, owned by 0:0 with no names, all with one timestamp, and with
  no PAX extended header except a "path" record equal to the member's
  expected name (Python writes one for a name over 100 bytes);
- BUILD-INFO.json: exactly component "node", version, commit, target,
  build_profile and rustc (and note only with --allow-note, for a proof);
- each binary in the archive is byte for byte the one in target/T/release/,
  and its header is the target's format and architecture; on macOS its
  LC_BUILD_VERSION minos is MACOS_MINIMUM (26.0, release-build-lib.sh);
- on a Linux musl target, that cmn-http's PT_GNU_STACK memsz, which musl
  uses as every thread's default stack size, is at least 8 MiB (DuckDB needs
  it; MUSL_THREAD_STACK below). cmn and the worker carry no DuckDB.

On the target's own host it also checks each binary is stripped and, on
Linux, statically linked, and runs `cmn --version` and `cmn-http --version`,
which must print `cmn V (SHA)` and `cmn-http V (SHA)`. On any other host it
first prints a NOT RUN line naming those checks, and then says "qualified
without the run checks" instead of "qualified". Run it only on trusted build
output: on the native host it runs the binaries.

When DIR holds NOTARIZATION.json (notarize-macos.sh), it checks the record
against the archive and, on a Mac, each binary's signature as
check-cmns-artifacts.py does (its header): with --team-id for a notarised
release. It says plainly what it did not check.
"""

import argparse
import importlib.util
import json
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("cmns_artifacts", SCRIPTS / "check-cmns-artifacts.py")
cmns = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cmns)
require, digest, PROFILE, TARGETS = cmns.require, cmns.digest, cmns.PROFILE, cmns.TARGETS

WORKER = "commons-workbook-runtime/commons-workbook-worker"
INFO_KEYS = {"component", "version", "commit", "target", "build_profile", "rustc"}
# musl gives a thread with no stack size of its own 128 KiB, or the memsz of
# the binary's PT_GNU_STACK when that is larger (up to 8 MiB). DuckDB on such
# a thread crashed at expression depth 100 (T320.246's probe), so cmn-http
# links with -z stack-size=8388608 on musl (commons-node, T320.248).
MUSL_THREAD_STACK = 8 << 20
PT_GNU_STACK = 0x6474E551


def gnu_stack_size(binary):
    """The p_memsz of a little-endian 64-bit ELF's one PT_GNU_STACK, read from
    the program headers so that it is checked on any host."""
    with binary.open("rb") as stream:
        header = stream.read(64)
        require(len(header) == 64, f"{binary.name}: truncated ELF header")
        (phoff,) = struct.unpack_from("<Q", header, 32)
        phentsize, phnum = struct.unpack_from("<HH", header, 54)
        require(phentsize >= 56 and phnum != 0xFFFF,
                f"{binary.name}: unexpected ELF program header table")
        stream.seek(phoff)
        table = stream.read(phentsize * phnum)
    require(len(table) == phentsize * phnum, f"{binary.name}: truncated ELF program headers")
    sizes = [struct.unpack_from("<Q", table, offset + 40)[0]
             for offset in range(0, len(table), phentsize)
             if struct.unpack_from("<I", table, offset)[0] == PT_GNU_STACK]
    require(len(sizes) == 1, f"{binary.name} must carry exactly one PT_GNU_STACK program header")
    return sizes[0]


def check_thread_stack(binary, relative):
    size = gnu_stack_size(binary)
    require(size >= MUSL_THREAD_STACK,
            f"{relative} has PT_GNU_STACK memsz {size}, below {MUSL_THREAD_STACK}: musl then "
            "gives its threads a default stack smaller than the 8 MiB DuckDB needs; it must "
            "link with -z stack-size=8388608 (commons-node T320.248)")


def binaries(target):
    """The archive's binaries for a target, in archive order."""
    names = ["cmn", "cmn-http"]
    if target.startswith("x86_64-unknown-linux-"):
        names.append(WORKER)
    return names


def expected_members(stem, target):
    return [f"{stem}/BUILD-INFO.json"] + [f"{stem}/{name}" for name in binaries(target)]


def qualify(out, version, commit, target, allow_note=False, team_id=None):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "commit must be 40 lowercase hex digits")
    require(re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+-]*", version), "unsafe version")
    native = TARGETS.get((platform.system(), platform.machine())) == target
    for workspace in (out / "src", out / "src" / "sidecar"):
        subprocess.run([sys.executable, str(SCRIPTS / "check-release-profile.py"), str(workspace)],
                       check=True)
    assets = json.loads((out / "assets.json").read_text())
    require(set(assets) == {target}, "expected exactly the requested platform in assets.json")
    stem = f"commons-node-{version}-{target}"
    name = f"{stem}.tar.gz"
    archive = out / name
    require(archive.is_file() and not archive.is_symlink(), "archive must be a regular file")
    expected = {"file": name, "sha256": digest(archive), "size": archive.stat().st_size}
    require(assets[target] == expected, "assets.json platform/file/hash/size mismatch")
    require((out / "SHA256SUMS").read_text() == f"{expected['sha256']}  {name}\n",
            "SHA256SUMS differs from the archive")
    require({path.name for path in out.glob("*.tar.gz")} == {name}, "unexpected archive")
    with archive.open("rb") as stream:
        header = stream.read(10)
    require(header[:4] == b"\x1f\x8b\x08\x00" and header[4:8] == bytes(4),
            "gzip must have no variable flags/name/time")
    claim = cmns.signing_claim(out, "node", name, expected["sha256"], target, binaries(target))
    cmns.check_claim_team(claim, team_id)
    with tarfile.open(archive, "r:gz") as bundle, tempfile.TemporaryDirectory() as temporary:
        members = bundle.getmembers()
        require([member.name for member in members] == expected_members(stem, target),
                f"unexpected archive members/order: {[member.name for member in members]}")
        for member, wanted_name in zip(members, expected_members(stem, target)):
            mode = 0o644 if member.name.endswith("/BUILD-INFO.json") else 0o755
            require(member.isfile(), f"archive member {member.name} is not a regular file")
            require(member.mode == mode, f"archive member {member.name} has mode "
                    f"{member.mode:o}, expected {mode:o}")
            require(member.uid == member.gid == 0 and not member.uname and not member.gname,
                    f"archive member {member.name} ownership differs")
            # A name longer than ustar's 100 bytes (the worker's, from a
            # version of 13 characters) is carried in a PAX "path" record,
            # which is allowed only when it is exactly the expected name.
            require(set(member.pax_headers) <= {"path"}
                    and member.pax_headers.get("path", wanted_name) == wanted_name,
                    f"archive member {member.name} has extended headers "
                    f"{sorted(member.pax_headers)} other than its own path")
        require(len({member.mtime for member in members}) == 1, "archive timestamps differ")
        info = json.load(bundle.extractfile(members[0]))
        keys = INFO_KEYS | ({"note"} if allow_note and isinstance(info, dict) and "note" in info
                            else set())
        require(isinstance(info, dict) and set(info) == keys,
                "BUILD-INFO must contain exactly component, version, commit, target, "
                "build_profile and rustc" + (" (and note)" if allow_note else "; no note"))
        for key, value in {"component": "node", "version": version, "commit": commit,
                           "target": target, "build_profile": PROFILE}.items():
            require(info.get(key) == value, f"BUILD-INFO {key} mismatch")
        require(isinstance(info.get("rustc"), str) and info["rustc"].startswith("rustc "),
                "BUILD-INFO must identify rustc")
        for member, relative in zip(members[1:], binaries(target)):
            binary = Path(temporary) / relative.replace("/", "_")
            with bundle.extractfile(member) as source, binary.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            binary.chmod(0o755)
            built = out / "target" / target / "release" / Path(relative).name
            require(built.is_file() and digest(built) == digest(binary),
                    f"archive {relative} differs from build output")
            if relative == "cmn-http" and target.endswith("-linux-musl"):
                cmns.check_header(binary, target)
                check_thread_stack(binary, relative)
            if not native:
                cmns.check_header(binary, target)
                continue
            cmns.check_native(binary, target)
            if claim:
                cmns.check_signature(binary, relative, claim, team_id)
            if relative in ("cmn", "cmn-http"):
                printed = subprocess.check_output([str(binary), "--version"], text=True).strip()
                wanted = f"{relative} {version} ({commit})"
                require(printed == wanted,
                        f"{relative} --version printed {printed!r}, expected {wanted!r}")
    if native:
        for line in cmns.claim_lines(claim, target):
            print(line)
        print(f"qualified: {name} sha256={expected['sha256']} size={expected['size']}")
    else:
        signature = ", the signatures" if target.endswith("-apple-darwin") else ""
        print(f"NOT RUN on this host: stripping, static linkage and --version{signature} (the "
              f"archive is for {target}); run this check on that host to qualify it fully")
        print(f"qualified without the run checks: {name} sha256={expected['sha256']} "
              f"size={expected['size']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--target", choices=TARGETS.values(), required=True)
    parser.add_argument("--allow-note", action="store_true",
                        help="accept a BUILD-INFO note (a proof build, not a candidate)")
    parser.add_argument("--team-id", help="the Developer ID team a notarised output must carry")
    arguments = parser.parse_args()
    try:
        qualify(arguments.out.resolve(), arguments.version, arguments.commit, arguments.target,
                arguments.allow_note, arguments.team_id)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"check-node-artifacts: {error}\n")


if __name__ == "__main__":
    main()
