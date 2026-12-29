#!/usr/bin/env python3
"""Node archive regressions: check-node-artifacts.py and build-node.sh.

Compiles small C fixtures, never Rust. build-node.sh runs end to end with a
stand-in `cargo` first on PATH, which "builds" those fixtures where cargo
would put cmn, cmn-http and the workbook worker.
"""

import gzip
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("node_artifacts", SCRIPTS / "check-node-artifacts.py")
node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(node)
PROFILE = "[profile.release]\nlto = true\ncodegen-units = 1\nstrip = true\n"
COMMIT = "2" * 40
VERSION = "0.9.49"
HOST = node.TARGETS.get((node.platform.system(), node.platform.machine()))
OTHER = "x86_64-unknown-linux-musl" if HOST == "aarch64-apple-darwin" else "aarch64-apple-darwin"
# A Linux fixture stands in for a static musl cmn-http, whose thread stack the
# check requires (node.MUSL_THREAD_STACK).
LINUX_FIXTURE_FLAGS = ["-static", f"-Wl,-z,stack-size={node.MUSL_THREAD_STACK}"]
FIXTURE = r'''#include <libgen.h>
#include <stdio.h>
#include <string.h>
#include "v.h"
#ifndef LEAK
#define LEAK ""
#endif
#ifndef CLIENT_COMMIT
#define CLIENT_COMMIT COMMIT
#endif
int main(int c, char **v) {
  if (c == 2 && !strcmp(v[1], "--version")) { printf("%s %s (%s)\n", basename(v[0]), VERSION, COMMIT); return 0; }
  if (c == 3 && !strcmp(v[1], "version") && !strcmp(v[2], "--json")) {
    printf("{\"cmn\":\"%s\",\"client_rev\":\"%.7s\"}\n", VERSION, CLIENT_COMMIT); return 0;
  }
  if (c == 2 && !strcmp(v[1], "--leak")) { puts(LEAK); return 0; }
  return 1;
}
'''


