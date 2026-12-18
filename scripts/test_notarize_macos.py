#!/usr/bin/env python3
"""notarize-macos.sh regressions: ad-hoc signing, a stand-in notarytool, the
repack, and the signature checks of the artifact checks.

Runs only on a Mac (codesign). Compiles small C fixtures, never Rust, and
never signs with a real identity or reaches Apple: the stand-in notarytool
answers from the zip it is given, reading each binary's code-directory hash
with codesign as Apple's ticket would list it.
"""

import importlib.util
import io
import json
import os
import platform
import plistlib
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
NOTARIZE = SCRIPTS / "notarize-macos.sh"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


node = load("node_artifacts", "check-node-artifacts.py")
cmns = load("cmns_artifacts", "check-cmns-artifacts.py")
fixtures = load("node_fixtures", "test_node_artifact_checks.py")
TARGET = "aarch64-apple-darwin"
COMMIT = "4" * 40
VERSION = "0.9.50"
ON_A_MAC = (platform.system(), platform.machine()) == ("Darwin", "arm64")

STAND_IN = r'''#!/usr/bin/env python3
# A stand-in notarytool: `submit ZIP ... --wait --output-format json` and
# `log ID ... PATH`. It records each call in FAKE_NOTARY_CALLS, answers
# FAKE_NOTARY_STATUS (default Accepted) and, for an accepted submission,
# lists each file's code-directory hash in the log's ticketContents
# (all zeros with FAKE_NOTARY_WRONG_CDHASH). With FAKE_NOTARY_BREAK it
# overwrites that file, so that a later step (the repack) fails.
import json, os, subprocess, sys, tempfile
from pathlib import Path
command, rest = sys.argv[1], sys.argv[2:]
with open(os.environ["FAKE_NOTARY_CALLS"], "a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\n")
state = Path(os.environ["FAKE_NOTARY_CALLS"] + ".log")
status = os.environ.get("FAKE_NOTARY_STATUS", "Accepted")
ident = "00000000-0000-4000-8000-000000000139"
if command == "submit":
    if os.environ.get("FAKE_NOTARY_BREAK"):
        Path(os.environ["FAKE_NOTARY_BREAK"]).write_bytes(b"not an archive")
    assert rest[1:] == ["--keychain-profile", rest[2], "--wait", "--output-format", "json"], rest
    tickets = []
    with tempfile.TemporaryDirectory() as unpacked:
        subprocess.run(["ditto", "-x", "-k", rest[0], unpacked], check=True)
        for path in sorted(Path(unpacked).rglob("*")):
            if path.is_file():
                text = subprocess.run(["codesign", "-dvvv", str(path)], capture_output=True,
                                      text=True).stderr
                cdhash = next(line[7:] for line in text.splitlines() if line.startswith("CDHash="))
                if os.environ.get("FAKE_NOTARY_WRONG_CDHASH"):
                    cdhash = "0" * 40
                tickets.append({"path": str(path.relative_to(unpacked)), "cdhash": cdhash,
                                "digestAlgorithm": "SHA-256", "arch": "arm64"})
    accepted = status == "Accepted"
    state.write_text(json.dumps({"jobId": ident, "status": status, "issues": None,
                                 "ticketContents": tickets if accepted else None}))
    print(json.dumps({"id": ident, "status": status, "message": "stand-in"}))
    sys.exit(0 if accepted else 1)
if command == "log":
    assert rest[0] == ident, rest
    Path(rest[-1]).write_text(state.read_text())
    sys.exit(0)
sys.exit(2)
'''

# A codesign that signs ad hoc whatever identity it is given, so release mode
# can reach its signature checks without a real identity; and an xcrun that
# fails, so nothing can reach Apple even if those checks were broken.
AD_HOC_CODESIGN = r'''#!/bin/sh
case " $* " in
  *" --sign "*)
    out=''
    while [ $# -gt 0 ]; do
      case "$1" in
        --sign) out="$out --sign -"; shift 2; continue ;;
        --timestamp) out="$out --timestamp=none" ;;
        *) out="$out $1" ;;
      esac
      shift
    done
    # shellcheck disable=SC2086
    exec /usr/bin/codesign $out ;;
esac
exec /usr/bin/codesign "$@"
'''
FAILING_XCRUN = "#!/bin/sh\necho \"stand-in xcrun: $*\" >> \"$FAKE_XCRUN_CALLS\"\nexit 99\n"

