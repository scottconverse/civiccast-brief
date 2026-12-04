# CivicCast Brief on Apple Silicon macOS

The native candidate targets Apple Silicon (arm64) on macOS 15 Sequoia.
The downloadable installer is `CivicCast-Brief-macOS-arm64.pkg`; a portable
`CivicCast-Brief-macOS-arm64.app.zip` contains the same app. Compare the download
with `SHA256SUMS-macOS.txt` before installing. Native acceptance evidence records
the exact tested OS version and candidate; other macOS versions and Intel Macs
are not yet verified.

Open the installer and follow Installer's steps to put **CivicCast Brief** in
Applications. The package requires administrator approval to write Applications.
Open the app to launch the local browser desk. Its runtime, Python dependencies,
FFmpeg, ffprobe, and uv travel with the app; Python and Homebrew are not operator
prerequisites. The desk listens only on loopback. Leave the app running while
editing. Desk logs are in `~/Library/Logs/CivicCast Brief/desk.log`.

Use the desk to create a city, add official sources, and configure the writer
and voice endpoints. Writer and voice models remain external services; installing
the package does not provide a remote GPU, an account, or model credentials.
Save credentials in macOS Keychain from Terminal with the packaged native
credential command. Use the target named in the relevant provider's setup
instructions; the command prompts privately for the value:

```sh
APP='/Applications/CivicCast Brief.app/Contents/MacOS/civiccast-brief'
"$APP" credential set CivicCastBrief/gemini-api
# To remove that credential later:
"$APP" credential delete CivicCastBrief/gemini-api
```

The optional browser source reader needs an installed Google Chrome. Caption
sources work without Chrome. Local speech models still need their supported
hardware and downloaded model assets; the native acceptance report distinguishes
captions, local transcription, and configured remote voice generation.

To manage unattended weekly collection from Terminal:

```sh
APP='/Applications/CivicCast Brief.app/Contents/MacOS/civiccast-brief'
"$APP" schedule install
"$APP" schedule status
"$APP" schedule remove
```

The per-user launchd agent runs due cities hourly and at login. It runs only in
the signed-in user's session and does not wake a powered-off Mac. A missed city
run is checked after login. Weekly output/error logs are in
`~/Library/Logs/CivicCast Brief/`. Newsletter delivery also needs the isolated or
publisher-owned hosted mail worker and its configured schedule; the local city
job does not itself deliver subscriber mail.

Remove the schedule before deleting the app. Deleting the app preserves city
data and Keychain entries, so upgrades do not erase a publisher's work. Remove
those separately only when the publisher intends to erase them.

## Signing and Gatekeeper

The build uses ad-hoc code signatures for Apple Silicon executable integrity.
These are not an Apple Developer ID signature or Apple notarization. The package
is unsigned unless the acceptance evidence explicitly states otherwise. A
downloaded build may be blocked by Gatekeeper or show an unidentified developer
warning; the headless installer test does not prove an ordinary downloaded
Finder installation succeeds. No security settings are changed by this package.
Do not describe this candidate as a frictionless public Mac distribution until
an authorized Developer ID/notarization route has been applied and verified.

## Building and verifying on a native runner

Run `bash ops/macos/build.sh OUTPUT_DIR` on an arm64 macOS runner with uv and
Homebrew. The builder copies a complete managed CPython 3.12 runtime and resolves
the FFmpeg dynamic-library closure into the app. It records the source commit
in `Contents/Resources/CANDIDATE.txt`. Install the resulting package into a clean
native runner with `sudo installer -pkg FILE.pkg -target /`, then exercise the
installed executable, desk HTTP endpoint, Keychain round trip, launchd task,
real-meeting pipeline, and controlled newsletter acceptance. Packaging alone is
not proof those workflows passed.

For an explicitly selected local Ollama model on a small machine, process-scoped
`CIVICCAST_LLM_CONTEXT_TOKENS=16384` and `CIVICCAST_LLM_OUTPUT_CAP=4096` bound
memory and generation. `CIVICCAST_LLM_THINKING=false` selects nonthinking mode
for that local model. These settings do not configure a provider or change the
normal defaults; attempts to override DeepSeek 1017 LOW thinking are rejected.
Keep credentials in the OS store and set each city's models to the providers you
have actually installed and authorized.
