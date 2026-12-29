#!/usr/bin/env python3
"""Qualify build-node.sh output, without building or signing.

    scripts/check-node-artifacts.py --out DIR --version V --commit SHA --target T [--allow-note]
        [--team-id TEAM] [--builder-manifest FILE]

DIR is build-node.sh's --out, with its exported src/ and target/ still in it.
For Linux, a trusted builder manifest obtained independently of the archive
can supply build output hashes when target/ stayed on the builder.
It checks:

- the release profile of src/ and src/sidecar/ (check-release-profile.py);
- assets.json and SHA256SUMS against the archive's bytes, and that DIR holds
  exactly the one archive commons-node-V-T.tar.gz;
- gzip metadata that does not vary (no flags, name or time);
- the archive's members, exactly and in order: BUILD-INFO.json, cmn, cmn-http,
  on x86_64-unknown-linux-* commons-workbook-runtime/commons-workbook-worker
  and on Ubuntu, the read-only commons-reader-runtime files
  (the archive contract of the 2026-12-03 cmn node-install design); each a
  regular file (no link, directory or device), BUILD-INFO.json 0644 and the
  main binaries 0755, reader 0555 and reader resources 0444,
  owned by 0:0 with no names, all with one timestamp, and with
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

On the native host it checks stripping. On Linux it checks static musl
linkage or the Ubuntu loader and shared libraries.
It runs `cmn --version` and `cmn-http --version`,
which must print `cmn V (SHA)` and `cmn-http V (SHA)`. On any other host it
first prints a NOT RUN line naming those checks, and then says "qualified
without the run checks" instead of "qualified". Run it only on trusted build
output: on the native host it runs the binaries.

When DIR holds NOTARIZATION.json, verify the record against the archive
and check each binary's signature on macOS.
"""

