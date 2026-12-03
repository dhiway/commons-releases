#!/usr/bin/env bash
# Signs and notarises the macOS binaries of a finished build, then repacks.
#
#   scripts/notarize-macos.sh --out DIR --component cmns|node \
#     --identity IDENTITY --team-id TEAM --keychain-profile PROFILE
#   scripts/notarize-macos.sh --out DIR --component cmns|node --dry-run
#
# --out               the --out folder of build-cmns.sh or build-node.sh for
#                     aarch64-apple-darwin, as the build left it: the archive,
#                     SHA256SUMS, assets.json, src/ and target/
# --component         cmns (the binary cmns) or node (cmn and cmn-http)
# --identity          the Developer ID Application identity to sign with: its
#                     name as `security find-identity -v -p codesigning` shows
#                     it, or its SHA-1
# --team-id           the identity's ten-character team identifier; every
#                     signature must carry exactly this team
# --keychain-profile  the notarytool keychain profile holding the notary
#                     credentials, which the owner stores once (docs/building.md)
# --dry-run           sign ad hoc and submit to the stand-in notarytool named by
#                     NOTARIZE_TEST_NOTARYTOOL (the tests use it); the result is
#                     marked as a dry run and is never a release
#
# The build scripts pack the archive inside the build, and signing changes a
# binary's bytes, so signing is this separate step and every hash is taken
# after it. In order, it:
#
# 1. refuses to run off a Mac, for any target but aarch64-apple-darwin, on a
#    folder that already holds NOTARIZATION.json, and on one the artifact
#    check (check-cmns-artifacts.py or check-node-artifacts.py) does not
#    qualify: that check refuses a missing or unexpected member or binary, an
#    archive whose binaries are not the ones in target/, and in release mode a
#    BUILD-INFO note;
# 2. copies the binaries to a temporary folder in --out and signs each with
#    `codesign --force --options runtime --timestamp --identifier
#    network.commons.NAME --sign IDENTITY`, adding scripts/entitlements/NAME.plist where one exists (only
#    cmn-http has one; its header says why);
# 3. verifies each signature (`codesign --verify --strict`) and its hardened
#    runtime flag, and in release mode refuses an ad-hoc signature or any
#    other than a Developer ID Application one of --team-id with a secure
#    timestamp;
# 4. zips them with ditto, submits with `notarytool submit ZIP
#    --keychain-profile PROFILE --wait`, saves notarytool's answer and Apple's
#    log (`notarytool log`) in --out as notarytool-submit-<time>.json and
#    notarytool-log-<id>.json, and refuses any status but Accepted and a log
#    whose ticket does not list each binary's code-directory hash;
# 5. repacks the archive from the signed copies with pack-release.py (same
#    members, order, modes and date; the archive stays deterministic, and is
#    replaced only once the new one is written), then puts the signed binaries
#    in target/<target>/release/, rewrites SHA256SUMS and assets.json, and
#    writes NOTARIZATION.json: notarized true or false, the archive and its
#    SHA-256, the submission, the team and each binary's hash. A failed repack
#    leaves target/ unsigned and the archive as it was, so a re-run works;
# 6. runs the artifact check again, which now checks the signatures too.
#
# Bare Mach-O binaries cannot be stapled, so nothing is stapled: Gatekeeper
# asks Apple online for the ticket when a downloaded binary first runs.
# A dry run signs ad hoc without a timestamp, adds a note to BUILD-INFO.json
# (so a candidate check without --allow-note refuses it) and writes notarized
# false. Release mode refuses NOTARIZE_TEST_NOTARYTOOL. No credential passes
# through this script: notarytool reads the profile from the keychain.
set -euo pipefail

NAME=notarize-macos
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
die() { echo "$NAME: $*" >&2; exit 1; }

case "${1:-}" in -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d'; exit 0 ;; esac

OUT='' COMPONENT='' IDENTITY='' TEAM_ID='' PROFILE='' DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT=${2:?}; shift 2 ;;
    --component) COMPONENT=${2:?}; shift 2 ;;
    --identity) IDENTITY=${2:?}; shift 2 ;;
    --team-id) TEAM_ID=${2:?}; shift 2 ;;
    --keychain-profile) PROFILE=${2:?}; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) die "unknown argument $1" ;;
  esac
done

[ "$(uname -s)" = Darwin ] || die "codesign and notarytool run on a Mac, not on $(uname -s)"
[ -n "$OUT" ] && [ -d "$OUT" ] || die "--out must name the build's output folder"
OUT=$(cd "$OUT" && pwd -P)
case "$COMPONENT" in
  cmns) PREFIX=cmns- BINS=(cmns) ;;
  node) PREFIX=commons-node- BINS=(cmn cmn-http) ;;
  *) die "--component must be cmns or node" ;;
