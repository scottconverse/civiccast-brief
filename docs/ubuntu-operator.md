# CivicCast Brief for Ubuntu

The **1.1.0** Debian package targets **Ubuntu 24.04 LTS, x86_64/amd64**. Download [civiccast-brief_1.1.0_amd64.deb](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/civiccast-brief_1.1.0_amd64.deb); get its checksum from the [same release](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0).

ARM Linux and other distributions are outside this package's verified target. Ubuntu 22.04's default FFmpeg 4.4 lacks the limiter latency compensation used by this audio pipeline; this package does not support that default environment.

## Install and launch

Compare the download's SHA-256 with the release manifest, then install from its directory:

```sh
sudo apt install ./civiccast-brief_1.1.0_amd64.deb
civiccast-brief desk
```

Apt requests administrator approval and installs missing operating-system dependencies: compatible FFmpeg/ffprobe, espeak-ng, Secret Service tools, a keyring/session bus and desktop utilities. Repository access may be needed. Python 3.12, Brief's dependencies and uv are bundled; a separate system-Python setup is unnecessary. Installation does not start the desk or change city settings, schedules or credentials.

Open **CivicCast Brief** from Applications, or use the command above. The browser opens `http://127.0.0.1:8765/`; create your local account and follow the city wizard. `civiccast-brief desk --no-browser` starts without opening a browser. `civiccast-brief doctor` shows the runtime/data/tool paths. Data normally lives in `~/.local/share/civiccast-brief`, or `$XDG_DATA_HOME/civiccast-brief` when set. Use `civiccast-brief --data /another/private/folder desk` for an isolated desk.

## Credentials and model requirements

The package does not install or authenticate a capable writing model. Configure the selected Ollama route and the signed-in Claude CLI used by the ordinary weekly story skill. Native feature acceptance used real DeepSeek 1017 LOW inference on an already authorized Windows workstation through an encrypted acceptance relay; it did not establish autonomous writing on a fresh Ubuntu machine with no provider setup. [Technical prerequisites](technical-guide.md#writing-and-speech-prerequisites).

Credentials use the signed-in user's Secret Service keyring through `secret-tool`. Unlock it through the normal desktop login. A headless session without a session bus/unlocked keyring cannot save a secret; Brief reports the failure and does not write a plaintext fallback.

```sh
civiccast-brief credential set CivicCastBrief/gemini-api
civiccast-brief credential delete CivicCastBrief/gemini-api
```

The command prompts without echo; use the provider's required target. Never pass the key as a command-line argument or put it in city JSON. Chrome remains separate for browser-only source sites. Whistle downloads checked native assets on first transcription; optional diarization requires separate dependencies/models.

For offline native audio choose **System voice (macOS / Ubuntu)** in **Voices**. It uses espeak-ng and normal FFmpeg finishing. Other voice engines require their own supported setup. Speech synthesis does not supply the writing model.

## Current-user weekly collection

Save the city schedules in the desk and install the current user's timer:

```sh
civiccast-brief schedule install
civiccast-brief schedule status
systemctl --user status civiccast-brief-weekly.timer
journalctl --user -u civiccast-brief-weekly.service
```

The systemd user timer checks due city jobs hourly and shortly after sign-in, catches up missed checks and uses the normal per-city lock. The computer must be awake with the user's session running. Brief does not enable linger or a root service. Register it from a session that can discover your installed model commands.

Newsletter sending has a separate publisher Worker schedule, not this collection timer. The desk's controlled test sender uses a loopback SMTP capture; real subscriber delivery needs configured transport and separate confirmed newsletter consent. See [the newsletter guide](publisher-newsletter.md).

## Upgrade, backup and removal

Close the desk, let owned work finish and stop/remove the timer before a consistent backup. Preserve the operator data tree and any separately configured city/output/media folders. Credentials need separate keyring protection; copying data files does not migrate a keyring. Install the new `.deb` with apt, reopen the desk and confirm retained data and schedule ownership.

```sh
civiccast-brief schedule remove
sudo apt remove civiccast-brief
```

Removing the package preserves user data and keyring entries. Remove them separately only when you intend to erase the publisher's work. Use isolated restoration tests before making changes to live city data.