import argparse
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROFILE = "release: lto=true, codegen-units=1, strip=true"
# MACOS_MINIMUM in release-build-lib.sh: the only minos a macOS release
# binary may carry (owner, 2026-12-18).
MACOS_MINIMUM = "26.0"
NOTARIZATION = "NOTARIZATION.json"
ENTITLEMENTS = SCRIPTS / "entitlements"
GNU = "x86_64-unknown-linux-gnu"
READER = "commons-reader-runtime"
SDK = "capabilities/runtime/crates/commons-capabilities"
EXTENSIONS = ("excel.duckdb_extension", "sqlite_scanner.duckdb_extension")
RESOURCES = ("LICENSES.txt", "SDK-artifacts.json", *EXTENSIONS)
GNU_LIBRARIES = {
    # The GNU C++ binaries can also name the required interpreter in DT_NEEDED.
    "ld-linux-x86-64.so.2",
    "libc.so.6", "libgcc_s.so.1", "libm.so.6", "libstdc++.so.6", "libatomic.so.1",
    "libdl.so.2", "libpthread.so.0", "librt.so.1", "libz.so.1", "libssl.so.3", "libcrypto.so.3",
}
TARGETS = {
    ("Darwin", "arm64"): "aarch64-apple-darwin",
    ("Linux", "x86_64"): "x86_64-unknown-linux-musl",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def macos_minimum(binary, header):
    """The minos of a Mach-O's one macOS LC_BUILD_VERSION, as "X.Y" or "X.Y.Z".

    The same field `otool -l` prints as minos, read from the load commands so
    that it is checked on any host."""
    ncmds, size = struct.unpack_from("<II", header, 16)
    with binary.open("rb") as stream:
        stream.seek(32)
        commands = stream.read(size)
    require(len(commands) == size, f"{binary.name}: truncated Mach-O load commands")
    found, offset = [], 0
    for _ in range(ncmds):
        require(offset + 8 <= size, f"{binary.name}: truncated Mach-O load commands")
        command, length = struct.unpack_from("<II", commands, offset)
        require(length >= 8 and offset + length <= size, f"{binary.name}: bad Mach-O load command")
        if command == 0x24:  # LC_VERSION_MIN_MACOSX, the form before LC_BUILD_VERSION
            found.append(None)
        elif command == 0x32:  # LC_BUILD_VERSION
            require(length >= 24, f"{binary.name}: bad LC_BUILD_VERSION")
            platform_id, minos = struct.unpack_from("<II", commands, offset + 8)
            found.append(minos if platform_id == 1 else None)  # 1: PLATFORM_MACOS
        offset += length
    require(len(found) == 1 and found[0] is not None,
            f"{binary.name} must carry exactly one macOS LC_BUILD_VERSION")
    minos = found[0]
    text = f"{minos >> 16}.{(minos >> 8) & 0xFF}"
    return text + (f".{minos & 0xFF}" if minos & 0xFF else "")


def check_header(binary, target):
    """The binary's format and architecture are the target's, and on macOS its
    minimum is MACOS_MINIMUM; read, never run."""
    with binary.open("rb") as stream:
        header = stream.read(32)
    if target == "aarch64-apple-darwin":
        require(len(header) == 32 and header[:4] == b"\xcf\xfa\xed\xfe",
                "expected a thin 64-bit Mach-O")
        cpu, _, kind = struct.unpack_from("<III", header, 4)
        require(cpu == 0x100000C and kind == 2, "expected an arm64 Mach-O executable")
        minimum = macos_minimum(binary, header)
        require(minimum == MACOS_MINIMUM,
                f"{binary.name} has macOS minimum (minos) {minimum}, expected {MACOS_MINIMUM}: "
                "it was not built with MACOSX_DEPLOYMENT_TARGET from release-build-lib.sh")
    else:
        require(len(header) == 32 and header[:6] == b"\x7fELF\x02\x01",
                "expected a little-endian 64-bit ELF")
        kind, machine = struct.unpack_from("<HH", header, 16)
        require(machine == 62 and kind in (2, 3), "expected an x86_64 ELF executable")


def check_gnu_linkage(program, dynamic):
    loaders = re.findall(r"Requesting program interpreter: ([^\]]+)\]", program)
    require(loaders == ["/lib64/ld-linux-x86-64.so.2"], "unexpected Ubuntu loader")
    needed = re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", dynamic)
    require("libc.so.6" in needed and set(needed) <= GNU_LIBRARIES
            and len(set(needed)) == len(needed) == dynamic.count("(NEEDED)")
            and not re.search(r"\((?:RPATH|RUNPATH)\)", dynamic),
            "unexpected Ubuntu libraries or runtime search paths")


def check_native(binary, target):
    """The format, then target-specific Linux linkage and stripping, with the host's tools."""
    check_header(binary, target)
    if target == GNU:
        check_gnu_linkage(*(subprocess.check_output(["readelf", flag, str(binary)], text=True,
                                                    env={**os.environ, "LC_ALL": "C"})
                            for flag in ("-lW", "-dW")))
    elif target != "aarch64-apple-darwin":
        for arguments, forbidden in ((["-lW"], "INTERP"), (["-dW"], "(NEEDED)")):
            output = subprocess.check_output(["readelf", *arguments, str(binary)], text=True)
            require(forbidden not in output, f"musl artifact has dynamic dependency: {forbidden}")
    subprocess.run(["bash", str(SCRIPTS / "check-stripped.sh"), str(binary)], check=True)


def signing_claim(out, component, name, sha256, target, binaries):
    """NOTARIZATION.json checked against the archive it names, or None without one."""
    path = out / NOTARIZATION
    if not path.exists():
        return None
    claim = json.loads(path.read_text())
    require(isinstance(claim, dict) and isinstance(claim.get("notarized"), bool),
            f"{NOTARIZATION} must say notarized true or false")
    require(target.endswith("-apple-darwin"), f"{NOTARIZATION} beside a non-macOS archive")
    for key, value in {"component": component, "target": target, "archive": name,
                       "sha256": sha256}.items():
        require(claim.get(key) == value, f"{NOTARIZATION} {key} does not match the archive")
    require(isinstance(claim.get("binaries"), dict) and set(claim["binaries"]) == set(binaries),
            f"{NOTARIZATION} must name exactly the archive's binaries")
    require(claim["notarized"] is False or claim.get("status") == "Accepted",
            f"{NOTARIZATION} claims notarisation without an accepted submission")
    return claim


def expected_entitlements(name):
    """The expected entitlements for a signed binary: its file, or none."""
    path = ENTITLEMENTS / f"{Path(name).name}.plist"
    if not path.exists():
        return {}
    with path.open("rb") as stream:
        return plistlib.load(stream)


def codesign_details(binary):
    """codesign's description of a binary's signature: its key=value lines, the
    flags, the authorities in order and the entitlements."""
    text = subprocess.run(["codesign", "-dvvv", str(binary)], check=True, capture_output=True,
                          text=True).stderr
    details, authorities = {}, []
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        if key == "Authority":
            authorities.append(value)
        details.setdefault(key, value)
    flags = details.get("CodeDirectory v", "")
    flags = flags[flags.find("(") + 1:flags.find(")")].split(",") if "(" in flags else []
    xml = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(binary)],
                         check=True, capture_output=True).stdout
    entitlements = plistlib.loads(xml) if xml.strip() else {}
    return details, flags, authorities, entitlements