CMNS_FIXTURE = '#include <stdio.h>\nint main(void) { puts("{\\"cmns\\":\\"' + VERSION + '\\"}"); return 0; }\n'


def members_of(archive):
    with tarfile.open(archive, "r:gz") as bundle:
        return [(m.name, m.mode, m.mtime, m.uid, m.gid, m.type) for m in bundle.getmembers()]


def build_info(archive):
    with tarfile.open(archive, "r:gz") as bundle:
        member = next(m for m in bundle.getmembers() if m.name.endswith("/BUILD-INFO.json"))
        return json.load(bundle.extractfile(member))


def codesign(binary):
    text = subprocess.run(["codesign", "-dvvv", str(binary)], capture_output=True,
                          text=True).stderr
    xml = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", str(binary)],
                         capture_output=True).stdout
    return text, (plistlib.loads(xml) if xml.strip() else {})


@unittest.skipUnless(ON_A_MAC, "codesign and the macOS target need an arm64 Mac")
class Notarize(unittest.TestCase):
    component, prefix, bins = "node", "commons-node-", ["cmn", "cmn-http"]

    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        root = Path(cls.fixture.name)
        cls.binary = root / "fixture"
        if cls.component == "node":
            fixtures.compile_fixture(root, cls.binary, VERSION, COMMIT)
        else:
            (root / "cmns.c").write_text(CMNS_FIXTURE)
            subprocess.run(["cc", f"-mmacosx-version-min={cmns.MACOS_MINIMUM}", "-O1",
                            str(root / "cmns.c"), "-o", str(cls.binary)], check=True)
            subprocess.run(["strip", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "cargo-home").mkdir()
        environment = patch.dict(os.environ, CARGO_HOME=str(self.root / "cargo-home"))
        environment.start()
        self.addCleanup(environment.stop)
        self.tool = self.root / "notarytool"
        self.tool.write_text(STAND_IN)
        self.tool.chmod(0o755)
        self.calls = self.root / "calls"
        self.out = self.root / "out"
        for workspace in ("src", "src/sidecar"):
            (self.out / workspace).mkdir(parents=True)
            (self.out / workspace / "Cargo.toml").write_text(fixtures.PROFILE)
        self.release = self.out / "target" / TARGET / "release"
        self.release.mkdir(parents=True)
        for b in self.bins:
            (self.release / b).write_bytes(self.binary.read_bytes())
            (self.release / b).chmod(0o755)
        self.pack(TARGET)

    def pack(self, target, extra=()):
        for old in self.out.glob("*.tar.gz"):
            old.unlink()
        self.name = f"{self.prefix}{VERSION}-{target}.tar.gz"
        info = dict(component=self.component, version=VERSION, commit=COMMIT, target=target,
                    build_profile=cmns.PROFILE, rustc="rustc TEST fixture")
        command = [sys.executable, str(SCRIPTS / "pack-release.py"), "pack", "--out",
                   str(self.out), "--stem", self.name[:-7], "--epoch", "1234"]
        command += [arg for key, value in info.items() for arg in ("--info", f"{key}={value}")]
        for b in [*self.bins, *extra]:
            command += ["--member", b, str(self.release / self.bins[0]), "755"]
        subprocess.run(command, check=True)
        subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"), "sums", "--out",
                        str(self.out), "--prefix", f"{self.prefix}{VERSION}-"], check=True)

    def notarize(self, *arguments, dry_run=True, **environment):
        env = dict(os.environ, FAKE_NOTARY_CALLS=str(self.calls), **environment)
        command = ["bash", str(NOTARIZE), "--out", str(self.out), "--component", self.component]
        if dry_run:
            env["NOTARIZE_TEST_NOTARYTOOL"] = str(self.tool)
            command.append("--dry-run")
        return subprocess.run([*command, *arguments], env=env, capture_output=True, text=True)

    def qualify(self, **options):
        if self.component == "node":
            node.qualify(self.out, VERSION, COMMIT, TARGET, **options)
        else:
            cmns.qualify(self.out, VERSION, COMMIT, TARGET, **options)

    def snapshot(self):
        names = [self.name, "SHA256SUMS", "assets.json"]
        files = {n: (self.out / n).read_bytes() for n in names}
        files.update({b: (self.release / b).read_bytes() for b in self.bins})
        return files

    def assert_unchanged(self, before, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.out / "NOTARIZATION.json").exists())
        self.assertEqual(list(self.out.glob("notarize.*")), [], "the staging folder was left")

    def test_dry_run_signs_repacks_and_marks_the_output(self):
        archive = self.out / self.name
        before_bytes, before_members = archive.read_bytes(), members_of(archive)
        before_info = build_info(archive)
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("DRY RUN", result.stdout)
        # Signing changed the bytes, so the hashes were taken again; the
        # archive's members, order, modes, owners and date are unchanged.
        self.assertNotEqual(archive.read_bytes(), before_bytes)
        self.assertEqual(members_of(archive), before_members)
        digest = cmns.digest(archive)
        self.assertEqual((self.out / "SHA256SUMS").read_text(), f"{digest}  {self.name}\n")
        self.assertEqual(json.loads((self.out / "assets.json").read_text())[TARGET]["sha256"], digest)
        self.assertEqual(build_info(archive), dict(before_info, note=(
            "dry run of notarize-macos.sh: signed ad hoc, not notarised; not a release")))
        for b in self.bins:
            text, entitlements = codesign(self.release / b)
            self.assertRegex(text, r"flags=0x[0-9a-f]+\(adhoc,runtime\)")
            self.assertIn(f"Identifier=network.commons.{b}\n", text)
            self.assertEqual(entitlements, cmns.expected_entitlements(b))
        record = json.loads((self.out / "NOTARIZATION.json").read_text())
        self.assertEqual((record["notarized"], record["mode"], record["status"], record["sha256"]),
                         (False, "dry-run", "Accepted", digest))
        self.assertTrue((self.out / record["notary_log"]).is_file())
        self.assertEqual(len(list(self.out.glob("notarytool-submit-*.json"))), 1)
        self.assertEqual(list(self.out.glob("notarize.*")), [])
        # Repacking unchanged binaries gives the same bytes back.
        subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"), "repack", "--archive",
                        str(archive), "--from", str(self.release)], check=True)
        self.assertEqual(cmns.digest(archive), digest)
        # The checks qualify it only as what it is: a dry run.
        output = io.StringIO()
        with patch("sys.stdout", output):
            self.qualify(allow_note=True)
        self.assertIn("NOT CHECKED: Developer ID identity, team, secure timestamp and "
                      "notarisation: this output is a dry run", output.getvalue())
        with self.assertRaisesRegex(ValueError, "no note"), patch("sys.stdout", io.StringIO()):
            self.qualify()

    def test_a_claim_of_notarisation_needs_a_developer_id_signature(self):
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        path = self.out / "NOTARIZATION.json"
        record = json.loads(path.read_text())
        path.write_text(json.dumps(dict(record, notarized=True, team_id="TEST000000")))
        with self.assertRaisesRegex(ValueError, "give --team-id"):
            self.qualify(allow_note=True)
        with self.assertRaisesRegex(ValueError, "names team TEST000000, expected OTHER"):
            self.qualify(allow_note=True, team_id="OTHER")
        with self.assertRaisesRegex(ValueError, "not signed with a Developer ID Application"):
            self.qualify(allow_note=True, team_id="TEST000000")
        path.write_text(json.dumps(dict(record, sha256="0" * 64)))
        with self.assertRaisesRegex(ValueError, "NOTARIZATION.json sha256 does not match"):
            self.qualify(allow_note=True)
        changed = {b: dict(v, cdhash="0" * 40) for b, v in record["binaries"].items()}
        path.write_text(json.dumps(dict(record, binaries=changed)))
        with self.assertRaisesRegex(ValueError, "is not the one NOTARIZATION.json records"):
            self.qualify(allow_note=True)
        # notarized must be a real boolean.
        for value in (1, 0, "true", None):
            with self.subTest(notarized=value):
                path.write_text(json.dumps(dict(record, notarized=value)))
                with self.assertRaisesRegex(ValueError, "must say notarized true or false"):
                    self.qualify(allow_note=True)

    def test_a_claim_of_notarisation_needs_an_accepted_submission(self):
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        path = self.out / "NOTARIZATION.json"
        record = json.loads(path.read_text())
        for case, claim in {"status Invalid": dict(record, notarized=True, status="Invalid"),
                            "no status": {k: v for k, v in dict(record, notarized=True).items()
                                          if k != "status"}}.items():
            with self.subTest(case=case):
                path.write_text(json.dumps(dict(claim, team_id="TEST000000")))
                with self.assertRaisesRegex(ValueError, "claims notarisation without an accepted "
                                                        "submission"):
                    self.qualify(allow_note=True, team_id="TEST000000")

    def resign(self, binary, *arguments):
        """Re-sign one binary of a dry run's output ad hoc and re-record it, so
        that only the signature differs from what notarize-macos.sh makes."""
        target = self.release / binary
        subprocess.run(["codesign", "--force", "--timestamp=none", "--identifier",
                        f"network.commons.{binary}", *arguments, "--sign", "-", str(target)],
                       check=True, capture_output=True)
        subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"), "repack", "--archive",
                        str(self.out / self.name), "--from", str(self.release)], check=True)
        subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"), "sums", "--out",
                        str(self.out), "--prefix", f"{self.prefix}{VERSION}-"], check=True)
        path = self.out / "NOTARIZATION.json"
        record = json.loads(path.read_text())
        text, _ = codesign(target)
        cdhash = next(line[7:] for line in text.splitlines() if line.startswith("CDHash="))
        record["sha256"] = cmns.digest(self.out / self.name)
        record["binaries"][binary] = {"cdhash": cdhash, "sha256": cmns.digest(target)}
        path.write_text(json.dumps(record))

    def test_the_check_requires_the_hardened_runtime(self):
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        b = self.bins[-1]
        entitlements = SCRIPTS / "entitlements" / f"{b}.plist"
        self.resign(b, *(["--entitlements", str(entitlements)] if entitlements.exists() else []))
        with self.assertRaisesRegex(ValueError, f"{b} is not signed with the hardened runtime"), \
                patch("sys.stdout", io.StringIO()):
            self.qualify(allow_note=True)

    def test_the_check_requires_exactly_the_expected_entitlements(self):
        plist = self.root / "entitlements.plist"
        cases = {
            # A binary that gets none is given cmn-http's.
            self.bins[0]: {**cmns.expected_entitlements("cmn-http")},
            # The last binary gets one key more than its own.
            self.bins[-1]: {**cmns.expected_entitlements(self.bins[-1]),
                            "com.apple.security.cs.disable-library-validation": True},
        }
        for b, entitlements in cases.items():
            with self.subTest(binary=b, entitlements=sorted(entitlements)):
                self.setUp()
                result = self.notarize()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotEqual(entitlements, cmns.expected_entitlements(b))
                with plist.open("wb") as stream:
                    plistlib.dump(entitlements, stream)
                self.resign(b, "--options", "runtime", "--entitlements", str(plist))
                with self.assertRaisesRegex(ValueError, f"{b} has entitlements"), \
                        patch("sys.stdout", io.StringIO()):
                    self.qualify(allow_note=True)

    def test_release_mode_refuses_an_ad_hoc_signature(self):
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "codesign").write_text(AD_HOC_CODESIGN)
        (tools / "xcrun").write_text(FAILING_XCRUN)
        for tool in ("codesign", "xcrun"):
            (tools / tool).chmod(0o755)
        xcrun_calls = self.root / "xcrun-calls"
        before = self.snapshot()
        result = self.notarize("--identity", "TEST", "--team-id", "TEST000000",
                               "--keychain-profile", "TEST", dry_run=False,
                               PATH=f"{tools}{os.pathsep}{os.environ['PATH']}",
                               FAKE_XCRUN_CALLS=str(xcrun_calls))
        self.assert_unchanged(before, result)
        self.assertIn("carries an ad-hoc signature; a release needs a Developer ID", result.stderr)
        self.assertFalse(xcrun_calls.exists(), "nothing may be submitted")
        self.assertEqual(list(self.out.glob("notarytool-*")), [])

    def test_a_team_id_asks_for_a_notarised_release(self):
        # Before signing there is no record; after a dry run it says false.
        # Either way --team-id refuses, where without it the check passes.
        for stage in ("unsigned", "dry run"):
            with self.subTest(stage=stage):
                if stage == "dry run":
                    result = self.notarize()
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with patch("sys.stdout", io.StringIO()):
                    self.qualify(allow_note=True)
                with self.assertRaisesRegex(ValueError, "asks for a notarised release"), \
                        patch("sys.stdout", io.StringIO()):
                    self.qualify(allow_note=True, team_id="TEST000000")

    def test_the_signing_identifier_is_checked(self):
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        record = json.loads((self.out / "NOTARIZATION.json").read_text())
        b = self.bins[-1]
        args = ["--force", "--options", "runtime", "--timestamp=none", "--identifier", b, "--sign",
                "-"]
        if cmns.expected_entitlements(b):
            args += ["--entitlements", str(SCRIPTS / "entitlements" / f"{b}.plist")]
        subprocess.run(["codesign", *args, str(self.release / b)], check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, f"{b} is signed as {b}, expected network.commons"):
            cmns.check_signature(self.release / b, b, record, None)

    def test_a_failed_repack_leaves_target_unsigned_and_a_rerun_works(self):
        before = self.snapshot()
        archive = self.out / self.name
        result = self.notarize(FAKE_NOTARY_BREAK=str(archive))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("the repack failed", result.stderr)
        for b in self.bins:
            self.assertEqual((self.release / b).read_bytes(), before[b], f"{b} was replaced")
        self.assertFalse((self.out / "NOTARIZATION.json").exists())
        self.assertEqual(list(self.out.glob("notarize.*")), [])
        self.assertEqual(list(self.out.glob("*.partial")), [])
        archive.write_bytes(before[self.name])
        self.calls.unlink()
        result = self.notarize()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual(archive.read_bytes(), before[self.name])

    def test_a_rejected_submission_changes_nothing(self):
        before = self.snapshot()
        result = self.notarize(FAKE_NOTARY_STATUS="Invalid")
        self.assert_unchanged(before, result)
        self.assertIn("answered Invalid for submission", result.stderr)
        self.assertEqual(len(list(self.out.glob("notarytool-log-*.json"))), 1, "Apple's log is kept")

    def test_a_ticket_that_does_not_list_the_signed_binaries_changes_nothing(self):
        before = self.snapshot()
        result = self.notarize(FAKE_NOTARY_WRONG_CDHASH="1")
        self.assert_unchanged(before, result)
        self.assertIn("is not in the ticket", result.stderr)

    def test_refusals_before_anything_is_signed(self):
        before = self.snapshot()
        cases = {
            "an ad-hoc identity in release mode": (
                ["--identity", "-", "--team-id", "TEST000000", "--keychain-profile", "TEST"],
                False, {}, "an ad-hoc signature is not a release signature"),
            "a release without a profile": (
                ["--identity", "TEST", "--team-id", "TEST000000"], False, {},
                "--keychain-profile are required"),
            "a release without a team": (
                ["--identity", "TEST", "--keychain-profile", "TEST"], False, {},
                "--team-id and --keychain-profile are required"),
            "a team that is not a team identifier": (
                ["--identity", "TEST", "--team-id", "test", "--keychain-profile", "TEST"],
                False, {}, "--team-id must be the ten-character team identifier"),
            "the stand-in in release mode": (
                ["--identity", "TEST", "--team-id", "TEST000000", "--keychain-profile", "TEST"],
                False, {"NOTARIZE_TEST_NOTARYTOOL": str(self.tool)},
                "NOTARIZE_TEST_NOTARYTOOL is set"),
            "an identity in a dry run": (["--identity", "TEST"], True, {}, "leave out --identity"),
            "a team in a dry run": (["--team-id", "TEST000000"], True, {}, "leave out --identity"),
        }
        for case, (arguments, dry_run, environment, message) in cases.items():
            with self.subTest(case=case):
                result = self.notarize(*arguments, dry_run=dry_run, **environment)
                self.assert_unchanged(before, result)
                self.assertIn(message, result.stderr)
        self.assertFalse(self.calls.exists(), "nothing may be submitted")

    def test_refusals_of_the_build_output(self):
        def other_component():
            self.component = "cmns" if type(self).component == "node" else "node"

        def a_notarised_folder():
            (self.out / "NOTARIZATION.json").write_text("{}")

        def a_missing_binary():
            (self.release / self.bins[-1]).unlink()

        cases = {
            "an unexpected member": (lambda: self.pack(TARGET, extra=["README"]),
                                     "does not qualify"),
            "a missing binary": (a_missing_binary, "does not qualify"),
            "a non-macOS target": (lambda: self.pack("x86_64-unknown-linux-musl"),
                                   "is not a macOS target"),
            "another component": (other_component, "could not read the archive"),
            "a folder signed before": (a_notarised_folder, "already holds NOTARIZATION.json"),
        }
        for case, (mutate, message) in cases.items():
            with self.subTest(case=case):
                self.setUp()
                mutate()
                result = self.notarize()
                self.component = type(self).component
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.calls.exists(), "nothing may be submitted")
                self.assertFalse((self.out / "NOTARIZATION.json").exists()
                                 and case != "a folder signed before")


