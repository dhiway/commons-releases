#!/usr/bin/env python3
"""Exercise the existing verifier with temporary TEST keys and local assets only.

Requires --verifier pointing at an already built commons-release-verify.
Never reads repository signing keys, builds Rust, or publishes a manifest.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
VERIFIER = None


class ManifestDryRun(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="commons-TEST-manifest-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        for directory in ("scripts", "keys", "beta", "assets"):
            (self.repo / directory).mkdir(parents=True)
        shutil.copyfile(SCRIPTS / "sign-manifest.sh", self.repo / "scripts/sign-manifest.sh")
        subprocess.run(["git", "-c", "init.templateDir=", "init", "-q", str(self.repo)], check=True)
        for number in (1, 2, 3):
            private = self.root / f"TEST-{number}"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                            f"TEST ONLY disposable {number}", "-f", str(private)], check=True)
            shutil.copyfile(private.with_suffix(".pub"), self.repo / f"keys/beta-{number}.pub")
        self.manifest = json.loads((SCRIPTS.parent / "examples/beta/manifest.json").read_text())
        self.manifest.update(published="2020-01-01T00:00:00Z", expires="2099-01-01T00:00:00Z",
                             sequence=7)
        for release in self.manifest["sets"]:
            for component in release["components"].values():
                for asset in component["assets"].values():
                    data = b"TEST ONLY local asset: " + asset["url"].encode()
                    (self.repo / "assets" / asset["url"].rsplit("/", 1)[-1]).write_bytes(data)
                    asset.update(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        self.save()

    def save(self):
        (self.repo / "beta/manifest.json").write_text(json.dumps(self.manifest, indent=2) + "\n")

    def sign(self, number=2):
        return subprocess.run(["bash", str(self.repo / "scripts/sign-manifest.sh"), "beta",
                               str(self.root / f"TEST-{number}"), str(self.repo / "assets")],
                              env=dict(os.environ, COMMONS_RELEASE_VERIFY=VERIFIER),
                              capture_output=True, text=True)

    def verify(self, *arguments):
        return subprocess.run([VERIFIER, "--manifest", str(self.repo / "beta/manifest.json"),
                               "--channel", "beta", "--key", str(self.repo / "keys/beta-1.pub"),
                               "--key", str(self.repo / "keys/beta-2.pub"), "--assets",
                               str(self.repo / "assets"), "--now", "2026-12-02T00:00:00Z",
                               *arguments], capture_output=True, text=True)

    def signed(self):
        result = self.sign()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("assets-checked", result.stdout)
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())

    def test_rotation_middle_key_and_all_assets(self):
        self.signed()
        total = sum(len(component["assets"]) for release in self.manifest["sets"]
                    for component in release["components"].values())
        self.assertIn(f"assets-checked {total} of {total}", self.verify().stdout)

    def test_rotation_end_keys_refused_and_signature_removed(self):
        for number in (1, 3):
            with self.subTest(number=number):
                result = self.sign(number)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertFalse((self.repo / "beta/manifest.json.sig").exists())

    def test_numbering_gap_refused_before_signing(self):
        (self.repo / "keys/beta-2.pub").unlink()
        result = self.sign(1)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("consecutive", result.stderr)
        self.assertFalse((self.repo / "beta/manifest.json.sig").exists())

    def test_tampered_manifest(self):
        self.signed()
        with (self.repo / "beta/manifest.json").open("a") as stream:
            stream.write(" ")
        result = self.verify()
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.assertIn("signature", result.stderr)

    def test_asset_same_size_tamper(self):
        self.signed()
        asset = next((self.repo / "assets").iterdir())
        data = bytearray(asset.read_bytes())
        data[0] ^= 1
        asset.write_bytes(data)
        result = self.verify()
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.assertIn("asset-sha256", result.stderr)

    def test_partial_download_succeeds(self):
        self.signed()
        assets = list((self.repo / "assets").iterdir())
        self.assertGreater(len(assets), 1)
        assets[0].unlink()
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"assets-checked {len(assets) - 1} of {len(assets)}", result.stdout)

    def test_all_assets_absent_refused(self):
        self.signed()
        for asset in (self.repo / "assets").iterdir():
            asset.unlink()
        result = self.verify()
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.assertIn("assets-absent", result.stderr)

    def test_sequence_floor(self):
        self.signed()
        result = self.verify("--last-sequence", "8")
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.assertIn("sequence", result.stderr)

    def test_retired_component_refused(self):
        self.manifest["sets"][0]["components"]["cmns"] = self.manifest["sets"][0]["components"]["node"]
        self.save()
        result = self.sign()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("schema", result.stderr)
        self.assertFalse((self.repo / "beta/manifest.json.sig").exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verifier", type=Path, required=True)
    arguments = parser.parse_args()
    VERIFIER = str(arguments.verifier.resolve())
    if not arguments.verifier.is_file():
        parser.error("--verifier must be an existing executable; no build is attempted")
    unittest.main(argv=[__file__, "-v"])