def check_signature(binary, name, claim, team_id):
    """A signed binary is the one NOTARIZATION.json describes; read, never run."""
    verified = subprocess.run(["codesign", "--verify", "--strict", str(binary)],
                              capture_output=True, text=True)
    require(verified.returncode == 0, f"{name}: the signature does not verify: "
            f"{verified.stderr.strip()}")
    details, flags, authorities, entitlements = codesign_details(binary)
    require("runtime" in flags, f"{name} is not signed with the hardened runtime")
    require(entitlements == expected_entitlements(name),
            f"{name} has entitlements {sorted(entitlements)}, expected "
            f"{sorted(expected_entitlements(name))}")
    identifier = f"network.commons.{Path(name).name}"
    require(details.get("Identifier") == identifier,
            f"{name} is signed as {details.get('Identifier')}, expected {identifier}")
    require(details.get("CDHash") == claim["binaries"][name].get("cdhash"),
            f"{name}'s signature is not the one {NOTARIZATION} records")
    if not claim["notarized"]:
        return
    require("adhoc" not in flags and authorities
            and authorities[0].startswith("Developer ID Application: "),
            f"{name} is not signed with a Developer ID Application identity")
    require(details.get("TeamIdentifier") == team_id,
            f"{name} is signed by team {details.get('TeamIdentifier')}, expected {team_id}")
    require("Timestamp" in details, f"{name}'s signature has no secure timestamp")


def check_claim_team(claim, team_id):
    if team_id:
        require(claim is not None and claim["notarized"] is True,
                f"--team-id {team_id} asks for a notarised release, but there is no "
                f"{NOTARIZATION} saying notarized true")
    if claim and claim["notarized"]:
        require(team_id, f"{NOTARIZATION} claims notarisation: give --team-id to check it against")
        require(claim.get("team_id") == team_id,
                f"{NOTARIZATION} names team {claim.get('team_id')}, expected {team_id}")


def claim_lines(claim, target):
    """What the signature check did not check, said plainly."""
    if claim is None:
        if target.endswith("-apple-darwin"):
            return [f"NOT CHECKED: signature and notarisation (no {NOTARIZATION}: the binaries "
                    f"are as the build left them)"]
        return []
    if claim["notarized"]:
        return [f"NOT CHECKED: Apple's notarisation of the binaries; a bare binary carries no "
                f"stapled ticket and Gatekeeper asks Apple online ({NOTARIZATION} records "
                f"submission {claim.get('submission_id')} as Accepted)"]
    return ["NOT CHECKED: Developer ID identity, team, secure timestamp and notarisation: this "
            "output is a dry run, signed ad hoc and submitted only to a stand-in; it is not a "
            "release"]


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
    if target == GNU:
        names.append(f"{READER}/commons-reader")
    return names