class RepackRefusals(unittest.TestCase):
    """pack-release.py repack takes regular files only; pure Python, any host."""

    def test_links_and_directories_are_refused(self):
        def regular(name, data=b"x"):
            member = tarfile.TarInfo(name)
            member.size, member.mtime, member.mode = len(data), 1234, 0o755
            return member, io.BytesIO(data)

        def special(name, kind, link=""):
            member = tarfile.TarInfo(name)
            member.type, member.linkname, member.mtime, member.mode = kind, link, 1234, 0o755
            return member, None

        cases = {
            "a symbolic link": special("s/cmn", tarfile.SYMTYPE, "../elsewhere"),
            "a hard link": special("s/cmn", tarfile.LNKTYPE, "s/BUILD-INFO.json"),
            "a directory": special("s/cmn", tarfile.DIRTYPE),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "from").mkdir()
            (root / "from" / "cmn").write_bytes(b"signed")
            for case, odd in cases.items():
                with self.subTest(case=case):
                    archive = root / "a.tar.gz"
                    with tarfile.open(archive, "w:gz", format=tarfile.PAX_FORMAT) as bundle:
                        bundle.addfile(*regular("s/BUILD-INFO.json", b"{}"))
                        bundle.addfile(*odd)
                    before = archive.read_bytes()
                    result = subprocess.run([sys.executable, str(SCRIPTS / "pack-release.py"),
                                             "repack", "--archive", str(archive), "--from",
                                             str(root / "from")], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("holds an entry that is not a regular file", result.stderr)
                    self.assertEqual(archive.read_bytes(), before)


class NotarizeCmns(Notarize):
    component, prefix, bins = "cmns", "cmns-", ["cmns"]

    def setUp(self):
        super().setUp()
        (self.out / "src/sidecar/Cargo.toml").unlink()
        (self.out / "src/sidecar").rmdir()


if __name__ == "__main__":
    unittest.main()