def compile_fixture(directory, output, version, commit, client_commit=None):
    """A stripped executable that prints `<its name> <version> (<commit>)` for --version."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "v.h").write_text(f'#define VERSION "{version}"\n#define COMMIT "{commit}"\n')
    if client_commit is not None:
        with (directory / "v.h").open("a") as header:
            header.write(f'#define CLIENT_COMMIT "{client_commit}"\n')
    (directory / "fixture.c").write_text(FIXTURE)
    compiler = ["cc", *LINUX_FIXTURE_FLAGS] if node.platform.system() == "Linux" else [
        "cc", f"-mmacosx-version-min={node.MACOS_MINIMUM}"]
    subprocess.run([*compiler, "-O1", str(directory / "fixture.c"), "-o", str(output)], check=True)
    subprocess.run(["strip", str(output)], check=True)


def macho_header(minos, platform_id=1):
    """An arm64 Mach-O executable header with one LC_BUILD_VERSION; not runnable."""
    major, minor = (int(part) for part in minos.split("."))
    header = bytearray(32 + 24)
    header[:4] = b"\xcf\xfa\xed\xfe"
    struct.pack_into("<IIIII", header, 4, 0x100000C, 0, 2, 1, 24)
    struct.pack_into("<IIIIII", header, 32, 0x32, 24, platform_id, major << 16 | minor << 8,
                     27 << 16, 0)
    return bytes(header)


def elf_header(stacks=(node.MUSL_THREAD_STACK,)):
    """An x86_64 ELF executable header and program header table holding a
    PT_LOAD and a PT_GNU_STACK of each memsz in stacks; not runnable."""
    types = [(1, 0)] + [(node.PT_GNU_STACK, size) for size in stacks]
    data = bytearray(64 + 56 * len(types))
    data[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<HH", data, 16, 2, 62)
    struct.pack_into("<Q", data, 32, 64)
    struct.pack_into("<HH", data, 54, 56, len(types))
    for index, (kind, memsz) in enumerate(types):
        struct.pack_into("<I", data, 64 + 56 * index, kind)
        struct.pack_into("<Q", data, 64 + 56 * index + 40, memsz)
    return bytes(data)


def fake_header(target):
    """A header that check_header accepts for a target; not runnable."""
    if target == "aarch64-apple-darwin":
        return macho_header(node.MACOS_MINIMUM)
    return elf_header()


def clean_environment(**extra):
    environment = {key: value for key, value in os.environ.items()
                   if key not in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_INCREMENTAL",
                                  "CARGO_BUILD_INCREMENTAL")
                   and not key.startswith("CARGO_PROFILE_RELEASE_")}
    environment.update(extra)
    return environment


@unittest.skipIf(HOST is None, "no release target for this host")
class NodeArchiveChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.fixture.name) / "fixture"
        compile_fixture(Path(cls.fixture.name), cls.binary, VERSION, COMMIT)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        cargo_home = self.root / "cargo-home"
        cargo_home.mkdir()
        environment = patch.dict(os.environ, CARGO_HOME=str(cargo_home))
        environment.start()
        self.addCleanup(environment.stop)
        self.out = self.root / "out"
        for workspace in ("src", "src/sidecar"):
            (self.out / workspace).mkdir(parents=True)
            (self.out / workspace / "Cargo.toml").write_text(PROFILE)
        self.use(HOST)

    def use(self, target, version=VERSION):
        """Build output for target: real fixtures on the host, headers elsewhere."""
        self.target, self.version = target, version
        self.stem = f"commons-node-{version}-{target}"
        self.info = dict(component="node", version=version, commit=COMMIT, target=target,
                         build_profile=node.PROFILE, rustc="rustc TEST fixture")
        binary = self.binary
        if target == HOST and version != VERSION:
            binary = self.root / f"fixture-{version}"
            compile_fixture(self.root / f"fixture-{version}-src", binary, version, COMMIT)
        release = self.out / "target" / target / "release"
        release.mkdir(parents=True, exist_ok=True)
        for relative in node.binaries(target):
            built = release / Path(relative).name
            if target == HOST:
                shutil.copyfile(binary, built)
            else:
                built.write_bytes(fake_header(target))
        self.pack()

    def members(self):
        release = self.out / "target" / self.target / "release"
        return [(name, release / Path(name).name, 0o755) for name in node.binaries(self.target)]

    def pack(self, members=None, link=None, mode=None, extra=None, pax=None):
        """Pack with the build's own packer; any mutation is written by hand.

        pax is (member name, PAX records) to set on that member."""
        members = self.members() if members is None else members
        for old in self.out.glob("*.tar.gz"):
            old.unlink()
        if link is None and mode is None and extra is None and pax is None:
            command = [sys.executable, str(SCRIPTS / "pack-release.py"), "pack", "--out",
                       str(self.out), "--stem", self.stem, "--epoch", "1234"]
            for key, value in self.info.items():
                command += ["--info", f"{key}={value}"]
            for name, source, member_mode in members:
                command += ["--member", name, str(source), f"{member_mode:o}"]
            subprocess.run(command, check=True)
        else:
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as bundle:
                entries = [("BUILD-INFO.json", json.dumps(self.info).encode(), 0o644)]
                entries += [(name, Path(source).read_bytes(), member_mode)
                            for name, source, member_mode in members]
                entries += extra or []
                for name, data, member_mode in entries:
                    member = tarfile.TarInfo(f"{self.stem}/{name}")
                    member.size, member.mode, member.mtime = len(data), member_mode, 1234
                    if name == mode:
                        member.mode = 0o775
                    if name == link:
                        member.type, member.linkname, member.size = tarfile.SYMTYPE, "../cmn", 0
                    if pax and name == pax[0]:
                        member.pax_headers = dict(pax[1])
                    bundle.addfile(member, io.BytesIO(data))
            with (self.out / f"{self.stem}.tar.gz").open("wb") as stream:
                with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as compressed:
                    compressed.write(raw.getvalue())
        subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"), "sums", "--out",
                        str(self.out), "--prefix", f"commons-node-{self.version}-"], check=True)

    def qualify(self, **options):
        node.qualify(self.out, self.version, COMMIT, self.target, **options)

    def test_valid_host_archive_runs_both_versions(self):
        with patch.object(node.subprocess, "check_output",
                          wraps=node.subprocess.check_output) as spy:
            self.qualify()
        ran = [(Path(call.args[0][0]).name, call.args[0][1:])
               for call in spy.call_args_list]
        versions = [(name, args) for name, args in ran if name != "readelf"]
        self.assertEqual(versions, [("cmn", ["--version"]),
                                   ("cmn", ["version", "--json"]),
                                   ("cmn-http", ["--version"])])
        linkage = [(args[0], Path(args[1]).name) for name, args in ran if name == "readelf"]
        expected_linkage = [] if self.target == "aarch64-apple-darwin" else [
            (flag, binary.replace("/", "_"))
            for binary in node.binaries(self.target) for flag in ("-lW", "-dW")
        ]
        self.assertEqual(linkage, expected_linkage)

    def test_archive_refuses_client_commit_mismatch_with_correct_node_version(self):
        binary = self.out / "target" / self.target / "release" / "cmn"
        compile_fixture(self.root / "wrong-client", binary, VERSION, COMMIT,
                        client_commit="3" * 40)
        node.check_native(binary, self.target)
        self.assertEqual(subprocess.check_output([str(binary), "--version"], text=True).strip(),
                         f"cmn {VERSION} ({COMMIT})")
        self.assertEqual(json.loads(subprocess.check_output(
            [str(binary), "version", "--json"], text=True)),
            {"cmn": VERSION, "client_rev": "3333333"})
        # Repack the same built bytes with fresh checksums, so the real
        # qualifier must reject client identity rather than archive integrity.
        self.pack()
        with self.assertRaisesRegex(ValueError, "client version or commit mismatch"):
            self.qualify()

    def test_valid_archive_for_another_host_is_read_not_run(self):
        self.use(OTHER)
        output = io.StringIO()
        with patch("sys.stdout", output):
            self.qualify()
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith("NOT RUN on this host: stripping, linkage and "
                                            "--version"), lines)
        self.assertTrue(lines[1].startswith("qualified without the run checks: "), lines)
        self.assertFalse(any(line.startswith("qualified:") for line in lines), lines)

    def test_long_version_worker_path_in_a_pax_record_qualifies(self):
        # 13 characters take the worker's member name past ustar's 100 bytes,
        # so the build's packer writes a PAX "path" record for it.
        self.use("x86_64-unknown-linux-musl", version="0.10.0-beta.1")
        with tarfile.open(self.out / f"{self.stem}.tar.gz") as bundle:
            worker = bundle.getmembers()[-1]
        self.assertGreater(len(worker.name.encode()), 100)
        self.assertEqual(worker.pax_headers, {"path": f"{self.stem}/{node.WORKER}"})
        with patch("sys.stdout", io.StringIO()):
            self.qualify()

    def test_pax_path_other_than_the_member_name_is_refused(self):
        self.pack(pax=("cmn", {"path": f"{self.stem}/cmn-other"}))
        with self.assertRaisesRegex(ValueError, "unexpected archive members/order"):
            self.qualify()

    def test_pax_record_other_than_path_is_refused(self):
        for records in ({"comment": "x"}, {"path": f"{self.stem}/cmn", "comment": "x"},
                        {"mtime": "1234"}):
            with self.subTest(records=records):
                self.pack(pax=("cmn", records))
                with self.assertRaisesRegex(ValueError, "cmn has extended headers"):
                    self.qualify()

    def test_musl_cmn_http_thread_stack_below_8_mib_refused(self):
        # Read from the program headers, so checked on any host; the archive
        # is treated as another host's so that no fixture header is run.
        target = "x86_64-unknown-linux-musl"
        self.use(target)
        release = self.out / "target" / target / "release"
        stack = node.MUSL_THREAD_STACK
        cases = (
            ("cmn-http", (stack,), None),
            ("cmn-http", (2 * stack,), None),
            ("cmn", (0,), None),
            ("commons-workbook-worker", (0,), None),
            ("cmn-http", (0,), "cmn-http has PT_GNU_STACK memsz 0, below 8388608"),
            ("cmn-http", (128 << 10,), "memsz 131072, below 8388608"),
            ("cmn-http", (stack - 1,), "memsz 8388607, below 8388608"),
            ("cmn-http", (), "exactly one PT_GNU_STACK"),
            ("cmn-http", (stack, stack), "exactly one PT_GNU_STACK"),
        )
        for name, stacks, refusal in cases:
            with self.subTest(name=name, stacks=stacks):
                for relative in node.binaries(target):
                    (release / Path(relative).name).write_bytes(elf_header())
                (release / name).write_bytes(elf_header(stacks))
                self.pack()
                with patch.object(node.platform, "system", return_value="TEST"), \
                        patch("sys.stdout", io.StringIO()):
                    if refusal is None:
                        self.qualify()
                    else:
                        with self.assertRaisesRegex(ValueError, refusal):
                            self.qualify()

    def test_ubuntu_reader_binds_manifest_and_files_to_exported_sdk(self):
        self.use(node.GNU)
        fixture = self.out / "src" / node.SDK / "tests/fixtures/readers/extensions"
        fixture.mkdir(parents=True)
        release = self.out / "target" / node.GNU / "release"
        artifacts = []
        for name in node.EXTENSIONS:
            path = release / name
            path.write_bytes(name.encode())
            artifacts.append(dict(uncompressed_path="linux_amd64/" + name,
                                  uncompressed_sha256=node.digest(path),
                                  uncompressed_bytes=path.stat().st_size))
        pinned = dict(schema="commons.native-reader-artifacts.pinned.v1", artifacts=artifacts)
        (fixture / "manifest.json").write_text(json.dumps({**pinned, "artifacts": artifacts[::-1]}))
        (release / "SDK-artifacts.json").write_text(json.dumps(pinned))
        (release / "LICENSES.txt").write_text("fixture")
        shutil.copyfile(release / "LICENSES.txt", fixture / "LICENSES.txt")
        members = self.members()[:-1] + [(f"{node.READER}/{name}", release / name,
                                          0o555 if name == "commons-reader" else 0o444)
                                         for name in ("commons-reader", *node.RESOURCES)]
        files = {path.name: dict(sha256=node.digest(path), bytes=path.stat().st_size,
                                 mode=f"{mode:04o}") for _, path, mode in members[3:]}
        manifest = dict(schema="commons.sidecar.native-reader-package.v1", platform="linux_amd64",
                        engine="v2.0.1", nodeSourceHead=COMMIT, sdkRevision=COMMIT,
                        sdkSource=node.SDK, files=files, pinnedArtifacts=pinned)
        record = release / "manifest.json"
        members.append((f"{node.READER}/manifest.json", record, 0o444))

        def check(entries=members, **options):
            record.write_text(json.dumps(manifest))
            self.pack(members=entries, **options)
            with patch.object(node.platform, "system", return_value="TEST"), \
                    patch("sys.stdout", io.StringIO()):
                self.qualify()

        check()
        with self.assertRaisesRegex(ValueError, "unexpected archive members"):
            check(members[:-1])
        with self.assertRaisesRegex(ValueError, "mode"):
            check(mode=members[-2][0])
        with patch.dict(manifest, sdkRevision="0" * 40), self.assertRaisesRegex(ValueError, "source"):
            check()
        with self.assertRaisesRegex(ValueError, "not a regular"):
            check(link=members[-2][0])
        name = node.EXTENSIONS[0]
        changed = release / name
        changed.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "reader inventory"):
            check()
        files[name].update(sha256=node.digest(changed), bytes=changed.stat().st_size)
        with self.assertRaisesRegex(ValueError, "differs from SDK pin"):
            check()

    def test_ubuntu_linkage_requires_system_loader_and_only_host_libraries(self):
        loader = "[Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]"
        needed = "(NEEDED) Shared library: [libc.so.6]"
        node.check_gnu_linkage(loader, needed + "\n(NEEDED) Shared library: [libstdc++.so.6]")
        dependency = "(NEEDED) Shared library: [ld-linux-x86-64.so.2]"
        linked = needed + "\n" + dependency
        node.check_gnu_linkage(loader, linked)
        for program, dynamic in [("", needed), (loader + loader, needed),
                                 (loader, dependency), (loader, linked + "\n" + dependency),
                                 (loader, linked.replace("ld-linux", "/tmp/ld-linux")),
                                 (loader, linked.replace("x86-64.so.2", "aarch64.so.1")),
                                 (loader.replace("lib64", "tmp"), needed),
                                 (loader, ""), (loader, needed + "\n(NEEDED) [libduckdb.so]"),
                                 (loader, needed + "\n(RPATH) [/tmp]"),
                                 (loader, needed + "\n(RUNPATH) [/tmp]")]:
            with self.subTest(program=program, dynamic=dynamic), self.assertRaises(ValueError):
                node.check_gnu_linkage(program, dynamic)

    def test_builder_manifest_checks_original_binaries_even_after_repack(self):
        self.use("x86_64-unknown-linux-musl")
        release = self.out / "target" / self.target / "release"
        archive = self.out / f"{self.stem}.tar.gz"

        def entry(path):
            return dict(name=path.name, bytes=path.stat().st_size, sha256=node.digest(path))

        paths = [release / Path(name).name for name in node.binaries(self.target)]
        for path in paths:
            path.write_bytes(elf_header((node.MUSL_THREAD_STACK,)))
        self.pack()
        build = dict(src_commit=COMMIT, target=self.target, script="scripts/build-node.sh",
                     script_sha256=node.digest(SCRIPTS / "build-node.sh"),
                     files=[entry(archive)], binaries=[entry(path) for path in paths])
        record = dict(schema="commons.builder-manifest.v1", phase="release", state="ran",
                      commit=COMMIT, runs=[dict(exit=0)], release=build)
        manifest = self.root / "builder.json"

        def check():
            manifest.write_text(json.dumps(record))
            with patch.object(node.platform, "system", return_value="TEST"), \
                    patch("sys.stdout", io.StringIO()):
                self.qualify(builder_manifest=manifest)

        moved = self.root / "saved"
        release.rename(moved)
        check()
        with self.assertRaisesRegex(ValueError, "differs from build output"):
            self.qualify()
        for key, wrong in (("src_commit", "3" * 40), ("target", "other"),
                           ("script_sha256", "0" * 64), ("binaries", build["binaries"][:-1])):
            with self.subTest(key=key), patch.dict(build, {key: wrong}), \
                    self.assertRaisesRegex(ValueError, "builder"):
                check()
        with patch.dict(record, runs=[dict(exit=1)]), self.assertRaisesRegex(ValueError, "succeed"):
            check()
        moved.rename(release)
        paths[-1].write_bytes(paths[-1].read_bytes() + b"changed")
        self.pack()
        release.rename(moved)
        with self.assertRaisesRegex(ValueError, "builder archive mismatch"):
            check()
        build["files"] = [entry(archive)]
        with self.assertRaisesRegex(ValueError, "worker differs from builder output"):
            check()

    def test_member_set_follows_the_target(self):
        self.assertEqual(node.binaries("aarch64-apple-darwin"), ["cmn", "cmn-http"])
        self.assertEqual(node.binaries("x86_64-unknown-linux-musl"),
                         ["cmn", "cmn-http", "commons-workbook-runtime/commons-workbook-worker"])

    def test_wrong_member_set(self):
        worker = ("commons-workbook-runtime/commons-workbook-worker",
                  self.out / "target" / self.target / "release" / "cmn", 0o755)
        complete = self.members()
        cases = {
            "missing cmn-http": [m for m in complete if m[0] != "cmn-http"],
            "reordered": list(reversed(complete)),
            "extra member": complete + [("README", complete[0][1], 0o644)],
            "worker on the wrong target or missing":
                [m for m in complete if "worker" not in m[0]] if "linux" in self.target
                else complete + [worker],
        }
        for case, members in cases.items():
            with self.subTest(case=case):
                self.pack(members=members)
                with self.assertRaisesRegex(ValueError, "unexpected archive members/order"):
                    self.qualify()

    def test_link_member(self):
        for name in ("cmn", "cmn-http"):
            with self.subTest(name=name):
                self.pack(link=name)
                with self.assertRaisesRegex(ValueError, f"{name} is not a regular file"):
                    self.qualify()

    def test_wrong_mode(self):
        for name in ("BUILD-INFO.json", "cmn", "cmn-http"):
            with self.subTest(name=name):
                self.pack(mode=name)
                with self.assertRaisesRegex(ValueError, f"{name} has mode 775"):
                    self.qualify()

    def test_mismatched_build_info(self):
        original = dict(self.info)
        for key in ("component", "version", "commit", "target", "build_profile", "rustc"):
            with self.subTest(key=key):
                self.info = dict(original, **{key: "wrong"})
                self.pack()
                with self.assertRaisesRegex(ValueError, "BUILD-INFO"):
                    self.qualify()
        self.info = dict(original, component="cmns")
        self.pack()
        with self.assertRaisesRegex(ValueError, "BUILD-INFO component"):
            self.qualify()

    def test_note_only_for_a_proof(self):
        self.info["note"] = "TEST proof only"
        self.pack()
        with self.assertRaisesRegex(ValueError, "no note"):
            self.qualify()
        self.qualify(allow_note=True)
        self.info["unknown"] = "x"
        self.pack()
        with self.assertRaisesRegex(ValueError, "BUILD-INFO must contain exactly"):
            self.qualify(allow_note=True)

    def test_binary_reports_another_commit(self):
        other = self.root / "other"
        compile_fixture(self.root / "other-src", other, VERSION, "3" * 40)
        release = self.out / "target" / self.target / "release"
        shutil.copyfile(other, release / "cmn-http")
        self.pack()
        with self.assertRaisesRegex(ValueError, "cmn-http --version printed"):
            self.qualify()

    def test_archive_binary_differs_from_build(self):
        (self.out / "target" / self.target / "release" / "cmn").write_bytes(b"other build")
        with self.assertRaisesRegex(ValueError, "cmn differs from build output"):
            self.qualify()

    def test_sidecar_profile_weakened(self):
        (self.out / "src/sidecar/Cargo.toml").write_text(PROFILE + "opt-level = 0\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.qualify()

    def test_checksums_and_assets(self):
        (self.out / "SHA256SUMS").write_text("0" * 64 + f"  {self.stem}.tar.gz\n")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            self.qualify()


STAND_IN_CARGO = r'''#!/bin/sh
# A stand-in cargo: answers metadata from the workspace it runs in and "builds"
# a stripped C fixture where cargo would put each binary. As the node's
# build.rs does, the commit comes from `git rev-parse HEAD` if any repository
# is found, else from SOURCE_COMMIT.
case "$1" in
  metadata)
    if [ -f cmn-http/SOURCE_COMMIT ]; then name=cmn-http; v=$(cat VERSION); else name=commons-node-cli; v=$(cat VERSION); fi
    printf '{"packages": [{"name": "%s", "version": "%s"}]}\n' "$name" "$v" ;;
  build)
    t='' p='' reader='' feature=''
    while [ $# -gt 0 ]; do
      case "$1" in
        --target) t=$2 ;;
        -p) p=$2 ;;
        --bin) [ "$2" != commons-reader ] || reader=commons-reader ;;
        --features) feature=$2 ;;
      esac
      shift
    done
    out="$CARGO_TARGET_DIR/$t/release"
    mkdir -p "$out" "$CARGO_TARGET_DIR/fixture-$p"
    case "$p" in
      commons-node-cli) crate=crates/cli bins=cmn ;;
      cmn-http)
        crate=cmn-http bins="cmn-http commons-workbook-worker $reader"
        if [ -n "$reader" ]; then [ "$feature" = native-readers ] || exit 2; fi ;;
      *) echo "stand-in cargo: unexpected package $p" >&2; exit 2 ;;
    esac
    commit=$(git -C "$crate" rev-parse HEAD 2>/dev/null || tr -d '[:space:]' < "$crate/SOURCE_COMMIT")
    printf '#define VERSION "%s"\n#define COMMIT "%s"\n' "$(cat VERSION)" "$commit" > "$CARGO_TARGET_DIR/fixture-$p/v.h"
    [ -z "${FIXTURE_CLIENT_REV:-}" ] || printf '#define CLIENT_COMMIT "%s"\n' "$FIXTURE_CLIENT_REV" >> "$CARGO_TARGET_DIR/fixture-$p/v.h"
    # A build path the compiler failed to remap, when the test asks for one.
    [ -z "${FIXTURE_LEAK:-}" ] || printf '#define LEAK "%s"\n' "$FIXTURE_LEAK" >> "$CARGO_TARGET_DIR/fixture-$p/v.h"
    cp "$FIXTURE_C" "$CARGO_TARGET_DIR/fixture-$p/fixture.c"
    # As the cc crate does for a build script: the compiler gets the absolute
    # source path and CFLAGS_<target>, or CXXFLAGS_<target> for C++ (cmn-http's
    # DuckDB is C++). With FIXTURE_FILE_MACRO, --leak prints __FILE__, as
    # DuckDB's ALWAYS_ASSERT embeds it in a release build.
    tu=$(printf '%s' "$t" | tr - _)
    compiler=cc lang=c flags_var=CFLAGS_$tu
    [ "$p" != cmn-http ] || compiler=c++ lang=c++ flags_var=CXXFLAGS_$tu
    eval "flags=\${$flags_var:-}"
    [ -z "${FIXTURE_FILE_MACRO:-}" ] || flags="$flags -DLEAK=__FILE__"
    [ -z "${FIXTURE_UNSTRIPPED:-}" ] || flags="$flags -g"
    for b in $bins; do
      $compiler -x $lang $FIXTURE_CFLAGS $flags -O1 "$CARGO_TARGET_DIR/fixture-$p/fixture.c" -o "$out/$b"
      if [ -z "${FIXTURE_UNSTRIPPED:-}" ]; then strip "$out/$b"; fi
    done ;;
  *) echo "stand-in cargo: unexpected $*" >&2; exit 2 ;;
esac
'''


def git(directory, *arguments):
    subprocess.run(["git", "-c", "user.name=TEST", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", *arguments], cwd=directory, check=True,
                   capture_output=True)


@unittest.skipIf(HOST is None, "no release target for this host")
class BuildNodeScript(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # The root is itself a repository, so an --out inside it is enclosed by
        # one whose commit is not the source's (as dist/ in this repository is).
        self.root = Path(temporary.name)
        git(self.root, "init", "-q")
        (self.root / "outer.txt").write_text("the enclosing repository\n")
        git(self.root, "add", "outer.txt")
        git(self.root, "commit", "-qm", "outer")
        self.src = self.root / "node"
        self.tools = self.root / "tools"
        self.tools.mkdir()
        (self.tools / "cargo").write_text(STAND_IN_CARGO)
        (self.tools / "cargo").chmod(0o755)
        (self.tools / "fixture.c").write_text(FIXTURE)
        (self.root / "cargo-home").mkdir()

    def source(self, sidecar_version=VERSION, export_subst=True):
        files = {
            "Cargo.toml": PROFILE, "VERSION": VERSION, "crates/cli/SOURCE_COMMIT": "$Format:%H$\n",
            "sidecar/Cargo.toml": PROFILE, "sidecar/VERSION": sidecar_version,
            "sidecar/cmn-http/SOURCE_COMMIT": "$Format:%H$\n",
        }
        if export_subst:
            files[".gitattributes"] = ("crates/cli/SOURCE_COMMIT export-subst\n"
                                       "sidecar/cmn-http/SOURCE_COMMIT export-subst\n")
        files["crates/cmns/SOURCE_COMMIT"] = "$Format:%H$\n"
        if export_subst:
            files[".gitattributes"] += "crates/cmns/SOURCE_COMMIT export-subst\n"
        for name, text in files.items():
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_text(text)
        git(self.src, "init", "-q")
        git(self.src, "add", *files)
        git(self.src, "commit", "-qm", "a node")
        return subprocess.run(["git", "-C", str(self.src), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def build(self, out=None, tools=None, target=HOST, **extra):
        # On Linux the script wants musl-gcc, a C++ compiler for musl and that
        # toolchain's linker unless they are named; the host's stand in.
        toolchain = {f"{v}_{t}_unknown_linux_musl": c for t in ("x86_64", "aarch64")
                     for v, c in (("CC", "cc"), ("CXX", "c++"))}
        toolchain.update({f"CARGO_TARGET_{t}_UNKNOWN_LINUX_MUSL_LINKER": "cc"
                          for t in ("X86_64", "AARCH64")})
        environment = clean_environment(**{**toolchain, **extra},
            PATH=os.pathsep.join([*(str(t) for t in tools or []), str(self.tools),
                                  os.environ["PATH"]]),
            CARGO_HOME=str(self.root / "cargo-home"),
            FIXTURE_C=str(self.tools / "fixture.c"),
            FIXTURE_CFLAGS=" ".join(LINUX_FIXTURE_FLAGS) if node.platform.system() == "Linux"
            else "")
        environment = {key: value for key, value in environment.items() if value is not None}
        return subprocess.run(["bash", str(SCRIPTS / "build-node.sh"), "--src", str(self.src),
                               "--commit", "HEAD", *(["--target", target] if target else []),
                               "--out", str(out or self.root / "dist/out")],
                              env=environment, capture_output=True, text=True)

    def test_builds_an_archive_the_check_qualifies(self):
        # The stand-in's compiler reads MACOSX_DEPLOYMENT_TARGET, as rustc and
        # the cc crate do; on a Mac the check then refuses any minimum but the
        # release's, so the script must set it whatever the caller set.
        commit = self.source()
        for n, caller in enumerate((None, "15.0")):
            with self.subTest(MACOSX_DEPLOYMENT_TARGET=caller):
                out = self.root / f"dist/out{n}"
                result = self.build(out=out, MACOSX_DEPLOYMENT_TARGET=caller)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with patch.dict(os.environ, CARGO_HOME=str(self.root / "cargo-home")):
                    node.qualify(out, VERSION, commit, HOST)
                with tarfile.open(out / f"commons-node-{VERSION}-{HOST}.tar.gz") as bundle:
                    info = json.load(bundle.extractfile(
                        f"commons-node-{VERSION}-{HOST}/BUILD-INFO.json"))
                self.assertEqual(info["commit"], commit)

    def test_build_refuses_a_client_commit_mismatch(self):
        commit = self.source()
        wrong = "0" * 40 if commit != "0" * 40 else "1" * 40
        result = self.build(FIXTURE_CLIENT_REV=wrong)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("client version or commit mismatch", result.stderr)
        binary = self.root / "dist/out/target" / HOST / "release/cmn"
        node.check_native(binary, HOST)
        self.assertEqual(subprocess.check_output([str(binary), "--version"], text=True).strip(),
                         f"cmn {VERSION} ({commit})")
        self.assertFalse(list((self.root / "dist/out").glob("*.tar.gz")))

    def test_refuses_a_binary_naming_out_by_either_path(self):
        # --out is reached through a symbolic link, as /tmp is on a Mac. Cargo
        # canonicalises a path dependency, so a leaked path can be the
        # resolved form; one written through the link is the given form.
        self.source()
        (self.root / "real").mkdir()
        (self.root / "link").symlink_to(self.root / "real")
        given = self.root / "link"
        resolved = Path(os.path.realpath(given))
        for n, base in enumerate((given, resolved)):
            with self.subTest(path=str(base)):
                out = given / f"out{n}"
                result = self.build(out=out, FIXTURE_LEAK=f"{base}/out{n}/src/crates/client/src/lib.rs")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"binary still names {base}/out{n}/", result.stderr)

    def test_c_and_cxx_sources_under_the_target_directory_are_remapped(self):
        # DuckDB's C++ is compiled by a build script from sources the cc crate
        # names by absolute path under the target directory; __FILE__ in them
        # must name /build/target, not --out, or the build refuses the binary.
        self.source()
        result = self.build(FIXTURE_FILE_MACRO="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        release = self.root / "dist/out/target" / HOST / "release"
        for binary, package in (("cmn", "commons-node-cli"), ("cmn-http", "cmn-http")):
            with self.subTest(binary=binary):
                printed = subprocess.run([str(release / binary), "--leak"], check=True,
                                         capture_output=True, text=True).stdout.strip()
                self.assertEqual(printed, f"/build/target/fixture-{package}/fixture.c")

    def test_refuses_a_path_to_remap_the_c_compilers_cannot_carry(self):
        # cc splits CFLAGS on whitespace, and clang splits -fmacro-prefix-map
        # at the first '=' where rustc takes the last.
        self.source()
        for directory, refusal in (("with space", "it contains whitespace"),
                                   ("a=b", "it contains '='")):
            with self.subTest(directory=directory):
                out = self.root / directory / "out"
                result = self.build(out=out)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"cannot remap {os.path.realpath(out)}/src: {refusal}",
                              result.stderr)
                self.assertFalse((out / "target").exists())

    def test_ubuntu_default_build_stages_the_complete_read_only_reader(self):
        self.source()
        packager = self.src / "scripts/package-native-readers.sh"
        packager.parent.mkdir()
        packager.write_text("""set -eu