def expected_members(stem, target):
    names = ["BUILD-INFO.json", *binaries(target)]
    if target == GNU:
        names.extend(f"{READER}/{name}" for name in (*RESOURCES, "manifest.json"))
    return [f"{stem}/{name}" for name in names]


def check_reader(bundle, stem, out, commit):
    """Bind every packaged file to the Node export, including the decoded SDK artifacts."""
    prefix = f"{stem}/{READER}/"
    fixture = out / "src" / SDK / "tests/fixtures/readers/extensions"
    with bundle.extractfile(prefix + "manifest.json") as stream:
        manifest = json.load(stream)
    require(isinstance(manifest, dict)
            and manifest.get("schema") == "commons.sidecar.native-reader-package.v1"
            and manifest.get("platform") == "linux_amd64" and manifest.get("engine") == "v2.0.1"
            and manifest.get("nodeSourceHead") == manifest.get("sdkRevision") == commit
            and manifest.get("sdkSource") == SDK, "reader source or platform mismatch")
    inventory = manifest.get("files")
    require(isinstance(inventory, dict) and set(inventory) == {"commons-reader", *RESOURCES},
            "unexpected reader inventory")
    pinned = json.loads((fixture / "manifest.json").read_bytes())
    pinned["artifacts"].sort(key=lambda row: row["uncompressed_path"])
    with bundle.extractfile(prefix + "SDK-artifacts.json") as stream:
        require(manifest.get("pinnedArtifacts") == json.load(stream) == pinned
                and pinned.get("schema") == "commons.native-reader-artifacts.pinned.v1"
                and [row["uncompressed_path"] for row in pinned["artifacts"]]
                == ["linux_amd64/" + name for name in EXTENSIONS], "reader SDK pins differ")
    for name, facts in inventory.items():
        member = bundle.getmember(prefix + name)
        with bundle.extractfile(member) as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        expected = {"sha256": sha, "bytes": member.size, "mode": f"{member.mode:04o}"}
        require(member.size > 0 and facts == expected,
                f"reader inventory mismatch for {name}")
        if name == "LICENSES.txt":
            require(sha == digest(fixture / name), "reader licenses differ")
        elif name in EXTENSIONS:
            row = pinned["artifacts"][EXTENSIONS.index(name)]
            require(sha == row["uncompressed_sha256"] and member.size == row["uncompressed_bytes"],
                    f"reader extension differs from SDK pin for {name}")


def builder_outputs(path, commit, target, archive):
    """Check the release run and return the digests recorded from target/release."""
    require(target in (GNU, "x86_64-unknown-linux-musl"), "builder manifest requires x86-64 Linux")
    record = json.loads(path.read_bytes())
    require(isinstance(record, dict) and record.get("schema") == "commons.builder-manifest.v1"
            and record.get("phase") == "release" and record.get("state") == "ran"
            and record.get("commit") == commit, "wrong builder manifest or source commit")
    runs = record.get("runs")
    require(isinstance(runs, list) and len(runs) == 1 and isinstance(runs[0], dict)
            and runs[0].get("exit") == 0, "builder release did not succeed")
    release = record.get("release")
    require(isinstance(release, dict) and release.get("src_commit") == commit
            and release.get("target") == target and release.get("script") == "scripts/build-node.sh"
            and release.get("script_sha256") == digest(SCRIPTS / "build-node.sh"),
            "builder release source, target or build script mismatch")
    files = release.get("files")
    require(isinstance(files, list) and all(isinstance(row, dict) for row in files),
            "invalid builder files")
    matches = [row for row in files if row.get("name") == archive["file"]]
    require(len(matches) == 1 and matches[0].get("bytes") == archive["size"]
            and matches[0].get("sha256") == archive["sha256"], "builder archive mismatch")
    outputs = release.get("binaries")
    names = [Path(relative).name for relative in binaries(target)]
    require(isinstance(outputs, list) and all(isinstance(row, dict) for row in outputs)
            and [row.get("name") for row in outputs] == names, "builder binary inventory mismatch")
    return {row["name"]: row for row in outputs}