esac
if [ "$DRY_RUN" = 1 ]; then
  [ -z "$IDENTITY" ] && [ -z "$TEAM_ID" ] || die "--dry-run signs ad hoc; leave out --identity and --team-id"
  [ -n "${NOTARIZE_TEST_NOTARYTOOL:-}" ] || die "--dry-run needs NOTARIZE_TEST_NOTARYTOOL, a stand-in notarytool"
  IDENTITY=- PROFILE=${PROFILE:-TEST} NOTARYTOOL=("$NOTARIZE_TEST_NOTARYTOOL")
  CHECK_MODE=(--allow-note) TIMESTAMP=--timestamp=none
else
  [ -z "${NOTARIZE_TEST_NOTARYTOOL:-}" ] || die "NOTARIZE_TEST_NOTARYTOOL is set; a release is notarised by Apple only"
  [ -n "$IDENTITY" ] && [ -n "$TEAM_ID" ] && [ -n "$PROFILE" ] \
    || die "--identity, --team-id and --keychain-profile are required (or --dry-run)"
  [[ "$TEAM_ID" =~ ^[A-Z0-9]{10}$ ]] || die "--team-id must be the ten-character team identifier"
  [ "$IDENTITY" != - ] || die "an ad-hoc signature is not a release signature; name a Developer ID Application identity"
  NOTARYTOOL=(xcrun notarytool) CHECK_MODE=() TIMESTAMP=--timestamp
fi
[ ! -e "$OUT/NOTARIZATION.json" ] || die "$OUT already holds NOTARIZATION.json; it was signed before"

# The one archive, its target, version and commit, from assets.json and BUILD-INFO.json.
read -r TARGET FILE VERSION COMMIT < <(python3 - "$OUT" "$PREFIX" <<'EOF'
import json, sys, tarfile
from pathlib import Path
out, prefix = Path(sys.argv[1]), sys.argv[2]
assets = json.loads((out / "assets.json").read_text())
if len(assets) != 1:
    sys.exit(f"assets.json must name one archive, not {len(assets)}")
(target, asset), = assets.items()
name = asset["file"]
if not (name.startswith(prefix) and name.endswith(f"-{target}.tar.gz")):
    sys.exit(f"{name} is not a {prefix}<version>-{target}.tar.gz archive")
with tarfile.open(out / name, "r:gz") as bundle:
    info = json.load(bundle.extractfile(f"{name[:-len('.tar.gz')]}/BUILD-INFO.json"))
print(target, name, info["version"], info["commit"])
EOF
) || die "could not read the archive named in $OUT/assets.json"
[ "$TARGET" = aarch64-apple-darwin ] || die "$TARGET is not a macOS target; only aarch64-apple-darwin is signed here"
STEM=${FILE%.tar.gz}
REL="$OUT/target/$TARGET/release"
CHECK=(python3 "$SCRIPTS/check-$COMPONENT-artifacts.py" --out "$OUT" --version "$VERSION"
  --commit "$COMMIT" --target "$TARGET")

echo "$NAME: checking $FILE before signing"
"${CHECK[@]}" ${CHECK_MODE[@]+"${CHECK_MODE[@]}"} || die "the build output does not qualify (above); nothing was signed"

STAGE=$(mktemp -d "$OUT/notarize.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/$STEM"

# Sign, then read each signature back.
for b in "${BINS[@]}"; do
  f="$STAGE/$STEM/$b"
  cp "$REL/$b" "$f"
  args=(--force --options runtime "$TIMESTAMP" --identifier "network.commons.$b" --sign "$IDENTITY")
  [ ! -f "$SCRIPTS/entitlements/$b.plist" ] || args+=(--entitlements "$SCRIPTS/entitlements/$b.plist")
  codesign "${args[@]}" "$f" || die "codesign could not sign $b"
  codesign --verify --strict "$f" || die "the signature of $b does not verify"
  details=$(codesign -dvvv "$f" 2>&1)
  grep -Eq '^CodeDirectory .*flags=0x[0-9a-f]+\([^)]*runtime' <<<"$details" \
    || die "$b is not signed with the hardened runtime"
  if [ "$DRY_RUN" = 0 ]; then
    ! grep -Eq '^(Signature=adhoc|CodeDirectory .*\([^)]*adhoc)' <<<"$details" \
      || die "$b carries an ad-hoc signature; a release needs a Developer ID Application identity"
    first=$(sed -n 's/^Authority=//p' <<<"$details" | head -1)
    case "$first" in
      "Developer ID Application: "*) ;;
      *) die "$b is not signed with a Developer ID Application identity (its first authority is '${first:-none}')" ;;
    esac
    team=$(sed -n 's/^TeamIdentifier=//p' <<<"$details")
    [ "$team" = "$TEAM_ID" ] || die "$b is signed by team '${team:-none}', not --team-id $TEAM_ID"
    grep -q '^Timestamp=' <<<"$details" || die "$b's signature has no secure timestamp"
  fi
done