test "$1" = --with-sqlite
mkdir "$3"
cp "$2" "$3/commons-reader"
for f in LICENSES.txt SDK-artifacts.json excel.duckdb_extension sqlite_scanner.duckdb_extension manifest.json; do
    echo "$f" > "$3/$f"
done
""")
        git(self.src, "add", "scripts/package-native-readers.sh")
        git(self.src, "commit", "-qm", "stage fixture reader")
        fake = self.root / "ubuntu"
        fake.mkdir()
        (fake / "uname").write_text('#!/bin/sh\ncase "$1" in -s) echo Linux ;; -m) echo x86_64 ;; esac\n')
        (fake / "uname").chmod(0o755)
        out = self.root / "ubuntu-out"
        result = self.build(out=out, tools=[fake], target=None)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stem = f"commons-node-{VERSION}-{node.GNU}"
        with tarfile.open(out / f"{stem}.tar.gz") as archive:
            self.assertEqual(archive.getnames(), node.expected_members(stem, node.GNU))
            self.assertEqual([entry.mode for entry in archive.getmembers()[-6:]],
                             [0o555] + [0o444] * 5)

    def test_a_linux_node_build_refuses_without_a_cxx_toolchain(self):
        # A stand-in uname makes this host a Linux one; the refusal comes
        # before cargo builds anything.
        fake = self.root / "linux"
        fake.mkdir()
        (fake / "uname").write_text('#!/bin/sh\ncase "$1" in -s) echo Linux ;; -m) echo x86_64 ;; esac\n')
        (fake / "uname").chmod(0o755)
        self.source()
        cases = (
            (dict(CXX_x86_64_unknown_linux_musl=None),
             "no C++ compiler for x86_64-unknown-linux-musl"),
            (dict(CXX_x86_64_unknown_linux_musl="no-such-c++ -target x"),
             "CXX_x86_64_unknown_linux_musl is 'no-such-c++ -target x', which is not found"),
            (dict(CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=None),
             "CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER is not set"),
        )
        for n, (environment, says) in enumerate(cases):
            with self.subTest(says=says):
                out = self.root / f"linux-out{n}"
                result = self.build(out=out, tools=[fake], target="x86_64-unknown-linux-musl",
                                    **environment)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(says, result.stderr)
                self.assertFalse((out / "target").exists(), result.stdout + result.stderr)

    def test_refuses_a_tree_whose_commit_files_are_not_filled(self):
        self.source(export_subst=False)
        result = self.build()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("SOURCE_COMMIT in the exported tree does not name", result.stderr)

    def test_refuses_workspaces_with_different_versions(self):
        self.source(sidecar_version="0.9.50")
        result = self.build()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("one archive needs one version", result.stderr)

    def test_rejects_an_unstripped_build_without_a_cargo_warning(self):
        self.source()
        run = self.build(FIXTURE_UNSTRIPPED="yes", FIXTURE_FILE_MACRO="1")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("not stripped", run.stderr)

    def test_refuses_a_weakened_sidecar_profile_before_building(self):
        self.source()
        (self.src / "sidecar/Cargo.toml").write_text(PROFILE + "debug-assertions = true\n")
        git(self.src, "commit", "-qam", "weaken")
        result = self.build()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("workspace sidecar", result.stderr)
        self.assertFalse((self.root / "dist/out/target").exists())


if __name__ == "__main__":
    unittest.main()
