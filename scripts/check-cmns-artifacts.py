#!/usr/bin/env python3
"""Qualify build-cmns output on its native host, without building or signing."""

import argparse
import hashlib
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
PROFILE = "release: lto=true, codegen-units=1, strip=true"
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


def check_header(binary, target):
    """The binary's format and architecture are the target's; read, never run."""
    with binary.open("rb") as stream:
        header = stream.read(32)
    if target == "aarch64-apple-darwin":
        require(len(header) == 32 and header[:4] == b"\xcf\xfa\xed\xfe",
                "expected a thin 64-bit Mach-O")
        cpu, _, kind = struct.unpack_from("<III", header, 4)
        require(cpu == 0x100000C and kind == 2, "expected an arm64 Mach-O executable")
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


def qualify(out, version, commit, target):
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
        require(isinstance(info, dict) and set(info) ==
                {"component", "version", "commit", "target", "build_profile", "rustc"},
                "candidate BUILD-INFO must contain exactly the six required keys; no note")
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
    print(f"qualified: {name} sha256={expected['sha256']} size={expected['size']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--target", choices=TARGETS.values(), required=True)
    arguments = parser.parse_args()
    try:
        qualify(arguments.out.resolve(), arguments.version, arguments.commit, arguments.target)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"check-cmns-artifacts: {error}\n")


if __name__ == "__main__":
    main()
