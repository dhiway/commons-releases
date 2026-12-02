#!/usr/bin/env python3
"""Cheap qualification regressions; compiles one tiny C fixture, never Rust."""

import copy
import gzip
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("artifacts", SCRIPTS / "check-cmns-artifacts.py")
artifacts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(artifacts)
PROFILE = "[profile.release]\nlto = true\ncodegen-units = 1\nstrip = true\n"
COMMIT = "1" * 40
VERSION = "0.9.48-beta.1"


class ArtifactChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        root = Path(cls.fixture.name)
        source = root / "fixture.c"
        source.write_text('#include <stdio.h>\nstatic int emit_version(void) { puts("{\\"cmns\\":\\"'
                          + VERSION + '\\"}"); return 0; }\n'
                          'int main(void) { return emit_version(); }\n')
        cls.unstripped = root / "debug"
        compiler = ["cc", "-static"] if artifacts.platform.system() == "Linux" else ["cc"]
        subprocess.run([*compiler, "-g", "-O0", str(source), "-o", str(cls.unstripped)], check=True)
        cls.stripped = root / "stripped"
        shutil.copyfile(cls.unstripped, cls.stripped)
        subprocess.run(["strip", str(cls.stripped)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        cargo_home = self.root / "cargo-home"
        cargo_home.mkdir()
        environment = patch.dict(os.environ, CARGO_HOME=str(cargo_home))
        environment.start()
        self.addCleanup(environment.stop)
        self.out = self.root / "out"
        (self.out / "src").mkdir(parents=True)
        (self.out / "src/Cargo.toml").write_text(PROFILE)
        self.target = artifacts.TARGETS[(artifacts.platform.system(), artifacts.platform.machine())]
        self.name = f"cmns-{VERSION}-{self.target}.tar.gz"
        self.info = dict(component="cmns", version=VERSION, commit=COMMIT, target=self.target,
                         build_profile=artifacts.PROFILE, rustc="rustc TEST fixture")
        self.binary = self.out / "target" / self.target / "release/cmns"
        self.binary.parent.mkdir(parents=True)
        shutil.copyfile(self.stripped, self.binary)
        self.pack()

    def pack(self, binary=None, extra=False, linked=False, timestamp=1234):
        raw = io.BytesIO()
        stem = self.name[:-7]
        with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as bundle:
            for filename, data, mode in (
                ("BUILD-INFO.json", json.dumps(self.info).encode(), 0o644),
                ("cmns", (binary or self.binary).read_bytes(), 0o755),
            ):
                member = tarfile.TarInfo(f"{stem}/{filename}")
                member.size, member.mode, member.mtime = len(data), mode, timestamp
                if linked and filename == "cmns":
                    member.type, member.linkname, member.size = tarfile.SYMTYPE, "/tmp/other", 0
                bundle.addfile(member, io.BytesIO(data))
            if extra:
                bundle.addfile(tarfile.TarInfo("../escape"))
        with (self.out / self.name).open("wb") as stream:
            with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as compressed:
                compressed.write(raw.getvalue())
        self.metadata()

    def metadata(self):
        archive = self.out / self.name
        self.asset = dict(file=self.name, sha256=artifacts.digest(archive), size=archive.stat().st_size)
        (self.out / "assets.json").write_text(json.dumps({self.target: self.asset}))
        (self.out / "SHA256SUMS").write_text(f"{self.asset['sha256']}  {self.name}\n")

    def qualify(self):
        artifacts.qualify(self.out, VERSION, COMMIT, self.target)

    def test_valid_native_archive_and_deterministic_wrapper(self):
        before = (self.out / self.name).read_bytes()
        self.pack()
        self.assertEqual(before, (self.out / self.name).read_bytes())
        self.qualify()

    def test_metadata_mutations(self):
        for field, value in (("file", "wrong.tar.gz"), ("sha256", "0" * 64), ("size", 1)):
            with self.subTest(field=field):
                changed = dict(self.asset, **{field: value})
                (self.out / "assets.json").write_text(json.dumps({self.target: changed}))
                with self.assertRaisesRegex(ValueError, "platform/file/hash/size"):
                    self.qualify()

    def test_wrong_platform(self):
        (self.out / "assets.json").write_text(json.dumps({"wrong-platform": self.asset}))
        with self.assertRaisesRegex(ValueError, "platform"):
            self.qualify()

    def test_build_info_mutations(self):
        original = copy.deepcopy(self.info)
        for key in ("component", "version", "commit", "target", "build_profile", "rustc"):
            with self.subTest(key=key):
                self.info = dict(original, **{key: "wrong"})
                self.pack()
                with self.assertRaisesRegex(ValueError, "BUILD-INFO"):
                    self.qualify()

    def test_bad_checksum(self):
        (self.out / "SHA256SUMS").write_text("0" * 64 + f"  {self.name}\n")
        with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
            self.qualify()

    def test_unsafe_archive_members(self):
        for options in ({"extra": True}, {"linked": True}):
            with self.subTest(options=options):
                self.pack(**options)
                with self.assertRaisesRegex(ValueError, "archive"):
                    self.qualify()

    def test_unstripped_binary(self):
        shutil.copyfile(self.unstripped, self.binary)
        self.pack()
        with self.assertRaises(subprocess.CalledProcessError):
            self.qualify()

    def test_debug_only_strip_is_refused(self):
        shutil.copyfile(self.unstripped, self.binary)
        subprocess.run(["strip", "-S", str(self.binary)], check=True)
        result = subprocess.run(["bash", str(SCRIPTS / "check-stripped.sh"), str(self.binary)],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_archive_binary_differs_from_build(self):
        self.binary.write_bytes(b"different build")
        with self.assertRaisesRegex(ValueError, "differs from build"):
            self.qualify()

    def test_wrong_binary_architecture(self):
        self.binary.write_bytes(b"not an executable")
        self.pack()
        with self.assertRaisesRegex(ValueError, "expected"):
            self.qualify()

    def test_binary_version_mismatch(self):
        self.binary.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "binary version"):
            artifacts.check_binary(self.binary, self.target, "wrong")

    def test_variable_gzip_timestamp(self):
        archive = self.out / self.name
        data = bytearray(archive.read_bytes())
        data[4] = 1
        archive.write_bytes(data)
        self.metadata()
        with self.assertRaisesRegex(ValueError, "gzip"):
            self.qualify()

    def test_profile_weakening(self):
        for extra in ("incremental = true\n", "opt-level = 0\n", "debug-assertions = true\n",
                      "overflow-checks = true\n", '[profile.release.package."*"]\nopt-level = 0\n'):
            with self.subTest(extra=extra):
                (self.out / "src/Cargo.toml").write_text(PROFILE + extra)
                with self.assertRaises(subprocess.CalledProcessError):
                    self.qualify()

    def test_builder_profile_matches_verifier(self):
        repository = SCRIPTS.parent
        self.assertIn(f'PROFILE_LINE="{artifacts.PROFILE}"',
                      (SCRIPTS / "build-cmns.sh").read_text())
        self.assertIn(f'RELEASE_PROFILE: &str = "{artifacts.PROFILE}";',
                      (repository / "verifier/src/manifest.rs").read_text())

    def test_environment_guard_before_build(self):
        for variable in ("CARGO_INCREMENTAL", "CARGO_PROFILE_RELEASE_OPT_LEVEL", "RUSTFLAGS",
                         "CARGO_ENCODED_RUSTFLAGS"):
            with self.subTest(variable=variable):
                environment = {key: value for key, value in os.environ.items()
                               if key not in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_INCREMENTAL")
                               and not key.startswith("CARGO_PROFILE_RELEASE_")}
                environment[variable] = "1"
                result = subprocess.run(["bash", str(SCRIPTS / "build-cmns.sh"), "--src",
                                         str(self.out / "src"), "--commit", "HEAD", "--out",
                                         str(self.root / "unused")], env=environment,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"{variable} is set", result.stderr)

    def test_key_gaps_refused_before_signing(self):
        repository = self.root / "signing"
        (repository / "scripts").mkdir(parents=True)
        (repository / "keys").mkdir()
        (repository / "beta").mkdir()
        shutil.copyfile(SCRIPTS / "sign-manifest.sh", repository / "scripts/sign-manifest.sh")
        (repository / "beta/manifest.json").write_text("{}")
        key = self.root / "TEST-key"
        key.write_text("TEST ONLY: must never reach signing")
        for numbers in ((1, 3), (2, 4), (0,), ("01",)):
            with self.subTest(numbers=numbers):
                for old in (repository / "keys").iterdir():
                    old.unlink()
                for number in numbers:
                    (repository / f"keys/beta-{number}.pub").write_text("TEST ONLY")
                result = subprocess.run(["bash", str(repository / "scripts/sign-manifest.sh"),
                                         "beta", str(key)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stderr, "consecutive|positive key number")
                self.assertFalse((repository / "beta/manifest.json.sig").exists())


if __name__ == "__main__":
    unittest.main()
