#!/usr/bin/env python3
"""Qualify build-cmns output on its native host, without building or signing.

    scripts/check-cmns-artifacts.py --out DIR --version V --commit SHA --target T
        [--allow-note] [--team-id TEAM]

When DIR holds NOTARIZATION.json, which notarize-macos.sh writes after it
signs the binaries, it also checks the signatures (check_signature below):
always that each signature verifies strictly, has the hardened runtime, the
identifier network.commons.<binary>, the entitlements of scripts/entitlements/
and the code-directory hash the record names; for a release (notarized true) also that it is a Developer ID
Application signature of TEAM with a secure timestamp. It prints a NOT CHECKED
line for what it cannot check: Apple's acceptance (a bare binary carries no
stapled ticket) and, for a dry run, the identity. Given --team-id, it refuses
output with no NOTARIZATION.json saying notarized true.
"""

import argparse
import hashlib
import json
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
# binary, cmns or the node's, may carry (owner, 2026-12-18).
MACOS_MINIMUM = "26.0"
NOTARIZATION = "NOTARIZATION.json"
ENTITLEMENTS = SCRIPTS / "entitlements"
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


def check_native(binary, target):
    """The format, then static Linux linkage and stripping, with the host's tools."""
    check_header(binary, target)
    if target != "aarch64-apple-darwin":
        for arguments, forbidden in ((["-lW"], "INTERP"), (["-dW"], "(NEEDED)")):
            output = subprocess.check_output(["readelf", *arguments, str(binary)], text=True)
            require(forbidden not in output, f"musl artifact has dynamic dependency: {forbidden}")
    subprocess.run(["bash", str(SCRIPTS / "check-stripped.sh"), str(binary)], check=True)


def check_binary(binary, target, version):
    check_native(binary, target)
    reported = json.loads(subprocess.check_output([str(binary), "version"], text=True))
    require(reported.get("cmns") == version, "binary version differs from requested version")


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
    """The entitlements notarize-macos.sh signs a binary with: its file, or none."""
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


def qualify(out, version, commit, target, allow_note=False, team_id=None):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "commit must be 40 lowercase hex digits")
    require(re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+-]*", version), "unsafe version")
    require(TARGETS.get((platform.system(), platform.machine())) == target,
            "qualification must run on the target's native host")
    subprocess.run([sys.executable, str(SCRIPTS / "check-release-profile.py"), str(out / "src")],
                   check=True)
    assets = json.loads((out / "assets.json").read_text())
    require(set(assets) == {target}, "expected exactly the requested platform in assets.json")
    name = f"cmns-{version}-{target}.tar.gz"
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
    stem = name[:-7]
    with tarfile.open(archive, "r:gz") as bundle, tempfile.TemporaryDirectory() as temporary:
        members = bundle.getmembers()
        require([member.name for member in members] ==
                [f"{stem}/BUILD-INFO.json", f"{stem}/cmns"], "unexpected archive members/order")
        for member, mode in zip(members, (0o644, 0o755)):
            require(member.isfile() and member.mode == mode and member.uid == member.gid == 0
                    and not member.uname and not member.gname and not member.pax_headers,
                    "archive ownership/mode/type/extended headers differ")
        require(members[0].mtime == members[1].mtime, "archive timestamps differ")
        info = json.load(bundle.extractfile(members[0]))
        keys = {"component", "version", "commit", "target", "build_profile", "rustc"}
        if allow_note and isinstance(info, dict) and "note" in info:
            keys.add("note")
        require(isinstance(info, dict) and set(info) == keys,
                "candidate BUILD-INFO must contain exactly the six required keys"
                + (" (and note)" if allow_note else "; no note"))
        for key, value in {"component": "cmns", "version": version, "commit": commit,
                           "target": target, "build_profile": PROFILE}.items():
            require(info.get(key) == value, f"BUILD-INFO {key} mismatch")
        require(isinstance(info.get("rustc"), str) and info["rustc"].startswith("rustc "),
                "BUILD-INFO must identify rustc")
        binary = Path(temporary) / "cmns"
        with bundle.extractfile(members[1]) as source, binary.open("wb") as destination:
            shutil.copyfileobj(source, destination)
        binary.chmod(0o755)
        built = out / "target" / target / "release/cmns"
        require(built.is_file() and digest(built) == digest(binary),
                "archive binary differs from build output")
        check_binary(binary, target, version)
        claim = signing_claim(out, "cmns", name, expected["sha256"], target, ["cmns"])
        check_claim_team(claim, team_id)
        if claim:
            check_signature(binary, "cmns", claim, team_id)
    for line in claim_lines(claim, target):
        print(line)
    print(f"qualified: {name} sha256={expected['sha256']} size={expected['size']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--target", choices=TARGETS.values(), required=True)
    parser.add_argument("--allow-note", action="store_true",
                        help="accept a BUILD-INFO note (a proof or dry run, not a candidate)")
    parser.add_argument("--team-id", help="the Developer ID team a notarised output must carry")
    arguments = parser.parse_args()
    try:
        qualify(arguments.out.resolve(), arguments.version, arguments.commit, arguments.target,
                arguments.allow_note, arguments.team_id)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"check-cmns-artifacts: {error}\n")


if __name__ == "__main__":
    main()
