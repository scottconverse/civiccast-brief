# CivicCast Brief for Ubuntu

The amd64 Debian package targets Ubuntu 24.04 LTS on x86_64.
Native runner acceptance evidence accompanies each candidate; this target statement
alone does not certify a particular package. ARM Linux and other distributions
are not part of this package's support claim. Ubuntu 22.04's default FFmpeg 4.4 lacks the limiter latency compensation used by this audio pipeline; it is not supported by this package.

Download the `.deb` and `SHA256SUMS` from the candidate handover, compare the SHA-256,
then install from Downloads:

```sh
sha256sum --check SHA256SUMS
sudo apt install ./civiccast-brief_*_amd64.deb
```

Ubuntu installs FFmpeg 6.1 or newer, its matching ffprobe, the Secret Service tools and a user
keyring if needed. Python 3.12, the application and uv are included. Installation
requires apt repository access for missing operating-system dependencies. The
installer does not start the desk or change any city settings or credentials.

Open **CivicCast Brief** from Applications, or run `civiccast-brief desk`. Your
browser opens the desk on `http://127.0.0.1:8765/`. Follow the new-city wizard,
configure your model and audio providers, and use **This computer** to check tools.
The desk binds to your computer's loopback address. `civiccast-brief desk
--no-browser` starts it without opening a browser.

Secrets use your signed-in desktop's Secret Service keyring through `secret-tool`.
Unlock the keyring in your normal Ubuntu login session. A headless SSH session
without a session bus or unlocked keyring cannot save a secret; the desk reports
that failure rather than writing a plaintext fallback. Back up your city data
and databases separately from the keyring. Do not put API keys in city JSON files.

For automatic weekly runs, set each city's weekly day/time in the desk and enable
the computer's weekly job there, or run `civiccast-brief schedule install`.
`civiccast-brief schedule status` reports the user timer. It checks due cities
hourly and shortly after sign-in, catches up a missed hour, and uses the same
per-city locking and due-time checks as the desk. This is a **systemd user timer**:
the computer must be awake and your user session must be running. It does not
enable linger, run as root or promise work while logged out. Check it with
`systemctl --user status civiccast-brief-weekly.timer` and read run diagnostics
with `journalctl --user -u civiccast-brief-weekly.service`.

The package includes the ordinary browser-reading dependency; sites that require
Google Chrome still need your separately installed Chrome. Writers/audio providers
and their models remain your choices and may require network service credentials
or separate model downloads. yt-dlp's managed runtime is installed by the tool
setup command using the included uv. Whistle downloads its checked native binary
and model on first use; local transcription and audio generation remain subject
to the exact model/provider availability recorded in the candidate evidence.

Remove the weekly timer first with `civiccast-brief schedule remove`, then remove
the app with `sudo apt remove civiccast-brief`. Your data and keyring remain yours.
The package has no subscription service, platform fee or production deployment.

For an explicitly selected local Ollama model on a small machine, process-scoped
`CIVICCAST_LLM_CONTEXT_TOKENS=16384` and `CIVICCAST_LLM_OUTPUT_CAP=4096` bound
memory and generation. `CIVICCAST_LLM_THINKING=false` selects nonthinking mode
for that local model. These settings do not configure a provider or change the
normal defaults; attempts to override DeepSeek 1017 LOW thinking are rejected.
Keep credentials in the OS store and set each city's models to the providers you
have actually installed and authorized.
