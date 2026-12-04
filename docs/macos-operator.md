# CivicCast Brief on Apple Silicon macOS

The **1.1.0** package targets **macOS 15 Sequoia, Apple Silicon arm64**. Intel Macs and other macOS releases are outside the verified target. Download [CivicCast-Brief-1.1.0-arm64.pkg](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/CivicCast-Brief-1.1.0-arm64.pkg), with checksums on the [release page](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0).

## Install and launch

Compare the downloaded package with its published SHA-256. Open the `.pkg` and follow Installer's steps; administrator approval is needed to write Applications. Open **CivicCast Brief** from Applications. It starts the browser desk at `http://127.0.0.1:8765/`. Create your local account and use **This computer**, then follow [city setup](set-up-a-city.md).

Python 3.12, application dependencies, FFmpeg, ffprobe and uv travel with the app. Python and Homebrew are not operator prerequisites. Keep the app running while editing. Data lives in `~/Library/Application Support/CivicCast Brief`; logs in `~/Library/Logs/CivicCast Brief/`.

From Terminal:

```sh
APP='/Applications/CivicCast Brief.app/Contents/MacOS/civiccast-brief'
"$APP" doctor
"$APP" desk --no-browser
```

Use `"$APP" --data '/another/private/folder' desk` for an isolated desk. Keep acceptance/staging folders separate from live data.

## Providers, speech and credentials

Installing Brief does not provide a writing-model account. Configure Ollama and the selected model, and the signed-in Claude CLI for the ordinary weekly story skill. See [writing prerequisites](technical-guide.md#writing-and-speech-prerequisites). Native acceptance used genuine DeepSeek 1017 LOW calls through an authorized Windows relay; that acceptance relay is not installed as a product feature.

For offline native audio choose **System voice (macOS / Ubuntu)** in **Voices**. It uses `say` and normal FFmpeg finishing; quality depends on installed system voices. Other engines need their own providers, credentials, executable/model files or remote hardware. Whistle downloads its checked native assets when used; optional diarization has separate dependencies. Google Chrome is needed for browser-only source readers.

Credentials use macOS Keychain. The native command prompts privately rather than taking a secret on the command line:

```sh
"$APP" credential set CivicCastBrief/gemini-api
"$APP" credential delete CivicCastBrief/gemini-api
```

Use the exact credential target required by the provider; do not put keys in city JSON. A model/credential presence check is not proof of a successful authenticated generation call.

## Weekly collection and newsletters

Set each city's day/time in the desk, then install the current-user weekly job:

```sh
"$APP" schedule install
"$APP" schedule status
"$APP" schedule remove
```

The per-user launchd agent checks due cities hourly and at login, using the normal per-city lock. It does not wake a powered-off Mac or run without the user's login session. Logs are in `~/Library/Logs/CivicCast Brief/`. Register from the environment that can discover your installed model CLIs.

Newsletter assembly, test capture and subscriber sending are separate. Follow [the newsletter guide](publisher-newsletter.md); its local test sender needs a loopback SMTP capture. Real newsletter mail requires the publisher's configured hosted Worker, separate confirmed subscriptions and its trigger. The launchd weekly city job does not itself send subscriber mail.

## Upgrade, removal and Gatekeeper

Before an upgrade, close the desk, let owned work finish, remove/stop its schedule and back up the data tree plus separately configured city/media locations. Install the newer package, reopen the desk and check retained cities and schedules. Remove the schedule before deleting the app. Deleting the app does not intentionally delete operator data or Keychain entries.

Public distribution uses the authorized [Developer ID signing/notarization route](macos-signing.md). Check the **actual downloaded release package**, rather than an older candidate:

```sh
pkgutil --check-signature CivicCast-Brief-1.1.0-arm64.pkg
spctl --assess --type install --verbose=4 CivicCast-Brief-1.1.0-arm64.pkg
```

The intended publisher identity is **SCOTT GREGORY CONVERSE**. The release evidence must show Developer ID Installer signing, an accepted/stapled Apple notarization ticket and Gatekeeper's `Notarized Developer ID` assessment for the delivered file. Do not disable Gatekeeper or system security to install it. Earlier signed-package runtime evidence is separate from the capable native model/clock test and does not establish a new 1.1.0 package's acceptance by itself.

Source builders use `bash ops/macos/build.sh OUTPUT_DIR` on an arm64 Mac with uv/Homebrew. That source build initially uses ad hoc signatures for local executable integrity; it is not the public signed/notarized package until the authorized signing workflow finishes and the exact result is verified.