ZIP="$STAGE/$STEM.zip"
ditto -c -k --keepParent "$STAGE/$STEM" "$ZIP"
SUBMIT="$OUT/notarytool-submit-$(date -u +%Y%m%dT%H%M%SZ).json"
echo "$NAME: submitting $(basename "$ZIP") for notarisation; this waits for Apple's answer"
rc=0
"${NOTARYTOOL[@]}" submit "$ZIP" --keychain-profile "$PROFILE" --wait --output-format json >"$SUBMIT" || rc=$?
read -r ID STATUS < <(python3 -c '
import json, re, sys
answer = json.load(open(sys.argv[1]))
ident, status = str(answer.get("id", "")), str(answer.get("status", ""))
if not re.fullmatch(r"[0-9A-Za-z-]+", ident) or not re.fullmatch(r"[A-Za-z ]+", status):
    sys.exit(1)
print(ident, status.replace(" ", "_"))
' "$SUBMIT") || die "notarytool submit (exit $rc) gave no submission id and status; its output is $SUBMIT"
LOG="$OUT/notarytool-log-$ID.json"
"${NOTARYTOOL[@]}" log "$ID" --keychain-profile "$PROFILE" "$LOG" \
  || echo "$NAME: notarytool log could not fetch the log of $ID" >&2
[ "$STATUS" = Accepted ] || die "the notary service answered $STATUS for submission $ID, not Accepted; its log is $LOG; nothing was repacked"
[ -s "$LOG" ] || die "submission $ID was accepted but its log could not be saved; nothing was repacked"

# Apple's ticket must cover each binary as signed here.
CDHASHES=()
for b in "${BINS[@]}"; do
  CDHASHES+=("$b" "$(codesign -dvvv "$STAGE/$STEM/$b" 2>&1 | sed -n 's/^CDHash=//p')")
done
python3 - "$LOG" "${CDHASHES[@]}" <<'EOF' || die "Apple's log for $ID does not cover the binaries signed here; nothing was repacked"
import json, sys
log, pairs = json.load(open(sys.argv[1])), sys.argv[2:]
if log.get("status") != "Accepted":
    sys.exit(f"the log's status is {log.get('status')!r}")
ticket = {str(item.get("cdhash", "")).lower() for item in log.get("ticketContents") or []}
for name, cdhash in zip(pairs[::2], pairs[1::2]):
    if not cdhash or cdhash.lower() not in ticket:
        sys.exit(f"{name} (code-directory hash {cdhash or 'unknown'}) is not in the ticket")
EOF

# Repack from the signed copies; only then replace the build's binaries, so
# a failed repack leaves target/ and the archive as the build left them.
NOTE=()
[ "$DRY_RUN" = 0 ] || NOTE=(--note "dry run of notarize-macos.sh: signed ad hoc, not notarised; not a release")
python3 "$SCRIPTS/pack-release.py" repack --archive "$OUT/$FILE" --from "$STAGE/$STEM" ${NOTE[@]+"${NOTE[@]}"} \
  || die "the repack failed (above); target/ still holds the unsigned binaries and nothing was recorded"
for b in "${BINS[@]}"; do
  cp "$STAGE/$STEM/$b" "$REL/$b"
done
python3 "$SCRIPTS/pack-release.py" sums --out "$OUT" --prefix "$PREFIX$VERSION-"
python3 - "$OUT" "$COMPONENT" "$TARGET" "$FILE" "$DRY_RUN" "$ID" "$STATUS" "$TEAM_ID" \
  "$(basename "$LOG")" "${CDHASHES[@]}" <<'EOF'
import hashlib, json, sys
from pathlib import Path
out, component, target, name, dry, ident, status, team, log, *pairs = sys.argv[1:]
out = Path(out)
digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
record = {
    "component": component, "target": target, "archive": name,
    "sha256": digest(out / name), "notarized": dry == "0",
    "mode": "dry-run" if dry == "1" else "release",
    "submission_id": ident, "status": status, "team_id": team or None, "notary_log": log,
    "binaries": {b: {"cdhash": h, "sha256": digest(out / "target" / target / "release" / b)}
                 for b, h in zip(pairs[::2], pairs[1::2])},
}
(out / "NOTARIZATION.json").write_text(json.dumps(record, indent=2) + "\n")
EOF

echo "$NAME: checking the repacked $FILE"
FINAL=()
[ "$DRY_RUN" = 1 ] || FINAL=(--team-id "$TEAM_ID")
"${CHECK[@]}" ${CHECK_MODE[@]+"${CHECK_MODE[@]}"} ${FINAL[@]+"${FINAL[@]}"} \
  || die "the signed output does not qualify (above); do not publish it"
if [ "$DRY_RUN" = 1 ]; then
  echo "$NAME: DRY RUN: signed ad hoc and submitted to a stand-in; $FILE is not notarised and not a release"
else
  echo "$NAME: notarised (submission $ID, Accepted); wrote $FILE, SHA256SUMS, assets.json and NOTARIZATION.json"
fi
cat "$OUT/SHA256SUMS"
