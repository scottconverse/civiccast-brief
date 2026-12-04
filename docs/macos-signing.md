# Authorized macOS signing route

Use the public organization-owned signing repository
[scottconverse-apps/civiccast-brief-macos-signing](https://github.com/scottconverse-apps/civiccast-brief-macos-signing).
Its workflow uses the authorized organization secrets on GitHub's macOS runner.
The source stays public at `scottconverse/civiccast-brief`; no repository transfer,
local Mac, credential search, account creation or certificate creation is needed.

The signing workflow takes a source `tag`, verifies the tagged commit, derives
the numeric package version from that tag and runs the source-owned build:

```sh
CIVICCAST_BUILD_VERSION=TAG_NUMERIC_VERSION bash ops/macos/build.sh "$RUNNER_TEMP/unsigned"
```

The build outputs an arm64 app ZIP and an ad hoc/unsigned installer package.
The signing workflow extracts the app ZIP, signs all runtime Mach-O files and
nested containers inside out, then signs the app. A fresh payload scan verifies
every code signature, Developer ID Application authority, Team ID, secure
timestamp and hardened runtime before any Apple upload. No runtime exception
entitlements are added without an observed need.

It builds a Developer ID Installer-signed package, requires Apple notarization
status `Accepted`, staples and validates its ticket, and requires an install
assessment with `source=Notarized Developer ID`. It writes SHA256 checksums only
after those steps and keeps the signed artifact for 60 days. The temporary
runner Keychain, decoded certificate/API-key files and search-list changes are
cleaned up on success or failure. Secrets are supplied only through step
environment bindings; their values are never committed or printed.

Use the actual Actions log and artifact for claims of success: package creation
or an intact ad hoc signature alone does not establish signing/notarization.
The exact signed package still needs affected installed native acceptance.
No production release, source merge or tag is implied by this guide.

The implementation follows Apple's requirements for Developer ID signatures,
hardened runtime and secure timestamps, and its command-line submission and
stapling workflow. [Apple: notarization requirements](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution),
[Apple: notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow).