def qualify(out, version, commit, target, allow_note=False, team_id=None, builder_manifest=None):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "commit must be 40 lowercase hex digits")
    require(re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+-]*", version), "unsafe version")
    host = (platform.system(), platform.machine())
    native = TARGETS.get(host) == target or (target == GNU and host == ("Linux", "x86_64"))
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
    outputs = (builder_outputs(builder_manifest, commit, target, expected)
               if builder_manifest is not None else None)
    claim = signing_claim(out, "node", name, expected["sha256"], target, binaries(target))
    check_claim_team(claim, team_id)
    with tarfile.open(archive, "r:gz") as bundle, tempfile.TemporaryDirectory() as temporary:
        members = bundle.getmembers()
        require([member.name for member in members] == expected_members(stem, target),
                f"unexpected archive members/order: {[member.name for member in members]}")
        for member, wanted_name in zip(members, expected_members(stem, target)):
            mode = 0o644 if member.name.endswith("/BUILD-INFO.json") else 0o755
            if wanted_name.startswith(f"{stem}/{READER}/"):
                mode = 0o555 if wanted_name.endswith("/commons-reader") else 0o444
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
        if target == GNU:
            check_reader(bundle, stem, out, commit)
        for member, relative in zip(members[1:], binaries(target)):
            binary = Path(temporary) / relative.replace("/", "_")
            with bundle.extractfile(member) as source, binary.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            binary.chmod(0o755)
            built = out / "target" / target / "release" / Path(relative).name
            if outputs is not None:
                row = outputs[built.name]
                require(row.get("bytes") == binary.stat().st_size
                        and row.get("sha256") == digest(binary),
                        f"archive {relative} differs from builder output")
            if outputs is None or built.exists():
                require(built.is_file() and digest(built) == digest(binary),
                        f"archive {relative} differs from build output")
            if relative == "cmn-http" and target.endswith("-linux-musl"):
                check_header(binary, target)
                check_thread_stack(binary, relative)
            if not native:
                check_header(binary, target)
                continue
            check_native(binary, target)
            if claim:
                check_signature(binary, relative, claim, team_id)
            if relative in ("cmn", "cmn-http"):
                printed = subprocess.check_output([str(binary), "--version"], text=True).strip()
                wanted = f"{relative} {version} ({commit})"
                require(printed == wanted,
                        f"{relative} --version printed {printed!r}, expected {wanted!r}")
                if relative == "cmn":
                    report = json.loads(subprocess.check_output([str(binary), "version", "--json"], text=True))
                    require((report["cmn"], report["client_rev"]) == (version, commit[:7]),
                            "client version or commit mismatch")
    if native:
        for line in claim_lines(claim, target):
            print(line)
        print(f"qualified: {name} sha256={expected['sha256']} size={expected['size']}")
    else:
        signature = ", the signatures" if target.endswith("-apple-darwin") else ""
        print(f"NOT RUN on this host: stripping, linkage and --version{signature} (the "
              f"archive is for {target}); run this check on that host to qualify it fully")
        print(f"qualified without the run checks: {name} sha256={expected['sha256']} "
              f"size={expected['size']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--target", choices=[*TARGETS.values(), GNU], required=True)
    parser.add_argument("--allow-note", action="store_true",
                        help="accept a BUILD-INFO note (a proof build, not a candidate)")
    parser.add_argument("--team-id", help="the Developer ID team a notarised output must carry")
    parser.add_argument("--builder-manifest", type=Path,
                        help="independently obtained Linux release run with build output hashes")
    arguments = parser.parse_args()
    try:
        qualify(arguments.out.resolve(), arguments.version, arguments.commit, arguments.target,
                arguments.allow_note, arguments.team_id, arguments.builder_manifest)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"check-node-artifacts: {error}\n")


if __name__ == "__main__":
    main()
